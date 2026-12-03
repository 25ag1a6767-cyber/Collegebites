from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.engagement import Notification
from app.models.order import Order
from app.models.payment import OrderQRCode, QRVerificationEvent
from app.models.system import SecurityAlert
from tests.conftest import login_as


def _create_verified_order(client: TestClient, student_headers: dict, canteen_id: str, food_id: str, qty: int = 1) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"p34-{uuid4().hex[:12]}",
            "accepted_policy": True,
            "use_cart": False,
            "direct_items": [{"food_item_id": food_id, "quantity": qty}],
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


def test_phase3_unified_kitchen_display_and_role_qr_isolation(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")

    canteens = client.get("/api/v1/canteens").json()
    main = next(c for c in canteens if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    created = _create_verified_order(client, student["headers"], main["id"], food["id"], qty=2)
    assert created["kitchen_qr_payload"] is None
    assert created["qr_token_raw"] is not None

    # Customer cannot access unified kitchen orders
    cust_kds = client.get("/api/v1/kitchen/orders", headers=student["headers"])
    assert cust_kds.status_code == 403

    # Kitchen staff gets unified kitchen display feed with Kitchen QR and NO customer pickup QR
    kds_res = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"])
    assert kds_res.status_code == 200, kds_res.text
    kds_orders = kds_res.json()
    target = next((o for o in kds_orders if o["id"] == created["id"]), None)
    assert target is not None
    assert target["kitchen_qr_payload"] is not None
    assert target["kitchen_qr_payload"].startswith("CBK.")
    assert target["qr_token_raw"] is None  # Customer Pickup QR MUST be stripped from Kitchen feed!
    assert target["counter_name"] is not None
    assert target["prep_deadline_at"] is not None
    assert target["lifecycle_stage"] == "QUEUED"

    # Admin also sees unified all-cafeteria kitchen orders
    admin_kds = client.get("/api/v1/kitchen/orders", headers=admin["headers"])
    assert admin_kds.status_code == 200
    assert any(o["id"] == created["id"] for o in admin_kds.json())


def test_phase4_kitchen_qr_scan_ready_security_idempotency_and_delayed_completion(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    # Order 1: Normal direct PLACED -> READY via Kitchen QR scan (no manual Accept / Start Prep)
    o1 = _create_verified_order(client, student["headers"], main["id"], food["id"], qty=1)
    kds_o1 = next(o for o in client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json() if o["id"] == o1["id"])
    kitchen_qr_1 = kds_o1["kitchen_qr_payload"]
    pickup_qr_1 = o1["qr_token_raw"]

    # 1. Scanning Customer Pickup QR at Kitchen endpoint must be rejected with WRONG_QR_TYPE
    wrong_res = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": pickup_qr_1},
    )
    assert wrong_res.status_code == 200, wrong_res.text
    assert wrong_res.json()["valid"] is False
    assert wrong_res.json()["result_code"] == "WRONG_QR_TYPE"

    # 2. Tampered Kitchen QR must be rejected with INVALID_KITCHEN_QR and log SecurityAlert
    tampered_res = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": "CBK.forgedtoken12345.000000000000000000000000"},
    )
    assert tampered_res.status_code == 200
    assert tampered_res.json()["valid"] is False
    assert tampered_res.json()["result_code"] == "INVALID_KITCHEN_QR"

    # 3. Valid Kitchen QR marks PLACED order directly READY and notifies customer once
    ok_res = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": kitchen_qr_1},
    )
    assert ok_res.status_code == 200, ok_res.text
    ok_data = ok_res.json()
    assert ok_data["valid"] is True
    assert ok_data["already_ready"] is False
    assert ok_data["result_code"] == "MARKED_READY"
    assert ok_data["order"]["status"] == "READY"
    assert ok_data["order"]["lifecycle_stage"] == "READY"

    ready_notifs_1 = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == UUID(o1["id"]), Notification.event_type == "order_ready")
    ).all()
    assert len(ready_notifs_1) == 1

    # 4. Duplicate Kitchen QR scan returns ALREADY_READY and does NOT send duplicate READY notification
    dup_res = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": kitchen_qr_1},
    )
    assert dup_res.status_code == 200
    dup_data = dup_res.json()
    assert dup_data["valid"] is False
    assert dup_data["already_ready"] is True
    assert dup_data["result_code"] == "ALREADY_READY"

    ready_notifs_after = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == UUID(o1["id"]), Notification.event_type == "order_ready")
    ).all()
    assert len(ready_notifs_after) == 1

    # 5. Order 2: Past 30-min deadline (DELAYED) -> Kitchen QR MUST STILL WORK to mark READY!
    o2 = _create_verified_order(client, student["headers"], main["id"], food["id"], qty=1)
    oid2 = UUID(o2["id"])
    past_deadline = datetime.now(timezone.utc) - timedelta(minutes=12)
    clean_db_and_seed.execute(
        update(Order)
        .where(Order.id == oid2)
        .values(prep_deadline_at=past_deadline, is_delayed=True, delayed_at=past_deadline)
    )
    clean_db_and_seed.commit()

    kds_o2 = next(o for o in client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json() if o["id"] == o2["id"])
    assert kds_o2["is_delayed"] is True
    delayed_ready = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": kds_o2["kitchen_qr_payload"]},
    )
    assert delayed_ready.status_code == 200, delayed_ready.text
    assert delayed_ready.json()["valid"] is True
    assert delayed_ready.json()["order"]["status"] == "READY"

    # 6. Order 3: Cancelled/rejected order -> Kitchen QR must be rejected with CANCELLED_OR_REVOKED
    o3 = _create_verified_order(client, student["headers"], main["id"], food["id"], qty=1)
    kds_o3 = next(o for o in client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json() if o["id"] == o3["id"])
    rej = client.post(
        f"/api/v1/kitchen/orders/{o3['id']}/reject",
        headers=kitchen["headers"],
        json={"reason": "Out of stock"},
    )
    assert rej.status_code == 200, rej.text
    scan_revoked = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": kds_o3["kitchen_qr_payload"]},
    )
    assert scan_revoked.status_code == 200
    assert scan_revoked.json()["valid"] is False
    assert scan_revoked.json()["result_code"] == "CANCELLED_OR_REVOKED"

    # Verify audit trail in QRVerificationEvent
    events = clean_db_and_seed.scalars(
        select(QRVerificationEvent).where(QRVerificationEvent.verification_method == "kitchen_qr_scan")
    ).all()
    codes = {e.result_code for e in events}
    assert {"WRONG_QR_TYPE", "INVALID_KITCHEN_QR", "MARKED_READY", "ALREADY_READY", "CANCELLED_OR_REVOKED"}.issubset(codes)
    # Verify SecurityAlert was logged for forged QR
    alerts = clean_db_and_seed.scalars(select(SecurityAlert)).all()
    assert len(alerts) >= 1
