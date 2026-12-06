import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CalendarRange,
  ChevronDown,
  ChevronRight,
  CreditCard,
  Landmark,
  Layers,
  Loader2,
  Receipt,
  RefreshCw,
  Search,
  Wallet,
} from "lucide-react";
import type { FiscalMcpClient } from "../api/mcpClient";
import type {
  AccountItem,
  CashFlowOutlookFacts,
  CategoryItem,
  CreditOpenCycle,
  InstallmentLiabilitiesResponse,
  InstallmentPlan,
  InstallmentPlanStatus,
  ReimbursementClaim,
  ReimbursementStatus,
  TransactionItem,
} from "../api/types";
import { Drawer } from "../components/Drawer";
import {
  daysBetweenIsoDates,
  formatDateShort,
  formatMinor,
  formatMonthZh,
  formatSharePercent,
  safeCategoryColor,
  shanghaiToday,
} from "../lib/format";
import {
  ACCOUNT_KIND_LABELS,
  CREDIT_CYCLE_STATUS_LABELS,
  INSTALLMENT_PERIOD_STATUS_LABELS,
  INSTALLMENT_PLAN_STATUS_LABELS,
  labelTransactionKind,
  REIMBURSEMENT_STATUS_LABELS,
} from "../lib/labels";
import { navigate } from "../router";

const InstallmentLiabilitiesChart = lazy(() =>
  import("../components/InstallmentLiabilitiesChart").then((m) => ({
    default: m.InstallmentLiabilitiesChart,
  })),
);

type AccountsTab = "overview" | "installments" | "reimbursements";

interface AccountsPageProps {
  client: FiscalMcpClient;
  params: URLSearchParams;
  refreshEpoch: number;
  onLoadingChange?: (loading: boolean) => void;
}

interface CoreData {
  facts: CashFlowOutlookFacts;
  accounts: AccountItem[];
  liabilities: InstallmentLiabilitiesResponse;
  categories: CategoryItem[];
}

function parseTab(raw: string | null): AccountsTab {
  if (raw === "installments" || raw === "reimbursements") return raw;
  return "overview";
}

function cycleBadgeClass(cycle: CreditOpenCycle): string {
  if (cycle.is_overdue || cycle.status === "overdue") return "badge badge--danger";
  if (cycle.status === "settled" || cycle.status === "paid") return "badge badge--income";
  if (cycle.status === "unpaid" || cycle.status === "billed" || cycle.status === "partial") {
    return "badge badge--warn";
  }
  return "badge badge--neutral";
}

function reimbursementBadgeClass(status: ReimbursementStatus | string): string {
  if (status === "received") return "badge badge--income";
  if (status === "pending" || status === "partial_received") return "badge badge--warn";
  if (status === "cancelled" || status === "partially_received_cancelled") {
    return "badge badge--neutral";
  }
  return "badge badge--neutral";
}

function installmentStatusBadge(status: InstallmentPlanStatus | string): string {
  if (status === "active") return "badge badge--brand";
  if (status === "completed" || status === "settled_early") return "badge badge--income";
  return "badge badge--neutral";
}

function periodStatusBadge(status: string): string {
  if (status === "overdue") return "badge badge--danger";
  if (status === "cycle_settled" || status === "settled_early") return "badge badge--income";
  if (status === "billed" || status === "partial") return "badge badge--warn";
  return "badge badge--neutral";
}

export function AccountsPage({
  client,
  params,
  refreshEpoch,
  onLoadingChange,
}: AccountsPageProps) {
  const activeTab = parseTab(params.get("tab"));
  const focusedAccountId = params.get("account_id");
  const todayIso = shanghaiToday();

  const [core, setCore] = useState<CoreData | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  // Overview tab state: expanded credit accounts + cycle transaction drawer
  const [expandedCreditIds, setExpandedCreditIds] = useState<Record<string, boolean>>({});
  const [activeCycleDrawer, setActiveCycleDrawer] = useState<{
    account: AccountItem;
    cycle: CreditOpenCycle;
  } | null>(null);
  const [cycleTxItems, setCycleTxItems] = useState<TransactionItem[]>([]);
  const [cycleTxNextCursor, setCycleTxNextCursor] = useState<string | null>(null);
  const [cycleTxLoading, setCycleTxLoading] = useState(false);
  const [cycleTxLoadingMore, setCycleTxLoadingMore] = useState(false);
  const [cycleTxError, setCycleTxError] = useState<string | null>(null);

  // Installments tab state
  const [planStatusFilter, setPlanStatusFilter] = useState<InstallmentPlanStatus | "">("");
  const [plans, setPlans] = useState<InstallmentPlan[]>([]);
  const [plansNextCursor, setPlansNextCursor] = useState<string | null>(null);
  const [plansLoading, setPlansLoading] = useState(false);
  const [plansLoadingMore, setPlansLoadingMore] = useState(false);
  const [plansError, setPlansError] = useState<string | null>(null);
  const [expandedPlanIds, setExpandedPlanIds] = useState<Record<string, boolean>>({});
  const [planDetailMap, setPlanDetailMap] = useState<Record<string, InstallmentPlan>>({});
  const [planDetailLoading, setPlanDetailLoading] = useState<Record<string, boolean>>({});

  // Reimbursements tab state
  const [reimbStatus, setReimbStatus] = useState<ReimbursementStatus | "">("");
  const [reimbQueryInput, setReimbQueryInput] = useState("");
  const [reimbQueryApplied, setReimbQueryApplied] = useState("");
  const [claims, setClaims] = useState<ReimbursementClaim[]>([]);
  const [claimsNextCursor, setClaimsNextCursor] = useState<string | null>(null);
  const [claimsLoading, setClaimsLoading] = useState(false);
  const [claimsLoadingMore, setClaimsLoadingMore] = useState(false);
  const [claimsError, setClaimsError] = useState<string | null>(null);

  // Load core accounts, facts, installment liabilities & categories
  useEffect(() => {
    let cancelled = false;
    const bypass = refreshEpoch > 0 || retryToken > 0;
    setLoading(true);
    setErrorMsg(null);
    onLoadingChange?.(true);

    Promise.all([
      client.getCashFlowOutlook(30, bypass),
      client.listAccounts(false, bypass),
      client.getInstallmentLiabilities(undefined, bypass),
      client.listCategories({ include_archived: true }, bypass),
    ])
      .then(([facts, accountsRes, liabilities, categoriesRes]) => {
        if (cancelled) return;
        const accounts = accountsRes.items ?? [];
        setCore({
          facts,
          accounts,
          liabilities,
          categories: categoriesRes.items ?? [],
        });

        // Auto-expand focused credit account from URL or the first credit account with open cycles
        setExpandedCreditIds((prev) => {
          if (Object.keys(prev).length > 0 && !focusedAccountId) return prev;
          const next = { ...prev };
          if (focusedAccountId) {
            next[focusedAccountId] = true;
          } else {
            const firstWithCycles = accounts.find(
              (a) => a.kind === "credit" && (a.open_cycles?.length ?? 0) > 0,
            );
            if (firstWithCycles) {
              next[firstWithCycles.id] = true;
            }
          }
          return next;
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setErrorMsg(err instanceof Error ? err.message : "加载账户与负债数据失败。");
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
        onLoadingChange?.(false);
      });

    return () => {
      cancelled = true;
    };
  }, [client, refreshEpoch, retryToken, focusedAccountId, onLoadingChange]);

  // Load installment plans when tab === "installments"
  useEffect(() => {
    if (activeTab !== "installments") return;
    let cancelled = false;
    const bypass = refreshEpoch > 0;
    setPlansLoading(true);
    setPlansError(null);
    client
      .listInstallmentPlans(
        {
          status: planStatusFilter || undefined,
          limit: 50,
        },
        bypass,
      )
      .then((page) => {
        if (cancelled) return;
        setPlans(page.items ?? []);
        setPlansNextCursor(page.next_cursor ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setPlansError(err instanceof Error ? err.message : "加载分期计划失败。");
      })
      .finally(() => {
        if (!cancelled) setPlansLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeTab, client, planStatusFilter, refreshEpoch]);

  // Load reimbursements when tab === "reimbursements"
  useEffect(() => {
    if (activeTab !== "reimbursements") return;
    let cancelled = false;
    const bypass = refreshEpoch > 0;
    setClaimsLoading(true);
    setClaimsError(null);
    client
      .listReimbursements(
        {
          status: reimbStatus || undefined,
          query: reimbQueryApplied.trim() || undefined,
          limit: 50,
        },
        bypass,
      )
      .then((page) => {
        if (cancelled) return;
        setClaims(page.items ?? []);
        setClaimsNextCursor(page.next_cursor ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setClaimsError(err instanceof Error ? err.message : "加载报销单失败。");
      })
      .finally(() => {
        if (!cancelled) setClaimsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeTab, client, reimbStatus, reimbQueryApplied, refreshEpoch]);

  // Load cycle transactions when drawer opens
  useEffect(() => {
    if (!activeCycleDrawer) return;
    let cancelled = false;
    setCycleTxLoading(true);
    setCycleTxError(null);
    setCycleTxItems([]);
    setCycleTxNextCursor(null);

    client
      .listCreditCycleTransactions({ cycle_id: activeCycleDrawer.cycle.cycle_id, limit: 50 })
      .then((page) => {
        if (cancelled) return;
        setCycleTxItems(page.items ?? []);
        setCycleTxNextCursor(page.next_cursor ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setCycleTxError(err instanceof Error ? err.message : "加载账期明细失败。");
      })
      .finally(() => {
        if (!cancelled) setCycleTxLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeCycleDrawer, client]);

  const handleLoadMoreCycleTx = useCallback(async () => {
    if (!activeCycleDrawer || !cycleTxNextCursor || cycleTxLoadingMore) return;
    setCycleTxLoadingMore(true);
    try {
      const page = await client.listCreditCycleTransactions({
        cycle_id: activeCycleDrawer.cycle.cycle_id,
        cursor: cycleTxNextCursor,
        limit: 50,
      });
      setCycleTxItems((prev) => [...prev, ...(page.items ?? [])]);
      setCycleTxNextCursor(page.next_cursor ?? null);
    } catch (err) {
      setCycleTxError(err instanceof Error ? err.message : "加载更多明细失败。");
    } finally {
      setCycleTxLoadingMore(false);
    }
  }, [activeCycleDrawer, client, cycleTxLoadingMore, cycleTxNextCursor]);

  const handleTogglePlan = useCallback(
    async (plan: InstallmentPlan) => {
      const willOpen = !expandedPlanIds[plan.id];
      setExpandedPlanIds((prev) => ({ ...prev, [plan.id]: willOpen }));
      if (!willOpen) return;
      if (planDetailMap[plan.id] || (plan.periods && plan.periods.length > 0)) {
        return;
      }
      setPlanDetailLoading((prev) => ({ ...prev, [plan.id]: true }));
      try {
        const detailed = await client.getInstallmentPlan(plan.id);
        setPlanDetailMap((prev) => ({ ...prev, [plan.id]: detailed }));
      } catch {
        // Fallback silently to summary fields if detail fetch fails
      } finally {
        setPlanDetailLoading((prev) => ({ ...prev, [plan.id]: false }));
      }
    },
    [client, expandedPlanIds, planDetailMap],
  );

  const handleLoadMorePlans = async () => {
    if (!plansNextCursor || plansLoadingMore) return;
    setPlansLoadingMore(true);
    try {
      const page = await client.listInstallmentPlans({
        status: planStatusFilter || undefined,
        cursor: plansNextCursor,
        limit: 50,
      });
      setPlans((prev) => [...prev, ...(page.items ?? [])]);
      setPlansNextCursor(page.next_cursor ?? null);
    } finally {
      setPlansLoadingMore(false);
    }
  };

  const handleLoadMoreClaims = async () => {
    if (!claimsNextCursor || claimsLoadingMore) return;
    setClaimsLoadingMore(true);
    try {
      const page = await client.listReimbursements({
        status: reimbStatus || undefined,
        query: reimbQueryApplied.trim() || undefined,
        cursor: claimsNextCursor,
        limit: 50,
      });
      setClaims((prev) => [...prev, ...(page.items ?? [])]);
      setClaimsNextCursor(page.next_cursor ?? null);
    } finally {
      setClaimsLoadingMore(false);
    }
  };

  const accountNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const acc of core?.accounts ?? []) {
      map.set(acc.id, acc.name);
    }
    return map;
  }, [core?.accounts]);

  const categoryMap = useMemo(() => {
    const map = new Map<string, { name: string; color: string }>();
    for (const cat of core?.categories ?? []) {
      map.set(cat.id, { name: cat.name, color: safeCategoryColor(cat.color_hex) });
    }
    return map;
  }, [core?.categories]);

  const { cashAccounts, creditAccounts, overdueCreditMinor, totalCreditLimitMinor } = useMemo(() => {
    const accounts = core?.accounts ?? [];
    const cash = accounts
      .filter((a) => a.kind === "cash" || a.kind === "debit")
      .sort((a, b) => b.current_balance_minor - a.current_balance_minor);
    const credit = accounts
      .filter((a) => a.kind === "credit")
      .sort((a, b) => b.current_balance_minor - a.current_balance_minor);

    let overdue = 0;
    let limitTotal = 0;
    for (const acc of credit) {
      if (typeof acc.credit_limit_minor === "number" && acc.credit_limit_minor > 0) {
        limitTotal += acc.credit_limit_minor;
      }
      for (const cycle of acc.open_cycles ?? []) {
        if (cycle.is_overdue && cycle.remaining_minor > 0) {
          overdue += cycle.remaining_minor;
        }
      }
    }
    return {
      cashAccounts: cash,
      creditAccounts: credit,
      overdueCreditMinor: overdue,
      totalCreditLimitMinor: limitTotal,
    };
  }, [core?.accounts]);

  const switchTab = (next: AccountsTab) => {
    navigate("/accounts", { tab: next === "overview" ? undefined : next });
  };

  if (loading && !core) {
    return (
      <div className="page-stack" aria-busy="true">
        <div className="kpi-grid-5">
          {Array.from({ length: 5 }, (_, i) => (
            <div key={i} className="kpi-card">
              <div className="skeleton" style={{ height: 14, width: "48%" }} />
              <div className="skeleton" style={{ height: 26, width: "72%" }} />
              <div className="skeleton" style={{ height: 14, width: "60%" }} />
            </div>
          ))}
        </div>
        <div className="card" style={{ height: 340, padding: 20 }}>
          <div className="skeleton" style={{ height: 18, width: 160, marginBottom: 16 }} />
          <div className="skeleton" style={{ height: 260, width: "100%" }} />
        </div>
      </div>
    );
  }

  if (errorMsg && !core) {
    return (
      <div className="error-panel" role="alert">
        <div className="error-panel-content">
          <AlertCircle size={20} className="error-panel-icon" />
          <div>
            <h2 className="error-panel-title">无法加载账户与负债</h2>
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

  if (!core) return null;

  const cashTotalMinor = core.facts.cash.current_balance_minor;
  const creditDebtMinor = core.facts.credit.current_debt_minor;
  const netWorthMinor = cashTotalMinor - creditDebtMinor;
  const installmentFutureMinor = core.liabilities.total_future_scheduled_gross_minor;
  const reimbursementMinor = core.facts.reimbursements.outstanding_minor;
  const hasOverdueCredit = overdueCreditMinor > 0;

  return (
    <div className="page-stack">
      {/* Top 5 Summary KPI Strip */}
      <section className="kpi-grid-5" aria-label="账户与负债核心指标">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">资金合计</span>
            <span className="kpi-icon">
              <Wallet size={15} />
            </span>
          </div>
          <div className="kpi-value num">{formatMinor(cashTotalMinor)}</div>
          <div className="kpi-sub">
            <span className="kpi-sub-text">{cashAccounts.length} 个资金账户</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">信用欠款</span>
            <span className="kpi-icon">
              <CreditCard size={15} />
            </span>
          </div>
          <div className={`kpi-value num${hasOverdueCredit ? " kpi-value--danger" : ""}`}>
            {formatMinor(creditDebtMinor)}
          </div>
          <div className="kpi-sub">
            {hasOverdueCredit ? (
              <span className="badge badge--danger num">
                <AlertTriangle size={12} />
                含逾期 {formatMinor(overdueCreditMinor)}
              </span>
            ) : (
              <span className="kpi-sub-text num">
                {creditAccounts.length} 卡
                {totalCreditLimitMinor > 0
                  ? ` · 占用 ${formatSharePercent(creditDebtMinor, totalCreditLimitMinor)}`
                  : ""}
              </span>
            )}
          </div>
        </div>

        <div className="kpi-card kpi-card--brand">
          <div className="kpi-top">
            <span className="kpi-label">净资产</span>
            <span className="kpi-icon">
              <Landmark size={15} />
            </span>
          </div>
          <div className="kpi-value num">{formatMinor(netWorthMinor)}</div>
          <div className="kpi-sub">
            <span className="kpi-sub-text">资金合计 − 信用欠款</span>
          </div>
        </div>

        <div
          className="kpi-card kpi-card--clickable"
          role="button"
          tabIndex={0}
          onClick={() => switchTab("installments")}
          onKeyDown={(e) => e.key === "Enter" && switchTab("installments")}
        >
          <div className="kpi-top">
            <span className="kpi-label">未来分期总负债</span>
            <span className="kpi-icon">
              <CalendarRange size={15} />
            </span>
          </div>
          <div className="kpi-value num">{formatMinor(installmentFutureMinor)}</div>
          <div className="kpi-sub">
            <span className="kpi-sub-text num">
              {core.liabilities.groups.length > 0
                ? `跨越未来 ${core.liabilities.groups.length} 个月`
                : "暂无待出账分期"}
            </span>
          </div>
        </div>

        <div
          className="kpi-card kpi-card--clickable"
          role="button"
          tabIndex={0}
          onClick={() => switchTab("reimbursements")}
          onKeyDown={(e) => e.key === "Enter" && switchTab("reimbursements")}
        >
          <div className="kpi-top">
            <span className="kpi-label">待回报销</span>
            <span className="kpi-icon">
              <Receipt size={15} />
            </span>
          </div>
          <div className="kpi-value num">{formatMinor(reimbursementMinor)}</div>
          <div className="kpi-sub">
            <span className="kpi-sub-text">
              {reimbursementMinor > 0 ? "点击查看报销进度" : "暂无待回报销"}
            </span>
          </div>
        </div>
      </section>

      {/* Sub-view Tabs */}
      <div className="tabs-bar" role="tablist" aria-label="账户与负债子视图">
        <div className="tabs-list">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "overview"}
            className={`tab-btn${activeTab === "overview" ? " tab-btn--active" : ""}`}
            onClick={() => switchTab("overview")}
          >
            <Landmark size={15} />
            <span>账户总览</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "installments"}
            className={`tab-btn${activeTab === "installments" ? " tab-btn--active" : ""}`}
            onClick={() => switchTab("installments")}
          >
            <Layers size={15} />
            <span>分期计划</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "reimbursements"}
            className={`tab-btn${activeTab === "reimbursements" ? " tab-btn--active" : ""}`}
            onClick={() => switchTab("reimbursements")}
          >
            <Receipt size={15} />
            <span>报销单</span>
          </button>
        </div>
      </div>

      {/* TAB 1: Overview */}
      {activeTab === "overview" && (
        <div className="page-stack">
          {/* Cash & Debit Accounts Table */}
          <section className="card">
            <div className="card-header">
              <div className="card-title-group">
                <h2 className="card-title">资金账户</h2>
                <span className="card-subtitle">点击任意账户查看对应账本流水</span>
              </div>
              <span className="badge badge--neutral num">
                {cashAccounts.length} 个 · 合计 {formatMinor(cashTotalMinor)}
              </span>
            </div>

            {cashAccounts.length === 0 ? (
              <div className="empty-state" style={{ minHeight: 140 }}>
                <div className="empty-state-title">暂无活跃资金账户</div>
              </div>
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>账户名称</th>
                      <th>机构 / 尾号</th>
                      <th>类型</th>
                      <th>期初基准日</th>
                      <th className="col-right">当前余额</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cashAccounts.map((acc) => (
                      <tr
                        key={acc.id}
                        className="row-clickable"
                        onClick={() => navigate("/ledger", { account_id: acc.id })}
                      >
                        <td>
                          <div className="cell-primary">{acc.name}</div>
                        </td>
                        <td className="col-nowrap">
                          <span>{acc.institution || "—"}</span>
                          {acc.last_four && (
                            <span className="badge badge--neutral num" style={{ marginLeft: 8 }}>
                              ····{acc.last_four}
                            </span>
                          )}
                        </td>
                        <td className="col-nowrap">
                          <span className="badge badge--neutral">
                            {ACCOUNT_KIND_LABELS[acc.kind]}
                          </span>
                        </td>
                        <td className="col-nowrap num" style={{ color: "#6B7280" }}>
                          {acc.opening_balance_as_of_date || "—"}
                        </td>
                        <td className="col-right num amount-expense">
                          {formatMinor(acc.current_balance_minor)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Credit Accounts Cards with Expandable Open Cycles */}
          <section className="page-stack" style={{ gap: 12 }}>
            <div className="section-bar" style={{ marginBottom: 0 }}>
              <h2 className="section-label">
                <span>信用账户与未结清账单</span>
                <span className="section-hint">
                  展开卡片查看各期账单构成，点击单期查看逐笔账期流水
                </span>
              </h2>
              <span className="badge badge--neutral num">
                {creditAccounts.length} 个账户 · 总欠款 {formatMinor(creditDebtMinor)}
              </span>
            </div>

            {creditAccounts.length === 0 ? (
              <div className="card">
                <div className="empty-state" style={{ minHeight: 140 }}>
                  <div className="empty-state-title">暂无活跃信用账户</div>
                </div>
              </div>
            ) : (
              <div className="credit-card-list">
                {creditAccounts.map((acc) => {
                  const openCycles = acc.open_cycles ?? [];
                  const expanded = Boolean(expandedCreditIds[acc.id]);
                  const overdueCycles = openCycles.filter(
                    (c) => c.is_overdue && c.remaining_minor > 0,
                  );
                  const accOverdueMinor = overdueCycles.reduce(
                    (sum, c) => sum + c.remaining_minor,
                    0,
                  );
                  const nextCycle = openCycles.find((c) => c.remaining_minor > 0);
                  const limit = acc.credit_limit_minor;
                  const availableMinor =
                    typeof limit === "number" ? Math.max(0, limit - acc.current_balance_minor) : null;
                  const overLimit =
                    typeof limit === "number" && acc.current_balance_minor > limit;
                  const utilPct =
                    typeof limit === "number" && limit > 0
                      ? Math.min(100, Math.round((acc.current_balance_minor / limit) * 100))
                      : 0;
                  const isOnDemand = !acc.cycle_mode || acc.cycle_mode === "on_demand";

                  return (
                    <div
                      key={acc.id}
                      className={`credit-account-card${
                        accOverdueMinor > 0 || overLimit ? " credit-account-card--overdue" : ""
                      }`}
                    >
                      <button
                        type="button"
                        className="credit-account-summary"
                        onClick={() =>
                          setExpandedCreditIds((prev) => ({
                            ...prev,
                            [acc.id]: !prev[acc.id],
                          }))
                        }
                      >
                        {/* Col 1: Name & billing schedule */}
                        <div style={{ minWidth: 0 }}>
                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              gap: 8,
                              flexWrap: "wrap",
                            }}
                          >
                            <span style={{ fontSize: 15, fontWeight: 600 }}>{acc.name}</span>
                            {acc.last_four && (
                              <span className="badge badge--neutral num">····{acc.last_four}</span>
                            )}
                            {isOnDemand && <span className="badge badge--neutral">随借随还</span>}
                          </div>
                          <div style={{ fontSize: 12, color: "#6B7280", marginTop: 4 }}>
                            {acc.institution ? `${acc.institution} · ` : ""}
                            {isOnDemand
                              ? "无固定账期"
                              : `账单日 ${acc.statement_day ?? "—"} 日 / 还款日 ${acc.due_day ?? "—"} 日`}
                          </div>
                        </div>

                        {/* Col 2: Current debt & overdue status */}
                        <div>
                          <div style={{ fontSize: 12, color: "#6B7280" }}>当前欠款</div>
                          <div
                            className="num"
                            style={{
                              fontSize: 18,
                              fontWeight: 650,
                              marginTop: 2,
                              color: accOverdueMinor > 0 || overLimit ? "#C23B2B" : "#1F2937",
                            }}
                          >
                            {formatMinor(acc.current_balance_minor)}
                          </div>
                          {accOverdueMinor > 0 && (
                            <span
                              className="badge badge--danger num"
                              style={{ marginTop: 4 }}
                            >
                              含逾期 {formatMinor(accOverdueMinor)}
                            </span>
                          )}
                        </div>

                        {/* Col 3: Credit limit & utilization bar */}
                        <div>
                          <div
                            style={{
                              display: "flex",
                              justifyContent: "space-between",
                              fontSize: 12,
                              color: "#6B7280",
                              marginBottom: 5,
                            }}
                          >
                            <span>
                              {typeof limit === "number"
                                ? `可用 ${formatMinor(availableMinor ?? 0)}`
                                : "未设授信额度"}
                            </span>
                            {typeof limit === "number" && (
                              <span className="num">
                                {formatSharePercent(acc.current_balance_minor, limit)}
                              </span>
                            )}
                          </div>
                          {typeof limit === "number" && (
                            <>
                              <div className="progress-track">
                                <div
                                  className={`progress-fill${
                                    overLimit || utilPct >= 85
                                      ? " progress-fill--danger"
                                      : utilPct >= 65
                                        ? " progress-fill--warn"
                                        : ""
                                  }`}
                                  style={{ width: `${utilPct}%` }}
                                />
                              </div>
                              <div
                                className="num"
                                style={{ fontSize: 12, color: "#6B7280", marginTop: 4 }}
                              >
                                总额度 {formatMinor(limit)}
                              </div>
                            </>
                          )}
                        </div>

                        {/* Col 4: Nearest due cycle */}
                        <div>
                          <div style={{ fontSize: 12, color: "#6B7280" }}>最近一期应还</div>
                          {nextCycle ? (
                            <>
                              <div
                                className="num"
                                style={{
                                  fontSize: 14,
                                  fontWeight: 600,
                                  marginTop: 2,
                                  color: nextCycle.is_overdue ? "#C23B2B" : "#1F2937",
                                }}
                              >
                                {formatMinor(nextCycle.remaining_minor)}
                              </div>
                              <div
                                className="num"
                                style={{
                                  fontSize: 12,
                                  marginTop: 2,
                                  color: nextCycle.is_overdue
                                    ? "#C23B2B"
                                    : daysBetweenIsoDates(todayIso, nextCycle.due_date) <= 14
                                      ? "#B45309"
                                      : "#6B7280",
                                }}
                              >
                                还款日 {nextCycle.due_date}
                                {openCycles.length > 1 ? ` · 共 ${openCycles.length} 期未结` : ""}
                              </div>
                            </>
                          ) : (
                            <div style={{ fontSize: 13, color: "#6B7280", marginTop: 4 }}>
                              暂无未结清固定账单
                            </div>
                          )}
                        </div>

                        {/* Col 5: Chevron */}
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <span
                            className="badge badge--neutral num"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigate("/ledger", { account_id: acc.id });
                            }}
                            title="前往账本流水查看该卡全部交易"
                          >
                            流水
                          </span>
                          {openCycles.length > 0 &&
                            (expanded ? (
                              <ChevronDown size={17} color="#6B7280" />
                            ) : (
                              <ChevronRight size={17} color="#6B7280" />
                            ))}
                        </div>
                      </button>

                      {expanded && openCycles.length > 0 && (
                        <div className="credit-cycles-panel">
                          <div className="credit-cycles-header">
                            <span>未结清账期构成（共 {openCycles.length} 期）</span>
                            <span style={{ fontWeight: 400, color: "#6B7280" }}>
                              点击任意账期查看该期逐笔交易明细
                            </span>
                          </div>
                          <div className="table-scroll">
                            <table className="data-table">
                              <thead>
                                <tr>
                                  <th>账期区间</th>
                                  <th>出账 / 还款日</th>
                                  <th className="col-right">消费</th>
                                  <th className="col-right">期初</th>
                                  <th className="col-right">分期本金</th>
                                  <th className="col-right">分期费用</th>
                                  <th className="col-right">应还总额</th>
                                  <th className="col-right">已还</th>
                                  <th className="col-right">待还</th>
                                  <th>状态</th>
                                </tr>
                              </thead>
                              <tbody>
                                {openCycles.map((cycle) => (
                                  <tr
                                    key={cycle.cycle_id}
                                    className="row-clickable"
                                    onClick={() =>
                                      setActiveCycleDrawer({ account: acc, cycle })
                                    }
                                  >
                                    <td className="col-nowrap num">
                                      {formatDateShort(cycle.period_start)} ~{" "}
                                      {formatDateShort(cycle.period_end)}
                                    </td>
                                    <td className="col-nowrap num">
                                      <span>出 {formatDateShort(cycle.statement_date)}</span>
                                      <span style={{ color: "#9CA3AF", margin: "0 4px" }}>/</span>
                                      <span
                                        style={{
                                          color: cycle.is_overdue ? "#C23B2B" : "#1F2937",
                                          fontWeight: cycle.is_overdue ? 600 : 500,
                                        }}
                                      >
                                        还 {formatDateShort(cycle.due_date)}
                                      </span>
                                    </td>
                                    <td className="col-right num">
                                      {formatMinor(cycle.purchase_minor, { dashZero: true })}
                                    </td>
                                    <td className="col-right num">
                                      {formatMinor(cycle.opening_minor, { dashZero: true })}
                                    </td>
                                    <td className="col-right num">
                                      {formatMinor(cycle.installment_principal_minor, {
                                        dashZero: true,
                                      })}
                                    </td>
                                    <td className="col-right num">
                                      {formatMinor(cycle.installment_fee_minor, { dashZero: true })}
                                    </td>
                                    <td className="col-right num" style={{ fontWeight: 600 }}>
                                      {formatMinor(cycle.amount_due_minor)}
                                    </td>
                                    <td className="col-right num" style={{ color: "#157347" }}>
                                      {formatMinor(cycle.repaid_minor, { dashZero: true })}
                                    </td>
                                    <td
                                      className={`col-right num ${
                                        cycle.is_overdue ? "amount-danger" : "amount-expense"
                                      }`}
                                    >
                                      {formatMinor(cycle.remaining_minor)}
                                    </td>
                                    <td className="col-nowrap">
                                      <span className={cycleBadgeClass(cycle)}>
                                        {cycle.is_overdue
                                          ? "已逾期"
                                          : (CREDIT_CYCLE_STATUS_LABELS[cycle.status] ??
                                            cycle.status)}
                                      </span>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 2: Installments */}
      {activeTab === "installments" && (
        <div className="page-stack">
          <section className="card">
            <div className="card-header">
              <div className="card-title-group">
                <h2 className="card-title">未来按月分期本息负债</h2>
                <span className="card-subtitle">
                  汇总所有信用账户尚未入账的计划分期本金与手续费
                </span>
              </div>
              <div className="chart-legend-bar">
                <span className="legend-item">
                  <span className="legend-swatch" style={{ background: "#16654A" }} />
                  本金
                </span>
                <span className="legend-item">
                  <span className="legend-swatch" style={{ background: "#B45309" }} />
                  手续费
                </span>
                <span className="badge badge--neutral num">
                  总计 {formatMinor(core.liabilities.total_future_scheduled_gross_minor)}
                </span>
              </div>
            </div>
            <div className="card-body">
              <Suspense
                fallback={<div className="skeleton" style={{ height: 260, width: "100%" }} />}
              >
                <InstallmentLiabilitiesChart groups={core.liabilities.groups} />
              </Suspense>
            </div>
            {core.liabilities.groups.length > 0 && (
              <div className="table-scroll" style={{ borderTop: "1px solid #EEF1EE" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>月份</th>
                      <th className="col-right">待出账期数</th>
                      <th className="col-right">计划本金</th>
                      <th className="col-right">计划手续费</th>
                      <th className="col-right">当月合计</th>
                      <th>涉及分期计划</th>
                    </tr>
                  </thead>
                  <tbody>
                    {core.liabilities.groups.map((group) => (
                      <tr key={group.month}>
                        <td className="col-nowrap num" style={{ fontWeight: 600 }}>
                          {formatMonthZh(group.month)}
                        </td>
                        <td className="col-right num">{group.period_count} 期</td>
                        <td className="col-right num">
                          {formatMinor(group.principal_scheduled_gross_minor)}
                        </td>
                        <td className="col-right num">
                          {formatMinor(group.fee_scheduled_gross_minor, { dashZero: true })}
                        </td>
                        <td className="col-right num amount-expense">
                          {formatMinor(group.total_scheduled_gross_minor)}
                        </td>
                        <td style={{ color: "#4B5563" }}>
                          {group.plans.map((p) => p.title).join("、") || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-header">
              <div className="card-title-group">
                <h2 className="card-title">分期计划列表</h2>
                <span className="card-subtitle">点击任意计划展开查看逐期还款计划表</span>
              </div>
              <div className="segmented" role="tablist" aria-label="分期状态筛选">
                {(
                  [
                    { value: "", label: "全部" },
                    { value: "active", label: "进行中" },
                    { value: "completed", label: "已完成" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value || "all"}
                    type="button"
                    role="tab"
                    aria-selected={planStatusFilter === opt.value}
                    className={`segmented-btn${
                      planStatusFilter === opt.value ? " segmented-btn--active" : ""
                    }`}
                    onClick={() => setPlanStatusFilter(opt.value)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            {plansLoading ? (
              <div className="card-body">
                <div className="skeleton" style={{ height: 140, width: "100%" }} />
              </div>
            ) : plansError ? (
              <div className="card-body">
                <div className="login-alert login-alert--error" style={{ marginBottom: 0 }}>
                  <AlertCircle size={16} />
                  <span>{plansError}</span>
                </div>
              </div>
            ) : plans.length === 0 ? (
              <div className="empty-state" style={{ minHeight: 160 }}>
                <div className="empty-state-title">暂无分期计划</div>
                <div className="empty-state-sub">当前筛选条件下没有对应的分期计划</div>
              </div>
            ) : (
              <div>
                {plans.map((plan) => {
                  const isOpen = Boolean(expandedPlanIds[plan.id]);
                  const detailed = planDetailMap[plan.id] ?? plan;
                  const periods = detailed.periods ?? [];
                  const isDetailLoading = Boolean(planDetailLoading[plan.id]);
                  const completedCount = plan.cycle_settled_count;
                  const pct =
                    plan.installment_count > 0
                      ? Math.min(100, Math.round((completedCount / plan.installment_count) * 100))
                      : 0;
                  return (
                    <div
                      key={plan.id}
                      style={{ borderBottom: "1px solid #EEF1EE" }}
                    >
                      <button
                        type="button"
                        className="credit-account-summary"
                        onClick={() => handleTogglePlan(plan)}
                      >
                        <div style={{ minWidth: 0 }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 14.5, fontWeight: 600 }}>{plan.title}</span>
                            <span className={installmentStatusBadge(plan.status)}>
                              {INSTALLMENT_PLAN_STATUS_LABELS[plan.status] ?? plan.status}
                            </span>
                          </div>
                          <div style={{ fontSize: 12, color: "#6B7280", marginTop: 4 }}>
                            {accountNameMap.get(plan.credit_account_id) ?? "信用账户"} · 起始账单日{" "}
                            {plan.start_statement_date}
                          </div>
                        </div>

                        <div>
                          <div style={{ fontSize: 12, color: "#6B7280" }}>分期总额（本+息）</div>
                          <div className="num" style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>
                            {formatMinor(plan.total_financed_minor)}
                          </div>
                          <div className="num" style={{ fontSize: 12, color: "#6B7280" }}>
                            本金 {formatMinor(plan.principal_minor)} / 费用{" "}
                            {formatMinor(plan.fee_minor)}
                          </div>
                        </div>

                        <div>
                          <div
                            style={{
                              display: "flex",
                              justifyContent: "space-between",
                              fontSize: 12,
                              color: "#6B7280",
                              marginBottom: 5,
                            }}
                          >
                            <span>期数进度</span>
                            <span className="num">
                              已结 {completedCount} / {plan.installment_count} 期（待出{" "}
                              {plan.future_count}）
                            </span>
                          </div>
                          <div className="progress-track">
                            <div className="progress-fill" style={{ width: `${pct}%` }} />
                          </div>
                        </div>

                        <div>
                          <div style={{ fontSize: 12, color: "#6B7280" }}>剩余未入账额</div>
                          <div className="num" style={{ fontSize: 15, fontWeight: 600, marginTop: 2 }}>
                            {formatMinor(plan.future_scheduled_gross_minor)}
                          </div>
                          {plan.next_period && (
                            <div className="num" style={{ fontSize: 12, color: "#6B7280" }}>
                              下期第 {plan.next_period.sequence} 期 ·{" "}
                              {formatDateShort(plan.next_period.due_date)} 应还{" "}
                              {formatMinor(plan.next_period.amount_due_minor)}
                            </div>
                          )}
                        </div>

                        <div>
                          {isOpen ? (
                            <ChevronDown size={17} color="#6B7280" />
                          ) : (
                            <ChevronRight size={17} color="#6B7280" />
                          )}
                        </div>
                      </button>

                      {isOpen && (
                        <div className="credit-cycles-panel">
                          {isDetailLoading ? (
                            <div style={{ padding: 18, display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "#6B7280" }}>
                              <Loader2 size={15} className="spin" />
                              <span>正在加载逐期明细…</span>
                            </div>
                          ) : periods.length === 0 ? (
                            <div style={{ padding: 16, fontSize: 13, color: "#6B7280" }}>
                              暂无逐期数据
                            </div>
                          ) : (
                            <div className="table-scroll">
                              <table className="data-table">
                                <thead>
                                  <tr>
                                    <th>期次</th>
                                    <th>账单日</th>
                                    <th>还款日</th>
                                    <th className="col-right">本金</th>
                                    <th className="col-right">手续费</th>
                                    <th className="col-right">当期应还</th>
                                    <th>状态</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {periods.map((period) => (
                                    <tr key={period.id}>
                                      <td className="col-nowrap num" style={{ fontWeight: 500 }}>
                                        第 {period.sequence} / {plan.installment_count} 期
                                      </td>
                                      <td className="col-nowrap num">
                                        {period.effective_statement_date}
                                      </td>
                                      <td className="col-nowrap num">{period.due_date}</td>
                                      <td className="col-right num">
                                        {formatMinor(period.principal_minor)}
                                      </td>
                                      <td className="col-right num">
                                        {formatMinor(period.fee_minor, { dashZero: true })}
                                      </td>
                                      <td className="col-right num" style={{ fontWeight: 600 }}>
                                        {formatMinor(period.amount_due_minor)}
                                      </td>
                                      <td className="col-nowrap">
                                        <span className={periodStatusBadge(period.status)}>
                                          {INSTALLMENT_PERIOD_STATUS_LABELS[period.status] ??
                                            period.status}
                                        </span>
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}

                {plansNextCursor && (
                  <div className="table-footer">
                    <span>已加载 {plans.length} 条分期计划</span>
                    <button
                      type="button"
                      className="ghost-btn"
                      disabled={plansLoadingMore}
                      onClick={handleLoadMorePlans}
                    >
                      {plansLoadingMore && <Loader2 size={14} className="spin" />}
                      <span>加载更多</span>
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 3: Reimbursements */}
      {activeTab === "reimbursements" && (
        <div className="page-stack">
          <div className="toolbar-card">
            <div className="segmented" role="tablist" aria-label="报销单状态筛选">
              {(
                [
                  { value: "", label: "全部" },
                  { value: "pending", label: "待回款" },
                  { value: "partial_received", label: "部分回款" },
                  { value: "received", label: "已结清" },
                  { value: "draft", label: "草稿" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.value || "all"}
                  type="button"
                  role="tab"
                  aria-selected={reimbStatus === opt.value}
                  className={`segmented-btn${
                    reimbStatus === opt.value ? " segmented-btn--active" : ""
                  }`}
                  onClick={() => setReimbStatus(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <form
              className="toolbar-group"
              onSubmit={(e) => {
                e.preventDefault();
                setReimbQueryApplied(reimbQueryInput);
              }}
            >
              <div className="toolbar-search">
                <Search size={14} className="toolbar-search-icon" />
                <input
                  type="text"
                  className="toolbar-input"
                  placeholder="搜索报销标题或对手方…"
                  value={reimbQueryInput}
                  onChange={(e) => setReimbQueryInput(e.target.value)}
                />
              </div>
              <button type="submit" className="ghost-btn">
                筛选
              </button>
              {(reimbStatus || reimbQueryApplied) && (
                <button
                  type="button"
                  className="ghost-btn"
                  onClick={() => {
                    setReimbStatus("");
                    setReimbQueryInput("");
                    setReimbQueryApplied("");
                  }}
                >
                  重置
                </button>
              )}
            </form>
          </div>

          {claimsLoading ? (
            <div className="card" style={{ padding: 20 }}>
              <div className="skeleton" style={{ height: 150, width: "100%" }} />
            </div>
          ) : claimsError ? (
            <div className="login-alert login-alert--error">
              <AlertCircle size={16} />
              <span>{claimsError}</span>
            </div>
          ) : claims.length === 0 ? (
            <div className="card">
              <div className="empty-state" style={{ minHeight: 200 }}>
                <div className="empty-state-title">暂无匹配的报销单</div>
                <div className="empty-state-sub">可尝试切换状态标签或清空关键词</div>
              </div>
            </div>
          ) : (
            <div className="reimb-list">
              {claims.map((claim) => {
                const progressPct =
                  claim.total_claimed_minor > 0
                    ? Math.min(
                        100,
                        Math.round((claim.received_minor / claim.total_claimed_minor) * 100),
                      )
                    : 0;
                return (
                  <article key={claim.id} className="reimb-card">
                    <div className="reimb-card-top">
                      <div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <h3 style={{ margin: 0, fontSize: 15.5, fontWeight: 600 }}>
                            {claim.title}
                          </h3>
                          <span className={reimbursementBadgeClass(claim.status)}>
                            {REIMBURSEMENT_STATUS_LABELS[claim.status] ?? claim.status}
                          </span>
                        </div>
                        <div style={{ fontSize: 12.5, color: "#6B7280", marginTop: 4 }}>
                          对手方：{claim.counterparty_name} · 预计回款日：
                          {claim.expected_date ?? "未设定"}
                          {claim.note ? ` · ${claim.note}` : ""}
                        </div>
                      </div>
                      <span className="badge badge--neutral num">
                        已回款 {formatSharePercent(claim.received_minor, claim.total_claimed_minor)}
                      </span>
                    </div>

                    <div className="progress-track">
                      <div className="progress-fill" style={{ width: `${progressPct}%` }} />
                    </div>

                    <div className="reimb-metrics">
                      <div>
                        <div className="reimb-metric-label">申报总额</div>
                        <div className="reimb-metric-value num">
                          {formatMinor(claim.total_claimed_minor)}
                        </div>
                      </div>
                      <div>
                        <div className="reimb-metric-label">已回款</div>
                        <div className="reimb-metric-value num" style={{ color: "#157347" }}>
                          {formatMinor(claim.received_minor)}
                        </div>
                      </div>
                      <div>
                        <div className="reimb-metric-label">待回款</div>
                        <div
                          className="reimb-metric-value num"
                          style={{
                            color: claim.outstanding_minor > 0 ? "#B45309" : "#6B7280",
                          }}
                        >
                          {formatMinor(claim.outstanding_minor)}
                        </div>
                      </div>
                    </div>

                    {claim.expenses && claim.expenses.length > 0 && (
                      <div className="reimb-expenses">
                        <div style={{ fontSize: 12, fontWeight: 600, color: "#6B7280" }}>
                          关联消费（{claim.expenses.length} 笔，点击跳转账本流水）
                        </div>
                        {claim.expenses.map((exp) => (
                          <button
                            key={exp.id}
                            type="button"
                            className="reimb-expense-row"
                            onClick={() => navigate("/ledger", { query: exp.expense_title })}
                          >
                            <span style={{ fontWeight: 500 }}>{exp.expense_title}</span>
                            <span className="num" style={{ color: "#4B5563" }}>
                              申报 {formatMinor(exp.amount_minor)}
                              <span style={{ color: "#9CA3AF", margin: "0 6px" }}>·</span>
                              原消费 {formatMinor(exp.expense_amount_minor)}
                              {exp.outstanding_minor > 0 && (
                                <span style={{ color: "#B45309", marginLeft: 8 }}>
                                  待回 {formatMinor(exp.outstanding_minor)}
                                </span>
                              )}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </article>
                );
              })}

              {claimsNextCursor && (
                <div className="card">
                  <div className="table-footer">
                    <span>已加载 {claims.length} 条报销单</span>
                    <button
                      type="button"
                      className="ghost-btn"
                      disabled={claimsLoadingMore}
                      onClick={handleLoadMoreClaims}
                    >
                      {claimsLoadingMore && <Loader2 size={14} className="spin" />}
                      <span>加载更多</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Credit Cycle Transactions Drawer */}
      <Drawer
        open={activeCycleDrawer !== null}
        width={520}
        title={
          activeCycleDrawer
            ? `${activeCycleDrawer.account.name} · 账期明细`
            : "账期明细"
        }
        subtitle={
          activeCycleDrawer
            ? `${activeCycleDrawer.cycle.period_start} ~ ${activeCycleDrawer.cycle.period_end} · 还款日 ${activeCycleDrawer.cycle.due_date}`
            : undefined
        }
        onClose={() => setActiveCycleDrawer(null)}
      >
        {activeCycleDrawer && (
          <>
            <div className="reimb-metrics">
              <div>
                <div className="reimb-metric-label">本期应还</div>
                <div className="reimb-metric-value num">
                  {formatMinor(activeCycleDrawer.cycle.amount_due_minor)}
                </div>
              </div>
              <div>
                <div className="reimb-metric-label">已还金额</div>
                <div className="reimb-metric-value num" style={{ color: "#157347" }}>
                  {formatMinor(activeCycleDrawer.cycle.repaid_minor)}
                </div>
              </div>
              <div>
                <div className="reimb-metric-label">剩余待还</div>
                <div
                  className="reimb-metric-value num"
                  style={{
                    color: activeCycleDrawer.cycle.is_overdue ? "#C23B2B" : "#1F2937",
                  }}
                >
                  {formatMinor(activeCycleDrawer.cycle.remaining_minor)}
                </div>
              </div>
            </div>

            {cycleTxLoading ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {Array.from({ length: 5 }, (_, idx) => (
                  <div key={idx} className="skeleton" style={{ height: 48, width: "100%" }} />
                ))}
              </div>
            ) : cycleTxError ? (
              <div className="login-alert login-alert--error">
                <AlertCircle size={16} />
                <span>{cycleTxError}</span>
              </div>
            ) : cycleTxItems.length === 0 ? (
              <div className="empty-state">
                <div className="empty-state-title">该账期暂无逐笔交易记录</div>
                <div className="empty-state-sub">可能为期初欠款结转或分期计划入账</div>
              </div>
            ) : (
              <div className="card" style={{ overflow: "hidden" }}>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th>标题 / 分类</th>
                        <th>类型</th>
                        <th className="col-right">金额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {cycleTxItems.map((tx) => {
                        const cat = tx.category_id ? categoryMap.get(tx.category_id) : null;
                        const isCreditInflow =
                          tx.kind === "repayment" ||
                          tx.kind === "credit_principal_waiver" ||
                          tx.kind === "credit_fee_refund";
                        return (
                          <tr
                            key={tx.id}
                            className="row-clickable"
                            onClick={() => {
                              setActiveCycleDrawer(null);
                              navigate("/ledger", {
                                account_id: activeCycleDrawer.account.id,
                                query: tx.title,
                              });
                            }}
                          >
                            <td className="col-nowrap num" style={{ color: "#6B7280" }}>
                              {formatDateShort(tx.business_date)}
                            </td>
                            <td>
                              <div className="cell-primary">{tx.title}</div>
                              {cat && (
                                <div
                                  className="cell-sub"
                                  style={{ display: "flex", alignItems: "center", gap: 5 }}
                                >
                                  <span
                                    className="category-color-dot"
                                    style={{ width: 8, height: 8, background: cat.color }}
                                  />
                                  <span>{cat.name}</span>
                                </div>
                              )}
                            </td>
                            <td className="col-nowrap">
                              <span className="badge badge--neutral">
                                {labelTransactionKind(tx.kind)}
                              </span>
                            </td>
                            <td
                              className={`col-right num ${
                                isCreditInflow ? "amount-income" : "amount-expense"
                              }`}
                            >
                              {isCreditInflow ? "−" : ""}
                              {formatMinor(tx.amount_minor)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {cycleTxNextCursor && (
                  <div className="table-footer">
                    <span>已显示 {cycleTxItems.length} 笔</span>
                    <button
                      type="button"
                      className="ghost-btn"
                      disabled={cycleTxLoadingMore}
                      onClick={handleLoadMoreCycleTx}
                    >
                      {cycleTxLoadingMore && <Loader2 size={14} className="spin" />}
                      <span>加载更多</span>
                    </button>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </Drawer>
    </div>
  );
}
