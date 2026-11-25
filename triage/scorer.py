"""规则打分、分级与窗口选择(需求 4.3 / 8.1-8.4)。"""


def score(ann, is_primary, w):
    s = w["domain_weight"].get(ann.domain, 1.0)
    s += w["focus_bonus"].get(ann.domain, 0.0)
    s += w["primary_bonus"] if is_primary else 0
    s += w["structural_bonus"] if ann.structural else 0
    s -= w["emotional_penalty"] if ann.emotional else 0
    level = "high" if s >= w["level"]["high"] else "mid" if s >= w["level"]["mid"] else "low"
    return round(s, 2), level


def eligible(window, level, half_life):
    """分级矩阵:价值 x 半衰期 -> 可进入的窗口。low 归档。第一阶段无周页,长半衰期高价值进晚间深读。"""
    if level == "low":
        return False
    if window == "morning":
        return half_life in ("short", "medium") and level in ("high", "mid") and not (level == "mid" and half_life == "short")
    if window == "noon":
        return level == "high" and half_life == "short"
    if window == "evening":
        return True  # 晚间兜底:非低价值内容(含中价值短半衰期,压缩为二级一行)
    return False


def select(cands, window, w):
    """cands: dict 列表(含 value_score,published_at,level,half_life)。返回 (headlines, secondary, overflow_n, archived_ids)。"""
    pool = [c for c in cands if eligible(window, c["value_level"], c["half_life"])]
    pool.sort(key=lambda c: (c["value_score"], c["published_at"] or ""), reverse=True)
    n_head = w["windows"][window]["headlines"]
    heads = pool[:n_head]
    sec = pool[n_head:n_head + w["secondary"]]
    overflow = pool[n_head + w["secondary"]:]
    return heads, sec, overflow
