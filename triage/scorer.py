"""规则打分、分级与窗口选择(需求 4.3 / 8.1-8.4 / 二阶段视频仅元数据降级)。"""


def score(ann, is_primary, w, independent_sources=1):
    s = w["domain_weight"].get(ann.domain, 1.0)
    s += w["focus_bonus"].get(ann.domain, 0.0)
    s += w["primary_bonus"] if is_primary else 0
    s += w["structural_bonus"] if ann.structural else 0
    if independent_sources >= 2:
        s += w.get("multi_source_bonus", 1.5)
    s -= w["emotional_penalty"] if ann.emotional else 0
    level = "high" if s >= w["level"]["high"] else "mid" if s >= w["level"]["mid"] else "low"
    return round(s, 2), level


def eligible(window, level, half_life):
    """分级矩阵:价值 x 半衰期 -> 可进入的窗口。low 归档。"""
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
    """cands: dict 列表(含 value_score,published_at,value_level,half_life,可选 meta_only)。
    meta_only(仅标题与简介的视频/播客)默认不进头条,只进二级或折叠。
    返回 (headlines, secondary, overflow)。
    """
    pool = [c for c in cands if eligible(window, c["value_level"], c["half_life"])]
    pool.sort(key=lambda c: (c["value_score"], c["published_at"] or ""), reverse=True)
    n_head = w["windows"][window]["headlines"]
    heads, rest = [], []
    for c in pool:
        if not c.get("meta_only") and len(heads) < n_head:
            heads.append(c)
        else:
            rest.append(c)
    sec = rest[:w["secondary"]]
    overflow = rest[w["secondary"]:]
    return heads, sec, overflow
