from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.engagement import Notification
from app.models.order import Order
from app.models.system import AuditLog
from app.services.maintenance_service import run_scheduled_maintenance
from tests.conftest import login_as


def _create_verified_order(client: TestClient, student_headers: dict, canteen_id: str, food_id: str) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"p6-{uuid4().hex[:12]}",
            "accepted_policy": True,
            "use_cart": False,
            "direct_items": [{"food_item_id": food_id, "quantity": 1}],
        },
    )
    assert co.status_code == 201, co.text
    order = co.json()
    pay_id = f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=order["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student_headers,
        json={
            "order_id": order["id"],
            "razorpay_order_id": order["razorpay_order_id"],
            "razorpay_payment_id": pay_id,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert ver.status_code == 200, ver.text
    return ver.json()


def test_phase6_sla_sweep_endpoint_and_maintenance_integration(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    o_warn10 = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o_delay = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o_fresh = _create_verified_order(client, student["headers"], main["id"], food["id"])

    now = datetime.now(timezone.utc)
    clean_db_and_seed.execute(
        update(Order).where(Order.id == UUID(o_warn10["id"])).values(prep_deadline_at=now + timedelta(minutes=8))
    )
    clean_db_and_seed.execute(
        update(Order).where(Order.id == UUID(o_delay["id"])).values(prep_deadline_at=now - timedelta(minutes=3))
    )
    clean_db_and_seed.commit()

    # Customer and non-admin kitchen staff cannot call /queue/sla-sweep (authorized admin/manager only)
    assert client.post("/api/v1/queue/sla-sweep", headers=student["headers"]).status_code == 403
    assert client.post("/api/v1/queue/sla-sweep", headers=kitchen["headers"]).status_code == 403

    # Manager/Admin trigger processes the 2 orders approaching/past deadline, logs AuditLog, skips the fresh 30m order
    sw1 = client.post(f"/api/v1/queue/sla-sweep?canteen_id={main['id']}", headers=manager["headers"])
    assert sw1.status_code == 200, sw1.text
    d1 = sw1.json()
    assert d1["checked_orders"] == 2
    assert d1["events_triggered"] == 2
    assert d1.get("executed_at") is not None

    audit_rows = clean_db_and_seed.scalars(select(AuditLog).where(AuditLog.action == "queue.sla_sweep")).all()
    assert len(audit_rows) == 1

    # Second sweep immediately after triggers 0 duplicate events
    sw2 = client.post(f"/api/v1/queue/sla-sweep?canteen_id={main['id']}", headers=manager["headers"])
    assert sw2.status_code == 200
    assert sw2.json()["events_triggered"] == 0

    # Verify DB state: o_warn10 got 10m warning, o_delay got DELAYED without duplicate 10m/5m spam, o_fresh untouched
    n_w10 = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == UUID(o_warn10["id"]), Notification.event_type == "order_warning_10m")
    ).all()
    assert len(n_w10) == 1

    n_delay_all = clean_db_and_seed.scalars(
        select(Notification).where(
            Notification.order_id == UUID(o_delay["id"]),
            Notification.event_type.in_(("order_warning_10m", "order_warning_5m", "order_sla_delayed")),
        )
    ).all()
    assert [n.event_type for n in n_delay_all] == ["order_sla_delayed"]

    fresh_row = clean_db_and_seed.get(Order, UUID(o_fresh["id"]))
    assert fresh_row.warning_10_sent_at is None
    assert fresh_row.is_delayed is False

    # Scheduled maintenance also invokes SLA sweep cleanly
    maint = run_scheduled_maintenance(clean_db_and_seed, trigger="test")
    assert "sla_sweep" in maint
    assert maint["sla_sweep"]["events_triggered"] == 0
