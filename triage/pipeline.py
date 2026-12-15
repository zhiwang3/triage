from datetime import datetime, timedelta
import json
import sys
import time
from urllib.parse import urlparse

from . import extractor, fetcher, merge, scorer
from .config import active_windows, load_sources, load_weights


def _safe_print(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc, errors="replace"), flush=True)

POS_KINDS = ("worth", "post_read_worth", "move_up")
NEG_KINDS = ("not_needed", "post_read_not")


def _make_sim(annotator):
    if not getattr(annotator, "offline", True) and hasattr(annotator, "client"):
        return merge.GeminiEmbedSim(annotator.client)
    return merge.LexicalSim()


def build_few_shot(store, max_pos=4, max_neg=4):
    """R20/R8: 从近期有效纯文本(非L0)用户反馈自动抽取正负示例,过滤重复项并区分质量/偏好信号。"""
    rows = store.q(
        """SELECT f.kind, f.reason, COALESCE(f.signal_type,'') signal_type, i.title, s.name sname, COALESCE(c.conclusion, '') conclusion
           FROM feedback f
           JOIN item i ON i.id=f.item_id
           JOIN source s ON s.id=i.source_id
           LEFT JOIN card c ON c.item_id=i.id
           WHERE f.id IN (SELECT MAX(id) FROM feedback WHERE COALESCE(revoked,0)=0 GROUP BY item_id)
             AND (i.kind = 'text' OR i.meta_only = 0) AND COALESCE(i.depth_level, 'L2') != 'L0'
           ORDER BY f.id DESC LIMIT 60""")
    pos, neg = [], []
    for r in rows:
        k = r["kind"]
        sig = r["signal_type"]
        rsn = r["reason"] or ""
        if k in POS_KINDS and len(pos) < max_pos:
            snippet = f"（{r['conclusion'][:50]}）" if r["conclusion"] else ""
            pos.append(f"- [{r['sname']}] {r['title']}{snippet}")
        elif k in NEG_KINDS and len(neg) < max_neg:
            if sig == "duplicate" or rsn == "重复":
                continue  # 重复条目仅因已出现而略过,不应教模型否定同类好选题
            if sig == "quality" or rsn in ("质量差", "太浅", "情绪化"):
                note = f"质量差：{rsn or '太浅'}，应降 depth"
            elif sig == "preference" or rsn in ("与我无关", "时机不对"):
                note = f"与我无关：{rsn}，应降 relevance"
            else:
                note = f"原因:{rsn}" if rsn else "没必要"
            neg.append(f"- [{r['sname']}] {r['title']}（{note}）")
        if len(pos) >= max_pos and len(neg) >= max_neg:
            break
    if not pos and not neg:
        return ""
    lines = []
    if pos:
        lines.append("用户近期认可的高价值示例（应打 relevance 4-5）：")
        lines.extend(pos)
    if neg:
        lines.append("用户近期拒绝的噪音示例（应打 relevance 1-2 或直接降级）：")
        lines.extend(neg)
    return "\n".join(lines)


def annotate_one(store, annotator, r, text, w, few_shot=""):
    from .llm import current_prompt_version
    a = annotator.annotate(r["sname"], r["title"], text, r["pd"], few_shot=few_shot)
    dl = r["depth_level"] if "depth_level" in r.keys() and r["depth_level"] else "L2"
    sc, lvl = scorer.score(a, w, depth_level=dl)
    bad = extractor.verify_numbers(a.conclusion, text)
    store.x(
        "INSERT OR REPLACE INTO card(item_id,domain,is_action,is_fact,half_life,value_score,value_level,"
        "conclusion,why,implication,numbers_json,number_warning,structural,emotional,offline,model_name,prompt_version,relevance,depth) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (r["id"], a.domain, int(a.is_action), int(a.is_fact), a.half_life, sc, lvl,
         a.conclusion, a.why, a.implication,
         json.dumps(extractor.key_figures(text), ensure_ascii=False), int(bool(bad)),
         int(a.structural), int(a.emotional), int(annotator.offline),
         getattr(annotator, "name", ""), current_prompt_version(), int(a.relevance), int(a.depth)))
    store.x("UPDATE item SET annotated=1, ai_status='ok', ai_error='' WHERE id=?", (r["id"],))
    return a


def _apply_multi_source_bonus(store, ids, w):
    """若某事件独立来源 >= 2, 给事件内条目加上多来源加分并重算等级。"""
    bonus = w.get("multi_source_bonus", 4.0)
    if not ids or not bonus:
        return
    evs = {r["event_id"] for r in store.q(
        f"SELECT DISTINCT COALESCE(event_id, id) event_id FROM item WHERE id IN ({','.join('?'*len(ids))})", tuple(ids))}
    for ev in evs:
        n, _ = merge.event_stats(store, ev)
        if n >= 2:
            for r in store.q(
                """SELECT c.item_id, c.structural, c.emotional,
                          COALESCE(c.relevance,3) relevance, COALESCE(c.depth,3) depth,
                          COALESCE(i.depth_level,'L2') depth_level
                   FROM item i JOIN card c ON c.item_id=i.id
                   WHERE COALESCE(i.event_id, i.id)=? AND COALESCE(c.prompt_version,'') LIKE 'v3.2%'""", (ev,)):
                new_sc, new_lvl, _ = scorer.breakdown(
                    bool(r["structural"]), bool(r["emotional"]), w,
                    independent_sources=n, relevance=r["relevance"], depth=r["depth"], depth_level=r["depth_level"])
                store.x("UPDATE card SET value_score=?, value_level=? WHERE item_id=?", (new_sc, new_lvl, r["item_id"]))


def _dedup_by_event(store, cands):
    """同一 event_id 只保留分最高的代表条目参与窗口排序,其余标记为 merged 避免重复占坑。"""
    by_ev = {}
    for c in cands:
        ev = c["event_id"] or c["id"]
        by_ev.setdefault(ev, []).append(c)
    reps, merged_ids = [], []
    for ev, group in by_ev.items():
        already = store.q(
            "SELECT 1 FROM placement p JOIN item i ON i.id=p.item_id WHERE COALESCE(i.event_id,i.id)=? AND p.tier IN ('headline','secondary') LIMIT 1",
            (ev,))
        group.sort(key=lambda x: (not x["meta_only"] and x.get("depth_level") != "L0", scorer.sort_score(x), x["value_score"], x["published_at"] or ""), reverse=True)
        if already:
            merged_ids.extend(x["id"] for x in group)
        else:
            reps.append(group[0])
            merged_ids.extend(x["id"] for x in group[1:])
    return reps, merged_ids


def _pick_evening_classics(store, today, limit, exclude_offline=True):
    """机制 ②: 从尚未上过头条的 long+high 非 L0/非置顶条目中挑出经典长文(含历史未展示或本次新入库)。"""
    if limit <= 0:
        return []
    off_sql = " AND COALESCE(c.offline,0)=0" if exclude_offline else ""
    rows = [dict(r) for r in store.q(
        f"""SELECT i.id, i.published_at, i.meta_only, COALESCE(i.depth_level,'L2') depth_level,
                  COALESCE(i.event_id, i.id) ev, s.pinned, c.value_score, c.value_level, c.half_life,
                  COALESCE(c.prompt_version,'') prompt_version,
                  EXISTS(SELECT 1 FROM feedback f WHERE f.item_id=i.id AND COALESCE(f.revoked,0)=0 AND f.kind='move_up') has_move_up
           FROM item i
           JOIN card c ON c.item_id=i.id
           JOIN source s ON s.id=i.source_id
           LEFT JOIN placement p ON p.item_id=i.id
           WHERE i.annotated=1 AND i.is_rest=0 AND i.meta_only=0 AND COALESCE(i.depth_level,'L2')!='L0'
             AND COALESCE(s.pinned,0)=0 AND c.half_life='long' AND c.value_level='high'{off_sql}
             AND (p.item_id IS NULL OR (p.tier IN ('secondary','overflow','archive') AND p.run_date < ?))
             AND NOT EXISTS (SELECT 1 FROM feedback f WHERE f.item_id=i.id AND COALESCE(f.revoked,0)=0 AND f.kind != 'move_up')
             AND COALESCE(i.event_id, i.id) NOT IN (
                 SELECT COALESCE(i2.event_id, i2.id) FROM placement p2 JOIN item i2 ON i2.id=p2.item_id WHERE p2.tier='headline'
             )""",
        (today,),
    )]
    rows.sort(key=lambda r: (r["has_move_up"], scorer.sort_score(r), r["value_score"], r["published_at"] or ""), reverse=True)
    picked, seen_ev = [], set()
    for r in rows:
        ev = r["ev"]
        if ev in seen_ev:
            continue
        seen_ev.add(ev)
        picked.append(r)
        if len(picked) >= limit:
            break
    return picked


def _pick_carryover(store, today, days, limit, exclude_events, exclude_offline=True):
    """机制 ①: 近 days 天内超配额(overflow)的中/长半衰期 high 文章自动在头条空位顺延补位。"""
    if limit <= 0 or days <= 0:
        return []
    cutoff = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=int(days))).strftime("%Y-%m-%d")
    off_sql = " AND COALESCE(c.offline,0)=0" if exclude_offline else ""
    rows = [dict(r) for r in store.q(
        f"""SELECT i.id, i.published_at, i.meta_only, COALESCE(i.depth_level,'L2') depth_level,
                  COALESCE(i.event_id, i.id) ev, s.pinned, c.value_score, c.value_level, c.half_life,
                  COALESCE(c.prompt_version,'') prompt_version,
                  EXISTS(SELECT 1 FROM feedback f WHERE f.item_id=i.id AND COALESCE(f.revoked,0)=0 AND f.kind='move_up') has_move_up
           FROM placement p
           JOIN item i ON i.id=p.item_id
           JOIN card c ON c.item_id=i.id
           JOIN source s ON s.id=i.source_id
           WHERE p.tier='overflow' AND p.run_date < ? AND p.run_date >= ?
             AND c.value_level='high' AND c.half_life IN ('medium','long'){off_sql}
             AND i.is_rest=0 AND i.meta_only=0 AND COALESCE(i.depth_level,'L2')!='L0'
             AND NOT EXISTS (SELECT 1 FROM feedback f WHERE f.item_id=i.id AND COALESCE(f.revoked,0)=0 AND f.kind != 'move_up')
             AND COALESCE(i.event_id, i.id) NOT IN (
                 SELECT COALESCE(i2.event_id, i2.id) FROM placement p2 JOIN item i2 ON i2.id=p2.item_id WHERE p2.tier IN ('headline','secondary')
             )""",
        (today, cutoff),
    )]
    rows.sort(key=lambda r: (r["has_move_up"], scorer.sort_score(r), r["value_score"], r["published_at"] or ""), reverse=True)
    picked, seen_ev = [], set(exclude_events or ())
    for r in rows:
        ev = r["ev"]
        if ev in seen_ev:
            continue
        seen_ev.add(ev)
        picked.append(r)
        if len(picked) >= limit:
            break
    return picked


def run_window(store, annotator, window, use_samples=False, force=False, today=None, sources=None, w=None, sim=None):
    w = w or load_weights()
    sources = sources if sources is not None else load_sources()
    today = today or time.strftime("%Y-%m-%d")
    if not force and store.q("SELECT 1 FROM placement WHERE run_date=? AND window=? LIMIT 1", (today, window)):
        return {"skipped": True}
    store.sync_sources(sources)
    known_urls = store.existing_urls()
    texts, report = {}, {"failed": [], "new": 0, "annotate_failed": 0}

    bili_cache = {}
    for s in sources:
        if s["status"] != "enabled":
            continue
        ch_type = s["channel"]["type"]
        kind = s.get("kind", "video" if ch_type in ("youtube_rss", "bilibili_space") else "podcast" if ch_type == "podcast_rss" else "text")
        meta_only = ch_type in ("youtube_rss", "podcast_rss", "bilibili_space")
        is_rest = bool(s.get("rest", False))
        try:
            items = (fetcher.fetch_source(s, w, use_samples, skip_urls=known_urls, bili_cache=bili_cache)
                     if ch_type == "bilibili_space"
                     else fetcher.fetch_source(s, w, use_samples, skip_urls=known_urls))
            n = 0
            for it in items:
                text, h, mins = fetcher.item_fields(it)
                if store.hash_exists(h):
                    continue
                has_tr = bool(it.get("has_transcript"))
                item_meta_only = meta_only and not has_tr
                dl, dr = fetcher.classify_depth(kind, text, meta_only=item_meta_only, has_transcript=has_tr)
                iid = store.add_item(s["id"], it["url"], it["title"], it["published_at"], text, h, mins,
                                     kind=kind, meta_only=item_meta_only, is_rest=is_rest, depth_level=dl, depth_reason=dr)
                if iid:
                    texts[iid] = text
                    n += 1
            store.log_fetch(s["id"], True, None, n, today)
            report["new"] += n
        except Exception as e:  # noqa — 失败可见,不静默
            store.log_fetch(s["id"], False, str(e)[:300], 0, today)
            report["failed"].append((s["id"], str(e)))

    pending = store.q(
        "SELECT i.*, s.name sname, s.primary_domain pd, s.is_primary ip "
        "FROM item i JOIN source s ON s.id=i.source_id "
        "WHERE i.annotated=0 AND i.is_rest=0 ORDER BY i.published_at DESC")
    cap = w.get("max_annotate_per_run", 12)
    delay = w.get("annotate_delay", 0.0)
    few_shot = build_few_shot(store)
    report["deferred"] = max(0, len(pending) - cap)
    streak, newly_annotated = 0, []
    for n, r in enumerate(pending[:cap], 1):
        if n > 1 and delay > 0 and not getattr(annotator, "offline", False):
            time.sleep(delay)
        text = texts.get(r["id"]) or r["summary_text"] or ""
        _safe_print(f"  标注 {n}/{min(cap, len(pending))}: {r['title'][:40]}")
        try:
            annotate_one(store, annotator, r, text, w, few_shot=few_shot)
            newly_annotated.append(r["id"])
            streak = 0
        except Exception as e:
            err = str(e)[:200]
            store.x("UPDATE item SET ai_status='failed', ai_error=? WHERE id=?", (err, r["id"]))
            report["annotate_failed"] += 1
            report.setdefault("last_annotate_error", str(e))
            streak += 1
            if streak >= 3:
                report["aborted"] = "连续 3 次标注失败,已提前停止;稍后重跑即可继续"
                break
            continue

    if newly_annotated:
        merge.assign_events(store, newly_annotated, sim or _make_sim(annotator))
        _apply_multi_source_bonus(store, newly_annotated, w)

    cands = [dict(r) for r in store.q(
        "SELECT i.id, i.published_at, i.meta_only, i.depth_level, i.event_id, s.pinned, c.value_score, c.value_level, c.half_life, COALESCE(c.prompt_version,'') prompt_version "
        "FROM item i JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id WHERE i.assigned=0 AND i.is_rest=0")]
    reps, merged_ids = _dedup_by_event(store, cands)
    for mid in merged_ids:
        store.x("INSERT OR REPLACE INTO placement(item_id,run_date,window,tier,rank,slot_tag) VALUES(?,?,?,?,?,?)", (mid, today, window, "merged", 0, ""))
        store.x("UPDATE item SET assigned=1 WHERE id=?", (mid,))

    aw = active_windows(w)
    last_win = list(aw)[-1]
    is_last = (window == last_win)
    used = {r["tier"]: r["n"] for r in store.q(
        "SELECT tier, COUNT(*) n FROM placement WHERE run_date=? AND window=? GROUP BY tier", (today, window))}
    used_pinned = store.q(
        "SELECT COUNT(*) n FROM placement p JOIN item i ON i.id=p.item_id JOIN source s ON s.id=i.source_id "
        "WHERE p.run_date=? AND p.window=? AND p.tier='headline' AND s.pinned=1", (today, window))[0]["n"]
    used_classic = store.q(
        "SELECT COUNT(*) n FROM placement WHERE run_date=? AND window=? AND tier='headline' AND COALESCE(slot_tag,'')='classic'",
        (today, window))[0]["n"] if is_last else 0
    win_head = aw[window]["headlines"] if window in aw else w["windows"][window]["headlines"]
    rem_head = max(0, win_head - used.get("headline", 0))

    exclude_offline = not getattr(annotator, "offline", False)
    classic_heads = []
    if is_last and rem_head > 0:
        classic_quota = max(0, min(int(w.get("evening_classic_slots", 1)) - used_classic, rem_head))
        if classic_quota > 0:
            classic_heads = _pick_evening_classics(store, today, classic_quota, exclude_offline=exclude_offline)
            if classic_heads:
                c_ids = {c["id"] for c in classic_heads}
                c_evs = {c["ev"] for c in classic_heads}
                reps = [c for c in reps if c["id"] not in c_ids and (c["event_id"] or c["id"]) not in c_evs]
                rem_head -= len(classic_heads)

    w_rem = dict(w)
    w_rem.pop("active_windows", None)
    w_rem["windows"] = {k: (dict(v, headlines=rem_head) if k == window else dict(v)) for k, v in aw.items()}
    if window not in w_rem["windows"]:
        w_rem["windows"][window] = dict(w["windows"][window], headlines=rem_head)
    w_rem["secondary"] = max(0, w["secondary"] - used.get("secondary", 0))
    w_rem["max_pinned"] = max(0, w.get("max_pinned", 3) - used_pinned)

    heads, sec, over = scorer.select(reps, window, w_rem)
    carry_heads = []
    if (window == "morning" or is_last) and len(heads) < rem_head and int(w.get("carryover_days", 3)) > 0:
        exclude_evs = {c.get("ev") or c.get("event_id") or c["id"] for c in (classic_heads + heads + sec)}
        carry_heads = _pick_carryover(
            store, today, int(w.get("carryover_days", 3)), rem_head - len(heads),
            exclude_evs, exclude_offline=exclude_offline,
        )
        if carry_heads:
            carry_ids = {c["id"] for c in carry_heads}
            carry_evs = {c["ev"] for c in carry_heads}
            sec = [c for c in sec if c["id"] not in carry_ids and (c["event_id"] or c["id"]) not in carry_evs]
            over = [c for c in over if c["id"] not in carry_ids and (c["event_id"] or c["id"]) not in carry_evs]

    head_rank = used.get("headline", 0)
    for c, tag in ([(x, "") for x in heads] + [(x, "classic") for x in classic_heads] + [(x, "carryover") for x in carry_heads]):
        store.x("INSERT OR REPLACE INTO placement(item_id,run_date,window,tier,rank,slot_tag) VALUES(?,?,?,?,?,?)",
                (c["id"], today, window, "headline", head_rank, tag))
        store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
        head_rank += 1
    for tier, lst in (("secondary", sec), ("overflow", over)):
        base_rank = used.get(tier, 0)
        for rank, c in enumerate(lst):
            store.x("INSERT OR REPLACE INTO placement(item_id,run_date,window,tier,rank,slot_tag) VALUES(?,?,?,?,?,?)",
                    (c["id"], today, window, tier, base_rank + rank, ""))
            store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    for c in reps:
        if c["value_level"] == "low" or is_last:
            if not store.q("SELECT 1 FROM placement WHERE item_id=?", (c["id"],)):
                store.x("INSERT INTO placement(item_id,run_date,window,tier,rank,slot_tag) VALUES(?,?,?,?,?,?)",
                        (c["id"], today, "archive", "archive", 0, ""))
                store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    report.update(
        headlines=len(heads) + len(classic_heads) + len(carry_heads),
        classic=len(classic_heads),
        carryover=len(carry_heads),
        secondary=len(sec),
        overflow=len(over),
        merged=len(merged_ids),
    )
    store.purge_old_logs()
    return report


def is_http_url(url):
    try:
        p = urlparse((url or "").strip())
        return p.scheme.lower() in ("http", "https") and bool(p.netloc)
    except ValueError:
        return False


def submit_manual(store, annotator, url, title="", text="", window="morning", today=None, w=None, sim=None):
    """手动转发入口:抓不到正文则返回需要用户粘贴正文的提示;否则走同一套分级并入当前窗口。"""
    w = w or load_weights()
    today = today or time.strftime("%Y-%m-%d")
    url = (url or "").strip()
    title = (title or "").strip()
    text = (text or "").strip()
    if not url:
        return {"ok": False, "error": "请填写链接"}
    if not is_http_url(url):
        return {"ok": False, "error": "仅支持 http:// 或 https:// 链接"}
    if not text:
        try:
            art = fetcher.fetch_html_article(url)
            title = title or art["title"]
            text = art["text"]
        except Exception:
            text = ""
    if len(text) < 40:
        return {"ok": False, "need_text": True, "error": "无法自动获取正文（封闭平台或反爬限制），请粘贴正文后重新提交"}
    title = title or url
    store.x("INSERT OR IGNORE INTO source(id,name,status,primary_domain,is_primary,purpose,kind,is_rest,pinned) VALUES(?,?,?,?,?,?,?,?,?)",
            ("manual", "手动转发", "enabled", 3, 0, "research", "text", 0, 0))
    _, h, mins = fetcher.item_fields({"title": title, "text": text})
    dl, dr = fetcher.classify_depth("text", text, meta_only=False)
    iid = store.add_item("manual", url, title, time.strftime("%Y-%m-%dT%H:%M:%S"), text, h, mins,
                         kind="text", meta_only=False, is_rest=False, depth_level=dl, depth_reason=dr)
    if not iid:
        return {"ok": False, "error": "该链接已在库中，无需重复提交"}
    row = store.q("SELECT i.*, s.name sname, s.primary_domain pd, s.is_primary ip FROM item i JOIN source s ON s.id=i.source_id WHERE i.id=?", (iid,))[0]
    annotate_one(store, annotator, row, text, w, few_shot=build_few_shot(store))
    merge.assign_events(store, [iid], sim or _make_sim(annotator))
    _apply_multi_source_bonus(store, [iid], w)
    c = store.q("SELECT c.value_level FROM card c WHERE c.item_id=?", (iid,))[0]
    tier = "headline" if c["value_level"] == "high" else ("secondary" if c["value_level"] == "mid" else "archive")
    store.x("INSERT OR REPLACE INTO placement(item_id,run_date,window,tier,rank,slot_tag) VALUES(?,?,?,?,?,?)",
            (iid, today, window if tier != "archive" else "archive", tier, 0, ""))
    store.x("UPDATE item SET assigned=1 WHERE id=?", (iid,))
    return {"ok": True, "item_id": iid, "tier": tier, "value_level": c["value_level"]}
