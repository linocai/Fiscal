# Fiscal · PROJECT_PLAN

> 更新：2026-12-06（Asia/Shanghai）｜当前发布：**V2.4.0（60）**｜目标版本：**V2.5.0**｜状态：**V2.5.0 施工、全链路验收与 Codex 独立总审（0 P0/0 P1）已通过，待授权提交与一条龙发布**

## 概述

Fiscal 为单人自用个人记账系统，采用 **Backend（NB，FastAPI/PostgreSQL 唯一事实源）+ MCP 网关（HZ）+ 桌面纯只读 Web 财务工作台（HZ）** 架构：日常记账、纠错与对账统一经 Agent 通过远程 MCP 完成，桌面 Web 面板专注只读总览、账户与负债、月/年收支报告、现金流预测、账本流水查询与 CSV 导出。原生 iOS/macOS 客户端已于 2026-10-12 退役（完整源码保留于不可变 tag `native-app-final`）。

当前正式执行计划：[V2.5.0 桌面工作台重构、双处 TOTP 鉴权收紧与 MCP/Backend 补齐](archive/plans/2026-12-06-v250-console-auth-redesign.md)。

## 稳定技术决定

- **事实源与分层**：NB FastAPI/PostgreSQL 是唯一账本事实源；MCP 仅通过 HTTPS 调用 Backend service 路由，不直连数据库、不暴露任意 CRUD/SQL；Web 面板 100% 纯只读且不复制财务规则。
- **金额与时区**：输入为元、领域/API 为 Int64 分（CNY）；业务日期与导出文件名统一 `Asia/Shanghai`。借款本金与本金还款不计收入/消费，余额由 postings 派生。
- **核心账本能力**：保留固定账期、随借随还、单笔转分期与全额结清；报销为单报销方、一组关联费用、多次实际回款；报表只留 v2 月/年报与 CSV 导出（`is_balance_adjustment` 分类在收入与消费两侧均排除）。
- **未来 30 天口径**：上海今日至 +29 天，现金加剩余流入减剩余流出；同 `data_revision`、不重复统计来源事项，逾期/远期/未知日期单列。
- **数据版本**：`data_revision` 仅在真实账本/主数据写入时递增（V2.5.0 修复导入批次暂存/校验/忽略误递增）。
- **鉴权与部署（V2.5.0 目标态）**：HZ 单机 SQLite 持久化面板 Session（空闲 7 天 / 最长 30 天，只读）与 Agent 写入窗口（60 分钟）；Agent 读/暂存使用专用长期 Key（0 验证码），关闭公网匿名 `POST /auth/challenges` 建会话入口，保留 break-glass 应急 Key；HZ Nginx 上游直连 NB IP + `proxy_ssl_name`，防 DNS 故障停机。

## 当前状态

- **线上基线**：`V2.4.0 Build60`（tag `v2.4.0-build60` → `4088936`）；NB Backend release `/opt/fiscal/releases/5dca7810c3b1`（Alembic `20261010_0043`，回退 `99cc25da7ee7`）；HZ MCP `releases/20261031-build60-4088936`（30 工具，14 写工具）；HZ Web `releases/20261031-web-build60-4088936`。
- **实际运行**：记账 Agent 真实业务闭环已跑通（2026-10-16 提交 63 笔、10-31 提交 33 笔，三方对账 0 差异）；2026-11-16 已完成 HZ Nginx 去 DNS 依赖与 `Restart=on-failure` 加固（提交 `4d5be0a`）。
- **仓库基线**：`main` 在 `7c4a057`（领先 `origin/main` 1 个文档提交）；0042 无 downgrade，跨 0041 回退须使用已验证整库备份。
- **待审债**：已清零——Codex `gpt-6.2-astra` 两轮只读总审覆盖 `v2.4.0-build58` (`5c45ec3`)..V2.5.0 工作区全量改动（含 Build59–60），修复 1 P0 + 2 P1 + 5 P2 + 1 P3 后复查 **`0 P0 / 0 P1` 放行**；详见 [V2.5.0 执行与验收记录](archive/plans/2026-12-06-v250-console-auth-redesign_execution.md)。
- **待决事项**：V2.5.0 代码与验收已就绪，仅待用户授权提交推送 `main` 并执行 NB/HZ 一条龙发布（上线前确认未在记账）。
- **下一动作**：获用户发布授权后执行 Block F（commit + push `main` + tag `v2.5.0-build61` → NB Backend / HZ MCP SQLite+AgentKey / HZ Web 上线 → 公网 smoke → 更新云事实卡并清理本地 Codex 运行目录）。

## 当前 Plan（V2.5.0）

1. **Block A–D（Backend / MCP / Web 重构）**：已完成并过全门禁（Backend 452 passed、MCP 56 passed + preflight、真库 Postgres E2E、1440×900 桌面全 5 页实测 0 错）；详见 [执行与验收记录](archive/plans/2026-12-06-v250-console-auth-redesign_execution.md)。
2. **Block E（Codex 独立总审）**：已完成（覆盖 Build59–60 + V2.5.0，两轮复查 `0 P0 / 0 P1` 放行）。
3. **Block F（提交与一条龙发布）**：待用户授权后上线并核验双机健康与资源收尾。

## Backlog

- **低优微瑕疵（V2.5.0 审查遗留 P2）**：报销单新增费用同键重试幂等哈希差异（Build59 既有）；报告分类/商户下钻抽屉超过 50 笔快速翻页换目标并发回写序号保护。
- **归档恢复演练**：在隔离库对 Build53 后的生产归档执行一次导出→恢复演练，核验 `import_batches` 往返。
- **整期账单分期与分期高级写操作**：整期账单分期、提前结清/取消/修改分期、新建消费同时分期（V2.5.0 不做，后续按需立项）。
- **标准 MCP OAuth 授权**：标准 MCP 客户端原生 OAuth 接入（按需单独立项）。
- **运维零星清理（待用户顺手处理）**：删除本机已完成验证的旧 TOTP 绑定材料 `~/文稿/Agent/Codex/2026-10-11-fiscal-totp/`；确认是否清理 NB `/home/deploy` 历史源码包/演练目录及本机旧 `fiscal_*` 测试库。

## 里程碑索引

- 2026-12-06：V2.5.0 桌面财务工作台重构、双处 TOTP 鉴权收紧与 MCP/Backend 补齐规划定稿；[执行计划](archive/plans/2026-12-06-v250-console-auth-redesign.md)。
- 2026-11-16：HZ Nginx 上游改 NB IP（去 DNS 依赖）并加 `Restart=on-failure` 加固（`4d5be0a`），版本不变。
- 2026-10-31：V2.4.0（60）MCP 新增分期查询/检查/转分期（共 30 工具），HZ 上线；[Build60 记录](archive/plans/2026-10-31-installment-mcp-build60_execution.md)。
- 2026-10-17：V2.4.0（59）账目报销关联修复、编辑工具与面板账户页，NB/HZ 上线；[Build59 记录](archive/plans/2026-10-17-review-fixes-build58_execution.md#build59账目报销关联编辑工具与面板账户页同日)。
- 2026-10-17：V2.4.0（58）Build52–57 独立审查与修复、防嵌入头加固，NB/HZ 上线；[Build58 记录](archive/plans/2026-10-17-review-fixes-build58_execution.md)。
- 2026-10-16：V2.4.0（57）Agent 报销全流程工具（共 25 工具），HZ 上线；[Build57 记录](archive/plans/2026-10-16-cash-flow-panel-build56_execution.md#build57agent-记录报销同日)。
- 2026-10-16：V2.4.0（56）Agent 现金流计划工具与只读面板，HZ 上线；[Build56 记录](archive/plans/2026-10-16-cash-flow-panel-build56_execution.md)。
- 2026-10-16：V2.4.0（54–55）固定批准页、30 分钟写入窗口、全方法鉴权及新建账户/分类，HZ 上线；[Build54/55 记录](archive/plans/2026-10-16-fixed-approval-write-window-build54_execution.md)。
- 2026-10-14：V2.4.0（53）archive 支持 0043 与 `import_batches`，NB 上线；[Build53 记录](archive/plans/2026-10-14-mcp-acceptance-build52_execution.md#build53archive-支持-0043同日)。
- 2026-10-14：V2.4.0（52）MCP 首次验收修复（年报口径、还款账期、账户/分类列表等），NB/HZ 上线；[Build52 记录](archive/plans/2026-10-14-mcp-acceptance-build52_execution.md)。
- 2026-10-12：原生 iOS/macOS App 退役移出仓库（tag `native-app-final`）；[退役记录](archive/plans/2026-10-12-native-app-retirement.md)。
- 2026-10-10–11：Agent-first 落地（0043 导入批次迁移、HZ 远程 MCP/Web/Nginx/TLS 与 TOTP 认证上线）；[方案](archive/plans/2026-10-10-agent-first-mcp-web.md)、[TOTP 记录](archive/plans/2026-10-11-fiscal-totp-session_execution.md)、[后端记录](archive/plans/2026-10-11-agent-first-backend-0043_execution.md)、[Web 记录](archive/plans/2026-10-11-fiscal-web-console_execution.md)。
- 2026-09-26–27：V2.4.0（49–51）精简重构、独立复审、旧快照兼容修复与原生最终发布；[执行记录](archive/releases/v2.4.0/execution.md)、[发布记录](archive/releases/v2.4.0/RELEASE_STATE.md)。
- 2026-09-12–22：V2.3.0（43–48）Backlog 落地、结清转分期/车贷/日期轴修复与 OS27 升级；[执行记录](archive/releases/v2.3.0/execution.md)、[发布记录](archive/releases/v2.3.0/RELEASE_STATE.md)。
- 2026-09-10：V2.2.1（42）修复与复查发布；[发布记录](archive/releases/v2.2.1/RELEASE_STATE.md)。
- 2026-08–09：V2.2.0（40–41）界面重构与视觉快修；[执行历史](archive/releases/v2.2.0/execution.md)。
