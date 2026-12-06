import { shanghaiToday } from "../lib/format";
import type {
  AccountsListResponse,
  CashFlowActiveResponse,
  CashFlowOutlookFacts,
  CategoriesListResponse,
  CategoryDirection,
  InstallmentLiabilitiesResponse,
  InstallmentPlan,
  InstallmentPlanPage,
  InstallmentPlanStatus,
  LedgerFilterParams,
  LedgerSearchParams,
  MonthlyTrendResponse,
  PeriodDrillDownParams,
  PeriodReportDrillDownPageV2,
  PeriodReportV2,
  ReimbursementListParams,
  ReimbursementListResponse,
  ReportCsvExportResult,
  ReportPeriodKind,
  SpendingReport,
  TransactionPage,
  TransactionsCsvExportResult,
} from "./types";

export class McpClientError extends Error {
  readonly code: string;
  readonly status?: number;
  readonly details?: Record<string, unknown>;

  constructor(
    code: string,
    message: string,
    status?: number,
    details?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "McpClientError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

interface CacheEntry {
  revision: number | null;
  businessDate: string;
  storedAt: number;
  value: unknown;
}

export interface FiscalMcpClientOptions {
  endpoint: string;
  getToken: () => string | null;
  onUnauthorized: () => void;
  onRevisionChange?: (revision: number) => void;
}

const MAX_CACHE_ENTRIES = 120;
const CACHE_TTL_MS = 60_000;

function extractDataRevision(payload: unknown): number | null {
  if (!payload || typeof payload !== "object") return null;
  const obj = payload as Record<string, unknown>;
  const meta = obj.meta && typeof obj.meta === "object" ? (obj.meta as Record<string, unknown>) : null;
  const candidates = [meta?.data_revision, obj.data_revision];
  for (const candidate of candidates) {
    if (typeof candidate === "number" && Number.isInteger(candidate) && candidate >= 0) {
      return candidate;
    }
  }
  return null;
}

function stableCacheKey(tool: string, args: Record<string, unknown>): string {
  const keys = Object.keys(args).sort();
  const normalized: Record<string, unknown> = {};
  for (const key of keys) {
    const val = args[key];
    if (val !== undefined) {
      normalized[key] = val;
    }
  }
  return `${tool}:${JSON.stringify(normalized)}`;
}

function stripUndefined<T extends Record<string, unknown>>(obj: T): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v !== undefined) {
      out[k] = v;
    }
  }
  return out;
}

/**
 * Pure read-only & export MCP JSON-RPC 2.0 client over HTTP.
 *
 * Features:
 * - Sends `Authorization: Session <token>` to the configured MCP endpoint.
 * - Automatically clears session and invokes `onUnauthorized` on 401 or expired session errors.
 * - Maintains a lightweight `data_revision`-keyed read cache with in-flight request deduplication.
 * - Exposes typed wrappers for all Fiscal V2.5.0 read-only & export MCP tools.
 */
export class FiscalMcpClient {
  private requestCounter = 0;
  private latestRevision: number | null = null;
  private readonly cache = new Map<string, CacheEntry>();
  private readonly inflight = new Map<string, Promise<unknown>>();

  constructor(private readonly options: FiscalMcpClientOptions) {}

  getRevision(): number | null {
    return this.latestRevision;
  }

  /**
   * Clear cached read responses (e.g. when user clicks manual refresh or signs out).
   */
  clearCache(): void {
    this.cache.clear();
  }

  private observeRevision(rev: number | null): void {
    if (rev === null) return;
    if (this.latestRevision === null || rev > this.latestRevision) {
      const changed = this.latestRevision !== null && rev > this.latestRevision;
      this.latestRevision = rev;
      if (changed) {
        // Invalidate entries pinned to older revisions.
        for (const [key, entry] of this.cache.entries()) {
          if (entry.revision === null || entry.revision < rev) {
            this.cache.delete(key);
          }
        }
      }
      this.options.onRevisionChange?.(rev);
    }
  }

  private isCacheFresh(entry: CacheEntry, nowMs: number, today: string): boolean {
    if (entry.businessDate !== today) {
      return false;
    }
    if (nowMs - entry.storedAt >= CACHE_TTL_MS) {
      return false;
    }
    if (this.latestRevision !== null && entry.revision !== null) {
      return entry.revision === this.latestRevision;
    }
    return true;
  }

  private setCache(key: string, value: unknown, revision: number | null): void {
    const today = shanghaiToday();
    this.cache.delete(key);
    if (this.cache.size >= MAX_CACHE_ENTRIES) {
      const oldestKey = this.cache.keys().next().value;
      if (oldestKey !== undefined) {
        this.cache.delete(oldestKey);
      }
    }
    this.cache.set(key, {
      revision: revision ?? this.latestRevision,
      businessDate: today,
      storedAt: Date.now(),
      value,
    });
  }

  async callTool<T>(
    name: string,
    rawArgs: Record<string, unknown> = {},
    options: { cache?: boolean; bypassCache?: boolean } = {},
  ): Promise<T> {
    const { cache = true, bypassCache = false } = options;
    const args = stripUndefined(rawArgs);
    const cacheKey = stableCacheKey(name, args);

    if (cache && !bypassCache) {
      const cached = this.cache.get(cacheKey);
      if (cached) {
        if (this.isCacheFresh(cached, Date.now(), shanghaiToday())) {
          return cached.value as T;
        }
        this.cache.delete(cacheKey);
      }
      const existingFlight = this.inflight.get(cacheKey);
      if (existingFlight) {
        return existingFlight as Promise<T>;
      }
    }

    const promise = this.executeRpc<T>(name, args).then((result) => {
      const rev = extractDataRevision(result);
      this.observeRevision(rev);
      if (cache) {
        this.setCache(cacheKey, result, rev);
      }
      return result;
    });

    if (cache) {
      this.inflight.set(cacheKey, promise);
      promise.finally(() => {
        if (this.inflight.get(cacheKey) === promise) {
          this.inflight.delete(cacheKey);
        }
      });
    }

    return promise;
  }

  private async executeRpc<T>(name: string, args: Record<string, unknown>): Promise<T> {
    const token = this.options.getToken();
    if (!token) {
      this.options.onUnauthorized();
      throw new McpClientError("unauthorized", "登录会话已失效，请重新验证。", 401);
    }

    const id = ++this.requestCounter;
    let response: Response;
    try {
      response = await fetch(this.options.endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: `Session ${token}`,
        },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id,
          method: "tools/call",
          params: {
            name,
            arguments: args,
          },
        }),
      });
    } catch {
      throw new McpClientError("network_error", "无法连接 Fiscal MCP 服务，请检查网络后重试。");
    }

    if (response.status === 401) {
      this.clearCache();
      this.options.onUnauthorized();
      throw new McpClientError("session_expired", "登录会话已过期或已注销，请重新登录。", 401);
    }

    const rpcBody = (await response.json().catch(() => null)) as Record<string, unknown> | null;
    if (!response.ok || !rpcBody) {
      throw new McpClientError(
        "http_error",
        `Fiscal MCP 请求失败（HTTP ${response.status}）。`,
        response.status,
      );
    }

    if (rpcBody.error && typeof rpcBody.error === "object") {
      const rpcErr = rpcBody.error as Record<string, unknown>;
      throw new McpClientError(
        "rpc_error",
        typeof rpcErr.message === "string" ? rpcErr.message : "MCP 协议返回错误。",
      );
    }

    const result = rpcBody.result as Record<string, unknown> | undefined;
    if (!result || typeof result !== "object") {
      throw new McpClientError("invalid_response", "MCP 响应缺少 result 字段。");
    }

    const payload = this.extractStructuredPayload(result);

    if (result.isError === true) {
      const errObj =
        payload && typeof payload === "object" && "error" in payload
          ? ((payload as Record<string, unknown>).error as Record<string, unknown> | undefined)
          : undefined;
      const errCode = typeof errObj?.code === "string" ? errObj.code : "tool_error";
      const errMsg =
        typeof errObj?.message === "string" ? errObj.message : `工具 ${name} 调用失败。`;
      const errDetails =
        errObj?.details && typeof errObj.details === "object"
          ? (errObj.details as Record<string, unknown>)
          : undefined;

      if (errCode === "session_expired" || errCode === "unauthorized") {
        this.clearCache();
        this.options.onUnauthorized();
      }
      throw new McpClientError(errCode, errMsg, undefined, errDetails);
    }

    return payload as T;
  }

  private extractStructuredPayload(result: Record<string, unknown>): unknown {
    if (result.structuredContent !== undefined) {
      return result.structuredContent;
    }
    const content = result.content;
    if (Array.isArray(content) && content.length > 0) {
      const first = content[0] as Record<string, unknown>;
      if (typeof first?.text === "string") {
        try {
          return JSON.parse(first.text);
        } catch {
          return first.text;
        }
      }
    }
    return result;
  }

  // -------------------------------------------------------------------------
  // Typed Read-Only & Export Tools (Block C + Block D shared surface)
  // -------------------------------------------------------------------------

  getCashFlowOutlook(windowDays = 30, bypassCache = false): Promise<CashFlowOutlookFacts> {
    return this.callTool<CashFlowOutlookFacts>(
      "fiscal_get_cash_flow_outlook",
      { window_days: windowDays },
      { bypassCache },
    );
  }

  getMonthlyReport(period: string, bypassCache = false): Promise<PeriodReportV2> {
    return this.callTool<PeriodReportV2>(
      "fiscal_get_monthly_report",
      { period },
      { bypassCache },
    );
  }

  getYearlyReport(year: string, bypassCache = false): Promise<PeriodReportV2> {
    return this.callTool<PeriodReportV2>(
      "fiscal_get_yearly_report",
      { year },
      { bypassCache },
    );
  }

  getMonthlyTrend(
    months = 12,
    endMonth?: string,
    bypassCache = false,
  ): Promise<MonthlyTrendResponse> {
    return this.callTool<MonthlyTrendResponse>(
      "fiscal_get_monthly_trend",
      { months, end_month: endMonth },
      { bypassCache },
    );
  }

  listCashFlowItems(
    params: { account_id?: string; month?: string } = {},
    bypassCache = false,
  ): Promise<CashFlowActiveResponse> {
    return this.callTool<CashFlowActiveResponse>(
      "fiscal_list_cash_flow_items",
      params,
      { bypassCache },
    );
  }

  listAccounts(includeArchived = false, bypassCache = false): Promise<AccountsListResponse> {
    return this.callTool<AccountsListResponse>(
      "fiscal_list_accounts",
      { include_archived: includeArchived },
      { bypassCache },
    );
  }

  listCategories(
    params: { direction?: CategoryDirection; include_archived?: boolean } = {},
    bypassCache = false,
  ): Promise<CategoriesListResponse> {
    return this.callTool<CategoriesListResponse>(
      "fiscal_list_categories",
      {
        direction: params.direction,
        include_archived: params.include_archived ?? false,
      },
      { bypassCache },
    );
  }

  searchLedger(params: LedgerSearchParams = {}, bypassCache = false): Promise<TransactionPage> {
    return this.callTool<TransactionPage>(
      "fiscal_search_ledger",
      { ...params },
      { bypassCache },
    );
  }

  listCreditCycleTransactions(
    params: { cycle_id: string; cursor?: string | null; limit?: number },
    bypassCache = false,
  ): Promise<TransactionPage> {
    return this.callTool<TransactionPage>(
      "fiscal_list_credit_cycle_transactions",
      { ...params },
      { bypassCache },
    );
  }

  getPeriodDrillDown(
    params: PeriodDrillDownParams,
    bypassCache = false,
  ): Promise<PeriodReportDrillDownPageV2> {
    return this.callTool<PeriodReportDrillDownPageV2>(
      "fiscal_get_period_drill_down",
      { ...params },
      { bypassCache },
    );
  }

  getSpendingReport(
    params: { date_from?: string; date_to?: string } = {},
    bypassCache = false,
  ): Promise<SpendingReport> {
    return this.callTool<SpendingReport>(
      "fiscal_get_spending_report",
      { ...params },
      { bypassCache },
    );
  }

  listReimbursements(
    params: ReimbursementListParams = {},
    bypassCache = false,
  ): Promise<ReimbursementListResponse> {
    return this.callTool<ReimbursementListResponse>(
      "fiscal_list_reimbursements",
      { ...params },
      { bypassCache },
    );
  }

  listInstallmentPlans(
    params: {
      account_id?: string;
      status?: InstallmentPlanStatus;
      cursor?: string;
      limit?: number;
    } = {},
    bypassCache = false,
  ): Promise<InstallmentPlanPage> {
    return this.callTool<InstallmentPlanPage>(
      "fiscal_list_installment_plans",
      { ...params },
      { bypassCache },
    );
  }

  getInstallmentPlan(planId: string, bypassCache = false): Promise<InstallmentPlan> {
    return this.callTool<InstallmentPlan>(
      "fiscal_list_installment_plans",
      { plan_id: planId },
      { bypassCache },
    );
  }

  getInstallmentLiabilities(
    accountId?: string,
    bypassCache = false,
  ): Promise<InstallmentLiabilitiesResponse> {
    return this.callTool<InstallmentLiabilitiesResponse>(
      "fiscal_get_installment_liabilities",
      { account_id: accountId },
      { bypassCache },
    );
  }

  exportReport(periodKind: ReportPeriodKind, period: string): Promise<ReportCsvExportResult> {
    return this.callTool<ReportCsvExportResult>(
      "fiscal_export_report",
      { period_kind: periodKind, period, format: "csv" },
      { cache: false },
    );
  }

  exportTransactions(filters: LedgerFilterParams = {}): Promise<TransactionsCsvExportResult> {
    return this.callTool<TransactionsCsvExportResult>(
      "fiscal_export_transactions",
      { ...filters },
      { cache: false },
    );
  }
}
