import argparse
import os
import time

from .config import DATA_DIR
from .db import Store


def main():
    p = argparse.ArgumentParser(prog="triage")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="采集并生成某窗口")
    r.add_argument("--window", required=True, choices=["morning", "noon", "evening"])
    r.add_argument("--samples", action="store_true", help="使用 samples/ 样例数据,不联网")
    r.add_argument("--offline", action="store_true", help="不调用 Gemini,用规则替身(仅测试)")
    r.add_argument("--force", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    sub.add_parser("report", help="生成信息源价值评估报告(Markdown)")
    sub.add_parser("clear-personal", help="一键清除阅读日志与反馈")
    sub.add_parser("export", help="导出反馈与使用日志为 JSON")
    a = p.parse_args()
    store = Store(DATA_DIR / "triage.db")

    if a.cmd == "run":
        from .pipeline import run_window
        if a.offline or a.samples and not os.environ.get("GEMINI_API_KEY"):
            from .llm import OfflineAnnotator
            ann = OfflineAnnotator()
        else:
            from .llm import GeminiAnnotator
            ann = GeminiAnnotator()
        print(run_window(store, ann, a.window, use_samples=a.samples, force=a.force))
    elif a.cmd == "serve":
        import uvicorn
        from .web import create_app
        uvicorn.run(create_app(store), host="127.0.0.1", port=a.port)
    elif a.cmd == "report":
        from . import report as report_mod
        md = report_mod.render(report_mod.build(store))
        out = DATA_DIR / f"source_report_{time.strftime('%Y%m%d')}.md"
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


if __name__ == "__main__":
    main()
