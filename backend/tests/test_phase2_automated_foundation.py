from __future__ import annotations

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.engagement import Notification
from app.models.order import Order
from app.models.payment import OrderQRCode, PaymentWebhookEvent, PickupToken, ReceiptPrintJob
from tests.conftest import login_as


def _checkout_only(client: TestClient, student_headers: dict, canteen_id: str, food_id: str, qty: int = 1) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"p2-{uuid4().hex[:12]}",
            "accepted_policy": True,
            "use_cart": False,
            "direct_items": [{"food_item_id": food_id, "quantity": qty}],
        },
    )
    assert co.status_code == 201, co.text
    return co.json()


def _verify_order(client: TestClient, student_headers: dict, order: dict) -> dict:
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


def _create_and_verify_order(client: TestClient, student_headers: dict, canteen_id: str, food_id: str, qty: int = 1) -> dict:
    order = _checkout_only(client, student_headers, canteen_id, food_id, qty=qty)
    return _verify_order(client, student_headers, order)


def _sign_webhook(body_bytes: bytes) -> str:
    secret = razorpay_gateway.webhook_secret.encode("utf-8")
    return hmac.new(secret, body_bytes, hashlib.sha256).hexdigest()


def test_phase2_unpaid_and_failed_payment_isolation(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{canteen['id']}/items").json()[0]

    # 1. Pending unpaid checkout must NOT assign counter, token, QR, deadline, kitchen entry, or print job
    unpaid = _checkout_only(client, student["headers"], canteen["id"], food["id"], qty=1)
    assert unpaid["status"] == "PAYMENT_PENDING"
    assert unpaid["payment_status"] == "PENDING"
    assert unpaid["counter_id"] is None, "Counter must NOT be assigned before payment confirmation"
    assert unpaid["counter_name"] is None
    assert unpaid["pickup_token_code"] is None
    assert unpaid["qr_token_raw"] is None
    assert unpaid["kitchen_qr_payload"] is None
    assert unpaid["prep_deadline_at"] is None
    assert unpaid["discount_amount"] == "0.00"
    assert unpaid["tax_amount"] == "0.00"

    oid = UUID(unpaid["id"])
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == oid)) is None
    assert clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == oid)) is None
    assert clean_db_and_seed.scalars(select(ReceiptPrintJob).where(ReceiptPrintJob.order_id == oid)).all() == []
    kds = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json()
    assert all(o["id"] != unpaid["id"] for o in kds)

    # 2. Invalid Razorpay signature must be rejected with 400 and leave zero tokens/QRs/prints
    bad_ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student["headers"],
        json={
            "order_id": unpaid["id"],
            "razorpay_order_id": unpaid["razorpay_order_id"],
            "razorpay_payment_id": f"pay_{uuid4().hex[:12]}",
            "razorpay_signature": "0" * 64,
            "payment_method": "upi",
        },
    )
    assert bad_ver.status_code == 400
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == oid)) is None

    # 3. Failed payment must never assign counter, token, QR, or print job
    fail_res = client.post(
        "/api/v1/payments/razorpay/fail",
        headers=student["headers"],
        json={
            "order_id": unpaid["id"],
            "razorpay_order_id": unpaid["razorpay_order_id"],
            "reason": "Insufficient bank balance",
        },
    )
    assert fail_res.status_code == 200, fail_res.text
    failed_ord = fail_res.json()
    assert failed_ord["status"] == "PAYMENT_FAILED"
    assert failed_ord["counter_id"] is None
    assert failed_ord["pickup_token_code"] is None
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == oid)) is None
    assert clean_db_and_seed.scalars(select(ReceiptPrintJob).where(ReceiptPrintJob.order_id == oid)).all() == []


def test_phase2_deadline_dual_qr_and_workload_counter_balancing(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    cid = canteen["id"]
    detail = client.get(f"/api/v1/canteens/{cid}").json()
    assert len(detail["counters"]) == 2
    items = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    food = items[0]

    # Place 4 consecutive verified orders -> Counter 1 and Counter 2 must balance workload (2 each)
    created = [_create_and_verify_order(client, student["headers"], cid, food["id"], qty=2) for _ in range(4)]
    counter_ids = [o["counter_id"] for o in created]
    assert all(c is not None for c in counter_ids)
    assert len(set(counter_ids)) == 2, f"Expected balanced assignment across 2 counters, got {counter_ids}"
    for cid_choice in set(counter_ids):
        assert counter_ids.count(cid_choice) == 2

    first = created[0]
    assert first["paid_at"] is not None
    assert first["prep_deadline_at"] is not None
    assert first["server_time"] is not None
    assert first["lifecycle_stage"] == "QUEUED"
    assert first["is_delayed"] is False
    assert first["kitchen_qr_payload"] is None  # Customers must NEVER receive Kitchen QR!
    assert first["qr_token_raw"] and "#token=CBQR." in first["qr_token_raw"]

    paid_dt = datetime.fromisoformat(first["paid_at"].replace("Z", "+00:00"))
    dl_dt = datetime.fromisoformat(first["prep_deadline_at"].replace("Z", "+00:00"))
    assert 1795 <= (dl_dt - paid_dt).total_seconds() <= 1805

    # Verify separate Kitchen QR hash & Pickup QR hash exist in DB and differ
    qr_row = clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == UUID(first["id"])))
    assert qr_row is not None
    assert qr_row.token_hash
    assert qr_row.kitchen_qr_token_hash
    assert qr_row.token_hash != qr_row.kitchen_qr_token_hash
    assert qr_row.kitchen_qr_payload_encoded and qr_row.kitchen_qr_payload_encoded.startswith("CBK.")
    assert qr_row.expires_at is None

    # Verify per-counter queue positions: 2 orders on Counter 1 -> pos 1 & 2; 2 on Counter 2 -> pos 1 & 2
    by_counter: dict[str, list[dict]] = {}
    for o in created:
        by_counter.setdefault(o["counter_id"], []).append(o)
    for cnt_orders in by_counter.values():
        o_first = client.get(f"/api/v1/orders/{cnt_orders[0]['order_number']}", headers=student["headers"]).json()
        o_second = client.get(f"/api/v1/orders/{cnt_orders[1]['order_number']}", headers=student["headers"]).json()
        assert o_first["queue_position"] == 1
        assert o_first["orders_ahead_count"] == 0
        assert o_second["queue_position"] == 2
        assert o_second["orders_ahead_count"] == 1


def test_phase2_webhook_idempotency_amount_currency_and_duplicate_callbacks(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{canteen['id']}/items").json()[0]

    pending = _checkout_only(client, student["headers"], canteen["id"], food["id"], qty=2)
    oid = UUID(pending["id"])
    expected_paise = int((Decimal(pending["total_amount"]) * 100).quantize(Decimal("1")))
    pay_id = f"pay_wh_{uuid4().hex[:12]}"

    # 1. Invalid webhook signature -> rejected 400
    bad_body = json.dumps({"event": "payment.captured", "event_id": f"evt_bad_{uuid4().hex[:8]}"}).encode("utf-8")
    r_bad = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=bad_body,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": "invalid_sig"},
    )
    assert r_bad.status_code == 400

    # 2. Valid signature but tampered amount -> discrepancy flagged, order NOT confirmed
    mismatch_payload = {
        "event": "payment.captured",
        "event_id": f"evt_amt_{uuid4().hex[:8]}",
        "payload": {
            "payment": {
                "entity": {
                    "id": f"pay_low_{uuid4().hex[:8]}",
                    "order_id": pending["razorpay_order_id"],
                    "amount": expected_paise - 100,
                    "currency": "INR",
                    "method": "upi",
                }
            }
        },
    }
    mismatch_bytes = json.dumps(mismatch_payload).encode("utf-8")
    r_mis = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=mismatch_bytes,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": _sign_webhook(mismatch_bytes)},
    )
    assert r_mis.status_code == 200
    assert r_mis.json()["status"] == "discrepancy_flagged"
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == oid)) is None

    # 3. Valid signature + exact amount & INR currency -> confirms order once
    ok_payload = {
        "event": "payment.captured",
        "event_id": f"evt_ok_{uuid4().hex[:10]}",
        "payload": {
            "payment": {
                "entity": {
                    "id": pay_id,
                    "order_id": pending["razorpay_order_id"],
                    "amount": expected_paise,
                    "currency": "INR",
                    "method": "upi",
                }
            }
        },
    }
    ok_bytes = json.dumps(ok_payload).encode("utf-8")
    ok_sig = _sign_webhook(ok_bytes)
    r_ok = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=ok_bytes,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": ok_sig},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "processed"

    ord_after = client.get(f"/api/v1/orders/{pending['order_number']}", headers=student["headers"]).json()
    assert ord_after["payment_status"] == "CONFIRMED"
    assert ord_after["counter_id"] is not None
    assert ord_after["pickup_token_code"] is not None
    assert ord_after["prep_deadline_at"] is not None
    orig_token = ord_after["pickup_token_code"]
    orig_counter = ord_after["counter_id"]
    orig_deadline = ord_after["prep_deadline_at"]

    # 4. Duplicate webhook replay -> already_processed, zero duplicates
    r_dup = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=ok_bytes,
        headers={"Content-Type": "application/json", "X-Razorpay-Signature": ok_sig},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "already_processed"

    # 5. Follow-up verify callback on already-confirmed order -> idempotent, unchanged token/counter/deadline
    v_sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=pending["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    r_ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student["headers"],
        json={
            "order_id": pending["id"],
            "razorpay_order_id": pending["razorpay_order_id"],
            "razorpay_payment_id": pay_id,
            "razorpay_signature": v_sig,
            "payment_method": "upi",
        },
    )
    assert r_ver.status_code == 200
    v_data = r_ver.json()
    assert v_data["pickup_token_code"] == orig_token
    assert v_data["counter_id"] == orig_counter
    assert v_data["prep_deadline_at"] == orig_deadline

    clean_db_and_seed.expire_all()
    assert len(clean_db_and_seed.scalars(select(PickupToken).where(PickupToken.order_id == oid)).all()) == 1
    assert len(clean_db_and_seed.scalars(select(OrderQRCode).where(OrderQRCode.order_id == oid)).all()) == 1
    assert sorted(j.job_type for j in clean_db_and_seed.scalars(select(ReceiptPrintJob).where(ReceiptPrintJob.order_id == oid)).all()) == [
        "customer_receipt",
        "kitchen_receipt",
    ]
    assert clean_db_and_seed.scalar(select(PaymentWebhookEvent).where(PaymentWebhookEvent.event_id == ok_payload["event_id"])) is not None


def test_phase2_concurrent_payment_confirmations_counter_balancing(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{canteen['id']}/items").json()[0]

    # Create 8 pending orders first (all with counter_id=None)
    pending_orders = [_checkout_only(client, student["headers"], canteen["id"], food["id"], qty=1) for _ in range(8)]
    assert all(p["counter_id"] is None for p in pending_orders)

    # Confirm all 8 concurrently -> advisory lock must prevent skew & duplicate tokens
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda o: _verify_order(client, student["headers"], o), pending_orders))

    tokens = [r["pickup_token_code"] for r in results]
    counters = [r["counter_id"] for r in results]
    assert len(set(tokens)) == 8, f"Duplicate tokens under concurrency: {tokens}"
    assert len(set(counters)) == 2, f"Expected 2 counters, got {counters}"
    counts = sorted(counters.count(c) for c in set(counters))
    assert counts == [4, 4], f"Expected exact 4/4 counter balance under lock, got {counts}"


def test_phase2_sla_warnings_10m_5m_delayed_idempotent(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{canteen['id']}/items").json()[0]
    order_data = _create_and_verify_order(client, student["headers"], canteen["id"], food["id"])
    oid = UUID(order_data["id"])

    # 1. Move deadline to 9 minutes remaining -> 10m warning fires ONCE
    now = datetime.now(timezone.utc)
    clean_db_and_seed.execute(update(Order).where(Order.id == oid).values(prep_deadline_at=now + timedelta(minutes=9)))
    clean_db_and_seed.commit()

    r1 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    r2 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    assert r1["warning_stage"] == "warning_10m"
    assert r1["warning_10_sent_at"] is not None
    assert r2["warning_10_sent_at"] == r1["warning_10_sent_at"]
    w10_notifs = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == oid, Notification.event_type == "order_warning_10m")
    ).all()
    assert len(w10_notifs) == 1

    # 2. Move deadline to 4 minutes remaining -> 5m warning fires ONCE
    clean_db_and_seed.execute(update(Order).where(Order.id == oid).values(prep_deadline_at=now + timedelta(minutes=4)))
    clean_db_and_seed.commit()

    r3 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    r4 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    assert r3["warning_stage"] == "warning_5m"
    assert r3["warning_5_sent_at"] is not None
    assert r4["warning_5_sent_at"] == r3["warning_5_sent_at"]
    w5_notifs = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == oid, Notification.event_type == "order_warning_5m")
    ).all()
    assert len(w5_notifs) == 1

    # 3. Move deadline to 2 minutes PAST 00:00 -> marked DELAYED once, stays in active queue, QR still valid!
    clean_db_and_seed.execute(update(Order).where(Order.id == oid).values(prep_deadline_at=now - timedelta(minutes=2)))
    clean_db_and_seed.commit()

    r5 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    r6 = client.get(f"/api/v1/orders/{order_data['order_number']}", headers=student["headers"]).json()
    assert r5["is_delayed"] is True
    assert r5["delayed_at"] is not None
    assert r5["warning_stage"] == "delayed"
    assert r5["remaining_seconds"] == 0
    assert r5["queue_position"] == 1  # Still in active queue!
    assert r6["delayed_at"] == r5["delayed_at"]

    delayed_notifs = clean_db_and_seed.scalars(
        select(Notification).where(Notification.order_id == oid, Notification.event_type == "order_sla_delayed")
    ).all()
    assert len(delayed_notifs) == 1

    # Verify QR was NOT expired or revoked by 30-min timeout
    qr_row = clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == oid))
    assert qr_row.expires_at is None
    assert qr_row.revoked_at is None
