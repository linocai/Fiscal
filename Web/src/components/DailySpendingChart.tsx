import { useEffect, useRef } from "react";
import type { ReportDailyPointV2, SpendingBasis } from "../api/types";
import { echarts, type FiscalEChartsOption } from "../lib/echarts";
import { formatDateShort, formatMinor, formatMinorAxis } from "../lib/format";

interface DailySpendingChartProps {
  daily: ReportDailyPointV2[];
  basis: SpendingBasis;
  dailyAvgMinor: number;
}

export function DailySpendingChart({ daily, basis, dailyAvgMinor }: DailySpendingChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const hasData = daily.length > 0;

  useEffect(() => {
    if (!hasData) return;
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el, undefined, { renderer: "canvas" });
    chartRef.current = instance;

    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(el);

    return () => {
      observer.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, [hasData]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance || !hasData) return;

    const label = basis === "net" ? "账面消费" : "个人实付";
    const xLabels = daily.map((pt) => pt.date.slice(8, 10));
    const values = daily.map((pt) =>
      basis === "net" ? pt.net_consumption_minor : pt.personal_realized_minor,
    );

    const option: FiscalEChartsOption = {
      animationDuration: 280,
      grid: { top: 24, right: 20, bottom: 26, left: 12, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow", shadowStyle: { color: "rgba(22, 101, 74, 0.05)" } },
        backgroundColor: "#FFFFFF",
        borderColor: "#E4E8E5",
        borderWidth: 1,
        padding: [10, 14],
        textStyle: { color: "#1F2937", fontSize: 13 },
        extraCssText: "border-radius: 10px; box-shadow: 0 10px 28px rgba(15, 23, 42, 0.09);",
        formatter: (raw: unknown) => {
          const list = Array.isArray(raw) ? raw : [];
          const first = list[0] as { dataIndex?: number } | undefined;
          const idx = typeof first?.dataIndex === "number" ? first.dataIndex : -1;
          const pt = daily[idx];
          if (!pt) return "";

          const rows: string[] = [
            `<div style="min-width:200px;">`,
            `<div style="font-weight:600;margin-bottom:7px;padding-bottom:6px;border-bottom:1px solid #F0F2F0;">${pt.date}</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;">毛消费</span>`,
            `<span style="font-weight:500;font-variant-numeric:tabular-nums;">${formatMinor(pt.gross_consumption_minor)}</span>`,
            `</div>`,
          ];
          if (pt.merchant_refund_minor > 0) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
              `<span style="color:#4B5563;">商户退款</span>`,
              `<span style="font-weight:500;color:#157347;font-variant-numeric:tabular-nums;">−${formatMinor(pt.merchant_refund_minor)}</span>`,
              `</div>`,
            );
          }
          rows.push(
            `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;">账面消费</span>`,
            `<span style="font-weight:600;font-variant-numeric:tabular-nums;">${formatMinor(pt.net_consumption_minor)}</span>`,
            `</div>`,
          );
          if (pt.received_reimbursement_minor > 0) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
              `<span style="color:#4B5563;">实收报销</span>`,
              `<span style="font-weight:500;color:#157347;font-variant-numeric:tabular-nums;">−${formatMinor(pt.received_reimbursement_minor)}</span>`,
              `</div>`,
            );
          }
          if (pt.expected_reimbursement_minor > 0) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
              `<span style="color:#4B5563;">预计报销</span>`,
              `<span style="font-weight:500;color:#B45309;font-variant-numeric:tabular-nums;">−${formatMinor(pt.expected_reimbursement_minor)}</span>`,
              `</div>`,
            );
          }
          rows.push(
            `<div style="display:flex;justify-content:space-between;gap:14px;padding-top:5px;margin-top:5px;border-top:1px dashed #E4E8E5;">`,
            `<span style="color:#4B5563;">个人实付</span>`,
            `<span style="font-weight:650;color:#16654A;font-variant-numeric:tabular-nums;">${formatMinor(pt.personal_realized_minor)}</span>`,
            `</div>`,
          );
          if (pt.personal_expected_minor !== pt.personal_realized_minor) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:14px;margin-top:4px;">`,
              `<span style="color:#6B7280;font-size:12px;">预计报销后</span>`,
              `<span style="font-weight:500;color:#6B7280;font-size:12px;font-variant-numeric:tabular-nums;">${formatMinor(pt.personal_expected_minor)}</span>`,
              `</div>`,
            );
          }
          rows.push(`</div>`);
          return rows.join("");
        },
      },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLine: { lineStyle: { color: "#E4E8E5" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#6B7280",
          fontSize: 12,
          margin: 10,
          formatter: (val: string) => `${Number(val)}日`,
        },
      },
      yAxis: {
        type: "value",
        splitNumber: 4,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: "#EDF0EE", type: "dashed" } },
        axisLabel: { color: "#6B7280", fontSize: 12, formatter: (v: number) => formatMinorAxis(v) },
      },
      series: [
        {
          name: label,
          type: "bar",
          barMaxWidth: 18,
          itemStyle: {
            color: basis === "net" ? "#334155" : "#16654A",
            borderRadius: [4, 4, 0, 0],
          },
          markLine:
            dailyAvgMinor > 0
              ? {
                  symbol: ["none", "none"],
                  silent: true,
                  lineStyle: { color: "#B45309", type: "dashed", width: 1.5 },
                  label: {
                    show: true,
                    position: "insideEndTop",
                    formatter: () => `日均 ${formatMinor(dailyAvgMinor)}`,
                    color: "#B45309",
                    fontSize: 12,
                    fontWeight: 500,
                    backgroundColor: "rgba(255,255,255,0.88)",
                    padding: [2, 6],
                    borderRadius: 4,
                  },
                  data: [{ yAxis: dailyAvgMinor }],
                }
              : undefined,
          data: values,
        },
      ],
    };

    instance.setOption(option, true);
  }, [daily, basis, dailyAvgMinor, hasData]);

  if (!hasData) {
    return (
      <div className="empty-state" style={{ minHeight: 240 }}>
        <div className="empty-state-title">本期间暂无逐日消费数据</div>
        <div className="empty-state-sub">当前月份尚未产生有效消费记录</div>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="chart-wrap"
      style={{ height: 280 }}
      aria-label={`逐日消费柱状图，覆盖 ${formatDateShort(daily[0]?.date)} 至 ${formatDateShort(daily[daily.length - 1]?.date)}`}
    />
  );
}
