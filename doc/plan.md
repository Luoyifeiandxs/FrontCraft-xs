# FrontCraft-xs 第一阶段 MVP 实施计划

- 日期：2026-08-16
- 范围：第一阶段 MVP，仅 A 流程
- 状态：已完成
- 依赖顺序：`#0 -> #1/#2 -> #3 -> #4 -> #5 -> #6 -> #7 -> #8 -> #9`

## 范围边界

- 本阶段交付 A 流程：接口文档 -> 接口解析 -> React 前端生成 -> mock 基础测试 -> 最小交付包。
- B/C 流程只由硬编码路由识别并进入“待澄清 / 后续版本”占位，不实现端到端。
- 生产-评审循环、偏好自动记录、完整三级回滚放到后续阶段；本阶段保留对应 SQLite 表与界面步骤占位。
- 测试默认 mock；真实 API 与真实浏览器为显式开关，不默认启用。

## 任务清单

| # | 任务 | 状态 | 备注 |
|---|------|------|------|
| 0 | 客户端骨架 | ✅ | 创建 `client/` 包、`pyproject.toml`、`app.py`、pywebview 空窗口，以及 `plugin/`、`scripts/` 占位；验收为可启动、可关闭、基础 pytest 可运行 |
| 1 | SQLite 基础表 | ✅ | 实现建表、迁移与连接封装；包含 `projects`、`tasks`、`api_endpoints`、`generated_files`、`review_scores`、`snapshots`、`test_runs`、`audit_log`、`compatibility_reports`；初始化幂等，外键与常用索引齐全 |
| 2 | dsh 桥接 | ✅ | 封装本地 dsh 运行时启动/停止、stdio JSON-RPC 会话、健康检查与事件订阅；提供 `FakeHarness` 供离线测试，并建立最小 `plugin/bundle.yaml` 挂载骨架 |
| 3 | 硬编码路由 | ✅ | `core/router.py` 按输入组合返回 A/B/C/待澄清；不依赖模型判断；覆盖仅接口文档、接口文档+页面需求、仅页面需求、已有代码+修改需求 |
| 4 | A 流程-接口解析 | ✅ | 支持 OpenAPI JSON/YAML、Postman Collection、Markdown，输出结构化接口清单；写入 `api_endpoints`，保留来源、警告与原始文档；建立 `api_parser` 最小 Agent 预设 |
| 5 | A 流程-前端生成 | ✅ | 接口清单 -> React + TypeScript API 客户端、类型定义、错误处理与 mock 数据层；经 dsh harness 会话生成，记录 `generated_files` 与版本；建立 `frontend_generator` 最小 Agent 预设 |
| 6 | A 流程-基础测试 | ✅ | 对生成代码执行构建、类型检查、Vitest 单测与 Playwright 冒烟；默认 mock；结果写入 `test_runs` 并输出测试报告路径；不自动开启真实 API |
| 7 | A 流程-最小交付包 | ✅ | 已独立验收：zip 结构、内容、流水单可核对；覆盖单一外部文件与审计失败回滚 |
| 8 | 六步向导骨架 | ✅ | pywebview 工作台与六步向导已接入默认窗口；状态日志、折叠过程摘要占位、三个强制确认点与 mock harness A 流程状态均已实现并独立验收 |
| 9 | A 流程端到端联调 | ✅ | OpenAPI/Postman/Markdown 参数化集成测试已通过；Markdown 生成回归已修复；真实 Node/Vitest/Edge 预检与交付包生成 PASS，独立验收通过 |

## 阶段验收

- 导入 OpenAPI / Postman / Markdown 后可生成 React + TypeScript 对接代码。
- 生成代码可跑通 mock 基础测试并输出最小交付包。
- 客户端可启动 dsh 本地运行时并通过 JSON-RPC 通信，离线环境可用 `FakeHarness` 验证同一产品链路。
- 六步向导可完整走通 A 流程，并在三个强制人工确认点暂停。
