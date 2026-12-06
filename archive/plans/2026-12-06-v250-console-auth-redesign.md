# Fiscal V2.5.0 架构规划与执行计划：桌面财务工作台重构、双处 TOTP 鉴权收紧与 MCP/Backend 补齐

> 规划日期：2026-12-06（Asia/Shanghai）｜目标版本：**V2.5.0**｜基线：`main` `7c4a057`（线上 `V2.4.0 Build60`，tag `v2.4.0-build60` → `4088936`，NB Backend `5dca7810c3b1` / Alembic `20261010_0043`，HZ MCP/Web Build60）
> 权威入口：[PROJECT_PLAN.md](../../PROJECT_PLAN.md)

---

## 1. 当前目标与边界

### 核心目标
1. **鉴权收紧与持久化（仅留两处 TOTP）**：
   - **处 ① 桌面面板登录**：新增独立面板 TOTP 登录/注销/会话查询接口，签发**只读** Session（空闲 **7 天** / 最长 **30 天**）；浏览器 `localStorage` + MCP 单机 SQLite 持久化，刷新、关页与 HZ 重启均不掉线；支持主动退出登录（服务端注销 + 前端清除）。
   - **处 ② Agent 写入窗口**：Agent 使用专用长期只读+暂存 Key（`FISCAL_MCP_AGENT_KEY`，固定 `read:reports,read:ledger,export:reports,stage:imports`，绝不含 `commit:imports`）免验证码执行全部读/分析/暂存/校验；需写入时由该 Key 发起 `write_window` 申请，用户在 `/agent/approve/` 输 1 次 6 位验证码开启 **60 分钟**写入窗口（SQLite 持久化，到期自动退回只读+暂存）。
   - **安全收紧**：彻底关闭公网匿名 `POST /auth/challenges` 建会话入口，消除外部匿名刷待批队列与猜码风险（同步关闭历史 D1 风险）；保留 `FISCAL_MCP_BREAK_GLASS_KEY` 应急兜底。
2. **桌面纯只读财务工作台从零重写**：
   - 彻底丢弃旧 `Web/src/` 从零重写，100% 纯只读（所有写入仅走 Agent），专注桌面宽屏高信息密度体验（不做移动端适配）。
   - 落地 5 页信息架构：**总览（首页）、账户与负债、收支报告（月报+年报一体）、现金流预测、账本流水**，顶栏整合 CSV 导出、`data_revision` 刷新与退出登录（砍掉旧设置大页与假 Excel 按钮）。
   - 保留并同步更新 `Web/public/.well-known/fiscal-agent.json`、`Web/public/agent/index.html`、`Web/public/agent/approve/index.html`，补齐 `Web/public/robots.txt`。
   - **强制两步视觉门禁**：先完成工程骨架 + 登录页 + 第一屏「总览」高保真可交互样板并桌面截图给用户确认，确认后再全量铺开其余 4 页。
3. **Backend & MCP 同步打包补齐**：
   - **Backend**：修复 `import_batches` 的 `create`/`validate`/`ignore` 误递增 `data_revision`（仅 `commit` 等真实改账才递增）；验证既有接口已完整覆盖新面板，**零新增后端路由、零 Alembic 数据库迁移**。
   - **MCP 只读与导出补齐**：保留分类真实 `color_hex`/`icon`、补齐流水筛选与导出、信用账期明细、报告同版本下钻、自定义消费报告、分期未来负债表、12 个月收支趋势聚合。
   - **MCP 记账纠错与双向平账（受 60 分钟写入窗口保护）**：开放 `fiscal_create_category.is_balance_adjustment`、放开 `fiscal_update_transaction` 完整人工字段纠错（并顺手修复 `credit_purchase` 编辑误回传 `credit_cycle_id` 的隐坑）、新增 `fiscal_void_transaction`。

### 明确非目标
- **零 Alembic 迁移**，不改动 PostgreSQL 表结构。
- **不做整期账单分期**，不新增提前结清/取消/修改分期工具。
- **Web 面板零写入能力**（不做网页端记账、编辑、审批批次或配置管理）；**不做移动端适配**。
- 不做多用户、不做 OAuth 授权服务器、不引入外部数据库或 Redis。

---

## 2. 关键技术决定

### 2.1 Backend 精确修改点（零迁移、零新接口）
经逐文件核查现有 Backend 路由与服务（`reports.py`、`transactions.py`、`credit.py`、`installments.py`、`reimbursements.py`、`cash_flow.py`、`categories.py`）：
- **已有能力确认**：
  - `CategoryService` 与 `ReportingService._excluded_category_ids()` 已对 `income` 与 `expense` 两个方向同步排除 `is_balance_adjustment=True` 分类，**双向平账无需改后端**。
  - `GET /reports/v2/{monthly|yearly}/{period}`、`GET /reports/v2/period-drill-down`、`GET /reports/facts`、`GET /reports/spending`、`GET /reports/debt`、`GET /cash-flow-items`（已含逾期/30天内/30天后远期/未定日期四类）、`GET /credit-cycles/{id}/transactions`、`GET /installment-liabilities`、`GET /transactions`（已含 `kind`/`source`/`classification`/`include_voided`）、`GET /transactions/export.csv`、`PUT /transactions/{id}`、`POST /transactions/{id}/void` 均已就绪。
- **唯一后端代码修改**：
  1. `Backend/src/fiscal_api/api/routes/import_batches.py`：
     - 移除 `POST /import-batches`（`create_import_batch`）的 `dependencies=[formal_mutation(...)]`。
     - 移除 `POST /import-batches/{batch_id}/validate`（`validate_import_batch`）的 `dependencies=[formal_mutation(...)]`。
     - 移除 `POST /import-batches/{batch_id}/ignore`（`ignore_import_batch`）的 `dependencies=[formal_mutation(...)]`。
     - **保留** `POST /import-batches/{batch_id}/commit`（`commit_import_batch`）的 `dependencies=[formal_mutation("ai", "ledger", "accounts", "reports")]`（注：幂等重放时 `service.commit` 直接早退不调 `session.commit()`，因此重放也不会误递增）。
  2. `Backend/tests/test_p22_revision_route_matrix.py`：
     - 将 `/api/v1/import-batches`、`/api/v1/import-batches/{batch_id}/validate`、`/api/v1/import-batches/{batch_id}/ignore` 纳入非账本写入 POST 豁免集合（与 preview/auth 路由并列，注释说明暂存态变更不属账本 revision）。
  3. 新增 `Backend/tests/test_v250_import_batch_revision_postgres.py`：真库验证 `create` → `validate` → `ignore` 全程 `data_revision` 不变，`commit` 递增 +1，重放 `commit` 不再递增。

### 2.2 鉴权 API 契约与身份模型（MCP Gateway）

#### 三类凭证与权限矩阵
| 凭证类型 | HTTP Header | 来源 / 签发 | 权限 Scopes | TOTP 要求 | 写入窗口 |
|---|---|---|---|---|---|
| 桌面面板 Session | `Authorization: Session <token>` | `POST /auth/panel/login` | 固定 `read:reports, read:ledger, export:reports` | 仅登录 1 次（空闲 7 天 / 最长 30 天） | **永不允许**（申请直接 403/400） |
| Agent 专用 Key | `Authorization: Bearer <agent_key>` | env `FISCAL_MCP_AGENT_KEY` | 固定 `read:reports, read:ledger, export:reports, stage:imports`（硬禁止含 `commit:imports`） | 读/分析/导出/暂存 **0 次**；写入需批准开启 60m 窗口 | 支持（绑定 `key_fingerprint`，60 分钟自动失效） |
| 应急 Break-glass Key | `Authorization: Bearer <bg_key>` | env `FISCAL_MCP_BREAK_GLASS_KEY` | 全量 5 Scopes（含 `commit:imports`） | 人工应急兜底，免窗口 | 免窗口（提交批次自动签发内部 HMAC confirmation） |

> 注：本地 stdio/测试环境仍兼容 `FISCAL_MCP_API_KEY`（`label="legacy-environment"`），生产 HZ 留空；`FISCAL_MCP_AGENT_KEY` 设为必填且独立于后端/确认/应急密钥。

#### 精确 `/auth/*` HTTP 契约（全部响应加 `Cache-Control: no-store`）
`MCP/src/fiscal_mcp/http_server.py` 将鉴权前缀匹配由 `/auth/challenges` 扩展为 `/auth/`（现有 `MCP/ops/nginx/fiscal-mcp.conf` 已有 `location ^~ /auth/`，无需改动 Nginx 路由）：

1. **`POST /auth/panel/login`**（桌面面板专用登录，公网可达，严控限流）
   - 请求：`{"totp": "123456"}`
   - 校验：单源限流（5 次失败 / 5 分钟）+ 面板全局限流（20 次失败 / 10 分钟，独立于 Agent 审批预算防互相 DoS）+ SQLite `BEGIN IMMEDIATE` 原子校验 TOTP 与 `totp_state.last_counter` 防重放。
   - 成功 `200 OK`：
     ```json
     {
       "session_token": "fiscal_panel_v1_...",
       "label": "owner-panel",
       "scopes": ["export:reports", "read:ledger", "read:reports"],
       "issued_at": "2026-12-06T08:00:00+00:00",
       "session_expires_at": "2026-12-13T08:00:00+00:00",
       "absolute_expires_at": "2027-01-05T08:00:00+00:00"
     }
     ```
   - 错误：`400 invalid_totp`、`409 totp_reused`、`429 auth_rate_limited`、`503 totp_unconfigured`。

2. **`POST /auth/panel/logout`**（桌面面板主动注销）
   - Header：`Authorization: Session <panel_token>`（缺 Header 返回 `401 unauthorized`）。
   - 行为：在 SQLite 将对应 `token_fingerprint` 标记 `revoked_at = now`（对已过期/已注销 token 幂等返回 `200 {"status": "logged_out"}`）。浏览器同步清除 `localStorage`。

3. **`GET /auth/panel/session`**（桌面面板启动探活与到期元数据）
   - Header：`Authorization: Session <panel_token>`。
   - 成功 `200 OK`：返回 `{label, scopes, issued_at, session_expires_at, absolute_expires_at}`；失效/已注销返回 `401 {"error": {"code": "session_expired", ...}}`。

4. **`POST /auth/challenges`**（**关闭匿名访问，仅限 Agent 发起 `write_window`**）
   - Header：**必须**携带 `Authorization: Bearer <FISCAL_MCP_AGENT_KEY>`（无 Header、无效 Key、或使用 `Session` 凭证一律返回 `401 unauthorized` / `403 insufficient_scope`）。
   - 请求体：`{"kind": "write_window", "client_label": "...", "intent": "..."}`（兼容旧名 `"operation"`；若传 `kind="session"` 返回 `400 session_challenge_disabled`）。
   - 限流：按 `principal_fingerprint` 限制每 15 分钟最多创建 5 次申请（`429 too_many_pending`）；同一主体仅保留最新 1 条待批（新申请自动替换旧申请）。
   - 成功 `201 Created`：返回 `{challenge_id, poll_token, kind: "write_window", expires_at, pairing_code, approval_url}`（默认有效期 600 秒）。

5. **`GET /auth/challenges/pending`**（批准页轮询，无密钥泄露）
   - 仅返回当前未过期、未批准、未锁定的 `write_window` 申请列表（无待批时返回 `{"items": []}`）。因匿名已无法创建申请，彻底消除队列占满与无凭据猜码面。

6. **`GET /auth/challenges/{challenge_id}`**（Agent 轮询审批结果）
   - Header：`X-Fiscal-Poll-Token: <poll_token>`。
   - 返回 `{challenge_id, kind: "write_window", status: "pending"|"approved", expires_at, pairing_code, write_window_expires_at?}`。

7. **`POST /auth/challenges/{challenge_id}/approve`**（用户在 `/agent/approve/` 提交 6 位 TOTP）
   - 请求：`{"totp": "123456"}`。
   - 限流与防 D1：单源失败 ≤ 5 次 / 5 分钟；单条 challenge 累计错码达到 5 次直接锁定失效（`429 challenge_locked`，配合创建限流将极端被注入 Agent 场景的猜测上限压制到 25 次 / 15 分钟，无需增加用户手输配对码摩擦）；原子校验 TOTP counter 防重放。
   - 成功后在 SQLite 写入 `write_windows(principal_fingerprint, expires_at = now + 3600s)`，返回 `200 {challenge_id, status: "approved", kind: "write_window", write_window_expires_at}`。

8. **`GET /health`**（公开状态，不含路径/密钥）
   - 返回 `{service: "fiscal-mcp", status: "ok", auth_mode: "agent_key_and_panel_totp", totp_configured, state_store: "sqlite", panel_idle_seconds, panel_absolute_seconds, write_window_seconds}`。

### 2.3 SQLite 持久化表结构、并发安全与 HZ 运维边界
- **实现模块**：新增 `MCP/src/fiscal_mcp/state_store.py`（仅用 Python 标准库 `sqlite3`，零新增第三方依赖）。
- **文件路径与权限**：
  - 环境变量：`FISCAL_MCP_STATE_DB`（生产固定 `/var/lib/fiscal-mcp/auth.sqlite3`；测试默认 `:memory:` 或临时文件；`preflight.py` 在 `staging`/`production` 下强制要求非空绝对路径）。
  - `MCP/ops/systemd/fiscal-mcp.service` 新增：
    ```ini
    StateDirectory=fiscal-mcp
    StateDirectoryMode=0700
    ReadWritePaths=/var/lib/fiscal-mcp
    ```
    配合已有 `ProtectSystem=strict` 与 `UMask=0077`，确保目录 `0700`、SQLite 及 `-wal`/`-shm` 归属 `fiscal-mcp:fiscal-mcp` 且权限 `0600`（应用启动时也显式对非 `:memory:` 文件执行 `chmod 0o600`）。
- **并发与事务**：
  - `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000;`
  - 进程内 `threading.Lock` + SQLite `BEGIN IMMEDIATE` 保护所有 TOTP 验证与写入，杜绝同 30 秒时间步并发重放。
  - `panel_sessions.last_seen_at` 采用 **60 秒节流写盘**（距上次落盘 ≥ 60 秒才 `UPDATE`），避免并发读取页面时写锁竞争，而空闲过期判定仍严格按 7 天计算。
  - **明文零落盘**：SQLite 仅存 SHA-256 十六进制指纹（`token_fingerprint`、`principal_fingerprint`、`poll_fingerprint`）与整数 `last_counter`，永不存 token、Key 或验证码明文。
- **表结构（启动幂等 `CREATE TABLE IF NOT EXISTS`）**：
  1. `schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)`
  2. `totp_state (id INTEGER PRIMARY KEY CHECK (id = 1), last_counter INTEGER NOT NULL, updated_at REAL NOT NULL)`
  3. `panel_sessions (token_fingerprint TEXT PRIMARY KEY, label TEXT NOT NULL, scopes_json TEXT NOT NULL, issued_at REAL NOT NULL, last_seen_at REAL NOT NULL, absolute_expires_at REAL NOT NULL, revoked_at REAL)` + `INDEX (absolute_expires_at)`
  4. `write_windows (principal_fingerprint TEXT PRIMARY KEY, label TEXT NOT NULL, opened_at REAL NOT NULL, expires_at REAL NOT NULL)`
  5. `auth_challenges (challenge_id TEXT PRIMARY KEY, poll_fingerprint TEXT NOT NULL, kind TEXT NOT NULL, principal_fingerprint TEXT NOT NULL, label TEXT NOT NULL, intent TEXT NOT NULL, pairing_code TEXT NOT NULL, source TEXT NOT NULL, failed_attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, expires_at REAL NOT NULL, approved_at REAL)` + `INDEX (principal_fingerprint, expires_at)`
  6. `auth_rate_events (id INTEGER PRIMARY KEY AUTOINCREMENT, bucket TEXT NOT NULL, scope_key TEXT NOT NULL, occurred_at REAL NOT NULL)` + `INDEX (bucket, scope_key, occurred_at)`
  - 每次写入附带清理过期 challenge 与超过 24 小时的 rate event。

### 2.4 MCP 新增与变更工具清单（30 → 37 工具，15 个受写入窗口保护）

#### A. 既有工具增强（6 项）
1. **`fiscal_list_categories`**（`read:ledger`）：`CATEGORY_FIELDS` 补透 `color_hex`、`icon`、`examples`、`sort_order`。
2. **`fiscal_list_accounts`**（`read:ledger`）：`CYCLE_FIELDS` 补透 `purchase_minor`、`opening_minor`、`installment_principal_minor`、`installment_fee_minor`，支撑账户页账单构成拆解。
3. **`fiscal_search_ledger`**（`read:ledger`）：新增透传 `kind`、`source`、`include_voided`（默认 `false`）、`classification`（`all | categorized | uncategorized`，支撑面板「仅看未分类」原生 SQL 游标分页）。
4. **`fiscal_list_reimbursements`**（`read:ledger`）：新增透传 `cursor`（与可选 `include_voided`），消除 50/100 条截断。
5. **`fiscal_create_category`**（`commit:imports`）：新增可选布尔参数 `is_balance_adjustment`（默认 `false`），支持创建正差额收入平账分类。
6. **`fiscal_update_transaction`**（`commit:imports`）：
   - 放开人工可改全字段：`kind`（仅限 6 种人工类型 `income|expense|transfer|credit_purchase|repayment|borrowing`）、`amount_minor`、`occurred_at`、`title`、`note`、`account_id`、`category_id`、`destination_account_id`、`credit_cycle_id`（至少传 1 项，保留 `expected_version` 乐观锁）。
   - **关键不变量与 Bug 修复**：合并当前交易字段时，若最终 `kind` 不是 `repayment`，强制令 `credit_cycle_id = None`（修复既有代码编辑 `credit_purchase` 时把旧 `credit_cycle_id` 回传给后端导致 422 的隐坑）；切换 `kind` 时自动清理方向不兼容的 `destination_account_id` / `category_id` / `credit_cycle_id`；其余余额、信用额度、账期锁定、报销/分期/现金流联动锁全部复用后端 `PUT /transactions/{id}` 校验。

#### B. 新增工具（7 项，零冗余）
| 工具名 | Scope | 后端路由 | 用途 |
|---|---|---|---|
| `fiscal_void_transaction` | `commit:imports` | `POST /transactions/{id}/void` | Agent 记账纠错作废（需 `expected_version` 与写入窗口；后端自动拦报销/分期锁定并同步现金流） |
| `fiscal_get_period_drill_down` | `read:reports` | `GET /reports/v2/period-drill-down` | 月报/年报同 `expected_data_revision` 下按分类/商户/账户/来源精确下钻 |
| `fiscal_list_credit_cycle_transactions` | `read:ledger` | `GET /credit-cycles/{cycle_id}/transactions` | 信用账户展开某期未结清账单的逐笔交易明细（游标分页） |
| `fiscal_get_spending_report` | `read:reports` | `GET /reports/spending` | 任意 `date_from..date_to` 分层分类（含父子与真实色）及双口径消费趋势 |
| `fiscal_get_installment_liabilities` | `read:ledger` | 传 `account_id` 调 `GET /installment-liabilities`；不传调 `GET /reports/debt` 投影统一结构 | 账户与负债「分期计划」未来按月本息还款表（支持单卡或全卡汇总） |
| `fiscal_export_transactions` | `export:reports` | `GET /transactions/export.csv` | 按当前流水筛选条件导出 CSV（base64 + 东八区文件名 + `data_revision`） |
| `fiscal_get_monthly_trend` | `read:reports` | 并发(≤4)复用共享 `httpx.AsyncClient` 调 `GET /reports/v2/monthly/{YYYY-MM}` 提取 `summary` | 1 次调用返回近 N 个月（默认 12，上限 24）逐月收入/净消费/个人实付/净结余，支撑首页与年报趋势图且避免触发 Nginx `5r/s` 限流；零财务重算 |

> 同步优化：`HttpFiscalBackendAdapter` 支持复用持久 `httpx.AsyncClient`（降低 HZ→NB TLS 握手耗时）；`SERVER_VERSION` 升至 `"2.5.0+build61"`。

### 2.5 Web 前端技术选型、视觉规范与 5 页架构
- **工程与依赖**：保留 Vite 5 + React 18 + TypeScript 5.6；**彻底清空旧 `Web/src/` 重写**；新增仅两个依赖：**`echarts`**（`echarts/core` 按需 tree-shaking，`CanvasRenderer` + Bar/Line/Pie/Tooltip/Grid/Legend/MarkLine）与 **`lucide-react`**（线性图标）。不引入重型 UI 组件库与外部路由库，自研轻量 URL Hash 路由（支持跨页下钻参数与前进/后退）+ 按 `data_revision` 键控的轻量读缓存。
- **桌面视觉基调**：
  - 仅桌面宽屏（主视口 `1280px–1680px`，内容区 `max-width: 1480px`，左侧固定 `220px` 导航 + `52px` 粘性顶栏）。
  - 冷静克制的财务工作台风格：`#F6F7F5` 画布底、`#FFFFFF` 卡片与 `1px solid #E4E8E5` 细边框、`#16654A` 品牌深绿、语义色严格克制（收入 `#157347`、常规支出深墨 `#1F2937`、提醒/待办琥珀 `#B45309`、仅逾期/超限/资金缺口用红 `#C23B2B`）；所有分类色严格使用后端 `color_hex`。
  - 全站金额强制 `tabular-nums` 右对齐、整数分精确格式化（杜绝浮点精度漂移）、东八区业务日期。
- **5 页信息架构与数据映射**：
  1. **总览（首页，`#/overview`）**【Step 1 样板】：资产负债 4 KPI（资金/负债/净资产/待回报销）+ 本月经营 4 KPI（收入/净消费/个人实付/净结余）+ 近 12 个月收支趋势 ECharts 组合图（点击柱跳对应月报）+ 待关注清单（逾期、未来 14/30 天应还、待回报销、未分类，逐项可点跳转）+ 本月 Top 分类（真实 `color_hex`，支持账面/个人实付切换，点击下钻流水）。数据：`fiscal_get_cash_flow_outlook(30)` + `fiscal_get_monthly_report(currentMonth)` + `fiscal_get_monthly_trend(12)` + `fiscal_list_cash_flow_items()` + `fiscal_list_categories(include_archived=true)`。
  2. **账户与负债（`#/accounts`）**：顶部净资产/额度/分期/报销总览条 + 页内三子视图切换：
     - *账户总览*：资金账户表（点击跳流水）+ 信用账户卡片/表（账单日/还款日、额度占用条、可展开查看全部未结清多期账单构成，点账期调用 `fiscal_list_credit_cycle_transactions` 看逐笔交易）。
     - *分期计划*：`fiscal_get_installment_liabilities` 未来按月还款柱图与表 + `fiscal_list_installment_plans` 计划进度列表（点击展开 `periods[]` 逐期表）。
     - *报销单*：`fiscal_list_reimbursements`（支持状态/关键词筛选与分页），展示申报/已回/待回进度条与关联消费明细（点击跳流水）。
  3. **收支报告（`#/reports`）**：月报/年报切换 + 期间导航 + **账面净消费 / 报销后个人实付**双口径切换 + 右上角导出当前期间 CSV；月报逐日 ECharts 柱图（带当月日均线）、年报逐月收支 ECharts 组合图（点击柱切该月月报）；真实配色分类环形图+排行表、商户 Top 排行（点击分类/商户通过 `fiscal_get_period_drill_down` 滑出同 `data_revision` 明细抽屉并可一键跳账本流水）；底部各账户期初→期末变动表（忠实展示 `unknown` 期初状态）。
  4. **现金流预测（`#/cash-flow`）**：未来 30 天余额推演公式卡（基于 `facts.disposable`：当前现金 + 预计流入 − 预计流出 = 预计余额，单列逾期/未定日期/无账期欠款告警）+ 账户/来源/方向筛选 + **4 级紧迫度分组**：**已逾期（置顶红框高亮）** / **未来 30 天（默认展开，附累计余额列）** / **30 天以后远期（默认折叠，支持按月或按账户汇总车贷/长期分期再展开）** / **未定日期**。
  5. **账本流水（`#/ledger`）**：关键词 + 快捷月份/日期段 + 账户 + 分类 + 交易类型 + **仅看未分类**（`classification=uncategorized`）+ 含作废筛选（全部同步 URL）；高密度 7 列流水表 + **游标分页「加载更多」**（彻底取消 100 条截断）；右侧 `440px` 交易详情抽屉（完整备注、postings、关联报销、关联分期、来源、一键复制交易 ID）；支持按当前筛选导出流水 CSV（`fiscal_export_transactions`）。
- **顶栏轻量工具区**：导出 CSV 弹出菜单（本月/本年/历史任选期间报告 CSV + 流水 CSV，Safari 延迟释放 ObjectURL）、`data_revision` 徽章与刷新、退出登录按钮。

---

## 3. 待决定事项

**无。** 全部产品决策已由用户拍板，所有工程与视觉技术选型已按上文定案。施工中仅需遵守两处人工检查点：
1. **Block C 完工视觉确认**：展示「总览」高保真桌面截图给用户确认风格与信息密度后，再启动 Block D。
2. **Block F 生产发布授权**：独立审查与本地全量验收通过后，经用户确认执行 NB/HZ 一条龙发布。

---

## 4. 分块施工拆解与并行策略

```
[Block A: Backend data_revision] ──┐
                                   ├──▶ [集成检查点: 真库 Backend+MCP 端到端] ──▶ [Block E: Codex 独立审查] ──▶ [Block F: 一条龙发布]
[Block B: MCP 鉴权/SQLite/工具]  ──┤                                                      ▲
                                   └──▶ [Block C: Web 骨架+登录+总览样板] ──▶ (用户确认截图) ──▶ [Block D: Web 其余 4 页] ─┘
```

| 施工块 | 负责人建议（主控拆派） | 文件独占边界 | 依赖 | 交付物 |
|---|---|---|---|---|
| **Block A**：Backend `data_revision` 修复 | `builder`（`neon-high`） | `Backend/src/fiscal_api/api/routes/import_batches.py`、`Backend/tests/test_p22_revision_route_matrix.py`、新增 `Backend/tests/test_v250_import_batch_revision_postgres.py` | 无（可与 B 并行） | `create/validate/ignore` 不递增 revision；仅 `commit` 递增；Backend 全门禁绿 |
| **Block B**：MCP 鉴权 SQLite、安全收紧、工具补齐与公开页同步 | `builder`（`neon-xhigh`，高危鉴权/写工具） | `MCP/src/fiscal_mcp/**`、`MCP/ops/**`、`MCP/scripts/preflight.py`、`MCP/tests/**`、`Web/public/**` | 无（可与 A 并行） | SQLite 持久化、双处 TOTP、关闭匿名建会话、37 工具、更新 `/agent/` 与 `/agent/approve/` 与 discovery；MCP 全测试 + preflight 绿 |
| **Block C**：Web Phase 1 骨架 + 登录页 +「总览」样板 | `builder`（`neon-high`） | `Web/package.json`、`Web/package-lock.json`、`Web/index.html`、`Web/src/**`（不含 `Web/public/`） | 契约冻结自本计划；联调依赖 B | 从零重写 `Web/src/`，交付登录页 + 总览高保真可交互样板 + 1440×900 真实数据截图供用户确认 |
| **Block D**：Web Phase 2 其余 4 页全量实现 | `builder`（`neon-high`） | `Web/src/**` | **必须等待用户确认 Block C 截图** | 账户与负债、收支报告、现金流预测、账本流水 + 全部下钻抽屉与 CSV 导出；`tsc -b && vite build` 绿 + 全 5 页桌面截图验收 |
| **Block E**：跨模型独立审查（Codex Read-Only） | `coordinator` 调 Codex CLI (`gpt-6.2-astra -e xhigh --read-only`) | 只读全仓，审查基线 **`v2.4.0-build58` (`5c45ec3`)..当前 HEAD**（覆盖未审的 Build59–60 + V2.5.0 全部改动） | A + B + C + D + 本地端到端验证通过 | 0 P0 / 0 P1（最多 3 轮熔断），记录未采纳项与验证证据 |
| **Block F**：一条龙发布与收尾 | `coordinator`（需用户发布指令） | NB Backend → HZ MCP（env/systemd/SQLite）→ HZ Web → 公网 smoke → 更新事实卡与归档 | Block E 放行 + 用户授权 | 新 tag `v2.5.0-build61`，双机健康，旧 release 保留可回退，本地临时库与产物清零 |

---

## 5. 验收标准

### 5.1 Backend 门禁（本地真实 PostgreSQL）
- `Backend/` 下依次通过：`uv run --frozen ruff format --check .`、`uv run --frozen ruff check .`、`uv run --frozen pyright`、一次性临时 Postgres 全量 `uv run --frozen pytest`（含新增 `test_v250_import_batch_revision_postgres.py`）、`uv run --frozen alembic upgrade head --sql`（确认零新迁移）。

### 5.2 MCP 门禁与本地真库端到端验收
- `MCP/tests` 全绿（覆盖 SQLite 重启恢复、并发 TOTP 防重放、`panel/login` 与 `panel/logout`、7d/30d 过期、60m 写入窗口开启/重启保持/过期、关闭匿名 `POST /auth/challenges`、限流与 challenge 锁定、12 项新增/增强工具及 `credit_purchase` 编辑修复）。
- `python3 MCP/scripts/preflight.py --target production --env-file <临时样例>` 校验正反用例通过；`ruff` 对比基线不新增告警。
- **本地真库端到端脚本**（一次性 Postgres + 真实 Backend `create_app` + 真实 MCP HTTP ASGI，覆盖全部真实业务流）：
  1. 匿名 `POST /auth/challenges` 返回 401；`kind=session` 被拒；
  2. `POST /auth/panel/login` 签发只读 Session → 模拟重建 `MCPHTTPApplication`（复用同一 SQLite）仍有效 → 拒绝写工具与开窗申请 → `POST /auth/panel/logout` 注销后立即 401；
  3. `FISCAL_MCP_AGENT_KEY` 0 验证码完成读报表/查账本/暂存批次/校验批次（确认 `data_revision` 不递增）→ 直接调写工具返回 `write_window_required` → 申请并批准 `write_window`（60 分钟）→ 成功提交批次（`data_revision` +1）、创建收入平账分类（`is_balance_adjustment=true` 且不计入收入）、修改 `credit_purchase` 金额与标题、作废一笔测试交易；
  4. 全部只读新工具（`period-drill-down`、`credit-cycle transactions`、`spending`、`installment-liabilities`、`export-transactions`、`monthly-trend`）返回与真实账本一致的结果；
  5. 用完立即 `dropdb` 清理一次性库。

### 5.3 Web 桌面视觉与交互验收
- `Web/` 下 `npm run build`（`tsc -b && vite build`）0 错误、0 console error。
- 面向**本地真实 Backend + MCP**（灌入含多账户、多期信用卡账单、车贷长期分期、部分回款报销、逾期项、未分类交易、12 个月历史数据的测试账本）启动桌面无头浏览器（`1440×900` 视口）验收并截图：
  - **阶段 1（Block C 门禁）**：登录页 +「总览」首页截图交用户确认。
  - **阶段 2（Block D 全量）**：账户与负债（含展开账期明细、分期计划、报销单）、收支报告（月报/年报双口径）、现金流预测（4 级分组与远期汇总）、账本流水（未分类筛选 + 加载更多 + 详情抽屉）全量截图，以及刷新/重开页免重登、退出注销生效、CSV 下载文件有效且非空、线上 `session` 模式忽略 `?mock`。

### 5.4 独立审查门禁（上线前必跑）
- 使用 Codex CLI `gpt-6.2-astra`（`-e xhigh --read-only`）审查 **`v2.4.0-build58` (`5c45ec3`)..V2.5.0 目标提交**，确保覆盖 Build59、Build60 与 V2.5.0 全量改动，达到 **0 P0 / 0 P1** 方可放行发布。

---

## 6. Builder 第一步

1. **并行启动 Block A 与 Block B**：
   - **Block A builder 第一步**：修改 `Backend/src/fiscal_api/api/routes/import_batches.py` 移除 `create`/`validate`/`ignore` 三个路由的 `formal_mutation` 依赖，更新 `Backend/tests/test_p22_revision_route_matrix.py`，并编写 `Backend/tests/test_v250_import_batch_revision_postgres.py` 在本地一次性 PostgreSQL 库跑通后端全套门禁。
   - **Block B builder 第一步**：新建 `MCP/src/fiscal_mcp/state_store.py` 实现 SQLite 持久层（WAL、`BEGIN IMMEDIATE`、`0600` 权限、6 张表与限流/防重放原语），随后重构 `auth.py`、`http_server.py`、`server.py` 与 `service.py` 接入双处 TOTP 鉴权，并补齐 6 项增强工具与 7 项新工具及 `Web/public/` 文档同步。
2. **启动 Block C（可待 Block B 冻结响应结构后立即开工）**：
   - 清空旧 `Web/src/`，安装 `echarts` 与 `lucide-react`，建立设计 tokens、桌面 Shell、Session 登录门禁与「总览」高保真样板，对接本地真库后端+MCP 截出 1440×900 桌面图交用户确认，确认后再推进 Block D。
