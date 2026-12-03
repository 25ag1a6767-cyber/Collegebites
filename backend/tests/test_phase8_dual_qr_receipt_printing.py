from __future__ import annotations

import base64
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.integrations.razorpay_client import razorpay_gateway
from app.models.payment import OrderQRCode, ReceiptPrintJob
from tests.conftest import login_as


def test_phase8_dual_qr_receipt_printing_segregation_and_end_to_end_scan(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    co = client.post(
        "/api/v1/orders/checkout",
        headers=student["headers"],
        json={
            "canteen_id": main["id"],
            "payment_method": "razorpay",
            "idempotency_key": f"p8-{uuid4().hex[:12]}",
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 2, "special_instructions": "Less oil"}],
        },
    )
    assert co.status_code == 201, co.text
    pending = co.json()
    pay_id = f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=pending["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student["headers"],
        json={
            "order_id": pending["id"],
            "razorpay_order_id": pending["razorpay_order_id"],
            "razorpay_payment_id": pay_id,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert ver.status_code == 200, ver.text
    order = ver.json()
    oid = UUID(order["id"])

    qr_row = clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == oid))
    assert qr_row is not None and qr_row.kitchen_qr_payload_encoded
    kitchen_qr_bytes = qr_row.kitchen_qr_payload_encoded.encode("utf-8")
    pickup_qr_bytes = order["qr_token_raw"].encode("utf-8")

    # 1. Customer ESC/POS receipt embeds Customer Pickup QR (CBQR.) and NEVER Kitchen QR (CBK.)
    cust_esc = client.get(f"/api/v1/printing/receipts/{order['order_number']}/escpos", headers=student["headers"])
    assert cust_esc.status_code == 200, cust_esc.text
    cust_raw = base64.b64decode(cust_esc.json()["escpos_base64"])
    assert pickup_qr_bytes in cust_raw
    assert kitchen_qr_bytes not in cust_raw
    assert b"CBK." not in cust_raw

    # 2. Customer is blocked (403) from fetching copy_type=kitchen
    cust_kitchen_deny = client.get(
        f"/api/v1/printing/receipts/{order['order_number']}/escpos?copy_type=kitchen",
        headers=student["headers"],
    )
    assert cust_kitchen_deny.status_code == 403

    # 3. Kitchen ESC/POS copy & KOT ESC/POS embed Kitchen QR (CBK.) and NEVER Customer Pickup QR (CBQR.)
    k_esc = client.get(
        f"/api/v1/printing/receipts/{order['order_number']}/escpos?copy_type=kitchen",
        headers=kitchen["headers"],
    )
    assert k_esc.status_code == 200, k_esc.text
    k_raw = base64.b64decode(k_esc.json()["escpos_base64"])
    assert kitchen_qr_bytes in k_raw
    assert pickup_qr_bytes not in k_raw
    assert b"CBQR." not in k_raw
    assert b"Less oil" in k_raw

    kot_esc = client.get(f"/api/v1/printing/kitchen-ticket/{order['order_number']}/escpos", headers=kitchen["headers"])
    assert kot_esc.status_code == 200, kot_esc.text
    kot_raw = base64.b64decode(kot_esc.json()["escpos_base64"])
    assert kitchen_qr_bytes in kot_raw
    assert pickup_qr_bytes not in kot_raw
    assert b"CBQR." not in kot_raw

    # 4. Print agent claiming the kitchen_receipt job receives Kitchen QR in both ESC/POS and receipt_snapshot
    reg = client.post(
        "/api/v1/printing/kitchen/printers/register",
        headers=manager["headers"],
        json={
            "canteen_id": main["id"],
            "department": "kitchen",
            "device_name": "Kitchen Dual-QR Printer",
            "connection_type": "local_usb",
            "paper_width": "80mm",
        },
    ).json()
    agent_hdr = {"X-Print-Agent-Id": reg["agent_id"], "X-Print-Agent-Token": reg["agent_token"]}
    client.post(
        "/api/v1/printing/agent/heartbeat",
        headers=agent_hdr,
        json={"is_connected": True, "is_online": True, "paper_status": "available"},
    )
    claim = client.post("/api/v1/printing/agent/jobs/claim", headers=agent_hdr).json()
    assert claim["claimed"] is True
    claimed_raw = base64.b64decode(claim["escpos_base64"])
    assert kitchen_qr_bytes in claimed_raw
    assert pickup_qr_bytes not in claimed_raw
    assert claim["receipt_snapshot"]["qr_payload"] == qr_row.kitchen_qr_payload_encoded

    # 5. Complete kitchen_receipt job, enqueue KOT job, and confirm local agent claims KOT with Kitchen QR too
    comp1 = client.post(
        f"/api/v1/printing/agent/jobs/{claim['job']['id']}/complete",
        headers=agent_hdr,
        json={"printed_segment_index": len(claim["segments"]), "printed_byte_offset": claim["segments"][-1]["byte_end"]},
    )
    assert comp1.status_code == 200, comp1.text

    from app.models.order import Order as OrderModel
    from app.services.receipt_service import ensure_kot_print_job_for_accepted_order

    ord_model = clean_db_and_seed.get(OrderModel, oid)
    kot_job = ensure_kot_print_job_for_accepted_order(clean_db_and_seed, ord_model)
    clean_db_and_seed.commit()
    assert kot_job is not None and kot_job.job_type == "kot" and kot_job.status == "pending"

    claim_kot = client.post("/api/v1/printing/agent/jobs/claim", headers=agent_hdr).json()
    assert claim_kot["claimed"] is True
    assert claim_kot["job"]["job_type"] == "kot"
    claimed_kot_raw = base64.b64decode(claim_kot["escpos_base64"])
    assert kitchen_qr_bytes in claimed_kot_raw
    assert pickup_qr_bytes not in claimed_kot_raw

    # 6. Scanning the exact Kitchen QR extracted from the printed job marks the order READY!
    scan_res = client.post(
        "/api/v1/kitchen/qr/scan-ready",
        headers=kitchen["headers"],
        json={"qr_payload": claim["receipt_snapshot"]["qr_payload"]},
    )
    assert scan_res.status_code == 200 and scan_res.json()["valid"] is True
    assert scan_res.json()["order"]["status"] == "READY"

    # 7. Verify exactly 1 customer_receipt, 1 kitchen_receipt, and 1 kot job exist (zero duplicates)
    jobs = clean_db_and_seed.scalars(select(ReceiptPrintJob).where(ReceiptPrintJob.order_id == oid)).all()
    assert sorted(j.job_type for j in jobs) == ["customer_receipt", "kitchen_receipt", "kot"]
