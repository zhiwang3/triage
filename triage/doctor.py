"""4 层系统自检 (triage doctor): 信源连通与产出 / AI 与代理 / 待标注积压 / 定时任务日志 / Web 服务健康。"""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import time

import httpx

from . import fetcher
from .config import DATA_DIR, load_sources

_DATE_RE = re.compile(r"===\s*(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})\s*===")
_BAD_LOG_MARKERS = (
    "'annotate_failed': ",
    "'aborted':",
    "Traceback (most recent call last)",
)


def _check(name: str, status: str, summary: str, details: list[str] | None = None) -> dict:
    return {"name": name, "status": status, "summary": summary, "details": details or []}


def _check_sources(store, sources, check_network: bool) -> dict:
    enabled = [s for s in sources if s.get("status") == "enabled"]
    since = (date.today() - timedelta(days=14)).isoformat()
    rows = store.q(
        """SELECT source_id, COUNT(*) runs,
                  SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) fail_runs,
                  SUM(COALESCE(n_items, 0)) new_total,
                  MAX(CASE WHEN ok=0 THEN error ELSE NULL END) sample_err
           FROM fetch_log WHERE run_date >= ? GROUP BY source_id""",
        (since,),
    )
    by_id = {r["source_id"]: dict(r) for r in rows}

    hist_fails = []
    zero_yield = []
    for s in enabled:
        sid = s["id"]
        st = by_id.get(sid)
        if not st:
            zero_yield.append(f"{sid} (近14天无采集记录)")
            continue
        if st["fail_runs"]:
            err_line = (st["sample_err"] or "").splitlines()[0][:100]
            hist_fails.append(f"{sid}: 失败 {st['fail_runs']}/{st['runs']} 次 ({err_line})")
        if (st["new_total"] or 0) == 0:
            zero_yield.append(f"{sid} (近14天 0 产出, {st['runs']} 次运行)")

    details: list[str] = []
    live_fails: list[str] = []
    bili_checked = False
    if check_network:
        bili_sources = [s for s in enabled if s["channel"]["type"] == "bilibili_space"]
        other_sources = [s for s in enabled if s["channel"]["type"] != "bilibili_space"]
        for s in other_sources:
            ch = s["channel"]
            url = ch.get("url", "")
            try:
                r = fetcher._http(url, timeout=10, min_interval=0.4, max_retries=1, backoff_base=1.5)
                if ch["type"] == "html_list":
                    links = fetcher.parse_html_list(r.text, ch, 3)
                    if not links:
                        raise ValueError("列表页未解析到文章链接")
            except Exception as e:
                live_fails.append(f"{s['id']}: {str(e).splitlines()[0][:120]}")
        if bili_sources:
            bili_checked = True
            cookie = fetcher._bili_cookie()
            if not cookie:
                live_fails.append(f"bilibili_space ({len(bili_sources)} 源): 未设置 BILIBILI_COOKIE")
            else:
                try:
                    with httpx.Client(
                        headers=fetcher._bili_headers(cookie), timeout=12.0, follow_redirects=True
                    ) as cli:
                        fetcher._bili_wbi_keys(cli)
                        fetcher.fetch_bilibili_following(cli, max_age_days=7, max_pages=1, gap=0.5)
                except Exception as e:
                    live_fails.append(f"bilibili_space ({len(bili_sources)} 源): {str(e).splitlines()[0][:120]}")

    if live_fails:
        details.extend(f"实时失败: {x}" for x in live_fails)
    if hist_fails:
        details.extend(f"14天历史失败: {x}" for x in hist_fails)
    if zero_yield:
        details.append(f"14天0产出启用源({len(zero_yield)}): " + ", ".join(x.split(" ")[0] for x in zero_yield))

    if live_fails:
        return _check("sources", "fail", f"启用 {len(enabled)} 源，实时探测失败 {len(live_fails)} 项", details)
    if hist_fails:
        mode = "实时探测全过" if check_network else "离线未做实时探测"
        return _check("sources", "warn", f"启用 {len(enabled)} 源，{mode}，近14天曾有 {len(hist_fails)} 源失败", details)
    mode = "实时探测全过" if check_network else "离线模式(跳过实时探测)"
    bili_note = "（含 B 站关注流）" if bili_checked else ""
    return _check("sources", "ok", f"启用 {len(enabled)} 源，{mode}{bili_note}，近14天 0 失败", details)


def _check_ai_api(check_network: bool) -> dict:
    has_gemini = bool(os.environ.get("GEMINI_API_KEY"))
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    proxy_vars = [k for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy") if os.environ.get(k)]
    details: list[str] = [
        f"GEMINI_API_KEY: {'已配置' if has_gemini else '未配置'}",
        f"OPENAI_API_KEY: {'已配置' if has_openai else '未配置'}",
        f"代理环境变量: {', '.join(proxy_vars) if proxy_vars else '未显式设置(走系统代理/直连)'}",
    ]
    if not has_gemini and not has_openai:
        return _check("ai_api", "fail", "未配置任何 AI API Key (GEMINI_API_KEY / OPENAI_API_KEY)", details)
    if not check_network:
        return _check("ai_api", "warn", "离线模式，跳过 AI API 连通性实测", details)

    # Best-effort egress IP region hint
    try:
        ipr = httpx.get("https://ipinfo.io/json", timeout=5)
        if ipr.status_code == 200:
            d = ipr.json()
            details.append(f"出口地区: {d.get('country') or '?'} / {d.get('region') or '?'} ({d.get('city') or '?'})")
    except Exception as e:
        details.append(f"出口地区探测失败: {type(e).__name__}")

    if has_gemini:
        from google import genai
        from google.genai import types

        primary = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
        fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest")
        models = [primary] + ([fallback] if fallback and fallback != primary else [])
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(timeout=20000))
        errors = []
        for idx, model in enumerate(models):
            try:
                client.models.generate_content(
                    model=model,
                    contents="ping",
                    config=types.GenerateContentConfig(max_output_tokens=8),
                )
                if idx == 0:
                    return _check("ai_api", "ok", f"Gemini 主模型 ({model}) 连通正常", details)
                details.append(f"主模型 {primary} 不可用，已回退备用模型 {model}: {errors[0][:120]}")
                return _check("ai_api", "warn", f"Gemini 主模型繁忙/异常，备用模型 ({model}) 可用", details)
            except Exception as e:
                msg = str(e)
                errors.append(f"{model}: {msg.splitlines()[0][:180]}")
                if "FAILED_PRECONDITION" in msg or "location is not supported" in msg.lower():
                    details.append("提示: 代理出口地区不支持 Gemini API，请切换代理至 US/JP/SG 等支持节点")
                    break
        details.extend(errors)
        return _check("ai_api", "fail", "Gemini API 连通失败", details)

    # OpenAI-compatible fallback check when only OPENAI_API_KEY is configured
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "deepseek-chat")
    try:
        r = httpx.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"},
            json={"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5},
            timeout=20,
        )
        r.raise_for_status()
        return _check("ai_api", "ok", f"OpenAI 兼容模型 ({model}) 连通正常", details)
    except Exception as e:
        details.append(str(e)[:180])
        return _check("ai_api", "fail", f"OpenAI 兼容模型 ({model}) 连通失败", details)


def _check_backlog(store) -> dict:
    rows = store.q(
        """SELECT COALESCE(ai_status,'pending') st, COUNT(*) c
           FROM item WHERE is_rest=0 AND annotated=0 GROUP BY st"""
    )
    counts = {r["st"]: r["c"] for r in rows}
    failed = counts.get("failed", 0)
    pending = counts.get("pending", 0)
    details = []
    if failed:
        samples = store.q(
            "SELECT id, source_id, ai_error FROM item WHERE is_rest=0 AND annotated=0 AND ai_status='failed' ORDER BY id DESC LIMIT 3"
        )
        for s in samples:
            err = (s["ai_error"] or "").splitlines()[0][:140]
            details.append(f"item#{s['id']} ({s['source_id']}): {err}")
        return _check("backlog", "fail", f"待标注积压: failed={failed}, pending={pending}", details)
    if pending > 5:
        return _check("backlog", "warn", f"待标注积压偏高: failed=0, pending={pending}", details)
    return _check("backlog", "ok", f"待标注积压正常: failed=0, pending={pending}", details)


def _check_task_logs(data_dir: Path, days: int) -> dict:
    reports_dir = Path(data_dir) / "reports"
    cutoff = (date.today() - timedelta(days=max(0, days - 1))).isoformat()
    missing = []
    issues = []
    checked = 0
    for win in ("morning", "noon", "evening"):
        p = reports_dir / f"task_{win}.log"
        if not p.exists():
            missing.append(p.name)
            continue
        checked += 1
        raw = p.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        # Split into runs by `=== YYYY-MM-DD HH:MM:SS ===`
        parts = _DATE_RE.split(text)
        # parts: [prefix, date1, time1, body1, date2, time2, body2, ...]
        for i in range(1, len(parts), 3):
            rdate, rtime, body = parts[i], parts[i + 1], parts[i + 2]
            if rdate < cutoff:
                continue
            bad = []
            m_fail = re.search(r"'failed':\s*(\[[^\n]*?\])", body)
            if m_fail and m_fail.group(1).strip() != "[]":
                bad.append("采集失败")
            m_ann = re.search(r"'annotate_failed':\s*(\d+)", body)
            if m_ann and int(m_ann.group(1)) > 0:
                bad.append(f"标注失败 {m_ann.group(1)} 条")
            if "'aborted':" in body:
                bad.append("触发熔断")
            if "Traceback (most recent call last)" in body:
                bad.append("异常栈")
            if bad:
                issues.append(f"{win} {rdate} {rtime[:5]}: " + "、".join(bad))
    details = list(issues)
    if missing:
        details.append("缺少日志文件: " + ", ".join(missing))
    if issues:
        return _check("task_logs", "warn", f"近 {days} 天定时任务日志发现 {len(issues)} 次异常", details)
    if checked == 0:
        return _check("task_logs", "warn", f"未找到任何定时任务日志 ({reports_dir})", details)
    return _check("task_logs", "ok", f"近 {days} 天定时任务日志 ({checked} 个文件) 无异常", details)


def _check_service(data_dir: Path, port: int | None) -> dict:
    ports: list[int] = []
    if port is not None:
        ports.append(int(port))
    else:
        pf = Path(data_dir) / "server.port"
        if pf.exists():
            raw = pf.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.isdigit():
                ports.append(int(raw))
        for p in (8765, 8766):
            if p not in ports:
                ports.append(p)
    bad_resp = []
    for p in ports:
        url = f"http://127.0.0.1:{p}/healthz"
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                d = r.json()
                if d.get("ok") is True:
                    return _check("service", "ok", f"Web 服务健康 ({url}, db={d.get('db', '?')})")
            bad_resp.append(f"{url} -> HTTP {r.status_code} {r.text[:80]}")
        except httpx.HTTPError:
            continue
        except ValueError as e:
            bad_resp.append(f"{url} -> 非法 JSON: {e}")
    if bad_resp:
        return _check("service", "fail", "Web 服务 /healthz 响应异常", bad_resp)
    return _check("service", "warn", f"未检测到运行中的 Web 服务 (已探测端口: {', '.join(map(str, ports))})")


def run_doctor(store, *, sources=None, check_network: bool = True, days: int = 3, data_dir=None, port=None) -> dict:
    srcs = sources if sources is not None else load_sources()
    dd = Path(data_dir) if data_dir is not None else DATA_DIR
    checks = [
        _check_sources(store, srcs, check_network),
        _check_ai_api(check_network),
        _check_backlog(store),
        _check_task_logs(dd, days),
        _check_service(dd, port),
    ]
    return {
        "ok": all(c["status"] != "fail" for c in checks),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "checks": checks,
    }


def render_doctor(res: dict) -> str:
    tag_map = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]"}
    lines = [f"triage doctor ({res['ts']}) — {'PASS' if res['ok'] else 'FAIL'}"]
    for c in res["checks"]:
        lines.append(f"{tag_map.get(c['status'], '[?]   ')} {c['name']}: {c['summary']}")
        for d in c.get("details") or []:
            lines.append(f"         - {d}")
    return "\n".join(lines)
