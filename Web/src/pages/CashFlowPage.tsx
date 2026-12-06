import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Filter,
  RefreshCw,
} from "lucide-react";
import type { FiscalMcpClient } from "../api/mcpClient";
import type {
  AccountItem,
  CashFlowDirection,
  CashFlowItem,
  CashFlowOutlookFacts,
} from "../api/types";
import {
  daysBetweenIsoDates,
  formatDateShort,
  formatMinor,
  formatMonthZh,
  formatRelativeDueLabel,
  shanghaiCurrentMonth,
  shanghaiToday,
} from "../lib/format";
import {
  CASH_FLOW_STATUS_LABELS,
  labelCashFlowSource,
  shiftMonth,
} from "../lib/labels";

interface CashFlowPageProps {
  client: FiscalMcpClient;
  params: URLSearchParams;
  refreshEpoch: number;
  onLoadingChange?: (loading: boolean) => void;
}

type CashFlowViewMode = "planned" | "history";
type SourceFilter = "all" | "credit_cycle" | "reimbursement" | "manual";
type FutureGroupBy = "month" | "account";

function effectiveAmountMinor(item: CashFlowItem): number {
  return item.remaining_amount_minor > 0 ? item.remaining_amount_minor : item.planned_amount_minor;
}

function classifySource(item: CashFlowItem): Exclude<SourceFilter, "all"> {
  if (item.system_kind === "credit_cycle" || item.source === "credit_cycle") return "credit_cycle";
  if (item.system_kind === "reimbursement" || item.source === "reimbursement") {
    return "reimbursement";
  }
  return "manual";
}

function summarizeFlowTotals(items: CashFlowItem[]): { inflowMinor: number; outflowMinor: number } {
  let inflowMinor = 0;
  let outflowMinor = 0;
  for (const item of items) {
    const amt = effectiveAmountMinor(item);
    if (item.direction === "inflow") inflowMinor += amt;
    else if (item.direction === "outflow") outflowMinor += amt;
  }
  return { inflowMinor, outflowMinor };
}

export function CashFlowPage({
  client,
  params,
  refreshEpoch,
  onLoadingChange,
}: CashFlowPageProps) {
  const focusOverdue = params.get("focus") === "overdue";
  const todayIso = shanghaiToday();

  const [viewMode, setViewMode] = useState<CashFlowViewMode>("planned");
  const [historyMonth, setHistoryMonth] = useState<string>(() => shanghaiCurrentMonth());

  // Core planned data
  const [facts, setFacts] = useState<CashFlowOutlookFacts | null>(null);
  const [plannedItems, setPlannedItems] = useState<CashFlowItem[]>([]);
  const [accounts, setAccounts] = useState<AccountItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  // History data
  const [historyItems, setHistoryItems] = useState<CashFlowItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  // Filters
  const [accountFilter, setAccountFilter] = useState<string>("");
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [directionFilter, setDirectionFilter] = useState<CashFlowDirection | "all">("all");

  // 4-Tier Urgency Expand States (Overdue & 30d open by default; >30d COLLAPSED by default)
  const [openOverdue, setOpenOverdue] = useState(true);
  const [openNext30, setOpenNext30] = useState(true);
  const [openFuture, setOpenFuture] = useState(false);
  const [openUndated, setOpenUndated] = useState(true);
  const [futureGroupBy, setFutureGroupBy] = useState<FutureGroupBy>("month");
  const [expandedFutureGroups, setExpandedFutureGroups] = useState<Record<string, boolean>>({});

  // Load planned cash flow + outlook + accounts
  useEffect(() => {
    let cancelled = false;
    const bypass = refreshEpoch > 0 || retryToken > 0;
    setLoading(true);
    setErrorMsg(null);
    onLoadingChange?.(true);

    Promise.all([
      client.getCashFlowOutlook(30, bypass),
      client.listCashFlowItems({}, bypass),
      client.listAccounts(false, bypass),
    ])
      .then(([factsRes, cfRes, accRes]) => {
        if (cancelled) return;
        setFacts(factsRes);
        setPlannedItems(cfRes.items ?? []);
        setAccounts(accRes.items ?? []);
      })
      .catch((err) => {
        if (cancelled) return;
        setErrorMsg(err instanceof Error ? err.message : "加载现金流预测失败。");
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
        onLoadingChange?.(false);
      });

    return () => {
      cancelled = true;
    };
  }, [client, refreshEpoch, retryToken, onLoadingChange]);

  // Load history items when history tab is active
  useEffect(() => {
    if (viewMode !== "history") return;
    let cancelled = false;
    const bypass = refreshEpoch > 0;
    setHistoryLoading(true);
    setHistoryError(null);
    client
      .listCashFlowItems({ month: historyMonth }, bypass)
      .then((res) => {
        if (cancelled) return;
        setHistoryItems(res.items ?? []);
      })
      .catch((err) => {
        if (cancelled) return;
        setHistoryError(err instanceof Error ? err.message : "加载历史现金流失败。");
      })
      .finally(() => {
        if (!cancelled) setHistoryLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [viewMode, historyMonth, client, refreshEpoch]);

  const accountNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const acc of accounts) {
      map.set(acc.id, acc.name);
    }
    return map;
  }, [accounts]);

  const hasActiveFilters =
    accountFilter !== "" || sourceFilter !== "all" || directionFilter !== "all";

  const filteredItems = useMemo(() => {
    return plannedItems.filter((item) => {
      if (accountFilter) {
        if (
          item.account_id !== accountFilter &&
          item.destination_account_id !== accountFilter
        ) {
          return false;
        }
      }
      if (sourceFilter !== "all" && classifySource(item) !== sourceFilter) {
        return false;
      }
      if (directionFilter !== "all" && item.direction !== directionFilter) {
        return false;
      }
      return true;
    });
  }, [plannedItems, accountFilter, sourceFilter, directionFilter]);

  const windowFrom = facts?.disposable.date_from ?? todayIso;
  const windowTo = facts?.disposable.date_to ?? null;

  const tiers = useMemo(() => {
    const overdue: CashFlowItem[] = [];
    const next30: CashFlowItem[] = [];
    const future: CashFlowItem[] = [];
    const undated: CashFlowItem[] = [];

    for (const item of filteredItems) {
      if (item.is_overdue) {
        overdue.push(item);
      } else if (!item.expected_date) {
        undated.push(item);
      } else if (windowTo !== null) {
        if (item.expected_date < windowFrom) {
          overdue.push(item);
        } else if (item.expected_date <= windowTo) {
          next30.push(item);
        } else {
          future.push(item);
        }
      } else {
        const delta = daysBetweenIsoDates(todayIso, item.expected_date);
        if (delta < 0) {
          overdue.push(item);
        } else if (delta <= 29) {
          next30.push(item);
        } else {
          future.push(item);
        }
      }
    }

    const byDateAsc = (a: CashFlowItem, b: CashFlowItem) =>
      (a.expected_date ?? "9999-99-99").localeCompare(b.expected_date ?? "9999-99-99");

    overdue.sort(byDateAsc);
    next30.sort(byDateAsc);
    future.sort(byDateAsc);

    return { overdue, next30, future, undated };
  }, [filteredItems, todayIso, windowFrom, windowTo]);

  // Running balance for next 30 days (pure integer fen)
  const next30WithRunningBalance = useMemo(() => {
    let running = facts?.disposable.current_cash_minor ?? 0;
    return tiers.next30.map((item) => {
      const amt = effectiveAmountMinor(item);
      if (item.direction === "inflow") running += amt;
      else if (item.direction === "outflow") running -= amt;
      return { item, runningMinor: running };
    });
  }, [tiers.next30, facts?.disposable.current_cash_minor]);

  // Grouped future items (> 30 days) by month or by account
  const futureGroups = useMemo(() => {
    const groupsMap = new Map<
      string,
      { key: string; label: string; items: CashFlowItem[]; inflowMinor: number; outflowMinor: number }
    >();

    for (const item of tiers.future) {
      let key: string;
      let label: string;
      if (futureGroupBy === "month") {
        const ym = item.expected_date ? item.expected_date.slice(0, 7) : "unknown";
        key = ym;
        label = ym !== "unknown" ? formatMonthZh(ym) : "未知月份";
      } else {
        const accId = item.account_id ?? item.destination_account_id ?? "unassigned";
        key = accId;
        label =
          accId === "unassigned"
            ? "未指定账户"
            : (accountNameMap.get(accId) ?? "其他账户");
      }

      let group = groupsMap.get(key);
      if (!group) {
        group = { key, label, items: [], inflowMinor: 0, outflowMinor: 0 };
        groupsMap.set(key, group);
      }
      group.items.push(item);
      const amt = effectiveAmountMinor(item);
      if (item.direction === "inflow") group.inflowMinor += amt;
      else if (item.direction === "outflow") group.outflowMinor += amt;
    }

    const list = Array.from(groupsMap.values());
    if (futureGroupBy === "month") {
      list.sort((a, b) => a.key.localeCompare(b.key));
    } else {
      list.sort((a, b) => b.outflowMinor - a.outflowMinor);
    }
    return list;
  }, [tiers.future, futureGroupBy, accountNameMap]);

  const formatAccountLabel = (item: CashFlowItem): string => {
    const src = item.account_id ? accountNameMap.get(item.account_id) : null;
    const dst = item.destination_account_id
      ? accountNameMap.get(item.destination_account_id)
      : null;
    if (item.direction === "transfer" && src && dst) {
      return `${src} → ${dst}`;
    }
    return src ?? dst ?? "—";
  };

  if (loading && !facts) {
    return (
      <div className="page-stack" aria-busy="true">
        <div className="card" style={{ height: 148, padding: 20 }}>
          <div className="skeleton" style={{ height: 18, width: 220, marginBottom: 14 }} />
          <div className="skeleton" style={{ height: 74, width: "100%" }} />
        </div>
        <div className="card" style={{ height: 280, padding: 20 }}>
          <div className="skeleton" style={{ height: 18, width: 160, marginBottom: 14 }} />
          <div className="skeleton" style={{ height: 200, width: "100%" }} />
        </div>
      </div>
    );
  }

  if (errorMsg && !facts) {
    return (
      <div className="error-panel" role="alert">
        <div className="error-panel-content">
          <AlertCircle size={20} className="error-panel-icon" />
          <div>
            <h2 className="error-panel-title">无法加载现金流预测</h2>
            <p className="error-panel-msg">{errorMsg}</p>
          </div>
        </div>
        <button type="button" className="primary-btn" onClick={() => setRetryToken((t) => t + 1)}>
          <RefreshCw size={14} />
          <span>重新加载</span>
        </button>
      </div>
    );
  }

  const overdueTotals = summarizeFlowTotals(tiers.overdue);
  const next30Totals = summarizeFlowTotals(tiers.next30);
  const futureTotals = summarizeFlowTotals(tiers.future);
  const undatedTotals = summarizeFlowTotals(tiers.undated);

  return (
    <div className="page-stack">
      {/* Top Mode Switcher */}
      <div className="toolbar-card">
        <div className="segmented" role="tablist" aria-label="现金流视图">
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "planned"}
            className={`segmented-btn${viewMode === "planned" ? " segmented-btn--active" : ""}`}
            onClick={() => setViewMode("planned")}
          >
            待入账预测
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "history"}
            className={`segmented-btn${viewMode === "history" ? " segmented-btn--active" : ""}`}
            onClick={() => setViewMode("history")}
          >
            已入账 / 已取消历史
          </button>
        </div>

        {viewMode === "planned" ? (
          <div className="toolbar-group">
            <Filter size={14} color="#6B7280" />
            <select
              className="toolbar-select"
              aria-label="按账户筛选"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
            >
              <option value="">全部账户</option>
              {accounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {acc.name}
                </option>
              ))}
            </select>

            <select
              className="toolbar-select"
              aria-label="按来源筛选"
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value as SourceFilter)}
            >
              <option value="all">全部来源</option>
              <option value="credit_cycle">信用卡账期</option>
              <option value="reimbursement">报销回款</option>
              <option value="manual">手工 / Agent 计划</option>
            </select>

            <select
              className="toolbar-select"
              aria-label="按方向筛选"
              value={directionFilter}
              onChange={(e) =>
                setDirectionFilter(e.target.value as CashFlowDirection | "all")
              }
            >
              <option value="all">全部方向</option>
              <option value="outflow">仅看流出</option>
              <option value="inflow">仅看流入</option>
              <option value="transfer">仅看转账</option>
            </select>

            {hasActiveFilters && (
              <button
                type="button"
                className="ghost-btn"
                onClick={() => {
                  setAccountFilter("");
                  setSourceFilter("all");
                  setDirectionFilter("all");
                }}
              >
                重置
              </button>
            )}
          </div>
        ) : (
          <div className="toolbar-group" style={{ gap: 6 }}>
            <button
              type="button"
              className="icon-btn"
              title="上一月"
              onClick={() => setHistoryMonth((m) => shiftMonth(m, -1))}
            >
              <ChevronLeft size={16} />
            </button>
            <input
              type="month"
              className="toolbar-input num"
              aria-label="历史月份"
              value={historyMonth}
              onChange={(e) => {
                if (/^\d{4}-(0[1-9]|1[0-2])$/.test(e.target.value)) {
                  setHistoryMonth(e.target.value);
                }
              }}
            />
            <button
              type="button"
              className="icon-btn"
              title="下一月"
              onClick={() => setHistoryMonth((m) => shiftMonth(m, 1))}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        )}
      </div>

      {/* VIEW 1: Planned Forecast */}
      {viewMode === "planned" && facts && (
        <>
          {/* 30-Day Balance Formula Card */}
          <section className="formula-card" aria-label="未来 30 天余额推演公式">
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <CalendarClock size={16} color="#16654A" />
                <span style={{ fontSize: 15, fontWeight: 600 }}>未来 30 天可用余额推演</span>
                <span style={{ fontSize: 12, color: "#6B7280" }} className="num">
                  {facts.disposable.date_from} 至 {facts.disposable.date_to}
                </span>
              </div>
              <span className="badge badge--neutral num">
                共 {filteredItems.length} 笔活跃计划
              </span>
            </div>

            <div className="formula-grid">
              <div className="formula-term">
                <div className="formula-term-label">当前可用现金</div>
                <div className="formula-term-value num">
                  {formatMinor(facts.disposable.current_cash_minor)}
                </div>
              </div>

              <div className="formula-op">+</div>

              <div className="formula-term">
                <div className="formula-term-label">30 天预计流入</div>
                <div className="formula-term-value num" style={{ color: "#157347" }}>
                  {formatMinor(facts.disposable.expected_inflow_minor)}
                </div>
              </div>

              <div className="formula-op">−</div>

              <div className="formula-term">
                <div className="formula-term-label">30 天预计流出</div>
                <div className="formula-term-value num">
                  {formatMinor(facts.disposable.expected_outflow_minor)}
                </div>
              </div>

              <div className="formula-op">=</div>

              <div
                className={`formula-term ${
                  facts.disposable.projected_balance_minor < 0
                    ? "formula-term--danger"
                    : "formula-term--result"
                }`}
              >
                <div className="formula-term-label">未来 30 天预计余额</div>
                <div
                  className="formula-term-value num"
                  style={{
                    color:
                      facts.disposable.projected_balance_minor < 0 ? "#C23B2B" : "#16654A",
                  }}
                >
                  {formatMinor(facts.disposable.projected_balance_minor)}
                </div>
              </div>
            </div>

            {(facts.disposable.overdue_outflow_minor > 0 ||
              facts.disposable.undated_inflow_minor > 0 ||
              facts.disposable.unscheduled_credit_debt_minor > 0) && (
              <div className="formula-alerts">
                {facts.disposable.overdue_outflow_minor > 0 && (
                  <span className="badge badge--danger num">
                    <AlertTriangle size={12} />
                    未结逾期流出 {formatMinor(facts.disposable.overdue_outflow_minor)}（不计入 30 天内，需优先处理）
                  </span>
                )}
                {facts.disposable.undated_inflow_minor > 0 && (
                  <span className="badge badge--warn num">
                    <Clock size={12} />
                    未定日期预计流入 {formatMinor(facts.disposable.undated_inflow_minor)}
                  </span>
                )}
                {facts.disposable.unscheduled_credit_debt_minor > 0 && (
                  <span className="badge badge--warn num">
                    无固定排期信用欠款 {formatMinor(facts.disposable.unscheduled_credit_debt_minor)}
                  </span>
                )}
              </div>
            )}
          </section>

          {/* TIER 1: Overdue (Red Highlight, Expanded by Default) */}
          {(tiers.overdue.length > 0 || focusOverdue) && (
            <section className="urgency-card urgency-card--overdue" aria-label="已逾期现金流">
              <button
                type="button"
                className="urgency-header"
                onClick={() => setOpenOverdue((v) => !v)}
              >
                <div className="urgency-header-left">
                  <AlertTriangle size={17} color="#C23B2B" />
                  <div className="card-title-group">
                    <span className="card-title" style={{ color: "#C23B2B" }}>
                      已逾期项目
                    </span>
                    <span className="card-subtitle">已过预计日期尚未结算的账单或计划</span>
                  </div>
                </div>
                <div className="urgency-header-right">
                  <span className="badge badge--danger num">
                    {tiers.overdue.length} 笔
                    {overdueTotals.outflowMinor > 0
                      ? ` · 流出 ${formatMinor(overdueTotals.outflowMinor)}`
                      : ""}
                    {overdueTotals.inflowMinor > 0
                      ? ` · 流入 ${formatMinor(overdueTotals.inflowMinor)}`
                      : ""}
                  </span>
                  {openOverdue ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                </div>
              </button>

              {openOverdue && (
                tiers.overdue.length === 0 ? (
                  <div className="empty-state" style={{ minHeight: 110 }}>
                    <div className="empty-state-title">当前无已逾期项目</div>
                  </div>
                ) : (
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>预计日期</th>
                          <th>逾期状态</th>
                          <th>项目标题</th>
                          <th>来源</th>
                          <th>账户</th>
                          <th className="col-right">待结金额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tiers.overdue.map((item) => {
                          const amt = effectiveAmountMinor(item);
                          return (
                            <tr key={item.id}>
                              <td className="col-nowrap num" style={{ color: "#C23B2B", fontWeight: 500 }}>
                                {item.expected_date ?? "—"}
                              </td>
                              <td className="col-nowrap">
                                <span className="badge badge--danger">
                                  {formatRelativeDueLabel(item.expected_date, todayIso)}
                                </span>
                              </td>
                              <td>
                                <div className="cell-primary">{item.title}</div>
                                {item.note && <div className="cell-sub">{item.note}</div>}
                              </td>
                              <td className="col-nowrap">
                                <span className="badge badge--neutral">
                                  {labelCashFlowSource(item.source, item.system_kind)}
                                </span>
                              </td>
                              <td className="col-nowrap">{formatAccountLabel(item)}</td>
                              <td
                                className={`col-right num ${
                                  item.direction === "inflow" ? "amount-income" : "amount-danger"
                                }`}
                              >
                                {item.direction === "inflow" ? "+" : "−"}
                                {formatMinor(amt)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )
              )}
            </section>
          )}

          {/* TIER 2: Next 30 Days (Expanded by Default + Running Balance) */}
          <section className="urgency-card" aria-label="未来 30 天现金流">
            <button
              type="button"
              className="urgency-header"
              onClick={() => setOpenNext30((v) => !v)}
            >
              <div className="urgency-header-left">
                <div className="card-title-group">
                  <span className="card-title">未来 30 天</span>
                  <span className="card-subtitle">
                    {facts.disposable.date_from} 至 {facts.disposable.date_to} · 按日期顺序推演每日累计预计余额（起始现金{" "}
                    {formatMinor(facts.disposable.current_cash_minor)}）
                  </span>
                </div>
              </div>
              <div className="urgency-header-right">
                <span className="badge badge--neutral num">
                  {tiers.next30.length} 笔
                  {next30Totals.inflowMinor > 0
                    ? ` · +${formatMinor(next30Totals.inflowMinor, { currency: false })}`
                    : ""}
                  {next30Totals.outflowMinor > 0
                    ? ` · −${formatMinor(next30Totals.outflowMinor, { currency: false })}`
                    : ""}
                </span>
                {openNext30 ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
              </div>
            </button>

            {openNext30 && (
              next30WithRunningBalance.length === 0 ? (
                <div className="empty-state" style={{ minHeight: 130 }}>
                  <div className="empty-state-icon">
                    <CheckCircle2 size={18} />
                  </div>
                  <div className="empty-state-title">未来 30 天暂无待入账计划</div>
                </div>
              ) : (
                <div className="table-scroll" style={{ borderTop: "1px solid #EEF1EE" }}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>预计日期</th>
                        <th>项目标题</th>
                        <th>来源</th>
                        <th>账户</th>
                        <th>状态</th>
                        <th className="col-right">金额</th>
                        <th className="col-right">
                          {hasActiveFilters ? "筛选累计余额" : "累计预计余额"}
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {next30WithRunningBalance.map(({ item, runningMinor }) => {
                        const amt = effectiveAmountMinor(item);
                        const days = item.expected_date
                          ? daysBetweenIsoDates(todayIso, item.expected_date)
                          : 0;
                        return (
                          <tr key={item.id}>
                            <td className="col-nowrap num">
                              <span style={{ fontWeight: 500 }}>{item.expected_date}</span>
                              <span
                                className={`badge ${days <= 7 ? "badge--warn" : "badge--neutral"}`}
                                style={{ marginLeft: 8 }}
                              >
                                {formatRelativeDueLabel(item.expected_date, todayIso)}
                              </span>
                            </td>
                            <td>
                              <div className="cell-primary">{item.title}</div>
                              {item.note && <div className="cell-sub">{item.note}</div>}
                            </td>
                            <td className="col-nowrap">
                              <span className="badge badge--neutral">
                                {labelCashFlowSource(item.source, item.system_kind)}
                              </span>
                            </td>
                            <td className="col-nowrap">{formatAccountLabel(item)}</td>
                            <td className="col-nowrap">
                              <span
                                className={`badge ${
                                  item.status === "confirmed" ? "badge--brand" : "badge--neutral"
                                }`}
                              >
                                {CASH_FLOW_STATUS_LABELS[item.status] ?? item.status}
                              </span>
                            </td>
                            <td
                              className={`col-right num ${
                                item.direction === "inflow"
                                  ? "amount-income"
                                  : item.direction === "outflow"
                                    ? "amount-expense"
                                    : "amount-muted"
                              }`}
                            >
                              {item.direction === "inflow"
                                ? "+"
                                : item.direction === "outflow"
                                  ? "−"
                                  : ""}
                              {formatMinor(amt)}
                            </td>
                            <td
                              className={`col-right num ${
                                runningMinor < 0 ? "amount-danger" : "amount-muted"
                              }`}
                            >
                              {formatMinor(runningMinor)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )
            )}
          </section>

          {/* TIER 3: > 30 Days Future (COLLAPSED by Default + Month/Account Grouping) */}
          <section className="urgency-card" aria-label="30 天以后远期现金流">
            <button
              type="button"
              className="urgency-header"
              onClick={() => setOpenFuture((v) => !v)}
            >
              <div className="urgency-header-left">
                <div className="card-title-group">
                  <span className="card-title">30 天以后远期计划</span>
                  <span className="card-subtitle">
                    默认折叠收纳长期分期 / 车贷 / 远期周期计划，展开后可按月或按账户分组查看
                  </span>
                </div>
              </div>
              <div className="urgency-header-right">
                <span className="badge badge--neutral num">
                  共 {tiers.future.length} 笔
                  {futureTotals.outflowMinor > 0
                    ? ` · 流出 ${formatMinor(futureTotals.outflowMinor)}`
                    : ""}
                  {futureTotals.inflowMinor > 0
                    ? ` · 流入 ${formatMinor(futureTotals.inflowMinor)}`
                    : ""}
                </span>
                {openFuture ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
              </div>
            </button>

            {openFuture && (
              <div style={{ borderTop: "1px solid #EEF1EE" }}>
                {tiers.future.length === 0 ? (
                  <div className="empty-state" style={{ minHeight: 110 }}>
                    <div className="empty-state-title">暂无 30 天以后的远期计划</div>
                  </div>
                ) : (
                  <>
                    <div
                      style={{
                        padding: "10px 20px",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        background: "#FAFBF9",
                      }}
                    >
                      <span style={{ fontSize: 12.5, color: "#6B7280" }}>
                        共 {futureGroups.length} 个分组，点击分组行展开逐笔明细
                      </span>
                      <div className="segmented" role="tablist" aria-label="远期分组维度">
                        <button
                          type="button"
                          role="tab"
                          aria-selected={futureGroupBy === "month"}
                          className={`segmented-btn${
                            futureGroupBy === "month" ? " segmented-btn--active" : ""
                          }`}
                          onClick={() => {
                            setFutureGroupBy("month");
                            setExpandedFutureGroups({});
                          }}
                        >
                          按月汇总
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={futureGroupBy === "account"}
                          className={`segmented-btn${
                            futureGroupBy === "account" ? " segmented-btn--active" : ""
                          }`}
                          onClick={() => {
                            setFutureGroupBy("account");
                            setExpandedFutureGroups({});
                          }}
                        >
                          按账户汇总
                        </button>
                      </div>
                    </div>

                    {futureGroups.map((group) => {
                      const isGroupOpen = Boolean(expandedFutureGroups[group.key]);
                      return (
                        <div key={group.key}>
                          <button
                            type="button"
                            className="future-group-row"
                            onClick={() =>
                              setExpandedFutureGroups((prev) => ({
                                ...prev,
                                [group.key]: !prev[group.key],
                              }))
                            }
                          >
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                              {isGroupOpen ? (
                                <ChevronDown size={15} color="#6B7280" />
                              ) : (
                                <ChevronRight size={15} color="#6B7280" />
                              )}
                              <span style={{ fontWeight: 600 }}>{group.label}</span>
                              <span className="badge badge--neutral num">
                                {group.items.length} 笔
                              </span>
                            </div>
                            <div
                              className="num"
                              style={{ display: "flex", alignItems: "center", gap: 14, fontSize: 13 }}
                            >
                              {group.inflowMinor > 0 && (
                                <span style={{ color: "#157347", fontWeight: 600 }}>
                                  +{formatMinor(group.inflowMinor)}
                                </span>
                              )}
                              {group.outflowMinor > 0 && (
                                <span style={{ color: "#1F2937", fontWeight: 600 }}>
                                  −{formatMinor(group.outflowMinor)}
                                </span>
                              )}
                            </div>
                          </button>

                          {isGroupOpen && (
                            <div className="table-scroll">
                              <table className="data-table">
                                <thead>
                                  <tr>
                                    <th>预计日期</th>
                                    <th>项目标题</th>
                                    <th>来源</th>
                                    <th>账户</th>
                                    <th className="col-right">金额</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {group.items.map((item) => {
                                    const amt = effectiveAmountMinor(item);
                                    return (
                                      <tr key={item.id}>
                                        <td className="col-nowrap num" style={{ color: "#6B7280" }}>
                                          {item.expected_date}
                                        </td>
                                        <td>
                                          <div className="cell-primary">{item.title}</div>
                                          {item.note && <div className="cell-sub">{item.note}</div>}
                                        </td>
                                        <td className="col-nowrap">
                                          <span className="badge badge--neutral">
                                            {labelCashFlowSource(item.source, item.system_kind)}
                                          </span>
                                        </td>
                                        <td className="col-nowrap">{formatAccountLabel(item)}</td>
                                        <td
                                          className={`col-right num ${
                                            item.direction === "inflow"
                                              ? "amount-income"
                                              : "amount-expense"
                                          }`}
                                        >
                                          {item.direction === "inflow"
                                            ? "+"
                                            : item.direction === "outflow"
                                              ? "−"
                                              : ""}
                                          {formatMinor(amt)}
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </>
                )}
              </div>
            )}
          </section>

          {/* TIER 4: Undated Items */}
          <section className="urgency-card" aria-label="未定日期现金流">
            <button
              type="button"
              className="urgency-header"
              onClick={() => setOpenUndated((v) => !v)}
            >
              <div className="urgency-header-left">
                <div className="card-title-group">
                  <span className="card-title">未定日期</span>
                  <span className="card-subtitle">尚未明确预计到账/支付日期的项目（如待回报销）</span>
                </div>
              </div>
              <div className="urgency-header-right">
                <span className="badge badge--neutral num">
                  {tiers.undated.length} 笔
                  {undatedTotals.inflowMinor > 0
                    ? ` · +${formatMinor(undatedTotals.inflowMinor, { currency: false })}`
                    : ""}
                  {undatedTotals.outflowMinor > 0
                    ? ` · −${formatMinor(undatedTotals.outflowMinor, { currency: false })}`
                    : ""}
                </span>
                {openUndated ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
              </div>
            </button>

            {openUndated && (
              tiers.undated.length === 0 ? (
                <div style={{ padding: "14px 20px", fontSize: 13, color: "#6B7280", borderTop: "1px solid #EEF1EE" }}>
                  暂无未定日期项目
                </div>
              ) : (
                <div className="table-scroll" style={{ borderTop: "1px solid #EEF1EE" }}>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>项目标题</th>
                        <th>来源</th>
                        <th>账户</th>
                        <th>状态</th>
                        <th className="col-right">待结金额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tiers.undated.map((item) => {
                        const amt = effectiveAmountMinor(item);
                        return (
                          <tr key={item.id}>
                            <td>
                              <div className="cell-primary">{item.title}</div>
                              {item.note && <div className="cell-sub">{item.note}</div>}
                            </td>
                            <td className="col-nowrap">
                              <span className="badge badge--neutral">
                                {labelCashFlowSource(item.source, item.system_kind)}
                              </span>
                            </td>
                            <td className="col-nowrap">{formatAccountLabel(item)}</td>
                            <td className="col-nowrap">
                              <span className="badge badge--warn">
                                {CASH_FLOW_STATUS_LABELS[item.status] ?? item.status}
                              </span>
                            </td>
                            <td
                              className={`col-right num ${
                                item.direction === "inflow" ? "amount-income" : "amount-expense"
                              }`}
                            >
                              {item.direction === "inflow" ? "+" : "−"}
                              {formatMinor(amt)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )
            )}
          </section>
        </>
      )}

      {/* VIEW 2: Settled / Cancelled History */}
      {viewMode === "history" && (
        <section className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h2 className="card-title">{formatMonthZh(historyMonth)} 现金流历史</h2>
              <span className="card-subtitle">已入账结算或已取消的现金流计划记录</span>
            </div>
            <span className="badge badge--neutral num">{historyItems.length} 笔</span>
          </div>

          {historyLoading ? (
            <div className="card-body">
              <div className="skeleton" style={{ height: 180, width: "100%" }} />
            </div>
          ) : historyError ? (
            <div className="card-body">
              <div className="login-alert login-alert--error" style={{ marginBottom: 0 }}>
                <AlertCircle size={16} />
                <span>{historyError}</span>
              </div>
            </div>
          ) : historyItems.length === 0 ? (
            <div className="empty-state" style={{ minHeight: 200 }}>
              <div className="empty-state-title">{formatMonthZh(historyMonth)} 暂无已入账或已取消记录</div>
            </div>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>实际 / 预计日</th>
                    <th>项目标题</th>
                    <th>来源</th>
                    <th>账户</th>
                    <th className="col-right">计划金额</th>
                    <th className="col-right">实际金额</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {historyItems.map((item) => (
                    <tr key={item.id}>
                      <td className="col-nowrap num" style={{ color: "#6B7280" }}>
                        {formatDateShort(item.actual_date ?? item.expected_date)}
                      </td>
                      <td>
                        <div className="cell-primary">{item.title}</div>
                        {item.note && <div className="cell-sub">{item.note}</div>}
                      </td>
                      <td className="col-nowrap">
                        <span className="badge badge--neutral">
                          {labelCashFlowSource(item.source, item.system_kind)}
                        </span>
                      </td>
                      <td className="col-nowrap">{formatAccountLabel(item)}</td>
                      <td className="col-right num" style={{ color: "#6B7280" }}>
                        {formatMinor(item.planned_amount_minor)}
                      </td>
                      <td
                        className={`col-right num ${
                          item.direction === "inflow" ? "amount-income" : "amount-expense"
                        }`}
                      >
                        {item.actual_amount_minor !== null
                          ? formatMinor(item.actual_amount_minor)
                          : "—"}
                      </td>
                      <td className="col-nowrap">
                        <span
                          className={`badge ${
                            item.status === "completed" ? "badge--income" : "badge--neutral"
                          }`}
                        >
                          {CASH_FLOW_STATUS_LABELS[item.status] ?? item.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
