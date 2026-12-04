"""
Unified AI Recommendation Engine (Decision-Support Only).

Consolidates verified database signals across menu popularity/decline, demand
forecasting, unusual sales anomalies, inventory shortages, food waste hotspots,
and peak-hour kitchen bottlenecks.

Strict contract:
- Every recommendation returns: what_detected, supporting_evidence,
  suggested_action, confidence, data_limitations.
- Strictly read-only advisory: NEVER modifies prices, payments, orders, or stock.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time_utils import get_college_tz, today_college
from app.models.college import Canteen
from app.models.inventory import InventoryItem, StockBatch, WastageRecord
from app.models.menu import FoodItem, Ingredient
from app.models.order import Order, OrderItem
from app.services import forecast_service, queue_service, waste_service

NON_SALE_STATUSES = ("CREATED", "PAYMENT_PENDING", "PAYMENT_FAILED", "CANCELLED", "REJECTED")


def generate_unified_recommendations(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
) -> dict[str, Any]:
    tz = get_college_tz()
    today_d = today_college()
    now_utc = datetime.now(timezone.utc)

    canteen_stmt = select(Canteen).where(Canteen.is_active.is_(True)).order_by(Canteen.code.asc())
    if canteen_id:
        canteen_stmt = canteen_stmt.where(Canteen.id == canteen_id)
    canteens = list(db.scalars(canteen_stmt).all())
    if not canteens:
        return {
            "generated_at": now_utc.isoformat(),
            "read_only_advisory": True,
            "disclaimer": "AI recommendations provide read-only operational decision support and never auto-modify prices, payments, or inventory.",
            "recommendations": [],
        }

    c_ids = [c.id for c in canteens]
    recs: list[dict[str, Any]] = []

    # 1. Consistently Popular & Declining Food Items (last 7d vs prior 7d verified sales)
    d7_start = datetime.combine(today_d - timedelta(days=6), time.min, tzinfo=tz).astimezone(timezone.utc)
    d14_start = datetime.combine(today_d - timedelta(days=13), time.min, tzinfo=tz).astimezone(timezone.utc)
    today_end = datetime.combine(today_d, time.max, tzinfo=tz).astimezone(timezone.utc)

    def _item_qty_window(s_dt: datetime, e_dt: datetime) -> dict[str, int]:
        rows = db.execute(
            select(OrderItem.item_name, func.coalesce(func.sum(OrderItem.quantity), 0))
            .join(Order, Order.id == OrderItem.order_id)
            .where(
                Order.canteen_id.in_(c_ids),
                Order.payment_status == "CONFIRMED",
                Order.status.notin_(NON_SALE_STATUSES),
                Order.created_at >= s_dt,
                Order.created_at <= e_dt,
            )
            .group_by(OrderItem.item_name)
        ).all()
        return {str(name): int(q or 0) for name, q in rows if name}

    cur_7 = _item_qty_window(d7_start, today_end)
    prev_7 = _item_qty_window(d14_start, d7_start - timedelta(microseconds=1))

    if cur_7:
        top_name, top_qty = max(cur_7.items(), key=lambda kv: kv[1])
        if top_qty >= 5:
            prev_q = prev_7.get(top_name, 0)
            recs.append(
                {
                    "id": f"popular:{top_name.lower().replace(' ', '_')}",
                    "category": "menu_demand",
                    "severity": "info",
                    "what_detected": f"Consistently high demand for '{top_name}' ({top_qty} units sold in the last 7 days).",
                    "supporting_evidence": {
                        "item_name": top_name,
                        "last_7d_units": top_qty,
                        "prior_7d_units": prev_q,
                    },
                    "suggested_action": f"Pre-stage recipe ingredients and verify buffer stock for '{top_name}' ahead of peak lunch hours.",
                    "confidence": "high" if top_qty >= 20 else "medium",
                    "data_limitations": "Based on last 14 days of verified paid orders; ignores unpublished campus events.",
                    "read_only_advisory": True,
                }
            )

    for name, prev_q in sorted(prev_7.items(), key=lambda kv: -kv[1]):
        if prev_q >= 8:
            cur_q = cur_7.get(name, 0)
            drop_pct = round(((prev_q - cur_q) / prev_q) * 100.0, 1)
            if drop_pct >= 35.0:
                recs.append(
                    {
                        "id": f"declining:{name.lower().replace(' ', '_')}",
                        "category": "declining_sales",
                        "severity": "medium",
                        "what_detected": f"Declining sales detected for '{name}' (-{drop_pct}% week-over-week).",
                        "supporting_evidence": {
                            "item_name": name,
                            "prior_7d_units": prev_q,
                            "last_7d_units": cur_q,
                            "drop_percent": drop_pct,
                        },
                        "suggested_action": f"Reduce daily batch prep quantity for '{name}' and review customer feedback or availability schedule.",
                        "confidence": "medium" if prev_q >= 15 else "low",
                        "data_limitations": "Short 7d-vs-7d comparison may reflect exam weeks, holidays, or temporary stockouts.",
                        "read_only_advisory": True,
                    }
                )
                break

    # 2. Unusual Sales Pattern Detection (today vs 14d active daily average)
    daily_rev_rows = db.execute(
        select(Order.created_at, Order.total_amount).where(
            Order.canteen_id.in_(c_ids),
            Order.payment_status == "CONFIRMED",
            Order.status.notin_(NON_SALE_STATUSES),
            Order.created_at >= d14_start,
            Order.created_at <= today_end,
        )
    ).all()
    by_day_rev: dict[str, Decimal] = {}
    for ts, amt in daily_rev_rows:
        dt_u = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
        dk = dt_u.astimezone(tz).date().isoformat()
        by_day_rev[dk] = by_day_rev.get(dk, Decimal("0.00")) + Decimal(str(amt or 0))
    today_key = today_d.isoformat()
    hist_days = [v for k, v in by_day_rev.items() if k != today_key and v > 0]
    today_rev = by_day_rev.get(today_key, Decimal("0.00"))
    if len(hist_days) >= 3 and today_rev > 0:
        avg_hist = sum(hist_days) / Decimal(len(hist_days))
        if avg_hist > 0:
            delta_pct = round(float(((today_rev - avg_hist) / avg_hist) * Decimal("100")), 1)
            if abs(delta_pct) >= 35.0:
                kind = "surge" if delta_pct > 0 else "drop"
                recs.append(
                    {
                        "id": f"sales_anomaly:{today_key}:{kind}",
                        "category": "sales_anomaly",
                        "severity": "high" if delta_pct > 0 else "medium",
                        "what_detected": f"Unusual sales {kind} today ({'+' if delta_pct > 0 else ''}{delta_pct}% vs recent {len(hist_days)}-day active average).",
                        "supporting_evidence": {
                            "today_revenue_inr": float(today_rev.quantize(Decimal("0.01"))),
                            "baseline_avg_revenue_inr": float(avg_hist.quantize(Decimal("0.01"))),
                            "baseline_active_days": len(hist_days),
                        },
                        "suggested_action": (
                            "Allocate additional kitchen prep support and verify Counter 1/2 stock readiness."
                            if delta_pct > 0
                            else "Scale back afternoon batch prep quantities to avoid end-of-day unsold food waste."
                        ),
                        "confidence": "medium" if len(hist_days) >= 7 else "low",
                        "data_limitations": "Intraday comparison against full prior days; reassess after afternoon peak.",
                        "read_only_advisory": True,
                    }
                )

    # 3. Recurring Inventory Shortages & Expiring Stock
    low_stock_rows = db.execute(
        select(InventoryItem, Ingredient.name)
        .join(Ingredient, Ingredient.id == InventoryItem.ingredient_id)
        .where(
            InventoryItem.canteen_id.in_(c_ids),
            InventoryItem.is_archived.is_(False),
            InventoryItem.current_quantity <= InventoryItem.reorder_level,
        )
        .order_by(InventoryItem.current_quantity.asc())
        .limit(5)
    ).all()
    if low_stock_rows:
        names = [nm for _, nm in low_stock_rows]
        recs.append(
            {
                "id": "inventory:low_stock_shortages",
                "category": "inventory_shortage",
                "severity": "high",
                "what_detected": f"{len(low_stock_rows)} ingredient(s) are at or below reorder threshold: {', '.join(names)}.",
                "supporting_evidence": {
                    "items": [
                        {
                            "ingredient": nm,
                            "current_qty": float(inv.current_quantity),
                            "reorder_level": float(inv.reorder_level),
                            "unit": inv.unit,
                        }
                        for inv, nm in low_stock_rows
                    ]
                },
                "suggested_action": "Review automated reorder suggestions and approve purchase orders before service stockouts pause menu items.",
                "confidence": "high",
                "data_limitations": "Reflects recorded stock balances; pending physical deliveries not yet GRN-received are excluded.",
                "read_only_advisory": True,
            }
        )

    exp_cutoff = today_d + timedelta(days=5)
    exp_count = int(
        db.scalar(
            select(func.count(StockBatch.id))
            .join(InventoryItem, InventoryItem.id == StockBatch.inventory_item_id)
            .where(
                InventoryItem.canteen_id.in_(c_ids),
                StockBatch.remaining_quantity > 0,
                StockBatch.expiry_date.is_not(None),
                StockBatch.expiry_date >= today_d,
                StockBatch.expiry_date <= exp_cutoff,
            )
        )
        or 0
    )
    if exp_count > 0:
        recs.append(
            {
                "id": "inventory:expiring_batches",
                "category": "waste_prevention",
                "severity": "medium",
                "what_detected": f"{exp_count} active stock batch(es) expire within the next 5 days.",
                "supporting_evidence": {"expiring_batches_5d": exp_count, "cutoff_date": exp_cutoff.isoformat()},
                "suggested_action": "Prioritize FEFO consumption in upcoming kitchen prep plans or feature dishes using expiring batches as Today's Special.",
                "confidence": "high",
                "data_limitations": "Only tracks batches with recorded expiry_date values.",
                "read_only_advisory": True,
            }
        )

    # 4. Food Waste Hotspots (last 14 days recorded WastageRecord)
    for c in canteens:
        wa = waste_service.get_waste_analytics(db, canteen_id=c.id, period="daily", start_date=today_d - timedelta(days=13), end_date=today_d)
        top_w = (wa.get("most_wasted_items") or [])[:3]
        if top_w:
            lead = top_w[0]
            recs.append(
                {
                    "id": f"waste:{c.id}:{lead['item_name'].lower().replace(' ', '_')}",
                    "category": "waste_reduction",
                    "severity": "medium",
                    "what_detected": f"Recurring waste hotspot in {c.name}: '{lead['item_name']}' ({lead['total_quantity']} {lead['unit']}, est. ₹{lead['estimated_loss']}).",
                    "supporting_evidence": {
                        "canteen_name": c.name,
                        "item_name": lead["item_name"],
                        "source_type": lead["source_type"],
                        "waste_events_14d": lead["waste_count"],
                        "estimated_loss_inr": lead["estimated_loss"],
                        "top_reason": lead.get("top_reason"),
                    },
                    "suggested_action": f"Lower initial batch prep for '{lead['item_name']}' and cook smaller replenishment batches closer to lunch peak.",
                    "confidence": "high" if int(lead["waste_count"]) >= 3 else "medium",
                    "data_limitations": "Prepared-food cost uses estimated 40% ratio when no verified recipe is linked.",
                    "read_only_advisory": True,
                }
            )

    # 5. Forecast-backed Preparation Quantity & Peak-Hour Bottleneck Recommendations
    for c in canteens:
        try:
            fd = forecast_service.get_canteen_forecast_summary(db, c.id)
            if fd.get("status") == "ok" and fd.get("next_day_forecasts"):
                top_f = fd["next_day_forecasts"][:3]
                recs.append(
                    {
                        "id": f"forecast_prep:{c.id}",
                        "category": "prep_quantity",
                        "severity": "info",
                        "what_detected": f"Next-day AI demand forecast ready for {c.name} (top item: {top_f[0]['food_item_name']} ~{top_f[0]['predicted_quantity']} portions).",
                        "supporting_evidence": {
                            "model_algorithm": (fd.get("active_model") or {}).get("algorithm"),
                            "historical_days_used": (fd.get("active_model") or {}).get("historical_days_used"),
                            "top_items": [
                                {
                                    "item": it["food_item_name"],
                                    "predicted": it["predicted_quantity"],
                                    "recommended_prep": it.get("recommended_prep_quantity", it["predicted_quantity"]),
                                }
                                for it in top_f
                            ],
                        },
                        "suggested_action": "Use recommended preparation quantities (includes safety buffer) as your morning prep checklist baseline.",
                        "confidence": "high" if ((fd.get("active_model") or {}).get("historical_days_used") or 0) >= 21 else "medium",
                        "data_limitations": "Statistical forecast trained on historical verified orders; adjust manually for special campus events.",
                        "read_only_advisory": True,
                    }
                )
            else:
                recs.append(
                    {
                        "id": f"forecast_data_needed:{c.id}",
                        "category": "prep_quantity",
                        "severity": "info",
                        "what_detected": f"AI demand forecasting for {c.name} is still collecting baseline history ({fd.get('historical_days_available', 0)}/{fd.get('minimum_required_days', 7)} sales days).",
                        "supporting_evidence": {
                            "historical_days_available": fd.get("historical_days_available", 0),
                            "minimum_required_days": fd.get("minimum_required_days", 7),
                        },
                        "suggested_action": "Continue processing verified cafeteria orders; ML prep-quantity forecasts will activate automatically once 7 sales days accumulate.",
                        "confidence": "low",
                        "data_limitations": "Insufficient historical order days for reliable ML training; zero synthetic data generated.",
                        "read_only_advisory": True,
                    }
                )
        except Exception:
            pass

        try:
            q_dash = queue_service.get_live_queue_dashboard(db, c.id)
            if q_dash.get("crowd_level") in ("HIGH", "VERY_HIGH") or len(q_dash.get("delayed_orders") or []) > 0:
                recs.append(
                    {
                        "id": f"bottleneck:{c.id}",
                        "category": "peak_bottleneck",
                        "severity": "high",
                        "what_detected": f"Live kitchen bottleneck in {c.name}: crowd={q_dash.get('crowd_level')}, workload={q_dash.get('kitchen_workload_percent')}%, delayed={len(q_dash.get('delayed_orders') or [])}.",
                        "supporting_evidence": {
                            "active_orders": q_dash.get("active_order_count"),
                            "kitchen_workload_percent": q_dash.get("kitchen_workload_percent"),
                            "delayed_orders": len(q_dash.get("delayed_orders") or []),
                            "on_duty_staff": q_dash.get("on_duty_staff_count"),
                        },
                        "suggested_action": "Shift available staff to the overloaded preparation station and verify Counter 1/2 pickup handovers are clearing promptly.",
                        "confidence": "high",
                        "data_limitations": "Reflects live active order snapshot at query time.",
                        "read_only_advisory": True,
                    }
                )
        except Exception:
            pass

    sev_rank = {"high": 0, "medium": 1, "info": 2}
    recs.sort(key=lambda r: sev_rank.get(r["severity"], 3))
    return {
        "generated_at": now_utc.isoformat(),
        "read_only_advisory": True,
        "disclaimer": "All recommendations are read-only decision support derived from verified database records. AI never auto-modifies prices, payments, orders, or inventory.",
        "total_recommendations": len(recs),
        "recommendations": recs,
    }
