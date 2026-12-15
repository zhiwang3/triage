# 现行系统架构设计 v3.1（Phase 3.1）

> 替代历史 `v0.1` 初版设计（[phase1_spec.md](file:///e:/Antigravity/learn/spec/archive/phase1_spec.md) 与 [phase2_spec.md](file:///e:/Antigravity/learn/spec/archive/phase2_spec.md) 已归档）。本文档准确反映当前 Phase 3.1（`v3.2b` 评分与 4 粗类单一真源）的实际模块边界、数据模型与运行机制。

---

## 1. 架构定位与硬边界

- **本地优先（Local-first）**：单人本机运行（Windows + SQLite），无云端后端、无账号体系、无多租户。
- **按需运行而非实时刷新**：通过 CLI（`python -m triage run --window ...`）在固定窗口触发生成静态快照，网页端不推流、不自动刷新、无无限下拉。
- **合规透明抓取**：仅抓公开 RSS / 官网公开列表 / YouTube RSS / 播客 RSS；禁止模拟登录或绕过反爬；仅 B 站允许使用本地 `.env` 只读 Cookie 访问公开视频列表与字幕（严格限速、遇风控即停、Cookie 严禁入库/日志/对话），其余封闭渠道维持手动转发；所有采集失败、内容获取深度（`L0/L1/L2`）与 AI 处理状态均对用户可见。
- **全文不入库**：`item.summary_text` 仅保留最多 12,000 字采样片段（超长文章与视频字幕采用头-中-尾三段采样）供展示、数字核对与本地评测；原文通过链接跳回原站。

---

## 2. 技术栈

| 层级 | 技术选型 | 说明 |
| --- | --- | --- |
| 运行环境 | Python 3.10+（`.venv`） | 异步/网络采集、文本抽取与模型调用生态成熟 |
| 采集与文本处理 | `httpx` + `feedparser` + `trafilatura` + `beautifulsoup4` + `zhconv` | 公开 RSS/HTML 解析、正文提取、自动繁体转简体 |
| 存储层 | SQLite（`data/triage.db`） | 零运维单文件数据库，内置 `MIGRATIONS` 增量建列与历史回填 |
| 模型与嵌入 | `google-genai` SDK + OpenAI 兼容 HTTP 客户端 | 文本/JSON Schema 结构化标注（默认 `gemini-flash-latest`，兜底 `gemini-flash-lite-latest`）；事件合并支持 `gemini-embedding-001` |
| Web 服务 | `FastAPI` + `Jinja2` 模板 + 原生轻量 JS | 服务端直出 HTML，零前端构建工具 |
| 配置与校验 | `PyYAML` + `Pydantic v2` | 源与权重外置在 `config/`，输出经 Schema + Validator 校验 |
| 测试与评测 | `pytest` + `samples/` + `data/golden_set.json` | 单元测试与本地黄金集精度/召回回归 |

---

## 3. 代码结构与模块职责

```text
config/
  ├── goals.yaml        # v3.2b 单一真源：4 粗类定义、历史映射、4 条关注目标与屏蔽反例
  ├── sources.yaml      # 信源清单（已收敛至 4 粗类，enabled/paused/pending、purpose、kind、rest、pinned）
  └── weights.yaml      # v3.2b 原生 0-100 权重、阈值、窗口配额、max_age_days、限速与退避参数
triage/
  ├── __init__.py       # 包标识
  ├── __main__.py       # CLI 入口（run / serve [--offline] / report / eval / benchmark / export / clear-personal）
  ├── config.py         # 自动加载 .env 与 YAML（含 goals.yaml 领域名称/历史兼容映射）
  ├── db.py             # Store 封装（WAL+10s timeout+线程锁）、7 张表、MIGRATIONS 与反馈软撤销
  ├── fetcher.py        # RSS/HTML/YouTube/播客抓取、域名限流、412/429 退避、L0/L1/L2 深度定级
  ├── extractor.py      # 正则抽取关键数字原句（key_figures）与结论数字原文核对（verify_numbers）
  ├── merge.py          # 跨源同事件合并（GeminiEmbedSim 余弦 / LexicalSim 词重叠兜底）
  ├── llm.py            # Prompt v3.2b（由 goals.yaml 驱动）、45s 超时、断连/504/429 重试与围栏清洗
  ├── scorer.py         # 原生 0-100 纯内容打分 breakdown、rel=2&dep>=3 保护、兼容旧卡展示分与窗口配额
  ├── pipeline.py       # run_window 端到端流水线、动态 Few-Shot 记忆抽取、submit_manual（http/https 校验）
  ├── web.py            # FastAPI 路由与视图拼装（4 粗类兼容展示、防孤儿反馈与非法跳转协议校验）
  ├── report.py         # 信息源价值评估报告（含样本不足防护与 pinned 来源隔离）
  ├── eval.py           # 多模型同题对比评测
  ├── benchmark.py      # 黄金评测集离线回归（支持 --hard-only 省配额）
  └── templates/        # index.html / archive.html / rest.html / report.html
```

---

## 4. 核心数据流（Pipeline v2.6）

```mermaid
flowchart LR
  CFG["config/sources.yaml & weights.yaml"] --> F["fetcher 采集 + 域名限流 + L0/L1/L2定级"]
  F -->|"URL / title hash 去重"| DB[("SQLite data/triage.db")]
  F -->|"待标注队列 (is_rest=0)"| FS["pipeline.build_few_shot (纯文本非L0有效反馈)"]
  FS --> L["llm 标注 (v3.1 + Schema校验)"]
  F -->|"原文片段"| X["extractor 关键数字原句与一致性校验"]
  L --> M["merge.assign_events 跨源事件合并"]
  X --> S["scorer 规则分 + 一票降级 + 0-100映射 + 窗口配额"]
  M --> S
  S -->|"headline / secondary / overflow / archive / merged"| DB
  DB --> W["FastAPI Web (/ /archive /rest /report /submit)"]
  DB --> T["CLI 评估 (report / eval / benchmark -> data/reports/)"]
```

### 运行机制要点

1. **采集与分层**：按 `config/sources.yaml` 遍历 `enabled` 来源；休息区来源（`rest: true`）直接入库并标记 `annotated=1, assigned=1, is_rest=1`，完全跳过 AI 标注与分级；YouTube 源免登录提取公开软字幕（`fetch_youtube_transcript`，预留 Tier 2 `allow_asr` 扩展口）；其余与无字幕条目按正文长度定级为 `L0`（仅标题/无简介）、`L1`（标题+简介/短导语）或 `L2`（完整正文/视频公开字幕）。
2. **标注与容错**：每次运行最多标注 `max_annotate_per_run`（默认 12）条，超出部分留在 `pending`（`deferred`）；每次请求间隔 `annotate_delay`（默认 4.5s）防限流；单条失败标记 `ai_status='failed'` 并保留报错文本；连续 3 次失败触发熔断提前终止，下次重跑续传。
3. **原生 `0–100` 纯内容打分与准入（`v3.2b`）**：
   - `scorer.breakdown()` 按 `14*relevance + 6*depth + structural_bonus(10) + multi_source_bonus(4) - emotional_penalty(15)` 计算 `0–100` 原生分（已移除 `is_primary` 与领域静态底分）；`emotional` 仅作纯减分不再一票封杀。
   - **分级与保护**：`relevance <= 1`、`depth <= 1` 或 `(relevance == 2 and depth <= 2)` 降级为 `low`（封顶 `45`）；`relevance == 2 and depth >= 3` 触发背景参考保护进入 `mid`（`50–64`）；常规 `>= 76` 为 `high`、`>= 50` 为 `mid`。
   - **L0 封顶与置顶约束**：`L0` 最高仅给 `mid`（`<= 74`），且与 `meta_only` 未置顶条目均不进头条；`pinned: true` 上限 3 个、计入配额、不计入 `report.py` 一致率。
   - **历史兼容**：`config.domain_name()` 与 `scorer.display_score()` 自动识别旧版 `prompt_version`（`v3.0/v3.1`），把历史 8 领域号与 `-2.5..14.5` 分数无损映射到 4 粗类与 `0–100` 展示分。
4. **窗口增量分配、顺延补位与晚间经典槽**：
   - `--force` 重跑同一天同一窗口时，先读取当日该窗口已占用配额再追加写入，不再清空调度表，避免产生孤立条目。
   - **3 天顺延补位（`carryover_days: 3`）**：中/长半衰期 `high`（非 L0/非仅标题且无否定反馈）的超配额文章，次日早/晚窗口在优先排完当天新内容后，若头条仍有空位则自动补位并标注 `slot_tag='carryover'`。
   - **晚间经典固定 1 席（`evening_classic_slots: 1`）**：晚间 5 个头条配额内划出 1 席给尚未展示过的 `long + high` 经典文章并标注 `slot_tag='classic'`（无合适候选则自动让回常规内容）。

---

## 5. 数据模型（SQLite `data/triage.db`）

| 表名 | 核心字段 | v2.6 新增/关键演化说明 |
| --- | --- | --- |
| `source` | `id, name, status, primary_domain, is_primary` | 新增 `purpose`、`kind(text/video/podcast)`、`is_rest`、`pinned` |
| `item` | `id, source_id, url(UNIQUE), title, published_at, fetched_at, summary_text, content_hash, read_minutes, annotated, assigned` | 新增 `kind`、`meta_only`、`is_rest`、`event_id`、`depth_level(L0/L1/L2)`、`depth_reason`、`ai_status(pending/ok/failed)`、`ai_error` |
| `card` | `item_id(PK), domain, is_action, is_fact, half_life, value_score, value_level, conclusion, why, implication, numbers_json, number_warning, structural, emotional, offline` | 新增 `model_name`、`prompt_version`、`relevance`、`depth` |
| `placement` | `item_id(PK), run_date, window, tier, rank, slot_tag` | `tier` 取值：`headline / secondary / overflow / archive / merged`；新增 `slot_tag`（`'' / classic / carryover`） |
| `fetch_log` | `id, source_id, run_at, run_date, ok, error, n_items` | 记录每次采集成功/失败与原因，首页与报告可见 |
| `feedback` | `id, item_id, kind, reason, ts` | 新增 `revoked`（软撤销保留历史）与 `signal_type`（区分 `positive/neutral/quality/preference/duplicate/negative`） |
| `usage_log` | `id, event, window, item_id, ts` | 记录点击与使用事件，`purge_old_logs(365)` 自动清理过期日志 |

---

## 6. Web 路由与 CLI 工具

- **Web 路由（`triage/web.py`）**：
  - `GET /`：默认当前窗口，支持 `?window=all`（今日全部）或指定 `morning/noon/evening`，带透明评分拆解与采集/AI 排队状态。
  - `GET /archive`：历史与淘汰透明区，支持日期与关键词检索，公开淘汰理由与误杀纠偏入口。
  - `GET /rest`：独立休息区（限时防沉迷，不评分）。
  - `GET /report`：在线查看各来源样本分布与一致率统计。
  - `POST /submit`：手动转发链接/正文直通分诊流水线。
  - `POST /feedback`、`POST /feedback/{feedback_id}/reason` & `DELETE /feedback/{item_id}`：三态反馈、可选理由补填与一键软撤销。
  - `GET /go/{item_id}` & `GET /reminders.ics`：外跳原文打点与日历窗口提醒。
- **CLI 子命令（`triage/__main__.py`）**：
  - `run`（支持 `--window` / `--samples` / `--offline` / `--model` / `--force`）
  - `serve`（支持 `--port`）
  - `report` / `eval` / `benchmark`（Markdown 评测报告统一输出至 `data/reports/`，不污染仓库根目录）
  - `export` / `clear-personal`（个人数据导出与一键清除，输出至 `data/`）

---

## 7. 安全、隐私与工程约束

1. **提示词注入隔离**：`llm._build_prompt()` 将外部文本包裹在 `<article>...</article>` 中，系统指令显式声明仅作数据解析、无任何工具权限。
2. **数字原样核对**：`extractor.key_figures()` 抽取原文含数字句子直接展示，`verify_numbers()` 检查结论中的数字是否能在原文找到，不一致则打 `number_warning` 标记。
3. **密钥与个人数据隔离**：`.env`、用户库 `data/triage.db` 与评测产物 `data/reports/` 均在 `.gitignore` 中，禁止在代码、日志或对话中输出密钥。
4. **Few-Shot 记忆纯净性**：`pipeline.build_few_shot()` 严格过滤 `kind='text' AND depth_level!='L0'`，防止无简介视频的个人偏好反馈干扰长文质量评分模型。
