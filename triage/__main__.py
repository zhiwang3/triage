import argparse
import os
import socket
import sys
import time

from .config import DATA_DIR, active_windows
from .db import Store


def _configure_stdio() -> None:
    """Prevent Windows GBK console streams from raising UnicodeEncodeError on rare symbols."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except Exception:
            pass


def _can_bind(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def resolve_serve_port(host: str, port: int, *, explicit: bool = False, max_tries: int = 20) -> int:
    """Resolve a bindable loopback port, auto-falling back on default port collisions."""
    if _can_bind(host, port):
        return port
    cand = next((p for p in range(port + 1, port + 1 + max_tries) if _can_bind(host, p)), None)
    if explicit:
        hint = f"，请改用 --port {cand}" if cand else ""
        raise SystemExit(f"端口 {port} 不可用（已被占用或受 Windows 系统/动态端口保留）{hint}")
    if cand is not None:
        print(f"提示: 端口 {port} 已被占用或受系统保留，已自动切换至 http://{host}:{cand}", flush=True)
        return cand
    raise SystemExit(f"端口 {port}-{port + max_tries} 均不可用，请手动指定 --port")


def main():
    _configure_stdio()
    p = argparse.ArgumentParser(prog="triage")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="采集并生成某窗口")
    r.add_argument("--window", required=True, choices=list(active_windows()))
    r.add_argument("--samples", action="store_true", help="使用 samples/ 样例数据,不联网")
    r.add_argument("--offline", action="store_true", help="不调用大模型,用规则替身(仅测试)")
    r.add_argument("--model", help="指定标注模型,如 gemini:gemini-flash-latest 或 openai:deepseek-chat")
    r.add_argument("--force", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=None, help="监听端口(默认 8765，被占用时自动顺延)")
    s.add_argument("--offline", action="store_true", help="离线模式: 手动提交不调用大模型")
    sub.add_parser("report", help="生成信息源价值评估报告(Markdown)")
    ev = sub.add_parser("eval", help="多模型对比评测(抽样本地文章跑多个模型并生成对照报告)")
    ev.add_argument("--models", default="gemini:gemini-flash-latest,gemini:gemini-flash-lite-latest",
                    help="逗号分隔的模型列表,如 gemini:gemini-flash-latest,openai:deepseek-chat 或 offline")
    ev.add_argument("--limit", type=int, default=8, help="抽样篇数,默认 8")
    bm = sub.add_parser("benchmark", help="用 data/golden_set.json 跑离线回归,对比改前改后精确率与召回率")
    bm.add_argument("--model", help="指定模型,默认 Gemini")
    bm.add_argument("--hard-only", action="store_true", help="只跑全部正向样本 + 改前误判为 high 的难负样本(省配额)")
    bm.add_argument("--delay", type=float, default=4.2, help="每次请求间隔秒数,防 429")
    sub.add_parser("clear-personal", help="一键清除阅读日志与反馈")
    sub.add_parser("export", help="导出反馈与使用日志为 JSON")
    doc = sub.add_parser("doctor", help="4 层系统自检（信源 / AI / 积压 / 定时日志 / 服务）")
    doc.add_argument("--offline", action="store_true", help="跳过外网探测（仅查本地库、日志与服务）")
    doc.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    doc.add_argument("--days", type=int, default=3, help="检查最近几天的定时任务日志（默认 3）")
    doc.add_argument("--port", type=int, default=None, help="指定 Web 服务端口（默认自动探测）")
    a = p.parse_args()
    store = Store(DATA_DIR / "triage.db")

    if a.cmd == "run":
        from .llm import make_annotator
        from .pipeline import run_window
        if a.offline or (a.samples and not a.model and not os.environ.get("GEMINI_API_KEY")):
            ann = make_annotator("offline")
        else:
            ann = make_annotator(a.model)
        print(run_window(store, ann, a.window, use_samples=a.samples, force=a.force))
    elif a.cmd == "serve":
        import uvicorn
        from .llm import make_annotator
        from .web import create_app
        explicit = a.port is not None
        req_port = a.port if explicit else int(os.environ.get("TRIAGE_PORT", "8765"))
        port = resolve_serve_port("127.0.0.1", req_port, explicit=explicit)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "server.port").write_text(str(port), encoding="utf-8")
        print(f"服务地址: http://127.0.0.1:{port}", flush=True)
        ann = make_annotator("offline") if a.offline else None
        uvicorn.run(create_app(store, annotator=ann), host="127.0.0.1", port=port)
    elif a.cmd == "report":
        from . import report as report_mod
        md = report_mod.render(report_mod.build(store))
        reports_dir = DATA_DIR / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        out = reports_dir / f"source_report_{time.strftime('%Y%m%d')}.md"
        out.write_text(md, encoding="utf-8")
        print(md)
        print(f"已保存至: {out}")
    elif a.cmd == "eval":
        from . import eval as eval_mod
        specs = [x.strip() for x in a.models.split(",") if x.strip()]
        md = eval_mod.render_eval(eval_mod.run_eval(store, specs, limit=a.limit))
        reports_dir = DATA_DIR / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        out = reports_dir / f"model_eval_{time.strftime('%Y%m%d')}.md"
        out.write_text(md, encoding="utf-8")
        print(md)
        print(f"已保存至: {out}")
    elif a.cmd == "benchmark":
        from . import benchmark as bm_mod, report as report_mod
        items = bm_mod.load_golden()
        if a.hard_only:
            items = [x for x in items if x["fk"] in report_mod.POS or x.get("lv") == "high"]
        res = bm_mod.run_benchmark(items, model_spec=a.model, delay=a.delay)
        md = bm_mod.render_benchmark(res)
        reports_dir = DATA_DIR / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        out = reports_dir / f"benchmark_{time.strftime('%Y%m%d_%H%M')}.md"
        out.write_text(md, encoding="utf-8")
        print(md)
        print(f"已保存至: {out}")
    elif a.cmd == "clear-personal":
        store.clear_personal(); print("已清除")
    elif a.cmd == "export":
        import json
        out = DATA_DIR / f"export_{time.strftime('%Y%m%d')}.json"
        out.write_text(json.dumps({t: [dict(x) for x in store.q(f"SELECT * FROM {t}")] for t in ("feedback", "usage_log")},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        print(out)
    elif a.cmd == "doctor":
        import json
        from . import doctor as doc_mod
        res = doc_mod.run_doctor(store, check_network=not a.offline, days=a.days, data_dir=DATA_DIR, port=a.port)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(doc_mod.render_doctor(res))
        sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
