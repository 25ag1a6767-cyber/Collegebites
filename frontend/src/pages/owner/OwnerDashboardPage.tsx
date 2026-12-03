import React from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  Award,
  CalendarDays,
  CheckCircle2,
  IndianRupee,
  ShoppingBag,
  TrendingDown,
  TrendingUp,
  Utensils,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiError, ownerApi } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import type { OwnerOverviewResponse } from "../../types/owner";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatINR,
  formatIstDateLabel,
  formatIstTimeLabel,
  formatPercent,
} from "./OwnerFormatters";
import { OwnerLayout } from "./OwnerLayout";

function getIstGreeting(): string {
  try {
    const hourStr = new Intl.DateTimeFormat("en-IN", {
      hour: "numeric",
      hour12: false,
      timeZone: "Asia/Kolkata",
    }).format(new Date());
    const hr = Number(hourStr);
    if (hr < 12) return "Good morning";
    if (hr < 17) return "Good afternoon";
    return "Good evening";
  } catch {
    return "Welcome";
  }
}

interface MetricCardProps {
  label: string;
  value: string;
  sublabel?: string;
  hasData: boolean;
  highlight?: "primary" | "green" | "red" | "neutral";
  icon?: React.ReactNode;
}

const MetricCard: React.FC<MetricCardProps> = ({
  label,
  value,
  sublabel,
  hasData,
  highlight = "neutral",
  icon,
}) => {
  const containerStyles =
    highlight === "primary"
      ? "border-[#76010d]/25 bg-gradient-to-br from-[#380106] to-[#76010d] text-white shadow-md"
      : highlight === "green"
      ? "border-emerald-200/80 bg-emerald-50/60 text-slate-900 shadow-sm"
      : highlight === "red"
      ? "border-red-200/80 bg-red-50/70 text-slate-900 shadow-sm"
      : "border-slate-200/90 bg-white text-slate-900 shadow-sm";

  const labelCls =
    highlight === "primary"
      ? "text-[#fdedce]/90"
      : highlight === "red"
      ? "text-red-700"
      : highlight === "green"
      ? "text-emerald-800"
      : "text-slate-500";

  const valueCls =
    highlight === "primary"
      ? hasData
        ? "text-white"
        : "text-[#fdedce]/80 text-base sm:text-lg"
      : highlight === "red"
      ? hasData
        ? "text-red-700"
        : "text-slate-500 text-sm sm:text-base"
      : highlight === "green"
      ? hasData
        ? "text-emerald-800"
        : "text-slate-500 text-sm sm:text-base"
      : hasData
      ? "text-slate-900"
      : "text-slate-400 text-sm sm:text-base";

  const subCls =
    highlight === "primary"
      ? "text-[#fdedce]/80"
      : highlight === "red"
      ? "text-red-600/90"
      : "text-slate-500";

  return (
    <div className={`min-w-0 rounded-2xl border p-3.5 sm:p-4 flex flex-col justify-between gap-2 ${containerStyles}`}>
      <div className="flex items-start justify-between gap-2">
        <span className={`text-[11px] sm:text-xs font-bold leading-snug ${labelCls}`}>{label}</span>
        {icon ? <span className="shrink-0 opacity-85">{icon}</span> : null}
      </div>
      <div className="min-w-0">
        <div className={`truncate text-lg sm:text-2xl font-extrabold tracking-tight ${valueCls}`}>
          {hasData ? value : NO_DATA_LABEL}
        </div>
        {sublabel ? (
          <div className={`mt-1 truncate text-[11px] font-medium ${subCls}`}>{sublabel}</div>
        ) : null}
      </div>
    </div>
  );
};

const ChartEmptyState: React.FC<{ message?: string }> = ({ message = NO_DATA_LABEL }) => (
  <div className="flex h-[200px] w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-4 text-center">
    <p className="text-sm font-bold text-slate-500">{message}</p>
    <p className="mt-1 text-xs text-slate-400">Charts populate automatically from verified cafeteria payments.</p>
  </div>
);

export const OwnerDashboardPage: React.FC = () => {
  const { user } = useAppStore();

  const {
    data,
    isLoading,
    isFetching,
    error,
    refetch,
  } = useQuery<OwnerOverviewResponse>({
    queryKey: ["owner-analytics-overview"],
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get("/analytics/overview")).data,
  });

  const sym = data?.currency_symbol || "₹";
  const firstName = user?.full_name?.split(" ")[0] || "Owner";

  return (
    <OwnerLayout
      title="Owner Dashboard"
      subtitle={data?.college_name || "CollegeBites Cafeteria"}
      onRefresh={() => void refetch()}
      isRefreshing={isFetching}
    >
      {isLoading ? (
        <div className="space-y-4 animate-pulse">
          <div className="h-24 rounded-2xl bg-[#380106]/15" />
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="h-24 rounded-2xl bg-white border border-slate-200" />
            ))}
          </div>
          <div className="h-56 rounded-2xl bg-white border border-slate-200" />
        </div>
      ) : error ? (
        <div className="rounded-2xl border border-red-200 bg-white p-6 text-center shadow-sm">
          <AlertTriangle className="mx-auto h-8 w-8 text-red-600" />
          <h2 className="mt-2 text-base font-extrabold text-slate-900">Unable to load cafeteria analytics</h2>
          <p className="mt-1 text-xs text-slate-600">
            {getApiError(error, "Please check your connection and try again.")}
          </p>
          <button
            type="button"
            onClick={() => void refetch()}
            className="mt-4 inline-flex h-10 items-center justify-center rounded-xl bg-[#76010d] px-4 text-xs font-bold text-white shadow-sm hover:bg-[#5d010a]"
          >
            Try Again
          </button>
        </div>
      ) : data ? (
        <div className="space-y-6">
          {/* Executive Welcome Banner */}
          <section className="rounded-2xl bg-gradient-to-br from-[#380106] via-[#5d010a] to-[#76010d] p-4 sm:p-5 text-white shadow-md">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="text-xs font-semibold text-[#fdedce]/90">
                  {getIstGreeting()}, {firstName}
                </p>
                <h1 className="mt-0.5 text-lg sm:text-xl font-extrabold tracking-tight text-white">
                  Cafeteria Business Overview
                </h1>
              </div>
              <div className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-3 py-1 text-[11px] font-bold text-[#fdedce]">
                <CalendarDays className="h-3.5 w-3.5 shrink-0" />
                <span>{formatIstDateLabel(data.today_date)}</span>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-white/15 pt-2.5 text-[11px] text-[#fdedce]/85">
              <span>Verified payments only • Cancelled &amp; failed excluded</span>
              <span>Updated {formatIstTimeLabel(data.generated_at)} IST</span>
            </div>
          </section>

          {/* A. Sales Overview */}
          <section aria-labelledby="sales-overview-heading" className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 id="sales-overview-heading" className="text-sm sm:text-base font-extrabold text-[#380106]">
                Sales Overview
              </h2>
              <span className="text-[11px] font-semibold text-slate-500">Asia/Kolkata (IST)</span>
            </div>

            <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-3 gap-3">
              <MetricCard
                label="Today's Total Sales"
                value={formatINR(data.sales_overview.today_sales.amount, sym)}
                sublabel={
                  data.sales_overview.today_sales.has_data
                    ? `${formatCount(data.sales_overview.today_sales.orders_count)} paid orders today`
                    : "No verified sales today"
                }
                hasData={data.sales_overview.today_sales.has_data}
                highlight="primary"
                icon={<IndianRupee className="h-4 w-4 text-[#fdedce]" />}
              />
              <MetricCard
                label="Yesterday's Total Sales"
                value={formatINR(data.sales_overview.yesterday_sales.amount, sym)}
                sublabel={
                  data.sales_overview.yesterday_sales.has_data
                    ? `${formatCount(data.sales_overview.yesterday_sales.orders_count)} paid orders`
                    : "No verified sales yesterday"
                }
                hasData={data.sales_overview.yesterday_sales.has_data}
              />
              <MetricCard
                label="This Week's Sales"
                value={formatINR(data.sales_overview.this_week_sales.amount, sym)}
                sublabel={
                  data.sales_overview.this_week_sales.has_data
                    ? `${formatCount(data.sales_overview.this_week_sales.orders_count)} paid orders (Mon–Today)`
                    : "Mon–Today"
                }
                hasData={data.sales_overview.this_week_sales.has_data}
              />
              <MetricCard
                label="This Month's Sales"
                value={formatINR(data.sales_overview.this_month_sales.amount, sym)}
                sublabel={
                  data.sales_overview.this_month_sales.has_data
                    ? `${formatCount(data.sales_overview.this_month_sales.orders_count)} paid orders this month`
                    : "Current calendar month"
                }
                hasData={data.sales_overview.this_month_sales.has_data}
              />
              <MetricCard
                label="Total Completed Orders"
                value={formatCount(data.sales_overview.total_completed_orders.count)}
                sublabel={
                  data.sales_overview.total_completed_orders.has_data
                    ? `${formatCount(data.sales_overview.total_completed_orders.today_count)} collected today`
                    : "Verified handed-over orders"
                }
                hasData={data.sales_overview.total_completed_orders.has_data}
                icon={<ShoppingBag className="h-4 w-4 text-slate-400" />}
              />
              <MetricCard
                label="Average Order Value"
                value={formatINR(data.sales_overview.average_order_value.amount, sym)}
                sublabel={
                  data.sales_overview.average_order_value.today_amount !== null
                    ? `Today: ${formatINR(data.sales_overview.average_order_value.today_amount, sym)}`
                    : data.sales_overview.average_order_value.has_data
                    ? `Across ${formatCount(data.sales_overview.average_order_value.orders_count)} paid orders`
                    : "Verified paid orders"
                }
                hasData={data.sales_overview.average_order_value.has_data}
              />
            </div>
          </section>

          {/* B. Business Overview */}
          <section aria-labelledby="business-overview-heading" className="space-y-3">
            <h2 id="business-overview-heading" className="text-sm sm:text-base font-extrabold text-[#380106]">
              Business Overview
            </h2>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              <MetricCard
                label="Total Items Sold Today"
                value={formatCount(data.business_overview.total_items_sold_today.quantity)}
                sublabel={
                  data.business_overview.total_items_sold_today.has_data
                    ? `Across ${formatCount(data.business_overview.total_items_sold_today.orders_count)} orders today`
                    : "Units sold today"
                }
                hasData={data.business_overview.total_items_sold_today.has_data}
                icon={<Utensils className="h-4 w-4 text-slate-400" />}
              />

              {/* Sales Growth vs Previous Day */}
              <div
                className={`min-w-0 rounded-2xl border p-3.5 sm:p-4 flex flex-col justify-between gap-2 shadow-sm ${
                  data.business_overview.daily_sales_growth.direction === "up"
                    ? "border-emerald-200 bg-emerald-50/70"
                    : data.business_overview.daily_sales_growth.direction === "down"
                    ? "border-red-200 bg-red-50/70"
                    : "border-slate-200 bg-white"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-[11px] sm:text-xs font-bold text-slate-600">
                    Today vs Yesterday Growth
                  </span>
                  {data.business_overview.daily_sales_growth.direction === "up" ? (
                    <TrendingUp className="h-4 w-4 shrink-0 text-emerald-600" />
                  ) : data.business_overview.daily_sales_growth.direction === "down" ? (
                    <TrendingDown className="h-4 w-4 shrink-0 text-red-600" />
                  ) : null}
                </div>
                <div className="min-w-0">
                  {data.business_overview.daily_sales_growth.has_data ? (
                    <div
                      className={`text-lg sm:text-2xl font-extrabold tracking-tight ${
                        data.business_overview.daily_sales_growth.direction === "up"
                          ? "text-emerald-700"
                          : data.business_overview.daily_sales_growth.direction === "down"
                          ? "text-red-700"
                          : "text-slate-900"
                      }`}
                    >
                      {formatPercent(data.business_overview.daily_sales_growth.growth_percent, true)}
                    </div>
                  ) : (
                    <div className="text-sm sm:text-base font-extrabold text-slate-400">{NO_DATA_LABEL}</div>
                  )}
                  <div className="mt-1 truncate text-[11px] font-medium text-slate-500">
                    {data.business_overview.daily_sales_growth.note}
                  </div>
                </div>
              </div>

              {/* Most Selling Food Item */}
              <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-3.5 sm:p-4 flex flex-col justify-between gap-2 shadow-sm">
                <div className="flex items-start justify-between gap-2">
                  <span className="text-[11px] sm:text-xs font-bold text-slate-500">Most Selling Food Item</span>
                  <Award className="h-4 w-4 shrink-0 text-amber-500" />
                </div>
                <div className="min-w-0">
                  {data.business_overview.most_selling_item.has_data ? (
                    <>
                      <div className="truncate text-base sm:text-lg font-extrabold text-slate-900">
                        {data.business_overview.most_selling_item.item_name}
                      </div>
                      <div className="mt-1 truncate text-[11px] font-semibold text-emerald-700">
                        {formatCount(data.business_overview.most_selling_item.quantity_sold)} sold •{" "}
                        {formatINR(data.business_overview.most_selling_item.revenue, sym)} (
                        {data.business_overview.most_selling_item.period_label})
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="text-sm sm:text-base font-extrabold text-slate-400">{NO_DATA_LABEL}</div>
                      <div className="mt-1 text-[11px] text-slate-400">
                        {data.business_overview.most_selling_item.period_label}
                      </div>
                    </>
                  )}
                </div>
              </div>

              {/* Least Selling Food Item (strictly when sufficient data exists) */}
              <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-3.5 sm:p-4 flex flex-col justify-between gap-2 shadow-sm">
                <span className="text-[11px] sm:text-xs font-bold text-slate-500">Least Selling Food Item</span>
                <div className="min-w-0">
                  {data.business_overview.least_selling_item.has_data ? (
                    <>
                      <div className="truncate text-base sm:text-lg font-extrabold text-slate-900">
                        {data.business_overview.least_selling_item.item_name}
                      </div>
                      <div className="mt-1 truncate text-[11px] font-medium text-slate-500">
                        {formatCount(data.business_overview.least_selling_item.quantity_sold)} sold •{" "}
                        {formatINR(data.business_overview.least_selling_item.revenue, sym)} (
                        {data.business_overview.least_selling_item.period_label})
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="text-sm sm:text-base font-extrabold text-slate-400">{NO_DATA_LABEL}</div>
                      <div className="mt-1 truncate text-[11px] text-slate-400">
                        {data.business_overview.least_selling_item.period_label}
                      </div>
                    </>
                  )}
                </div>
              </div>

              {/* Total Successful Payments */}
              <MetricCard
                label="Total Successful Payments"
                value={formatCount(data.business_overview.total_successful_payments.count)}
                sublabel={
                  data.business_overview.total_successful_payments.has_data
                    ? `Verified ${formatINR(data.business_overview.total_successful_payments.amount, sym)} (${formatCount(
                        data.business_overview.total_successful_payments.today_count
                      )} today)`
                    : "Verified confirmed payments"
                }
                hasData={data.business_overview.total_successful_payments.has_data}
                highlight="green"
                icon={<CheckCircle2 className="h-4 w-4 text-emerald-600" />}
              />

              {/* Failed Payments — strictly separated from revenue */}
              <MetricCard
                label="Failed Payments"
                value={formatCount(data.business_overview.failed_payments.count)}
                sublabel={
                  data.business_overview.failed_payments.has_data
                    ? `${formatCount(data.business_overview.failed_payments.today_count)} today • Excluded from revenue`
                    : "Excluded from sales revenue"
                }
                hasData={data.business_overview.failed_payments.has_data}
                highlight="red"
                icon={<AlertTriangle className="h-4 w-4 text-red-600" />}
              />
            </div>
          </section>

          {/* C. Simple Visual Analytics */}
          <section aria-labelledby="visual-analytics-heading" className="space-y-4">
            <h2 id="visual-analytics-heading" className="text-sm sm:text-base font-extrabold text-[#380106]">
              Simple Visual Analytics
            </h2>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Today's Hourly Sales */}
              <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">Today&apos;s Hourly Sales</h3>
                    <p className="text-[11px] text-slate-500">Verified sales by hour (IST)</p>
                  </div>
                </div>
                {data.charts.today_hourly_sales.has_data ? (
                  <div className="h-[210px] w-full min-w-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={data.charts.today_hourly_sales.points}
                        margin={{ top: 8, right: 8, left: -12, bottom: 0 }}
                      >
                        <defs>
                          <linearGradient id="ownerHourlyGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#76010d" stopOpacity={0.28} />
                            <stop offset="95%" stopColor="#76010d" stopOpacity={0.02} />
                          </linearGradient>
                        </defs>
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
                          tickFormatter={(v: number) => formatCompactINR(v, sym)}
                          width={52}
                        />
                        <Tooltip
                          formatter={(value: number) => [formatINR(value, sym), "Sales"]}
                          labelFormatter={(_, payload) =>
                            payload?.[0]?.payload?.label
                              ? `${payload[0].payload.label} • ${payload[0].payload.orders_count} orders`
                              : ""
                          }
                          contentStyle={{
                            borderRadius: "12px",
                            border: "1px solid #e2e8f0",
                            fontSize: "12px",
                          }}
                        />
                        <Area
                          type="monotone"
                          dataKey="revenue"
                          stroke="#76010d"
                          strokeWidth={2.25}
                          fill="url(#ownerHourlyGrad)"
                          isAnimationActive={false}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <ChartEmptyState message="No hourly sales recorded today yet" />
                )}
              </div>

              {/* Last 7 Days Sales */}
              <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">Last 7 Days Sales</h3>
                    <p className="text-[11px] text-slate-500">Daily verified cafeteria revenue</p>
                  </div>
                </div>
                {data.charts.last_7_days_sales.has_data ? (
                  <div className="h-[210px] w-full min-w-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={data.charts.last_7_days_sales.points}
                        margin={{ top: 8, right: 8, left: -12, bottom: 0 }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                        <XAxis
                          dataKey="short_label"
                          tick={{ fontSize: 11, fill: "#64748b" }}
                          tickLine={false}
                          axisLine={false}
                        />
                        <YAxis
                          tick={{ fontSize: 11, fill: "#64748b" }}
                          tickLine={false}
                          axisLine={false}
                          tickFormatter={(v: number) => formatCompactINR(v, sym)}
                          width={52}
                        />
                        <Tooltip
                          formatter={(value: number) => [formatINR(value, sym), "Revenue"]}
                          labelFormatter={(_, payload) =>
                            payload?.[0]?.payload?.label
                              ? `${payload[0].payload.label} • ${payload[0].payload.orders_count} orders`
                              : ""
                          }
                          contentStyle={{
                            borderRadius: "12px",
                            border: "1px solid #e2e8f0",
                            fontSize: "12px",
                          }}
                        />
                        <Bar
                          dataKey="revenue"
                          fill="#76010d"
                          radius={[6, 6, 0, 0]}
                          maxBarSize={36}
                          isAnimationActive={false}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <ChartEmptyState message="No sales recorded in the last 7 days" />
                )}
              </div>
            </div>

            {/* Top 5 Selling Food Items — Clean Mobile-Friendly Ranked Bars */}
            <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-extrabold text-slate-900">Top 5 Selling Food Items</h3>
                  <p className="text-[11px] text-slate-500">
                    Ranked by units sold ({data.charts.top_5_items.period_label})
                  </p>
                </div>
              </div>

              {data.charts.top_5_items.has_data ? (
                <div className="space-y-3">
                  {data.charts.top_5_items.items.map((item, idx) => {
                    const maxQty = data.charts.top_5_items.items[0]?.quantity_sold || 1;
                    const pct = Math.max(8, Math.round((item.quantity_sold / maxQty) * 100));
                    return (
                      <div key={item.item_name} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-xs sm:text-sm">
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-[#fdf8f0] border border-[#76010d]/20 text-[11px] font-extrabold text-[#76010d]">
                              #{idx + 1}
                            </span>
                            <div className="min-w-0">
                              <div className="truncate font-bold text-slate-900">{item.item_name}</div>
                              <div className="truncate text-[11px] text-slate-500">{item.category_name}</div>
                            </div>
                          </div>
                          <div className="shrink-0 text-right">
                            <div className="font-extrabold text-slate-900">
                              {formatINR(item.revenue, sym)}
                            </div>
                            <div className="text-[11px] font-semibold text-slate-500">
                              {formatCount(item.quantity_sold)} sold
                            </div>
                          </div>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-[#380106] to-[#76010d]"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <ChartEmptyState message="No item sales data available yet" />
              )}
            </div>
          </section>

          {/* Prominent View More Analytics CTA */}
          <section className="pt-1">
            <Link
              to="/owner/analytics"
              className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-2xl bg-[#76010d] px-5 py-3.5 text-sm sm:text-base font-extrabold text-white shadow-md transition hover:bg-[#5d010a] active:scale-[0.99]"
            >
              <span>View More Analytics</span>
              <ArrowRight className="h-5 w-5" />
            </Link>
          </section>
        </div>
      ) : null}
    </OwnerLayout>
  );
};
