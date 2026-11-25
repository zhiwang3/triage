"""信息源价值评估报告:只提供数据,是否信任系统的判断由 PM 决定。"""
import time
from collections import Counter

POS = {"worth", "post_read_worth", "move_up"}
NEG = {"not_needed", "post_read_not"}
MIN_SAMPLE = 10  # 单个来源有反馈的条目少于该值,不下结论


def build(store):
    rows = []
    for s in store.q("SELECT * FROM source WHERE is_rest=0 ORDER BY name"):
        items = store.q(
            """SELECT i.id, c.domain, c.half_life, c.value_level, p.tier FROM item i
               LEFT JOIN card c ON c.item_id=i.id LEFT JOIN placement p ON p.item_id=i.id
               WHERE i.source_id=?""", (s["id"],))
        cards = [r for r in items if r["value_level"]]
        fb = {}
        for r in store.q(
            "SELECT f.item_id, f.kind FROM feedback f JOIN item i ON i.id=f.item_id "
            "WHERE i.source_id=? AND COALESCE(f.revoked,0)=0 ORDER BY f.id", (s["id"],)):
            fb.setdefault(r["item_id"], []).append(r["kind"])  # 同一条取最后一次有效反馈
        verdict = {}
        for iid, kinds in fb.items():
            last = [k for k in kinds if k in POS | NEG]
            if last:
                verdict[iid] = last[-1] in POS
        level = {r["id"]: r["value_level"] for r in cards}
        agree = total = 0
        pinned = bool(s["pinned"]) if "pinned" in s.keys() else False
        if not pinned:  # 置顶来源不计入 AI 值得率/一致率,避免污染评估
            for iid, positive in verdict.items():
                lv = level.get(iid)
                if lv is None:
                    continue
                total += 1
                agree += int((lv == "high") == positive)
        heads = sum(1 for r in cards if r["tier"] == "headline")
        rows.append({
            "name": s["name"], "kind": s["kind"], "status": s["status"], "pinned": pinned,
            "items": len(items), "cards": len(cards),
            "levels": dict(Counter(r["value_level"] for r in cards)),
            "half_life": dict(Counter(r["half_life"] for r in cards)),
            "domains": dict(Counter(r["domain"] for r in cards)),
            "headline_ratio": (heads / len(cards)) if cards else None,
            "fb_pos": sum(1 for v in verdict.values() if v), "fb_neg": sum(1 for v in verdict.values() if not v),
            "fb_n": total, "agree": agree,
        })
    return rows


def render(rows):
    out = [f"# 信息源价值评估报告 · {time.strftime('%Y-%m-%d')}", "",
           "> 只提供数据。反馈样本不足的来源不下结论;“一致率”= 系统判高价值且你点“值得”,或系统判中/低价值且你点“没必要”,占有反馈条目的比例。",
           "> 局限:低价值内容被归档不展示,基本没有反馈,所以一致率主要反映“系统判高价值的准不准”。", "",
           "| 来源 | 类型 | 条目 | 价值(高/中/低) | 入选头条比例 | 反馈(值得/没必要) | 一致率 | 结论 |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lv = r["levels"]
        hr = "—" if r["headline_ratio"] is None else f"{r['headline_ratio']:.0%}"
        if r.get("pinned"):
            ag, concl = "—", "置顶来源(不计入一致率)"
        elif r["fb_n"] >= MIN_SAMPLE:
            rate = r["agree"] / r["fb_n"]
            ag, concl = f"{rate:.0%}", "可参考"
        else:
            ag, concl = (f"{r['agree']}/{r['fb_n']}" if r["fb_n"] else "—"), f"样本不足(<{MIN_SAMPLE}),不下结论"
        out.append(f"| {r['name']} | {r['kind']} | {r['items']} | {lv.get('high',0)}/{lv.get('mid',0)}/{lv.get('low',0)} | {hr} | "
                   f"{r['fb_pos']}/{r['fb_neg']} | {ag} | {concl} |")
    return "\n".join(out) + "\n"
