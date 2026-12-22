# Triage verification map

This directory is the maintained source for verifying the user-facing behavior of 个人信息分诊助手 (`triage`). Read this index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Launch `triage` at `http://127.0.0.1:18765` with a disposable `TRIAGE_DATA` directory via `control_triage.py launch --port 18765 --run-id <run_id> --seed-windows morning`.
- Isolate offline verification with `GEMINI_API_KEY=""` and `OPENAI_API_KEY=""` (enforced automatically by `control_triage.py`).
- Run `control_triage.py doctor --state "<state_path>"` and require exit code `0`, `isolated_data_dir: true`, `git_rev_match: true`, and `db_seeded: true`.
- Never drive the user's production port (`8765`) or production database (`data/triage.db`).

## Driving conventions

- Start every recipe from the baseline state unless its preconditions state otherwise.
- Invoke `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py` for HTTP, CLI, and read-only SQLite steps; pass `--no-follow` when probing `/go/{item_id}` redirects.
- Use stable route paths, form field names, and DOM attributes (`[data-id]`, `#fb-{id}`, `data-recorded`, `#mform`, `#modal-bg`, `#over`) rather than visual coordinates.
- When proving client-side JavaScript rendering or modals, drive the same `http://127.0.0.1:18765` URL in Chrome via the `browser` subagent and save screenshots into `proof_dir`.
- Always run `control_triage.py cleanup --state "<state_path>"` after every run (including failed runs). Never delete `proof_dir` during cleanup.

## Proof and skip reporting

- Capture both the action and the resulting state, not only the final page.
- HTTP/UI proof includes the request, response status, parsed DOM/JSON summary, and saved raw response in `proof_dir`.
- CLI proof includes the exact command, stdout, stderr, and exit code.
- Mutation proof includes a read-only second view of stored rows via `control_triage.py db` plus a fresh `GET` reload.
- Record the feature ID and entry point used with every artifact.
- Report any unmet precondition or browser-only step that was skipped, with the exact command or limitation. Never weaken a journey or mark a skipped path verified.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with control_triage` starts with `Preconditions:` and pairs each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation internals out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

- [Window triage and browsing](./window-triage.md) covers CLI window generation, idempotency, `--force`, Web window views, score breakdown, and `/go/{id}` click logging.
- [Feedback loop](./feedback-loop.md) covers three-state card feedback, optional negative reasons, soft-revoke undo, and the post-read modal.
- [Archive transparency](./archive-transparency.md) covers `/archive` status tabs, date and keyword filters, score formulas, and `move_up` recovery.
- Weekly calibration (`GET /weekly?week=YYYY-Www`) covers medium/long half-life weekly picks, deterministic 10-item dropped/overflow miss-rate sampling (`POST /feedback`), secondary `move_up` count, and expired `focus` reminders.
- Health check and mobile PWA covers `triage doctor --offline --json` (5 checks: `sources`, `ai_api`, `backlog`, `task_logs`, `service`), `GET /healthz`, `GET /manifest.webmanifest`, `GET /icon.svg`, `Cache-Control: no-store` on HTML, and `393×852` M1 bottom-tab navigation (`.m-tabs`: `今日` / `周校准` / `休息` / `菜单`, `+ 导入`, title-box click to `/go/{id}`). Note that live `bilibili_space` probes use local `.env` `BILIBILI_COOKIE` (skipped in offline verification).
- [Manual submit](./manual-submit.md) covers `#mform` / `POST /submit` text ingestion, missing-text error handling, duplicate rejection, and immediate placement.
- [Report, rest zone, and calendar](./report-and-rest.md) covers `/report`, CLI `triage report`, `/rest` independent rest zone, and `/reminders.ics`.
