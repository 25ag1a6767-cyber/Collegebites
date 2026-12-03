import React from "react";

export const OWNER_CHART_PALETTE = [
  "#76010d", // Brand Crimson
  "#059669", // Emerald
  "#d97706", // Warm Amber
  "#2563eb", // Royal Blue
  "#7c3aed", // Violet
  "#0891b2", // Teal
];

export interface TooltipRow {
  label: string;
  value: string;
  color?: string;
}

export const OwnerChartTooltipCard: React.FC<{
  title: string;
  subtitle?: string;
  rows: TooltipRow[];
}> = ({ title, subtitle, rows }) => (
  <div className="min-w-[148px] max-w-[230px] rounded-xl border border-slate-200/90 bg-white/95 px-3 py-2.5 shadow-lg backdrop-blur-md">
    <div className="text-xs font-extrabold text-[#380106] leading-tight">{title}</div>
    {subtitle ? <div className="mt-0.5 text-[10px] font-semibold text-slate-500">{subtitle}</div> : null}
    <div className="mt-2 space-y-1 border-t border-slate-100 pt-1.5">
      {rows.map((r) => (
        <div key={r.label} className="flex items-center justify-between gap-3 text-[11px]">
          <span className="flex min-w-0 items-center gap-1.5 font-medium text-slate-600">
            {r.color ? (
              <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: r.color }} />
            ) : null}
            <span className="truncate">{r.label}</span>
          </span>
          <span className="shrink-0 font-extrabold text-slate-900">{r.value}</span>
        </div>
      ))}
    </div>
  </div>
);

export const ChartLegendInline: React.FC<{
  items: { label: string; color: string; dashed?: boolean }[];
}> = ({ items }) => (
  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-semibold text-slate-500">
    {items.map((item) => (
      <span key={item.label} className="inline-flex items-center gap-1.5">
        {item.dashed ? (
          <span
            className="inline-block w-3.5 border-t-2 border-dashed"
            style={{ borderColor: item.color }}
          />
        ) : (
          <span className="h-2.5 w-2.5 rounded-sm shrink-0" style={{ backgroundColor: item.color }} />
        )}
        <span>{item.label}</span>
      </span>
    ))}
  </div>
);
