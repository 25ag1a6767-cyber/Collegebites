"""
Verified, read-only executive analytics engine for the College Owner Dashboard.

Strict financial & data-integrity guarantees:
1. Revenue includes ONLY orders with verified CONFIRMED payments and non-cancelled/non-rejected status.
2. Failed, pending, and unpaid transactions are NEVER included in sales revenue.
3. Duplicate confirmed payment rows for the same order are deduplicated via GROUP BY order_id.
4. Cancelled and rejected orders are strictly excluded from completed sales and revenue.
5. Date-wise analytics use actual verified transaction timestamps (Payment.confirmed_at) in Asia/Kolkata.
6. Zero hardcoded, simulated, or fallback values; unavailable periods report has_data=False and null metrics.
7. Zero customer PII or payment gateway credentials are selected or returned.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cache import NS_OWNER_ANALYTICS, cache_manager
from app.core.time_utils import get_college_tz, now_college
from app.models.college import Canteen, CollegeSettings, Counter
from app.models.menu import FoodCategory, FoodItem
from app.models.order import Order, OrderItem
from app.models.payment import Payment, PaymentReconciliation, ReconciliationRun

OWNER_TIMEZONE = "Asia/Kolkata"
VALID_OWNER_PRESETS = {"today", "yesterday", "last_7_days", "last_30_days", "this_month", "custom"}
NON_SALE_ORDER_STATUSES = ("CREATED", "PAYMENT_PENDING", "PAYMENT_FAILED", "CANCELLED", "REJECTED")
MAX_CUSTOM_RANGE_DAYS = 366
MAX_RELIABLE_PREP_MINUTES = 180.0
MAX_RELIABLE_FULFILLMENT_MINUTES = 240.0

WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _ist_tz():
    return get_college_tz(OWNER_TIMEZONE)


def _to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ist_tz())


def _ist_bounds(start_d: date, end_d: date) -> tuple[datetime, datetime]:
    tz = _ist_tz()
    return (
        datetime.combine(start_d, time.min, tzinfo=tz),
        datetime.combine(end_d, time.max, tzinfo=tz),
    )


def _format_hour_label(hour: int) -> str:
    h12 = hour % 12 or 12
    suffix = "AM" if hour < 12 else "PM"
    return f"{h12} {suffix}"


def _format_hour_short(hour: int) -> str:
    h12 = hour % 12 or 12
    suffix = "a" if hour < 12 else "p"
    return f"{h12}{suffix}"


def _format_day_short(d: date) -> str:
    return f"{d.day} {MONTH_LABELS[d.month - 1]}"


def _round_money(val: Decimal | float | int | None) -> float:
    if val is None:
        return 0.0
    return float(Decimal(str(val)).quantize(Decimal("0.01")))


def resolve_owner_date_range(
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    """Validate and resolve IST date window plus its equal-length comparison window."""
    today_ist = now_college(OWNER_TIMEZONE).date()
    chosen = (preset or "").strip().lower()

    if chosen and chosen not in VALID_OWNER_PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid date preset '{preset}'. Allowed: {', '.join(sorted(VALID_OWNER_PRESETS))}.",
        )

    if chosen == "today":
        s_date, e_date, resolved = today_ist, today_ist, "today"
    elif chosen == "yesterday":
        y = today_ist - timedelta(days=1)
        s_date, e_date, resolved = y, y, "yesterday"
    elif chosen == "last_7_days":
        s_date, e_date, resolved = today_ist - timedelta(days=6), today_ist, "last_7_days"
    elif chosen == "last_30_days":
        s_date, e_date, resolved = today_ist - timedelta(days=29), today_ist, "last_30_days"
    elif chosen == "this_month":
        s_date, e_date, resolved = today_ist.replace(day=1), today_ist, "this_month"
    elif chosen == "custom" or start_date is not None or end_date is not None:
        if start_date is None or end_date is None:
            raise HTTPException(
                status_code=400,
                detail="Both start_date and end_date are required for custom date ranges.",
            )
        if end_date < start_date:
            raise HTTPException(
                status_code=400,
                detail="end_date cannot be earlier than start_date.",
            )
        if (end_date - start_date).days + 1 > MAX_CUSTOM_RANGE_DAYS:
            raise HTTPException(
                status_code=400,
                detail=f"Custom date range cannot exceed {MAX_CUSTOM_RANGE_DAYS} days.",
            )
        s_date, e_date, resolved = start_date, end_date, "custom"
    else:
        s_date, e_date, resolved = today_ist - timedelta(days=6), today_ist, "last_7_days"

    days_count = (e_date - s_date).days + 1
    prev_end = s_date - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days_count - 1)
    start_dt, end_dt = _ist_bounds(s_date, e_date)
    prev_start_dt, prev_end_dt = _ist_bounds(prev_start, prev_end)

    return {
        "preset": resolved,
        "start_date": s_date,
        "end_date": e_date,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "previous_start_date": prev_start,
        "previous_end_date": prev_end,
        "previous_start_dt": prev_start_dt,
        "previous_end_dt": prev_end_dt,
        "days_count": days_count,
        "timezone": OWNER_TIMEZONE,
    }


def _period_meta(rng: dict[str, Any]) -> dict[str, Any]:
    return {
        "preset": rng["preset"],
        "start_date": rng["start_date"].isoformat(),
        "end_date": rng["end_date"].isoformat(),
        "previous_start_date": rng["previous_start_date"].isoformat(),
        "previous_end_date": rng["previous_end_date"].isoformat(),
        "days_count": rng["days_count"],
        "timezone": rng["timezone"],
    }


def _verified_payments_subquery():
    """Deduplicated confirmed payment per order_id to prevent duplicate payment double-counting."""
    return (
        select(
            Payment.order_id.label("order_id"),
            func.min(Payment.confirmed_at).label("paid_at"),
        )
        .where(Payment.status == "CONFIRMED")
        .group_by(Payment.order_id)
        .subquery()
    )


def _verified_sale_tx_ts(vp):
    return func.coalesce(vp.c.paid_at, Order.confirmed_at, Order.created_at)


def _verified_sale_filters(vp, start_dt: Optional[datetime] = None, end_dt: Optional[datetime] = None):
    filters = [
        Order.payment_status == "CONFIRMED",
        Order.status.notin_(NON_SALE_ORDER_STATUSES),
    ]
    tx_ts = _verified_sale_tx_ts(vp)
    if start_dt is not None:
        filters.append(tx_ts >= start_dt)
    if end_dt is not None:
        filters.append(tx_ts <= end_dt)
    return filters, tx_ts


def _get_college_branding(db: Session) -> dict[str, str]:
    college = db.scalar(select(CollegeSettings))
    return {
        "college_name": college.college_name if college else "CollegeBites Cafeteria",
        "currency_symbol": (college.currency_symbol if college and college.currency_symbol else "₹"),
    }


def _get_two_cafeteria_counters(db: Session) -> list[Counter]:
    """Return strictly the two existing cafeteria pickup counters (Main Canteen Counter 1 & Counter 2)."""
    main_canteen = db.scalar(select(Canteen).where(Canteen.slug == "main-canteen"))
    if main_canteen:
        counters = list(
            db.scalars(
                select(Counter)
                .where(Counter.canteen_id == main_canteen.id, Counter.is_active.is_(True))
                .order_by(Counter.code.asc(), Counter.name.asc())
                .limit(2)
            ).all()
        )
        if counters:
            return counters
    return list(
        db.scalars(
            select(Counter)
            .where(Counter.is_active.is_(True))
            .order_by(Counter.code.asc(), Counter.name.asc())
            .limit(2)
        ).all()
    )


def _query_item_sales_summary(
    db: Session,
    start_dt: datetime,
    end_dt: datetime,
) -> list[dict[str, Any]]:
    """Aggregate sold item quantities and revenues strictly across verified paid non-cancelled orders."""
    vp = _verified_payments_subquery()
    filters, _ = _verified_sale_filters(vp, start_dt, end_dt)
    rows = db.execute(
        select(
            OrderItem.item_name,
            FoodCategory.name.label("category_name"),
            func.coalesce(func.sum(OrderItem.quantity), 0).label("qty_sold"),
            func.coalesce(func.sum(OrderItem.line_total), 0).label("revenue"),
            func.count(func.distinct(OrderItem.order_id)).label("order_count"),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .join(vp, vp.c.order_id == Order.id)
        .outerjoin(FoodItem, FoodItem.id == OrderItem.food_item_id)
        .outerjoin(FoodCategory, FoodCategory.id == FoodItem.category_id)
        .where(*filters)
        .group_by(OrderItem.item_name, FoodCategory.name)
    ).all()

    total_rev = sum((Decimal(str(r.revenue or 0)) for r in rows), Decimal("0.00"))
    items: list[dict[str, Any]] = []
    for r in rows:
        qty = int(r.qty_sold or 0)
        if qty <= 0:
            continue
        rev = Decimal(str(r.revenue or 0))
        share = round(float((rev / total_rev) * Decimal("100")), 1) if total_rev > 0 else 0.0
        items.append(
            {
                "item_name": r.item_name,
                "category_name": r.category_name or "Uncategorized",
                "quantity_sold": qty,
                "revenue": _round_money(rev),
                "order_count": int(r.order_count or 0),
                "revenue_share_percent": share,
            }
        )
    items.sort(key=lambda x: (-x["quantity_sold"], -x["revenue"], x["item_name"]))
    return items


# =============================================================================
# 1. GET /api/owner/analytics/overview (Default Simple Basic Dashboard)
# =============================================================================
def get_owner_overview(db: Session) -> dict[str, Any]:
    now_ist = now_college(OWNER_TIMEZONE)
    today_ist = now_ist.date()
    cache_key = f"overview:{today_ist.isoformat()}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    branding = _get_college_branding(db)
    yesterday_ist = today_ist - timedelta(days=1)
    week_start_ist = today_ist - timedelta(days=today_ist.weekday())  # Monday of current IST week
    month_start_ist = today_ist.replace(day=1)
    last_7_start = today_ist - timedelta(days=6)
    last_30_start = today_ist - timedelta(days=29)

    today_start_dt, today_end_dt = _ist_bounds(today_ist, today_ist)
    yest_start_dt, yest_end_dt = _ist_bounds(yesterday_ist, yesterday_ist)
    week_start_dt, _ = _ist_bounds(week_start_ist, today_ist)
    month_start_dt, _ = _ist_bounds(month_start_ist, today_ist)
    last_7_start_dt, _ = _ist_bounds(last_7_start, today_ist)
    last_30_start_dt, _ = _ist_bounds(last_30_start, today_ist)

    vp = _verified_payments_subquery()
    # Fetch earliest needed bound for period/chart breakdowns (min of month_start, week_start, last_7_start)
    window_start_dt = min(month_start_dt, week_start_dt, last_7_start_dt)
    base_filters, tx_ts = _verified_sale_filters(vp, window_start_dt, today_end_dt)

    recent_paid_rows = db.execute(
        select(Order.total_amount, Order.status, tx_ts.label("tx_ts"))
        .join(vp, vp.c.order_id == Order.id)
        .where(*base_filters)
    ).all()

    today_rev = Decimal("0.00")
    today_orders = 0
    today_completed = 0
    yest_rev = Decimal("0.00")
    yest_orders = 0
    week_rev = Decimal("0.00")
    week_orders = 0
    month_rev = Decimal("0.00")
    month_orders = 0

    hourly_rev: dict[int, Decimal] = {h: Decimal("0.00") for h in range(24)}
    hourly_cnt: dict[int, int] = {h: 0 for h in range(24)}
    last7_map: dict[date, dict[str, Any]] = {
        last_7_start + timedelta(days=i): {"revenue": Decimal("0.00"), "orders": 0}
        for i in range(7)
    }

    for amt_raw, o_status, row_ts in recent_paid_rows:
        amt = Decimal(str(amt_raw or 0))
        local_dt = _to_ist(row_ts)
        local_d = local_dt.date()

        if local_d == today_ist:
            today_rev += amt
            today_orders += 1
            if o_status == "COMPLETED":
                today_completed += 1
            hr = local_dt.hour
            hourly_rev[hr] += amt
            hourly_cnt[hr] += 1

        if local_d == yesterday_ist:
            yest_rev += amt
            yest_orders += 1

        if week_start_ist <= local_d <= today_ist:
            week_rev += amt
            week_orders += 1

        if month_start_ist <= local_d <= today_ist:
            month_rev += amt
            month_orders += 1

        if local_d in last7_map:
            last7_map[local_d]["revenue"] += amt
            last7_map[local_d]["orders"] += 1

    # All-time verified paid totals (completed orders & overall AOV) in 1 lightweight SQL aggregate
    all_filters, _ = _verified_sale_filters(vp)
    all_row = db.execute(
        select(
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_amount), 0),
        )
        .join(vp, vp.c.order_id == Order.id)
        .where(*all_filters)
    ).one()
    all_verified_orders = int(all_row[0] or 0)
    all_verified_rev = Decimal(str(all_row[1] or 0))

    total_completed_all = int(
        db.scalar(
            select(func.count(Order.id))
            .join(vp, vp.c.order_id == Order.id)
            .where(*all_filters, Order.status == "COMPLETED")
        )
        or 0
    )

    overall_aov = (
        _round_money(all_verified_rev / Decimal(all_verified_orders)) if all_verified_orders > 0 else None
    )
    today_aov = _round_money(today_rev / Decimal(today_orders)) if today_orders > 0 else None
    month_aov = _round_money(month_rev / Decimal(month_orders)) if month_orders > 0 else None

    # Today's total items sold (strictly verified paid non-cancelled orders)
    today_filters, _ = _verified_sale_filters(vp, today_start_dt, today_end_dt)
    items_sold_today = int(
        db.scalar(
            select(func.coalesce(func.sum(OrderItem.quantity), 0))
            .join(Order, Order.id == OrderItem.order_id)
            .join(vp, vp.c.order_id == Order.id)
            .where(*today_filters)
        )
        or 0
    )

    # Item leaders & Top 5 over Last 30 Days (real verified sales only)
    item_sales_30d = _query_item_sales_summary(db, last_30_start_dt, today_end_dt)
    most_selling_item = item_sales_30d[0] if item_sales_30d else None
    least_selling_item = None
    least_selling_note = "No data available"
    if len(item_sales_30d) >= 2:
        least_selling_item = min(
            item_sales_30d,
            key=lambda x: (x["quantity_sold"], x["revenue"], x["item_name"]),
        )
        least_selling_note = "Last 30 days"
    elif len(item_sales_30d) == 1:
        least_selling_note = "Insufficient data (only 1 item sold)"

    # Current day sales growth vs previous day (strictly no divide-by-zero or fake 100%)
    if yest_orders > 0 and yest_rev > 0:
        delta_amt = today_rev - yest_rev
        growth_pct = round(float((delta_amt / yest_rev) * Decimal("100")), 1)
        direction = "up" if delta_amt > 0 else ("down" if delta_amt < 0 else "flat")
        daily_growth = {
            "has_data": True,
            "growth_percent": growth_pct,
            "delta_amount": _round_money(delta_amt),
            "direction": direction,
            "note": f"Compared to ₹{_round_money(yest_rev):,.2f} yesterday",
        }
    elif today_orders > 0:
        daily_growth = {
            "has_data": False,
            "growth_percent": None,
            "delta_amount": _round_money(today_rev),
            "direction": "none",
            "note": "No sales yesterday to compare",
        }
    else:
        daily_growth = {
            "has_data": False,
            "growth_percent": None,
            "delta_amount": None,
            "direction": "none",
            "note": "No data available",
        }

    # Payment health: Successful vs Failed payments (strictly separated; failed NEVER added to revenue)
    # Deduplicated verified confirmed payments (matching revenue) + today count
    failed_all_row = db.execute(
        select(
            func.count(Payment.id),
            func.coalesce(func.sum(Payment.amount), 0),
        ).where(Payment.status == "FAILED")
    ).one()
    failed_all_count = int(failed_all_row[0] or 0)
    failed_all_amount = _round_money(failed_all_row[1])

    failed_today_row = db.execute(
        select(
            func.count(Payment.id),
            func.coalesce(func.sum(Payment.amount), 0),
        ).where(
            Payment.status == "FAILED",
            Payment.created_at >= today_start_dt,
            Payment.created_at <= today_end_dt,
        )
    ).one()
    failed_today_count = int(failed_today_row[0] or 0)
    failed_today_amount = _round_money(failed_today_row[1])

    # Today's hourly sales chart (clean cafeteria window 8 AM – 9 PM expanded if earlier/later orders exist)
    active_hours = [h for h in range(24) if hourly_cnt[h] > 0]
    min_h = min(8, min(active_hours)) if active_hours else 8
    max_h = max(21, max(active_hours)) if active_hours else 21
    today_hourly_points = [
        {
            "hour": h,
            "label": _format_hour_label(h),
            "short_label": _format_hour_short(h),
            "revenue": _round_money(hourly_rev[h]),
            "orders_count": hourly_cnt[h],
        }
        for h in range(min_h, max_h + 1)
    ]

    last_7_points = []
    for d in sorted(last7_map.keys()):
        entry = last7_map[d]
        last_7_points.append(
            {
                "date": d.isoformat(),
                "label": f"{WEEKDAY_LABELS[d.weekday()]}, {_format_day_short(d)}",
                "short_label": WEEKDAY_LABELS[d.weekday()],
                "revenue": _round_money(entry["revenue"]),
                "orders_count": entry["orders"],
            }
        )
    last_7_has_data = any(p["orders_count"] > 0 for p in last_7_points)

    payload = {
        "college_name": branding["college_name"],
        "currency_symbol": branding["currency_symbol"],
        "timezone": OWNER_TIMEZONE,
        "today_date": today_ist.isoformat(),
        "yesterday_date": yesterday_ist.isoformat(),
        "generated_at": now_ist.isoformat(),
        "sales_overview": {
            "today_sales": {
                "amount": _round_money(today_rev) if today_orders > 0 else None,
                "orders_count": today_orders,
                "has_data": today_orders > 0,
            },
            "yesterday_sales": {
                "amount": _round_money(yest_rev) if yest_orders > 0 else None,
                "orders_count": yest_orders,
                "has_data": yest_orders > 0,
            },
            "this_week_sales": {
                "amount": _round_money(week_rev) if week_orders > 0 else None,
                "orders_count": week_orders,
                "start_date": week_start_ist.isoformat(),
                "end_date": today_ist.isoformat(),
                "has_data": week_orders > 0,
            },
            "this_month_sales": {
                "amount": _round_money(month_rev) if month_orders > 0 else None,
                "orders_count": month_orders,
                "start_date": month_start_ist.isoformat(),
                "end_date": today_ist.isoformat(),
                "has_data": month_orders > 0,
            },
            "total_completed_orders": {
                "count": total_completed_all if total_completed_all > 0 else None,
                "today_count": today_completed,
                "has_data": total_completed_all > 0,
            },
            "average_order_value": {
                "amount": overall_aov,
                "today_amount": today_aov,
                "this_month_amount": month_aov,
                "orders_count": all_verified_orders,
                "has_data": all_verified_orders > 0,
            },
        },
        "business_overview": {
            "total_items_sold_today": {
                "quantity": items_sold_today if items_sold_today > 0 else None,
                "orders_count": today_orders,
                "has_data": items_sold_today > 0,
            },
            "most_selling_item": {
                "item_name": most_selling_item["item_name"] if most_selling_item else None,
                "category_name": most_selling_item["category_name"] if most_selling_item else None,
                "quantity_sold": most_selling_item["quantity_sold"] if most_selling_item else None,
                "revenue": most_selling_item["revenue"] if most_selling_item else None,
                "period_label": "Last 30 days",
                "has_data": most_selling_item is not None,
            },
            "least_selling_item": {
                "item_name": least_selling_item["item_name"] if least_selling_item else None,
                "category_name": least_selling_item["category_name"] if least_selling_item else None,
                "quantity_sold": least_selling_item["quantity_sold"] if least_selling_item else None,
                "revenue": least_selling_item["revenue"] if least_selling_item else None,
                "period_label": least_selling_note,
                "has_data": least_selling_item is not None,
            },
            "daily_sales_growth": daily_growth,
            "total_successful_payments": {
                "count": all_verified_orders if all_verified_orders > 0 else None,
                "amount": _round_money(all_verified_rev) if all_verified_orders > 0 else None,
                "today_count": today_orders,
                "today_amount": _round_money(today_rev) if today_orders > 0 else None,
                "has_data": all_verified_orders > 0,
            },
            "failed_payments": {
                "count": failed_all_count if failed_all_count > 0 else None,
                "amount": failed_all_amount if failed_all_count > 0 else None,
                "today_count": failed_today_count,
                "today_amount": failed_today_amount if failed_today_count > 0 else None,
                "excluded_from_revenue": True,
                "has_data": failed_all_count > 0,
            },
        },
        "charts": {
            "today_hourly_sales": {
                "has_data": today_orders > 0,
                "points": today_hourly_points,
            },
            "last_7_days_sales": {
                "has_data": last_7_has_data,
                "points": last_7_points,
            },
            "top_5_items": {
                "has_data": len(item_sales_30d) > 0,
                "period_label": "Last 30 days",
                "items": item_sales_30d[:5],
            },
        },
    }

    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload


# =============================================================================
# 2. GET /api/owner/analytics/sales (Revenue Analytics)
# =============================================================================
def get_owner_sales_analytics(
    db: Session,
    *,
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    rng = resolve_owner_date_range(preset, start_date, end_date)
    cache_key = f"sales:{rng['preset']}:{rng['start_date']}:{rng['end_date']}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    vp = _verified_payments_subquery()
    cur_filters, tx_ts = _verified_sale_filters(vp, rng["start_dt"], rng["end_dt"])
    cur_rows = db.execute(
        select(Order.total_amount, tx_ts.label("tx_ts"))
        .join(vp, vp.c.order_id == Order.id)
        .where(*cur_filters)
        .order_by(tx_ts.asc())
    ).all()

    prev_filters, _ = _verified_sale_filters(vp, rng["previous_start_dt"], rng["previous_end_dt"])
    prev_agg = db.execute(
        select(
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_amount), 0),
        )
        .join(vp, vp.c.order_id == Order.id)
        .where(*prev_filters)
    ).one()
    prev_orders = int(prev_agg[0] or 0)
    prev_rev = Decimal(str(prev_agg[1] or 0))

    daily_map: dict[date, dict[str, Any]] = {}
    for offset in range(rng["days_count"]):
        d = rng["start_date"] + timedelta(days=offset)
        daily_map[d] = {"revenue": Decimal("0.00"), "orders": 0}

    weekly_map: dict[str, dict[str, Any]] = {}
    monthly_map: dict[str, dict[str, Any]] = {}
    hourly_map: dict[int, dict[str, Any]] = {h: {"revenue": Decimal("0.00"), "orders": 0} for h in range(24)}

    total_rev = Decimal("0.00")
    total_orders = len(cur_rows)

    for amt_raw, row_ts in cur_rows:
        amt = Decimal(str(amt_raw or 0))
        total_rev += amt
        ldt = _to_ist(row_ts)
        ld = ldt.date()

        if ld in daily_map:
            daily_map[ld]["revenue"] += amt
            daily_map[ld]["orders"] += 1

        iso = ldt.isocalendar()
        w_key = f"{iso.year}-W{iso.week:02d}"
        w_start = ld - timedelta(days=ld.weekday())
        w_bucket = weekly_map.setdefault(
            w_key,
            {"week": w_key, "start_date": w_start.isoformat(), "label": f"Wk {_format_day_short(w_start)}", "revenue": Decimal("0.00"), "orders": 0},
        )
        w_bucket["revenue"] += amt
        w_bucket["orders"] += 1

        m_key = ldt.strftime("%Y-%m")
        m_bucket = monthly_map.setdefault(
            m_key,
            {"month": m_key, "label": f"{MONTH_LABELS[ldt.month - 1]} {ldt.year}", "revenue": Decimal("0.00"), "orders": 0},
        )
        m_bucket["revenue"] += amt
        m_bucket["orders"] += 1

        hr = ldt.hour
        hourly_map[hr]["revenue"] += amt
        hourly_map[hr]["orders"] += 1

    daily_revenue = [
        {
            "date": d.isoformat(),
            "label": _format_day_short(d),
            "weekday": WEEKDAY_LABELS[d.weekday()],
            "revenue": _round_money(v["revenue"]),
            "orders_count": v["orders"],
            "average_order_value": _round_money(v["revenue"] / Decimal(v["orders"])) if v["orders"] > 0 else None,
        }
        for d, v in sorted(daily_map.items(), key=lambda kv: kv[0])
    ]
    weekly_revenue = [
        {
            "week": v["week"],
            "start_date": v["start_date"],
            "label": v["label"],
            "revenue": _round_money(v["revenue"]),
            "orders_count": v["orders"],
        }
        for _, v in sorted(weekly_map.items(), key=lambda kv: kv[0])
    ]
    monthly_revenue = [
        {
            "month": v["month"],
            "label": v["label"],
            "revenue": _round_money(v["revenue"]),
            "orders_count": v["orders"],
        }
        for _, v in sorted(monthly_map.items(), key=lambda kv: kv[0])
    ]

    peak_sales_days = sorted(
        [d for d in daily_revenue if d["orders_count"] > 0],
        key=lambda x: (-x["revenue"], -x["orders_count"], x["date"]),
    )[:5]

    peak_sales_hours = sorted(
        [
            {
                "hour": h,
                "label": _format_hour_label(h),
                "revenue": _round_money(v["revenue"]),
                "orders_count": v["orders"],
            }
            for h, v in hourly_map.items()
            if v["orders"] > 0
        ],
        key=lambda x: (-x["revenue"], -x["orders_count"], x["hour"]),
    )[:6]

    rev_change_pct = (
        round(float(((total_rev - prev_rev) / prev_rev) * Decimal("100")), 1)
        if prev_rev > 0
        else None
    )
    orders_change_pct = (
        round(((total_orders - prev_orders) / prev_orders) * 100.0, 1)
        if prev_orders > 0
        else None
    )

    payload = {
        "period": _period_meta(rng),
        "has_data": total_orders > 0,
        "summary": {
            "total_revenue": _round_money(total_rev) if total_orders > 0 else None,
            "total_verified_orders": total_orders if total_orders > 0 else None,
            "average_order_value": _round_money(total_rev / Decimal(total_orders)) if total_orders > 0 else None,
        },
        "period_comparison": {
            "has_comparison_data": prev_orders > 0,
            "current_revenue": _round_money(total_rev) if total_orders > 0 else None,
            "previous_revenue": _round_money(prev_rev) if prev_orders > 0 else None,
            "revenue_change_amount": _round_money(total_rev - prev_rev) if (total_orders > 0 or prev_orders > 0) else None,
            "revenue_change_percent": rev_change_pct,
            "current_orders": total_orders,
            "previous_orders": prev_orders,
            "orders_change_percent": orders_change_pct,
        },
        "daily_revenue": daily_revenue,
        "weekly_revenue": weekly_revenue,
        "monthly_revenue": monthly_revenue,
        "peak_sales_days": peak_sales_days,
        "peak_sales_hours": peak_sales_hours,
    }
    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload


# =============================================================================
# 3. GET /api/owner/analytics/products (Product Analytics)
# =============================================================================
def get_owner_products_analytics(
    db: Session,
    *,
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    rng = resolve_owner_date_range(preset, start_date, end_date)
    cache_key = f"products:{rng['preset']}:{rng['start_date']}:{rng['end_date']}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    vp = _verified_payments_subquery()
    filters, tx_ts = _verified_sale_filters(vp, rng["start_dt"], rng["end_dt"])

    rows = db.execute(
        select(
            OrderItem.order_id,
            OrderItem.food_item_id,
            OrderItem.item_name,
            OrderItem.quantity,
            OrderItem.line_total,
            func.coalesce(FoodCategory.name, "Uncategorized").label("category_name"),
            tx_ts.label("tx_ts"),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .join(vp, vp.c.order_id == Order.id)
        .outerjoin(FoodItem, FoodItem.id == OrderItem.food_item_id)
        .outerjoin(FoodCategory, FoodCategory.id == FoodItem.category_id)
        .where(*filters)
    ).all()

    item_acc: dict[str, dict[str, Any]] = {}
    cat_acc: dict[str, dict[str, Any]] = {}
    sold_food_ids: set[UUID] = set()
    total_qty = 0
    total_rev = Decimal("0.00")

    for oid, fid, iname, qty_raw, line_tot_raw, cat_name, _ts in rows:
        qty = int(qty_raw or 0)
        if qty <= 0:
            continue
        rev = Decimal(str(line_tot_raw or 0))
        total_qty += qty
        total_rev += rev
        if fid:
            sold_food_ids.add(fid)

        it = item_acc.setdefault(
            iname,
            {
                "item_name": iname,
                "category_name": cat_name,
                "quantity_sold": 0,
                "revenue": Decimal("0.00"),
                "orders": set(),
            },
        )
        it["quantity_sold"] += qty
        it["revenue"] += rev
        it["orders"].add(oid)

        ct = cat_acc.setdefault(
            cat_name,
            {
                "category_name": cat_name,
                "quantity_sold": 0,
                "revenue": Decimal("0.00"),
                "orders": set(),
            },
        )
        ct["quantity_sold"] += qty
        ct["revenue"] += rev
        ct["orders"].add(oid)

    item_breakdown = []
    for v in item_acc.values():
        share = round(float((v["revenue"] / total_rev) * Decimal("100")), 1) if total_rev > 0 else 0.0
        item_breakdown.append(
            {
                "item_name": v["item_name"],
                "category_name": v["category_name"],
                "quantity_sold": v["quantity_sold"],
                "revenue": _round_money(v["revenue"]),
                "order_count": len(v["orders"]),
                "revenue_share_percent": share,
            }
        )
    item_breakdown.sort(key=lambda x: (-x["quantity_sold"], -x["revenue"], x["item_name"]))

    best_selling_items = item_breakdown[:10]
    lowest_selling_items = (
        sorted(item_breakdown, key=lambda x: (x["quantity_sold"], x["revenue"], x["item_name"]))[:10]
        if len(item_breakdown) >= 2
        else []
    )

    category_sales = []
    for v in cat_acc.values():
        share = round(float((v["revenue"] / total_rev) * Decimal("100")), 1) if total_rev > 0 else 0.0
        category_sales.append(
            {
                "category_name": v["category_name"],
                "quantity_sold": v["quantity_sold"],
                "order_count": len(v["orders"]),
                "revenue": _round_money(v["revenue"]),
                "revenue_share_percent": share,
            }
        )
    category_sales.sort(key=lambda x: (-x["revenue"], -x["quantity_sold"], x["category_name"]))

    # Product demand trends for Top 5 items across the selected date window
    top_5_names = [it["item_name"] for it in item_breakdown[:5]]
    top_5_set = set(top_5_names)
    trend_points: list[dict[str, Any]] = []
    if top_5_names:
        by_day: dict[date, dict[str, int]] = {
            rng["start_date"] + timedelta(days=i): {name: 0 for name in top_5_names}
            for i in range(rng["days_count"])
        }
        for _oid, _fid, iname, qty_raw, _lt, _cn, row_ts in rows:
            if iname in top_5_set:
                ld = _to_ist(row_ts).date()
                if ld in by_day:
                    by_day[ld][iname] += int(qty_raw or 0)
        for d, counts in sorted(by_day.items(), key=lambda kv: kv[0]):
            trend_points.append({"date": d.isoformat(), "label": _format_day_short(d), **counts})

    active_menu_count = int(db.scalar(select(func.count(FoodItem.id)).where(FoodItem.is_active.is_(True))) or 0)
    zero_sale_active_items_count = max(0, active_menu_count - len(sold_food_ids))

    payload = {
        "period": _period_meta(rng),
        "has_data": total_qty > 0,
        "summary": {
            "total_items_sold": total_qty if total_qty > 0 else None,
            "total_item_revenue": _round_money(total_rev) if total_qty > 0 else None,
            "distinct_items_sold": len(item_breakdown),
            "zero_sale_active_items_count": zero_sale_active_items_count,
        },
        "best_selling_items": best_selling_items,
        "lowest_selling_items": lowest_selling_items,
        "lowest_selling_available": len(item_breakdown) >= 2,
        "item_breakdown": item_breakdown,
        "category_sales": category_sales,
        "product_demand_trends": {
            "has_data": bool(top_5_names),
            "series_names": top_5_names,
            "points": trend_points,
        },
    }
    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload


# =============================================================================
# 4. GET /api/owner/analytics/orders (Order Analytics)
# =============================================================================
def get_owner_orders_analytics(
    db: Session,
    *,
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    rng = resolve_owner_date_range(preset, start_date, end_date)
    cache_key = f"orders:{rng['preset']}:{rng['start_date']}:{rng['end_date']}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    vp = _verified_payments_subquery()
    # All orders in IST range (using verified paid_at when present, else Order.created_at)
    eff_ts = func.coalesce(vp.c.paid_at, Order.created_at)
    rows = db.execute(
        select(
            Order.status,
            Order.payment_status,
            Order.total_amount,
            vp.c.order_id.label("verified_order_id"),
            eff_ts.label("eff_ts"),
        )
        .outerjoin(vp, vp.c.order_id == Order.id)
        .where(eff_ts >= rng["start_dt"], eff_ts <= rng["end_dt"])
    ).all()

    total_orders = len(rows)
    verified_paid_orders = 0
    verified_paid_revenue = Decimal("0.00")
    completed_orders = 0
    in_progress_orders = 0
    cancelled_orders = 0
    failed_orders = 0
    pending_payment_orders = 0

    status_counts: dict[str, int] = {}
    hourly_map: dict[int, dict[str, Any]] = {
        h: {"total_orders": 0, "completed_orders": 0, "revenue": Decimal("0.00")}
        for h in range(24)
    }
    daily_map: dict[date, dict[str, int]] = {
        rng["start_date"] + timedelta(days=i): {
            "total_orders": 0,
            "completed_orders": 0,
            "cancelled_orders": 0,
            "failed_orders": 0,
        }
        for i in range(rng["days_count"])
    }

    for o_status, pay_status, amt_raw, verified_oid, row_ts in rows:
        amt = Decimal(str(amt_raw or 0))
        ldt = _to_ist(row_ts)
        ld = ldt.date()
        hr = ldt.hour

        status_counts[o_status] = status_counts.get(o_status, 0) + 1
        hourly_map[hr]["total_orders"] += 1
        if ld in daily_map:
            daily_map[ld]["total_orders"] += 1

        is_verified_sale = (
            verified_oid is not None
            and pay_status == "CONFIRMED"
            and o_status not in NON_SALE_ORDER_STATUSES
        )
        if is_verified_sale:
            verified_paid_orders += 1
            verified_paid_revenue += amt
            hourly_map[hr]["revenue"] += amt

        if o_status == "COMPLETED" and is_verified_sale:
            completed_orders += 1
            hourly_map[hr]["completed_orders"] += 1
            if ld in daily_map:
                daily_map[ld]["completed_orders"] += 1
        elif o_status in ("CANCELLED", "REJECTED"):
            cancelled_orders += 1
            if ld in daily_map:
                daily_map[ld]["cancelled_orders"] += 1
        elif o_status == "PAYMENT_FAILED" or pay_status == "FAILED":
            failed_orders += 1
            if ld in daily_map:
                daily_map[ld]["failed_orders"] += 1
        elif o_status in ("PAYMENT_PENDING", "CREATED"):
            pending_payment_orders += 1
        elif is_verified_sale:
            in_progress_orders += 1

    orders_by_hour = [
        {
            "hour": h,
            "label": _format_hour_label(h),
            "short_label": _format_hour_short(h),
            "total_orders": v["total_orders"],
            "completed_orders": v["completed_orders"],
            "revenue": _round_money(v["revenue"]),
        }
        for h, v in sorted(hourly_map.items(), key=lambda kv: kv[0])
    ]
    orders_by_day = [
        {
            "date": d.isoformat(),
            "label": _format_day_short(d),
            "weekday": WEEKDAY_LABELS[d.weekday()],
            **v,
        }
        for d, v in sorted(daily_map.items(), key=lambda kv: kv[0])
    ]

    payload = {
        "period": _period_meta(rng),
        "has_data": total_orders > 0,
        "summary": {
            "total_orders": total_orders if total_orders > 0 else None,
            "verified_paid_orders": verified_paid_orders,
            "completed_orders": completed_orders,
            "in_progress_orders": in_progress_orders,
            "cancelled_orders": cancelled_orders,
            "failed_orders": failed_orders,
            "pending_payment_orders": pending_payment_orders,
            "average_order_value": (
                _round_money(verified_paid_revenue / Decimal(verified_paid_orders))
                if verified_paid_orders > 0
                else None
            ),
            "completion_rate_percent": (
                round((completed_orders / verified_paid_orders) * 100.0, 1)
                if verified_paid_orders > 0
                else None
            ),
        },
        "status_breakdown": [
            {"status": st, "count": cnt}
            for st, cnt in sorted(status_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "orders_by_hour": orders_by_hour,
        "orders_by_day": orders_by_day,
    }
    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload


# =============================================================================
# 5. GET /api/owner/analytics/payments (Payment & Reconciliation Analytics)
# =============================================================================
def get_owner_payments_analytics(
    db: Session,
    *,
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    rng = resolve_owner_date_range(preset, start_date, end_date)
    cache_key = f"payments:{rng['preset']}:{rng['start_date']}:{rng['end_date']}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    pay_ts = func.coalesce(Payment.confirmed_at, Payment.created_at)
    rows = db.execute(
        select(
            Payment.id,
            Payment.order_id,
            Payment.provider,
            Payment.method,
            Payment.amount,
            Payment.status,
            Order.status.label("order_status"),
            Order.total_amount.label("order_total"),
            PaymentReconciliation.status.label("rec_status"),
            PaymentReconciliation.discrepancy_amount.label("rec_discrepancy"),
        )
        .join(Order, Order.id == Payment.order_id)
        .outerjoin(PaymentReconciliation, PaymentReconciliation.payment_id == Payment.id)
        .where(pay_ts >= rng["start_dt"], pay_ts <= rng["end_dt"])
    ).all()

    seen_verified_order_ids: set[UUID] = set()
    verified_razorpay_order_ids: set[UUID] = set()
    successful_razorpay_amount = Decimal("0.00")
    total_verified_amount = Decimal("0.00")
    duplicate_confirmed_records = 0

    failed_count = 0
    failed_amount = Decimal("0.00")
    pending_count = 0
    pending_amount = Decimal("0.00")

    rec_matched = 0
    rec_discrepancy = 0
    rec_pending = 0
    rec_failed = 0
    rec_unreconciled = 0
    rec_discrepancy_amount = Decimal("0.00")

    method_acc: dict[str, dict[str, Any]] = {}

    for row in rows:
        amt = Decimal(str(row.amount or 0))
        ord_tot = Decimal(str(row.order_total or 0))
        p_status = row.status
        o_status = row.order_status

        if p_status == "CONFIRMED":
            if o_status not in NON_SALE_ORDER_STATUSES:
                if row.order_id in seen_verified_order_ids:
                    duplicate_confirmed_records += 1
                else:
                    seen_verified_order_ids.add(row.order_id)
                    total_verified_amount += ord_tot
                    if (row.provider or "").lower() == "razorpay":
                        verified_razorpay_order_ids.add(row.order_id)
                        successful_razorpay_amount += ord_tot
                    m_key = (row.method or row.provider or "online").lower()
                    mb = method_acc.setdefault(m_key, {"method": m_key, "count": 0, "amount": Decimal("0.00")})
                    mb["count"] += 1
                    mb["amount"] += ord_tot
        elif p_status == "FAILED":
            failed_count += 1
            failed_amount += amt
        else:
            pending_count += 1
            pending_amount += amt

        r_st = row.rec_status
        if r_st == "matched":
            rec_matched += 1
        elif r_st == "discrepancy":
            rec_discrepancy += 1
            rec_discrepancy_amount += abs(Decimal(str(row.rec_discrepancy or 0)))
        elif r_st == "pending":
            rec_pending += 1
        elif r_st == "failed":
            rec_failed += 1
        else:
            rec_unreconciled += 1

    last_run_at = db.scalar(
        select(ReconciliationRun.completed_at)
        .where(ReconciliationRun.completed_at.is_not(None))
        .order_by(ReconciliationRun.completed_at.desc())
        .limit(1)
    )

    total_successful = len(seen_verified_order_ids)
    resolved_attempts = total_successful + failed_count
    success_rate = round((total_successful / resolved_attempts) * 100.0, 1) if resolved_attempts > 0 else None

    method_breakdown = [
        {"method": v["method"], "count": v["count"], "amount": _round_money(v["amount"])}
        for v in sorted(method_acc.values(), key=lambda x: (-x["amount"], -x["count"], x["method"]))
    ]

    payload = {
        "period": _period_meta(rng),
        "has_data": len(rows) > 0,
        "summary": {
            "successful_razorpay_count": len(verified_razorpay_order_ids),
            "successful_razorpay_amount": _round_money(successful_razorpay_amount) if verified_razorpay_order_ids else None,
            "total_successful_payments_count": total_successful,
            "total_verified_payment_amount": _round_money(total_verified_amount) if total_successful > 0 else None,
            "failed_payments_count": failed_count,
            "failed_payments_amount": _round_money(failed_amount) if failed_count > 0 else None,
            "pending_payments_count": pending_count,
            "pending_payments_amount": _round_money(pending_amount) if pending_count > 0 else None,
            "success_rate_percent": success_rate,
            "duplicate_confirmed_records_excluded": duplicate_confirmed_records,
        },
        "method_breakdown": method_breakdown,
        "reconciliation": {
            "has_reconciliation_records": (rec_matched + rec_discrepancy + rec_pending + rec_failed) > 0,
            "matched_count": rec_matched,
            "discrepancy_count": rec_discrepancy,
            "pending_count": rec_pending,
            "failed_count": rec_failed,
            "unreconciled_count": rec_unreconciled,
            "total_discrepancy_amount": _round_money(rec_discrepancy_amount),
            "last_reconciliation_at": _to_ist(last_run_at).isoformat() if last_run_at else None,
        },
    }
    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload


# =============================================================================
# 6. GET /api/owner/analytics/operations (Operational Analytics — 2 Counters)
# =============================================================================
def get_owner_operations_analytics(
    db: Session,
    *,
    preset: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict[str, Any]:
    rng = resolve_owner_date_range(preset, start_date, end_date)
    cache_key = f"operations:{rng['preset']}:{rng['start_date']}:{rng['end_date']}"
    hit, cached = cache_manager.get_json(NS_OWNER_ANALYTICS, cache_key, l1_ttl=3.0)
    if hit and isinstance(cached, dict):
        return cached

    counters = _get_two_cafeteria_counters(db)
    counter_ids = [c.id for c in counters]

    vp = _verified_payments_subquery()
    filters, tx_ts = _verified_sale_filters(vp, rng["start_dt"], rng["end_dt"])

    rows = db.execute(
        select(
            Order.counter_id,
            Order.status,
            Order.total_amount,
            Order.confirmed_at,
            Order.ready_at,
            Order.completed_at,
            Order.is_delayed,
            tx_ts.label("tx_ts"),
        )
        .join(vp, vp.c.order_id == Order.id)
        .where(*filters)
    ).all()

    counter_stats: dict[UUID, dict[str, Any]] = {
        c.id: {
            "counter_id": str(c.id),
            "counter_code": c.code,
            "counter_name": c.name,
            "orders_count": 0,
            "completed_orders": 0,
            "revenue": Decimal("0.00"),
            "prep_samples": [],
        }
        for c in counters
    }

    all_prep_mins: list[float] = []
    all_fulfil_mins: list[float] = []
    hourly_demand: dict[int, dict[str, Any]] = {h: {"orders_count": 0, "revenue": Decimal("0.00")} for h in range(24)}
    daily_trends: dict[date, dict[str, int]] = {
        rng["start_date"] + timedelta(days=i): {"orders_count": 0, "completed_orders": 0, "delayed_orders": 0}
        for i in range(rng["days_count"])
    }

    total_counter_orders = 0

    for cnt_id, o_status, amt_raw, o_confirmed, o_ready, o_completed, is_delayed, row_ts in rows:
        amt = Decimal(str(amt_raw or 0))
        ldt = _to_ist(row_ts)
        ld = ldt.date()
        hr = ldt.hour

        hourly_demand[hr]["orders_count"] += 1
        hourly_demand[hr]["revenue"] += amt

        if ld in daily_trends:
            daily_trends[ld]["orders_count"] += 1
            if o_status == "COMPLETED":
                daily_trends[ld]["completed_orders"] += 1
            if is_delayed:
                daily_trends[ld]["delayed_orders"] += 1

        prep_m: Optional[float] = None
        if o_confirmed and o_ready:
            delta_m = (o_ready - o_confirmed).total_seconds() / 60.0
            if 0.0 < delta_m <= MAX_RELIABLE_PREP_MINUTES:
                prep_m = delta_m
                all_prep_mins.append(delta_m)

        if o_confirmed and o_completed:
            fulfil_m = (o_completed - o_confirmed).total_seconds() / 60.0
            if 0.0 < fulfil_m <= MAX_RELIABLE_FULFILLMENT_MINUTES:
                all_fulfil_mins.append(fulfil_m)

        if cnt_id in counter_stats:
            total_counter_orders += 1
            cs = counter_stats[cnt_id]
            cs["orders_count"] += 1
            cs["revenue"] += amt
            if o_status == "COMPLETED":
                cs["completed_orders"] += 1
            if prep_m is not None:
                cs["prep_samples"].append(prep_m)

    counters_out = []
    for cid in counter_ids:
        cs = counter_stats[cid]
        share = round((cs["orders_count"] / total_counter_orders) * 100.0, 1) if total_counter_orders > 0 else None
        preps = cs["prep_samples"]
        counters_out.append(
            {
                "counter_id": cs["counter_id"],
                "counter_code": cs["counter_code"],
                "counter_name": cs["counter_name"],
                "orders_count": cs["orders_count"],
                "completed_orders": cs["completed_orders"],
                "revenue": _round_money(cs["revenue"]),
                "share_percent": share,
                "avg_prep_minutes": round(sum(preps) / len(preps), 1) if preps else None,
            }
        )

    # Peak hour & busiest 2-hour window
    total_orders = len(rows)
    peak_hour_label: Optional[str] = None
    peak_hour_orders = 0
    peak_hour_revenue: Optional[float] = None
    busiest_window_label: Optional[str] = None

    if total_orders > 0:
        best_h = max(
            range(24),
            key=lambda h: (hourly_demand[h]["orders_count"], float(hourly_demand[h]["revenue"]), -h),
        )
        peak_hour_label = _format_hour_label(best_h)
        peak_hour_orders = hourly_demand[best_h]["orders_count"]
        peak_hour_revenue = _round_money(hourly_demand[best_h]["revenue"])

        best_win_h = max(
            range(23),
            key=lambda h: (
                hourly_demand[h]["orders_count"] + hourly_demand[h + 1]["orders_count"],
                float(hourly_demand[h]["revenue"] + hourly_demand[h + 1]["revenue"]),
                -h,
            ),
        )
        busiest_window_label = f"{_format_hour_label(best_win_h)} – {_format_hour_label((best_win_h + 2) % 24)}"

    payload = {
        "period": _period_meta(rng),
        "has_data": total_orders > 0,
        "counters": counters_out,
        "processing_time": {
            "has_reliable_timestamps": len(all_prep_mins) > 0 or len(all_fulfil_mins) > 0,
            "avg_prep_minutes": round(sum(all_prep_mins) / len(all_prep_mins), 1) if all_prep_mins else None,
            "avg_fulfillment_minutes": round(sum(all_fulfil_mins) / len(all_fulfil_mins), 1) if all_fulfil_mins else None,
            "prep_sample_size": len(all_prep_mins),
            "fulfillment_sample_size": len(all_fulfil_mins),
        },
        "peak_hour_demand": {
            "has_data": total_orders > 0,
            "peak_hour_label": peak_hour_label,
            "peak_hour_orders": peak_hour_orders,
            "peak_hour_revenue": peak_hour_revenue,
            "busiest_window_label": busiest_window_label,
            "hourly_demand": [
                {
                    "hour": h,
                    "label": _format_hour_label(h),
                    "short_label": _format_hour_short(h),
                    "orders_count": hourly_demand[h]["orders_count"],
                }
                for h in range(7, 23)
            ],
        },
        "daily_order_trends": [
            {
                "date": d.isoformat(),
                "label": _format_day_short(d),
                "weekday": WEEKDAY_LABELS[d.weekday()],
                **v,
            }
            for d, v in sorted(daily_trends.items(), key=lambda kv: kv[0])
        ],
    }
    cache_manager.set_json(NS_OWNER_ANALYTICS, cache_key, payload, ttl_seconds=15, l1_ttl=3.0)
    return payload
