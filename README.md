# Personal Information Triage Assistant

English | [简体中文](./README.zh-CN.md)

This local Python application collects articles, videos, and podcasts from configured sources. It scores each item with an LLM or a deterministic offline rule stub, and delivers a capped set of cards across fixed reading windows.

## Requirements

- Windows with PowerShell (for the bundled automation scripts) or any OS with Python 3.10+
- Virtual environment at `.venv` with packages from `requirements.txt`
- Optional API credentials in `.env` for live annotation and Bilibili feeds

## Quick start

### Install dependencies and run tests

Install the Python dependencies and run the test suite from the repository root.

```powershell
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
```

### Run in offline mode

Use offline mode to test the pipeline and web UI without API keys or external network calls. Sample feeds live in `samples/`.

```powershell
.\.venv\Scripts\python -m triage run --window morning --samples --offline
.\.venv\Scripts\python -m triage run --window noon --samples --offline
.\.venv\Scripts\python -m triage run --window evening --samples --offline
.\.venv\Scripts\python -m triage serve --offline
```

Open `http://127.0.0.1:8765` in your browser. If port `8765` is busy, `triage serve` selects the next free loopback port (up to 20 attempts) and records the port in `data/server.port`.

### Run in live mode

1. Create `.env` in the repository root (listed in `.gitignore`).
2. Add `GEMINI_API_KEY=<your-key>` to `.env`.
3. Run a window fetch and annotation pass, then start the server.

```powershell
.\.venv\Scripts\python -m triage run --window morning
.\.venv\Scripts\python -m triage serve
```

## Configure environment variables

`triage/config.py` loads `.env` automatically with `os.environ.setdefault`, so variables already set in your shell take precedence. Never commit `.env` or print credential values in logs.

- `GEMINI_API_KEY`. API key for Gemini annotation. Required unless you pass `--offline` or select an `openai:` model.
- `GEMINI_MODEL`. Primary Gemini model name. Defaults to `gemini-flash-latest`.
- `GEMINI_FALLBACK_MODEL`. Backup Gemini model used after transient errors. Defaults to `gemini-flash-lite-latest`.
- `OPENAI_API_KEY`. API key for OpenAI-compatible providers used with `--model openai:<model>` or `eval`.
- `OPENAI_BASE_URL`. Base URL for the OpenAI-compatible endpoint. Defaults to `https://api.openai.com/v1`.
- `OPENAI_MODEL`. Default model name for OpenAI-compatible calls. Defaults to `deepseek-chat`.
- `BILIBILI_COOKIE`. Read-only Bilibili cookie string used by `bilibili_space` sources in `config/sources.yaml`. Keep this value only in `.env`. Follow each target uploader on that account so the `feed/all` endpoint returns their videos.
- `TRIAGE_DATA`. Directory that stores `triage.db`, `server.port`, and `reports/`. Defaults to `data/`.
- `TRIAGE_PORT`. Default port for `triage serve` when you omit `--port`. Defaults to `8765`.

## CLI reference

Run commands with `.\.venv\Scripts\python -m triage <command>`.

### `run`

Fetches enabled sources, annotates pending items, merges duplicate events, and writes window placements.

```powershell
.\.venv\Scripts\python -m triage run --window morning
```

- `--window`. Required. Window name from `active_windows` in `config/weights.yaml` (`morning`, `noon`, or `evening` by default).
- `--samples`. Reads fixture feeds from `samples/` instead of fetching over the network.
- `--offline`. Uses `OfflineAnnotator` instead of calling an LLM. Also selected automatically when `--samples` is set without `--model` or `GEMINI_API_KEY`.
- `--model SPEC`. Overrides the annotator. Accepts `offline`, `gemini:<model>`, or `openai:<model>`.
- `--force`. Re-runs a window even when placements already exist for today.

The command prints a Python dict with these keys:

- `skipped`. Present and `True` if the window already ran today without `--force`.
- `failed`. List of `(source_id, error)` tuples for sources that failed to fetch.
- `new`. Count of newly inserted items.
- `annotate_failed`. Count of items whose annotation failed. Includes `last_annotate_error` when non-zero, and `aborted` after 3 consecutive failures.
- `deferred`. Count of pending items left over after hitting `max_annotate_per_run`.
- `headlines`, `classic`, `carryover`, `secondary`, `overflow`, `merged`. Placement counts for the run.

### `serve`

Starts the FastAPI web server bound strictly to `127.0.0.1`.

- `--port PORT`. Explicit loopback port. Exits with an error if the port is unavailable. When omitted, reads `TRIAGE_PORT` (default `8765`) and falls back to the next free port.
- `--offline`. Uses `OfflineAnnotator` for manual submissions on `POST /submit`.

### `doctor`

Runs a 4-layer self-check covering 5 checks: `sources`, `ai_api`, `backlog`, `task_logs`, and `service` (`/healthz`). Exits `0` when no check reports `fail`, and `1` otherwise.

- `--offline`. Skips live source, egress IP, and AI API network probes.
- `--json`. Prints structured JSON instead of plain text.
- `--days N`. Number of recent days to inspect in `data/reports/task_*.log`. Defaults to `3`.
- `--port PORT`. Specific loopback port to probe for `/healthz`. Defaults to `data/server.port`, then `8765` and `8766`.

### `report`

Builds a source value report from the database, prints Markdown, and saves `data/reports/source_report_YYYYMMDD.md`.

### `eval`

Evaluates multiple annotator models on sampled local articles and saves `data/reports/model_eval_YYYYMMDD.md`.

- `--models SPEC_LIST`. Comma-separated model specs. Defaults to `gemini:gemini-flash-latest,gemini:gemini-flash-lite-latest`.
- `--limit N`. Number of sampled items. Defaults to `8`.

### `benchmark`

Runs offline regression scoring against `data/golden_set.json` and saves `data/reports/benchmark_YYYYMMDD_HHMM.md`.

- `--model SPEC`. Model spec to test. Defaults to Gemini.
- `--hard-only`. Evaluates only positive samples and prior `high` false positives.
- `--delay SECONDS`. Wait time between requests. Defaults to `4.2`.

### `export` and `clear-personal`

- `export`. Writes the `feedback` and `usage_log` tables to `data/export_YYYYMMDD.json`.
- `clear-personal`. Deletes all rows from `feedback` and `usage_log`.

## HTTP routes and web UI

HTML responses include `Cache-Control: no-store` so mobile browsers reload fresh state after returning from the background.

### Pages and read endpoints

- `GET /`. Main triage view. Accepts `window` (`morning`, `noon`, `evening`, or `all`) and `date` (`YYYY-MM-DD`). Click a card title box to open the source through `/go/{item_id}`. Use **+ 导入** to open the manual import form.
- `GET /archive`. Historical and dropped item view. Accepts `status` (`dropped`, `shown`, or `all`), `date` (`YYYY-MM-DD`), and `q` (keyword search). The daily `dropped` view is capped at `archive_daily_limit`. Keyword search returns up to `120` rows.
- `GET /weekly`. Weekly calibration view. Accepts `week` (`YYYY-Www`). Shows up to 10 medium or long half-life picks, a deterministic 10-item dropped or overflow sample with miss-rate stats, the secondary `move_up` count, and expired `focus` entries.
- `GET /rest`. Independent rest zone for `rest: true` sources. Applies `rest_limit` and `rest_budget_minutes` without scoring or placement.
- `GET /report`. Source value evaluation table.
- `GET /healthz`. Health endpoint that queries SQLite and returns `{"ok": true, "db": "ok", "ts": "..."}`.
- `GET /manifest.webmanifest` and `GET /icon.svg`. PWA manifest and icon for iPhone Safari **Add to Home Screen**.
- `GET /reminders.ics`. Daily `text/calendar` reminders for active windows.
- `GET /go/{item_id}`. Records a `click` row in `usage_log` and returns a `307` redirect to the item URL. Rejects non-HTTP schemes with `400`.

### Write endpoints

- `POST /submit`. Manual import form fields `url`, `title`, `text`, `window`, and `date`. Fetches article HTML when `text` is empty. Rejects text shorter than 40 characters.
- `POST /feedback`. Form fields `item_id`, `kind`, and optional `reason`. Valid `kind` values are `worth`, `neutral`, `not_needed`, `move_up`, `post_read_worth`, `post_read_neutral`, and `post_read_not`.
- `POST /feedback/{feedback_id}/reason`. Updates the optional `reason` and recomputes `signal_type`.
- `DELETE /feedback/{item_id}`. Soft-revokes the latest active feedback row (`revoked=1`).

## Configuration reference

### `config/weights.yaml`

- Scoring weights: `relevance_weight`, `depth_weight`, `structural_bonus`, `multi_source_bonus`, `emotional_penalty`.
- Level thresholds: `level.high`, `level.mid`.
- Windows: `active_windows` (subset of `windows` keys) and `windows` (`morning`, `noon`, and `evening`, each with `label`, `time`, `headlines`, and `minutes`). When `active_windows` contains 1 window, `triage/config.py` sums headline quotas and minutes across all defined windows.
- Caps and pacing: `secondary`, `rest_budget_minutes`, `rest_limit`, `archive_daily_limit`, `max_age_days`, `per_source_limit`, `bilibili_gap`, `bilibili_feed_pages`, `max_annotate_per_run`, `annotate_delay`, `carryover_days`, `evening_classic_slots`.

### `config/goals.yaml`

- Metadata: `version`, `review_quarter`.
- Domain mapping: `coarse_domains` (4 domains: `1` macro and finance, `2` industry and business, `3` AI and workflow, `4` cognition and methods) and `legacy_domain_map`.
- Scoring prompt inputs: `goals` (4 core targets) and `mute_rules` (4 explicit down-rank rules).
- Temporary topics: `focus` list items with `title`, `criteria`, and `deadline` (`YYYY-MM-DD`). Active items append `+f` to `prompt_version`. Expired items appear on `/weekly`.

### `config/sources.yaml`

Entries under `sources` define each feed with these fields:

- `id`, `name`, `status` (`enabled`, `paused`, or `pending`).
- `primary_domain` (optional coarse domain number), `is_primary`, `purpose`, `kind` (`text`, `video`, or `podcast`).
- Optional flags: `pinned: true` forces items into headline eligibility. `rest: true` routes items to `/rest` and skips Bilibili caption fetches.
- `channel`: supports `rss`, `html_list`, `youtube_rss`, `podcast_rss`, `bilibili_space`, and `manual`.
- Optional `fallback` feed config and `sample` path for `--samples`.

## Windows scripts, Tailscale, and iPhone access

All bundled scripts live in `scripts/`.

- `scripts/open_triage.bat`. Starts `triage serve` minimized if the port in `data/server.port` (default `8765`) is not listening, then opens `http://127.0.0.1:<port>/?window=all`.
- `scripts/run_now.bat [window] [flags]`. Picks `morning` (before 12:00), `noon` (12:00 to 17:59), or `evening` (18:00 and later) when you omit `window`, then runs `python -m triage run`.
- `scripts/setup_windows_tasks.ps1`. Registers Windows Task Scheduler jobs (`TriageMorning`, `TriageNoon`, `TriageEvening`) that append logs to `data/reports/task_morning.log`, `data/reports/task_noon.log`, and `data/reports/task_evening.log`. Accepts `-MorningTime "07:00"`, `-NoonTime "12:00"`, `-EveningTime "20:30"`, and `-Remove`.
- `scripts/start_triage_tailscale.ps1`. Idempotently starts the server on `127.0.0.1`, verifies `/healthz`, and maps `tailscale serve --https=8443` to the bound loopback port without modifying port `443`. Accepts `-HttpsPort 8443`, `-DefaultPort 8765`, and `-NoTailscale`.
- `scripts/install_autostart.ps1`. Writes `TriageAutoStart.vbs` into your Windows Startup folder (no administrator rights required) and runs `scripts/start_triage_tailscale.ps1`. Accepts `-HttpsPort 8443` and `-DefaultPort 8765`.
- `scripts/uninstall_autostart.ps1`. Deletes `TriageAutoStart.vbs`. Accepts `-HttpsPort 8443` and `-DisableTailscale` (turns off `tailscale serve` on that HTTPS port).

### Install daily scheduled tasks

```powershell
.\scripts\setup_windows_tasks.ps1
```

To customize times or remove the tasks:

```powershell
.\scripts\setup_windows_tasks.ps1 -MorningTime "07:15" -NoonTime "12:00" -EveningTime "20:30"
.\scripts\setup_windows_tasks.ps1 -Remove
```

### Enable private Tailscale access and iPhone PWA

1. Run the autostart installer (which also starts the server and configures Tailscale HTTPS on port `8443`):

```powershell
.\scripts\install_autostart.ps1
```

2. Connect Tailscale on your iPhone and open `https://<your-tailscale-host>:8443` in Safari.
3. Tap **Share**, then tap **Add to Home Screen**.

The mobile layout fixes 4 bottom tabs: **今日**, **周校准**, **休息**, and **菜单**.

To remove autostart and stop the Tailscale port mapping:

```powershell
.\scripts\uninstall_autostart.ps1 -DisableTailscale
```

## Troubleshooting

Run the self-check command when fetching or annotation fails.

```powershell
.\.venv\Scripts\python -m triage doctor
```

Use `.\.venv\Scripts\python -m triage doctor --offline` to check only local state (`backlog`, `task_logs`, and `service`).

- If `ai_api` reports `400 FAILED_PRECONDITION` (`location is not supported`), switch your system proxy exit node to a Gemini-supported region.
- If `sources` reports a `404` on an RSS URL, verify the upstream site link or set the source `status` to `paused` in `config/sources.yaml`.
- `triage/fetcher.py` retries `412`, `429`, `502`, `503`, `504`, and transient `httpx.TransportError` responses with exponential backoff (2 retries by default). It does not retry `404` responses.
