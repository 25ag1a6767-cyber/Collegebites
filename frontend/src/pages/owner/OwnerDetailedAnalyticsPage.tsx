import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  CreditCard,
  Package,
  ShoppingBag,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiError, ownerApi } from "../../api/client";
import type {
  OwnerDatePreset,
  OwnerOperationsResponse,
  OwnerOrdersResponse,
  OwnerPaymentsResponse,
  OwnerProductsResponse,
  OwnerSalesResponse,
} from "../../types/owner";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatINR,
  formatIstDateLabel,
  formatMinutes,
  formatPercent,
} from "./OwnerFormatters";
import { OwnerLayout } from "./OwnerLayout";

type AnalyticsSection = "revenue" | "products" | "orders" | "payments" | "operations";
type RevenueGranularity = "daily" | "weekly" | "monthly";

const DATE_PRESETS: { id: OwnerDatePreset; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "yesterday", label: "Yesterday" },
  { id: "last_7_days", label: "Last 7 Days" },
  { id: "last_30_days", label: "Last 30 Days" },
  { id: "this_month", label: "This Month" },
  { id: "custom", label: "Custom" },
];

const SECTIONS: { id: AnalyticsSection; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "revenue", label: "Revenue", icon: BarChart3 },
  { id: "products", label: "Products", icon: Package },
  { id: "orders", label: "Orders", icon: ShoppingBag },
  { id: "payments", label: "Payments", icon: CreditCard },
  { id: "operations", label: "Operations", icon: Activity },
];

const TREND_LINE_COLORS = ["#76010d", "#059669", "#2563eb", "#d97706", "#7c3aed"];

const EmptyBlock: React.FC<{ message?: string }> = ({ message = NO_DATA_LABEL }) => (
  <div className="flex min-h-[160px] w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center">
    <p className="text-sm font-bold text-slate-500">{message}</p>
    <p className="mt-1 text-xs text-slate-400">No verified database records found for this filter.</p>
  </div>
);

const StatTile: React.FC<{
  label: string;
  value: string;
  sublabel?: string;
  hasData?: boolean;
  tone?: "neutral" | "green" | "red" | "amber";
}> = ({ label, value, sublabel, hasData = true, tone = "neutral" }) => {
  const cls =
    tone === "green"
      ? "border-emerald-200 bg-emerald-50/60"
      : tone === "red"
      ? "border-red-200 bg-red-50/70"
      : tone === "amber"
      ? "border-amber-200 bg-amber-50/70"
      : "border-slate-200/90 bg-white";

  const valCls = !hasData
    ? "text-sm sm:text-base text-slate-400"
    : tone === "green"
    ? "text-lg sm:text-2xl text-emerald-800"
    : tone === "red"
    ? "text-lg sm:text-2xl text-red-700"
    : tone === "amber"
    ? "text-lg sm:text-2xl text-amber-800"
    : "text-lg sm:text-2xl text-slate-900";

  return (
    <div className={`min-w-0 rounded-2xl border p-3.5 sm:p-4 shadow-sm ${cls}`}>
      <div className="text-[11px] sm:text-xs font-bold text-slate-600">{label}</div>
      <div className={`mt-1.5 truncate font-extrabold tracking-tight ${valCls}`}>
        {hasData ? value : NO_DATA_LABEL}
      </div>
      {sublabel ? <div className="mt-1 truncate text-[11px] font-medium text-slate-500">{sublabel}</div> : null}
    </div>
  );
};

export const OwnerDetailedAnalyticsPage: React.FC = () => {
  const [section, setSection] = useState<AnalyticsSection>("revenue");
  const [preset, setPreset] = useState<OwnerDatePreset>("last_7_days");
  const [draftStart, setDraftStart] = useState("");
  const [draftEnd, setDraftEnd] = useState("");
  const [appliedCustom, setAppliedCustom] = useState<{ start: string; end: string } | null>(null);
  const [customError, setCustomError] = useState<string | null>(null);
  const [granularity, setGranularity] = useState<RevenueGranularity>("daily");

  const buildQueryParams = () => {
    const params = new URLSearchParams();
    if (preset === "custom" && appliedCustom) {
      params.set("preset", "custom");
      params.set("start_date", appliedCustom.start);
      params.set("end_date", appliedCustom.end);
    } else if (preset !== "custom") {
      params.set("preset", preset);
    }
    return params.toString();
  };

  const queryReady = preset !== "custom" || Boolean(appliedCustom);
  const filterKey =
    preset === "custom" ? `custom:${appliedCustom?.start || ""}:${appliedCustom?.end || ""}` : preset;

  const salesQuery = useQuery<OwnerSalesResponse>({
    queryKey: ["owner-analytics-sales", filterKey],
    enabled: queryReady && section === "revenue",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/sales?${buildQueryParams()}`)).data,
  });

  const productsQuery = useQuery<OwnerProductsResponse>({
    queryKey: ["owner-analytics-products", filterKey],
    enabled: queryReady && section === "products",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/products?${buildQueryParams()}`)).data,
  });

  const ordersQuery = useQuery<OwnerOrdersResponse>({
    queryKey: ["owner-analytics-orders", filterKey],
    enabled: queryReady && section === "orders",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/orders?${buildQueryParams()}`)).data,
  });

  const paymentsQuery = useQuery<OwnerPaymentsResponse>({
    queryKey: ["owner-analytics-payments", filterKey],
    enabled: queryReady && section === "payments",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/payments?${buildQueryParams()}`)).data,
  });

  const opsQuery = useQuery<OwnerOperationsResponse>({
    queryKey: ["owner-analytics-operations", filterKey],
    enabled: queryReady && section === "operations",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/operations?${buildQueryParams()}`)).data,
  });

  const activeQuery =
    section === "revenue"
      ? salesQuery
      : section === "products"
      ? productsQuery
      : section === "orders"
      ? ordersQuery
      : section === "payments"
      ? paymentsQuery
      : opsQuery;

  const handleApplyCustomRange = (e: React.FormEvent) => {
    e.preventDefault();
    setCustomError(null);
    if (!draftStart || !draftEnd) {
      setCustomError("Please select both From and To dates.");
      return;
    }
    if (draftEnd < draftStart) {
      setCustomError("End date cannot be earlier than start date.");
      return;
    }
    setAppliedCustom({ start: draftStart, end: draftEnd });
  };

  const activePeriod = activeQuery.data?.period;

  return (
    <OwnerLayout
      title="Detailed Analytics"
      subtitle={
        activePeriod
          ? `${formatIstDateLabel(activePeriod.start_date)} – ${formatIstDateLabel(activePeriod.end_date)}`
          : "Filter by date range (IST)"
      }
      backTo="/owner"
      onRefresh={() => void activeQuery.refetch()}
      isRefreshing={activeQuery.isFetching}
    >
      <div className="space-y-4">
        {/* Date Filters Card */}
        <section className="rounded-2xl border border-slate-200/90 bg-white p-3.5 sm:p-4 shadow-sm space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-extrabold uppercase tracking-wider text-slate-500">
              Date Filter (IST)
            </span>
            {activePeriod ? (
              <span className="text-[11px] font-semibold text-slate-500">
                {activePeriod.days_count} {activePeriod.days_count === 1 ? "day" : "days"}
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap gap-1.5">
            {DATE_PRESETS.map((p) => {
              const selected = preset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => {
                    setPreset(p.id);
                    setCustomError(null);
                  }}
                  className={`min-h-[38px] rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                    selected
                      ? "bg-[#76010d] text-white shadow-sm"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:border-[#76010d]/30 hover:bg-[#fdf8f0]"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {preset === "custom" && (
            <form
              onSubmit={handleApplyCustomRange}
              className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 border-t border-slate-100 pt-3"
            >
              <div>
                <label htmlFor="owner-start-date" className="mb-1 block text-[11px] font-bold text-slate-600">
                  From Date
                </label>
                <input
                  id="owner-start-date"
                  type="date"
                  value={draftStart}
                  onChange={(e) => setDraftStart(e.target.value)}
                  className="h-10 w-full rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-900 focus:border-[#76010d] focus:outline-none"
                />
              </div>
              <div>
                <label htmlFor="owner-end-date" className="mb-1 block text-[11px] font-bold text-slate-600">
                  To Date
                </label>
                <input
                  id="owner-end-date"
                  type="date"
                  value={draftEnd}
                  onChange={(e) => setDraftEnd(e.target.value)}
                  className="h-10 w-full rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-900 focus:border-[#76010d] focus:outline-none"
                />
              </div>
              <div className="flex items-end">
                <button
                  type="submit"
                  className="h-10 w-full rounded-xl bg-[#380106] px-4 text-xs font-extrabold text-white transition hover:bg-[#76010d]"
                >
                  Apply Date Range
                </button>
              </div>
              {customError ? (
                <div className="sm:col-span-3 text-xs font-semibold text-red-600">{customError}</div>
              ) : null}
            </form>
          )}
        </section>

        {/* Compact Section Switcher (wraps cleanly, zero horizontal scroll) */}
        <nav aria-label="Analytics categories" className="grid grid-cols-2 min-[420px]:grid-cols-3 sm:grid-cols-5 gap-2">
          {SECTIONS.map((s) => {
            const Icon = s.icon;
            const active = section === s.id;
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => setSection(s.id)}
                className={`flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-extrabold transition ${
                  active
                    ? "border-[#76010d] bg-[#76010d] text-white shadow-sm"
                    : "border-slate-200 bg-white text-slate-700 hover:border-[#76010d]/30 hover:bg-[#fdf8f0]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{s.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Waiting for custom range apply */}
        {!queryReady ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
            <p className="text-sm font-bold text-slate-700">Select a custom start and end date above, then tap Apply.</p>
          </div>
        ) : activeQuery.isLoading ? (
          <div className="space-y-3 animate-pulse">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="h-24 rounded-2xl bg-white border border-slate-200" />
              ))}
            </div>
            <div className="h-60 rounded-2xl bg-white border border-slate-200" />
          </div>
        ) : activeQuery.error ? (
          <div className="rounded-2xl border border-red-200 bg-white p-6 text-center shadow-sm">
            <AlertTriangle className="mx-auto h-7 w-7 text-red-600" />
            <p className="mt-2 text-sm font-bold text-slate-900">
              {getApiError(activeQuery.error, "Unable to load this analytics section.")}
            </p>
            <button
              type="button"
              onClick={() => void activeQuery.refetch()}
              className="mt-3 rounded-xl bg-[#76010d] px-4 py-2 text-xs font-bold text-white"
            >
              Retry
            </button>
          </div>
        ) : (
          <>
            {/* ================= 1. REVENUE ANALYTICS ================= */}
            {section === "revenue" && salesQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Verified Revenue"
                    value={formatINR(salesQuery.data.summary.total_revenue)}
                    sublabel={
                      salesQuery.data.has_data
                        ? `${formatCount(salesQuery.data.summary.total_verified_orders)} verified paid orders`
                        : "Selected date range"
                    }
                    hasData={salesQuery.data.has_data}
                  />
                  <StatTile
                    label="Average Order Value"
                    value={formatINR(salesQuery.data.summary.average_order_value)}
                    hasData={salesQuery.data.summary.average_order_value !== null}
                  />
                  <StatTile
                    label="Previous Period Sales"
                    value={formatINR(salesQuery.data.period_comparison.previous_revenue)}
                    sublabel={`${formatIstDateLabel(salesQuery.data.period.previous_start_date)} – ${formatIstDateLabel(
                      salesQuery.data.period.previous_end_date
                    )}`}
                    hasData={salesQuery.data.period_comparison.has_comparison_data}
                  />
                  <StatTile
                    label="Period Comparison"
                    value={formatPercent(salesQuery.data.period_comparison.revenue_change_percent, true)}
                    sublabel={
                      salesQuery.data.period_comparison.revenue_change_percent !== null &&
                      salesQuery.data.period_comparison.revenue_change_amount !== null
                        ? `${salesQuery.data.period_comparison.revenue_change_amount >= 0 ? "+" : "-"}${formatINR(
                            Math.abs(salesQuery.data.period_comparison.revenue_change_amount)
                          )} vs prior period`
                        : "Requires prior period sales"
                    }
                    hasData={salesQuery.data.period_comparison.revenue_change_percent !== null}
                    tone={
                      salesQuery.data.period_comparison.revenue_change_percent === null
                        ? "neutral"
                        : salesQuery.data.period_comparison.revenue_change_percent >= 0
                        ? "green"
                        : "red"
                    }
                  />
                </div>

                {/* Revenue Trend Chart with Daily / Weekly / Monthly Toggle */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-900">Revenue Trend</h3>
                      <p className="text-[11px] text-slate-500">Verified confirmed sales (IST)</p>
                    </div>
                    <div className="flex rounded-xl bg-slate-100 p-1">
                      {(["daily", "weekly", "monthly"] as RevenueGranularity[]).map((g) => (
                        <button
                          key={g}
                          type="button"
                          onClick={() => setGranularity(g)}
                          className={`rounded-lg px-2.5 py-1 text-[11px] font-bold capitalize transition ${
                            granularity === g ? "bg-white text-[#76010d] shadow-sm" : "text-slate-600"
                          }`}
                        >
                          {g}
                        </button>
                      ))}
                    </div>
                  </div>

                  {salesQuery.data.has_data ? (
                    <div className="h-[220px] w-full min-w-0">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart
                          data={
                            granularity === "daily"
                              ? salesQuery.data.daily_revenue
                              : granularity === "weekly"
                              ? salesQuery.data.weekly_revenue
                              : salesQuery.data.monthly_revenue
                          }
                          margin={{ top: 8, right: 8, left: -12, bottom: 0 }}
                        >
                          <defs>
                            <linearGradient id="ownerRevGrad" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor="#76010d" stopOpacity={0.28} />
                              <stop offset="95%" stopColor="#76010d" stopOpacity={0.02} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                          <XAxis
                            dataKey="label"
                            tick={{ fontSize: 11, fill: "#64748b" }}
                            tickLine={false}
                            axisLine={false}
                            interval="preserveStartEnd"
                          />
                          <YAxis
                            tick={{ fontSize: 11, fill: "#64748b" }}
                            tickLine={false}
                            axisLine={false}
                            tickFormatter={(v: number) => formatCompactINR(v)}
                            width={54}
                          />
                          <Tooltip
                            formatter={(val: number) => [formatINR(val), "Revenue"]}
                            contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                          />
                          <Area
                            type="monotone"
                            dataKey="revenue"
                            stroke="#76010d"
                            strokeWidth={2.25}
                            fill="url(#ownerRevGrad)"
                            isAnimationActive={false}
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Peak Sales Days & Peak Sales Hours */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Peak Sales Days</h3>
                    {salesQuery.data.peak_sales_days.length > 0 ? (
                      <div className="space-y-2">
                        {salesQuery.data.peak_sales_days.map((d, idx) => (
                          <div
                            key={d.date}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <span className="font-extrabold text-[#76010d] mr-2">#{idx + 1}</span>
                              <span className="font-bold text-slate-900">
                                {d.weekday}, {d.label}
                              </span>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(d.revenue)}</div>
                              <div className="text-[11px] text-slate-500">{formatCount(d.orders_count)} orders</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Peak Sales Hours (IST)</h3>
                    {salesQuery.data.peak_sales_hours.length > 0 ? (
                      <div className="space-y-2">
                        {salesQuery.data.peak_sales_hours.map((h, idx) => (
                          <div
                            key={h.hour}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <span className="font-extrabold text-[#76010d] mr-2">#{idx + 1}</span>
                              <span className="font-bold text-slate-900">{h.label}</span>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(h.revenue)}</div>
                              <div className="text-[11px] text-slate-500">{formatCount(h.orders_count)} orders</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 2. PRODUCT ANALYTICS ================= */}
            {section === "products" && productsQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Total Items Sold"
                    value={formatCount(productsQuery.data.summary.total_items_sold)}
                    hasData={productsQuery.data.has_data}
                  />
                  <StatTile
                    label="Item Sales Revenue"
                    value={formatINR(productsQuery.data.summary.total_item_revenue)}
                    hasData={productsQuery.data.has_data}
                  />
                  <StatTile
                    label="Distinct Items Sold"
                    value={formatCount(productsQuery.data.summary.distinct_items_sold)}
                    hasData={productsQuery.data.summary.distinct_items_sold > 0}
                  />
                  <StatTile
                    label="Menu Items With No Sales"
                    value={formatCount(productsQuery.data.summary.zero_sale_active_items_count)}
                    sublabel="Active menu items at 0 qty"
                    hasData={true}
                  />
                </div>

                {/* Category-wise Sales */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <h3 className="text-sm font-extrabold text-slate-900 mb-3">Category-Wise Sales</h3>
                  {productsQuery.data.category_sales.length > 0 ? (
                    <div className="space-y-3">
                      {productsQuery.data.category_sales.map((c) => (
                        <div key={c.category_name} className="space-y-1">
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <span className="truncate font-bold text-slate-900">{c.category_name}</span>
                            <span className="shrink-0 font-extrabold text-slate-900">
                              {formatINR(c.revenue)}{" "}
                              <span className="font-medium text-slate-500">
                                ({formatCount(c.quantity_sold)} qty • {c.revenue_share_percent}%)
                              </span>
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                            <div
                              className="h-full rounded-full bg-[#76010d]"
                              style={{ width: `${Math.max(5, Math.min(100, c.revenue_share_percent))}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Product Demand Trends (Top 5) */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <h3 className="text-sm font-extrabold text-slate-900">Product Demand Trends</h3>
                  <p className="text-[11px] text-slate-500 mb-3">Daily units sold for top items</p>
                  {productsQuery.data.product_demand_trends.has_data &&
                  productsQuery.data.product_demand_trends.points.length > 0 ? (
                    <>
                      <div className="h-[220px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <LineChart
                            data={productsQuery.data.product_demand_trends.points}
                            margin={{ top: 8, right: 8, left: -16, bottom: 0 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                            />
                            {productsQuery.data.product_demand_trends.series_names.map((name, idx) => (
                              <Line
                                key={name}
                                type="monotone"
                                dataKey={name}
                                stroke={TREND_LINE_COLORS[idx % TREND_LINE_COLORS.length]}
                                strokeWidth={2}
                                dot={false}
                                isAnimationActive={false}
                              />
                            ))}
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                      <div className="mt-3 flex flex-wrap gap-2">
                        {productsQuery.data.product_demand_trends.series_names.map((name, idx) => (
                          <span
                            key={name}
                            className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold text-slate-700"
                          >
                            <span
                              className="h-2.5 w-2.5 rounded-full shrink-0"
                              style={{ backgroundColor: TREND_LINE_COLORS[idx % TREND_LINE_COLORS.length] }}
                            />
                            <span className="truncate max-w-[160px]">{name}</span>
                          </span>
                        ))}
                      </div>
                    </>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Best & Lowest Selling Items (Card list — mobile-first, zero dense tables) */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3 flex items-center gap-1.5">
                      <TrendingUp className="h-4 w-4 text-emerald-600" /> Best-Selling Items
                    </h3>
                    {productsQuery.data.best_selling_items.length > 0 ? (
                      <div className="space-y-2">
                        {productsQuery.data.best_selling_items.map((it, idx) => (
                          <div
                            key={it.item_name}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="truncate font-bold text-slate-900">
                                #{idx + 1} {it.item_name}
                              </div>
                              <div className="truncate text-[11px] text-slate-500">{it.category_name}</div>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(it.revenue)}</div>
                              <div className="text-[11px] text-emerald-700 font-semibold">
                                {formatCount(it.quantity_sold)} sold
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3 flex items-center gap-1.5">
                      <TrendingDown className="h-4 w-4 text-amber-600" /> Lowest-Selling Items
                    </h3>
                    {productsQuery.data.lowest_selling_available &&
                    productsQuery.data.lowest_selling_items.length > 0 ? (
                      <div className="space-y-2">
                        {productsQuery.data.lowest_selling_items.map((it) => (
                          <div
                            key={it.item_name}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="truncate font-bold text-slate-900">{it.item_name}</div>
                              <div className="truncate text-[11px] text-slate-500">{it.category_name}</div>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(it.revenue)}</div>
                              <div className="text-[11px] text-slate-500">{formatCount(it.quantity_sold)} sold</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock message="Insufficient data (needs at least 2 distinct items sold)" />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 3. ORDER ANALYTICS ================= */}
            {section === "orders" && ordersQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-3 gap-3">
                  <StatTile
                    label="Total Orders"
                    value={formatCount(ordersQuery.data.summary.total_orders)}
                    sublabel={
                      ordersQuery.data.has_data
                        ? `${formatCount(ordersQuery.data.summary.verified_paid_orders)} verified paid`
                        : undefined
                    }
                    hasData={ordersQuery.data.has_data}
                  />
                  <StatTile
                    label="Completed Orders"
                    value={formatCount(ordersQuery.data.summary.completed_orders)}
                    sublabel={
                      ordersQuery.data.summary.completion_rate_percent !== null
                        ? `${formatPercent(ordersQuery.data.summary.completion_rate_percent)} of paid orders`
                        : undefined
                    }
                    hasData={ordersQuery.data.has_data}
                    tone="green"
                  />
                  <StatTile
                    label="Average Order Value"
                    value={formatINR(ordersQuery.data.summary.average_order_value)}
                    hasData={ordersQuery.data.summary.average_order_value !== null}
                  />
                  <StatTile
                    label="Cancelled Orders"
                    value={formatCount(ordersQuery.data.summary.cancelled_orders)}
                    sublabel="Excluded from sales"
                    hasData={ordersQuery.data.has_data}
                    tone={ordersQuery.data.summary.cancelled_orders > 0 ? "red" : "neutral"}
                  />
                  <StatTile
                    label="Failed Orders"
                    value={formatCount(ordersQuery.data.summary.failed_orders)}
                    sublabel="Payment failed"
                    hasData={ordersQuery.data.has_data}
                    tone={ordersQuery.data.summary.failed_orders > 0 ? "red" : "neutral"}
                  />
                  <StatTile
                    label="In Progress / Pending"
                    value={formatCount(
                      ordersQuery.data.summary.in_progress_orders + ordersQuery.data.summary.pending_payment_orders
                    )}
                    sublabel={`${formatCount(ordersQuery.data.summary.in_progress_orders)} active kitchen • ${formatCount(
                      ordersQuery.data.summary.pending_payment_orders
                    )} unpaid`}
                    hasData={ordersQuery.data.has_data}
                  />
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Orders by Hour (IST)</h3>
                    {ordersQuery.data.has_data ? (
                      <div className="h-[210px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={ordersQuery.data.orders_by_hour.filter(
                              (h) => h.hour >= 7 && h.hour <= 22 || h.total_orders > 0
                            )}
                            margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                            <XAxis
                              dataKey="short_label"
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                            />
                            <Bar
                              dataKey="total_orders"
                              name="Total Orders"
                              fill="#76010d"
                              radius={[5, 5, 0, 0]}
                              isAnimationActive={false}
                            />
                            <Bar
                              dataKey="completed_orders"
                              name="Completed"
                              fill="#059669"
                              radius={[5, 5, 0, 0]}
                              isAnimationActive={false}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Orders by Day</h3>
                    {ordersQuery.data.has_data ? (
                      <div className="h-[210px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={ordersQuery.data.orders_by_day}
                            margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                            />
                            <Bar
                              dataKey="completed_orders"
                              name="Completed"
                              fill="#059669"
                              radius={[5, 5, 0, 0]}
                              isAnimationActive={false}
                            />
                            <Bar
                              dataKey="cancelled_orders"
                              name="Cancelled"
                              fill="#dc2626"
                              radius={[5, 5, 0, 0]}
                              isAnimationActive={false}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 4. PAYMENT ANALYTICS ================= */}
            {section === "payments" && paymentsQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-3 gap-3">
                  <StatTile
                    label="Total Verified Payment Amount"
                    value={formatINR(paymentsQuery.data.summary.total_verified_payment_amount)}
                    sublabel={
                      paymentsQuery.data.summary.total_successful_payments_count > 0
                        ? `${formatCount(paymentsQuery.data.summary.total_successful_payments_count)} verified payments`
                        : "Deduplicated verified sales"
                    }
                    hasData={paymentsQuery.data.summary.total_successful_payments_count > 0}
                    tone="green"
                  />
                  <StatTile
                    label="Successful Razorpay Payments"
                    value={formatCount(paymentsQuery.data.summary.successful_razorpay_count)}
                    sublabel={
                      paymentsQuery.data.summary.successful_razorpay_amount !== null
                        ? formatINR(paymentsQuery.data.summary.successful_razorpay_amount)
                        : "Online Razorpay captures"
                    }
                    hasData={paymentsQuery.data.summary.successful_razorpay_count > 0}
                    tone="green"
                  />
                  <StatTile
                    label="Payment Success Rate"
                    value={formatPercent(paymentsQuery.data.summary.success_rate_percent)}
                    sublabel="Confirmed vs failed attempts"
                    hasData={paymentsQuery.data.summary.success_rate_percent !== null}
                  />
                  <StatTile
                    label="Failed Payments"
                    value={formatCount(paymentsQuery.data.summary.failed_payments_count)}
                    sublabel={
                      paymentsQuery.data.summary.failed_payments_amount !== null
                        ? `${formatINR(paymentsQuery.data.summary.failed_payments_amount)} • Excluded from revenue`
                        : "Excluded from revenue"
                    }
                    hasData={paymentsQuery.data.summary.failed_payments_count > 0}
                    tone="red"
                  />
                  <StatTile
                    label="Pending Payments"
                    value={formatCount(paymentsQuery.data.summary.pending_payments_count)}
                    sublabel={
                      paymentsQuery.data.summary.pending_payments_amount !== null
                        ? `${formatINR(paymentsQuery.data.summary.pending_payments_amount)} • Excluded from revenue`
                        : "Awaiting confirmation"
                    }
                    hasData={paymentsQuery.data.summary.pending_payments_count > 0}
                    tone="amber"
                  />
                </div>

                {/* Reconciliation Summary */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-extrabold text-slate-900 flex items-center gap-1.5">
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" /> Payment Reconciliation Statistics
                    </h3>
                    {paymentsQuery.data.summary.duplicate_confirmed_records_excluded > 0 && (
                      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-800">
                        {paymentsQuery.data.summary.duplicate_confirmed_records_excluded} duplicate records excluded
                      </span>
                    )}
                  </div>

                  {paymentsQuery.data.has_data ? (
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                      <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3">
                        <div className="text-[11px] font-bold text-emerald-800">Matched</div>
                        <div className="mt-1 text-lg font-extrabold text-emerald-900">
                          {formatCount(paymentsQuery.data.reconciliation.matched_count)}
                        </div>
                      </div>
                      <div className="rounded-xl border border-red-200 bg-red-50/70 p-3">
                        <div className="text-[11px] font-bold text-red-700">Discrepancies</div>
                        <div className="mt-1 text-lg font-extrabold text-red-800">
                          {formatCount(paymentsQuery.data.reconciliation.discrepancy_count)}
                        </div>
                      </div>
                      <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3">
                        <div className="text-[11px] font-bold text-amber-800">Pending / Failed</div>
                        <div className="mt-1 text-lg font-extrabold text-amber-900">
                          {formatCount(
                            paymentsQuery.data.reconciliation.pending_count +
                              paymentsQuery.data.reconciliation.failed_count
                          )}
                        </div>
                      </div>
                      <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                        <div className="text-[11px] font-bold text-slate-600">Unreconciled</div>
                        <div className="mt-1 text-lg font-extrabold text-slate-900">
                          {formatCount(paymentsQuery.data.reconciliation.unreconciled_count)}
                        </div>
                      </div>
                    </div>
                  ) : (
                    <EmptyBlock />
                  )}

                  {paymentsQuery.data.method_breakdown.length > 0 && (
                    <div className="border-t border-slate-100 pt-3">
                      <div className="mb-2 text-xs font-bold text-slate-700">Verified Payment Methods</div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {paymentsQuery.data.method_breakdown.map((m) => (
                          <div
                            key={m.method}
                            className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/80 px-3 py-2 text-xs"
                          >
                            <span className="font-bold uppercase text-slate-700">{m.method}</span>
                            <span className="font-extrabold text-slate-900">
                              {formatINR(m.amount)}{" "}
                              <span className="font-medium text-slate-500">({formatCount(m.count)})</span>
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ================= 5. OPERATIONAL ANALYTICS ================= */}
            {section === "operations" && opsQuery.data && (
              <div className="space-y-4">
                {/* Strictly the Two Existing Cafeteria Counters */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">
                      Counter-Wise Order Distribution
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      Workload balance across the two cafeteria pickup counters
                    </p>
                  </div>

                  {opsQuery.data.counters.length > 0 ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      {opsQuery.data.counters.map((cnt) => (
                        <div
                          key={cnt.counter_id}
                          className="rounded-xl border border-slate-200 bg-[#fdf8f0]/60 p-3.5 space-y-2"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <span className="inline-block rounded-md bg-[#76010d] px-2 py-0.5 text-[10px] font-extrabold text-white">
                                {cnt.counter_code}
                              </span>
                              <div className="mt-1 truncate text-sm font-extrabold text-slate-900">
                                {cnt.counter_name}
                              </div>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="text-lg font-extrabold text-[#380106]">
                                {formatCount(cnt.orders_count)}
                              </div>
                              <div className="text-[10px] font-semibold text-slate-500">orders</div>
                            </div>
                          </div>

                          <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                            <div
                              className="h-full rounded-full bg-[#76010d]"
                              style={{ width: `${cnt.share_percent ?? 0}%` }}
                            />
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] font-semibold text-slate-600">
                            <span>Share: {formatPercent(cnt.share_percent)}</span>
                            <span>Revenue: {cnt.orders_count > 0 ? formatINR(cnt.revenue) : NO_DATA_LABEL}</span>
                          </div>
                          <div className="text-[11px] text-slate-500">
                            Avg prep: {formatMinutes(cnt.avg_prep_minutes)}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Processing Time & Peak Demand KPIs */}
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Avg Kitchen Prep Time"
                    value={formatMinutes(opsQuery.data.processing_time.avg_prep_minutes)}
                    sublabel={
                      opsQuery.data.processing_time.prep_sample_size > 0
                        ? `From ${formatCount(opsQuery.data.processing_time.prep_sample_size)} timed orders`
                        : "Needs confirmed→ready timestamps"
                    }
                    hasData={opsQuery.data.processing_time.avg_prep_minutes !== null}
                  />
                  <StatTile
                    label="Avg Full Pickup Time"
                    value={formatMinutes(opsQuery.data.processing_time.avg_fulfillment_minutes)}
                    sublabel={
                      opsQuery.data.processing_time.fulfillment_sample_size > 0
                        ? `From ${formatCount(opsQuery.data.processing_time.fulfillment_sample_size)} completed orders`
                        : "Needs confirmed→collected timestamps"
                    }
                    hasData={opsQuery.data.processing_time.avg_fulfillment_minutes !== null}
                  />
                  <StatTile
                    label="Peak Hour"
                    value={opsQuery.data.peak_hour_demand.peak_hour_label || NO_DATA_LABEL}
                    sublabel={
                      opsQuery.data.peak_hour_demand.has_data
                        ? `${formatCount(opsQuery.data.peak_hour_demand.peak_hour_orders)} orders`
                        : undefined
                    }
                    hasData={opsQuery.data.peak_hour_demand.has_data}
                  />
                  <StatTile
                    label="Busiest 2-Hour Window"
                    value={opsQuery.data.peak_hour_demand.busiest_window_label || NO_DATA_LABEL}
                    hasData={Boolean(opsQuery.data.peak_hour_demand.busiest_window_label)}
                  />
                </div>

                {/* Peak Hour Demand & Daily Order Trend Charts */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3 flex items-center gap-1.5">
                      <Clock className="h-4 w-4 text-[#76010d]" /> Peak-Hour Demand (IST)
                    </h3>
                    {opsQuery.data.peak_hour_demand.has_data ? (
                      <div className="h-[210px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={opsQuery.data.peak_hour_demand.hourly_demand}
                            margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                            <XAxis
                              dataKey="short_label"
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                            />
                            <Bar
                              dataKey="orders_count"
                              name="Paid Orders"
                              fill="#76010d"
                              radius={[5, 5, 0, 0]}
                              isAnimationActive={false}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Daily Order Trends</h3>
                    {opsQuery.data.has_data ? (
                      <div className="h-[210px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart
                            data={opsQuery.data.daily_order_trends}
                            margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                          >
                            <defs>
                              <linearGradient id="ownerOpsGrad" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="5%" stopColor="#059669" stopOpacity={0.28} />
                                <stop offset="95%" stopColor="#059669" stopOpacity={0.02} />
                              </linearGradient>
                            </defs>
                            <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b" }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              contentStyle={{ borderRadius: "12px", border: "1px solid #e2e8f0", fontSize: "12px" }}
                            />
                            <Area
                              type="monotone"
                              dataKey="orders_count"
                              name="Paid Orders"
                              stroke="#059669"
                              strokeWidth={2.25}
                              fill="url(#ownerOpsGrad)"
                              isAnimationActive={false}
                            />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </OwnerLayout>
  );
};
