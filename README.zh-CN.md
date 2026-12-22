# 个人信息分诊助手

[English](./README.md) | 简体中文

这是一个本地运行的 Python 应用。它从配置的信息源抓取文章、视频与播客，使用大语言模型或确定性离线规则打分，并在固定的阅读窗口里按配额交付卡片。

## 环境要求

- Windows 与 PowerShell（用于内置自动化脚本），或任意安装了 Python 3.10+ 的系统
- 位于 `.venv` 的虚拟环境，已安装 `requirements.txt` 中的依赖
- 可选：写入 `.env` 的 API 密钥与 B 站只读 Cookie（仅联网标注与 B 站采集需要）

## 快速上手

### 安装依赖与运行测试

在仓库根目录执行以下命令安装依赖并跑全量测试。

```powershell
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
```

### 离线模式

使用离线模式可在没有 API 密钥且不联网的情况下验证流程与 Web 页面。样例订阅源位于 `samples/`。

```powershell
.\.venv\Scripts\python -m triage run --window morning --samples --offline
.\.venv\Scripts\python -m triage run --window noon --samples --offline
.\.venv\Scripts\python -m triage run --window evening --samples --offline
.\.venv\Scripts\python -m triage serve --offline
```

在浏览器打开 `http://127.0.0.1:8765`。如果 `8765` 端口被占用，`triage serve` 会自动顺延到下一个空闲的回环端口（最多尝试 20 次），并把实际端口写入 `data/server.port`。

### 联网模式

1. 在仓库根目录创建 `.env`（已列入 `.gitignore`）。
2. 在 `.env` 中填入 `GEMINI_API_KEY=<你的密钥>`。
3. 运行一次窗口采集与标注，再启动 Web 服务。

```powershell
.\.venv\Scripts\python -m triage run --window morning
.\.venv\Scripts\python -m triage serve
```

## 环境变量配置

`triage/config.py` 会通过 `os.environ.setdefault` 自动加载 `.env`，因此当前终端中已设置的环境变量优先级更高。切勿将 `.env` 提交到版本库，也不要在日志中打印密钥。

- `GEMINI_API_KEY`：Gemini 标注 API 密钥。未传 `--offline` 且未选用 `openai:` 模型时必填。
- `GEMINI_MODEL`：Gemini 主模型名称。默认为 `gemini-flash-latest`。
- `GEMINI_FALLBACK_MODEL`：瞬时报错时切换的备用模型。默认为 `gemini-flash-lite-latest`。
- `OPENAI_API_KEY`：OpenAI 兼容接口密钥，配合 `--model openai:<model>` 或 `eval` 使用。
- `OPENAI_BASE_URL`：OpenAI 兼容接口地址。默认为 `https://api.openai.com/v1`。
- `OPENAI_MODEL`：OpenAI 兼容接口默认模型名。默认为 `deepseek-chat`。
- `BILIBILI_COOKIE`：供 `config/sources.yaml` 中 `bilibili_space` 源使用的只读 B 站 Cookie。仅保留在 `.env` 中，并需在该账号下关注目标 UP 主，`feed/all` 接口才会返回其视频。
- `TRIAGE_DATA`：存放 `triage.db`、`server.port` 与 `reports/` 的目录。默认为 `data/`。
- `TRIAGE_PORT`：未传 `--port` 时 `triage serve` 的默认监听端口。默认为 `8765`。

## 命令行参考

使用 `.\.venv\Scripts\python -m triage <command>` 调用子命令。

### `run`

采集已启用信源、标注待处理条目、合并同一事件并写入窗口分配结果。

```powershell
.\.venv\Scripts\python -m triage run --window morning
```

- `--window`：必填。取值来自 `config/weights.yaml` 中的 `active_windows`（默认 `morning`、`noon`、`evening`）。
- `--samples`：从 `samples/` 读取样例数据，不发起联网抓取。
- `--offline`：使用 `OfflineAnnotator` 规则替身，不调用大模型。当指定 `--samples` 且未传 `--model`、未配置 `GEMINI_API_KEY` 时也会自动启用。
- `--model SPEC`：指定标注器，支持 `offline`、`gemini:<model>` 或 `openai:<model>`。
- `--force`：当天同一窗口已生成分配结果时仍强制重跑。

命令会打印包含以下键的 Python 字典：

- `skipped`：当天窗口已跑过且未传 `--force` 时返回 `True`。
- `failed`：采集失败的 `(source_id, error)` 元组列表。
- `new`：本次新入库的条目数。
- `annotate_failed`：标注失败的条目数。非零时会附带 `last_annotate_error`，连续失败 3 次会提前熔断并附带 `aborted`。
- `deferred`：超过 `max_annotate_per_run` 上限、留待下次处理的待标注条数。
- `headlines`、`classic`、`carryover`、`secondary`、`overflow`、`merged`：本次运行的各类分配计数。

### `serve`

启动仅监听 `127.0.0.1` 的 FastAPI Web 服务。

- `--port PORT`：显式指定回环端口。如果端口不可用会直接退出并提示空闲端口。省略时读取 `TRIAGE_PORT`（默认 `8765`）并在冲突时自动顺延。
- `--offline`：手动提交 `POST /submit` 时使用 `OfflineAnnotator`。

### `doctor`

执行 4 层系统自检，包含 5 项检查：`sources`、`ai_api`、`backlog`、`task_logs` 与 `service`（`/healthz`）。没有任何 `fail` 项时退出码为 `0`，否则为 `1`。

- `--offline`：跳过外网信源、出口 IP 与 AI API 连通性探测。
- `--json`：输出结构化 JSON。
- `--days N`：检查最近几天的 `data/reports/task_*.log`。默认为 `3`。
- `--port PORT`：指定探测 `/healthz` 的回环端口。默认依次探测 `data/server.port`、`8765` 与 `8766`。

### `report`

基于数据库生成信息源价值报告，打印 Markdown 并保存至 `data/reports/source_report_YYYYMMDD.md`。

### `eval`

抽样本地文章对比多个标注模型，结果保存至 `data/reports/model_eval_YYYYMMDD.md`。

- `--models SPEC_LIST`：逗号分隔的模型列表。默认为 `gemini:gemini-flash-latest,gemini:gemini-flash-lite-latest`。
- `--limit N`：抽样条目数。默认为 `8`。

### `benchmark`

使用 `data/golden_set.json` 运行离线回归评测，结果保存至 `data/reports/benchmark_YYYYMMDD_HHMM.md`。

- `--model SPEC`：指定待测模型。默认使用 Gemini。
- `--hard-only`：仅评测正向样本与历史 `high` 误报样本。
- `--delay SECONDS`：两次请求间隔秒数。默认为 `4.2`。

### `export` 与 `clear-personal`

- `export`：将 `feedback` 与 `usage_log` 表导出为 `data/export_YYYYMMDD.json`。
- `clear-personal`：清空 `feedback` 与 `usage_log` 表中的全部记录。

## HTTP 路由与 Web 页面

所有 HTML 响应都附带 `Cache-Control: no-store`，确保手机从后台切回前台时拉取最新状态。

### 页面与只读接口

- `GET /`：主分诊视图。支持 `window`（`morning`、`noon`、`evening`、`all`）与 `date`（`YYYY-MM-DD`）。点击卡片标题框即可经 `/go/{item_id}` 打开原文。点击 **+ 导入** 打开手动导入表单。
- `GET /archive`：历史与淘汰区。支持 `status`（`dropped`、`shown`、`all`）、`date`（`YYYY-MM-DD`）与 `q`（关键词检索）。每日 `dropped` 视图受 `archive_daily_limit` 限制。关键词检索最多返回 `120` 条。
- `GET /weekly`：周校准页面。支持 `week`（`YYYY-Www`）。展示最多 10 条中或长半衰期周精选、固定随机种子的 10 条淘汰或溢出抽查样本及周漏看率、二级区 `move_up` 计数和已过期 `focus` 提示。
- `GET /rest`：独立休息区，仅展示 `rest: true` 源条目。应用 `rest_limit` 与 `rest_budget_minutes`，不参与打分与窗口分配。
- `GET /report`：信息源价值评估表页面。
- `GET /healthz`：健康检查接口，查询 SQLite 并返回 `{"ok": true, "db": "ok", "ts": "..."}`。
- `GET /manifest.webmanifest` 与 `GET /icon.svg`：供 iPhone Safari **添加到主屏幕** 使用的 PWA 清单与图标。
- `GET /reminders.ics`：当前启用窗口的每日 `text/calendar` 提醒。
- `GET /go/{item_id}`：向 `usage_log` 写入一条 `click` 记录并 `307` 重定向至原文链接。非 HTTP 协议返回 `400`。

### 写入接口

- `POST /submit`：手动导入表单，字段为 `url`、`title`、`text`、`window` 与 `date`。`text` 为空时会尝试抓取网页正文。正文少于 40 字时拒绝入库。
- `POST /feedback`：记录反馈，字段为 `item_id`、`kind` 与可选 `reason`。`kind` 支持 `worth`、`neutral`、`not_needed`、`move_up`、`post_read_worth`、`post_read_neutral` 与 `post_read_not`。
- `POST /feedback/{feedback_id}/reason`：补选或更新反馈 `reason`，并重算 `signal_type`。
- `DELETE /feedback/{item_id}`：软撤销该条目最近一次有效反馈（`revoked=1`）。

## 配置文件参考

### `config/weights.yaml`

- 打分权重：`relevance_weight`、`depth_weight`、`structural_bonus`、`multi_source_bonus`、`emotional_penalty`。
- 分级阈值：`level.high`、`level.mid`。
- 窗口配置：`active_windows`（取 `windows` 键的子集）与 `windows`（`morning`、`noon`、`evening`，含 `label`、`time`、`headlines`、`minutes`）。当 `active_windows` 只保留 1 个窗口时，`triage/config.py` 会自动合并全部已定义窗口的头条配额与阅读时长。
- 配额与限速：`secondary`、`rest_budget_minutes`、`rest_limit`、`archive_daily_limit`、`max_age_days`、`per_source_limit`、`bilibili_gap`、`bilibili_feed_pages`、`max_annotate_per_run`、`annotate_delay`、`carryover_days`、`evening_classic_slots`。

### `config/goals.yaml`

- 元信息：`version`、`review_quarter`。
- 领域映射：`coarse_domains`（4 个粗类：`1` 宏观与金融、`2` 产业与商业、`3` AI 与个人工作流、`4` 认知与方法）与 `legacy_domain_map`。
- 提示词规则：`goals`（4 条关注目标）与 `mute_rules`（4 条显式降分规则）。
- 阶段焦点：`focus` 列表，每项包含 `title`、`criteria` 与 `deadline`（`YYYY-MM-DD`）。未过期焦点会在 `prompt_version` 后追加 `+f`。过期焦点会展示在 `/weekly`。

### `config/sources.yaml`

`sources` 列表下的每条信源包含以下字段：

- `id`、`name`、`status`（`enabled`、`paused`、`pending`）。
- `primary_domain`（可选粗类编号）、`is_primary`、`purpose`、`kind`（`text`、`video`、`podcast`）。
- 可选标记：`pinned: true` 强制允许进入头条候选。`rest: true` 将条目路由到 `/rest` 并跳过 B 站字幕抓取。
- `channel`：支持 `rss`、`html_list`、`youtube_rss`、`podcast_rss`、`bilibili_space` 与 `manual`。
- 可选 `fallback` 备用订阅与 `sample` 离线样例路径。

## Windows 脚本、Tailscale 内网与 iPhone 访问

内置脚本全部位于 `scripts/`。

- `scripts/open_triage.bat`：检测 `data/server.port`（默认 `8765`），未监听则最小化启动 `triage serve`，并打开 `http://127.0.0.1:<port>/?window=all`。
- `scripts/run_now.bat [window] [flags]`：不传 `window` 时按时间自动选择 `morning`（12:00 前）、`noon`（12:00 至 17:59）或 `evening`（18:00 后），并执行 `python -m triage run`。
- `scripts/setup_windows_tasks.ps1`：注册 Windows 计划任务（`TriageMorning`、`TriageNoon`、`TriageEvening`），日志追加到 `data/reports/task_morning.log`、`data/reports/task_noon.log` 与 `data/reports/task_evening.log`。支持 `-MorningTime "07:00"`、`-NoonTime "12:00"`、`-EveningTime "20:30"` 与 `-Remove`。
- `scripts/start_triage_tailscale.ps1`：幂等启动仅监听 `127.0.0.1` 的本地服务，校验 `/healthz`，并把 `tailscale serve --https=8443` 映射到当前实际端口，不改动 `443` 端口。支持 `-HttpsPort 8443`、`-DefaultPort 8765` 与 `-NoTailscale`。
- `scripts/install_autostart.ps1`：在当前用户的 Windows 启动目录写入 `TriageAutoStart.vbs`（无需管理员权限）并立即执行 `scripts/start_triage_tailscale.ps1`。支持 `-HttpsPort 8443` 与 `-DefaultPort 8765`。
- `scripts/uninstall_autostart.ps1`：删除 `TriageAutoStart.vbs`。支持 `-HttpsPort 8443` 与 `-DisableTailscale`（关闭该 HTTPS 端口的 `tailscale serve` 映射）。

### 注册每日定时任务

```powershell
.\scripts\setup_windows_tasks.ps1
```

修改时间或卸载任务：

```powershell
.\scripts\setup_windows_tasks.ps1 -MorningTime "07:15" -NoonTime "12:00" -EveningTime "20:30"
.\scripts\setup_windows_tasks.ps1 -Remove
```

### 启用 Tailscale 内网与 iPhone 主屏幕应用

1. 运行自启动安装脚本（同时拉起服务并配置 `8443` 端口 HTTPS 映射）：

```powershell
.\scripts\install_autostart.ps1
```

2. 手机开启 Tailscale，在 Safari 访问 `https://<你的Tailscale机器名>:8443`。
3. 点击 **分享**，再点击 **添加到主屏幕**。

移动端底部固定 4 个标签：**今日**、**周校准**、**休息**、**菜单**。

如需卸载自启动并关闭 Tailscale 端口映射：

```powershell
.\scripts\uninstall_autostart.ps1 -DisableTailscale
```

## 故障排查

采集或标注异常时先运行自检命令。

```powershell
.\.venv\Scripts\python -m triage doctor
```

仅检查本地状态（`backlog`、`task_logs` 与 `service`）时加上 `--offline`。

- 若 `ai_api` 报 `400 FAILED_PRECONDITION`（`location is not supported`），将系统代理出口切换至支持 Gemini 的地区。
- 若 `sources` 报 RSS `404`，核查上游链接或将 `config/sources.yaml` 中该源的 `status` 设为 `paused`。
- `triage/fetcher.py` 会对 `412`、`429`、`502`、`503`、`504` 与瞬时 `httpx.TransportError` 做指数退避重试（默认重试 2 次），不会重试 `404`。
