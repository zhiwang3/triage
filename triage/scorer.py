"""规则打分、透明解释、分级与窗口选择(需求 4.3 / 8.1-8.4 / 二阶段降级 / 2.5 置顶与透明拆解)。"""


def breakdown(domain, is_primary, structural, emotional, w, independent_sources=1):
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
    ep = w["emotional_penalty"] if emotional else 0.0
    if ep:
        parts.append(f"情绪化 -{ep:g}")
    total = round(dw + fb + pb + sb + mb - ep, 2)
    level = "high" if total >= w["level"]["high"] else "mid" if total >= w["level"]["mid"] else "low"
    return total, level, parts


def score(ann, is_primary, w, independent_sources=1):
    total, level, _ = breakdown(ann.domain, is_primary, ann.structural, ann.emotional, w, independent_sources)
    return total, level


def eligible(window, level, half_life, pinned=False):
    """分级矩阵:价值 x 半衰期 -> 可进入的窗口。low 归档(置顶博主除外)。"""
    if pinned:
        return True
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
    """cands: dict 列表(含 value_score,published_at,value_level,half_life,可选 meta_only, pinned)。
    pinned=True 的博主强制优先进头条;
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
