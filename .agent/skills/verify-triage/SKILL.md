---
name: verify-triage
description: "Drive and verify 个人信息分诊助手 (triage) end to end — FastAPI web UI, CLI pipeline, and isolated SQLite state — using disposable TRIAGE_DATA and proof artifacts. Reach for this whenever verifying UI routes, feedback persistence, archive transparency, manual submit, or CLI window runs."
---

# Verify triage (个人信息分诊助手)

Run this skill to prove user-facing behavior of `triage` against a real running server, real CLI invocations, and a real isolated SQLite database. Read [features/README.md](./features/README.md) first, then follow the matching feature recipe.

## Surface & Isolation

- **Primary surface:** Desktop FastAPI + Jinja2 Web UI (`triage/web.py`, templates in `triage/templates/`) served via `uvicorn` on `127.0.0.1:<port>`.
- **Secondary surfaces:** CLI (`.\.venv\Scripts\python -m triage <cmd>`) and SQLite database (`TRIAGE_DATA/triage.db`).
- **Isolation rules:**
  - `triage/config.py` reads `TRIAGE_DATA` (`os.environ.get("TRIAGE_DATA", ROOT / "data")`). Verification runs ALWAYS point `TRIAGE_DATA` at a disposable directory under `$env:TEMP\triage-verify-data\<run_id>` — never `<repo>/data`.
  - Verification servers default to port `18765`, leaving the user's production port `8765` untouched. Two verification runs can run concurrently by passing distinct `--port` and `--run-id` values.
  - **Offline API isolation:** `triage/config.py` loads `<repo>/.env` using `os.environ.setdefault()`. If `GEMINI_API_KEY` is absent from the process env, `.env` populates it and `POST /submit` calls the live Gemini API. The helper script explicitly sets `GEMINI_API_KEY=""` and `OPENAI_API_KEY=""` in every child process so `web.py:_default_annotator()` uses `OfflineAnnotator` with zero network LLM calls.

## Launch

Start a seeded, isolated verification instance from an empty data directory (runs migrations via `Store`, seeds `morning` from `samples/*.xml` with `--offline`, launches `triage serve --port 18765`, and polls until the rendered page is usable):

```powershell
.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py launch --port 18765 --run-id verify-01 --seed-windows morning
```

- **Ready condition:** `GET http://127.0.0.1:18765/?window=morning` returns HTTP `200`, contains `个人信息分诊`, and contains `今天到此结束` (or `今日全部`) with seeded DB rows — not merely an open TCP port.
- Record `state.state_path` and `state.proof_dir` from the JSON output. Every subsequent command takes `--state <state_path>`.
- Always tear down with the `cleanup` command below, even after a failed verification step.
- **Windows agent runner note:** If your shell harness terminates child process trees when a non-daemon command returns, run `launch` -> `doctor` -> drive commands -> `cleanup` inside a **single** PowerShell script wrapped in `try { ... } finally { ... }`.

## Doctor

Run this single read-only check before driving any feature or whenever an instance looks unhealthy:

```powershell
.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py doctor --state "<state_path>"
```

Exits `0` only when all seven checks pass:
1. `pid_alive`: the exact spawned server PID is still active.
2. `port_listening`: `127.0.0.1:<port>` is accepting connections.
3. `isolated_data_dir`: `TRIAGE_DATA` is NOT `<repo>/data`.
4. `proof_dir_separate`: `proof_dir` exists and is outside disposable `data_dir`.
5. `git_rev_match`: current `git rev-parse HEAD` matches the revision captured at launch.
6. `http_ready`: `GET /?window=<first_seed_window>` returns HTTP `200` with `个人信息分诊`.
7. `db_seeded`: read-only SQLite inspection confirms `item > 0` and `placement > 0`.

## Drive

Use `scripts/control_triage.py` (`http`, `cli`, `db`) for deterministic real-HTTP, CLI, and SQLite verification. Every route, form field, and DOM handle below comes directly from `triage/web.py` and `triage/templates/*.html`:

- **Web routes:**
  - `GET /?window=morning` / `GET /?window=noon` / `GET /?window=evening` / `GET /?window=all` (pass explicit `window` so behavior does not depend on local clock before `07:30`).
  - `GET /archive?status=dropped|shown|all&date=YYYY-MM-DD&q=<keyword>`
  - `GET /weekly?week=YYYY-Www`
  - `GET /rest`
  - `GET /report`
  - `GET /healthz` (JSON `{"ok": true, "db": "ok", "ts": "..."}`)
  - `GET /manifest.webmanifest` and `GET /icon.svg` (iPhone Safari PWA standalone install)
  - `GET /go/{item_id}` (returns `307` redirect to external URL and logs `click` in `usage_log`; pass `--no-follow` so verification does not hit external sites).
  - `GET /reminders.ics` (`text/calendar`)
  - `POST /feedback` (`item_id`, `kind` in `worth|neutral|not_needed|move_up|post_read_worth|post_read_neutral|post_read_not`, optional `reason`)
  - `POST /feedback/{feedback_id}/reason` (`reason` in `重复|与我无关|质量差`)
  - `DELETE /feedback/{item_id}` (soft-revokes feedback with `revoked=1`)
  - `POST /submit` (`url`, `title`, `text`, `window`, `date`)
- **CLI health check:**
  - `python -m triage doctor --offline --json` (4-layer local self-check: `sources`, `ai_api`, `backlog`, `task_logs`, `service`; omit `--offline` for live source/AI/egress probes; note `bilibili_space` sources require `BILIBILI_COOKIE` in `.env` during live probes and never print secrets).
- **Stable DOM handles & mobile (`393×852` M1) conventions:**
  - Headline cards: `.card[data-id]` (title box links directly to `/go/{id}`; no explicit `阅读原文 →` button)
  - Feedback bar per item: `#fb-{item_id}` with `data-recorded`, `data-promote` (`"0"` on headlines, `"1"` on secondary), `data-fbid`, `data-kind`, `data-reason`
  - Manual submit form: `#mform` (`input[name="url"]`, `input[name="title"]`, `textarea[name="text"]`, submit button `提交分诊`, status `#mmsg`, opened via `+ 导入`)
  - Mobile bottom navigation (`393×852`): `.m-tabs` fixed 4 items (`今日` / `周校准` / `休息` / `菜单`), `Cache-Control: no-store` on HTML responses
  - Post-read modal (client JS): `#modal-bg`, `#postread`, `#pr-title`
  - Rest zone timer (client JS): `#used`, `#over`
- **Browser / CDP proof for client-side JS:** `control_triage.py http` exercises the real FastAPI + Jinja2 server over HTTP, but does not execute inline `<script>` handlers. Whenever a change touches client-side JS (inline `.fb` button rendering, post-read `#modal-bg` modal on `visibilitychange`, `#mform` async submit, or `/rest` `localStorage` timer), also drive `http://127.0.0.1:<port>` using Antigravity's `browser` subagent (Chrome DevTools) and capture a screenshot into `proof_dir`.

## Evidence

- **Default proof directory:** `$env:TEMP\triage-verify-proof\<run_id>\<feature>\` (separate from disposable `$env:TEMP\triage-verify-data\<run_id>` so teardown never deletes proof).
- **Proof standards:**
  1. Exercise the real user-facing HTTP routes or CLI commands, never internal Python setters or test-only endpoints.
  2. Capture both the user action and the resulting state (before/after HTTP snapshots or CLI transcripts), not only the final screen.
  3. Verify persistence and side effects via a read-only second view (`control_triage.py db` SQLite query or a fresh `GET` reload).
  4. When using offline/sample mode (`--samples --offline` + `GEMINI_API_KEY=""`), confirm zero live network calls: `fetch_source(..., use_samples=True)` reads only `samples/*.xml` and `POST /submit` with `>= 40` chars of `text` skips `fetch_html_article()`. Remember that calling `POST /submit` with empty `text` still triggers a real HTTP fetch to `url`.
  5. Record which feature file and entry point produced each artifact. Report any unmet precondition honestly rather than weakening assertions.

## Cleanup

Always tear down the instance you started:

```powershell
.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cleanup --state "<state_path>"
```

- Kills ONLY the exact PID recorded in `<state_path>` (`taskkill /PID <pid> /T /F` on Windows; never kills by process name).
- Waits for the port to close and deletes ONLY disposable `data_dir` and `<state_path>`.
- Refuses to delete `<repo>/data` or `proof_dir`, and prints the surviving proof file list. Confirm `proof_dir_exists: true` and `proof_file_count > 0` after cleanup.

## Helpers

All verification operations run through [scripts/control_triage.py](./scripts/control_triage.py):

| Subcommand | Purpose | Example |
| --- | --- | --- |
| `launch` | Seed isolated DB and start `triage serve` | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py launch --port 18765 --run-id demo` |
| `doctor` | Read-only health check | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py doctor --state "<state>"` |
| `http` | Real HTTP request + HTML/JSON parser + artifact save | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=morning" --save window-triage/01.json` |
| `cli` | Run `python -m triage ...` against isolated DB | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cli --state "<state>" --save window-triage/cli.json -- run --window noon --samples --offline` |
| `db` | Read-only SQLite `SELECT`/`PRAGMA` check | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT COUNT(*) n FROM item" --save check.json` |
| `cleanup` | Kill exact PID, wipe `data_dir`, preserve `proof_dir` | `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cleanup --state "<state>"` |

## Feature Map

See [features/README.md](./features/README.md) for the maintained feature index and driving recipes.
