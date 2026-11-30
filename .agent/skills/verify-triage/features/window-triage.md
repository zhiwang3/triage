# Window triage and browsing

Window triage generates a fixed-quota digest for morning, noon, or evening from enabled sources, renders headline and secondary cards with transparent score breakdowns, and tracks clicks when the user opens an original article.

## Sub-features

- `window-cli-generate` generates a new window via CLI and populates `placement`.
- `window-cli-idempotent` skips regenerating the same window on the same day unless `--force` is passed.
- `window-web-view` renders `/?window=morning` and `/?window=all` with headline cards, secondary details, and the end-of-window marker.
- `window-click-redirect` redirects `/go/{item_id}` to the external article URL and records a `click` event in `usage_log`.

## How to get to it (user POV)

- Run `.\.venv\Scripts\python -m triage run --window <morning|noon|evening> --samples --offline` in a terminal.
- Open `http://127.0.0.1:18765/?window=all` or click `今日全部` / `早 07:30` / `午 12:30` / `晚 21:00` in the top navigation bar.
- Expand `推荐指数 .../100` (`<details class="srcs">`) on a card to inspect its score breakdown.
- Click `阅读原文` (`/go/{item_id}`) on any card.

## Driving it with control_triage

Preconditions:

- Isolated instance is healthy (`control_triage.py doctor --state "<state>"` exits `0`) with `morning` seeded.
- Use `$ctl = ".\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py"`.

- **Browse seeded morning window.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=morning" --save window-triage/01_morning.json`. Status is `200`, `parsed.h2` is `个人信息分诊`, `parsed.headline_card_ids` is non-empty, and `parsed.has_end_marker` is `true`.
- **Browse merged all-day view.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=all" --save window-triage/02_all.json`. Status is `200` and `parsed.summary_tag` contains `今日全部`.
- **Verify CLI idempotency skip.** Re-run `morning` without `--force`: `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cli --state "<state>" --save window-triage/03_cli_skip.json -- run --window morning --samples --offline`. Exit code is `0` and stdout prints `{'skipped': True}`.
- **Generate noon window.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cli --state "<state>" --save window-triage/04_cli_noon.json -- run --window noon --samples --offline`. Exit code is `0` and stdout prints a report dict without `'skipped': True`.
- **Verify click redirect without leaving localhost.** Pick the first `item_id` from `01_morning.json` and run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/go/<item_id>" --no-follow --save window-triage/05_click.json`. Status is `307` and `location` holds the item's external `http(s)://` URL.
- **Confirm usage_log side effect.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT event, item_id FROM usage_log WHERE event='click' AND item_id=<item_id>" --save window-triage/06_db_click.json`. `row_count` is at least `1`.

## Gotchas

- Requesting `GET /` without `?window=` uses the local system clock (`morning: 07:30`). Before `07:30`, `GET /` intentionally renders `今天的第一个窗口（早 07:30）还没到`. Always pass `?window=morning` or `?window=all` for time-independent checks.
- Always pass `--no-follow` when requesting `/go/{item_id}` so verification proves the redirect without making an external network request.
- Offline sample runs display `.banner` (`离线样例模式：标签由规则替身生成，未经大模型判断。`); this banner is expected under `--offline`.
