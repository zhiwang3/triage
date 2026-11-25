# 个人信息分诊助手 (Personal Information Triage Assistant)

以**注意力保护**为核心的个人信息分诊系统：按领域、半衰期和价值分级，只把值得看的内容在固定窗口（早/午/晚）以“结论+理由”卡片交付给您。

---

## 1. 快速上手

### 1.1 依赖安装与自动化测试
```powershell
# 1. 激活虚拟环境并安装依赖
.\.venv\Scripts\pip install -r requirements.txt

# 2. 运行自动化测试（纯离线校验分级、配额、去重规则）
.\.venv\Scripts\python -m pytest -q
```

---

### 1.2 两种运行模式

#### 模式 A：离线演示模式（无需 API Key，无需联网）
适合本地体验完整 UI 交互与规则逻辑。系统使用 `samples/` 中的预置样本与规则替身：
```powershell
# 生成早间窗口
.\.venv\Scripts\python -m triage run --window morning --samples --offline

# 生成午间窗口
.\.venv\Scripts\python -m triage run --window noon --samples --offline

# 生成晚间窗口
.\.venv\Scripts\python -m triage run --window evening --samples --offline
```

#### 模式 B：真实联网分诊模式（联网采集 + Gemini 模型智能分析）
需要先配置 `GEMINI_API_KEY`，助手将抓取 7 个真实订阅源，由 Gemini 提炼核心结论、提取关键事实、判断半衰期并给出具体行动建议：
```powershell
# 1. 设置 API Key（仅当前终端有效，保护密钥安全）
$env:GEMINI_API_KEY = "你的真实API_KEY"

# 2. 运行早间窗口分诊
.\.venv\Scripts\python -m triage run --window morning
```

---

### 1.3 启动 Web 页面与阅读
分诊生成完毕后，启动本地 Web 服务：
```powershell
.\.venv\Scripts\python -m triage serve
```
启动后在浏览器打开：**[http://127.0.0.1:8765](http://127.0.0.1:8765)**

---

## 2. 窗口说明（--window）

系统每天划分为三个固定阅读窗口，内容各有侧重，**拒绝全天随时无休止刷新**：

| 参数 | 对应时段 | 投递时间 | 窗口内容定位 | 配额上限 |
| :--- | :--- | :--- | :--- | :--- |
| `--window morning` | **早间精选** | 07:30 | 隔夜重要事项、今日行动项、近期焦点 | 头条约 7 条，预计 7–10 分钟 |
| `--window noon` | **午间速览** | 12:30 | 当日新增的高价值、短半衰期内容（快讯、紧急动态） | 头条约 3 条，预计 3 分钟内 |
| `--window evening` | **晚间深读** | 21:00 | 深度长文、方法论（中长半衰期）、回顾总结 | 头条约 5 条，预计 10 分钟 |

> **提示**：如果同一个窗口今天已经运行过，再次运行时会自动跳过。如需强制重新计算，可附加 `--force` 参数（例如 `python -m triage run --window morning --force`）。

---

## 3. 终端打印输出详解

每次运行 `triage run`，终端会输出一行字典状态，例如：
```python
{'failed': [], 'new': 9, 'annotate_failed': 0, 'headlines': 7, 'secondary': 2, 'overflow': 0}
```

各字段含义如下：

| 字段 | 含义 | 说明 |
| :--- | :--- | :--- |
| `failed` | **采集失败列表** | 哪些来源抓取失败及其原因（如网络超时）。**系统拒绝静默失败**，失败的来源同时会在 Web 页面顶部警示。 |
| `new` | **本次新抓取条目数** | 相比数据库历史记录，本次新增了多少条新文章。若为 0 说明来源无更新或全部已入库去重。 |
| `annotate_failed` | **标注/分析失败数** | 内容在调用模型打标签时失败的条数。若大于 0，通常是因为未配置 `GEMINI_API_KEY` 或网络请求被拦截。 |
| `headlines` | **头条展示数** | 本次入选当前窗口“头条”的文章数（完整卡片展示）。 |
| `secondary` | **二级条目数** | 入选二级紧凑折叠列表的文章数（单行展开，上限 10 条）。 |
| `overflow` | **超出配额条数** | 评分合格但超过窗口配额的条目数（页面会折叠显示“还有 N 条未展示”，防止信息过载）。 |

---

## 4. 其它实用命令

- **导出个人阅读与反馈日志（用于周复盘）**：
  ```powershell
  .\.venv\Scripts\python -m triage export
  ```
- **一键清除个人敏感行为数据（阅读日志与反馈）**：
  ```powershell
  .\.venv\Scripts\python -m triage clear-personal
  ```
- **日历订阅**：
  在浏览器访问 `http://127.0.0.1:8765/reminders.ics`，可一键导入 Outlook / Apple Calendar，接收窗口就绪轻量通知。
