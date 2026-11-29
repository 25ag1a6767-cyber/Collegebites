"""Seed realistic historical PAID orders so the AI Demand Forecasting pipeline has data to train on.

Usage (from the `backend/` folder, after `python -m app.cli.seed_demo` has created canteens + menu):

    python -m app.cli.seed_forecast_demo                    # Main Canteen, 45 days
    python -m app.cli.seed_forecast_demo --days 60
    python -m app.cli.seed_forecast_demo --slug snacks-canteen
    python -m app.cli.seed_forecast_demo --reset            # delete previous demo orders first

All generated orders use order_number prefix "DEMO-FC-" so they can be removed again with --clean.
Orders are written as payment_status=CONFIRMED / status=COMPLETED, which is exactly what
forecast_service.py reads. This is DEMO data only.
"""
from __future__ import annotations

import argparse
import random
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.time_utils import get_college_tz, today_college
from app.models.college import Canteen, Counter
from app.models.menu import FoodItem
from app.models.order import Order, OrderItem

DEMO_PREFIX = "DEMO-FC-"

# Relative demand by weekday (Mon=0 ... Sun=6): busy weekdays, quiet weekends (college canteen).
WEEKDAY_FACTOR = {0: 1.10, 1: 1.05, 2: 1.00, 3: 1.00, 4: 0.95, 5: 0.55, 6: 0.30}

# (start_hour, end_hour, weight) -> breakfast, lunch, evening snacks
HOUR_BANDS = [(8, 10, 0.25), (12, 14, 0.50), (16, 18, 0.25)]


def _pick_time(rng: random.Random, day, tz) -> datetime:
    band = rng.choices(HOUR_BANDS, weights=[b[2] for b in HOUR_BANDS])[0]
    hour = rng.randint(band[0], band[1] - 1)
    local = datetime.combine(day, time(hour, rng.randint(0, 59), rng.randint(0, 59)), tzinfo=tz)
    return local.astimezone(timezone.utc)


def _clean(db) -> int:
    ids = db.scalars(select(Order.id).where(Order.order_number.like(f"{DEMO_PREFIX}%"))).all()
    if ids:
        db.execute(delete(Order).where(Order.id.in_(ids)))  # order_items cascade via FK ondelete
        db.commit()
    return len(ids)


def seed(slug: str, days: int, seed_value: int, reset: bool) -> dict:
    rng = random.Random(seed_value)
    tz = get_college_tz()
    today = today_college()

    with SessionLocal() as db:
        canteen = db.scalar(select(Canteen).where(Canteen.slug == slug))
        if not canteen:
            raise SystemExit(f"Canteen with slug '{slug}' not found. Run `python -m app.cli.seed_demo` first.")

        counter = db.scalar(
            select(Counter).where(Counter.canteen_id == canteen.id, Counter.is_active.is_(True)).order_by(Counter.code)
        )
        if not counter:
            raise SystemExit("No active counter found for this canteen.")

        items = db.scalars(
            select(FoodItem).where(FoodItem.canteen_id == canteen.id, FoodItem.is_active.is_(True))
        ).all()
        if not items:
            raise SystemExit("No active food items found for this canteen. Seed the menu first.")

        removed = _clean(db) if reset else 0
        existing = db.scalar(select(Order.id).where(Order.order_number.like(f"{DEMO_PREFIX}%")).limit(1))
        if existing and not reset:
            raise SystemExit("Demo forecast orders already exist. Re-run with --reset to regenerate.")

        # Each item gets a stable popularity so the model has a signal to learn (e.g. biryani > veg puff).
        popularity = {it.id: rng.uniform(0.5, 1.6) for it in items}

        total_orders = 0
        sales_days = 0
        seq = 0
        # Generate from `days` ago up to yesterday, plus today.
        for offset in range(days, -1, -1):
            day = today - timedelta(days=offset)
            factor = WEEKDAY_FACTOR[day.weekday()]

            # Build per-item daily demand (mean ~ 12 units * popularity * weekday), with noise and a mild upward trend.
            trend = 1.0 + 0.004 * (days - offset)
            demands: dict = {}
            for it in items:
                mean_units = 12.0 * popularity[it.id] * factor * trend
                units = max(0, int(round(rng.gauss(mean_units, mean_units * 0.18))))
                if units:
                    demands[it] = units
            if not demands:
                continue
            sales_days += 1

            # Split each item's daily units into small orders of 1-3 units, then bundle 1-3 lines per order.
            lines: list[tuple[FoodItem, int]] = []
            for it, units in demands.items():
                left = units
                while left > 0:
                    q = min(left, rng.randint(1, 3))
                    lines.append((it, q))
                    left -= q
            rng.shuffle(lines)

            idx = 0
            while idx < len(lines):
                take = rng.randint(1, 3)
                bundle = lines[idx : idx + take]
                idx += take

                seq += 1
                created = _pick_time(rng, day, tz)
                subtotal = Decimal("0.00")
                order = Order(
                    order_number=f"{DEMO_PREFIX}{seq:06d}",
                    canteen_id=canteen.id,
                    counter_id=counter.id,
                    is_guest=True,
                    guest_name="Demo Student",
                    order_type="pickup",
                    order_channel="web",
                    status="COMPLETED",
                    payment_status="CONFIRMED",
                    payment_method="razorpay",
                    created_at=created,
                    updated_at=created,
                    confirmed_at=created,
                    completed_at=created + timedelta(minutes=15),
                    inventory_deducted=True,
                    notes="Demo data for AI forecasting",
                )
                for it, q in bundle:
                    price = Decimal(str(it.base_price)).quantize(Decimal("0.01"))
                    line_total = (price * q).quantize(Decimal("0.01"))
                    subtotal += line_total
                    order.items.append(
                        OrderItem(
                            food_item_id=it.id,
                            item_name=it.name,
                            quantity=q,
                            unit_price=price,
                            line_subtotal=line_total,
                            tax_amount=Decimal("0.00"),
                            line_total=line_total,
                            prep_status="READY",
                            created_at=created,
                            updated_at=created,
                        )
                    )
                order.subtotal_amount = subtotal
                order.total_amount = subtotal
                db.add(order)
                total_orders += 1

            db.commit()

        return {
            "canteen": canteen.name,
            "items_used": len(items),
            "sales_days": sales_days,
            "orders_created": total_orders,
            "previous_demo_orders_removed": removed,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed demo paid orders for AI demand forecasting")
    parser.add_argument("--slug", default="main-canteen", help="Canteen slug (default: main-canteen)")
    parser.add_argument("--days", type=int, default=45, help="Days of history to generate (default: 45, min 8)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible data")
    parser.add_argument("--reset", action="store_true", help="Delete earlier DEMO-FC-* orders before seeding")
    parser.add_argument("--clean", action="store_true", help="Only delete DEMO-FC-* orders and exit")
    parser.add_argument("--force", action="store_true", help="Allow running when ENVIRONMENT=production (demo deployments only)")
    args = parser.parse_args()

    if settings.is_production and not args.force:
        raise SystemExit(
            "Refusing to seed demo orders while ENVIRONMENT=production. "
            "Use --force only if this deployment is a demo/portfolio database."
        )

    if args.clean:
        with SessionLocal() as db:
            print("Removed demo orders:", _clean(db))
        return

    if args.days < 8:
        raise SystemExit("--days must be at least 8")

    print("Seeded forecast demo data:", seed(args.slug, args.days, args.seed, args.reset))


if __name__ == "__main__":
    main()
