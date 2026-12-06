import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  Tag,
} from "lucide-react";
import type { FiscalMcpClient } from "../api/mcpClient";
import type {
  AccountItem,
  CategoryItem,
  LedgerFilterParams,
  TransactionClassification,
  TransactionItem,
  TransactionKind,
} from "../api/types";
import { Drawer } from "../components/Drawer";
import { downloadBase64Csv } from "../lib/download";
import {
  formatDateTimeShanghai,
  formatMinor,
  safeCategoryColor,
  shanghaiCurrentMonth,
} from "../lib/format";
import {
  INSTALLMENT_LEDGER_ROLE_LABELS,
  INSTALLMENT_PLAN_STATUS_LABELS,
  labelPostingRole,
  labelTransactionKind,
  labelTransactionSource,
  MANUAL_KIND_OPTIONS,
  monthDateRange,
  REIMBURSEMENT_STATUS_LABELS,
  shiftMonth,
} from "../lib/labels";
import { navigate } from "../router";

interface LedgerPageProps {
  client: FiscalMcpClient;
  params: URLSearchParams;
  refreshEpoch: number;
  onLoadingChange?: (loading: boolean) => void;
}

interface ParsedLedgerFilters {
  query: string;
  month: string;
  dateFrom: string;
  dateTo: string;
  accountId: string;
  categoryId: string;
  kind: TransactionKind | "";
  classification: TransactionClassification;
  includeVoided: boolean;
}

const VALID_KINDS = new Set<string>(MANUAL_KIND_OPTIONS.map((o) => o.value));

function parseFiltersFromParams(params: URLSearchParams): ParsedLedgerFilters {
  const monthParam = params.get("month") ?? "";
  const monthRange = monthParam ? monthDateRange(monthParam) : null;
  const dateFrom = params.get("date_from") ?? monthRange?.dateFrom ?? "";
  const dateTo = params.get("date_to") ?? monthRange?.dateTo ?? "";

  const rawKind = params.get("kind") ?? "";
  const kind = VALID_KINDS.has(rawKind) ? (rawKind as TransactionKind) : "";

  const rawClass = params.get("classification");
  const classification: TransactionClassification =
    rawClass === "uncategorized" || rawClass === "categorized" ? rawClass : "all";

  return {
    query: params.get("query") ?? "",
    month: monthRange ? monthParam : "",
    dateFrom,
    dateTo,
    accountId: params.get("account_id") ?? "",
    categoryId: params.get("category_id") ?? "",
    kind,
    classification,
    includeVoided: params.get("include_voided") === "true" || params.get("include_voided") === "1",
  };
}

function buildApiFilters(filters: ParsedLedgerFilters): LedgerFilterParams {
  return {
    query: filters.query.trim() || undefined,
    date_from: filters.dateFrom || undefined,
    date_to: filters.dateTo || undefined,
    account_id: filters.accountId || undefined,
    category_id:
      filters.classification === "uncategorized" ? undefined : filters.categoryId || undefined,
    kind: filters.kind || undefined,
    classification: filters.classification !== "all" ? filters.classification : undefined,
    include_voided: filters.includeVoided ? true : undefined,
  };
}

function isCategorizableKind(kind: string): boolean {
  return kind === "expense" || kind === "credit_purchase" || kind === "income";
}

function formatAmountDisplay(tx: TransactionItem): {
  text: string;
  className: string;
} {
  if (tx.kind === "income" || tx.kind === "reimbursement_receipt" || tx.kind === "credit_fee_refund" || tx.kind === "installment_refund") {
    return { text: `+${formatMinor(tx.amount_minor)}`, className: "amount-income" };
  }
  if (tx.kind === "expense" || tx.kind === "credit_purchase" || tx.kind === "installment_fee" || tx.kind === "credit_settlement_fee") {
    return { text: `−${formatMinor(tx.amount_minor)}`, className: "amount-expense" };
  }
  return { text: formatMinor(tx.amount_minor), className: "amount-muted" };
}

export function LedgerPage({
  client,
  params,
  refreshEpoch,
  onLoadingChange,
}: LedgerPageProps) {
  const filters = useMemo(() => parseFiltersFromParams(params), [params]);
  const [searchDraft, setSearchDraft] = useState(filters.query);

  // Sync draft search input when URL query changes externally (e.g. drill-down)
  useEffect(() => {
    setSearchDraft(filters.query);
  }, [filters.query]);

  // Reference metadata (accounts + categories, including archived for display lookup)
  const [accounts, setAccounts] = useState<AccountItem[]>([]);
  const [categories, setCategories] = useState<CategoryItem[]>([]);

  // Transactions list state
  const [items, setItems] = useState<TransactionItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  // Selected transaction for right-side 440px detail drawer
  const [selectedTx, setSelectedTx] = useState<TransactionItem | null>(null);
  const [copiedId, setCopiedId] = useState(false);

  // CSV export state
  const [exporting, setExporting] = useState(false);
  const [toast, setToast] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  // Fetch accounts & categories once (or on refresh)
  useEffect(() => {
    let cancelled = false;
    const bypass = refreshEpoch > 0;
    Promise.all([
      client.listAccounts(true, bypass),
      client.listCategories({ include_archived: true }, bypass),
    ])
      .then(([accRes, catRes]) => {
        if (cancelled) return;
        setAccounts(accRes.items ?? []);
        setCategories(catRes.items ?? []);
      })
      .catch(() => {
        // Non-blocking: table falls back gracefully if lookup metadata fails
      });
    return () => {
      cancelled = true;
    };
  }, [client, refreshEpoch]);

  // Fetch first page whenever URL filters or refreshEpoch change
  const apiFilters = useMemo(() => buildApiFilters(filters), [filters]);
  const filterSignature = JSON.stringify(apiFilters);

  useEffect(() => {
    let cancelled = false;
    const bypass = refreshEpoch > 0 || retryToken > 0;
    setLoading(true);
    setErrorMsg(null);
    onLoadingChange?.(true);

    client
      .searchLedger({ ...apiFilters, limit: 50 }, bypass)
      .then((page) => {
        if (cancelled) return;
        setItems(page.items ?? []);
        setNextCursor(page.next_cursor ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setErrorMsg(err instanceof Error ? err.message : "加载账本流水失败。");
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
        onLoadingChange?.(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, filterSignature, refreshEpoch, retryToken, onLoadingChange]);

  const updateUrlFilters = useCallback(
    (patch: Partial<ParsedLedgerFilters>) => {
      const next: ParsedLedgerFilters = { ...filters, ...patch };
      // Keep classification & categoryId mutually clean
      if (patch.classification === "uncategorized") {
        next.categoryId = "";
      } else if (patch.categoryId) {
        next.classification = "all";
      }
      navigate("/ledger", {
        query: next.query.trim() || undefined,
        month: next.month || undefined,
        date_from: next.month ? undefined : next.dateFrom || undefined,
        date_to: next.month ? undefined : next.dateTo || undefined,
        account_id: next.accountId || undefined,
        category_id: next.categoryId || undefined,
        kind: next.kind || undefined,
        classification: next.classification !== "all" ? next.classification : undefined,
        include_voided: next.includeVoided ? "true" : undefined,
      });
    },
    [filters],
  );

  const handleLoadMore = async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const page = await client.searchLedger({ ...apiFilters, cursor: nextCursor, limit: 50 });
      setItems((prev) => [...prev, ...(page.items ?? [])]);
      setNextCursor(page.next_cursor ?? null);
    } catch (err) {
      setToast({
        kind: "error",
        text: err instanceof Error ? err.message : "加载更多流水失败。",
      });
    } finally {
      setLoadingMore(false);
    }
  };

  const handleExportCsv = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const res = await client.exportTransactions(apiFilters);
      downloadBase64Csv(res.content_base64, res.filename || "fiscal-transactions.csv");
      setToast({ kind: "ok", text: `已导出 ${res.filename}` });
    } catch (err) {
      setToast({
        kind: "error",
        text: err instanceof Error ? err.message : "导出流水 CSV 失败。",
      });
    } finally {
      setExporting(false);
    }
  };

  const handleCopyId = async (id: string) => {
    try {
      await navigator.clipboard.writeText(id);
      setCopiedId(true);
      window.setTimeout(() => setCopiedId(false), 1800);
    } catch {
      // Fallback for non-HTTPS local preview
      const textarea = document.createElement("textarea");
      textarea.value = id;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
      setCopiedId(true);
      window.setTimeout(() => setCopiedId(false), 1800);
    }
  };

  const accountMap = useMemo(() => {
    const map = new Map<string, AccountItem>();
    for (const acc of accounts) map.set(acc.id, acc);
    return map;
  }, [accounts]);

  const categoryMap = useMemo(() => {
    const map = new Map<string, { name: string; color: string; archived: boolean }>();
    for (const cat of categories) {
      map.set(cat.id, {
        name: cat.name,
        color: safeCategoryColor(cat.color_hex),
        archived: Boolean(cat.archived_at),
      });
    }
    return map;
  }, [categories]);

  const activeAccounts = useMemo(
    () => accounts.filter((a) => !a.archived_at),
    [accounts],
  );
  const activeCategories = useMemo(
    () => categories.filter((c) => !c.archived_at),
    [categories],
  );

  const hasAnyFilter =
    Boolean(filters.query) ||
    Boolean(filters.month) ||
    Boolean(filters.dateFrom) ||
    Boolean(filters.dateTo) ||
    Boolean(filters.accountId) ||
    Boolean(filters.categoryId) ||
    Boolean(filters.kind) ||
    filters.classification !== "all" ||
    filters.includeVoided;

  const currentMonth = shanghaiCurrentMonth();
  const prevMonth = shiftMonth(currentMonth, -1);

  const formatAccountCell = (tx: TransactionItem): string => {
    const src = tx.account_id ? (accountMap.get(tx.account_id)?.name ?? "未知账户") : null;
    const dst = tx.destination_account_id
      ? (accountMap.get(tx.destination_account_id)?.name ?? "未知账户")
      : null;
    if ((tx.kind === "transfer" || tx.kind === "repayment") && src && dst) {
      return `${src} → ${dst}`;
    }
    return src ?? dst ?? "—";
  };

  return (
    <div className="page-stack">
      {/* Multi-Dimensional Filter Toolbar */}
      <section className="toolbar-card" aria-label="流水筛选条件" style={{ gap: 10 }}>
        <div className="toolbar-group" style={{ width: "100%", justifyContent: "space-between" }}>
          <form
            className="toolbar-group"
            onSubmit={(e) => {
              e.preventDefault();
              updateUrlFilters({ query: searchDraft });
            }}
          >
            <div className="toolbar-search">
              <Search size={14} className="toolbar-search-icon" />
              <input
                type="text"
                className="toolbar-input"
                placeholder="搜索标题、商户或备注…"
                value={searchDraft}
                onChange={(e) => setSearchDraft(e.target.value)}
              />
            </div>

            <button
              type="button"
              className={`toggle-chip${
                filters.month === currentMonth ? " toggle-chip--active" : ""
              }`}
              onClick={() =>
                updateUrlFilters(
                  filters.month === currentMonth
                    ? { month: "", dateFrom: "", dateTo: "" }
                    : { month: currentMonth, dateFrom: "", dateTo: "" },
                )
              }
            >
              本月
            </button>
            <button
              type="button"
              className={`toggle-chip${
                filters.month === prevMonth ? " toggle-chip--active" : ""
              }`}
              onClick={() =>
                updateUrlFilters(
                  filters.month === prevMonth
                    ? { month: "", dateFrom: "", dateTo: "" }
                    : { month: prevMonth, dateFrom: "", dateTo: "" },
                )
              }
            >
              上月
            </button>

            <input
              type="date"
              className="toolbar-input num"
              aria-label="开始日期"
              title="开始日期"
              value={filters.dateFrom}
              onChange={(e) =>
                updateUrlFilters({ month: "", dateFrom: e.target.value })
              }
            />
            <span style={{ color: "#9CA3AF", fontSize: 12 }}>至</span>
            <input
              type="date"
              className="toolbar-input num"
              aria-label="结束日期"
              title="结束日期"
              value={filters.dateTo}
              onChange={(e) =>
                updateUrlFilters({ month: "", dateTo: e.target.value })
              }
            />
          </form>

          <button
            type="button"
            className="primary-btn"
            style={{ height: 34 }}
            disabled={exporting}
            onClick={handleExportCsv}
          >
            {exporting ? <Loader2 size={14} className="spin" /> : <Download size={14} />}
            <span>导出筛选 CSV</span>
          </button>
        </div>

        <div className="toolbar-group" style={{ width: "100%", justifyContent: "space-between" }}>
          <div className="toolbar-group">
            <select
              className="toolbar-select"
              aria-label="账户筛选"
              value={filters.accountId}
              onChange={(e) => updateUrlFilters({ accountId: e.target.value })}
            >
              <option value="">全部账户</option>
              {activeAccounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {acc.name}
                </option>
              ))}
            </select>

            <select
              className="toolbar-select"
              aria-label="分类筛选"
              value={filters.classification === "uncategorized" ? "" : filters.categoryId}
              disabled={filters.classification === "uncategorized"}
              onChange={(e) => updateUrlFilters({ categoryId: e.target.value })}
            >
              <option value="">全部分类</option>
              {activeCategories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.direction === "income" ? "[收] " : ""}
                  {cat.name}
                </option>
              ))}
            </select>

            <select
              className="toolbar-select"
              aria-label="交易类型筛选"
              value={filters.kind}
              onChange={(e) =>
                updateUrlFilters({ kind: e.target.value as TransactionKind | "" })
              }
            >
              <option value="">全部类型</option>
              {MANUAL_KIND_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            <button
              type="button"
              className={`toggle-chip${
                filters.classification === "uncategorized" ? " toggle-chip--warn-active" : ""
              }`}
              onClick={() =>
                updateUrlFilters({
                  classification:
                    filters.classification === "uncategorized" ? "all" : "uncategorized",
                })
              }
            >
              <Tag size={13} />
              <span>仅看未分类</span>
            </button>

            <button
              type="button"
              className={`toggle-chip${filters.includeVoided ? " toggle-chip--active" : ""}`}
              onClick={() => updateUrlFilters({ includeVoided: !filters.includeVoided })}
            >
              <span>含已作废</span>
            </button>
          </div>

          {hasAnyFilter && (
            <button
              type="button"
              className="ghost-btn"
              onClick={() => {
                setSearchDraft("");
                navigate("/ledger");
              }}
            >
              <RotateCcw size={13} />
              <span>重置筛选</span>
            </button>
          )}
        </div>
      </section>

      {/* 7-Column High-Density Ledger Table */}
      <section className="card">
        <div className="card-header">
          <div className="card-title-group">
            <h2 className="card-title">账本交易流水</h2>
            <span className="card-subtitle">
              点击任意交易查看完整备注、记账分录、报销与分期关联详情
            </span>
          </div>
          <span className="badge badge--neutral num">
            已加载 {items.length} 笔{nextCursor ? " · 可继续加载" : ""}
          </span>
        </div>

        {loading && items.length === 0 ? (
          <div className="card-body">
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {Array.from({ length: 8 }, (_, idx) => (
                <div key={idx} className="skeleton" style={{ height: 40, width: "100%" }} />
              ))}
            </div>
          </div>
        ) : errorMsg ? (
          <div className="card-body">
            <div className="error-panel" style={{ border: "none", padding: 12 }}>
              <div className="error-panel-content">
                <AlertCircle size={20} className="error-panel-icon" />
                <div>
                  <h3 className="error-panel-title">加载账本流水失败</h3>
                  <p className="error-panel-msg">{errorMsg}</p>
                </div>
              </div>
              <button
                type="button"
                className="primary-btn"
                onClick={() => setRetryToken((t) => t + 1)}
              >
                <RefreshCw size={14} />
                <span>重试</span>
              </button>
            </div>
          </div>
        ) : items.length === 0 ? (
          <div className="empty-state" style={{ minHeight: 240 }}>
            <div className="empty-state-title">没有符合条件的交易记录</div>
            <div className="empty-state-sub">
              {hasAnyFilter ? "可尝试放宽日期范围或重置筛选条件" : "当前账本暂无入账流水"}
            </div>
          </div>
        ) : (
          <>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>标题与备注</th>
                    <th>分类</th>
                    <th>账户</th>
                    <th>类型</th>
                    <th className="col-right">金额</th>
                    <th>来源 / 状态</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((tx) => {
                    const cat = tx.category_id ? categoryMap.get(tx.category_id) : null;
                    const amt = formatAmountDisplay(tx);
                    const isVoided = Boolean(tx.voided_at);
                    const hasReimb = (tx.reimbursement_relations?.length ?? 0) > 0;
                    const hasInstallment = Boolean(tx.installment_plan_id || tx.installment_relation);

                    return (
                      <tr
                        key={tx.id}
                        className={`row-clickable${isVoided ? " row-voided" : ""}`}
                        onClick={() => {
                          setCopiedId(false);
                          setSelectedTx(tx);
                        }}
                      >
                        <td className="col-nowrap num">
                          <div style={{ fontWeight: 500 }}>{tx.business_date}</div>
                          <div style={{ fontSize: 12, color: "#9CA3AF" }}>
                            {formatDateTimeShanghai(tx.occurred_at).slice(6)}
                          </div>
                        </td>

                        <td>
                          <div className="cell-primary cell-title-strike">{tx.title}</div>
                          {tx.note && <div className="cell-sub">{tx.note}</div>}
                        </td>

                        <td className="col-nowrap">
                          {cat ? (
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                              <span
                                className="category-color-dot"
                                style={{ background: cat.color }}
                              />
                              <span>{cat.name}</span>
                            </span>
                          ) : isCategorizableKind(tx.kind) ? (
                            <span className="badge badge--warn">未分类</span>
                          ) : (
                            <span style={{ color: "#9CA3AF" }}>—</span>
                          )}
                        </td>

                        <td className="col-nowrap">{formatAccountCell(tx)}</td>

                        <td className="col-nowrap">
                          <span className="badge badge--neutral">
                            {labelTransactionKind(tx.kind)}
                          </span>
                        </td>

                        <td className={`col-right num ${amt.className}`}>{amt.text}</td>

                        <td className="col-nowrap">
                          <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                            <span style={{ fontSize: 12, color: "#6B7280" }}>
                              {labelTransactionSource(tx.source)}
                            </span>
                            {isVoided && <span className="badge badge--danger">已作废</span>}
                            {hasReimb && <span className="badge badge--warn">报销</span>}
                            {hasInstallment && <span className="badge badge--brand">分期</span>}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="table-footer">
              <span className="num">
                当前已加载 {items.length} 笔{nextCursor ? "，服务端仍有更多记录" : "，已全部显示"}
              </span>
              {nextCursor && (
                <button
                  type="button"
                  className="ghost-btn"
                  disabled={loadingMore}
                  onClick={handleLoadMore}
                >
                  {loadingMore && <Loader2 size={14} className="spin" />}
                  <span>加载更多</span>
                </button>
              )}
            </div>
          </>
        )}
      </section>

      {/* Right-Side 440px Transaction Detail Drawer */}
      <Drawer
        open={selectedTx !== null}
        width={440}
        title={selectedTx?.title ?? "交易详情"}
        subtitle={
          selectedTx
            ? `${selectedTx.business_date} · ${labelTransactionKind(selectedTx.kind)}`
            : undefined
        }
        onClose={() => setSelectedTx(null)}
      >
        {selectedTx && (() => {
          const amt = formatAmountDisplay(selectedTx);
          const cat = selectedTx.category_id ? categoryMap.get(selectedTx.category_id) : null;
          const isVoided = Boolean(selectedTx.voided_at);
          const reimbRelations = selectedTx.reimbursement_relations ?? [];
          const installmentRel = selectedTx.installment_relation;

          return (
            <>
              <div className="detail-amount-hero">
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <span className="badge badge--neutral">
                    {labelTransactionKind(selectedTx.kind)}
                  </span>
                  {isVoided ? (
                    <span className="badge badge--danger">已作废</span>
                  ) : (
                    <span className="badge badge--income">已入账有效</span>
                  )}
                </div>
                <div className={`detail-amount-value num ${amt.className}`}>{amt.text}</div>
                {selectedTx.note && (
                  <div style={{ fontSize: 13, color: "#4B5563", lineHeight: 1.55, marginTop: 2 }}>
                    {selectedTx.note}
                  </div>
                )}
              </div>

              <div className="detail-kv-list">
                <div className="detail-kv-row">
                  <span className="detail-kv-label">业务日期</span>
                  <span className="detail-kv-value num">{selectedTx.business_date}</span>
                </div>
                <div className="detail-kv-row">
                  <span className="detail-kv-label">发生时间（东八区）</span>
                  <span className="detail-kv-value num">
                    {formatDateTimeShanghai(selectedTx.occurred_at)}
                  </span>
                </div>
                <div className="detail-kv-row">
                  <span className="detail-kv-label">账户流向</span>
                  <span className="detail-kv-value">{formatAccountCell(selectedTx)}</span>
                </div>
                <div className="detail-kv-row">
                  <span className="detail-kv-label">分类</span>
                  <span className="detail-kv-value">
                    {cat ? (
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                        <span
                          className="category-color-dot"
                          style={{ background: cat.color }}
                        />
                        <span>{cat.name}</span>
                      </span>
                    ) : isCategorizableKind(selectedTx.kind) ? (
                      <span className="badge badge--warn">未分类</span>
                    ) : (
                      "—"
                    )}
                  </span>
                </div>
                <div className="detail-kv-row">
                  <span className="detail-kv-label">交易来源</span>
                  <span className="detail-kv-value">
                    {labelTransactionSource(selectedTx.source)}
                  </span>
                </div>
                <div className="detail-kv-row">
                  <span className="detail-kv-label">乐观锁版本</span>
                  <span className="detail-kv-value num">v{selectedTx.version}</span>
                </div>
                {selectedTx.voided_at && (
                  <div className="detail-kv-row">
                    <span className="detail-kv-label">作废时间</span>
                    <span className="detail-kv-value num" style={{ color: "#C23B2B" }}>
                      {formatDateTimeShanghai(selectedTx.voided_at)}
                    </span>
                  </div>
                )}
                <div className="detail-kv-row" style={{ alignItems: "center" }}>
                  <span className="detail-kv-label">交易 ID</span>
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                    <span className="mono-id" title={selectedTx.id}>
                      {selectedTx.id.slice(0, 8)}…{selectedTx.id.slice(-4)}
                    </span>
                    <button
                      type="button"
                      className="ghost-btn"
                      style={{ height: 28, padding: "0 8px", fontSize: 12 }}
                      onClick={() => handleCopyId(selectedTx.id)}
                    >
                      {copiedId ? <Check size={13} color="#157347" /> : <Copy size={13} />}
                      <span>{copiedId ? "已复制" : "复制"}</span>
                    </button>
                  </div>
                </div>
              </div>

              {/* Postings Breakdown */}
              {selectedTx.postings && selectedTx.postings.length > 0 && (
                <div>
                  <h4 className="detail-section-title">记账分录（Postings）</h4>
                  <div className="card" style={{ overflow: "hidden" }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>账户</th>
                          <th>角色</th>
                          <th className="col-right">变动额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selectedTx.postings.map((p) => (
                          <tr key={p.id}>
                            <td className="cell-primary">
                              {accountMap.get(p.account_id)?.name ?? p.account_id.slice(0, 8)}
                            </td>
                            <td className="col-nowrap">
                              <span className="badge badge--neutral">
                                {labelPostingRole(p.role)}
                              </span>
                            </td>
                            <td className="col-right num">
                              {formatMinor(p.amount_minor, { signed: true })}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Reimbursement Relations */}
              {reimbRelations.length > 0 && (
                <div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      marginBottom: 8,
                    }}
                  >
                    <h4 className="detail-section-title" style={{ margin: 0 }}>
                      关联报销单（{reimbRelations.length}）
                    </h4>
                    <button
                      type="button"
                      className="text-action-link"
                      style={{ border: "none", background: "transparent", padding: 0, fontSize: 12.5 }}
                      onClick={() => {
                        setSelectedTx(null);
                        navigate("/accounts", { tab: "reimbursements" });
                      }}
                    >
                      <span>查看报销单</span>
                      <ExternalLink size={12} />
                    </button>
                  </div>
                  <div className="detail-kv-list">
                    {reimbRelations.map((rel, idx) => {
                      const title = rel.claim_title || `报销单 #${idx + 1}`;
                      const allocatedMinor =
                        typeof rel.allocated_minor === "number" ? rel.allocated_minor : null;
                      const counterparty = rel.counterparty_name || null;
                      const statusLabel = rel.claim_status
                        ? (REIMBURSEMENT_STATUS_LABELS[rel.claim_status] ?? rel.claim_status)
                        : null;
                      return (
                        <div key={rel.claim_id ? `${rel.claim_id}-${idx}` : idx} className="detail-kv-row">
                          <div>
                            <div style={{ fontWeight: 500 }}>{title}</div>
                            {(counterparty || statusLabel) && (
                              <div style={{ fontSize: 12, color: "#6B7280" }}>
                                {[counterparty, statusLabel].filter(Boolean).join(" · ")}
                              </div>
                            )}
                          </div>
                          <span className="detail-kv-value num">
                            {allocatedMinor !== null ? formatMinor(allocatedMinor) : "已关联"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Installment Relation */}
              {(installmentRel || selectedTx.installment_plan_id) && (
                <div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      marginBottom: 8,
                    }}
                  >
                    <h4 className="detail-section-title" style={{ margin: 0 }}>
                      关联分期计划
                    </h4>
                    <button
                      type="button"
                      className="text-action-link"
                      style={{ border: "none", background: "transparent", padding: 0, fontSize: 12.5 }}
                      onClick={() => {
                        setSelectedTx(null);
                        navigate("/accounts", { tab: "installments" });
                      }}
                    >
                      <span>查看分期计划</span>
                      <ExternalLink size={12} />
                    </button>
                  </div>
                  <div className="detail-kv-list">
                    {installmentRel?.plan_title && (
                      <div className="detail-kv-row">
                        <span className="detail-kv-label">计划标题</span>
                        <span className="detail-kv-value">{installmentRel.plan_title}</span>
                      </div>
                    )}
                    {installmentRel?.plan_status && (
                      <div className="detail-kv-row">
                        <span className="detail-kv-label">计划状态</span>
                        <span className="detail-kv-value">
                          {INSTALLMENT_PLAN_STATUS_LABELS[installmentRel.plan_status] ??
                            installmentRel.plan_status}
                        </span>
                      </div>
                    )}
                    {installmentRel?.role && (
                      <div className="detail-kv-row">
                        <span className="detail-kv-label">关联角色</span>
                        <span className="detail-kv-value">
                          {INSTALLMENT_LEDGER_ROLE_LABELS[installmentRel.role] ??
                            installmentRel.role}
                        </span>
                      </div>
                    )}
                    {(selectedTx.installment_plan_id || installmentRel?.plan_id) && (
                      <div className="detail-kv-row">
                        <span className="detail-kv-label">计划 ID</span>
                        <span className="detail-kv-value mono-id">
                          {(selectedTx.installment_plan_id ?? installmentRel?.plan_id ?? "").slice(0, 8)}…
                        </span>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          );
        })()}
      </Drawer>

      {toast && (
        <div
          className={`toast-banner${toast.kind === "error" ? " toast-banner--error" : ""}`}
          role="status"
        >
          {toast.kind === "ok" && <CheckCircle2 size={15} />}
          <span>{toast.text}</span>
        </div>
      )}
    </div>
  );
}
