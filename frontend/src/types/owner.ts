export type OwnerDatePreset =
  | "today"
  | "yesterday"
  | "last_7_days"
  | "last_30_days"
  | "this_month"
  | "custom";

export interface OwnerPeriodMeta {
  preset: string;
  start_date: string;
  end_date: string;
  previous_start_date: string;
  previous_end_date: string;
  days_count: number;
  timezone: string;
}

export interface OwnerItemMetric {
  item_name: string;
  category_name: string;
  quantity_sold: number;
  revenue: number;
  order_count: number;
  revenue_share_percent: number;
}

export interface OwnerOverviewResponse {
  college_name: string;
  currency_symbol: string;
  timezone: string;
  today_date: string;
  yesterday_date: string;
  generated_at: string;
  sales_overview: {
    today_sales: { amount: number | null; orders_count: number; has_data: boolean };
    yesterday_sales: { amount: number | null; orders_count: number; has_data: boolean };
    this_week_sales: {
      amount: number | null;
      orders_count: number;
      start_date: string;
      end_date: string;
      has_data: boolean;
    };
    this_month_sales: {
      amount: number | null;
      orders_count: number;
      start_date: string;
      end_date: string;
      has_data: boolean;
    };
    total_completed_orders: { count: number | null; today_count: number; has_data: boolean };
    average_order_value: {
      amount: number | null;
      today_amount: number | null;
      this_month_amount: number | null;
      orders_count: number;
      has_data: boolean;
    };
  };
  business_overview: {
    total_items_sold_today: { quantity: number | null; orders_count: number; has_data: boolean };
    most_selling_item: {
      item_name: string | null;
      category_name: string | null;
      quantity_sold: number | null;
      revenue: number | null;
      period_label: string;
      has_data: boolean;
    };
    least_selling_item: {
      item_name: string | null;
      category_name: string | null;
      quantity_sold: number | null;
      revenue: number | null;
      period_label: string;
      has_data: boolean;
    };
    daily_sales_growth: {
      has_data: boolean;
      growth_percent: number | null;
      delta_amount: number | null;
      direction: "up" | "down" | "flat" | "none";
      note: string;
    };
    total_successful_payments: {
      count: number | null;
      amount: number | null;
      today_count: number;
      today_amount: number | null;
      has_data: boolean;
    };
    failed_payments: {
      count: number | null;
      amount: number | null;
      today_count: number;
      today_amount: number | null;
      excluded_from_revenue: boolean;
      has_data: boolean;
    };
    peak_ordering_hour?: {
      hour: number | null;
      label: string | null;
      orders_count: number;
      revenue: number | null;
      period_label: string;
      has_data: boolean;
    };
    payment_success_rate?: {
      rate_percent: number | null;
      today_rate_percent: number | null;
      confirmed_count: number;
      failed_count: number;
      has_data: boolean;
    };
    order_completion_rate?: {
      rate_percent: number | null;
      today_rate_percent: number | null;
      completed_count: number;
      paid_orders_count: number;
      has_data: boolean;
    };
    active_customers?: {
      today_count: number;
      last_30d_count: number;
      repeat_customers_30d: number;
      repeat_rate_percent: number | null;
      guest_orders_30d: number;
      has_data: boolean;
    };
  };
  charts: {
    today_hourly_sales: {
      has_data: boolean;
      points: { hour: number; label: string; short_label: string; revenue: number; orders_count: number }[];
    };
    last_7_days_sales: {
      has_data: boolean;
      points: { date: string; label: string; short_label: string; revenue: number; orders_count: number }[];
    };
    top_5_items: {
      has_data: boolean;
      period_label: string;
      items: OwnerItemMetric[];
    };
  };
}

export interface OwnerSalesResponse {
  period: OwnerPeriodMeta;
  has_data: boolean;
  summary: {
    total_revenue: number | null;
    total_verified_orders: number | null;
    average_order_value: number | null;
  };
  period_comparison: {
    has_comparison_data: boolean;
    current_revenue: number | null;
    previous_revenue: number | null;
    revenue_change_amount: number | null;
    revenue_change_percent: number | null;
    current_orders: number;
    previous_orders: number;
    orders_change_percent: number | null;
  };
  daily_revenue: {
    date: string;
    label: string;
    weekday: string;
    revenue: number;
    orders_count: number;
    average_order_value: number | null;
  }[];
  weekly_revenue: { week: string; start_date: string; label: string; revenue: number; orders_count: number }[];
  monthly_revenue: { month: string; label: string; revenue: number; orders_count: number }[];
  peak_sales_days: {
    date: string;
    label: string;
    weekday: string;
    revenue: number;
    orders_count: number;
  }[];
  peak_sales_hours: { hour: number; label: string; revenue: number; orders_count: number }[];
}

export interface OwnerProductsResponse {
  period: OwnerPeriodMeta;
  has_data: boolean;
  summary: {
    total_items_sold: number | null;
    total_item_revenue: number | null;
    distinct_items_sold: number;
    zero_sale_active_items_count: number;
  };
  best_selling_items: OwnerItemMetric[];
  lowest_selling_items: OwnerItemMetric[];
  lowest_selling_available: boolean;
  item_breakdown: OwnerItemMetric[];
  category_sales: {
    category_name: string;
    quantity_sold: number;
    order_count: number;
    revenue: number;
    revenue_share_percent: number;
  }[];
  product_demand_trends: {
    has_data: boolean;
    series_names: string[];
    points: Record<string, string | number>[];
  };
}

export interface OwnerOrdersResponse {
  period: OwnerPeriodMeta;
  has_data: boolean;
  summary: {
    total_orders: number | null;
    verified_paid_orders: number;
    completed_orders: number;
    in_progress_orders: number;
    cancelled_orders: number;
    failed_orders: number;
    pending_payment_orders: number;
    average_order_value: number | null;
    completion_rate_percent: number | null;
  };
  status_breakdown: { status: string; count: number }[];
  orders_by_hour: {
    hour: number;
    label: string;
    short_label: string;
    total_orders: number;
    completed_orders: number;
    revenue: number;
  }[];
  orders_by_day: {
    date: string;
    label: string;
    weekday: string;
    total_orders: number;
    completed_orders: number;
    cancelled_orders: number;
    failed_orders: number;
  }[];
}

export interface OwnerPaymentsResponse {
  period: OwnerPeriodMeta;
  has_data: boolean;
  summary: {
    successful_razorpay_count: number;
    successful_razorpay_amount: number | null;
    total_successful_payments_count: number;
    total_verified_payment_amount: number | null;
    failed_payments_count: number;
    failed_payments_amount: number | null;
    pending_payments_count: number;
    pending_payments_amount: number | null;
    success_rate_percent: number | null;
    duplicate_confirmed_records_excluded: number;
  };
  method_breakdown: { method: string; count: number; amount: number }[];
  reconciliation: {
    has_reconciliation_records: boolean;
    matched_count: number;
    discrepancy_count: number;
    pending_count: number;
    failed_count: number;
    unreconciled_count: number;
    total_discrepancy_amount: number;
    last_reconciliation_at: string | null;
  };
}

export interface OwnerOperationsResponse {
  period: OwnerPeriodMeta;
  has_data: boolean;
  counters: {
    counter_id: string;
    counter_code: string;
    counter_name: string;
    orders_count: number;
    completed_orders: number;
    revenue: number;
    share_percent: number | null;
    avg_prep_minutes: number | null;
  }[];
  processing_time: {
    has_reliable_timestamps: boolean;
    avg_prep_minutes: number | null;
    avg_fulfillment_minutes: number | null;
    prep_sample_size: number;
    fulfillment_sample_size: number;
  };
  peak_hour_demand: {
    has_data: boolean;
    peak_hour_label: string | null;
    peak_hour_orders: number;
    peak_hour_revenue: number | null;
    busiest_window_label: string | null;
    hourly_demand: { hour: number; label: string; short_label: string; orders_count: number }[];
  };
  daily_order_trends: {
    date: string;
    label: string;
    weekday: string;
    orders_count: number;
    completed_orders: number;
    delayed_orders: number;
  }[];
}

export interface OwnerAdvancedResponse {
  period: OwnerPeriodMeta;
  demand_forecasting: {
    canteen_name: string;
    status: string;
    message?: string | null;
    historical_days_available?: number | null;
    minimum_required_days?: number;
    active_model?: {
      algorithm: string;
      model_version: string;
      historical_days_used: number;
      mae: number | null;
      mape: number | null;
    } | null;
    next_day_top_items: {
      food_item_name: string;
      predicted_quantity: number;
      recommended_prep_quantity?: number;
      confidence_level?: string;
    }[];
    seven_day_top_items: {
      food_item_name: string;
      total_predicted_quantity: number;
    }[];
    potential_shortages: {
      ingredient_name: string;
      usable_stock: string;
      forecasted_7d_requirement: string;
      projected_deficit: string;
      unit: string;
    }[];
  }[];
  inventory_trends: {
    has_data: boolean;
    total_tracked_ingredients: number;
    total_stock_valuation: number;
    low_stock_count: number;
    expiring_soon_batches: number;
    expired_batches: number;
    low_stock_items: {
      ingredient_name: string;
      current_quantity: number;
      reorder_level: number;
      unit: string;
    }[];
    daily_movement_trend: {
      date: string;
      label: string;
      consumed_units: number;
      restocked_units: number;
    }[];
  };
  waste_analysis: {
    has_data: boolean;
    total_waste_events: number;
    prepared_food_wasted_portions: number;
    ingredient_wasted_quantity: number;
    estimated_waste_cost: number;
    cost_is_estimated: boolean;
    top_wasted_items: {
      item_name: string;
      source_type: string;
      total_quantity: string;
      unit: string;
      estimated_loss: string;
    }[];
    daily_trend: {
      date: string;
      label: string;
      estimated_loss: number;
      waste_events: number;
    }[];
  };
  customer_activity: {
    has_data: boolean;
    active_registered_customers: number;
    new_customers: number;
    returning_customers: number;
    repeat_customers_in_period: number;
    repeat_rate_percent: number | null;
    avg_orders_per_customer: number | null;
    guest_orders_count: number;
    daily_active_customers: {
      date: string;
      label: string;
      active_customers: number;
    }[];
  };
}
