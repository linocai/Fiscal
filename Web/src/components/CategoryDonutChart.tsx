import { useEffect, useMemo, useRef } from "react";
import { echarts, type FiscalEChartsOption } from "../lib/echarts";
import { formatMinor, formatSharePercent } from "../lib/format";

export interface CategorySlice {
  categoryId: string | null;
  name: string;
  amountMinor: number;
  count: number;
  color: string;
}

interface CategoryDonutChartProps {
  slices: CategorySlice[];
  totalMinor: number;
  onSelectCategory: (slice: CategorySlice) => void;
}

export function CategoryDonutChart({
  slices,
  totalMinor,
  onSelectCategory,
}: CategoryDonutChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const { positiveSlices, positiveTotalMinor } = useMemo(() => {
    const pos = slices.filter((s) => s.amountMinor > 0);
    const posTotal = pos.reduce((sum, s) => sum + s.amountMinor, 0);
    return { positiveSlices: pos, positiveTotalMinor: posTotal };
  }, [slices]);
  const slicesRef = useRef(positiveSlices);
  slicesRef.current = positiveSlices;
  const onSelectRef = useRef(onSelectCategory);
  onSelectRef.current = onSelectCategory;

  const hasData = positiveSlices.length > 0 && positiveTotalMinor > 0;

  useEffect(() => {
    if (!hasData) return;
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el, undefined, { renderer: "canvas" });
    chartRef.current = instance;

    const handleClick = (params: { dataIndex?: number }) => {
      if (typeof params.dataIndex === "number") {
        const target = slicesRef.current[params.dataIndex];
        if (target) onSelectRef.current(target);
      }
    };
    instance.on("click", handleClick);

    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(el);

    return () => {
      observer.disconnect();
      instance.off("click", handleClick);
      instance.dispose();
      chartRef.current = null;
    };
  }, [hasData]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance || !hasData) return;

    const option: FiscalEChartsOption = {
      animationDuration: 280,
      tooltip: {
        trigger: "item",
        backgroundColor: "#FFFFFF",
        borderColor: "#E4E8E5",
        borderWidth: 1,
        padding: [8, 12],
        textStyle: { color: "#1F2937", fontSize: 13 },
        extraCssText: "border-radius: 10px; box-shadow: 0 10px 28px rgba(15, 23, 42, 0.09);",
        formatter: (raw: unknown) => {
          const p = raw as { dataIndex?: number };
          const slice = typeof p.dataIndex === "number" ? positiveSlices[p.dataIndex] : undefined;
          if (!slice) return "";
          const share = formatSharePercent(slice.amountMinor, positiveTotalMinor);
          const safeName = slice.name.replace(/[<>&"]/g, (ch) =>
            ch === "<" ? "&lt;" : ch === ">" ? "&gt;" : ch === "&" ? "&amp;" : "&quot;",
          );
          return [
            `<div style="min-width:156px;">`,
            `<div style="display:flex;align-items:center;gap:6px;margin-bottom:5px;font-weight:600;">`,
            `<span style="width:9px;height:9px;border-radius:2px;background:${slice.color};display:inline-block;"></span>`,
            `<span>${safeName}</span>`,
            `</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px;font-variant-numeric:tabular-nums;">`,
            `<span style="font-weight:650;">${formatMinor(slice.amountMinor)}</span>`,
            `<span style="color:#6B7280;">${share} · ${slice.count} 笔</span>`,
            `</div>`,
            `</div>`,
          ].join("");
        },
      },
      series: [
        {
          type: "pie",
          radius: ["56%", "82%"],
          center: ["50%", "50%"],
          avoidLabelOverlap: true,
          padAngle: 1.5,
          itemStyle: {
            borderRadius: 4,
            borderColor: "#FFFFFF",
            borderWidth: 1.5,
          },
          label: { show: false },
          emphasis: {
            scale: true,
            scaleSize: 4,
          },
          data: positiveSlices.map((s) => ({
            name: s.name,
            value: s.amountMinor,
            itemStyle: { color: s.color },
          })),
        },
      ],
    };

    instance.setOption(option, true);
  }, [positiveSlices, positiveTotalMinor, hasData]);

  if (!hasData) return null;

  return (
    <div className="donut-box">
      <div ref={containerRef} className="donut-canvas" />
      <div className="donut-center" aria-hidden="true">
        <span className="donut-center-label">{totalMinor < 0 ? "净退款" : "合计消费"}</span>
        <span
          className="donut-center-value num"
          style={totalMinor < 0 ? { color: "#157347" } : undefined}
        >
          {formatMinor(totalMinor)}
        </span>
      </div>
    </div>
  );
}
