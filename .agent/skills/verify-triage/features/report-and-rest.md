# Report, rest zone, and calendar

Source evaluation reports summarize per-source value distribution and user-agreement accuracy with a minimum-sample guard, the rest zone provides an unranked time-budgeted relaxation list, and the calendar endpoint exports daily window reminders.

## Sub-features

- `report-web` renders `/report` with all active sources and enforces `样本不足(<10),不下结论` when feedback count is below `MIN_SAMPLE`.
- `report-cli` runs `triage report` and writes a Markdown file into `TRIAGE_DATA/reports/source_report_YYYYMMDD.md`.
- `rest-page` renders `/rest` without AI scoring or infinite scroll and logs a `rest_open` event in `usage_log`.
- `reminders-ics` returns a valid `text/calendar` payload containing `morning`, `noon`, and `evening` `VEVENT` entries.

## How to get to it (user POV)

- Click `来源评估` (`/report`), `休息区` (`/rest`), or `日历提醒` (`/reminders.ics`) in the top navigation bar.
- Run `.\.venv\Scripts\python -m triage report` in a terminal.

## Driving it with control_triage

Preconditions:

- Isolated instance is healthy (`control_triage.py doctor --state "<state>"` exits `0`) with `morning` seeded.

- **Open Web source report.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/report" --save report-and-rest/01_report_web.json`. Status is `200`, `parsed.h2` starts with `信息源价值评估`, and the saved HTML contains `<table>` rows with `样本不足(<10),不下结论`.
- **Generate CLI Markdown report.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py cli --state "<state>" --save report-and-rest/02_report_cli.json -- report`. Exit code is `0` and stdout prints `已保存至:` pointing inside disposable `TRIAGE_DATA/reports/`.
- **Open rest zone.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/rest" --save report-and-rest/03_rest_web.json`. Status is `200` and `parsed.h2` is `休息区`.
- **Confirm rest_open usage log.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT event, window FROM usage_log WHERE event='rest_open'" --save report-and-rest/04_db_rest_log.json`. `row_count` is at least `1` with `window: "rest"`.
- **Fetch calendar reminders.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/reminders.ics" --save report-and-rest/05_reminders.json`. Status is `200`, `content_type` starts with `text/calendar`, and saved body contains `BEGIN:VCALENDAR` and three `BEGIN:VEVENT` blocks.

## Gotchas

- **Unmet precondition for populated `/rest` list:** In `config/sources.yaml`, `rest_99pi` is `paused` and both `liushen_leilei` and `wanda_talkshow` are `pending`. A fresh sample seed therefore contains `0` rows with `is_rest=1`, so `/rest` renders `暂无休息区内容。请先运行一次采集。`. Report populated rest-list rendering as blocked on an enabled rest source rather than weakening the check or inserting raw SQL rows behind the app's back.
- The rest-zone countdown (`#used` and `#over` warning at `30` minutes) runs in client-side `setInterval` + `localStorage`; verifying the budget-exceeded banner requires driving `/rest` in Chrome via the `browser` subagent.
