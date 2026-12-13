"""规则打分、透明解释、对外无负分展示、分级与窗口选择(v3.2b: 原生0-100纯内容评分 + 兼容v3.1历史卡展示)。"""

from .config import active_windows


def breakdown(structural, emotional, w, independent_sources=1, relevance=3, depth=3, depth_level="L2"):
    """返回 (total_score, level, parts_list) 以便页面透明展示每一项加减分。"""
    if not isinstance(w, dict):
        raise TypeError(f"weights config w must be dict, got {type(w).__name__}")
    rw = w.get("relevance_weight", 14.0)
    dw = w.get("depth_weight", 6.0)
    rp = relevance * rw
    dp = depth * dw
    parts = [f"相关度({relevance}/5) +{rp:g}", f"密度({depth}/5) +{dp:g}"]

    sp = w.get("structural_bonus", 10.0) if structural else 0.0
    if sp:
        parts.append(f"结构性转折 +{sp:g}")
    mp = w.get("multi_source_bonus", 4.0) if independent_sources >= 2 else 0.0
    if mp:
        parts.append(f"多源覆盖({independent_sources}) +{mp:g}")
    ep = w.get("emotional_penalty", 15.0) if emotional else 0.0
    if ep:
        parts.append(f"情绪化 -{ep:g}")

    raw = max(0.0, min(100.0, round(rp + dp + sp + mp - ep, 1)))
    if relevance <= 1 or depth <= 1 or (relevance == 2 and depth <= 2):
        parts.append("低相关/低密度降级")
        return min(raw, 45.0), "low", parts
    if relevance == 2 and depth >= 3 and not emotional:
        parts.append("背景参考保护(进二级)")
        return max(50.0, min(raw, 64.0)), "mid", parts

    hi = w["level"]["high"]
    mi = w["level"]["mid"]
    level = "high" if raw >= hi else ("mid" if raw >= mi else "low")
    if depth_level == "L0" and level == "high":
        # R18: 仅标题内容信息不足,不得给高价值分
        parts.append("L0仅标题(不给高价值)")
        return min(raw, 74.0), "mid", parts
    return raw, level, parts


def display_score(raw_score, level, prompt_version=""):
    """v3.2b 原生 0-100 展示分; 对历史 v3.1/v3.0(-2.5..14.5)卡片保留旧版平滑映射以兼容展示。"""
    if raw_score is None:
        return None
    if str(prompt_version or "").startswith("v3.2") or raw_score > 20:
        return max(5, min(99, round(raw_score)))
    if level == "low":
        return max(5, min(45, round(25 + raw_score * 8)))
    if level == "mid":
        return max(50, min(74, round(50 + (raw_score - 2.5) * 10)))
    if level == "high":
        return max(75, min(99, round(75 + (raw_score - 5.0) * 3)))
    return max(0, min(100, round(raw_score * 10)))


def sort_score(c):
    """混合新旧版本卡片排序时统一使用 0-100 展示分尺度比较。"""
    s = display_score(c.get("value_score"), c.get("value_level"), c.get("prompt_version") or "")
    return s if s is not None else 0


def score(ann, w, independent_sources=1, depth_level="L2"):
    total, level, _ = breakdown(
        ann.structural, ann.emotional, w,
        independent_sources=independent_sources,
        relevance=getattr(ann, "relevance", 3),
        depth=getattr(ann, "depth", 3),
        depth_level=depth_level,
    )
    return total, level


def eligible(window, level, half_life, pinned=False, is_last_window=False):
    """分级矩阵: 高价值内容(含长半衰期深度好文)可直接进早间/每日精选。"""
    if pinned:
        return True
    if level == "low":
        return False
    if is_last_window or window == "evening":
        return True
    if window == "morning":
        return level == "high" or (level == "mid" and half_life == "medium")
    if window == "noon":
        return level == "high" and half_life == "short"
    return False


def select(cands, window, w):
    """cands: dict 列表(含 value_score,published_at,value_level,half_life,可选 meta_only, depth_level, pinned)。
    pinned=True 最多 3 个且计入头条配额;
    meta_only 或 depth_level=='L0'(仅标题)且未置顶时默认不进头条,只进二级或折叠。
    返回 (headlines, secondary, overflow)。
    """
    aw = active_windows(w)
    is_last = (window == list(aw)[-1]) if window in aw else (window == "evening")
    pool = [c for c in cands if eligible(window, c["value_level"], c["half_life"], bool(c.get("pinned")), is_last_window=is_last)]
    pool.sort(key=lambda c: (bool(c.get("pinned")), sort_score(c), c["value_score"], c["published_at"] or ""), reverse=True)
    n_head = aw[window]["headlines"] if window in aw else w["windows"][window]["headlines"]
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
