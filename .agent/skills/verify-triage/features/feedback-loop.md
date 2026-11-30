# Feedback loop

Feedback lets a user rate any card as worth, neutral, not needed, or promote-to-headline, optionally attach a negative reason, undo a rating without erasing history, and record a post-read rating after returning from an external article.

## Sub-features

- `fb-record` records a three-state rating (`worth`, `neutral`, `not_needed`) or `move_up` on an item.
- `fb-reason` attaches an optional negative reason (`重复`, `与我无关`, `质量差`) and updates `signal_type` (`duplicate`, `preference`, `quality`).
- `fb-undo` soft-revokes active feedback (`revoked=1`) while keeping the historical row in SQLite.
- `fb-postread-modal` opens the centered `#modal-bg` prompt when returning to the tab after clicking `阅读原文` (browser JS only).

## How to get to it (user POV)

- Click `值得`, `一般`, `没必要`, or `该进头条` (secondary and archive cards only) in the `.fb` bar at the bottom of a card.
- After clicking `没必要`, optionally click `重复`, `与我无关`, or `质量差`.
- Click `撤销` next to the green `已记录：...` badge to undo.
- Click `阅读原文` in a browser tab, switch back to the triage tab, and answer the `#postread` modal.

## Driving it with control_triage

Preconditions:

- Isolated instance is healthy (`control_triage.py doctor --state "<state>"` exits `0`) with `morning` seeded.
- Pick a seeded headline `item_id` from `GET /?window=morning` whose `#fb-<item_id>` has `data-recorded=""`.

- **Capture baseline page.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=morning" --save feedback-loop/01_initial_page.json`. Confirm `<item_id>` appears in `parsed.headline_card_ids` and its `#fb-<item_id>` has `recorded: ""` and `promote: "0"`.
- **Submit negative feedback.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method POST --path "/feedback" --form "item_id=<item_id>" --form "kind=not_needed" --save feedback-loop/02_post_feedback.json`. Status is `200`, `parsed.ok` is `true`, `parsed.signal_type` is `negative`, and `parsed.id` returns `<fb_id>`.
- **Attach optional reason.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method POST --path "/feedback/<fb_id>/reason" --form "reason=质量差" --save feedback-loop/03_post_reason.json`. Status is `200`, `parsed.signal_type` is `quality`, and `parsed.label` is `没必要（质量差）`.
- **Reload page to verify rendered state.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=morning" --save feedback-loop/04_reload_after_feedback.json`. `#fb-<item_id>` shows `recorded: "没必要（质量差）"`, `kind: "not_needed"`, and `reason: "质量差"`.
- **Verify active DB row.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT id, item_id, kind, reason, signal_type, revoked FROM feedback WHERE item_id=<item_id>" --save feedback-loop/05_db_after_feedback.json`. Returns 1 row with `revoked: 0`, `signal_type: "quality"`, and `reason: "质量差"`.
- **Undo feedback.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method DELETE --path "/feedback/<item_id>" --save feedback-loop/06_undo_feedback.json`. Status is `200`, `parsed.ok` is `true`, and `parsed.removed` is at least `1`.
- **Verify soft-revoke persistence.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT id, item_id, kind, reason, signal_type, revoked FROM feedback WHERE item_id=<item_id>" --save feedback-loop/07_db_after_undo.json`. The row still exists with `revoked: 1`.
- **Reload page to confirm cleared badge.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method GET --path "/?window=morning" --save feedback-loop/08_reload_after_undo.json`. `#fb-<item_id>` has `recorded: ""`.

## Gotchas

- Headline cards set `data-promote="0"` so the UI hides `该进头条`; secondary and `/archive` cards expose `move_up`.
- `DELETE /feedback/{item_id}` performs a soft revoke (`revoked=1`), never `DELETE FROM feedback`. Always assert `revoked=1` rather than `row_count=0`.
- `fb-postread-modal` depends on `localStorage.setItem('pending', ...)` and `document.visibilitychange`; prove it using the `browser` subagent in Chrome rather than `control_triage.py http`.
