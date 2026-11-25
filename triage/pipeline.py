import json
import time

from . import extractor, fetcher, scorer
from .config import load_sources, load_weights


def run_window(store, annotator, window, use_samples=False, force=False, today=None, sources=None, w=None):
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
        try:
            items = fetcher.fetch_source(s, w, use_samples)
            n = 0
            for it in items:
                text, h, mins = fetcher.item_fields(it)
                if store.hash_exists(h):
                    continue
                iid = store.add_item(s["id"], it["url"], it["title"], it["published_at"], text, h, mins)
                if iid:
                    texts[iid] = text
                    n += 1
            store.log_fetch(s["id"], True, None, n, today)
            report["new"] += n
        except Exception as e:  # noqa — 失败可见,不静默
            store.log_fetch(s["id"], False, str(e)[:300], 0, today)
            report["failed"].append((s["id"], str(e)))

    # 标注尚未标注的条目
    pending = store.q("SELECT i.*, s.name sname, s.primary_domain pd, s.is_primary ip FROM item i JOIN source s ON s.id=i.source_id WHERE i.annotated=0 ORDER BY i.published_at DESC")
    cap = w.get("max_annotate_per_run", 12)
    report["deferred"] = max(0, len(pending) - cap)  # 超出本次上限,留待下次运行
    streak = 0
    for n, r in enumerate(pending[:cap], 1):
        text = texts.get(r["id"]) or r["summary_text"] or ""
        print(f"  标注 {n}/{min(cap, len(pending))}: {r['title'][:40]}", flush=True)
        try:
            a = annotator.annotate(r["sname"], r["title"], text, r["pd"])
            streak = 0
        except Exception as e:
            report["annotate_failed"] += 1
            report.setdefault("last_annotate_error", str(e))
            streak += 1
            if streak >= 3:  # 连续失败熔断,避免长时间空转
                report["aborted"] = "连续 3 次标注失败,已提前停止;稍后重跑即可继续"
                break
            continue
        sc, lvl = scorer.score(a, bool(r["ip"]), w)
        bad = extractor.verify_numbers(a.conclusion, text)
        store.x("INSERT OR REPLACE INTO card VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["id"], a.domain, int(a.is_action), int(a.is_fact), a.half_life, sc, lvl,
                 a.conclusion, a.why, a.implication,
                 json.dumps(extractor.key_figures(text), ensure_ascii=False), int(bool(bad)),
                 int(a.structural), int(a.emotional), int(annotator.offline)))
        store.x("UPDATE item SET annotated=1 WHERE id=?", (r["id"],))

    cands = [dict(r) for r in store.q(
        "SELECT i.id, i.published_at, c.value_score, c.value_level, c.half_life FROM item i JOIN card c ON c.item_id=i.id WHERE i.assigned=0")]
    if force:
        store.x("DELETE FROM placement WHERE run_date=? AND window=?", (today, window))
    heads, sec, over = scorer.select(cands, window, w)
    for tier, lst in (("headline", heads), ("secondary", sec), ("overflow", over)):
        for rank, c in enumerate(lst):
            store.x("INSERT OR REPLACE INTO placement VALUES(?,?,?,?,?)", (c["id"], today, window, tier, rank))
            store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    # 低价值直接归档;晚间窗口结束后剩余未入选者也归档(不顺延)
    for c in cands:
        if c["value_level"] == "low" or window == "evening":
            if not store.q("SELECT 1 FROM placement WHERE item_id=?", (c["id"],)):
                store.x("INSERT INTO placement VALUES(?,?,?,?,?)", (c["id"], today, "archive", "archive", 0))
                store.x("UPDATE item SET assigned=1 WHERE id=?", (c["id"],))
    report.update(headlines=len(heads), secondary=len(sec), overflow=len(over))
    store.purge_old_logs()
    return report
