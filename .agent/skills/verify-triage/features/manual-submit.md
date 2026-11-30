# Manual submit

Manual submit lets a user forward a single article URL (with pasted text for closed or anti-crawl platforms), runs it through the same annotation and placement pipeline, rejects duplicates or missing body text clearly, and makes the card visible in the chosen window.

## Sub-features

- `submit-short-text-reject` returns HTTP `400` with `need_text: true` when provided text is under 40 characters and auto-fetch fails.
- `submit-create` ingests a new URL + pasted body (`>= 40` chars), annotates it, inserts `source='manual'`, `item`, `card`, and `placement`, and returns `item_id` and `tier`.
- `submit-duplicate-reject` returns HTTP `400` when the same URL is submitted a second time.

## How to get to it (user POV)

- On `/` (any window), expand `手动转发入口（封闭平台或单篇链接）` (`details.manual`).
- Fill `input[name="url"]`, optional `input[name="title"]`, and `textarea[name="text"]`, then click `提交分诊`.
- Observe `#mmsg` status and page reload showing the new card in the window or `/archive`.

## Driving it with control_triage

Preconditions:

- Isolated instance is healthy (`control_triage.py doctor --state "<state>"` exits `0`) and started via `control_triage.py launch` (which sets `GEMINI_API_KEY=""` so `POST /submit` stays strictly offline).

- **Reject too-short pasted text.** Submit a URL with a 10-character text (which skips `fetch_html_article` because `text` is non-empty, then hits the `len(text) < 40` guard): `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method POST --path "/submit" --form "url=https://example.invalid/short-test" --form "title=Short" --form "text=too short" --form "window=morning" --save manual-submit/01_short_reject.json`. Status is `400`, `parsed.ok` is `false`, and `parsed.need_text` is `true`.
- **Submit valid article with pasted body.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py http --state "<state>" --method POST --path "/submit" --form "url=https://example.invalid/verify-manual-01" --form "title=AI Agent 架构实测" --form "text=这是一篇用于离线验证手动转发入口的完整测试正文，包含2026年Q4性能提升35%的关键数字与系统边界分析，确保正文长度远超四十个字符并进入正常分诊流程。" --form "window=morning" --save manual-submit/02_submit_ok.json`. Status is `200`, `parsed.ok` is `true`, and `parsed.item_id` and `parsed.tier` are returned.
- **Reject duplicate URL.** Repeat the exact same URL submission to `--save manual-submit/03_duplicate_reject.json`. Status is `400`, `parsed.ok` is `false`, and `parsed.error` contains `已在库中`.
- **Confirm DB side effects.** Run `.\.venv\Scripts\python .agent/skills/verify-triage/scripts/control_triage.py db --state "<state>" --sql "SELECT i.id, i.source_id, i.annotated, i.assigned, p.tier, c.value_level FROM item i JOIN card c ON c.item_id=i.id JOIN placement p ON p.item_id=i.id WHERE i.url='https://example.invalid/verify-manual-01'" --save manual-submit/04_db_verify.json`. `row_count` is `1` with `source_id: "manual"`, `annotated: 1`, `assigned: 1`.
- **Confirm web visibility.** Reload `/?window=morning` (if `tier` is `headline`/`secondary`) or `/archive?status=all&q=AI Agent 架构实测` via `http --save manual-submit/05_web_visible.json` and verify the submitted `item_id` appears in `parsed.fb_boxes`.

## Gotchas

- **Live API leak trap:** If you start `triage serve` manually without setting `GEMINI_API_KEY=""`, `triage/config.py` loads `.env` and `POST /submit` calls the real Gemini API. Always launch through `control_triage.py launch`.
- **Live network fetch trap:** Passing an empty `text=""` causes `pipeline.submit_manual()` to call `fetcher.fetch_html_article(url)` over the network. For deterministic offline short-text rejection, pass a non-empty string shorter than 40 characters (such as `text=too short`).
