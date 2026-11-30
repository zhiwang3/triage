#!/usr/bin/env python3
"""Isolated verification control harness for 个人信息分诊助手 (triage).

Provides launch, doctor, http, cli, db, and cleanup subcommands against a
disposable TRIAGE_DATA directory and isolated port, without touching data/triage.db
or live LLM APIs.
"""

import argparse
import ctypes
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[4]
PROD_DATA_DIR = (REPO_ROOT / "data").resolve()


def _git_head() -> str:
    res = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return res.stdout.strip() if res.returncode == 0 else "unknown"


def _is_port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_exact_pid(pid: int) -> None:
    if not _is_pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    else:
        import signal
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _isolated_env(data_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["TRIAGE_DATA"] = str(data_dir)
    # Explicitly override .env via empty string so config.py's setdefault()
    # cannot load live keys and web.py/_default_annotator() stays offline.
    env["GEMINI_API_KEY"] = ""
    env["OPENAI_API_KEY"] = ""
    env["PYTHONUTF8"] = "1"
    return env


def _assert_safe_data_dir(data_dir: Path) -> None:
    resolved = data_dir.resolve()
    if resolved == PROD_DATA_DIR or resolved == REPO_ROOT.resolve():
        raise SystemExit(f"REFUSED: data_dir resolves to protected path: {resolved}")
    try:
        PROD_DATA_DIR.relative_to(resolved)
        raise SystemExit(f"REFUSED: data_dir contains production data dir: {resolved}")
    except ValueError:
        pass


def _load_state(path_str: str) -> dict:
    p = Path(path_str)
    if not p.exists():
        raise SystemExit(f"State file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _resolve_save_path(state: dict, save_arg: str | None) -> Path | None:
    if not save_arg:
        return None
    p = Path(save_arg)
    if not p.is_absolute():
        p = Path(state["proof_dir"]) / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def cmd_launch(args: argparse.Namespace) -> int:
    if not (REPO_ROOT / "triage").is_dir():
        print(json.dumps({"ok": False, "error": f"Invalid repo root: {REPO_ROOT}"}, ensure_ascii=False))
        return 1

    if _is_port_open(args.port):
        print(json.dumps({"ok": False, "error": f"Port {args.port} is already in use on 127.0.0.1"}, ensure_ascii=False))
        return 1

    run_id = args.run_id or f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    tmp_root = Path(tempfile.gettempdir())
    data_dir = Path(args.data_dir) if args.data_dir else (tmp_root / "triage-verify-data" / run_id)
    proof_dir = Path(args.proof_dir) if args.proof_dir else (tmp_root / "triage-verify-proof" / run_id)
    state_path = Path(args.state) if args.state else (data_dir / "state.json")

    _assert_safe_data_dir(data_dir)
    if proof_dir.resolve() == data_dir.resolve() or str(proof_dir.resolve()).startswith(str(data_dir.resolve()) + os.sep):
        raise SystemExit(f"REFUSED: proof_dir ({proof_dir}) must live outside disposable data_dir ({data_dir})")

    data_dir.mkdir(parents=True, exist_ok=True)
    proof_dir.mkdir(parents=True, exist_ok=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)

    env = _isolated_env(data_dir)
    windows = [w.strip() for w in args.seed_windows.split(",") if w.strip()]
    if not windows:
        windows = ["morning"]

    seed_results = {}
    for win in windows:
        res = subprocess.run(
            [sys.executable, "-m", "triage", "run", "--window", win, "--samples", "--offline"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        (data_dir / f"seed_{win}.log").write_text(
            f"EXIT={res.returncode}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}\n",
            encoding="utf-8",
        )
        seed_results[win] = {"exit_code": res.returncode, "stdout": res.stdout.strip(), "stderr": res.stderr.strip()}
        if res.returncode != 0:
            print(json.dumps({"ok": False, "error": f"Seed failed for window={win}", "seed": seed_results}, ensure_ascii=False, indent=2))
            return 1

    server_log = data_dir / "server.log"
    log_fh = server_log.open("wb")
    popen_kwargs = {
        "cwd": str(REPO_ROOT),
        "env": env,
        "stdout": log_fh,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(
        [sys.executable, "-m", "triage", "serve", "--port", str(args.port)],
        **popen_kwargs,
    )
    log_fh.close()

    base_url = f"http://127.0.0.1:{args.port}"
    probe_url = f"{base_url}/?window={windows[0]}"
    ready = False
    last_err = ""
    deadline = time.time() + 20.0
    while time.time() < deadline:
        if proc.poll() is not None:
            last_err = f"Server exited early with code {proc.returncode}"
            break
        try:
            r = httpx.get(probe_url, timeout=2.0)
            if r.status_code == 200 and "个人信息分诊" in r.text and ("今天到此结束" in r.text or "今日全部" in r.text):
                ready = True
                break
            last_err = f"HTTP {r.status_code}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.35)

    if not ready:
        _kill_exact_pid(proc.pid)
        log_tail = server_log.read_text(encoding="utf-8", errors="replace")[-2000:] if server_log.exists() else ""
        print(json.dumps({"ok": False, "error": f"Server did not reach ready state: {last_err}", "server_log_tail": log_tail}, ensure_ascii=False, indent=2))
        return 1

    state = {
        "run_id": run_id,
        "pid": proc.pid,
        "port": args.port,
        "url": base_url,
        "data_dir": str(data_dir.resolve()),
        "proof_dir": str(proof_dir.resolve()),
        "state_path": str(state_path.resolve()),
        "server_log": str(server_log.resolve()),
        "git_rev": _git_head(),
        "seed_windows": windows,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "state": state, "seed_results": seed_results}, ensure_ascii=False, indent=2))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    state = _load_state(args.state)
    data_dir = Path(state["data_dir"])
    proof_dir = Path(state["proof_dir"])
    db_path = data_dir / "triage.db"
    first_win = (state.get("seed_windows") or ["morning"])[0]
    probe_url = f"{state['url']}/?window={first_win}"

    checks = {}
    checks["pid_alive"] = _is_pid_alive(int(state["pid"]))
    checks["port_listening"] = _is_port_open(int(state["port"]))
    checks["isolated_data_dir"] = data_dir.resolve() != PROD_DATA_DIR
    checks["proof_dir_separate"] = proof_dir.exists() and not str(proof_dir.resolve()).startswith(str(data_dir.resolve()) + os.sep)
    cur_rev = _git_head()
    checks["git_rev_match"] = (cur_rev == state.get("git_rev"))

    http_ok = False
    http_status = None
    try:
        r = httpx.get(probe_url, timeout=5.0)
        http_status = r.status_code
        http_ok = (r.status_code == 200 and "个人信息分诊" in r.text)
    except Exception:
        http_ok = False
    checks["http_ready"] = http_ok

    db_counts = {}
    db_ok = False
    if db_path.exists():
        try:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
            for tbl in ("source", "item", "card", "placement", "feedback", "usage_log"):
                db_counts[tbl] = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            con.close()
            db_ok = db_counts.get("item", 0) > 0 and db_counts.get("placement", 0) > 0
        except Exception as exc:
            db_counts["error"] = str(exc)
    checks["db_seeded"] = db_ok

    all_ok = all(checks.values())
    out = {
        "ok": all_ok,
        "url": state["url"],
        "probe_url": probe_url,
        "http_status": http_status,
        "pid": state["pid"],
        "data_dir": str(data_dir),
        "proof_dir": str(proof_dir),
        "git_rev": cur_rev,
        "checks": checks,
        "db_counts": db_counts,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


def _parse_html_summary(html_text: str) -> dict:
    soup = BeautifulSoup(html_text, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    h2 = soup.find("h2").get_text(strip=True) if soup.find("h2") else ""
    cards = [c.get("data-id") for c in soup.select(".card[data-id]")]
    fb_boxes = []
    for box in soup.select(".fb"):
        bid = box.get("id", "")
        fb_boxes.append({
            "id": bid,
            "item_id": bid.replace("fb-", ""),
            "recorded": box.get("data-recorded", ""),
            "promote": box.get("data-promote", ""),
            "fbid": box.get("data-fbid", ""),
            "kind": box.get("data-kind", ""),
            "reason": box.get("data-reason", ""),
        })
    warnings = [w.get_text(" ", strip=True) for w in soup.select(".warn")]
    banners = [b.get_text(" ", strip=True) for b in soup.select(".banner")]
    tag_p = soup.select_one("p.tag")
    return {
        "title": title,
        "h2": h2,
        "summary_tag": tag_p.get_text(" ", strip=True) if tag_p else "",
        "headline_card_ids": cards,
        "fb_box_count": len(fb_boxes),
        "fb_boxes": fb_boxes,
        "warnings": warnings,
        "banners": banners,
        "has_end_marker": "今天到此结束" in html_text,
    }


def cmd_http(args: argparse.Namespace) -> int:
    state = _load_state(args.state)
    path = args.path if args.path.startswith("/") else f"/{args.path}"
    url = f"{state['url']}{path}"
    form_data = {}
    for pair in args.form or []:
        if "=" not in pair:
            raise SystemExit(f"Invalid --form entry (expected key=value): {pair}")
        k, v = pair.split("=", 1)
        form_data[k] = v

    with httpx.Client(follow_redirects=not args.no_follow, timeout=15.0) as client:
        req_kwargs = {}
        if form_data:
            req_kwargs["data"] = form_data
        resp = client.request(args.method.upper(), url, **req_kwargs)

    ctype = resp.headers.get("content-type", "")
    parsed = None
    if "application/json" in ctype:
        try:
            parsed = resp.json()
        except Exception:
            parsed = None
    elif "text/html" in ctype:
        parsed = _parse_html_summary(resp.text)

    save_path = _resolve_save_path(state, args.save)
    payload = {
        "method": args.method.upper(),
        "url": url,
        "form": form_data,
        "status_code": resp.status_code,
        "location": resp.headers.get("location", ""),
        "content_type": ctype,
        "parsed": parsed,
        "saved_to": str(save_path) if save_path else "",
    }
    if save_path:
        artifact = dict(payload)
        artifact["body"] = resp.text
        save_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_cli(args: argparse.Namespace) -> int:
    state = _load_state(args.state)
    data_dir = Path(state["data_dir"])
    env = _isolated_env(data_dir)
    cmd_args = list(args.cli_args)
    if cmd_args and cmd_args[0] == "--":
        cmd_args = cmd_args[1:]
    if not cmd_args:
        raise SystemExit("No triage CLI arguments provided after --")

    full_cmd = [sys.executable, "-m", "triage", *cmd_args]
    res = subprocess.run(
        full_cmd,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    save_path = _resolve_save_path(state, args.save)
    payload = {
        "command": full_cmd,
        "exit_code": res.returncode,
        "stdout": res.stdout,
        "stderr": res.stderr,
        "saved_to": str(save_path) if save_path else "",
    }
    if save_path:
        save_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return res.returncode


def cmd_db(args: argparse.Namespace) -> int:
    state = _load_state(args.state)
    sql = args.sql.strip()
    head = sql.split(None, 1)[0].upper() if sql else ""
    if head not in ("SELECT", "PRAGMA", "WITH"):
        raise SystemExit("REFUSED: db subcommand is strictly read-only (SELECT / PRAGMA / WITH only)")

    db_path = Path(state["data_dir"]) / "triage.db"
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute(sql).fetchall()]
    finally:
        con.close()

    save_path = _resolve_save_path(state, args.save)
    payload = {
        "sql": sql,
        "row_count": len(rows),
        "rows": rows,
        "saved_to": str(save_path) if save_path else "",
    }
    if save_path:
        save_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    state = _load_state(args.state)
    pid = int(state["pid"])
    port = int(state["port"])
    data_dir = Path(state["data_dir"])
    proof_dir = Path(state["proof_dir"])
    state_path = Path(args.state)

    _assert_safe_data_dir(data_dir)
    if proof_dir.resolve() == data_dir.resolve() or str(proof_dir.resolve()).startswith(str(data_dir.resolve()) + os.sep):
        raise SystemExit(f"REFUSED: proof_dir ({proof_dir}) lies inside data_dir ({data_dir}); aborting cleanup to protect evidence")

    _kill_exact_pid(pid)
    deadline = time.time() + 5.0
    while time.time() < deadline and (_is_pid_alive(pid) or _is_port_open(port)):
        time.sleep(0.2)

    pid_stopped = not _is_pid_alive(pid)
    port_closed = not _is_port_open(port)

    data_removed = False
    if data_dir.exists():
        for _ in range(5):
            try:
                shutil.rmtree(data_dir)
                data_removed = not data_dir.exists()
                break
            except PermissionError:
                time.sleep(0.3)
    else:
        data_removed = True

    if state_path.exists():
        try:
            state_path.unlink()
        except OSError:
            pass

    proof_files = sorted(str(p.relative_to(proof_dir)) for p in proof_dir.rglob("*") if p.is_file()) if proof_dir.exists() else []
    out = {
        "ok": pid_stopped and port_closed and data_removed and proof_dir.exists(),
        "pid": pid,
        "pid_stopped": pid_stopped,
        "port": port,
        "port_closed": port_closed,
        "data_dir_removed": data_removed,
        "proof_dir": str(proof_dir),
        "proof_dir_exists": proof_dir.exists(),
        "proof_file_count": len(proof_files),
        "proof_files": proof_files,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


def main() -> int:
    p = argparse.ArgumentParser(description="Control harness for verify-triage")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("launch", help="Seed isolated TRIAGE_DATA and launch triage serve")
    pl.add_argument("--port", type=int, default=18765)
    pl.add_argument("--run-id", default="")
    pl.add_argument("--seed-windows", default="morning")
    pl.add_argument("--data-dir", default="")
    pl.add_argument("--proof-dir", default="")
    pl.add_argument("--state", default="")
    pl.set_defaults(func=cmd_launch)

    pd = sub.add_parser("doctor", help="Read-only health check on a launched instance")
    pd.add_argument("--state", required=True)
    pd.set_defaults(func=cmd_doctor)

    ph = sub.add_parser("http", help="Send a real HTTP request and capture structured proof")
    ph.add_argument("--state", required=True)
    ph.add_argument("--method", default="GET", choices=["GET", "POST", "DELETE"])
    ph.add_argument("--path", required=True)
    ph.add_argument("--form", action="append", default=[])
    ph.add_argument("--no-follow", action="store_true")
    ph.add_argument("--save", default="")
    ph.set_defaults(func=cmd_http)

    pc = sub.add_parser("cli", help="Run python -m triage <args> against isolated TRIAGE_DATA")
    pc.add_argument("--state", required=True)
    pc.add_argument("--save", default="")
    pc.add_argument("cli_args", nargs=argparse.REMAINDER)
    pc.set_defaults(func=cmd_cli)

    pdb = sub.add_parser("db", help="Read-only SQLite query against isolated triage.db")
    pdb.add_argument("--state", required=True)
    pdb.add_argument("--sql", required=True)
    pdb.add_argument("--save", default="")
    pdb.set_defaults(func=cmd_db)

    px = sub.add_parser("cleanup", help="Kill launched PID and delete disposable data_dir (keeps proof_dir)")
    px.add_argument("--state", required=True)
    px.set_defaults(func=cmd_cleanup)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
