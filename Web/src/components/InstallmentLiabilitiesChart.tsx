import { useEffect, useRef } from "react";
import type { InstallmentLiabilityGroup } from "../api/types";
import { echarts, type FiscalEChartsOption } from "../lib/echarts";
import { formatMinor, formatMinorAxis, formatMonthShort, formatMonthZh } from "../lib/format";

interface InstallmentLiabilitiesChartProps {
  groups: InstallmentLiabilityGroup[];
}

export function InstallmentLiabilitiesChart({ groups }: InstallmentLiabilitiesChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const hasData = groups.length > 0;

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

    const xLabels = groups.map((g) => formatMonthShort(g.month));
    const principals = groups.map((g) => g.principal_scheduled_gross_minor);
    const fees = groups.map((g) => g.fee_scheduled_gross_minor);

    const option: FiscalEChartsOption = {
      animationDuration: 280,
      grid: { top: 18, right: 16, bottom: 26, left: 12, containLabel: true },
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
          const group = groups[idx];
          if (!group) return "";
          return [
            `<div style="min-width:196px;">`,
            `<div style="display:flex;justify-content:space-between;margin-bottom:7px;padding-bottom:6px;border-bottom:1px solid #F0F2F0;">`,
            `<span style="font-weight:600;">${formatMonthZh(group.month)}</span>`,
            `<span style="font-size:12px;color:#6B7280;">${group.period_count} 期</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;display:inline-flex;align-items:center;gap:6px;"><i style="width:8px;height:8px;border-radius:2px;background:#16654A;display:inline-block;"></i>应还本金</span>`,
            `<span style="font-weight:600;font-variant-numeric:tabular-nums;">${formatMinor(group.principal_scheduled_gross_minor)}</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;display:inline-flex;align-items:center;gap:6px;"><i style="width:8px;height:8px;border-radius:2px;background:#B45309;display:inline-block;"></i>分期手续费</span>`,
            `<span style="font-weight:600;font-variant-numeric:tabular-nums;">${formatMinor(group.fee_scheduled_gross_minor)}</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;padding-top:5px;margin-top:5px;border-top:1px dashed #E4E8E5;">`,
            `<span style="color:#4B5563;">当月合计</span>`,
            `<span style="font-weight:650;font-variant-numeric:tabular-nums;">${formatMinor(group.total_scheduled_gross_minor)}</span>`,
            `</div>`,
            `</div>`,
          ].join("");
        },
      },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLine: { lineStyle: { color: "#E4E8E5" } },
        axisTick: { show: false },
        axisLabel: { color: "#6B7280", fontSize: 12, margin: 10 },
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
          name: "本金",
          type: "bar",
          stack: "installment",
          barMaxWidth: 24,
          itemStyle: { color: "#16654A", borderRadius: [0, 0, 0, 0] },
          data: principals,
        },
        {
          name: "手续费",
          type: "bar",
          stack: "installment",
          barMaxWidth: 24,
          itemStyle: { color: "#B45309", borderRadius: [4, 4, 0, 0] },
          data: fees,
        },
      ],
    };

    instance.setOption(option, true);
  }, [groups, hasData]);

  if (!hasData) {
    return (
      <div className="empty-state" style={{ minHeight: 220 }}>
        <div className="empty-state-title">暂无未来分期还款计划</div>
        <div className="empty-state-sub">当前所有信用账户均无待出账的未来分期</div>
      </div>
    );
  }

  return <div ref={containerRef} className="chart-wrap" style={{ height: 260 }} />;
}
