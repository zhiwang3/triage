"""多模型对比评测:用同一批真实文章 + 同一套 Prompt 对比不同模型的耗时、摘要质量与反馈一致率。"""
import time

from . import extractor, report as report_mod, scorer
from .config import load_weights
from .llm import make_annotator


def select_eval_items(store, limit=8):
    """优先抽样已有用户反馈的非休息区条目,不足再补最近条目。"""
    rows = store.q(
        """SELECT i.id, i.title, i.summary_text, s.name sname, s.primary_domain pd, s.is_primary ip,
                  (SELECT f.kind FROM feedback f WHERE f.item_id=i.id AND COALESCE(f.revoked,0)=0 ORDER BY f.id DESC LIMIT 1) fb_kind
           FROM item i JOIN source s ON s.id=i.source_id
           WHERE i.is_rest=0
           ORDER BY (fb_kind IS NOT NULL) DESC, i.id DESC LIMIT ?""", (int(limit),))
    return [dict(r) for r in rows]


def run_eval(store, model_specs, limit=8, w=None, annotators=None):
    w = w or load_weights()
    items = select_eval_items(store, limit)
    if not items:
        return {"items": [], "results": {}, "summary": []}
    anns = annotators or [make_annotator(m) for m in model_specs]
    results = {a.name: [] for a in anns}
    summary = []
    for a in anns:
        ok = fail = num_warn = fb_n = fb_agree = 0
        t0 = time.perf_counter()
        for it in items:
            s0 = time.perf_counter()
            try:
                ann = a.annotate(it["sname"], it["title"], it["summary_text"] or "", it["pd"])
                sc, lvl = scorer.score(ann, bool(it["ip"]), w)
                bad = extractor.verify_numbers(ann.conclusion, it["summary_text"] or "")
                if bad:
                    num_warn += 1
                ok += 1
                if it["fb_kind"] in report_mod.POS | report_mod.NEG:
                    fb_n += 1
                    fb_agree += int((lvl == "high") == (it["fb_kind"] in report_mod.POS))
                results[a.name].append({
                    "item_id": it["id"], "title": it["title"], "ok": True,
                    "sec": round(time.perf_counter() - s0, 2),
                    "score": sc, "level": lvl, "half_life": ann.half_life,
                    "conclusion": ann.conclusion, "why": ann.why, "implication": ann.implication,
                    "num_warn": bool(bad),
                })
            except Exception as e:
                fail += 1
                results[a.name].append({"item_id": it["id"], "title": it["title"], "ok": False, "error": str(e)[:120]})
        elapsed = round(time.perf_counter() - t0, 2)
        summary.append({
            "model": a.name, "ok": ok, "fail": fail, "elapsed": elapsed,
            "avg_sec": round(elapsed / len(items), 2), "num_warn": num_warn,
            "fb_agree": fb_agree, "fb_n": fb_n,
        })
    return {"items": items, "results": results, "summary": summary}


def render_eval(data):
    out = [f"# 多模型对比评测报告 · {time.strftime('%Y-%m-%d')}", "",
           f"样本数：{len(data['items'])} 篇（优先抽取已有你真实反馈的文章）。", "",
           "## 1. 综合指标对比", "",
           "| 模型 | 成功/失败 | 总耗时(s) | 篇均耗时(s) | 数字核对告警 | 反馈一致率 |",
           "| --- | --- | --- | --- | --- | --- |"]
    for s in data["summary"]:
        ag = f"{s['fb_agree']}/{s['fb_n']} ({s['fb_agree']/s['fb_n']:.0%})" if s["fb_n"] else "无反馈样本"
        out.append(f"| {s['model']} | {s['ok']}/{s['fail']} | {s['elapsed']} | {s['avg_sec']} | {s['num_warn']} | {ag} |")
    out += ["", "## 2. 逐篇结论与理由对照", ""]
    for idx, it in enumerate(data["items"], 1):
        fb_tag = f" · 你的历史反馈：`{it['fb_kind']}`" if it["fb_kind"] else ""
        out.append(f"### {idx}. {it['title']}（{it['sname']}{fb_tag}）")
        for m, lst in data["results"].items():
            r = lst[idx - 1]
            if not r["ok"]:
                out.append(f"- **{m}**：失败（{r['error']}）")
            else:
                out.append(f"- **{m}**（{r['level']}/{r['score']} · {r['half_life']} · {r['sec']}s）")
                out.append(f"  - 结论：{r['conclusion']}")
                out.append(f"  - 理由：{r['why']}")
                out.append(f"  - 含义：{r['implication']}")
        out.append("")
    return "\n".join(out)
