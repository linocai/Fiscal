import { useEffect, useRef } from "react";
import type { MonthlyTrendItem, SpendingBasis } from "../api/types";
import { echarts, type FiscalEChartsOption } from "../lib/echarts";
import { formatMinor, formatMinorAxis, formatMonthShort, formatMonthZh } from "../lib/format";

interface MonthlyTrendChartProps {
  items: MonthlyTrendItem[];
  basis: SpendingBasis;
  onSelectMonth: (period: string) => void;
}

export function MonthlyTrendChart({ items, basis, onSelectMonth }: MonthlyTrendChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const onSelectMonthRef = useRef(onSelectMonth);
  onSelectMonthRef.current = onSelectMonth;

  const hasItems = items.length > 0;

  useEffect(() => {
    if (!hasItems) return;
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el, undefined, { renderer: "canvas" });
    chartRef.current = instance;

    const handleClick = (params: { dataIndex?: number }) => {
      if (typeof params.dataIndex === "number") {
        const target = itemsRef.current[params.dataIndex];
        if (target?.period) {
          onSelectMonthRef.current(target.period);
        }
      }
    };

    instance.on("click", handleClick);

    const observer = new ResizeObserver(() => {
      instance.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      instance.off("click", handleClick);
      instance.dispose();
      chartRef.current = null;
    };
  }, [hasItems]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance) return;

    const spendingLabel = basis === "net" ? "账面消费" : "个人实付";
    const periods = items.map((item) => item.period);
    const xLabels = periods.map(formatMonthShort);
    const incomeSeries = items.map((item) => item.income_minor);
    const spendingSeries = items.map((item) =>
      basis === "net" ? item.net_consumption_minor : item.personal_realized_minor,
    );
    const netSeries = items.map((item) =>
      basis === "net"
        ? item.net_income_expense_minor
        : item.income_minor - item.personal_realized_minor,
    );

    const option: FiscalEChartsOption = {
      animationDuration: 320,
      grid: {
        top: 18,
        right: 16,
        bottom: 26,
        left: 12,
        containLabel: true,
      },
      tooltip: {
        trigger: "axis",
        axisPointer: {
          type: "shadow",
          shadowStyle: {
            color: "rgba(22, 101, 74, 0.05)",
          },
        },
        backgroundColor: "#FFFFFF",
        borderColor: "#E4E8E5",
        borderWidth: 1,
        padding: [10, 14],
        textStyle: {
          color: "#1F2937",
          fontSize: 13,
          fontFamily:
            '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif',
        },
        extraCssText:
          "border-radius: 10px; box-shadow: 0 10px 28px rgba(15, 23, 42, 0.09);",
        formatter: (rawParams: unknown) => {
          const list = Array.isArray(rawParams) ? rawParams : [];
          const first = list[0] as { dataIndex?: number } | undefined;
          const idx = typeof first?.dataIndex === "number" ? first.dataIndex : -1;
          const item = items[idx];
          if (!item) return "";

          const spendVal =
            basis === "net" ? item.net_consumption_minor : item.personal_realized_minor;
          const netVal =
            basis === "net"
              ? item.net_income_expense_minor
              : item.income_minor - item.personal_realized_minor;
          const netColor = netVal < 0 ? "#C23B2B" : netVal > 0 ? "#157347" : "#1F2937";
          const expectedNote =
            basis === "personal" && item.personal_expected_minor !== item.personal_realized_minor
              ? [
                  `<div style="display:flex;justify-content:space-between;gap:16px;margin-bottom:4px;">`,
                  `<span style="color:#6B7280;font-size:12px;">预计报销后</span>`,
                  `<span style="font-weight:500;color:#6B7280;font-size:12px;font-variant-numeric:tabular-nums;">${formatMinor(item.personal_expected_minor)}</span>`,
                  `</div>`,
                ].join("")
              : "";

          return [
            `<div style="min-width:196px;">`,
            `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #F0F2F0;">`,
            `<span style="font-weight:600;color:#1F2937;font-size:13px;">${formatMonthZh(item.period)}</span>`,
            `<span style="font-size:12px;color:#6B7280;">点击看月报</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;display:inline-flex;align-items:center;gap:6px;"><i style="width:8px;height:8px;border-radius:2px;background:#157347;display:inline-block;"></i>月收入</span>`,
            `<span style="font-weight:600;color:#157347;font-variant-numeric:tabular-nums;">${formatMinor(item.income_minor)}</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px;margin-bottom:4px;">`,
            `<span style="color:#4B5563;display:inline-flex;align-items:center;gap:6px;"><i style="width:8px;height:8px;border-radius:2px;background:#334155;display:inline-block;"></i>${spendingLabel}</span>`,
            `<span style="font-weight:600;color:#1F2937;font-variant-numeric:tabular-nums;">${formatMinor(spendVal)}</span>`,
            `</div>`,
            expectedNote,
            `<div style="display:flex;justify-content:space-between;gap:16px;padding-top:5px;margin-top:5px;border-top:1px dashed #E4E8E5;">`,
            `<span style="color:#4B5563;display:inline-flex;align-items:center;gap:6px;"><i style="width:10px;height:2.5px;border-radius:2px;background:#0F766E;display:inline-block;"></i>月净结余</span>`,
            `<span style="font-weight:650;color:${netColor};font-variant-numeric:tabular-nums;">${formatMinor(netVal, { signed: true })}</span>`,
            `</div>`,
            `</div>`,
          ].join("");
        },
      },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLine: {
          lineStyle: { color: "#E4E8E5" },
        },
        axisTick: { show: false },
        axisLabel: {
          color: "#6B7280",
          fontSize: 12,
          margin: 10,
        },
      },
      yAxis: {
        type: "value",
        splitNumber: 4,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: {
          lineStyle: {
            color: "#EDF0EE",
            type: "dashed",
          },
        },
        axisLabel: {
          color: "#6B7280",
          fontSize: 12,
          formatter: (val: number) => formatMinorAxis(val),
        },
      },
      series: [
        {
          name: "月收入",
          type: "bar",
          barMaxWidth: 16,
          barGap: "24%",
          cursor: "pointer",
          itemStyle: {
            color: "#157347",
            borderRadius: [4, 4, 0, 0],
          },
          emphasis: {
            itemStyle: {
              color: "#115E3A",
            },
          },
          data: incomeSeries,
        },
        {
          name: spendingLabel,
          type: "bar",
          barMaxWidth: 16,
          cursor: "pointer",
          itemStyle: {
            color: "#334155",
            borderRadius: [4, 4, 0, 0],
          },
          emphasis: {
            itemStyle: {
              color: "#1F2937",
            },
          },
          data: spendingSeries,
        },
        {
          name: "月净结余",
          type: "line",
          smooth: 0.25,
          symbol: "circle",
          symbolSize: 7,
          cursor: "pointer",
          lineStyle: {
            color: "#0F766E",
            width: 2.2,
          },
          itemStyle: {
            color: "#0F766E",
            borderColor: "#FFFFFF",
            borderWidth: 1.5,
          },
          data: netSeries,
        },
      ],
    };

    instance.setOption(option, true);
  }, [items, basis]);

  if (items.length === 0) {
    return (
      <div className="empty-state">
        <div className="empty-state-title">暂无趋势数据</div>
        <div className="empty-state-sub">近 12 个月尚未产生收支记录</div>
      </div>
    );
  }

  return <div ref={containerRef} className="chart-wrap" />;
}
