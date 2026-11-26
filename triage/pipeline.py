import json
import time

from . import extractor, fetcher, merge, scorer
from .config import load_sources, load_weights

POS_KINDS = ("worth", "post_read_worth", "move_up")
NEG_KINDS = ("not_needed", "post_read_not")


def _make_sim(annotator):
    if not getattr(annotator, "offline", True) and hasattr(annotator, "client"):
        return merge.GeminiEmbedSim(annotator.client)
    return merge.LexicalSim()


def build_few_shot(store, max_pos=4, max_neg=4):
    """R20: 从近期有效纯文本(非L0)用户反馈自动抽取正负示例,避免无简介视频污染文本模型。"""
    rows = store.q(
        """SELECT f.kind, f.reason, i.title, s.name sname, COALESCE(c.conclusion, '') conclusion
           FROM feedback f
           JOIN item i ON i.id=f.item_id
           JOIN source s ON s.id=i.source_id
           LEFT JOIN card c ON c.item_id=i.id
           WHERE f.id IN (SELECT MAX(id) FROM feedback WHERE COALESCE(revoked,0)=0 GROUP BY item_id)
             AND i.kind = 'text' AND COALESCE(i.depth_level, 'L2') != 'L0'
           ORDER BY f.id DESC LIMIT 60""")
    pos, neg = [], []
    for r in rows:
        k = r["kind"]
        if k in POS_KINDS and len(pos) < max_pos:
            snippet = f"（{r['conclusion'][:50]}）" if r["conclusion"] else ""
            pos.append(f"- [{r['sname']}] {r['title']}{snippet}")
        elif k in NEG_KINDS and len(neg) < max_neg:
            rsn = f"原因:{r['reason']}" if r["reason"] else "没必要"
            neg.append(f"- [{r['sname']}] {r['title']}（{rsn}）")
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
    from .llm import PROMPT_VERSION
    a = annotator.annotate(r["sname"], r["title"], text, r["pd"], few_shot=few_shot)
    dl = r["depth_level"] if "depth_level" in r.keys() and r["depth_level"] else "L2"
    sc, lvl = scorer.score(a, bool(r["ip"]), w, depth_level=dl)
    bad = extractor.verify_numbers(a.conclusion, text)
    store.x(
        "INSERT OR REPLACE INTO card(item_id,domain,is_action,is_fact,half_life,value_score,value_level,"
        "conclusion,why,implication,numbers_json,number_warning,structural,emotional,offline,model_name,prompt_version,relevance,depth) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (r["id"], a.domain, int(a.is_action), int(a.is_fact), a.half_life, sc, lvl,
         a.conclusion, a.why, a.implication,
         json.dumps(extractor.key_figures(text), ensure_ascii=False), int(bool(bad)),
         int(a.structural), int(a.emotional), int(annotator.offline),
         getattr(annotator, "name", ""), PROMPT_VERSION, int(a.relevance), int(a.depth)))
    store.x("UPDATE item SET annotated=1, ai_status='ok', ai_error='' WHERE id=?", (r["id"],))
    return a


def _apply_multi_source_bonus(store, ids, w):
    """若某事件独立来源 >= 2, 给事件内条目加上多来源加分并重算等级。"""
    bonus = w.get("multi_source_bonus", 1.5)
    if not ids or not bonus:
        return
    evs = {r["event_id"] for r in store.q(
        f"SELECT DISTINCT COALESCE(event_id, id) event_id FROM item WHERE id IN ({','.join('?'*len(ids))})", tuple(ids))}
    for ev in evs:
        n, _ = merge.event_stats(store, ev)
        if n >= 2:
            for r in store.q(
                """SELECT c.item_id, c.value_score, c.domain, c.structural, c.emotional,
                          COALESCE(c.relevance,3) relevance, COALESCE(c.depth,3) depth,
                          COALESCE(i.depth_level,'L2') depth_level, s.is_primary
                   FROM item i JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id
                   WHERE COALESCE(i.event_id, i.id)=?""", (ev,)):
                new_sc, new_lvl, _ = scorer.breakdown(
                    r["domain"], bool(r["is_primary"]), bool(r["structural"]), bool(r["emotional"]), w,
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
        group.sort(key=lambda x: (not x["meta_only"] and x.get("depth_level") != "L0", x["value_score"], x["published_at"] or ""), reverse=True)
        if already:
            merged_ids.extend(x["id"] for x in group)
        else:
            reps.append(group[0])
            merged_ids.extend(x["id"] for x in group[1:])
    return reps, merged_ids


def run_window(store, annotator, window, use_samples=False, force=False, today=None, sources=None, w=None, sim=None):
    w = w or load_weights()
    sources = sources if sources is not None else load_sources()
    today = today or time.strftime("%Y-%m-%d")
    if not force and store.q("SELECT 1 FROM placement WHERE run_date=? AND window=? LIMIT 1", (today, window)):
        return {"skipped": True}
    store.sync_sources(sources)
    texts, report = {}, {"failed": [], "new": 0, "annotate_failed": 0}

    for s in sources:
        if s["status"] != "enabled":
            continue
        ch_type = s["channel"]["type"]
        kind = s.get("kind", "video" if ch_type == "youtube_rss" else "podcast" if ch_type == "podcast_rss" else "text")
        meta_only = ch_type in ("youtube_rss", "podcast_rss")
        is_rest = bool(s.get("rest", False))
        try:
            items = fetcher.fetch_source(s, w, use_samples)
            n = 0
            for it in items:
                text, h, mins = fetcher.item_fields(it)
                if store.hash_exists(h):
                    continue
                dl, dr = fetcher.classify_depth(kind, text, meta_only=meta_only)
                iid = store.add_item(s["id"], it["url"], it["title"], it["published_at"], text, h, mins,
                                     kind=kind, meta_only=meta_only, is_rest=is_rest, depth_level=dl, depth_reason=dr)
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
        print(f"  标注 {n}/{min(cap, len(pending))}: {r['title'][:40]}", flush=True)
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
        "SELECT i.id, i.published_at, i.meta_only, i.depth_level, i.event_id, s.pinned, c.value_score, c.value_level, c.half_life "
        "FROM item i JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id WHERE i.assigned=0 AND i.is_rest=0")]
    reps, merged_ids = _dedup_by_event(store, cands)
    for mid in merged_ids:
        store.x("INSERT OR REPLACE INTO placement VALUES(?,?,?,?,?)", (mid, today, window, "merged", 0))
        store.x("UPDATE item SET assigned=1 WHERE id=?", (mid,))

    used = {r["tier"]: r["n"] for r in store.q(
        "SELECT tier, COUNT(*) n FROM placement WHERE run_date=? AND window=? GROUP BY tier", (today, window))}
    used_pinned = store.q(
        "SELECT COUNT(*) n FROM placement p JOIN item i ON i.id=p.item_id JOIN source s ON s.id=i.source_id "
        "WHERE p.run_date=? AND p.window=? AND p.tier='headline' AND s.pinned=1", (today, window))[0]["n"]
    w_rem = dict(w)
    w_rem["windows"] = dict(w["windows"])
    w_rem["windows"][window] = dict(
        w["windows"][window], headlines=max(0, w["windows"][window]["headlines"] - used.get("headline", 0)))
    w_rem["secondary"] = max(0, w["secondary"] - used.get("secondary", 0))
    w_rem["max_pinned"] = max(0, w.get("max_pinned", 3) - used_pinned)

    heads, sec, over = scorer.select(reps, window, w_rem)
    for tier, lst in (("headline", heads), ("secondary", sec), ("overflow", over)):
        base_rank = used.get(tier, 0)
        for rank, c in enumerate(lst):
            store.x("INSERT OR REPLACE INTO placement VALUES(?,?,?,?,?)", (c["id"], today, window, tier, base_rank + rank))
            store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    for c in reps:
        if c["value_level"] == "low" or window == "evening":
            if not store.q("SELECT 1 FROM placement WHERE item_id=?", (c["id"],)):
                store.x("INSERT INTO placement VALUES(?,?,?,?,?)", (c["id"], today, "archive", "archive", 0))
                store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    report.update(headlines=len(heads), secondary=len(sec), overflow=len(over), merged=len(merged_ids))
    store.purge_old_logs()
    return report


def submit_manual(store, annotator, url, title="", text="", window="morning", today=None, w=None, sim=None):
    """手动转发入口:抓不到正文则返回需要用户粘贴正文的提示;否则走同一套分级并入当前窗口。"""
    w = w or load_weights()
    today = today or time.strftime("%Y-%m-%d")
    url = (url or "").strip()
    title = (title or "").strip()
    text = (text or "").strip()
    if not url:
        return {"ok": False, "error": "请填写链接"}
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
            ("manual", "手动转发", "enabled", 5, 0, "research", "text", 0, 0))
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
    store.x("INSERT OR REPLACE INTO placement VALUES(?,?,?,?,?)", (iid, today, window if tier != "archive" else "archive", tier, 0))
    store.x("UPDATE item SET assigned=1 WHERE id=?", (iid,))
    return {"ok": True, "item_id": iid, "tier": tier, "value_level": c["value_level"]}
