import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Loader2,
  Receipt,
  RefreshCw,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { McpClientError, type FiscalMcpClient } from "../api/mcpClient";
import type {
  CategoryItem,
  MonthlyTrendResponse,
  PeriodReportDrillDownItemV2,
  PeriodReportV2,
  ReportPeriodKind,
  SpendingBasis,
} from "../api/types";
import type { CategorySlice } from "../components/CategoryDonutChart";
import { Drawer } from "../components/Drawer";
import { downloadBase64Csv } from "../lib/download";
import {
  daysElapsedInPeriod,
  formatDateShort,
  formatMinor,
  formatMonthZh,
  formatRatePercent,
  formatSharePercent,
  safeCategoryColor,
  shanghaiCurrentMonth,
  shanghaiCurrentYear,
  shanghaiToday,
} from "../lib/format";
import {
  ACCOUNT_KIND_LABELS,
  labelTransactionKind,
  shiftMonth,
  shiftYear,
} from "../lib/labels";
import { navigate } from "../router";

const DailySpendingChart = lazy(() =>
  import("../components/DailySpendingChart").then((m) => ({ default: m.DailySpendingChart })),
);
const MonthlyTrendChart = lazy(() =>
  import("../components/MonthlyTrendChart").then((m) => ({ default: m.MonthlyTrendChart })),
);
const CategoryDonutChart = lazy(() =>
  import("../components/CategoryDonutChart").then((m) => ({ default: m.CategoryDonutChart })),
);

interface ReportsPageProps {
  client: FiscalMcpClient;
  params: URLSearchParams;
  refreshEpoch: number;
  onLoadingChange?: (loading: boolean) => void;
}

type DrillTarget =
  | { kind: "category"; id: string; name: string; color: string }
  | { kind: "merchant"; id: string; name: string };

interface DrillRow {
  id: string;
  businessDate: string;
  title: string;
  kind: string;
  accountName: string;
  categoryName: string | null;
  netMinor: number;
  personalMinor: number;
  status: string;
}

function resolveMode(raw: string | null): ReportPeriodKind {
  return raw === "year" ? "year" : "month";
}

function resolvePeriod(mode: ReportPeriodKind, raw: string | null): string {
  if (mode === "year") {
    if (raw && /^\d{4}$/.test(raw)) return raw;
    if (raw && /^\d{4}-\d{2}$/.test(raw)) return raw.slice(0, 4);
    return shanghaiCurrentYear();
  }
  if (raw && /^\d{4}-(0[1-9]|1[0-2])$/.test(raw)) return raw;
  return shanghaiCurrentMonth();
}

export function ReportsPage({
  client,
  params,
  refreshEpoch,
  onLoadingChange,
}: ReportsPageProps) {
  const mode = resolveMode(params.get("mode"));
  const period = resolvePeriod(mode, params.get("period"));
  const currentKey = `${mode}:${period}`;
  const todayIso = shanghaiToday();
  const currentYearNum = Number(shanghaiCurrentYear());
  const requestSeqRef = useRef(0);

  const [basis, setBasis] = useState<SpendingBasis>("net");
  const [loadedState, setLoadedState] = useState<{
    key: string;
    report: PeriodReportV2;
    yearTrend: MonthlyTrendResponse | null;
  } | null>(null);
  const [categories, setCategories] = useState<CategoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState<{ key: string; message: string } | null>(null);
  const [retryToken, setRetryToken] = useState(0);

  const isCurrentPeriodLoaded =
    loadedState !== null &&
    loadedState.key === currentKey &&
    loadedState.report.meta.period_kind === mode &&
    loadedState.report.meta.period === period;
  const activeReport = isCurrentPeriodLoaded ? loadedState.report : null;
  const activeYearTrend = isCurrentPeriodLoaded ? loadedState.yearTrend : null;
  const activeError = errorState !== null && errorState.key === currentKey ? errorState.message : null;

  // CSV export state
  const [exporting, setExporting] = useState(false);
  const [toast, setToast] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  // Drill-down drawer state
  const [drillTarget, setDrillTarget] = useState<DrillTarget | null>(null);
  const [drillRows, setDrillRows] = useState<DrillRow[]>([]);
  const [drillNextCursor, setDrillNextCursor] = useState<string | null>(null);
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillLoadingMore, setDrillLoadingMore] = useState(false);
  const [drillError, setDrillError] = useState<string | null>(null);
  const [drillRevisionStale, setDrillRevisionStale] = useState(false);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    let cancelled = false;
    const seq = ++requestSeqRef.current;
    const isStale = () => cancelled || requestSeqRef.current !== seq;
    const bypass = refreshEpoch > 0 || retryToken > 0;
    setLoading(true);
    setErrorState(null);
    setDrillTarget(null);
    onLoadingChange?.(true);

    const reportPromise =
      mode === "month"
        ? client.getMonthlyReport(period, bypass)
        : client.getYearlyReport(period, bypass);

    const trendPromise =
      mode === "year"
        ? client.getMonthlyTrend(12, `${period}-12`, bypass)
        : Promise.resolve(null);

    Promise.all([
      reportPromise,
      trendPromise,
      client.listCategories({ include_archived: true }, bypass),
    ])
      .then(([rep, trendRes, catsRes]) => {
        if (isStale()) return;
        setLoadedState({ key: currentKey, report: rep, yearTrend: trendRes });
        setCategories(catsRes.items ?? []);
      })
      .catch((err) => {
        if (isStale()) return;
        setErrorState({
          key: currentKey,
          message: err instanceof Error ? err.message : "加载收支报告失败。",
        });
      })
      .finally(() => {
        if (isStale()) return;
        setLoading(false);
        onLoadingChange?.(false);
      });

    return () => {
      cancelled = true;
    };
  }, [client, currentKey, mode, period, refreshEpoch, retryToken, onLoadingChange]);

  const mapDrillItems = (items: PeriodReportDrillDownItemV2[]): DrillRow[] =>
    items.map((item) => ({
      id: item.transaction_id,
      businessDate: item.business_date,
      title: item.title,
      kind: item.kind,
      accountName: item.account_name ?? "—",
      categoryName: item.category_name,
      netMinor: item.net_consumption_minor,
      personalMinor: item.personal_realized_minor,
      status: item.status,
    }));

  // Fetch same-revision drill-down transactions when drawer target opens
  useEffect(() => {
    if (!drillTarget || !activeReport) return;
    let cancelled = false;
    setDrillLoading(true);
    setDrillError(null);
    setDrillRevisionStale(false);
    setDrillRows([]);
    setDrillNextCursor(null);

    const run = async () => {
      const page = await client.getPeriodDrillDown({
        period_kind: mode,
        period,
        expected_data_revision: activeReport.meta.data_revision,
        category_id: drillTarget.kind === "category" ? drillTarget.id : undefined,
        merchant_id: drillTarget.kind === "merchant" ? drillTarget.id : undefined,
        limit: 50,
      });
      if (cancelled) return;
      setDrillRows(mapDrillItems(page.items ?? []));
      setDrillNextCursor(page.next_cursor ?? null);
    };

    run()
      .catch((err) => {
        if (cancelled) return;
        const isConflict =
          err instanceof McpClientError &&
          (err.status === 409 ||
            err.code.includes("revision") ||
            (err.details && err.details.http_status === 409));
        if (isConflict) {
          setDrillRevisionStale(true);
          setDrillError("账本数据版本已更新，当前报告版本已过期，请刷新报告后再下钻。");
        } else {
          setDrillError(err instanceof Error ? err.message : "加载下钻明细失败。");
        }
      })
      .finally(() => {
        if (!cancelled) setDrillLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [drillTarget, activeReport, mode, period, client]);

  const handleLoadMoreDrill = useCallback(async () => {
    if (!drillTarget || !activeReport || !drillNextCursor || drillLoadingMore) return;
    setDrillLoadingMore(true);
    try {
      const page = await client.getPeriodDrillDown({
        period_kind: mode,
        period,
        expected_data_revision: activeReport.meta.data_revision,
        category_id: drillTarget.kind === "category" ? drillTarget.id : undefined,
        merchant_id: drillTarget.kind === "merchant" ? drillTarget.id : undefined,
        cursor: drillNextCursor,
        limit: 50,
      });
      setDrillRows((prev) => [...prev, ...mapDrillItems(page.items ?? [])]);
      setDrillNextCursor(page.next_cursor ?? null);
    } catch (err) {
      setDrillError(err instanceof Error ? err.message : "加载更多明细失败。");
    } finally {
      setDrillLoadingMore(false);
    }
  }, [client, drillLoadingMore, drillNextCursor, drillTarget, mode, period, activeReport]);

  const categoryColorMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of categories) {
      map.set(c.id, safeCategoryColor(c.color_hex));
    }
    return map;
  }, [categories]);

  const categorySlices = useMemo<{
    slices: CategorySlice[];
    positiveSlices: CategorySlice[];
    totalMinor: number;
    positiveTotalMinor: number;
    negativeAbsTotalMinor: number;
  }>(() => {
    if (!activeReport) {
      return {
        slices: [],
        positiveSlices: [],
        totalMinor: 0,
        positiveTotalMinor: 0,
        negativeAbsTotalMinor: 0,
      };
    }
    const slices: CategorySlice[] = activeReport.categories
      .map((c) => ({
        categoryId: c.category_id,
        name: c.category_name || "未分类",
        amountMinor: basis === "net" ? c.net_consumption_minor : c.personal_realized_minor,
        count: c.transaction_count,
        color: c.category_id ? (categoryColorMap.get(c.category_id) ?? "#64748B") : "#94A3B8",
      }))
      .filter((s) => s.amountMinor !== 0)
      .sort((a, b) => b.amountMinor - a.amountMinor);

    const positiveSlices = slices.filter((s) => s.amountMinor > 0);
    const totalMinor = slices.reduce((sum, s) => sum + s.amountMinor, 0);
    const positiveTotalMinor = positiveSlices.reduce((sum, s) => sum + s.amountMinor, 0);
    const negativeAbsTotalMinor = slices.reduce(
      (sum, s) => (s.amountMinor < 0 ? sum + Math.abs(s.amountMinor) : sum),
      0,
    );
    return { slices, positiveSlices, totalMinor, positiveTotalMinor, negativeAbsTotalMinor };
  }, [activeReport, basis, categoryColorMap]);

  const topMerchants = useMemo(() => {
    if (!activeReport) return { rows: [], maxMinor: 0 };
    const rows = [...activeReport.merchants]
      .filter((m) => m.net_consumption_minor > 0)
      .sort((a, b) => b.net_consumption_minor - a.net_consumption_minor)
      .slice(0, 12);
    const maxMinor = rows[0]?.net_consumption_minor ?? 0;
    return { rows, maxMinor };
  }, [activeReport]);

  const handleSelectCategory = useCallback(
    (slice: CategorySlice) => {
      if (!activeReport) return;
      if (!slice.categoryId) {
        navigate("/ledger", {
          classification: "uncategorized",
          date_from: activeReport.meta.date_from,
          date_to: activeReport.meta.date_to,
        });
        return;
      }
      setDrillTarget({
        kind: "category",
        id: slice.categoryId,
        name: slice.name,
        color: slice.color,
      });
    },
    [activeReport],
  );

  const handleModeChange = (nextMode: ReportPeriodKind) => {
    if (nextMode === mode) return;
    if (nextMode === "year") {
      navigate("/reports", { mode: "year", period: period.slice(0, 4) });
    } else {
      const targetMonth =
        period === shanghaiCurrentYear() ? shanghaiCurrentMonth() : `${period}-12`;
      navigate("/reports", { mode: "month", period: targetMonth });
    }
  };

  const handlePeriodStep = (delta: number) => {
    const nextPeriod = mode === "month" ? shiftMonth(period, delta) : shiftYear(period, delta);
    navigate("/reports", { mode, period: nextPeriod });
  };

  const handleExportCsv = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const res = await client.exportReport(mode, period);
      const filename =
        mode === "month" ? `fiscal-monthly-${period}.csv` : `fiscal-yearly-${period}.csv`;
      downloadBase64Csv(res.content_base64, filename);
      setToast({ kind: "ok", text: `已导出 ${filename}` });
    } catch (err) {
      setToast({
        kind: "error",
        text: err instanceof Error ? err.message : "导出报告 CSV 失败。",
      });
    } finally {
      setExporting(false);
    }
  };

  const openDrillInLedger = () => {
    if (!drillTarget || !activeReport) return;
    setDrillTarget(null);
    if (drillTarget.kind === "category") {
      navigate("/ledger", {
        date_from: activeReport.meta.date_from,
        date_to: activeReport.meta.date_to,
        category_id: drillTarget.id,
      });
      return;
    }
    navigate("/ledger", {
      date_from: activeReport.meta.date_from,
      date_to: activeReport.meta.date_to,
      query: drillTarget.name,
    });
  };

  const yearOptions = Array.from({ length: 8 }, (_, idx) => String(currentYearNum + 1 - idx));
  if (!yearOptions.includes(period.slice(0, 4))) {
    yearOptions.push(period.slice(0, 4));
    yearOptions.sort((a, b) => b.localeCompare(a));
  }

  const periodLabel = mode === "month" ? formatMonthZh(period) : `${period} 年`;

  return (
    <div className="page-stack">
      {/* Control Toolbar */}
      <div className="toolbar-card">
        <div className="toolbar-group">
          <div className="segmented" role="tablist" aria-label="报告周期类型">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "month"}
              className={`segmented-btn${mode === "month" ? " segmented-btn--active" : ""}`}
              onClick={() => handleModeChange("month")}
            >
              月报
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "year"}
              className={`segmented-btn${mode === "year" ? " segmented-btn--active" : ""}`}
              onClick={() => handleModeChange("year")}
            >
              年报
            </button>
          </div>

          <div className="toolbar-group" style={{ gap: 6 }}>
            <button
              type="button"
              className="icon-btn"
              title={mode === "month" ? "上一月" : "上一年"}
              onClick={() => handlePeriodStep(-1)}
            >
              <ChevronLeft size={16} />
            </button>

            {mode === "month" ? (
              <input
                type="month"
                className="toolbar-input num"
                aria-label="选择月份"
                value={period}
                onChange={(e) => {
                  if (/^\d{4}-(0[1-9]|1[0-2])$/.test(e.target.value)) {
                    navigate("/reports", { mode: "month", period: e.target.value });
                  }
                }}
              />
            ) : (
              <select
                className="toolbar-select num"
                aria-label="选择年份"
                value={period}
                onChange={(e) => navigate("/reports", { mode: "year", period: e.target.value })}
              >
                {yearOptions.map((yr) => (
                  <option key={yr} value={yr}>
                    {yr} 年
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              className="icon-btn"
              title={mode === "month" ? "下一月" : "下一年"}
              onClick={() => handlePeriodStep(1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        </div>

        <div className="toolbar-group">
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

          <button
            type="button"
            className="primary-btn"
            style={{ height: 34 }}
            disabled={exporting || !activeReport || loading}
            onClick={handleExportCsv}
          >
            {exporting ? <Loader2 size={14} className="spin" /> : <Download size={14} />}
            <span>导出 {period} CSV</span>
          </button>
        </div>
      </div>

      {/* Loading / Error States */}
      {!activeReport && activeError ? (
        <div className="error-panel" role="alert">
          <div className="error-panel-content">
            <AlertCircle size={20} className="error-panel-icon" />
            <div>
              <h2 className="error-panel-title">无法加载 {periodLabel} 收支报告</h2>
              <p className="error-panel-msg">{activeError}</p>
            </div>
          </div>
          <button type="button" className="primary-btn" onClick={() => setRetryToken((t) => t + 1)}>
            <RefreshCw size={14} />
            <span>重新加载</span>
          </button>
        </div>
      ) : !activeReport ? (
        <div className="page-stack" aria-busy="true" aria-label={`正在加载 ${periodLabel} 收支报告`}>
          <div className="kpi-grid-4">
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="kpi-card">
                <div className="skeleton" style={{ height: 14, width: "44%" }} />
                <div className="skeleton" style={{ height: 28, width: "70%" }} />
                <div className="skeleton" style={{ height: 14, width: "60%" }} />
              </div>
            ))}
          </div>
          <div className="card" style={{ height: 340, padding: 20 }}>
            <div className="skeleton" style={{ height: 18, width: 180, marginBottom: 16 }} />
            <div className="skeleton" style={{ height: 260, width: "100%" }} />
          </div>
        </div>
      ) : (
        (() => {
          const report = activeReport;
          const summary = report.summary;
          const selectedSpendMinor =
            basis === "net" ? summary.net_consumption_minor : summary.personal_realized_minor;
          const alternateSpendMinor =
            basis === "net" ? summary.personal_realized_minor : summary.net_consumption_minor;
          const netSavingsMinor =
            basis === "net"
              ? summary.net_income_expense_minor
              : summary.income_minor - summary.personal_realized_minor;

          const elapsedDays =
            mode === "month"
              ? daysElapsedInPeriod(period, todayIso)
              : period === shanghaiCurrentYear()
                ? Math.max(
                    1,
                    Math.ceil(
                      (Date.parse(todayIso) - Date.parse(`${period}-01-01`)) / 86_400_000,
                    ) + 1,
                  )
                : 365;
          const dailyAvgMinor = Math.round(selectedSpendMinor / Math.max(1, elapsedDays));
          const uncatCount = report.completeness.uncategorized_transaction_count;

          return (
            <>
              {activeError && (
                <div className="error-panel" role="alert">
                  <div className="error-panel-content">
                    <AlertCircle size={20} className="error-panel-icon" />
                    <div>
                      <h2 className="error-panel-title">刷新 {periodLabel} 收支报告失败</h2>
                      <p className="error-panel-msg">
                        {activeError}（下方仍为刷新前已加载的本期间数据）
                      </p>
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
              )}
              {/* 4 Operating KPI Cards */}
              <section className="kpi-grid-4" aria-label="期间经营指标">
                <div className="kpi-card">
                  <div className="kpi-top">
                    <span className="kpi-label">{mode === "month" ? "本月收入" : "本年收入"}</span>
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

                <div className="kpi-card">
                  <div className="kpi-top">
                    <span className="kpi-label">
                      {basis === "net" ? "期间消费（账面）" : "期间消费（个人实付）"}
                    </span>
                    <span className="kpi-icon">
                      <TrendingDown size={16} />
                    </span>
                  </div>
                  <div className="kpi-value num">{formatMinor(selectedSpendMinor)}</div>
                  <div className="kpi-sub">
                    <span className="kpi-sub-text num">
                      {basis === "net" ? "个人实付" : "账面消费"}{" "}
                      {formatMinor(alternateSpendMinor)} · 日均 {formatMinor(dailyAvgMinor)}
                    </span>
                  </div>
                </div>

                <div className="kpi-card">
                  <div className="kpi-top">
                    <span className="kpi-label">期间净结余</span>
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
                  className={`kpi-card${uncatCount > 0 ? " kpi-card--clickable" : ""}`}
                  role={uncatCount > 0 ? "button" : undefined}
                  tabIndex={uncatCount > 0 ? 0 : undefined}
                  onClick={() => {
                    if (uncatCount > 0) {
                      navigate("/ledger", {
                        classification: "uncategorized",
                        date_from: report.meta.date_from,
                        date_to: report.meta.date_to,
                      });
                    }
                  }}
                >
                  <div className="kpi-top">
                    <span className="kpi-label">报销与完整性</span>
                    <span className="kpi-icon">
                      <Receipt size={16} />
                    </span>
                  </div>
                  <div className="kpi-value num">
                    {formatMinor(summary.expected_reimbursement_minor)}
                  </div>
                  <div className="kpi-sub">
                    <span className="kpi-sub-text num">
                      实收 {formatMinor(summary.received_reimbursement_minor)}
                    </span>
                    {uncatCount > 0 ? (
                      <span className="badge badge--warn num">{uncatCount} 笔未分类</span>
                    ) : (
                      <span className="badge badge--income">全部分类</span>
                    )}
                  </div>
                </div>
              </section>

              {/* Trend Chart Card (Daily for Month / 12-Month Combo for Year) */}
              <section className="card">
                <div className="card-header">
                  <div className="card-title-group">
                    <h2 className="card-title">
                      {mode === "month"
                        ? `${periodLabel}逐日消费趋势`
                        : `${periodLabel}逐月收支趋势`}
                    </h2>
                    <span className="card-subtitle num">
                      {report.meta.date_from} 至 {report.meta.date_to} · rev #
                      {report.meta.data_revision}
                      {mode === "year" ? " · 点击柱状条切换至该月月报" : ""}
                    </span>
                  </div>
                  {mode === "month" ? (
                    <div className="chart-legend-bar">
                      <span className="legend-item">
                        <span
                          className="legend-swatch"
                          style={{ background: basis === "net" ? "#334155" : "#16654A" }}
                        />
                        {basis === "net" ? "逐日账面消费" : "逐日个人实付"}
                      </span>
                      <span className="legend-item">
                        <span className="legend-line" style={{ background: "#B45309" }} />
                        日均线
                      </span>
                    </div>
                  ) : (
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
                  )}
                </div>
                <div className="card-body">
                  <Suspense
                    fallback={<div className="skeleton" style={{ height: 280, width: "100%" }} />}
                  >
                    {mode === "month" ? (
                      <DailySpendingChart
                        daily={report.daily}
                        basis={basis}
                        dailyAvgMinor={dailyAvgMinor}
                      />
                    ) : (
                      <MonthlyTrendChart
                        items={activeYearTrend?.items ?? []}
                        basis={basis}
                        onSelectMonth={(m) => navigate("/reports", { mode: "month", period: m })}
                      />
                    )}
                  </Suspense>
                </div>
              </section>

              {/* Two-Column Analysis: Category Donut + Table & Merchant Ranking */}
              <section className="reports-analysis-grid">
                <div className="card">
                  <div className="card-header">
                    <div className="card-title-group">
                      <h2 className="card-title">消费分类构成</h2>
                      <span className="card-subtitle">
                        {basis === "net" ? "账面消费口径" : "个人实付口径"} · 点击分类下钻明细
                      </span>
                    </div>
                    <span
                      className={`badge ${
                        categorySlices.totalMinor < 0 ? "badge--income" : "badge--neutral"
                      } num`}
                    >
                      {categorySlices.slices.length} 类 · {formatMinor(categorySlices.totalMinor)}
                    </span>
                  </div>
                  <div className="card-body">
                    {categorySlices.slices.length === 0 ? (
                      <div className="empty-state" style={{ minHeight: 220 }}>
                        <div className="empty-state-title">本期间暂无分类消费</div>
                      </div>
                    ) : (
                      <div
                        className={
                          categorySlices.positiveSlices.length > 0
                            ? "category-donut-layout"
                            : undefined
                        }
                      >
                        {categorySlices.positiveSlices.length > 0 && (
                          <Suspense
                            fallback={
                              <div
                                className="skeleton"
                                style={{ width: 220, height: 220, borderRadius: 999 }}
                              />
                            }
                          >
                            <CategoryDonutChart
                              slices={categorySlices.positiveSlices}
                              totalMinor={categorySlices.totalMinor}
                              onSelectCategory={handleSelectCategory}
                            />
                          </Suspense>
                        )}

                        <div
                          className="category-list"
                          style={{ maxHeight: 320, overflowY: "auto", paddingRight: 4 }}
                        >
                          {categorySlices.slices.map((slice) => {
                            const isRefundNet = slice.amountMinor < 0;
                            const barBase = Math.max(
                              categorySlices.positiveTotalMinor,
                              categorySlices.negativeAbsTotalMinor,
                              1,
                            );
                            const pct = Math.max(
                              2,
                              Math.min(100, (Math.abs(slice.amountMinor) / barBase) * 100),
                            );
                            return (
                              <button
                                key={slice.categoryId ?? "uncategorized"}
                                type="button"
                                className="category-row"
                                title={
                                  slice.categoryId === null
                                    ? "前往流水页查看该期间未分类交易"
                                    : undefined
                                }
                                onClick={() => handleSelectCategory(slice)}
                              >
                                <div className="category-row-top">
                                  <div className="category-name-wrap">
                                    <span
                                      className="category-color-dot"
                                      style={{ background: isRefundNet ? "#157347" : slice.color }}
                                    />
                                    <span className="category-name">{slice.name}</span>
                                    <span className="category-count num">{slice.count} 笔</span>
                                  </div>
                                  <div className="category-figures num">
                                    <span
                                      className={`category-amount${
                                        isRefundNet ? " amount-income" : ""
                                      }`}
                                    >
                                      {formatMinor(slice.amountMinor)}
                                    </span>
                                    <span
                                      className="category-share"
                                      style={isRefundNet ? { color: "#157347" } : undefined}
                                    >
                                      {isRefundNet
                                        ? "退款净额"
                                        : formatSharePercent(
                                            slice.amountMinor,
                                            categorySlices.positiveTotalMinor,
                                          )}
                                    </span>
                                  </div>
                                </div>
                                <div className="category-bar-track">
                                  <div
                                    className="category-bar-fill"
                                    style={{
                                      width: `${pct}%`,
                                      background: isRefundNet ? "#157347" : slice.color,
                                    }}
                                  />
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <div className="card-title-group">
                      <h2 className="card-title">商户消费排行</h2>
                      <span className="card-subtitle">按账面消费排序 · 点击已映射商户下钻交易</span>
                    </div>
                    <span className="badge badge--neutral num">
                      Top {topMerchants.rows.length}
                    </span>
                  </div>
                  <div className="card-body">
                    {topMerchants.rows.length === 0 ? (
                      <div className="empty-state" style={{ minHeight: 220 }}>
                        <div className="empty-state-title">本期间暂无商户排行</div>
                      </div>
                    ) : (
                      <div
                        className="category-list"
                        style={{ maxHeight: 320, overflowY: "auto", paddingRight: 4 }}
                      >
                        {topMerchants.rows.map((merchant, idx) => {
                          const pct =
                            topMerchants.maxMinor > 0
                              ? Math.max(
                                  3,
                                  Math.min(
                                    100,
                                    (merchant.net_consumption_minor / topMerchants.maxMinor) * 100,
                                  ),
                                )
                              : 0;
                          const rowContent = (
                            <>
                              <div className="category-row-top">
                                <div className="category-name-wrap">
                                  <span
                                    className="badge badge--neutral num"
                                    style={{ minWidth: 24, justifyContent: "center" }}
                                  >
                                    {idx + 1}
                                  </span>
                                  <span className="category-name">{merchant.merchant_name}</span>
                                  <span className="category-count num">
                                    {merchant.transaction_count} 笔
                                  </span>
                                  {!merchant.merchant_id && (
                                    <span className="badge badge--neutral">无独立商户映射</span>
                                  )}
                                </div>
                                <div className="category-figures num">
                                  <span className="category-amount">
                                    {formatMinor(merchant.net_consumption_minor)}
                                  </span>
                                </div>
                              </div>
                              <div className="category-bar-track">
                                <div
                                  className="category-bar-fill"
                                  style={{ width: `${pct}%`, background: "#334155" }}
                                />
                              </div>
                            </>
                          );

                          if (!merchant.merchant_id) {
                            return (
                              <div
                                key={`unmapped-${merchant.merchant_name}-${idx}`}
                                className="category-row category-row--static"
                                title="该分组汇总未映射到独立商户的消费，暂不支持按商户下钻"
                              >
                                {rowContent}
                              </div>
                            );
                          }

                          const merchantId = merchant.merchant_id;
                          return (
                            <button
                              key={`${merchantId}-${idx}`}
                              type="button"
                              className="category-row"
                              onClick={() =>
                                setDrillTarget({
                                  kind: "merchant",
                                  id: merchantId,
                                  name: merchant.merchant_name,
                                })
                              }
                            >
                              {rowContent}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </section>

              {/* Bottom Full-Width Account Opening -> Closing Table */}
              <section className="card">
                <div className="card-header">
                  <div className="card-title-group">
                    <h2 className="card-title">期间账户变动表</h2>
                    <span className="card-subtitle">
                      展示各账户期初至期末余额与资金流向；期初早于开账基准日时忠实标示「期初未知」
                    </span>
                  </div>
                  <span className="badge badge--neutral num">
                    {report.accounts.length} 个账户
                  </span>
                </div>

                {report.accounts.length === 0 ? (
                  <div className="empty-state" style={{ minHeight: 140 }}>
                    <div className="empty-state-title">本期间暂无账户数据</div>
                  </div>
                ) : (
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>账户名称</th>
                          <th>类型</th>
                          <th className="col-right">期初余额</th>
                          <th className="col-right">外部流入</th>
                          <th className="col-right">外部流出</th>
                          <th className="col-right">内部转入</th>
                          <th className="col-right">内部转出</th>
                          <th className="col-right">期末余额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.accounts.map((acc) => {
                          const openingUnknown =
                            acc.opening_balance_status === "unknown" ||
                            acc.opening_balance_minor === null;
                          const closingUnknown =
                            acc.closing_balance_status === "unknown" ||
                            acc.closing_balance_minor === null;
                          return (
                            <tr
                              key={acc.account_id}
                              className="row-clickable"
                              onClick={() =>
                                navigate("/ledger", {
                                  account_id: acc.account_id,
                                  date_from: report.meta.date_from,
                                  date_to: report.meta.date_to,
                                })
                              }
                            >
                              <td className="cell-primary">{acc.account_name}</td>
                              <td className="col-nowrap">
                                <span className="badge badge--neutral">
                                  {ACCOUNT_KIND_LABELS[acc.account_kind] ?? acc.account_kind}
                                </span>
                              </td>
                              <td className="col-right num">
                                {openingUnknown ? (
                                  <span
                                    className="badge badge--warn"
                                    title={
                                      acc.balance_as_of_date
                                        ? `开账基准日为 ${acc.balance_as_of_date}`
                                        : "该期初早于账户已知余额基准日"
                                    }
                                  >
                                    期初未知
                                  </span>
                                ) : (
                                  formatMinor(acc.opening_balance_minor ?? 0)
                                )}
                              </td>
                              <td className="col-right num" style={{ color: "#157347" }}>
                                {formatMinor(acc.period_inflow_minor, { dashZero: true })}
                              </td>
                              <td className="col-right num">
                                {formatMinor(acc.period_outflow_minor, { dashZero: true })}
                              </td>
                              <td className="col-right num" style={{ color: "#6B7280" }}>
                                {formatMinor(acc.internal_transfer_inflow_minor, {
                                  dashZero: true,
                                })}
                              </td>
                              <td className="col-right num" style={{ color: "#6B7280" }}>
                                {formatMinor(acc.internal_transfer_outflow_minor, {
                                  dashZero: true,
                                })}
                              </td>
                              <td className="col-right num amount-expense">
                                {closingUnknown ? (
                                  <span className="badge badge--warn">期末未知</span>
                                ) : (
                                  formatMinor(acc.closing_balance_minor ?? 0)
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          );
        })()
      )}

      {/* Same-Revision Period Drill-Down Drawer */}
      <Drawer
        open={drillTarget !== null && activeReport !== null}
        width={520}
        title={
          drillTarget
            ? `${drillTarget.kind === "category" ? "分类" : "商户"}下钻 · ${drillTarget.name}`
            : "明细下钻"
        }
        subtitle={
          activeReport
            ? `${periodLabel}（${activeReport.meta.date_from} ~ ${activeReport.meta.date_to}）· 锁定 rev #${activeReport.meta.data_revision}`
            : undefined
        }
        headerAction={
          drillTarget && activeReport ? (
            <button type="button" className="ghost-btn" onClick={openDrillInLedger}>
              <span>在流水中打开</span>
              <ExternalLink size={13} />
            </button>
          ) : undefined
        }
        onClose={() => setDrillTarget(null)}
      >
        {drillLoading ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i} className="skeleton" style={{ height: 48, width: "100%" }} />
            ))}
          </div>
        ) : drillError ? (
          <div className="page-stack" style={{ gap: 12 }}>
            <div
              className={`login-alert ${
                drillRevisionStale ? "login-alert--info" : "login-alert--error"
              }`}
              style={{ marginBottom: 0 }}
            >
              <AlertCircle size={16} style={{ marginTop: 2, flexShrink: 0 }} />
              <span>{drillError}</span>
            </div>
            {drillRevisionStale && (
              <button
                type="button"
                className="primary-btn"
                onClick={() => {
                  client.clearCache();
                  setRetryToken((t) => t + 1);
                }}
              >
                <RefreshCw size={14} />
                <span>刷新报告并重新下钻</span>
              </button>
            )}
          </div>
        ) : drillRows.length === 0 ? (
          <div className="empty-state">
            <div className="empty-state-title">暂无下钻交易明细</div>
          </div>
        ) : (
          <div className="card" style={{ overflow: "hidden" }}>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>标题 / 账户</th>
                    <th>类型</th>
                    <th className="col-right">
                      {basis === "net" ? "账面消费" : "个人实付"}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {drillRows.map((row) => {
                    const displayMinor = basis === "net" ? row.netMinor : row.personalMinor;
                    return (
                      <tr key={row.id} className={row.status === "voided" ? "row-voided" : undefined}>
                        <td className="col-nowrap num" style={{ color: "#6B7280" }}>
                          {formatDateShort(row.businessDate)}
                        </td>
                        <td>
                          <div className="cell-primary cell-title-strike">{row.title}</div>
                          <div className="cell-sub">{row.accountName}</div>
                        </td>
                        <td className="col-nowrap">
                          <span className="badge badge--neutral">
                            {labelTransactionKind(row.kind)}
                          </span>
                        </td>
                        <td
                          className={`col-right num ${
                            displayMinor < 0 ? "amount-income" : "amount-expense"
                          }`}
                        >
                          {formatMinor(displayMinor)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {drillNextCursor && (
              <div className="table-footer">
                <span>已加载 {drillRows.length} 笔</span>
                <button
                  type="button"
                  className="ghost-btn"
                  disabled={drillLoadingMore}
                  onClick={handleLoadMoreDrill}
                >
                  {drillLoadingMore && <Loader2 size={14} className="spin" />}
                  <span>加载更多</span>
                </button>
              </div>
            )}
          </div>
        )}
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
