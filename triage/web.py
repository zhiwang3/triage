import hashlib
import json
import os
import random
import re
import time
from datetime import date as date_cls, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import merge, pipeline, report as report_mod, scorer
from .config import DATA_DIR, active_windows, domain_name, expired_focus, load_weights
from .db import Store

TPL = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
HL = {"short": "短", "medium": "中", "long": "长"}
KIND = {"text": "", "video": "视频", "podcast": "播客"}
LEVEL_CN = {"high": "高", "mid": "中", "low": "低"}
FB_LABEL = {
    "worth": "值得",
    "neutral": "一般",
    "not_needed": "没必要",
    "move_up": "该进头条",
    "post_read_worth": "看完：值得",
    "post_read_neutral": "看完：一般",
    "post_read_not": "看完：不值得",
}
TIER_REASON = {
    "headline": "入选头条",
    "secondary": "入选二级",
    "overflow": "超出窗口配额被折叠",
    "archive": "低价值或晚间结束后归档",
    "merged": "已合并入同事件代表卡片",
    None: "尚未分配窗口",
}


def current_window(w, now=None):
    now = now or datetime.now()
    hm = now.strftime("%H:%M")
    best = None
    for k, v in active_windows(w).items():
        if v["time"] <= hm:
            best = k
    return (best, now.strftime("%Y-%m-%d")) if best else (None, None)


def _parse_iso_week(week: str):
    """解析 YYYY-Www 格式的 ISO 周；非法或缺省时回退到当前周。"""
    m = re.fullmatch(r"(\d{4})-W(\d{2})", (week or "").strip())
    if m:
        try:
            monday = date_cls.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
            return f"{m.group(1)}-W{m.group(2)}", monday
        except ValueError:
            pass
    iso = date_cls.today().isocalendar()
    monday = date_cls.fromisocalendar(iso[0], iso[1], 1)
    return f"{iso[0]}-W{iso[1]:02d}", monday


def _default_annotator():
    if os.environ.get("GEMINI_API_KEY"):
        from .llm import GeminiAnnotator
        return GeminiAnnotator()
    from .llm import OfflineAnnotator
    return OfflineAnnotator()


def create_app(store=None, weights=None, annotator=None):
    store = store or Store(DATA_DIR / "triage.db")
    w = weights or load_weights()
    aw = active_windows(w)
    app = FastAPI(title="个人信息分诊助手")

    @app.middleware("http")
    async def no_store_html(request: Request, call_next):
        resp = await call_next(request)
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/healthz")
    def healthz():
        store.q("SELECT 1")
        return {"ok": True, "db": "ok", "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(
            {
                "name": "个人信息分诊",
                "short_name": "信息分诊",
                "start_url": "/?window=all",
                "display": "standalone",
                "background_color": "#faf8f4",
                "theme_color": "#faf8f4",
                "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
            },
            media_type="application/manifest+json",
        )

    @app.get("/icon.svg")
    def icon_svg():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
            '<rect width="128" height="128" rx="28" fill="#1c1917"/>'
            '<rect x="20" y="24" width="88" height="80" rx="10" fill="#faf8f4"/>'
            '<rect x="32" y="38" width="64" height="10" rx="4" fill="#9a3412"/>'
            '<rect x="32" y="58" width="64" height="8" rx="4" fill="#1c1917"/>'
            '<rect x="32" y="74" width="44" height="8" rx="4" fill="#6b655d"/>'
            '</svg>'
        )
        return Response(svg, media_type="image/svg+xml")

    def enrich(rows):
        ids = [r["id"] for r in rows]
        fb_map = store.latest_feedback_map(ids)
        out = []
        for r in rows:
            d = dict(r)
            d["numbers"] = json.loads(d.get("numbers_json") or "[]")
            d["domain_name"] = domain_name(d.get("domain"), d.get("prompt_version") or "")
            d["hl_name"] = HL.get(d.get("half_life"), "")
            d["kind_name"] = KIND.get(d.get("kind"), "")
            ev = d.get("ev") or d["id"]
            n_src, n_res = merge.event_stats(store, ev)
            d["n_sources"], d["n_research"] = n_src, n_res
            dl = d.get("depth_level") or "L2"
            dr = d.get("depth_reason") or ""
            if d.get("domain") is not None:
                rel = d.get("relevance") if d.get("relevance") is not None else 3
                dep = d.get("depth") if d.get("depth") is not None else 3
                pv = d.get("prompt_version") or ""
                if str(pv).startswith("v3.2"):
                    _, _, parts = scorer.breakdown(
                        bool(d.get("structural")), bool(d.get("emotional")), w, independent_sources=n_src,
                        relevance=rel, depth=dep, depth_level=dl)
                    d["score_parts"] = " · ".join(parts)
                else:
                    pv_lbl = pv or "历史规则"
                    raw_sc = d.get("value_score")
                    sc_txt = f"{raw_sc:g}" if raw_sc is not None else "—"
                    d["score_parts"] = f"{pv_lbl} 原分 {sc_txt} · 相关度({rel}/5) · 深度({dep}/5)"
            else:
                d["score_parts"] = ""
            d["disp_score"] = scorer.display_score(
                d.get("value_score"), d.get("value_level"), d.get("prompt_version") or "")
            d["level_cn"] = LEVEL_CN.get(d.get("value_level"), "")

            if not d.get("annotated"):
                if d.get("ai_status") == "failed":
                    d["status_badge"] = f"标注失败：{d.get('ai_error') or '未知错误'}"
                else:
                    d["status_badge"] = "排队待标注（下次运行自动处理）"
            else:
                d["status_badge"] = ""

            if dl == "L0":
                pin_note = "（置顶·未读内容，需自己看）" if d.get("pinned") else ""
                d["depth_badge"] = f"L0 仅标题 · {dr or '无正文'}{pin_note}"
            elif dl == "L1":
                d["depth_badge"] = f"L1 标题+简介 · {dr}" if dr else "L1 标题+简介"
            elif dl == "L2" and d.get("kind") == "video":
                d["depth_badge"] = f"L2 {dr}" if dr else "L2 视频字幕"
            else:
                d["depth_badge"] = ""

            if n_src > 1:
                d["event_items"] = [dict(x) for x in store.q(
                    """SELECT i.id, i.title, s.name sname, s.purpose FROM item i JOIN source s ON s.id=i.source_id
                       WHERE COALESCE(i.event_id,i.id)=? ORDER BY i.id""", (ev,))]
            else:
                d["event_items"] = []
            fb = fb_map.get(d["id"])
            if fb:
                lbl = FB_LABEL.get(fb["kind"], fb["kind"])
                d["my_fb"] = f"{lbl}（{fb['reason']}）" if fb.get("reason") else lbl
                d["my_fb_id"] = fb.get("id", "")
                d["my_fb_kind"] = fb.get("kind", "")
                d["my_fb_reason"] = fb.get("reason") or ""
            else:
                d["my_fb"] = ""
                d["my_fb_id"] = ""
                d["my_fb_kind"] = ""
                d["my_fb_reason"] = ""
            if d["status_badge"] and d.get("tier") is None:
                d["tier_reason"] = d["status_badge"]
            else:
                d["tier_reason"] = TIER_REASON.get(d.get("tier"), d.get("tier") or "")
                if (d.get("meta_only") or dl == "L0") and d.get("tier") in ("secondary", "overflow", "archive"):
                    d["tier_reason"] += "（仅标题/简介默认不进头条）"
            d["slot_badge"] = {"classic": "晚间经典", "carryover": "3天顺延补位"}.get(d.get("slot_tag") or "", "")
            out.append(d)
        return out

    def fetch_rows(date, window, tier):
        if window == "all":
            rows = store.q(
                """SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,i.annotated,
                          i.depth_level,i.depth_reason,i.ai_status,i.ai_error,COALESCE(i.event_id,i.id) ev,
                          s.name sname,s.is_primary,s.pinned,p.tier,p.window pwin,COALESCE(p.slot_tag,'') slot_tag,c.* FROM placement p
                   JOIN item i ON i.id=p.item_id JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id
                   WHERE p.run_date=? AND p.tier=? ORDER BY s.pinned DESC, p.rank""", (date, tier))
            items = enrich(rows)
            items.sort(key=lambda r: (bool(r.get("pinned")), r.get("disp_score") or 0, r.get("value_score") or 0), reverse=True)
            return items
        else:
            rows = store.q(
                """SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,i.annotated,
                          i.depth_level,i.depth_reason,i.ai_status,i.ai_error,COALESCE(i.event_id,i.id) ev,
                          s.name sname,s.is_primary,s.pinned,p.tier,p.window pwin,COALESCE(p.slot_tag,'') slot_tag,c.* FROM placement p
                   JOIN item i ON i.id=p.item_id JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id
                   WHERE p.run_date=? AND p.window=? AND p.tier=? ORDER BY p.rank""", (date, window, tier))
        return enrich(rows)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, window: str = None, date: str = None):
        if not window:
            window, date = current_window(w)
        date = date or time.strftime("%Y-%m-%d")
        if window != "all" and window not in aw:
            window = None
        wcfg = {"label": "今日全部", "minutes": "约 15-20"} if window == "all" else aw.get(window)
        ctx = {"windows": aw, "window": window, "date": date, "wcfg": wcfg}
        if window:
            heads = fetch_rows(date, window, "headline")
            sec = fetch_rows(date, window, "secondary")
            if window == "all":
                over = store.q("SELECT COUNT(*) n FROM placement WHERE run_date=? AND tier='overflow'", (date,))[0]["n"]
                generated = bool(heads or sec or store.q("SELECT 1 FROM fetch_log WHERE run_date=? LIMIT 1", (date,)))
            else:
                over = store.q("SELECT COUNT(*) n FROM placement WHERE run_date=? AND window=? AND tier='overflow'", (date, window))[0]["n"]
                generated = bool(store.q("SELECT 1 FROM placement WHERE run_date=? AND window=? LIMIT 1", (date, window))) or \
                    bool(store.q("SELECT 1 FROM fetch_log WHERE run_date=? LIMIT 1", (date,)))
            fails = store.q("""SELECT s.name, f.error FROM fetch_log f JOIN source s ON s.id=f.source_id
                WHERE f.run_date=? AND f.ok=0 AND f.id IN (SELECT MAX(id) FROM fetch_log WHERE run_date=? GROUP BY source_id)""", (date, date))
            offline = any(r["offline"] for r in heads + sec)
            ctx.update(heads=heads, sec=sec, over=over, fails=fails, generated=generated, offline=offline)
            store.log_usage("page_open", window)
        return TPL.TemplateResponse(request, "index.html", ctx)

    @app.get("/archive", response_class=HTMLResponse)
    def archive(request: Request, status: str = "dropped", q: str = "", date: str = ""):
        """历史与淘汰透明页:让用户随时核查被淘汰/折叠的条目及具体打分拆解,建立对 AI 判断的信任。"""
        where = ["i.is_rest=0"]
        args = []
        q_clean = q.strip()
        date_clean = date.strip()
        daily_limited = (status == "dropped" and not q_clean)
        if daily_limited and not date_clean:
            date_clean = time.strftime("%Y-%m-%d")
        if status == "dropped":
            where.append("(p.tier IN ('archive','overflow','merged') OR p.tier IS NULL)")
        elif status == "shown":
            where.append("p.tier IN ('headline','secondary')")
        if date_clean:
            where.append("(p.run_date=? OR substr(i.fetched_at,1,10)=?)")
            args.extend([date_clean, date_clean])
        if q_clean:
            like = f"%{q_clean}%"
            where.append("(i.title LIKE ? OR COALESCE(c.conclusion,'') LIKE ? OR s.name LIKE ?)")
            args.extend([like, like, like])
        where_sql = " AND ".join(where)
        limit = int(w.get("archive_daily_limit", 20)) if daily_limited else 120
        order_sql = "COALESCE(c.value_score, -1) DESC, i.id DESC" if daily_limited else "i.id DESC"
        hidden_count = 0
        if daily_limited:
            total = store.q(
                f"""SELECT COUNT(*) n FROM item i JOIN source s ON s.id=i.source_id
                    LEFT JOIN card c ON c.item_id=i.id LEFT JOIN placement p ON p.item_id=i.id
                    WHERE {where_sql}""", tuple(args))[0]["n"]
            hidden_count = max(0, total - limit)
        rows = store.q(
            f"""SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,i.fetched_at,i.annotated,
                       i.depth_level,i.depth_reason,i.ai_status,i.ai_error,COALESCE(i.event_id,i.id) ev,
                       s.name sname,s.is_primary,s.pinned,p.run_date,p.window pwin,p.tier,c.*
                FROM item i JOIN source s ON s.id=i.source_id
                LEFT JOIN card c ON c.item_id=i.id LEFT JOIN placement p ON p.item_id=i.id
                WHERE {where_sql}
                ORDER BY {order_sql} LIMIT ?""", tuple(args) + (limit,))
        items = enrich(rows)
        return TPL.TemplateResponse(request, "archive.html", {
            "windows": aw, "items": items, "status": status, "q": q_clean, "date": date_clean,
            "hidden_count": hidden_count, "daily_limit": limit, "today": time.strftime("%Y-%m-%d"),
        })

    @app.get("/weekly", response_class=HTMLResponse)
    def weekly(request: Request, week: str = ""):
        """R16/R23 周度校准页: 展示长半衰期周精选、淘汰/溢出固定抽查样本、周漏看率与过期焦点。"""
        week_str, monday = _parse_iso_week(week)
        sunday = monday + timedelta(days=6)
        start_date, end_date = monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")
        prev_iso = (monday - timedelta(days=7)).isocalendar()
        next_iso = (monday + timedelta(days=7)).isocalendar()
        prev_week = f"{prev_iso[0]}-W{prev_iso[1]:02d}"
        next_week = f"{next_iso[0]}-W{next_iso[1]:02d}"

        pick_rows = store.q(
            """SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,i.fetched_at,i.annotated,
                      i.depth_level,i.depth_reason,i.ai_status,i.ai_error,COALESCE(i.event_id,i.id) ev,
                      s.name sname,s.is_primary,s.pinned,p.run_date,p.window pwin,p.tier,c.*
               FROM placement p JOIN item i ON i.id=p.item_id JOIN source s ON s.id=i.source_id
               JOIN card c ON c.item_id=i.id
               WHERE p.run_date BETWEEN ? AND ? AND p.tier IN ('headline','secondary')
                 AND c.half_life IN ('medium','long') AND i.is_rest=0
               ORDER BY i.id DESC""", (start_date, end_date))
        picks = [x for x in enrich(pick_rows) if x.get("value_level") == "high" or x.get("my_fb_kind") == "worth"]
        picks.sort(key=lambda x: (x.get("disp_score") or 0, x.get("value_score") or 0), reverse=True)
        picks = picks[:10]

        dropped_rows = store.q(
            """SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,i.fetched_at,i.annotated,
                      i.depth_level,i.depth_reason,i.ai_status,i.ai_error,COALESCE(i.event_id,i.id) ev,
                      s.name sname,s.is_primary,s.pinned,p.run_date,p.window pwin,p.tier,c.*
               FROM placement p JOIN item i ON i.id=p.item_id JOIN source s ON s.id=i.source_id
               LEFT JOIN card c ON c.item_id=i.id
               WHERE p.run_date BETWEEN ? AND ? AND p.tier IN ('archive','overflow') AND i.is_rest=0
               ORDER BY i.id ASC""", (start_date, end_date))
        seed = int(hashlib.sha256(week_str.encode("utf-8")).hexdigest()[:16], 16)
        sample_rows = random.Random(seed).sample(list(dropped_rows), min(10, len(dropped_rows)))
        sample_items = enrich(sample_rows)
        miss_fb_total = sum(1 for x in sample_items if x.get("my_fb_kind"))
        miss_hit = sum(1 for x in sample_items if x.get("my_fb_kind") in ("worth", "move_up"))
        miss_rate_pct = round(miss_hit / miss_fb_total * 100) if miss_fb_total else 0

        sec_ids = [r["item_id"] for r in store.q(
            "SELECT DISTINCT item_id FROM placement WHERE run_date BETWEEN ? AND ? AND tier='secondary'",
            (start_date, end_date))]
        sec_fb = store.latest_feedback_map(sec_ids)
        sec_move_up = sum(1 for v in sec_fb.values() if v.get("kind") == "move_up")

        return TPL.TemplateResponse(request, "weekly.html", {
            "windows": aw, "week": week_str, "start_date": start_date, "end_date": end_date,
            "prev_week": prev_week, "next_week": next_week,
            "picks": picks, "sample_items": sample_items,
            "miss_fb_total": miss_fb_total, "miss_hit": miss_hit, "miss_rate_pct": miss_rate_pct,
            "sec_move_up": sec_move_up, "expired_focus": expired_focus(today=time.strftime("%Y-%m-%d")),
            "today": time.strftime("%Y-%m-%d"),
        })

    @app.get("/rest", response_class=HTMLResponse)
    def rest(request: Request):
        limit = w.get("rest_limit", 10)
        budget = w.get("rest_budget_minutes", 30)
        items = [dict(r) for r in store.q(
            """SELECT i.id, i.title, s.name sname, i.published_at FROM item i JOIN source s ON s.id=i.source_id
               WHERE i.is_rest=1 ORDER BY i.published_at DESC, i.id DESC LIMIT ?""", (limit,))]
        store.log_usage("rest_open", "rest")
        return TPL.TemplateResponse(request, "rest.html", {
            "windows": aw, "items": items, "budget": budget, "limit": limit, "today": time.strftime("%Y-%m-%d")
        })

    @app.post("/submit")
    def submit(url: str = Form(...), title: str = Form(""), text: str = Form(""), window: str = Form("morning"), date: str = Form(None)):
        win = window if window in aw else next(iter(aw))
        ann = annotator or _default_annotator()
        res = pipeline.submit_manual(store, ann, url=url, title=title, text=text, window=win, today=date or time.strftime("%Y-%m-%d"), w=w)
        return JSONResponse(res, status_code=200 if res["ok"] else 400)

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request):
        rows = report_mod.build(store)
        return TPL.TemplateResponse(request, "report.html", {
            "windows": aw, "rows": rows, "min_sample": report_mod.MIN_SAMPLE, "today": time.strftime("%Y-%m-%d")
        })

    @app.post("/feedback")
    def feedback(item_id: int = Form(...), kind: str = Form(...), reason: str = Form(None)):
        if kind not in FB_LABEL:
            return JSONResponse({"ok": False}, status_code=400)
        if not store.q("SELECT 1 FROM item WHERE id=?", (item_id,)):
            return JSONResponse({"ok": False, "error": "条目不存在"}, status_code=404)
        from .db import classify_signal
        fid = store.add_feedback(item_id, kind, reason)
        sig = classify_signal(kind, reason)
        lbl = FB_LABEL[kind]
        text = f"{lbl}（{reason}）" if reason else lbl
        return {"ok": True, "id": fid, "kind": kind, "reason": reason or "", "signal_type": sig, "label": text}

    @app.post("/feedback/{feedback_id}/reason")
    def feedback_reason(feedback_id: int, reason: str = Form(...)):
        res = store.set_feedback_reason(feedback_id, reason)
        if not res:
            return JSONResponse({"ok": False}, status_code=404)
        kind, rsn, sig = res
        lbl = FB_LABEL.get(kind, kind)
        text = f"{lbl}（{rsn}）" if rsn else lbl
        return {"ok": True, "id": feedback_id, "kind": kind, "reason": rsn, "signal_type": sig, "label": text}

    @app.delete("/feedback/{item_id}")
    def undo_feedback(item_id: int):
        n = store.undo_feedback(item_id)
        return {"ok": True, "removed": n}

    @app.get("/go/{item_id}")
    def go(item_id: int):
        r = store.q("SELECT url FROM item WHERE id=?", (item_id,))
        if not r:
            return JSONResponse({"ok": False}, status_code=404)
        target = (r[0]["url"] or "").strip()
        if not pipeline.is_http_url(target):
            return JSONResponse({"ok": False, "error": "非法跳转协议"}, status_code=400)
        store.log_usage("click", None, item_id)
        return RedirectResponse(target)

    @app.get("/reminders.ics")
    def ics(request: Request):
        base = str(request.base_url)
        ev = []
        for k, v in aw.items():
            hh, mm = v["time"].split(":")
            ev.append(f"BEGIN:VEVENT\r\nUID:triage-{k}@local\r\nDTSTAMP:20260101T000000Z\r\n"
                      f"DTSTART;TZID=Asia/Shanghai:20260101T{hh}{mm}00\r\nRRULE:FREQ=DAILY\r\n"
                      f"SUMMARY:{v['label']}已就绪\r\nDESCRIPTION:{base}?window={k}\r\nURL:{base}?window={k}\r\n"
                      f"BEGIN:VALARM\r\nTRIGGER:PT0S\r\nACTION:DISPLAY\r\nDESCRIPTION:{v['label']}\r\nEND:VALARM\r\nEND:VEVENT\r\n")
        body = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//triage//CN\r\n" + "".join(ev) + "END:VCALENDAR\r\n"
        return HTMLResponse(body, media_type="text/calendar")

    return app
