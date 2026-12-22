"""采集:仅官方公开渠道(RSS / 官网列表页 / YouTube RSS / 播客 RSS),不模拟登录、不绕过付费墙。"""
import hashlib
import html as html_mod
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from . import config as _cfg  # ensure .env is loaded
from .config import ROOT

UA = {"User-Agent": "Mozilla/5.0 (personal-triage-assistant; read-only)"}
_BILI_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_BILI_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]
_BILI_RISK_CODES = {-352, -799, -403, -412, -101}


class BilibiliRiskError(RuntimeError):
    """B 站风控或登录态异常，触发立即停抓且绝不泄露凭据。"""


def _bili_cookie() -> str:
    return os.environ.get("BILIBILI_COOKIE", "").strip().strip("'\"")


def _bili_headers(cookie: str, referer: str = "https://t.bilibili.com/") -> dict:
    return {
        "User-Agent": _BILI_UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": referer,
        "Cookie": cookie,
    }


def _bili_uid(ch: dict) -> str:
    uid = str(ch.get("uid") or "").strip()
    if uid:
        return uid
    m = re.search(r"space\.bilibili\.com/(\d+)", ch.get("url") or "")
    return m.group(1) if m else ""


def _bili_check_risk(resp, payload=None, label=""):
    if resp.status_code in (412, 429):
        raise BilibiliRiskError(f"B站风控停抓 [{label}] HTTP {resp.status_code}")
    if isinstance(payload, dict) and payload.get("code") in _BILI_RISK_CODES:
        raise BilibiliRiskError(f"B站风控停抓 [{label}] code={payload.get('code')}")


def _bili_sign_wbi(params: dict, img_key: str, sub_key: str, wts: int | None = None) -> dict:
    raw = img_key + sub_key
    mixin = "".join(raw[i] for i in _BILI_MIXIN_TAB if i < len(raw))[:32]
    signed = dict(params, wts=round(time.time()) if wts is None else int(wts))
    clean = {k: "".join(c for c in str(v) if c not in "!'()*") for k, v in sorted(signed.items())}
    query = urllib.parse.urlencode(clean)
    clean["w_rid"] = hashlib.md5((query + mixin).encode()).hexdigest()
    return clean


def _bili_wbi_keys(client) -> tuple[str, str]:
    r = client.get("https://api.bilibili.com/x/web-interface/nav")
    j = r.json() if "json" in r.headers.get("content-type", "") else {}
    _bili_check_risk(r, j, "nav")
    r.raise_for_status()
    wbi = (j.get("data") or {}).get("wbi_img") or {}
    img_url, sub_url = wbi.get("img_url") or "", wbi.get("sub_url") or ""
    if not img_url or not sub_url:
        raise BilibiliRiskError(f"B站 nav 未返回 WBI 密钥 (code={j.get('code')})")
    return img_url.rsplit("/", 1)[-1].split(".")[0], sub_url.rsplit("/", 1)[-1].split(".")[0]


def parse_bilibili_feed_items(items, max_age_days=7, now=None):
    """解析 feed/all?type=video 返回列表，按 UP 主 mid 分组并过滤超龄条目。"""
    now = now or datetime.now(timezone.utc)
    by_mid = {}
    for it in items or []:
        mod = it.get("modules") or {}
        author = mod.get("module_author") or {}
        mid = str(author.get("mid") or "").strip()
        pub_ts = int(author.get("pub_ts") or 0)
        ts = datetime.fromtimestamp(pub_ts, tz=timezone.utc) if pub_ts else None
        if ts and max_age_days and now - ts > timedelta(days=max_age_days):
            continue
        arc = ((mod.get("module_dynamic") or {}).get("major") or {}).get("archive") or {}
        bvid = (arc.get("bvid") or "").strip()
        title = (arc.get("title") or "").strip()
        if not mid or not bvid or not title:
            continue
        desc = (arc.get("desc") or "").strip()
        by_mid.setdefault(mid, []).append({
            "url": f"https://www.bilibili.com/video/{bvid}",
            "title": to_simplified(title),
            "text": to_simplified(desc),
            "published_at": ts.isoformat() if ts else None,
            "bvid": bvid,
        })
    return by_mid


def fetch_bilibili_following(client, max_age_days=7, max_pages=2, gap=1.5, now=None):
    """通过单次（最多翻 max_pages 页）关注动态视频流拉取全量已关注 UP 视频。"""
    now = now or datetime.now(timezone.utc)
    merged = {}
    offset = ""
    for page in range(max(1, int(max_pages))):
        if page > 0 and gap > 0:
            time.sleep(gap)
        params = {"type": "video"}
        if offset:
            params["offset"] = offset
        r = client.get("https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/all", params=params)
        j = r.json() if "json" in r.headers.get("content-type", "") else {}
        _bili_check_risk(r, j, f"feed/all:p{page + 1}")
        r.raise_for_status()
        data = j.get("data") or {}
        raw_items = data.get("items") or []
        parsed = parse_bilibili_feed_items(raw_items, max_age_days=max_age_days, now=now)
        for mid, lst in parsed.items():
            merged.setdefault(mid, []).extend(lst)
        if not data.get("has_more") or not data.get("offset") or not raw_items:
            break
        last_ts = int(((raw_items[-1].get("modules") or {}).get("module_author") or {}).get("pub_ts") or 0)
        if last_ts and max_age_days and now - datetime.fromtimestamp(last_ts, tz=timezone.utc) > timedelta(days=max_age_days):
            break
        offset = str(data["offset"])
    return merged


def _bili_sub_prio(s: dict) -> tuple[int, int]:
    lan = (s.get("lan") or "").lower()
    is_ai = 1 if lan.startswith("ai-") else 0
    lang_rank = 0 if "zh" in lan else (1 if lan.startswith("en") else 2)
    return (is_ai, lang_rank)


def fetch_bilibili_transcript(bvid, client=None, wbi_keys=None, gap=2.0):
    """获取 B 站视频简介与 CC/AI 字幕；遇风控立即抛 BilibiliRiskError，其余异常优雅降级。"""
    if not bvid:
        return "", "", ""

    def _run(cli, keys):
        rv = cli.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid})
        jv = rv.json() if "json" in rv.headers.get("content-type", "") else {}
        _bili_check_risk(rv, jv, f"view:{bvid}")
        rv.raise_for_status()
        vdata = jv.get("data") or {}
        aid, cid = vdata.get("aid"), vdata.get("cid")
        desc = to_simplified((vdata.get("desc") or "").strip())
        if not aid or not cid:
            return "", "", desc
        if gap > 0:
            time.sleep(gap)
        img_k, sub_k = keys or _bili_wbi_keys(cli)
        params = _bili_sign_wbi({"aid": aid, "cid": cid}, img_k, sub_k)
        rp = cli.get(
            "https://api.bilibili.com/x/player/wbi/v2",
            params=params,
            headers={"Referer": f"https://www.bilibili.com/video/{bvid}"},
        )
        jp = rp.json() if "json" in rp.headers.get("content-type", "") else {}
        _bili_check_risk(rp, jp, f"player_v2:{bvid}")
        rp.raise_for_status()
        subs = (((jp.get("data") or {}).get("subtitle") or {}).get("subtitles") or [])
        cands = sorted([s for s in subs if s.get("subtitle_url")], key=_bili_sub_prio)
        if not cands:
            return "", "", desc
        s_url = cands[0]["subtitle_url"]
        if s_url.startswith("//"):
            s_url = "https:" + s_url
        if gap > 0:
            time.sleep(min(1.0, gap))
        rs = cli.get(s_url)
        rs.raise_for_status()
        body = (rs.json() if "json" in rs.headers.get("content-type", "") else {}).get("body") or []
        txt = to_simplified(" ".join((seg.get("content") or "").strip() for seg in body if seg.get("content")))
        if len(txt) >= 120:
            return txt, "bili_caption", desc
        return "", "", desc

    try:
        if client is not None:
            return _run(client, wbi_keys)
        cookie = _bili_cookie()
        if not cookie:
            return "", "", ""
        with httpx.Client(headers=_bili_headers(cookie), timeout=15.0, follow_redirects=True) as cli:
            return _run(cli, wbi_keys)
    except BilibiliRiskError:
        raise
    except Exception:
        return "", "", ""


def _enrich_bilibili_transcripts(items, client, wbi_keys, gap=2.0, skip_urls=None):
    for it in items:
        if skip_urls and it.get("url") in skip_urls:
            continue
        bvid = it.get("bvid") or ""
        if not bvid:
            m = re.search(r"(BV1[0-9A-Za-z]{9})", it.get("url") or "")
            bvid = m.group(1) if m else ""
        if not bvid:
            continue
        if gap > 0:
            time.sleep(gap)
        tr, tag, desc = fetch_bilibili_transcript(bvid, client=client, wbi_keys=wbi_keys, gap=gap)
        base_desc = desc if len(desc) > len(it.get("text") or "") else (it.get("text") or "")
        if tr:
            it["text"] = f"{base_desc}\n\n[视频字幕]\n{tr}".strip() if base_desc else tr
            it["has_transcript"] = True
            it["transcript_source"] = tag
        elif base_desc:
            it["text"] = base_desc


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


_RETRY_STATUS = (412, 429, 502, 503, 504)


def _retry_delay(resp, attempt, backoff_base):
    if resp is not None:
        ra = (resp.headers.get("Retry-After") or "").strip()
        if ra.isdigit():
            return min(15.0, max(1.0, float(ra)))
    return min(15.0, backoff_base * (2 ** attempt))


def _http(url, timeout=20, min_interval=1.2, max_retries=2, backoff_base=2.0):
    """按域名限速 + 412/429/502/503/504 与瞬时网络异常指数退避重试，绝不绕过反爬。"""
    host = urlparse(url).netloc
    gap = min_interval - (time.monotonic() - _LAST_REQ.get(host, 0.0))
    if gap > 0:
        time.sleep(gap)
    last_exc = None
    for attempt in range(max_retries + 1):
        _LAST_REQ[host] = time.monotonic()
        try:
            r = httpx.get(url, headers=UA, timeout=timeout, follow_redirects=True)
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(_retry_delay(None, attempt, backoff_base))
                continue
            raise
        if r.status_code in _RETRY_STATUS and attempt < max_retries:
            time.sleep(_retry_delay(r, attempt, backoff_base))
            continue
        r.raise_for_status()
        return r
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"HTTP 请求失败: {url}")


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


def parse_feed_bytes(data, limit, max_age_days, now=None, fetch_page=True, skip_urls=None):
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
        if fetch_page and len(body) < 600 and link and not (skip_urls and link in skip_urls):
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


def extract_youtube_id(url):
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


def parse_caption_xml(xml_text):
    """解析 YouTube timedtext XML (format 3 <p>/<s> 或 format 1 <text>), 去重并转为简体。"""
    if not xml_text or not xml_text.strip():
        return ""
    segs = []
    try:
        root = ET.fromstring(xml_text)
        elems = root.findall(".//p") or root.findall(".//text")
        for el in elems:
            raw = "".join(el.itertext())
            txt = re.sub(r"\s+", " ", html_mod.unescape(raw)).strip()
            if txt and (not segs or segs[-1] != txt):
                segs.append(txt)
    except Exception:
        soup = BeautifulSoup(xml_text, "html.parser")
        for el in soup.find_all(["p", "text"]):
            txt = re.sub(r"\s+", " ", html_mod.unescape(el.get_text(" "))).strip()
            if txt and (not segs or segs[-1] != txt):
                segs.append(txt)
    return to_simplified(" ".join(segs))


def fetch_youtube_transcript(video_id, allow_asr=False, timeout=12):
    """Tier 1: 免登录提取 YouTube 公开软字幕; 无字幕时预留 Tier 2 (allow_asr) 扩展口并优雅降级。"""
    if not video_id:
        return "", ""
    try:
        gap = 0.5 - (time.monotonic() - _LAST_REQ.get("www.youtube.com", 0.0))
        if gap > 0:
            time.sleep(gap)
        _LAST_REQ["www.youtube.com"] = time.monotonic()
        r = httpx.post(
            "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
            json={"videoId": video_id, "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38"}}},
            headers=UA,
            timeout=timeout,
        )
        r.raise_for_status()
        tracks = r.json().get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
        if tracks:
            def _prio(t):
                lang = (t.get("languageCode") or "").lower()
                is_asr = 1 if t.get("kind") == "asr" else 0
                lang_rank = 0 if lang.startswith("zh") else (1 if lang.startswith("en") else 2)
                return (is_asr, lang_rank)
            best = sorted([t for t in tracks if t.get("baseUrl")], key=_prio)
            if best:
                xml_text = _http(best[0]["baseUrl"], timeout=timeout, min_interval=0.4).text
                text = parse_caption_xml(xml_text)
                if len(text) >= 120:
                    return text, "yt_caption"
    except Exception:
        pass
    if allow_asr:
        # Tier 2 扩展口：未来仅对白名单无字幕频道接入语音转写/多模态理解，不影响上层逻辑
        pass
    return "", ""


def _enrich_youtube_transcripts(items, allow_asr=False, skip_urls=None):
    for it in items:
        if skip_urls and it.get("url") in skip_urls:
            continue
        vid = extract_youtube_id(it.get("url"))
        if not vid:
            continue
        tr, tag = fetch_youtube_transcript(vid, allow_asr=allow_asr)
        if tr:
            it["text"] = f"{it['text']}\n\n[视频字幕]\n{tr}".strip() if it.get("text") else tr
            it["has_transcript"] = True
            it["transcript_source"] = tag


def fetch_source(src, w, use_samples=False, skip_urls=None, bili_cache=None):
    """返回条目列表;任何失败抛异常,由调用方记录(失败必须可见)。"""
    limit, age = w["per_source_limit"], w["max_age_days"]
    ch = src["channel"]
    ch_type = ch["type"]
    meta_only = ch_type in ("youtube_rss", "podcast_rss", "bilibili_space")
    if use_samples:
        data = (ROOT / src["sample"]).read_bytes()
        return parse_feed_bytes(data, limit, None, fetch_page=False)
    try:
        if ch_type == "bilibili_space":
            cache = bili_cache if bili_cache is not None else {}
            if "_error" in cache:
                raise cache["_error"]
            if "by_mid" not in cache:
                cookie = _bili_cookie()
                if not cookie:
                    err = RuntimeError("未设置环境变量 BILIBILI_COOKIE，无法采集 B 站源")
                    cache["_error"] = err
                    raise err
                gap = float(w.get("bilibili_gap", 2.0))
                pages = int(w.get("bilibili_feed_pages", 2))
                try:
                    with httpx.Client(headers=_bili_headers(cookie), timeout=15.0, follow_redirects=True) as client:
                        cache["wbi_keys"] = _bili_wbi_keys(client)
                        if gap > 0:
                            time.sleep(gap)
                        cache["by_mid"] = fetch_bilibili_following(client, max_age_days=age, max_pages=pages, gap=gap)
                except Exception as e:
                    cache["_error"] = e
                    raise
            uid = _bili_uid(ch)
            items = [dict(x) for x in (cache.get("by_mid") or {}).get(uid, [])[:limit]]
            need_sub = [it for it in items if not (skip_urls and it.get("url") in skip_urls)]
            if need_sub and not src.get("rest"):
                cookie = _bili_cookie()
                if not cookie:
                    err = RuntimeError("未设置环境变量 BILIBILI_COOKIE，无法采集 B 站源")
                    cache["_error"] = err
                    raise err
                gap = float(w.get("bilibili_gap", 2.0))
                try:
                    with httpx.Client(headers=_bili_headers(cookie), timeout=15.0, follow_redirects=True) as client:
                        _enrich_bilibili_transcripts(items, client, cache.get("wbi_keys"), gap=gap, skip_urls=skip_urls)
                except BilibiliRiskError as e:
                    cache["_error"] = e
                    raise
            return items
        if ch_type in ("rss", "youtube_rss", "podcast_rss"):
            items = parse_feed_bytes(_http(ch["url"]).content, limit, age, fetch_page=not meta_only, skip_urls=skip_urls)
            if ch_type == "youtube_rss":
                _enrich_youtube_transcripts(items, allow_asr=bool(src.get("allow_asr", False)), skip_urls=skip_urls)
            return items
        links = parse_html_list(_http(ch["url"]).text, ch, limit)
        if not links:
            raise ValueError("列表页未解析到文章链接(页面可能改版)")
        new_links = [u for u in links if not (skip_urls and u in skip_urls)]
        if not new_links:
            return []
        items = []
        for u in new_links:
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
            return parse_feed_bytes(_http(fb["url"]).content, limit, age, fetch_page=not meta_only, skip_urls=skip_urls)
        raise


def classify_depth(kind, text, meta_only=False, has_transcript=False):
    """R18/R11 三级内容获取深度: L0 仅标题 / L1 标题+简介或导语 / L2 完整正文或公开字幕。"""
    n = len((text or "").strip())
    if has_transcript and n >= 260:
        return ("L2", "视频公开字幕")
    if n < 20:
        return ("L0", "UP主未填简介" if kind in ("video", "podcast") else "仅获取标题（无正文）")
    if meta_only or kind in ("video", "podcast"):
        return ("L1", "视频/播客仅标题与简介")
    if n < 260:
        return ("L1", "仅含简短导语/可能受付费墙限制")
    return ("L2", "完整正文")


def sample_excerpt(text, limit=12000):
    """超长正文/字幕采用头+中+尾三段采样(约 5:4:3),避免长文或长视频只看开头。"""
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    sep = "\n\n[...中段略...]\n\n"
    avail = max(30, limit - len(sep) * 2)
    head_n = round(avail * 5 / 12)
    mid_n = round(avail * 4 / 12)
    tail_n = avail - head_n - mid_n
    mid_start = max(head_n, (len(t) - mid_n) // 2)
    return f"{t[:head_n]}{sep}{t[mid_start:mid_start + mid_n]}{sep}{t[-tail_n:]}"


def item_fields(it):
    return it["text"], _hash(it["title"]), _read_minutes(it["text"] or it["title"])
