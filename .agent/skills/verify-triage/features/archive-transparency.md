# Archive transparency

Archive transparency lets a user inspect dropped, overflowed, shown, or all historical items, filter by date or keyword, see the exact score breakdown and drop reason, and recover a missed item with `该进头条`.

## Sub-features

- `archive-tabs` switches between `status=dropped`, `status=shown`, and `status=all`.
- `archive-filter` filters items by date (`date=YYYY-MM-DD`) and keyword (`q=...` across title, conclusion, and source name).
- `archive-score-explain` displays `tier_reason` and the full `score_parts` breakdown on every annotated card.
- `archive-recover` allows recording `move_up` feedback directly on any archived card.

## How to get to it (user POV)

- Click `历史/淘汰` in the top navigation bar or click `查看被淘汰/折叠` in the window summary line.
- Click the tab links `被淘汰/折叠/未展示`, `已展示（头条/二级）`, or `全部历史`.
- Fill the date picker (`input[name="date"]`) or keyword box (`input[name="q"]`) and click `筛选`.
- Click `该进头条` on an archived card.

## Driving it with control_triage

Preconditions:

- Isolated instance is healthy (`control_triage.py doctor --state "<state>"` exits `0`) with `morning` seeded.

- **Open dropped view.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/archive?status=dropped" --save archive-transparency/01_dropped.json`. Status is `200` and `parsed.h2` is `历史与淘汰透明区`.
- **Switch to shown view.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/archive?status=shown" --save archive-transparency/02_shown.json`. Status is `200` and `parsed.fb_box_count` is greater than `0`.
- **Filter by keyword match.** Pick a known source name or title fragment from `02_shown.json` and run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/archive?status=all&q=<keyword>" --save archive-transparency/03_search_match.json`. Status is `200` and `parsed.fb_box_count` is greater than `0`.
- **Verify empty-search state.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/archive?status=all&q=__no_such_item_xyz__" --save archive-transparency/04_search_empty.json`. Status is `200`, `parsed.fb_box_count` is `0`, and saved HTML contains `当前筛选下暂无条目。`.
- **Recover an item with `move_up`.** Pick an `item_id` from `01_dropped.json` (or `02_shown.json` if dropped is empty under sample seed) and run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method POST --path "/feedback" --form "item_id=<item_id>" --form "kind=move_up" --save archive-transparency/05_move_up.json`. Status is `200` and `parsed.label` is `该进头条`.
- **Confirm DB persistence.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT item_id, kind, signal_type, revoked FROM feedback WHERE item_id=<item_id> AND revoked=0" --save archive-transparency/06_db_move_up.json`. Returns `kind: "move_up"`, `signal_type: "positive"`.

## Gotchas

- `/archive` caps results at `ORDER BY i.id DESC LIMIT 120`.
- Items with `annotated=0` have no `score_parts`; they display `status_badge` (`排队待标注` or `标注失败：...`) instead.
- If a fresh single-window sample run puts all annotated items into headlines/secondary with zero dropped items, report that honestly or seed `evening` first so `archive` rows exist.
