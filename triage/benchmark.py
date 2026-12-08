"""黄金评测集回归脚本:用用户已标注的真实历史数据在后台自动评估 Prompt/打分改动的精确率与召回率。"""
from concurrent.futures import ThreadPoolExecutor
import json
import time
from pathlib import Path

from . import report as report_mod, scorer
from .config import DATA_DIR, load_weights
from .llm import PROMPT_VERSION, make_annotator
from .pipeline import _safe_print


def load_golden(path=None):
    p = Path(path or DATA_DIR / "golden_set.json")
    return json.loads(p.read_text(encoding="utf-8"))


def run_benchmark(items, model_spec=None, w=None, annotator=None, delay=4.2):
    w = w or load_weights()
    ann = annotator or make_annotator(model_spec)
    pos_set = report_mod.POS
    pos_total = sum(1 for x in items if x["fk"] in pos_set)
    # 改前指标
    b_high = [x for x in items if x.get("lv") == "high"]
    b_tp = sum(1 for x in b_high if x["fk"] in pos_set)
    before = {
        "pred": len(b_high), "tp": b_tp,
        "precision": round(b_tp / len(b_high), 3) if b_high else 0.0,
        "recall": round(b_tp / pos_total, 3) if pos_total else 0.0,
    }
    # 顺序限速运行,避免触发免费层 RPM 429
    details = []
    for i, x in enumerate(items):
        if i > 0 and delay > 0 and not getattr(ann, "offline", False):
            time.sleep(delay)
        is_pos = x["fk"] in pos_set
        try:
            a = ann.annotate(x["sname"], x["title"], x.get("summary_text") or "", x["pd"])
            sc, lvl = scorer.score(a, w)
            _safe_print(f"  [{i+1:2}/{len(items)}] {lvl:4}/{sc:4} rel={a.relevance} dep={a.depth} | {'👍' if is_pos else '👎'} {x['title'][:34]}")
            details.append({
                "id": x["id"], "sname": x["sname"], "title": x["title"], "user_pos": is_pos, "fk": x["fk"],
                "old_lv": x.get("lv"), "old_sc": x.get("sc"),
                "new_lv": lvl, "new_sc": sc, "rel": a.relevance, "dep": a.depth,
                "ok": True,
            })
        except Exception as e:
            _safe_print(f"  [{i+1:2}/{len(items)}] FAIL | {x['title'][:34]}: {str(e)[:60]}")
            details.append({"id": x["id"], "sname": x["sname"], "title": x["title"], "user_pos": is_pos, "fk": x["fk"], "ok": False, "error": str(e)[:100]})
    a_pred = sum(1 for d in details if d["ok"] and d["new_lv"] == "high")
    a_tp = sum(1 for d in details if d["ok"] and d["new_lv"] == "high" and d["user_pos"])
    fail = sum(1 for d in details if not d["ok"])
    after = {
        "pred": a_pred, "tp": a_tp, "fail": fail,
        "precision": round(a_tp / a_pred, 3) if a_pred else 0.0,
        "recall": round(a_tp / pos_total, 3) if pos_total else 0.0,
    }
    return {"model": ann.name, "prompt_version": PROMPT_VERSION, "total": len(items), "pos_total": pos_total,
            "before": before, "after": after, "details": details}


def render_benchmark(res):
    b, a = res["before"], res["after"]
    out = [
        f"# 黄金评测集回归报告 · {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- 样本总数：{res['total']} 篇（用户正向 {res['pos_total']} 篇，负向 {res['total']-res['pos_total']} 篇）",
        f"- 评测模型：`{res['model']}` · Prompt：`{res['prompt_version']}`",
        "",
        "| 指标（以 `lv==high` 推上头条计） | 改前 | 改后 | 变化 |",
        "| --- | --- | --- | --- |",
        f"| 预测高价值条数 | {b['pred']} | {a['pred']} | {a['pred']-b['pred']:+d} |",
        f"| 命中好文数 (TP) | {b['tp']}/{res['pos_total']} | {a['tp']}/{res['pos_total']} | {a['tp']-b['tp']:+d} |",
        f"| **精确率 (Precision)** | {b['precision']:.1%} | **{a['precision']:.1%}** | {(a['precision']-b['precision'])*100:+.1f} pp |",
        f"| **召回率 (Recall)** | {b['recall']:.1%} | **{a['recall']:.1%}** | {(a['recall']-b['recall'])*100:+.1f} pp |",
        "",
        "## 逐条变化明细",
        "| 用户标注 | 改前 | 改后 (rel/dep) | 来源 | 标题 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for d in res["details"]:
        u = "👍 " + d.get("fk", "") if d["user_pos"] else "👎 " + d.get("fk", "")
        if not d["ok"]:
            out.append(f"| {u} | {d.get('old_lv')} | 失败 | {d['sname']} | {d['title'][:40]} |")
        else:
            out.append(f"| {u} | {d['old_lv']}({d['old_sc']}) | **{d['new_lv']}({d['new_sc']})** ({d['rel']}/{d['dep']}) | {d['sname']} | {d['title'][:40]} |")
    return "\n".join(out) + "\n"
