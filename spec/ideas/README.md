# Product Idea Management｜产品想法管理 Skill

一套可移植的 AI Coding Skill，用于管理软件使用和开发过程中产生的新想法、问题反馈、缺陷、改进机会与技术风险。

## 文件清单

- `SKILL.md`：AI Agent 的工作流程和行为规范。
- `templates/PROJECT_CONTEXT.md`：项目配置模板，记录正式文档路径、当前阶段、测试命令和约束。
- `templates/IDEA_INBOX.md`：低门槛、追加式的原始想法收集箱。
- `templates/IDEA_BACKLOG.md`：想法的分类、优先级和当前状态总表。
- `templates/IDEA_REVIEW_REPORT.md`：每次梳理或评审的报告模板。
- `templates/DECISION_LOG.md`：重要产品与技术决策记录。
- `templates/CHANGE_PROPOSAL.md`：修改正式需求、架构或路线图前的变更提案模板。

## 推荐安装步骤

1. 将 `product-idea-management` 文件夹放到你使用的 AI Coding 平台所识别的 Skills 目录中，并确保 `SKILL.md` 位于该 Skill 文件夹内。不同平台的安装目录可能不同；请以你当前平台的 Skills 文档为准，不要假设存在通用路径。
2. 将 `templates/` 中的模板复制到项目内，通常放在 `docs/product/`、`docs/decisions/`、`docs/reviews/` 等目录；如果项目已经有同等文件，应整合到现有文件，不要建立重复的正式文档。
3. 把 `PROJECT_CONTEXT.md` 填好，尤其是 Product Spec、Architecture、Roadmap、测试命令和数据备份方式的真实路径。
4. 将这些文件纳入 Git 版本管理，并确认 Inbox、Backlog 和决策记录有备份。
5. 先用一个无风险的小想法试运行，再用于重要产品决策。

## 建议的项目内目录

```text
project/
├── docs/
│   ├── product/
│   │   ├── PROJECT_CONTEXT.md
│   │   ├── IDEA_INBOX.md
│   │   └── IDEA_BACKLOG.md
│   ├── reviews/
│   │   ├── idea-reviews/
│   │   └── change-proposals/
│   └── decisions/
│       └── DECISION_LOG.md
└── [平台识别的 Skills 目录]/
    └── product-idea-management/
        └── SKILL.md
```

`PRODUCT_SPEC.md`、`ARCHITECTURE.md` 和 `ROADMAP.md` 可以继续保留在你现有项目的位置。只需要在 `PROJECT_CONTEXT.md` 中填写准确路径。

## 日常使用方式

- `记录想法：...`：追加一条原始想法，不需要先分析。
- `梳理 Inbox`：分类、评估优先级，整理未处理条目。
- `讨论 IDEA-...`：深入讨论某条想法。
- `多模型评审 IDEA-...`：准备或执行独立多模型评审。
- `评估版本安排`：判断哪些想法适合当前阶段、下一阶段或暂存。
- `生成变更提案 IDEA-...`：起草对正式文档的修改方案。
- `批准并应用提案 CP-...`：应用明确批准的指定提案。

## 重要边界

- Skill 不会自行定期运行，也不会自动监听文件。定期评审需要平台另行支持的定时任务或 Agent 自动化。
- 模型的建议不等于用户批准。
- 批准一个想法进入某个阶段，不自动等于授权 AI 修改代码。
- 重大决策才使用多模型评审；真实证据、自动化测试和实际使用结果，比模型投票更重要。
- 原始想法应保留；分析和决策另行记录。
