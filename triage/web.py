import json
import os
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import merge, pipeline, report as report_mod
from .config import DATA_DIR, load_weights
from .db import Store

TPL = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
DOMAIN = {1: "宏观", 2: "产业", 3: "金融", 4: "城市", 5: "AI/能力", 8: "认知"}
HL = {"short": "短", "medium": "中", "long": "长"}
KIND = {"text": "", "video": "视频", "podcast": "播客"}


def current_window(w, now=None):
    now = now or datetime.now()
    hm = now.strftime("%H:%M")
    best = None
    for k, v in w["windows"].items():
        if v["time"] <= hm:
            best = k
    return (best, now.strftime("%Y-%m-%d")) if best else (None, None)


def _default_annotator():
    if os.environ.get("GEMINI_API_KEY"):
        from .llm import GeminiAnnotator
        return GeminiAnnotator()
    from .llm import OfflineAnnotator
    return OfflineAnnotator()


def create_app(store=None, weights=None, annotator=None):
    store = store or Store(DATA_DIR / "triage.db")
    w = weights or load_weights()
    app = FastAPI(title="个人信息分诊助手")

    def fetch_rows(date, window, tier):
        rows = store.q(
            """SELECT i.id,i.title,i.url,i.read_minutes,i.kind,i.meta_only,COALESCE(i.event_id,i.id) ev,
                      s.name sname,s.is_primary,c.* FROM placement p
               JOIN item i ON i.id=p.item_id JOIN card c ON c.item_id=i.id JOIN source s ON s.id=i.source_id
               WHERE p.run_date=? AND p.window=? AND p.tier=? ORDER BY p.rank""", (date, window, tier))
        out = []
        for r in rows:
            d = dict(r)
            d["numbers"] = json.loads(d["numbers_json"] or "[]")
            d["domain_name"] = DOMAIN.get(d["domain"], "")
            d["hl_name"] = HL.get(d["half_life"], "")
            d["kind_name"] = KIND.get(d["kind"], "")
            n_src, n_res = merge.event_stats(store, d["ev"])
            d["n_sources"], d["n_research"] = n_src, n_res
            if n_src > 1:
                d["event_items"] = [dict(x) for x in store.q(
                    """SELECT i.id, i.title, s.name sname, s.purpose FROM item i JOIN source s ON s.id=i.source_id
                       WHERE COALESCE(i.event_id,i.id)=? ORDER BY i.id""", (d["ev"],))]
            else:
                d["event_items"] = []
            out.append(d)
        return out

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, window: str = None, date: str = None):
        if not window:
            window, date = current_window(w)
        date = date or time.strftime("%Y-%m-%d")
        if window not in w["windows"]:
            window = None
        ctx = {"windows": w["windows"], "window": window, "date": date, "wcfg": w["windows"].get(window)}
        if window:
            heads = fetch_rows(date, window, "headline")
            sec = fetch_rows(date, window, "secondary")
            over = store.q("SELECT COUNT(*) n FROM placement WHERE run_date=? AND window=? AND tier='overflow'", (date, window))[0]["n"]
            generated = bool(store.q("SELECT 1 FROM placement WHERE run_date=? AND window=? LIMIT 1", (date, window))) or \
                bool(store.q("SELECT 1 FROM fetch_log WHERE run_date=? LIMIT 1", (date,)))
            fails = store.q("""SELECT s.name, f.error FROM fetch_log f JOIN source s ON s.id=f.source_id
                WHERE f.run_date=? AND f.ok=0 AND f.id IN (SELECT MAX(id) FROM fetch_log WHERE run_date=? GROUP BY source_id)""", (date, date))
            offline = any(r["offline"] for r in heads + sec)
            ctx.update(heads=heads, sec=sec, over=over, fails=fails, generated=generated, offline=offline)
            store.log_usage("page_open", window)
        return TPL.TemplateResponse(request, "index.html", ctx)

    @app.get("/rest", response_class=HTMLResponse)
    def rest(request: Request):
        limit = w.get("rest_limit", 10)
        budget = w.get("rest_budget_minutes", 30)
        items = [dict(r) for r in store.q(
            """SELECT i.id, i.title, s.name sname, i.published_at FROM item i JOIN source s ON s.id=i.source_id
               WHERE i.is_rest=1 ORDER BY i.published_at DESC, i.id DESC LIMIT ?""", (limit,))]
        store.log_usage("rest_open", "rest")
        return TPL.TemplateResponse(request, "rest.html", {
            "windows": w["windows"], "items": items, "budget": budget, "limit": limit, "today": time.strftime("%Y-%m-%d")
        })

    @app.post("/submit")
    def submit(url: str = Form(...), title: str = Form(""), text: str = Form(""), window: str = Form("morning"), date: str = Form(None)):
        win = window if window in w["windows"] else "morning"
        ann = annotator or _default_annotator()
        res = pipeline.submit_manual(store, ann, url=url, title=title, text=text, window=win, today=date or time.strftime("%Y-%m-%d"), w=w)
        return JSONResponse(res, status_code=200 if res["ok"] else 400)

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request):
        rows = report_mod.build(store)
        return TPL.TemplateResponse(request, "report.html", {
            "windows": w["windows"], "rows": rows, "min_sample": report_mod.MIN_SAMPLE, "today": time.strftime("%Y-%m-%d")
        })

    @app.post("/feedback")
    def feedback(item_id: int = Form(...), kind: str = Form(...), reason: str = Form(None)):
        if kind not in ("worth", "not_needed", "move_up", "post_read_worth", "post_read_not"):
            return JSONResponse({"ok": False}, status_code=400)
        store.add_feedback(item_id, kind, reason)
        return {"ok": True}

    @app.get("/go/{item_id}")
    def go(item_id: int):
        r = store.q("SELECT url FROM item WHERE id=?", (item_id,))
        if not r:
            return JSONResponse({"ok": False}, status_code=404)
        store.log_usage("click", None, item_id)
        return RedirectResponse(r[0]["url"])

    @app.get("/reminders.ics")
    def ics(request: Request):
        base = str(request.base_url)
        ev = []
        for k, v in w["windows"].items():
            hh, mm = v["time"].split(":")
            ev.append(f"BEGIN:VEVENT\r\nUID:triage-{k}@local\r\nDTSTAMP:20260101T000000Z\r\n"
                      f"DTSTART;TZID=Asia/Shanghai:20260101T{hh}{mm}00\r\nRRULE:FREQ=DAILY\r\n"
                      f"SUMMARY:{v['label']}已就绪\r\nDESCRIPTION:{base}?window={k}\r\nURL:{base}?window={k}\r\n"
                      f"BEGIN:VALARM\r\nTRIGGER:PT0S\r\nACTION:DISPLAY\r\nDESCRIPTION:{v['label']}\r\nEND:VALARM\r\nEND:VEVENT\r\n")
        body = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//triage//CN\r\n" + "".join(ev) + "END:VCALENDAR\r\n"
        return HTMLResponse(body, media_type="text/calendar")

    return app
