import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ChevronRight,
  CreditCard,
  Landmark,
  Receipt,
  RefreshCw,
  TrendingDown,
  TrendingUp,
  Wallet,
} from "lucide-react";
import type { FiscalMcpClient } from "../api/mcpClient";
import type {
  AccountItem,
  CashFlowActiveResponse,
  CashFlowItem,
  CashFlowOutlookFacts,
  CategoryItem,
  MonthlyTrendResponse,
  PeriodReportV2,
  SpendingBasis,
} from "../api/types";
const MonthlyTrendChart = lazy(() =>
  import("../components/MonthlyTrendChart").then((m) => ({ default: m.MonthlyTrendChart })),
);
import {
  daysBetweenIsoDates,
  daysElapsedInPeriod,
  formatDateShort,
  formatMinor,
  formatMonthZh,
  formatRatePercent,
  formatRelativeDueLabel,
  formatSharePercent,
  safeCategoryColor,
  shanghaiCurrentMonth,
  shanghaiToday,
} from "../lib/format";
import { buildHashHref, navigate } from "../router";

interface OverviewPageProps {
  client: FiscalMcpClient;
  refreshEpoch: number;
  onLoadingChange?: (loading: boolean) => void;
}

interface OverviewBundle {
  facts: CashFlowOutlookFacts;
  monthlyReport: PeriodReportV2;
  trend: MonthlyTrendResponse;
  cashFlow: CashFlowActiveResponse;
  accounts: AccountItem[];
  categories: CategoryItem[];
}

interface AttentionEntry {
  id: string;
  severity: "danger" | "warn" | "neutral";
  tag: string;
  title: string;
  meta: string;
  amountText: string;
  amountTone?: "danger" | "income" | "default";
  onClick: () => void;
}

function OverviewSkeleton() {
  return (
    <div className="overview-stack" aria-busy="true" aria-label="正在加载总览数据">
      <div className="kpi-grid-4">
        {Array.from({ length: 4 }, (_, idx) => (
          <div key={`sk-1-${idx}`} className="kpi-card">
            <div className="skeleton" style={{ height: 14, width: "42%" }} />
            <div className="skeleton" style={{ height: 30, width: "68%" }} />
            <div className="skeleton" style={{ height: 14, width: "55%" }} />
          </div>
        ))}
      </div>
      <div className="kpi-grid-4">
        {Array.from({ length: 4 }, (_, idx) => (
          <div key={`sk-2-${idx}`} className="kpi-card">
            <div className="skeleton" style={{ height: 14, width: "44%" }} />
            <div className="skeleton" style={{ height: 30, width: "66%" }} />
            <div className="skeleton" style={{ height: 14, width: "70%" }} />
          </div>
        ))}
      </div>
      <div className="overview-split-3">
        <div className="card" style={{ height: 368, padding: 20 }}>
          <div className="skeleton" style={{ height: 18, width: 180, marginBottom: 20 }} />
          <div className="skeleton" style={{ height: 280, width: "100%" }} />
        </div>
        <div className="card" style={{ height: 368, padding: 20 }}>
          <div className="skeleton" style={{ height: 18, width: 130, marginBottom: 18 }} />
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {Array.from({ length: 5 }, (_, idx) => (
              <div key={`sk-att-${idx}`} className="skeleton" style={{ height: 50, width: "100%" }} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function OverviewPage({ client, refreshEpoch, onLoadingChange }: OverviewPageProps) {
  const [basis, setBasis] = useState<SpendingBasis>("net");
  const [data, setData] = useState<OverviewBundle | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  const todayIso = shanghaiToday();
  const currentMonth = shanghaiCurrentMonth();

  useEffect(() => {
    let cancelled = false;
    const bypass = refreshEpoch > 0 || retryToken > 0;

    setLoading(true);
    setErrorMsg(null);
    onLoadingChange?.(true);

    Promise.all([
      client.getCashFlowOutlook(30, bypass),
      client.getMonthlyReport(currentMonth, bypass),
      client.getMonthlyTrend(12, currentMonth, bypass),
      client.listCashFlowItems({}, bypass),
      client.listAccounts(false, bypass),
      client.listCategories({ include_archived: true }, bypass),
    ])
      .then(([facts, monthlyReport, trend, cashFlow, accountsRes, categoriesRes]) => {
        if (cancelled) return;
        setData({
          facts,
          monthlyReport,
          trend,
          cashFlow,
          accounts: accountsRes.items ?? [],
          categories: categoriesRes.items ?? [],
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setErrorMsg(err instanceof Error ? err.message : "加载总览数据失败，请重试。");
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
        onLoadingChange?.(false);
      });

    return () => {
      cancelled = true;
    };
  }, [client, currentMonth, refreshEpoch, retryToken, onLoadingChange]);

  const categoryColorMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const cat of data?.categories ?? []) {
      map.set(cat.id, safeCategoryColor(cat.color_hex));
    }
    return map;
  }, [data?.categories]);

  const { cashAccounts, creditAccounts, overdueDebtMinor, totalCreditLimitMinor } =
    useMemo(() => {
      const accounts = data?.accounts ?? [];
      const cash = accounts
        .filter((a) => a.kind === "cash" || a.kind === "debit")
        .sort((a, b) => b.current_balance_minor - a.current_balance_minor);
      const credit = accounts
        .filter((a) => a.kind === "credit")
        .sort((a, b) => b.current_balance_minor - a.current_balance_minor);

      let overdueMinor = 0;
      let limitSum = 0;
      for (const acc of credit) {
        if (typeof acc.credit_limit_minor === "number" && acc.credit_limit_minor > 0) {
          limitSum += acc.credit_limit_minor;
        }
        for (const cycle of acc.open_cycles ?? []) {
          if (cycle.is_overdue && cycle.remaining_minor > 0) {
            overdueMinor += cycle.remaining_minor;
          }
        }
      }
      return {
        cashAccounts: cash,
        creditAccounts: credit,
        overdueDebtMinor: overdueMinor,
        totalCreditLimitMinor: limitSum,
      };
    }, [data?.accounts]);

  const attentionEntries = useMemo<AttentionEntry[]>(() => {
    if (!data) return [];
    const entries: AttentionEntry[] = [];
    const items = data.cashFlow.items ?? [];

    const amountForCashFlow = (item: CashFlowItem): number =>
      item.remaining_amount_minor > 0 ? item.remaining_amount_minor : item.planned_amount_minor;

    // 1. Overdue items (highest priority, danger red)
    const overdueItems = items
      .filter((item) => item.is_overdue)
      .sort((a, b) => (a.expected_date ?? "").localeCompare(b.expected_date ?? ""));

    for (const item of overdueItems) {
      const amt = amountForCashFlow(item);
      entries.push({
        id: `overdue-${item.id}`,
        severity: "danger",
        tag: "已逾期",
        title: item.title,
        meta: `${formatDateShort(item.expected_date)} · ${formatRelativeDueLabel(item.expected_date, todayIso)}`,
        amountText: formatMinor(amt),
        amountTone: "danger",
        onClick: () => navigate("/cash-flow", { focus: "overdue" }),
      });
    }

    // 2. Upcoming credit card repayments within backend disposable window (date_from..date_to, inclusive)
    const windowFrom = data.facts.disposable.date_from;
    const windowTo = data.facts.disposable.date_to;
    const upcomingCredit = items
      .filter((item) => {
        if (item.is_overdue) return false;
        const isCredit =
          item.system_kind === "credit_cycle" || item.source === "credit_cycle";
        if (!isCredit || !item.expected_date) return false;
        return item.expected_date >= windowFrom && item.expected_date <= windowTo;
      })
      .sort((a, b) => (a.expected_date ?? "").localeCompare(b.expected_date ?? ""));

    for (const item of upcomingCredit) {
      const delta = daysBetweenIsoDates(windowFrom, item.expected_date ?? windowFrom);
      const amt = amountForCashFlow(item);
      entries.push({
        id: `credit-${item.id}`,
        severity: delta <= 14 ? "warn" : "neutral",
        tag: delta <= 14 ? "14天内应还" : "30天内应还",
        title: item.title,
        meta: `${formatDateShort(item.expected_date)} · ${formatRelativeDueLabel(item.expected_date, todayIso)}`,
        amountText: formatMinor(amt),
        amountTone: "default",
        onClick: () => navigate("/cash-flow"),
      });
    }

    // 3. Pending reimbursements
    const pendingReimbursements = items
      .filter((item) => !item.is_overdue && item.system_kind === "reimbursement")
      .sort((a, b) => (a.expected_date ?? "9999-99-99").localeCompare(b.expected_date ?? "9999-99-99"));

    if (pendingReimbursements.length > 0) {
      for (const item of pendingReimbursements.slice(0, 4)) {
        const amt = amountForCashFlow(item);
        entries.push({
          id: `reimb-${item.id}`,
          severity: "warn",
          tag: "待回报销",
          title: item.title,
          meta: item.expected_date
            ? `预计 ${formatDateShort(item.expected_date)} · ${formatRelativeDueLabel(item.expected_date, todayIso)}`
            : "未设定预计回款日",
          amountText: `+${formatMinor(amt)}`,
          amountTone: "income",
          onClick: () => navigate("/accounts", { tab: "reimbursements" }),
        });
      }
      if (pendingReimbursements.length > 4) {
        entries.push({
          id: "reimb-more",
          severity: "neutral",
          tag: "报销汇总",
          title: `另有 ${pendingReimbursements.length - 4} 笔待回报销`,
          meta: `合计待回 ${formatMinor(data.facts.reimbursements.outstanding_minor)}`,
          amountText: "查看全部",
          onClick: () => navigate("/accounts", { tab: "reimbursements" }),
        });
      }
    } else if (data.facts.reimbursements.outstanding_minor > 0) {
      entries.push({
        id: "reimb-summary",
        severity: "warn",
        tag: "待回报销",
        title: "待回款报销单",
        meta: "前往账户与负债查看回款进度",
        amountText: `+${formatMinor(data.facts.reimbursements.outstanding_minor)}`,
        amountTone: "income",
        onClick: () => navigate("/accounts", { tab: "reimbursements" }),
      });
    }

    // 4. Uncategorized transactions completeness reminder
    const uncategorizedCount = data.facts.completeness.uncategorized_transaction_count;
    if (uncategorizedCount > 0) {
      const uncatAmt = data.facts.completeness.uncategorized_transaction_amount_minor;
      entries.push({
        id: "uncategorized-reminder",
        severity: "warn",
        tag: "待分类",
        title: `${uncategorizedCount} 笔未分类交易待整理`,
        meta: "点击前往流水筛选核查",
        amountText: uncatAmt > 0 ? formatMinor(uncatAmt) : `${uncategorizedCount} 笔`,
        onClick: () => navigate("/ledger", { classification: "uncategorized" }),
      });
    }

    return entries;
  }, [data, todayIso]);

  const topCategories = useMemo(() => {
    if (!data) {
      return { rows: [], totalMinor: 0, positiveTotalMinor: 0, negativeAbsTotalMinor: 0 };
    }
    const rows = data.monthlyReport.categories
      .map((cat) => {
        const amountMinor =
          basis === "net" ? cat.net_consumption_minor : cat.personal_realized_minor;
        const color = cat.category_id
          ? (categoryColorMap.get(cat.category_id) ?? "#64748B")
          : "#94A3B8";
        return {
          categoryId: cat.category_id,
          name: cat.category_name || "未分类",
          count: cat.transaction_count,
          amountMinor,
          color,
        };
      })
      .filter((row) => row.amountMinor !== 0)
      .sort((a, b) => b.amountMinor - a.amountMinor);

    const totalMinor = rows.reduce((acc, row) => acc + row.amountMinor, 0);
    const positiveTotalMinor = rows.reduce(
      (acc, row) => (row.amountMinor > 0 ? acc + row.amountMinor : acc),
      0,
    );
    const negativeAbsTotalMinor = rows.reduce(
      (acc, row) => (row.amountMinor < 0 ? acc + Math.abs(row.amountMinor) : acc),
      0,
    );
    return { rows: rows.slice(0, 8), totalMinor, positiveTotalMinor, negativeAbsTotalMinor };
  }, [data, basis, categoryColorMap]);

  if (loading && !data) {
    return <OverviewSkeleton />;
  }

  if (errorMsg && !data) {
    return (
      <div className="error-panel" role="alert">
        <div className="error-panel-content">
          <AlertCircle size={20} className="error-panel-icon" />
          <div>
            <h2 className="error-panel-title">无法加载总览数据</h2>
            <p className="error-panel-msg">{errorMsg}</p>
          </div>
        </div>
        <button
          type="button"
          className="primary-btn"
          onClick={() => setRetryToken((t) => t + 1)}
        >
          <RefreshCw size={14} />
          <span>重新加载</span>
        </button>
      </div>
    );
  }

  if (!data) return null;

  const { facts, monthlyReport, trend } = data;
  const summary = monthlyReport.summary;

  // Block 1 calculations (pure integer fen)
  const cashTotalMinor = facts.cash.current_balance_minor;
  const creditDebtMinor = facts.credit.current_debt_minor;
  const netWorthMinor = cashTotalMinor - creditDebtMinor;
  const reimbursementOutstandingMinor = facts.reimbursements.outstanding_minor;
  const activeReimbursementCount = (data.cashFlow.items ?? []).filter(
    (item) => item.system_kind === "reimbursement",
  ).length;
  // Credit debt card ONLY reflects overdue cycles on credit accounts themselves
  // (non-credit manual cash-flow overdues are surfaced in the Attention List).
  const hasOverdueCredit = overdueDebtMinor > 0;

  // Block 2 calculations (pure integer fen)
  const elapsedDays = daysElapsedInPeriod(currentMonth, todayIso);
  const selectedSpendMinor =
    basis === "net" ? summary.net_consumption_minor : summary.personal_realized_minor;
  const alternateSpendMinor =
    basis === "net" ? summary.personal_realized_minor : summary.net_consumption_minor;
  const dailyAvgSpendMinor = Math.round(selectedSpendMinor / Math.max(1, elapsedDays));
  const netSavingsMinor =
    basis === "net"
      ? summary.net_income_expense_minor
      : summary.income_minor - summary.personal_realized_minor;
  const projectedBalanceMinor = facts.disposable.projected_balance_minor;

  const overdueAttentionCount = attentionEntries.filter((e) => e.severity === "danger").length;

  return (
    <div className="overview-stack">
      {errorMsg && (
        <div className="login-alert login-alert--error" style={{ marginBottom: 0 }}>
          <AlertCircle size={16} style={{ marginTop: 2, flexShrink: 0 }} />
          <span>刷新时发生错误：{errorMsg}（当前展示上次缓存数据）</span>
        </div>
      )}

      {/* Block 1: Balance Sheet KPIs */}
      <section aria-label="资产负债概览">
        <div className="section-bar">
          <h2 className="section-label">
            <span>资产与负债</span>
            <span className="section-hint">实时账户余额快照</span>
          </h2>
        </div>

        <div className="kpi-grid-4">
          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/accounts")}
            onKeyDown={(e) => e.key === "Enter" && navigate("/accounts")}
          >
            <div className="kpi-top">
              <span className="kpi-label">资金合计</span>
              <span className="kpi-icon">
                <Wallet size={16} />
              </span>
            </div>
            <div className="kpi-value num">{formatMinor(cashTotalMinor)}</div>
            <div className="kpi-sub">
              <span className="kpi-sub-text">{cashAccounts.length} 个资金账户</span>
              <ChevronRight size={14} />
            </div>
          </div>

          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/accounts")}
            onKeyDown={(e) => e.key === "Enter" && navigate("/accounts")}
          >
            <div className="kpi-top">
              <span className="kpi-label">信用欠款</span>
              <span className="kpi-icon">
                <CreditCard size={16} />
              </span>
            </div>
            <div
              className={`kpi-value num${hasOverdueCredit ? " kpi-value--danger" : ""}`}
            >
              {formatMinor(creditDebtMinor)}
            </div>
            <div className="kpi-sub">
              {hasOverdueCredit ? (
                <span className="badge badge--danger num">
                  <AlertTriangle size={12} />
                  含逾期 {formatMinor(overdueDebtMinor)}
                </span>
              ) : (
                <span className="kpi-sub-text num">
                  {creditAccounts.length} 个信用账户
                  {totalCreditLimitMinor > 0
                    ? ` · 额度占用 ${formatSharePercent(creditDebtMinor, totalCreditLimitMinor)}`
                    : ""}
                </span>
              )}
              <ChevronRight size={14} />
            </div>
          </div>

          <div
            className="kpi-card kpi-card--brand kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/accounts")}
            onKeyDown={(e) => e.key === "Enter" && navigate("/accounts")}
          >
            <div className="kpi-top">
              <span className="kpi-label">净资产</span>
              <span className="kpi-icon">
                <Landmark size={16} />
              </span>
            </div>
            <div className="kpi-value num">{formatMinor(netWorthMinor)}</div>
            <div className="kpi-sub">
              <span className="kpi-sub-text">资金合计 − 信用欠款</span>
              {netWorthMinor < 0 && (
                <span
                  className="badge"
                  style={{ background: "rgba(255,255,255,0.18)", color: "#FFFFFF" }}
                >
                  净负债
                </span>
              )}
            </div>
          </div>

          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/accounts", { tab: "reimbursements" })}
            onKeyDown={(e) =>
              e.key === "Enter" && navigate("/accounts", { tab: "reimbursements" })
            }
          >
            <div className="kpi-top">
              <span className="kpi-label">待回报销</span>
              <span className="kpi-icon">
                <Receipt size={16} />
              </span>
            </div>
            <div className="kpi-value num">{formatMinor(reimbursementOutstandingMinor)}</div>
            <div className="kpi-sub">
              <span className="kpi-sub-text">
                {reimbursementOutstandingMinor > 0
                  ? activeReimbursementCount > 0
                    ? `${activeReimbursementCount} 项待回款`
                    : "存在待回款报销单"
                  : "暂无待回报销"}
              </span>
              <ChevronRight size={14} />
            </div>
          </div>
        </div>
      </section>

      {/* Block 2: Current Month Operations + Global Basis Switcher */}
      <section aria-label="本月经营概况">
        <div className="section-bar">
          <h2 className="section-label">
            <span>本月经营（{formatMonthZh(currentMonth)}）</span>
            <span className="section-hint">
              统计至 {todayIso} · 已过 {elapsedDays} 天
            </span>
          </h2>

          <div className="segmented" role="tablist" aria-label="消费统计口径">
            <button
              type="button"
              role="tab"
              aria-selected={basis === "net"}
              className={`segmented-btn${basis === "net" ? " segmented-btn--active" : ""}`}
              onClick={() => setBasis("net")}
            >
              账面消费
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={basis === "personal"}
              className={`segmented-btn${basis === "personal" ? " segmented-btn--active" : ""}`}
              onClick={() => setBasis("personal")}
            >
              个人实付（报销后）
            </button>
          </div>
        </div>

        <div className="kpi-grid-4">
          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/reports", { mode: "month", period: currentMonth })}
            onKeyDown={(e) =>
              e.key === "Enter" && navigate("/reports", { mode: "month", period: currentMonth })
            }
          >
            <div className="kpi-top">
              <span className="kpi-label">本月收入</span>
              <span className="kpi-icon" style={{ color: "#157347" }}>
                <TrendingUp size={16} />
              </span>
            </div>
            <div className="kpi-value kpi-value--income num">
              {formatMinor(summary.income_minor)}
            </div>
            <div className="kpi-sub">
              <span className="kpi-sub-text num">
                现金流入 {formatMinor(summary.cash_inflow_minor)}
              </span>
            </div>
          </div>

          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/reports", { mode: "month", period: currentMonth })}
            onKeyDown={(e) =>
              e.key === "Enter" && navigate("/reports", { mode: "month", period: currentMonth })
            }
          >
            <div className="kpi-top">
              <span className="kpi-label">
                {basis === "net" ? "本月消费（账面）" : "本月消费（个人实付）"}
              </span>
              <span className="kpi-icon">
                <TrendingDown size={16} />
              </span>
            </div>
            <div className="kpi-value num">{formatMinor(selectedSpendMinor)}</div>
            <div className="kpi-sub">
              <span className="kpi-sub-text num">
                {basis === "net" ? "个人实付" : "账面消费"} {formatMinor(alternateSpendMinor)} ·
                日均 {formatMinor(dailyAvgSpendMinor)}
              </span>
            </div>
          </div>

          <div className="kpi-card">
            <div className="kpi-top">
              <span className="kpi-label">本月净结余</span>
              {summary.income_minor > 0 && (
                <span
                  className={`badge num ${
                    netSavingsMinor < 0 ? "badge--danger" : "badge--income"
                  }`}
                >
                  结余率 {formatRatePercent(netSavingsMinor, summary.income_minor)}
                </span>
              )}
            </div>
            <div
              className={`kpi-value num ${
                netSavingsMinor < 0
                  ? "kpi-value--danger"
                  : netSavingsMinor > 0
                    ? "kpi-value--income"
                    : ""
              }`}
            >
              {formatMinor(netSavingsMinor, { signed: true })}
            </div>
            <div className="kpi-sub">
              <span className="kpi-sub-text">
                收入 − {basis === "net" ? "账面消费" : "个人实付"}
              </span>
            </div>
          </div>

          <div
            className="kpi-card kpi-card--clickable"
            role="button"
            tabIndex={0}
            onClick={() => navigate("/cash-flow")}
            onKeyDown={(e) => e.key === "Enter" && navigate("/cash-flow")}
          >
            <div className="kpi-top">
              <span className="kpi-label">未来 30 天预计余额</span>
              <span className="kpi-icon">
                <CalendarClock size={16} />
              </span>
            </div>
            <div
              className={`kpi-value num${projectedBalanceMinor < 0 ? " kpi-value--danger" : ""}`}
            >
              {formatMinor(projectedBalanceMinor)}
            </div>
            <div className="kpi-sub">
              <span className="kpi-sub-text num">
                +{formatMinor(facts.disposable.expected_inflow_minor, { currency: false })} / −
                {formatMinor(facts.disposable.expected_outflow_minor, { currency: false })}
              </span>
              <ChevronRight size={14} />
            </div>
          </div>
        </div>
      </section>

      {/* Block 3: 12-Month Trend (1.6fr) + Attention List (1fr) */}
      <section className="overview-split-3" aria-label="趋势与待关注事项">
        <div className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h3 className="card-title">近 12 个月收支趋势</h3>
              <span className="card-subtitle num">
                {trend.start_month} 至 {trend.end_month} · 点击柱状条看月报
              </span>
            </div>
            <div className="chart-legend-bar">
              <span className="legend-item">
                <span className="legend-swatch" style={{ background: "#157347" }} />
                月收入
              </span>
              <span className="legend-item">
                <span className="legend-swatch" style={{ background: "#334155" }} />
                {basis === "net" ? "账面消费" : "个人实付"}
              </span>
              <span className="legend-item">
                <span className="legend-line" style={{ background: "#0F766E" }} />
                净结余
              </span>
            </div>
          </div>
          <div className="card-body" style={{ paddingTop: 12, paddingBottom: 14 }}>
            <Suspense
              fallback={<div className="skeleton" style={{ height: 300, width: "100%" }} />}
            >
              <MonthlyTrendChart
                items={trend.items}
                basis={basis}
                onSelectMonth={(period) => navigate("/reports", { mode: "month", period })}
              />
            </Suspense>
          </div>
        </div>

        <div className="card attention-card">
          <div className="card-header">
            <div className="card-title-group">
              <h3 className="card-title">待关注清单</h3>
              <span className="card-subtitle">逾期 · 应还 · 报销 · 待分类</span>
            </div>
            {overdueAttentionCount > 0 ? (
              <span className="badge badge--danger num">{overdueAttentionCount} 项逾期</span>
            ) : attentionEntries.length > 0 ? (
              <span className="badge badge--warn num">{attentionEntries.length} 项待关注</span>
            ) : (
              <span className="badge badge--income">状态良好</span>
            )}
          </div>

          {attentionEntries.length === 0 ? (
            <div className="empty-state">
              <div className="empty-state-icon">
                <CheckCircle2 size={20} />
              </div>
              <div className="empty-state-title">近期无逾期与待办</div>
              <div className="empty-state-sub">未来 30 天内暂无待处理账单、报销或未分类交易</div>
            </div>
          ) : (
            <div className="attention-list">
              {attentionEntries.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`attention-row${
                    item.severity === "danger" ? " attention-row--danger" : ""
                  }`}
                  onClick={item.onClick}
                >
                  <div className="attention-main">
                    <span
                      className={`attention-dot attention-dot--${item.severity}`}
                      aria-hidden="true"
                    />
                    <div className="attention-text">
                      <div className="attention-title">{item.title}</div>
                      <div
                        className={`attention-meta${
                          item.severity === "danger"
                            ? " attention-meta--danger"
                            : item.severity === "warn"
                              ? " attention-meta--warn"
                              : ""
                        }`}
                        title={`${item.tag} · ${item.meta}`}
                      >
                        <span className="attention-tag">{item.tag}</span>
                        {" · "}
                        <span>{item.meta}</span>
                      </div>
                    </div>
                  </div>
                  <div className="attention-right">
                    <span
                      className={`attention-amount num${
                        item.amountTone === "danger"
                          ? " attention-amount--danger"
                          : item.amountTone === "income"
                            ? " attention-amount--income"
                            : ""
                      }`}
                    >
                      {item.amountText}
                    </span>
                    <ChevronRight size={14} color="#9CA3AF" />
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Block 4: Top Categories (1.15fr) + Core Accounts Snapshot (1fr) */}
      <section className="overview-split-4" aria-label="本月分类与核心账户">
        <div className="card">
          <div className="card-header">
            <div className="card-title-group">
              <h3 className="card-title">本月 Top 消费分类</h3>
              <span className="card-subtitle">
                {basis === "net" ? "账面消费口径" : "个人实付口径"} · 点击下钻流水
              </span>
            </div>
            <span
              className={`badge ${
                topCategories.totalMinor < 0 ? "badge--income" : "badge--neutral"
              } num`}
            >
              合计 {formatMinor(topCategories.totalMinor)}
            </span>
          </div>

          <div className="card-body">
            {topCategories.rows.length === 0 ? (
              <div className="empty-state" style={{ minHeight: 200 }}>
                <div className="empty-state-title">本月暂无消费记录</div>
                <div className="empty-state-sub">
                  {formatMonthZh(currentMonth)} 当前口径下尚无消费发生，可点击上方趋势柱查看历史月份
                </div>
              </div>
            ) : (
              <div className="category-list">
                {topCategories.rows.map((row) => {
                  const isRefundNet = row.amountMinor < 0;
                  const barBase = Math.max(
                    topCategories.positiveTotalMinor,
                    topCategories.negativeAbsTotalMinor,
                    1,
                  );
                  const pct = Math.max(
                    2,
                    Math.min(100, (Math.abs(row.amountMinor) / barBase) * 100),
                  );
                  return (
                    <button
                      key={row.categoryId ?? "uncategorized"}
                      type="button"
                      className="category-row"
                      onClick={() => {
                        if (row.categoryId) {
                          navigate("/ledger", {
                            month: currentMonth,
                            category_id: row.categoryId,
                          });
                        } else {
                          navigate("/ledger", {
                            month: currentMonth,
                            classification: "uncategorized",
                          });
                        }
                      }}
                    >
                      <div className="category-row-top">
                        <div className="category-name-wrap">
                          <span
                            className="category-color-dot"
                            style={{ background: isRefundNet ? "#157347" : row.color }}
                            aria-hidden="true"
                          />
                          <span className="category-name">{row.name}</span>
                          <span className="category-count num">{row.count} 笔</span>
                        </div>
                        <div className="category-figures num">
                          <span
                            className={`category-amount${isRefundNet ? " amount-income" : ""}`}
                          >
                            {formatMinor(row.amountMinor)}
                          </span>
                          <span
                            className="category-share"
                            style={isRefundNet ? { color: "#157347" } : undefined}
                          >
                            {isRefundNet
                              ? "退款净额"
                              : formatSharePercent(row.amountMinor, topCategories.positiveTotalMinor)}
                          </span>
                        </div>
                      </div>
                      <div className="category-bar-track">
                        <div
                          className="category-bar-fill"
                          style={{
                            width: `${pct}%`,
                            background: isRefundNet ? "#157347" : row.color,
                          }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        <div className="card accounts-snapshot-card">
          <div className="card-header">
            <div className="card-title-group">
              <h3 className="card-title">核心账户快照</h3>
              <span className="card-subtitle">
                资金 {cashAccounts.length} · 信用 {creditAccounts.length}
              </span>
            </div>
          </div>

          <div className="accounts-snapshot-body">
            {cashAccounts.length === 0 && creditAccounts.length === 0 ? (
              <div className="empty-state">
                <div className="empty-state-title">暂无活跃账户</div>
                <div className="empty-state-sub">当前账本尚未创建未归档的资金或信用账户</div>
              </div>
            ) : (
              <>
                {cashAccounts.length > 0 && (
                  <div>
                    <div className="snapshot-group-title">
                      <span>资金账户</span>
                      <span className="num">{formatMinor(cashTotalMinor)}</span>
                    </div>
                    <div className="snapshot-rows">
                      {cashAccounts.slice(0, 5).map((acc) => (
                        <button
                          key={acc.id}
                          type="button"
                          className="snapshot-row"
                          onClick={() => navigate("/ledger", { account_id: acc.id })}
                        >
                          <div className="snapshot-account-info">
                            <div className="snapshot-account-name">
                              <span>{acc.name}</span>
                              {acc.last_four && (
                                <span className="badge badge--neutral num">
                                  ····{acc.last_four}
                                </span>
                              )}
                            </div>
                            <div className="snapshot-account-sub">
                              {acc.institution || (acc.kind === "cash" ? "现金 / 钱包" : "储蓄卡")}
                            </div>
                          </div>
                          <div className="snapshot-amount num">
                            {formatMinor(acc.current_balance_minor)}
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {creditAccounts.length > 0 && (
                  <div>
                    <div className="snapshot-group-title">
                      <span>信用账户</span>
                      <span className="num">欠款 {formatMinor(creditDebtMinor)}</span>
                    </div>
                    <div className="snapshot-rows">
                      {creditAccounts.slice(0, 5).map((acc) => {
                        const nextCycle = (acc.open_cycles ?? []).find(
                          (c) => c.remaining_minor > 0,
                        );
                        const daysUntilDue = nextCycle
                          ? daysBetweenIsoDates(todayIso, nextCycle.due_date)
                          : null;
                        const subTone = nextCycle?.is_overdue
                          ? "snapshot-account-sub--danger"
                          : daysUntilDue !== null && daysUntilDue <= 14
                            ? "snapshot-account-sub--warn"
                            : "";
                        return (
                          <button
                            key={acc.id}
                            type="button"
                            className="snapshot-row"
                            onClick={() => navigate("/accounts", { account_id: acc.id })}
                          >
                            <div className="snapshot-account-info">
                              <div className="snapshot-account-name">
                                <span>{acc.name}</span>
                                {acc.last_four && (
                                  <span className="badge badge--neutral num">
                                    ····{acc.last_four}
                                  </span>
                                )}
                              </div>
                              <div className={`snapshot-account-sub num ${subTone}`}>
                                {nextCycle ? (
                                  nextCycle.is_overdue ? (
                                    <>
                                      已逾期 · 应还 {formatMinor(nextCycle.remaining_minor)}（
                                      {formatDateShort(nextCycle.due_date)}）
                                    </>
                                  ) : (
                                    <>
                                      最近应还 {formatDateShort(nextCycle.due_date)} ·{" "}
                                      {formatMinor(nextCycle.remaining_minor)}
                                    </>
                                  )
                                ) : acc.due_day ? (
                                  `每月 ${acc.due_day} 日还款 · 暂无未结账单`
                                ) : (
                                  "按需还款信用账户"
                                )}
                              </div>
                            </div>
                            <div
                              className="snapshot-amount num"
                              style={nextCycle?.is_overdue ? { color: "#C23B2B" } : undefined}
                            >
                              {formatMinor(acc.current_balance_minor)}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>

          <div className="snapshot-footer">
            <a className="text-action-link" href={buildHashHref("/accounts")}>
              <span>查看全部账户、分期与报销</span>
              <ArrowRight size={14} />
            </a>
          </div>
        </div>
      </section>
    </div>
  );
}
