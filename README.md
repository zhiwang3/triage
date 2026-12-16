# 个人信息分诊助手 (Personal Information Triage Assistant)

以**注意力保护**为核心的个人信息分诊系统：按领域、半衰期和价值分级，只把值得看的内容在固定窗口（早/午/晚）以“结论+理由”卡片交付给您。

---

## 1. 快速上手

### 1.1 依赖安装与自动化测试
```powershell
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
```

### 1.2 两种运行模式

#### 模式 A：离线演示模式（无需 API Key，无需联网）
```powershell
.\.venv\Scripts\python -m triage run --window morning --samples --offline
.\.venv\Scripts\python -m triage run --window noon --samples --offline
.\.venv\Scripts\python -m triage run --window evening --samples --offline
```

#### 模式 B：真实联网分诊模式（联网采集 + Gemini 标注）
在根目录 `.env` 中写入 `GEMINI_API_KEY=你的真实Key`（或当前终端设置 `$env:GEMINI_API_KEY`），再运行：
```powershell
.\.venv\Scripts\python -m triage run --window morning
```

### 1.3 启动 Web 页面
```powershell
.\.venv\Scripts\python -m triage serve
```
浏览器打开：**[http://127.0.0.1:8765](http://127.0.0.1:8765)**

- 首页 `/`：支持“今日全部”及早/午/晚窗口、手动导入入口、多来源合并展示、触碰标题直跳原文；反馈点击后锁定并支持一键撤销，读后弹窗居中。
- 历史与淘汰区 `/archive`：永久查看所有历史文章与被淘汰/折叠条目（支持日期、关键词检索、误杀纠偏与详情折叠查看）。
- 周校准 `/weekly`：中/长半衰期周精选、固定抽查 10 条淘汰条目与周漏看率统计。
- 休息区 `/rest`：独立放松入口，只列标题、不进分级、每次最多 10 条、每日默认限时 30 分钟。
- 来源评估 `/report`：查看各来源的条目分布与系统判断一致率（反馈不足 5 条时明确标出“不下结论”）。
- 日历提醒 `/reminders.ics`：导入系统日历接收轻量窗口提醒。
- 健康检查 `/healthz`：检查本地 Web 服务与 SQLite 数据库连通状态。
- **博主置顶**：在 `config/sources.yaml` 中给任意来源加上 `pinned: true`，其动态将强制进入头条。

---

## 2. 窗口说明（--window）

| 参数 | 对应时段 | 投递时间 | 窗口内容定位 | 配额上限 |
| :--- | :--- | :--- | :--- | :--- |
| `--window morning` | **早间精选** | 07:30 | 隔夜重要事项、今日行动项、近期焦点 | 头条约 7 条，预计 7–10 分钟 |
| `--window noon` | **午间速览** | 12:30 | 当日新增的高价值、短半衰期内容 | 头条约 3 条，预计 3 分钟内 |
| `--window evening` | **晚间深读** | 21:00 | 深度长文、方法论（中长半衰期）、回顾总结 | 头条约 5 条，预计 10 分钟 |

> 同一天同一窗口重复运行会自动跳过；如需重跑，加 `--force`。
> 视频与播客（第二阶段）目前只采集标题与简介，默认不进头条，卡片会标明“仅基于标题与简介”。

---

## 3. 终端打印输出详解

```python
{'failed': [], 'new': 12, 'annotate_failed': 0, 'deferred': 0, 'headlines': 7, 'secondary': 5, 'overflow': 0, 'merged': 2}
```

| 字段 | 含义 |
| :--- | :--- |
| `failed` | 采集失败的来源及原因（同时显示在首页顶部，绝不静默失败） |
| `new` | 本次新抓取并去重入库的条目数 |
| `annotate_failed` | 模型标注失败数（失败时会附带 `last_annotate_error` 显示具体报错） |
| `deferred` | 超出单次标注上限（默认 12 条）、留待下次运行继续标注的条数 |
| `headlines` / `secondary` / `overflow` | 本次窗口入选头条数 / 二级折叠数 / 超出配额未展示数 |
| `merged` | 与同事件合并、不重复占坑的条目数 |

---

## 4. 其它实用命令

- **生成信息源价值评估报告（Markdown）**：`.\.venv\Scripts\python -m triage report`
- **多模型对比评测**：`.\.venv\Scripts\python -m triage eval --models gemini:gemini-flash-latest,gemini:gemini-flash-lite-latest --limit 8`（支持任意 OpenAI 兼容模型，配置 `OPENAI_API_KEY` + `OPENAI_BASE_URL` 后传 `openai:deepseek-chat` 等）
- **导出个人阅读与反馈日志**：`.\.venv\Scripts\python -m triage export`
- **一键清除个人阅读日志与反馈**：`.\.venv\Scripts\python -m triage clear-personal`

---

## 5. 日常零摩擦使用（Windows 快捷脚本）

- **一键启动并打开网页**：直接双击 `scripts/open_triage.bat`（若 `8765` 端口未启动则最小化拉起服务端，并自动打开 `/?window=all` 查看今日全部已生成窗口）。
- **一键手动触发分诊**：直接双击 `scripts/run_now.bat`（按当前时间自动选择 `morning` / `noon` / `evening` 窗口并打印终端结果；命令行也可传参如 `.\scripts\run_now.bat evening --force`）。
- **注册每日定时自动分诊**（默认早 `07:00` / 午 `12:00` / 晚 `20:30`，运行日志存至 `data/reports/task_*.log`）：
```powershell
.\scripts\setup_windows_tasks.ps1
```
如需修改时间或卸载定时任务：
```powershell
.\scripts\setup_windows_tasks.ps1 -MorningTime "07:15" -NoonTime "12:00" -EveningTime "20:30"
.\scripts\setup_windows_tasks.ps1 -Remove
```

---

## 6. iPhone 移动端、Tailscale 内网与 Windows 开机自启

- **安全与端口设计**：本地服务仅监听 `127.0.0.1`（默认 `8765`，被占时自动顺延空闲端口并记录至 `data/server.port`），不暴露公网。通过 `tailscale serve` 的独立 HTTPS 端口 `8443` 映射到本机当前监听端口，绝不占用或覆盖宿主机 `443` 端口上的已有服务。
- **一键启动并同步 Tailscale 反代**（幂等，自动探测 `/healthz`）：
```powershell
.\scripts\start_triage_tailscale.ps1
```
- **注册当前用户开机自启动（无需管理员权限，自动恢复服务与 `8443` 反代）**：
```powershell
.\scripts\install_autostart.ps1
```
- **卸载开机自启动**（如需同时关闭 `8443` 反代可加 `-DisableTailscale`）：
```powershell
.\scripts\uninstall_autostart.ps1
.\scripts\uninstall_autostart.ps1 -DisableTailscale
```
- **iPhone Safari 添加到主屏幕**：手机开启 Tailscale 后在 Safari 访问 `https://<你的Tailscale机器名>:8443`，点底部分享按钮选择「添加到主屏幕」，即可全屏使用（底部固定 4 项 Tab：`今日 / 周校准 / 休息 / 菜单`，支持后台切回自动同步最新状态）。
