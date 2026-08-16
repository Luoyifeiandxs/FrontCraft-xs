# FrontCraft-xs 技术规格（multi-agent-coding 适配版）

- 日期：2026-08-16
- 状态：待实施
- 产品设计来源：`docs/superpowers/specs/2026-08-16-frontcraft-xs-design.md`
- 本文件用途：给 multi-agent-coding 的 planner / dev / reviewer 子 agent 阅读，作为技术决策与模块边界依据。

## 1. 项目概述

FrontCraft-xs 是一个本地桌面客户端，用 Python + pywebview 做自有界面，用 DeepSeek Harness（dsh）做 Agent 后端，实现“接口文档 / 页面需求 / 已有代码 → 前端对接代码 → 基础测试 → 交付包”的完整流程。

## 2. 技术选型

| 层 | 选型 | 理由 |
| --- | --- | --- |
| 桌面 UI | Python + pywebview，界面用 HTML/CSS/JS | 复用用户 Python 经验，原生 WebView 体积小 |
| Agent 编排 | DeepSeek Harness（dsh）+ `deepseek-harness-sdk` | 官方 Python SDK 可拉起捆绑运行时，stdio JSON-RPC |
| 插件形态 | `plugin/` dsh bundle：agents、tools、presets、bundle.yaml | 不 fork dsh，以本地 profile 挂载 |
| 产品状态机 | Python `client/core`，硬编码路由 + 评审循环 | 路由与评审是产品逻辑，不交给模型自由发挥 |
| 本地存储 | SQLite + 迁移脚本 | 单机运行数据，结构固定、易追溯 |
| 偏好存储 | 项目级 `.frontcraft/agent_preferences.json` | 随项目走，唯一真源 |
| 客户端测试 | pytest | Python 单元与集成测试 |
| 生成代码测试 | Vitest + Playwright | 构建、单测、浏览器冒烟 |
| 真实浏览器 | 可选 `dsh-builtin-browser` | 疑难场景与人工接管 |
| 实施模型 | 主 Agent `deepseek-v4-pro`，子 Agent `deepseek-v4-flash` | 遵循 multi-agent-coding 技能约定 |

## 3. 架构设计

### 3.1 分层架构

```text
UI 层：pywebview 客户端
  项目、任务、六步向导、评审、交付、偏好、流水单
应用层：Python
  任务状态机、硬编码路由、评审循环、SQLite、交付包、偏好、透明化记录
桥接层：deepseek-harness-sdk
  启动/管理本地 dsh 运行时，stdio JSON-RPC
Harness 层：dsh 捆绑运行时 + FrontCraft-xs bundle
  Agent 预设、提示词、专用工具、workflow/subagent
执行层：shell/bash、filesystem、subprocess、Playwright/Vitest、可选 dsh-builtin-browser
```

### 3.2 模块划分

`client/`：

- `app.py`：入口，启动 pywebview 窗口和 dsh 运行时。
- `ui/`：向导、项目列表、任务详情、日志、偏好设置页面。
- `core/`：任务状态机、路由规则、评审循环、工作区快照。
- `db/`：SQLite 建表、迁移、访问。
- `harness/`：dsh SDK 封装，JSON-RPC 会话管理，事件订阅。
- `delivery/`：交付包 zip、接口说明、流水单导出。
- `preferences/`：偏好 JSON 读写、临时覆盖、损坏重置。

`plugin/`：

- `agents/`：5 个 Agent 的预设与提示词。
- `tools/`：FrontCraft 专用工具声明。
- `presets/`：前端生成、测试等预设配置。
- `bundle.yaml`：bundle 元信息与入口。

### 3.3 关键接口与数据流

- `client/harness` 与 dsh 之间只传 JSON-RPC 请求/响应和 session 事件。
- `client/core` 与 `client/harness` 之间传结构化任务指令与结构化产物：接口清单、生成文件清单、评审分数、测试报告路径。
- 各 Agent 之间不直接对话，产物落文件或 SQLite，由状态机串起来。
- UI 只订阅状态机事件与日志，不直接调用 dsh。

主数据流：

```text
输入（文档/页面需求/代码目录）
  -> 路由 -> 接口解析 -> 输入确认
  -> 前端生成 -> 评审 -> 修正循环（最多 3 轮）
  -> 基础测试 -> 交付包
```

## 4. 多智能体实施编排（适配 multi-agent-coding）

### 4.1 角色区分

产品内 5 个 Agent 是交付给用户的功能；本技能里的 planner / dev / reviewer 是开发本项目时的实施角色，两者不混用。

| 实施角色 | 模型 | 职责 |
| --- | --- | --- |
| 编排者（主会话） | `deepseek-v4-pro` | 拆分任务、委派、读报告路径与 PASS/FAIL、维护 `doc/plan.md` 和 `logs/main-log.md` |
| planner（子 agent） | `deepseek-v4-flash` | 读 `doc/requirements.md`，产出 `doc/tech-spec.md` 与 `doc/plan.md` |
| dev（子 agent） | `deepseek-v4-flash` | 按任务实现 + 自测；修正模式读审查报告一次性修复，写 `doc/lessons-learned.md` |
| reviewer（子 agent） | `deepseek-v4-flash` | 只读审查，运行构建/测试/lint，写 `logs/reports/{task}-review.md`，首行 `### 判定：PASS/FAIL` |

### 4.2 文件即记忆

- `doc/requirements.md`：需求与验收标准（已生成）。
- `doc/tech-spec.md`：技术规格（本文件）。
- `doc/plan.md`：任务清单，状态用 ⏳🔄✅⚠️。
- `doc/lessons-learned.md`：修正模式积累的可迁移经验。
- `logs/main-log.md`：编排者日志，时间格式 `yymmdd hhmm`。
- `logs/reports/`：每个任务的审查报告。

### 4.3 任务拆分约定

- 一个任务 = 一个可独立运行和验证的功能单元，约 100-300 行。
- 任务 0 放公共骨架：目录、入口、SQLite 连接、配置加载、公共工具。
- 按依赖顺序推进：先 `client/harness` 桥接，再状态机与路由，再 A 流程，再 UI，再 B/C 流程。
- 每个任务：dev 实现并自测 → reviewer 只读审查并运行测试 → PASS 标记 ✅，FAIL 回到同一 dev 修正，最多 3 轮。
- 全部任务完成后，reviewer 做整体集成验证：全量构建、测试、跨模块接口一致。

## 5. 目录结构规划

```text
FrontCraft-xs/
├── doc/                          # multi-agent-coding 工作产物
│   ├── requirements.md
│   ├── tech-spec.md
│   ├── plan.md                   # planner 产出
│   └── lessons-learned.md        # dev 修正模式产出
├── client/
│   ├── src/frontcraft/
│   │   ├── app.py
│   │   ├── ui/
│   │   ├── core/
│   │   ├── db/
│   │   ├── harness/
│   │   ├── delivery/
│   │   └── preferences/
│   ├── tests/
│   └── pyproject.toml
├── plugin/
│   ├── agents/
│   ├── tools/
│   ├── presets/
│   └── bundle.yaml
├── docs/superpowers/specs/       # 产品设计规格
├── logs/
│   ├── main-log.md
│   └── reports/
├── scripts/
└── README.md
```

## 6. 关键决策与理由

- 一体仓库双模块：一个仓库端到端可测，发布一个安装包即可交付。
- 分层编排：dsh 管 Agent 能力，Python 管产品任务，两边不越界。
- 评审与修正拆成两个 Agent：分数独立，流水单干净，避免自我评审宽松。
- 第一步“输入与需求”而不是“接口文档”：覆盖只有页面描述的用户，路由负责分流。
- 测试 mock 默认、真实 API 显式开启：默认不碰真实环境，降低误操作风险。
- 偏好唯一真源：JSON 文件随项目走，SQLite 不复制，避免双写不一致。

## 7. 实施顺序建议

1. 第一阶段：客户端骨架、dsh 桥接、硬编码路由、SQLite 基础表、A 流程、六步向导骨架。
2. 第二阶段：B 流程端到端、生产-评审循环、偏好模块。
3. 第三阶段：C 流程、三级异常回滚完善、透明化流水单、自动兼容检测、真实浏览器接管。

## 8. 风险与约束

- Windows 环境下子 agent 用 `codex exec -m deepseek-v4-flash` 独立子进程，报告走文件，编排者只读报告路径与判定。
- `spawn_agent` 无法传自定义 provider 模型名，因此不采用。
- dsh 官方没有现成“前端测试”插件，测试层由现有 shell/subprocess/Playwright 能力编排。
- API Key 由 dsh settings 管理，不进代码库、不进日志、不进交付包。
- 不 fork dsh 主仓库；兼容性风险以 dsh SDK 版本为准，发现不兼容及时在 `doc/lessons-learned.md` 记录。
