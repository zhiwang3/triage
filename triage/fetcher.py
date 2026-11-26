"""采集:仅官方公开渠道(RSS / 官网列表页 / YouTube RSS / 播客 RSS),不模拟登录、不绕过付费墙。"""
import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from .config import ROOT

UA = {"User-Agent": "Mozilla/5.0 (personal-triage-assistant; read-only)"}


def to_simplified(text):
    if not text:
        return text
    try:
        import zhconv
        return zhconv.convert(text, "zh-cn")
    except Exception:
        return text


def _clean(html):
    return to_simplified(re.sub(r"\n{3,}", "\n\n", BeautifulSoup(html or "", "html.parser").get_text("\n")).strip())


_LAST_REQ = {}


def _http(url, timeout=20, min_interval=1.2):
    """按域名限速 + 412/429 礼貌退避一次,绝不绕过反爬。"""
    host = urlparse(url).netloc
    gap = min_interval - (time.monotonic() - _LAST_REQ.get(host, 0.0))
    if gap > 0:
        time.sleep(gap)
    for attempt in range(2):
        _LAST_REQ[host] = time.monotonic()
        r = httpx.get(url, headers=UA, timeout=timeout, follow_redirects=True)
        if r.status_code in (412, 429) and attempt == 0:
            time.sleep(3.0)
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def _page_text(url):
    import trafilatura
    try:
        return trafilatura.extract(_http(url).text) or ""
    except Exception:
        return ""


def _read_minutes(text):
    n = len(text)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return max(1, round((cjk / 400) + ((n - cjk) / 5 / 220)))


def _hash(title):
    return hashlib.sha1(re.sub(r"\W", "", title.lower()).encode()).hexdigest()


def _entry_time(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def parse_feed_bytes(data, limit, max_age_days, now=None, fetch_page=True):
    feed = feedparser.parse(data)
    if feed.bozo and not feed.entries:
        raise ValueError(f"RSS 解析失败: {feed.bozo_exception}")
    now = now or datetime.now(timezone.utc)
    out = []
    for e in feed.entries:
        ts = _entry_time(e)
        if ts and max_age_days and now - ts > timedelta(days=max_age_days):
            continue
        body = ""
        if e.get("content"):
            body = _clean(e.content[0].value)
        summary = _clean(e.get("summary", "")) or _clean(e.get("media_description", ""))
        if len(body) < len(summary):
            body = summary
        link = e.get("link", "")
        if fetch_page and len(body) < 600 and link:
            body = _page_text(link) or body
        if not link or not e.get("title"):
            continue
        out.append({"url": link, "title": to_simplified(e.title.strip()), "text": to_simplified(body),
                    "published_at": ts.isoformat() if ts else None})
        if len(out) >= limit:
            break
    return out


def parse_html_list(list_html, ch, limit):
    soup = BeautifulSoup(list_html, "html.parser")
    pat = re.compile(ch["link_pattern"])
    seen, links = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        path = re.sub(r"^https?://[^/]+", "", href)
        if pat.match(path) and path not in seen:
            seen.add(path)
            links.append(urljoin(ch.get("base", ch["url"]), path))
    return links[:limit]


def fetch_html_article(url):
    import trafilatura
    html = _http(url).text
    soup = BeautifulSoup(html, "html.parser")
    og = soup.find("meta", property="og:title")
    title = (og["content"] if og and og.get("content") else (soup.title.string if soup.title else url)).strip()
    pub = soup.find("meta", property="article:published_time")
    text = trafilatura.extract(html) or ""
    return {"url": url, "title": to_simplified(title), "text": to_simplified(text),
            "published_at": pub["content"] if pub and pub.get("content") else None}


def fetch_source(src, w, use_samples=False):
    """返回条目列表;任何失败抛异常,由调用方记录(失败必须可见)。"""
    limit, age = w["per_source_limit"], w["max_age_days"]
    ch = src["channel"]
    ch_type = ch["type"]
    meta_only = ch_type in ("youtube_rss", "podcast_rss")
    if use_samples:
        data = (ROOT / src["sample"]).read_bytes()
        return parse_feed_bytes(data, limit, None, fetch_page=False)
    try:
        if ch_type in ("rss", "youtube_rss", "podcast_rss"):
            return parse_feed_bytes(_http(ch["url"]).content, limit, age, fetch_page=not meta_only)
        links = parse_html_list(_http(ch["url"]).text, ch, limit)
        if not links:
            raise ValueError("列表页未解析到文章链接(页面可能改版)")
        items = []
        for u in links:
            try:
                items.append(fetch_html_article(u))
            except Exception:
                continue
        if not items:
            raise ValueError("文章页全部抓取失败")
        return items
    except Exception:
        if src.get("fallback"):
            fb = src["fallback"]
            return parse_feed_bytes(_http(fb["url"]).content, limit, age, fetch_page=not meta_only)
        raise


def classify_depth(kind, text, meta_only=False):
    """R18 三级内容获取深度: L0 仅标题 / L1 标题+简介或导语 / L2 完整正文。"""
    n = len((text or "").strip())
    if n < 20:
        return ("L0", "UP主未填简介" if kind in ("video", "podcast") else "仅获取标题（无正文）")
    if meta_only or kind in ("video", "podcast"):
        return ("L1", "视频/播客仅标题与简介")
    if n < 260:
        return ("L1", "仅含简短导语/可能受付费墙限制")
    return ("L2", "完整正文")


def item_fields(it):
    return it["text"], _hash(it["title"]), _read_minutes(it["text"] or it["title"])
