from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.auth import StaffProfile, User
from app.models.order import Order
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
            "idempotency_key": f"p7-{uuid4().hex[:12]}",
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


def test_phase7_counter_isolation_kitchen_qr_rejection_and_delayed_pickup(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    pickup = login_as(client, "pickup@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    detail = client.get(f"/api/v1/canteens/{main['id']}").json()
    c1_id = detail["counters"][0]["id"]
    c2_id = detail["counters"][1]["id"]
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    # Create 2 orders so one goes to Counter 1 and one goes to Counter 2
    o1 = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o2 = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o_c1 = o1 if o1["counter_id"] == c1_id else o2
    o_c2 = o2 if o2["counter_id"] == c2_id else o1
    assert o_c1["counter_id"] == c1_id and o_c2["counter_id"] == c2_id

    # Mark o_c1 as DELAYED (past 30-min deadline) BEFORE Kitchen QR READY scan!
    past_dl = datetime.now(timezone.utc) - timedelta(minutes=15)
    clean_db_and_seed.execute(
        update(Order).where(Order.id == UUID(o_c1["id"])).values(prep_deadline_at=past_dl, is_delayed=True, delayed_at=past_dl)
    )
    clean_db_and_seed.commit()

    # Check Operational Token Board masks pickup QR verification path for kitchen_staff!
    k_ops = client.get(f"/api/v1/pickup/token-board?canteen_id={main['id']}", headers=kitchen["headers"])
    assert k_ops.status_code == 200
    all_k_cards = k_ops.json()["new_orders"] + k_ops.json()["ready_for_pickup"]
    assert all(card["qr_verification_path"] is None for card in all_k_cards)

    # Mark both orders READY via Kitchen QR scan
    kds = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json()
    k_c1 = next(x for x in kds if x["id"] == o_c1["id"])
    k_c2 = next(x for x in kds if x["id"] == o_c2["id"])
    for k_ord in (k_c1, k_c2):
        r = client.post(
            "/api/v1/kitchen/qr/scan-ready",
            headers=kitchen["headers"],
            json={"qr_payload": k_ord["kitchen_qr_payload"]},
        )
        assert r.status_code == 200 and r.json()["valid"] is True

    # Lock pickup staff user strictly to Counter 1 in DB
    pickup_user = clean_db_and_seed.scalar(select(User).where(User.email == "pickup@collegebites.edu"))
    staff_prof = clean_db_and_seed.scalar(select(StaffProfile).where(StaffProfile.user_id == pickup_user.id))
    assert staff_prof is not None
    staff_prof.assigned_counter_id = UUID(c1_id)
    clean_db_and_seed.commit()

    # 1. Scanning Kitchen QR (CBK.) at pickup verify endpoint -> rejected with WRONG_QR_TYPE
    wrong_qr = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"qr_payload": k_c1["kitchen_qr_payload"]},
    )
    assert wrong_qr.status_code == 200
    assert wrong_qr.json()["valid"] is False
    assert wrong_qr.json()["result_code"] == "WRONG_QR_TYPE"

    # 2. Counter 1 staff tries to verify Counter 2 order WITHOUT sending counter_id -> blocked with WRONG_COUNTER!
    wrong_cnt_verify = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"qr_payload": o_c2["qr_token_raw"]},
    )
    assert wrong_cnt_verify.status_code == 200
    assert wrong_cnt_verify.json()["valid"] is False
    assert wrong_cnt_verify.json()["result_code"] == "WRONG_COUNTER"

    # 3. Counter 1 staff tries to handover Counter 2 order -> blocked with 409!
    wrong_cnt_ho = client.post(
        "/api/v1/pickup/handover",
        headers=pickup["headers"],
        json={"order_id": o_c2["id"], "verification_method": "qr_scan"},
    )
    assert wrong_cnt_ho.status_code == 409

    # 4. Counter 1 staff verifies & hands over DELAYED Counter 1 order past 30-min deadline -> SUCCEEDS!
    ok_verify = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"qr_payload": o_c1["qr_token_raw"]},
    )
    assert ok_verify.status_code == 200
    assert ok_verify.json()["valid"] is True
    assert ok_verify.json()["can_handover"] is True

    ok_ho = client.post(
        "/api/v1/pickup/handover",
        headers=pickup["headers"],
        json={"order_id": o_c1["id"], "verification_method": "qr_scan"},
    )
    assert ok_ho.status_code == 200, ok_ho.text

    # 5. Re-scanning Pickup QR after handover -> ALREADY_COLLECTED
    dup_verify = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"qr_payload": o_c1["qr_token_raw"]},
    )
    assert dup_verify.status_code == 200
    assert dup_verify.json()["valid"] is False
    assert dup_verify.json()["result_code"] == "ALREADY_COLLECTED"

    # 6. Re-scanning Kitchen QR after handover -> ALREADY_COLLECTED
    dup_k = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": k_c1["kitchen_qr_payload"]},
    )
    assert dup_k.status_code == 200
    assert dup_k.json()["valid"] is False
    assert dup_k.json()["result_code"] == "ALREADY_COLLECTED"
