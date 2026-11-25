"""程序抽取数字/日期,并校验模型结论中的数字是否出自原文(数字不得由模型改写)。"""
import re

NUM = re.compile(r"[$€£¥]?\d[\d,]*(?:\.\d+)?\s?(?:%|percent|billion|million|trillion|bn|万|亿|倍)?", re.I)
SENT = re.compile(r"(?<=[.!?。!?])\s+")


def _norm(s):
    return re.sub(r"[\s,]", "", s).lower()


def numbers_in(text):
    out = []
    for m in NUM.finditer(text or ""):
        tok = m.group(0).strip()
        digits = re.sub(r"\D", "", tok)
        if len(digits) >= 2 or "%" in tok:  # 忽略孤立个位数
            out.append(tok)
    return out


def key_figures(text, limit=4):
    """返回含数字的原文句子(原样),供卡片展示。"""
    res = []
    for s in SENT.split(text or ""):
        s = s.strip()
        if 20 <= len(s) <= 300 and numbers_in(s):
            res.append(s)
        if len(res) >= limit:
            break
    return res


def verify_numbers(conclusion, source_text):
    """结论中出现、却不在原文中的数字 -> 返回这些数字列表(空表示通过)。"""
    src = _norm(source_text)
    bad = []
    for n in numbers_in(conclusion):
        core = _norm(re.sub(r"[^\d.,%]", "", n)) or _norm(n)
        if core and core not in src:
            bad.append(n)
    return bad
