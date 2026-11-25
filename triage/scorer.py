"""规则打分、透明解释、分级与窗口选择(v3.0: 引入内容相关度/深度一票降级 + 放开高价值长文入每日精选)。"""


def breakdown(domain, is_primary, structural, emotional, w, independent_sources=1, relevance=3, depth=3):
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
        # 一票降级: 低相关或浅内容(如基础物理生物论文、公关演讲、付费墙残缺)不得进入高/中价值
        parts.append("一票降级(低相关/太浅)")
        return min(total, 2.0), "low", parts
    level = "high" if total >= w["level"]["high"] else "mid" if total >= w["level"]["mid"] else "low"
    return total, level, parts


def score(ann, is_primary, w, independent_sources=1):
    total, level, _ = breakdown(
        ann.domain, is_primary, ann.structural, ann.emotional, w,
        independent_sources=independent_sources,
        relevance=getattr(ann, "relevance", 3), depth=getattr(ann, "depth", 3))
    return total, level


def eligible(window, level, half_life, pinned=False):
    """分级矩阵: 高价值内容(含长半衰期深度好文)可直接进早间/每日精选,不再被卡在窗口外。"""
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
    """cands: dict 列表(含 value_score,published_at,value_level,half_life,可选 meta_only, pinned)。
    pinned=True 最多 3 个且计入头条配额;
    meta_only(仅标题与简介的视频/播客)且未置顶时默认不进头条,只进二级或折叠。
    返回 (headlines, secondary, overflow)。
    """
    pool = [c for c in cands if eligible(window, c["value_level"], c["half_life"], bool(c.get("pinned")))]
    pool.sort(key=lambda c: (bool(c.get("pinned")), c["value_score"], c["published_at"] or ""), reverse=True)
    n_head = w["windows"][window]["headlines"]
    max_pinned = w.get("max_pinned", 3)
    heads, rest, pinned_used = [], [], 0
    for c in pool:
        if len(heads) < n_head and c.get("pinned") and pinned_used < max_pinned:
            heads.append(c)
            pinned_used += 1
        elif len(heads) < n_head and not c.get("meta_only") and not c.get("pinned"):
            heads.append(c)
        else:
            rest.append(c)
    sec = rest[:w["secondary"]]
    overflow = rest[w["secondary"]:]
    return heads, sec, overflow
