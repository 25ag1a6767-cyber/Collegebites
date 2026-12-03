from __future__ import annotations

import json
from uuid import uuid4

from fastapi.testclient import TestClient

from app.integrations.razorpay_client import razorpay_gateway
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
            "idempotency_key": f"p5-{uuid4().hex[:12]}",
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


def test_phase5_public_pickup_board_dual_counters_etag_and_zero_pii(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    pickup = login_as(client, "pickup@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    # Staff-only board remains protected without auth
    assert client.get("/api/v1/pickup/board").status_code == 401

    # Public board works WITHOUT auth and returns Counter 1 & Counter 2 + ETag + CDN Cache-Control
    pub0 = client.get(f"/api/v1/pickup/public-board?canteen_id={main['id']}")
    assert pub0.status_code == 200, pub0.text
    assert "ETag" in pub0.headers
    assert "s-maxage=" in pub0.headers.get("Cache-Control", "")
    data0 = pub0.json()
    assert len(data0["counters"]) == 2

    # ETag 304 Not Modified works for zero-DB-overhead polling
    pub_304 = client.get(
        f"/api/v1/pickup/public-board?canteen_id={main['id']}",
        headers={"If-None-Match": pub0.headers["ETag"]},
    )
    assert pub_304.status_code == 304

    # Place 2 orders -> distributed across Counter 1 & Counter 2
    o1 = _create_verified_order(client, student["headers"], main["id"], food["id"])
    o2 = _create_verified_order(client, student["headers"], main["id"], food["id"])
    assert o1["counter_id"] != o2["counter_id"]

    # Mark both READY via Kitchen QR scan
    kds = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"]).json()
    for o in (o1, o2):
        k_item = next(x for x in kds if x["id"] == o["id"])
        sc = client.post(
            "/api/v1/kitchen/qr/scan-ready",
            headers=kitchen["headers"],
            json={"qr_payload": k_item["kitchen_qr_payload"]},
        )
        assert sc.status_code == 200 and sc.json()["valid"] is True

    # Fetch public board unauthenticated -> both counters show their respective READY tokens
    pub1 = client.get(f"/api/v1/pickup/public-board?canteen_id={main['id']}")
    assert pub1.status_code == 200
    assert pub1.headers["ETag"] != pub0.headers["ETag"]
    b1 = pub1.json()
    assert len(b1["ready_for_pickup"]) == 2
    for col in b1["counters"]:
        assert len(col["ready_tokens"]) == 1

    # Strictly ZERO customer PII, order numbers, items, or QR secrets in serialized JSON
    raw_json = json.dumps(b1)
    assert "student@collegebites.edu" not in raw_json
    assert student["user"]["full_name"] not in raw_json
    assert o1["order_number"] not in raw_json
    assert o2["order_number"] not in raw_json
    assert "CBQR." not in raw_json
    assert "CBK." not in raw_json
    assert "customer_label" not in raw_json
    assert "item_summary" not in raw_json
    assert "total_amount" not in raw_json

    # Handover whichever order belongs to pickup staff's assigned counter (or o1 if unrestricted)
    assigned_cnt = pickup["user"].get("assigned_counter_id")
    o_handover = o1 if (not assigned_cnt or o1["counter_id"] == assigned_cnt) else o2
    o_remain = o2 if o_handover["id"] == o1["id"] else o1
    ver = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"qr_payload": o_handover["qr_token_raw"], "canteen_id": main["id"], "counter_id": o_handover["counter_id"]},
    )
    assert ver.status_code == 200 and ver.json()["can_handover"] is True, ver.text
    ho = client.post(
        "/api/v1/pickup/handover",
        headers=pickup["headers"],
        json={"order_id": o_handover["id"], "counter_id": o_handover["counter_id"], "verification_method": "qr_scan"},
    )
    assert ho.status_code == 200, ho.text

    pub2 = client.get(f"/api/v1/pickup/public-board?canteen_id={main['id']}").json()
    ready_tokens = {t["token_code"] for t in pub2["ready_for_pickup"]}
    collected_tokens = {t["token_code"] for t in pub2["recently_collected"]}
    assert o_handover["pickup_token_code"] not in ready_tokens
    assert o_handover["pickup_token_code"] in collected_tokens
    assert o_remain["pickup_token_code"] in ready_tokens
