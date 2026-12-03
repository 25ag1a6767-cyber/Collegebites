from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import Payment, ReceiptPrintJob
from tests.conftest import login_as


def _create_verified_order(client: TestClient, student_headers: dict, canteen_id: str, food_id: str) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "payment_method": "razorpay",
            "idempotency_key": f"p9-{uuid4().hex[:12]}",
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food_id, "quantity": 2}],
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


def test_phase9_live_operations_monitor_exact_db_telemetry(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    # Customer must be denied access
    assert client.get("/api/v1/reports/live-operations", headers=student["headers"]).status_code == 403

    # Create 3 confirmed orders:
    # - o_delay: stays in kitchen queue and is past 30m SLA -> counts in kitchen_queue & delayed_orders
    # - o_ready: marked READY via Kitchen QR -> counts in ready_orders
    # - o_done: marked READY then handed over -> counts in collected_orders_today
    o_delay = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o_ready = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o_done = _create_verified_order(client, student["headers"], main["id"], food["id"])

    past_dl = datetime.now(timezone.utc) - timedelta(minutes=5)
    clean_db_and_seed.execute(
        update(Order).where(Order.id == UUID(o_delay["id"])).values(prep_deadline_at=past_dl, is_delayed=True, delayed_at=past_dl)
    )
    clean_db_and_seed.commit()

    kds = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json()
    for target in (o_ready, o_done):
        k_item = next(x for x in kds if x["id"] == target["id"])
        sc = client.post(
            "/api/v1/kitchen/qr/scan-ready",
            headers=kitchen["headers"],
            json={"qr_payload": k_item["kitchen_qr_payload"]},
        )
        assert sc.status_code == 200 and sc.json()["valid"] is True

    # Hand over o_done as manager
    ho = client.post(
        "/api/v1/pickup/handover",
        headers=manager["headers"],
        json={"order_id": o_done["id"], "counter_id": o_done["counter_id"], "verification_method": "qr_scan"},
    )
    assert ho.status_code == 200, ho.text

    # Trigger 1 invalid QR scan -> increments qr_scan_failures_today
    client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": "CBK.forged000.000000000000000000000000"},
    )

    # Trigger 1 failed network print job -> increments print_failures_today
    client.post(
        f"/api/v1/printing/receipts/{o_ready['order_number']}/print",
        headers=manager["headers"],
        json={"printer_target": "network_escpos", "paper_width": "80mm"},
    )

    # Create 1 failed payment attempt -> increments payment_failures_today
    unpaid_co = client.post(
        "/api/v1/orders/checkout",
        headers=student["headers"],
        json={
            "canteen_id": main["id"],
            "payment_method": "razorpay",
            "idempotency_key": f"p9-fail-{uuid4().hex[:10]}",
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
        },
    ).json()
    clean_db_and_seed.execute(
        update(Payment).where(Payment.order_id == UUID(unpaid_co["id"])).values(status="FAILED")
    )
    clean_db_and_seed.commit()

    res = client.get(f"/api/v1/reports/live-operations?canteen_id={main['id']}", headers=manager["headers"])
    assert res.status_code == 200, res.text
    m = res.json()
    assert m["active_orders"] == 2
    assert m["kitchen_queue_orders"] == 1
    assert m["ready_orders"] == 1
    assert m["collected_orders_today"] == 1
    assert m["delayed_orders"] == 1
    assert len(m["counter_workload"]) == 2
    assert sum(c["kitchen_queue_count"] for c in m["counter_workload"]) == 1
    assert sum(c["ready_count"] for c in m["counter_workload"]) == 1
    assert m["payment_failures_today"] == 1
    assert m["print_failures_today"] >= 1
    assert m["paused_print_jobs_today"] == 0
    assert m["qr_scan_failures_today"] >= 1
    assert m["workload_formula"] == "SUM(estimated_prep_minutes) + SUM(active_item_units * 2)"
    assert m["server_time"] is not None

    # Verify live counter-specific queue endpoint returns active item units & counter workload
    q_info = client.get(f"/api/v1/queue/orders/{o_delay['order_number']}", headers=student["headers"]).json()
    assert q_info["counter_active_item_units"] >= 2
    assert q_info["counter_workload_minutes"] > 0
