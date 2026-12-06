# Fiscal V2.5.0 执行与验收记录

> 记录日期：2026-12-06（Asia/Shanghai）｜目标版本：**V2.5.0（Build61 候选）**｜基线：`main` `7c4a057`（线上 `V2.4.0 Build60`，tag `v2.4.0-build60` → `4088936`）
> 规划文档：[2026-12-06-v250-console-auth-redesign.md](2026-12-06-v250-console-auth-redesign.md)｜权威入口：[PROJECT_PLAN.md](../../PROJECT_PLAN.md)

## 1. 交付范围与关键变更

- **Block A（Backend，零 Alembic 迁移）**：
  - `Backend/src/fiscal_api/api/routes/import_batches.py`：移除 `create`/`validate`/`ignore` 三个暂存 POST 路由的 `formal_mutation` 依赖，仅正式 `commit` 递增全局 `data_revision`（重放幂等提交也不误递增）。
  - 更新 `Backend/tests/test_p22_revision_route_matrix.py` 并新增真库测试 `Backend/tests/test_v250_import_batch_revision_postgres.py`。
- **Block B（MCP SQLite 双处 TOTP 鉴权、37 工具补齐与 `Web/public/` 同步）**：
  - 新增 `MCP/src/fiscal_mcp/state_store.py`（WAL + `synchronous=FULL` + `BEGIN IMMEDIATE` + `0600` 权限，仅存哈希指纹与整数 `last_counter`，零明文落盘）。
  - 独立桌面面板认证 `/auth/panel/{login,logout,session}`（只读 3 Scopes、空闲 7 天 / 最长 30 天、绝不允许开写入窗口）；Agent 专用长期 Key `FISCAL_MCP_AGENT_KEY`（4 Scopes 0 验证码读/暂存）+ `/agent/approve/` 1 次 TOTP 开启 **60 分钟**持久化写入窗口；彻底关闭公网匿名 `POST /auth/challenges` 建会话入口，保留 break-glass 应急 Key。
  - 工具从 30 扩至 37（15 个写入窗口保护）：6 项增强（分类 `color_hex`/`icon`、账期构成、流水多维筛选、报销分页、双向平账 `is_balance_adjustment`、`fiscal_update_transaction` 放开人工可改全字段并修复 `credit_purchase` 编辑误回传 `credit_cycle_id`）+ 7 项新增（`fiscal_void_transaction`、`fiscal_get_period_drill_down`、`fiscal_list_credit_cycle_transactions`、`fiscal_get_spending_report`、`fiscal_get_installment_liabilities`、`fiscal_export_transactions`、`fiscal_get_monthly_trend`）。
  - 双层 UUID 路径校验防线：`contracts.py` 强校验标准 ASCII UUID + `adapter.py` 25 处路径段与 `_validate_request_path()` 发送前纵深校验，杜绝借 `stage:imports` 路径穿越绕过写入窗口。
  - 同步更新 `MCP/ops/systemd/fiscal-mcp.service`（`StateDirectory=fiscal-mcp`、`StateDirectoryMode=0700`、`ReadWritePaths=/var/lib/fiscal-mcp`）、`fiscal-mcp.env.example`、`fiscal-mcp.conf`、`preflight.py`、`Web/public/agent/`、`Web/public/agent/approve/`、`Web/public/.well-known/fiscal-agent.json` 与 `Web/public/robots.txt`。
- **Block C & D（桌面纯只读财务工作台从零重写）**：
  - 彻底废弃旧 `Web/src/`，引入 `echarts`（按需懒加载 CanvasRenderer）与 `lucide-react`，从零实现 5 页桌面宽屏工作台：**总览、账户与负债（含分期计划/报销单/账期交易抽屉）、收支报告（月报+年报+账面/个人实付双口径+同 revision 下钻抽屉）、4 级分层现金流预测（远期车贷默认折叠+按月/按账户汇总）、账本流水（全筛选+游标加载更多+交易详情抽屉+筛选 CSV 导出）**。
  - Block C 总览样板已获用户视觉确认后推进 Block D 全量落地。

## 2. 宿主本地验证证据

- **Backend**：`ruff format --check`（266 files）、`ruff check`（0 错）、`pyright`（0 错）、Alembic `20261010_0043 (head)` 零新迁移、一次性本地 Postgres 全量 `pytest` **`452 passed`**（临时库已 `dropdb` 清理）。
- **MCP**：`pytest MCP/tests` **`56 passed`**（含 3 组 P0 路径注入拦截回归测试）、`ruff check MCP` 0 告警、`preflight.py --target production` 正反 5 组用例全通。
- **真实 Postgres + Backend + MCP HTTP ASGI + SQLite 全链路 E2E**：通过（重启会话保持、0600 权限、TOTP 防重放、面板写拦截、双向平账排除、暂存不增 revision、`credit_purchase` 编辑、作废、7 项新增只读工具、SQLite 无明文落盘；临时库已 `dropdb` 清理）。
- **Web**：`npx tsc --noEmit && npm run build` 0 错误；对接本地真库 Backend + MCP 在 `1440×900` 桌面浏览器实测全 5 页、账期/下钻/详情抽屉、CSV 下载（`21,634 bytes`）及登出刷新拦截，0 console error / 0 网络报错（预览进程已停、预览库已 `dropdb` 清理）。

## 3. Codex 独立只读审查与复查结论

- **审查范围**：`v2.4.0-build58`（`5c45ec3`）..当前工作区全部改动（覆盖 Build59、Build60、`4d5be0a`、`7c4a057` 与 V2.5.0 全部变更）。
- **第 1 轮**（`gpt-6.2-astra -e xhigh --read-only`，`20261206-153250-codex-46362`）：发现 1 P0（MCP 路径 ID 未强校 UUID 可绕过写入窗口）、2 P1（前端个人实付误用 `personal_expected_minor`；报告切期旧数错挂与报错被隐藏）、6 P2、1 P3。
  - 采纳修复 9 项（全部 P0、2×P1、5×P2、1×P3）；未采纳 1 项 P2（Build59 既有报销单新增费用同键重试幂等差异，触发极窄，记入 Backlog）。
- **第 2 轮定向复查**（`gpt-6.2-astra -e high --read-only --resume 01a24a45-13b9-7fa1-ad3c-e9f6539a6b62`，`20261206-155529-codex-47706`）：**`0 P0 / 0 P1`，明确放行**；9 项采纳修复全部核验闭环，仅留 1 项不阻断 P2（超过 50 笔分类下钻点击加载更多未返回前快速切换抽屉的并发分页回写，记入 Backlog）。

## 4. 待发布检查清单（Block F，待用户授权执行）

1. 确认当前未在进行记账会话（重启 HZ MCP 会清空旧内存会话）。
2. 提交并推送 `main`（含既有领先文档提交 `7c4a057`），打不可变 tag `v2.5.0-build61`。
3. 部署 NB Backend（无迁移，仍保留 `5dca7810c3b1` 回退）→ 部署 HZ MCP（新增 `FISCAL_MCP_AGENT_KEY`、`FISCAL_MCP_STATE_DB=/var/lib/fiscal-mcp/auth.sqlite3`、安装更新后 `fiscal-mcp.service` 并 `daemon-reload`）→ 部署 HZ Web（`COPYFILE_DISABLE=1 tar --no-xattrs` + `runtime-config.production.js`）→ 公网只读与健康 smoke。
4. 同步更新 iCloud `hz_info.md` 与 `NB_info.md`，清理本地 `~/.agents/runs/` 对应本次审查目录。
