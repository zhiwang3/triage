"""规则打分、透明解释、对外无负分展示、分级与窗口选择(v3.1: R18 L0限制 + R19 0-100展示分)。"""


def breakdown(domain, is_primary, structural, emotional, w, independent_sources=1, relevance=3, depth=3, depth_level="L2"):
    """返回 (total_score, level, parts_list) 以便页面透明展示每一项加减分。"""
    parts = []
    dw = w["domain_weight"].get(domain, 1.0)
    parts.append(f"领域基础 {dw:g}")
    fb = w["focus_bonus"].get(domain, 0.0)
    if fb:
        parts.append(f"近期焦点 +{fb:g}")
    pb = w["primary_bonus"] if is_primary else 0.0
    if pb:
        parts.append(f"一手来源 +{pb:g}")
    sb = w["structural_bonus"] if structural else 0.0
    if sb:
        parts.append(f"结构性事件 +{sb:g}")
    mb = w.get("multi_source_bonus", 1.5) if independent_sources >= 2 else 0.0
    if mb:
        parts.append(f"多源覆盖({independent_sources}) +{mb:g}")
    rd = (relevance - 3) * 1.5
    if rd:
        parts.append(f"内容相关度({relevance}/5) {rd:+g}")
    dd = (depth - 3) * 1.0
    if dd:
        parts.append(f"内容深度({depth}/5) {dd:+g}")
    ep = w["emotional_penalty"] if emotional else 0.0
    if ep:
        parts.append(f"情绪化 -{ep:g}")
    total = round(dw + fb + pb + sb + mb + rd + dd - ep, 2)
    if relevance <= 2 or depth <= 2:
        parts.append("一票降级(低相关/太浅)")
        return min(total, 2.0), "low", parts
    level = "high" if total >= w["level"]["high"] else "mid" if total >= w["level"]["mid"] else "low"
    if depth_level == "L0" and level == "high":
        # R18: 仅标题内容信息不足,不得给高价值分
        level = "mid"
        parts.append("L0仅标题(不给高价值)")
    return total, level, parts


def display_score(raw_score, level):
    """R19: 内部保留原始分排序,对外映射为 0-100 正整数推荐指数,绝不显示负分。"""
    if raw_score is None:
        return None
    if level == "low":
        return max(5, min(45, round(25 + raw_score * 8)))
    if level == "mid":
        return max(50, min(74, round(50 + (raw_score - 2.5) * 10)))
    if level == "high":
        return max(75, min(99, round(75 + (raw_score - 5.0) * 3)))
    return max(0, min(100, round(raw_score * 10)))


def score(ann, is_primary, w, independent_sources=1, depth_level="L2"):
    total, level, _ = breakdown(
        ann.domain, is_primary, ann.structural, ann.emotional, w,
        independent_sources=independent_sources,
        relevance=getattr(ann, "relevance", 3), depth=getattr(ann, "depth", 3),
        depth_level=depth_level)
    return total, level


def eligible(window, level, half_life, pinned=False):
    """分级矩阵: 高价值内容(含长半衰期深度好文)可直接进早间/每日精选。"""
    if pinned:
        return True
    if level == "low":
        return False
    if window == "morning":
        return level == "high" or (level == "mid" and half_life == "medium")
    if window == "noon":
        return level == "high" and half_life == "short"
    if window == "evening":
        return True
    return False


def select(cands, window, w):
    """cands: dict 列表(含 value_score,published_at,value_level,half_life,可选 meta_only, depth_level, pinned)。
    pinned=True 最多 3 个且计入头条配额;
    meta_only 或 depth_level=='L0'(仅标题)且未置顶时默认不进头条,只进二级或折叠。
    返回 (headlines, secondary, overflow)。
    """
    pool = [c for c in cands if eligible(window, c["value_level"], c["half_life"], bool(c.get("pinned")))]
    pool.sort(key=lambda c: (bool(c.get("pinned")), c["value_score"], c["published_at"] or ""), reverse=True)
    n_head = w["windows"][window]["headlines"]
    max_pinned = w.get("max_pinned", 3)
    heads, rest, pinned_used = [], [], 0
    for c in pool:
        limited = bool(c.get("meta_only")) or c.get("depth_level") == "L0"
        if len(heads) < n_head and c.get("pinned") and pinned_used < max_pinned:
            heads.append(c)
            pinned_used += 1
        elif len(heads) < n_head and not limited and not c.get("pinned"):
            heads.append(c)
        else:
            rest.append(c)
    sec = rest[:w["secondary"]]
    overflow = rest[w["secondary"]:]
    return heads, sec, overflow
