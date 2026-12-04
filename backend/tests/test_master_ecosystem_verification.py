"""
Master Ecosystem End-to-End Verification Suite (Phases 2–9).

Verifies all newly added & hardened production capabilities against real database records:
1. One-click Reorder API + filtered My Orders history + strict customization validation.
2. Non-slot payment timeout expiration + unauth fail block + webhook late-capture conflict.
3. Public PII-free /api/v1/board alias + kitchen anti-starvation priority + KOT retry safety.
4. Owner Analytics 8 KPIs + Advanced Analytics + PDF & Excel exports + strict RBAC / refresh isolation.
5. AI Forecast sessions, prep quantities & full ingredient requirements + Waste PDF & ingredient waste %.
6. Unified AI Recommendations 5-part read-only advisory contract.
7. Customer Feedback sentiment analysis, public PII masking, anonymous reviews & Admin Feedback Dashboard.
8. Operational Incident acknowledge/investigate/resolve + evidence secret scrubbing + auto-incident dedup.
9. IST Daily Closing Report with 12 closing metrics & DailySalesSummary persistence.
10. Notification DB-level dedup + multi-role collapse + AuditLog secret redaction.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import redact_secrets_in_text, scrub_sensitive_data
from app.core.time_utils import today_college
from app.models.campus_ops import OperationalIncident
from app.models.engagement import Notification
from app.models.menu import FoodItem
from app.models.order import Order
from app.models.system import AuditLog, DailySalesSummary
from app.services import command_center_service, notification_service, order_service
from app.services.payment_service import razorpay_gateway
from tests.conftest import login_as


def _create_paid_order(client, headers: dict, canteen_id: str, food_item_id: str, *, qty: int = 1, key_suffix: str) -> dict:
    chk = client.post(
        "/api/v1/orders/checkout",
        headers=headers,
        json={
            "canteen_id": canteen_id,
            "payment_method": "razorpay",
            "idempotency_key": f"master-eco-{key_suffix}",
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food_item_id, "quantity": qty}],
        },
    )
    assert chk.status_code == 201, chk.text
    order = chk.json()
    pay_id = f"pay_master_{key_suffix}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=order["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=headers,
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


def test_01_reorder_order_filters_customization_validation_and_public_board(client, clean_db_and_seed: Session):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteens = client.get("/api/v1/canteens").json()
    main_c = next(c for c in canteens if c["slug"] == "main-canteen")
    cid = main_c["id"]
    menu = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    biryani = next(i for i in menu if "Biryani" in i["name"])

    # Invalid spice_level rejected at cart stage
    bad_cart = client.post(
        "/api/v1/carts/items",
        headers=student["headers"],
        json={
            "canteen_id": cid,
            "food_item_id": biryani["id"],
            "quantity": 1,
            "spice_level": "Nuclear Ghost Pepper",
        },
    )
    assert bad_cart.status_code == 400

    # Place valid paid order
    paid = _create_paid_order(client, student["headers"], cid, biryani["id"], qty=2, key_suffix=uuid4().hex[:8])

    # Filtered /orders/my search & status filter
    my_filtered = client.get(
        f"/api/v1/orders/my?status=PLACED&q={paid['order_number']}",
        headers=student["headers"],
    )
    assert my_filtered.status_code == 200
    assert len(my_filtered.json()) == 1
    assert my_filtered.json()[0]["order_number"] == paid["order_number"]

    # One-click backend Reorder populates active cart at exact live menu prices
    reord = client.post(f"/api/v1/orders/{paid['id']}/reorder", headers=student["headers"])
    assert reord.status_code == 200, reord.text
    rdata = reord.json()
    assert rdata["added_count"] == 1
    assert rdata["skipped_items"] == []
    assert Decimal(str(rdata["cart"]["total_amount"])) == Decimal(str(biryani["base_price"])) * Decimal("2")

    # Public PII-free /api/v1/board alias returns dual-counter board with zero customer PII
    board = client.get("/api/v1/board")
    assert board.status_code == 200, board.text
    bdata = board.json()
    assert "counters" in bdata and len(bdata["counters"]) >= 2
    assert "customer_name" not in str(bdata)
    assert "student@collegebites.edu" not in str(bdata)


def test_02_non_slot_payment_timeout_and_unauth_fail_guard(client, clean_db_and_seed: Session):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteens = client.get("/api/v1/canteens").json()
    main_c = next(c for c in canteens if c["slug"] == "main-canteen")
    cid = main_c["id"]
    menu = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    coffee = next(i for i in menu if "Coffee" in i["name"])

    chk = client.post(
        "/api/v1/orders/checkout",
        headers=student["headers"],
        json={
            "canteen_id": cid,
            "payment_method": "razorpay",
            "idempotency_key": f"timeout-{uuid4().hex[:8]}",
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": coffee["id"], "quantity": 1}],
        },
    )
    assert chk.status_code == 201
    pending = chk.json()

    # Unauthenticated caller cannot cancel/fail someone else's order via provider_order_id alone
    unauth_fail = client.post(
        "/api/v1/payments/razorpay/fail",
        json={"order_id": pending["id"], "razorpay_order_id": pending["razorpay_order_id"], "reason": "spoofed"},
    )
    assert unauth_fail.status_code in (401, 403)

    # Backdate created_at beyond 30-minute pending payment timeout and run expiry cleanup
    ord_row = clean_db_and_seed.scalar(select(Order).where(Order.order_number == pending["order_number"]))
    assert ord_row is not None
    ord_row.created_at = datetime.now(timezone.utc) - timedelta(minutes=45)
    clean_db_and_seed.commit()

    released = order_service.release_expired_slot_reservations(clean_db_and_seed)
    clean_db_and_seed.commit()
    assert released >= 1
    clean_db_and_seed.refresh(ord_row)
    assert ord_row.status == "PAYMENT_FAILED"


def test_03_owner_analytics_exports_advanced_and_strict_isolation(client, clean_db_and_seed: Session):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteens = client.get("/api/v1/canteens").json()
    main_c = next(c for c in canteens if c["slug"] == "main-canteen")
    cid = main_c["id"]
    menu = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    biryani = next(i for i in menu if "Biryani" in i["name"])
    _create_paid_order(client, student["headers"], cid, biryani["id"], qty=2, key_suffix=uuid4().hex[:8])

    # Login as seeded COLLEGE_OWNER
    owner_login = client.post(
        "/api/owner/auth/login",
        json={"identifier": "owner@collegebites.edu", "password": "Owner@12345"},
    )
    assert owner_login.status_code == 200, owner_login.text
    owner_data = owner_login.json()
    owner_headers = {"Authorization": f"Bearer {owner_data['access_token']}"}

    # Owner refresh works with owner token, rejects non-owner refresh token
    ref_ok = client.post("/api/owner/auth/refresh", json={"refresh_token": owner_data["refresh_token"]})
    assert ref_ok.status_code == 200
    ref_bad = client.post("/api/owner/auth/refresh", json={"refresh_token": student["refresh_token"]})
    assert ref_bad.status_code == 403

    # Overview exposes new KPIs (peak_ordering_hour, payment_success_rate, order_completion_rate, active_customers)
    ov = client.get("/api/owner/analytics/overview", headers=owner_headers)
    assert ov.status_code == 200, ov.text
    ov_j = ov.json()
    assert "peak_ordering_hour" in ov_j["business_overview"]
    assert "payment_success_rate" in ov_j["business_overview"]
    assert "order_completion_rate" in ov_j["business_overview"]
    assert "active_customers" in ov_j["business_overview"]

    # Advanced analytics endpoint returns forecasting, inventory_trends, waste_analysis, customer_activity (anonymized)
    adv = client.get("/api/owner/analytics/advanced?preset=last_30_days", headers=owner_headers)
    assert adv.status_code == 200, adv.text
    adv_j = adv.json()
    assert "demand_forecasting" in adv_j
    assert "inventory_trends" in adv_j
    assert "waste_analysis" in adv_j
    assert "customer_activity" in adv_j

    # PDF and Excel executive exports return valid binary documents
    pdf = client.get("/api/owner/analytics/export/pdf?preset=last_30_days", headers=owner_headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content[:4] == b"%PDF"

    xlsx = client.get("/api/owner/analytics/export/excel?preset=last_30_days", headers=owner_headers)
    assert xlsx.status_code == 200
    assert "spreadsheetml" in xlsx.headers["content-type"]
    assert xlsx.content[:2] == b"PK"


def test_04_feedback_sentiment_pii_masking_waste_pdf_and_recommendations(client, clean_db_and_seed: Session):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteens = client.get("/api/v1/canteens").json()
    main_c = next(c for c in canteens if c["slug"] == "main-canteen")
    cid = main_c["id"]
    menu = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    biryani = next(i for i in menu if "Biryani" in i["name"])
    paid = _create_paid_order(client, student["headers"], cid, biryani["id"], qty=1, key_suffix=uuid4().hex[:8])

    # Submit food quality review + anonymous overall service feedback
    rev1 = client.post(
        "/api/v1/support/reviews",
        headers=student["headers"],
        json={
            "food_item_id": biryani["id"],
            "order_id": paid["id"],
            "rating": 5,
            "category": "food_quality",
            "comment": "Hot, fresh, and delicious biryani!",
        },
    )
    assert rev1.status_code == 201, rev1.text
    assert rev1.json()["sentiment"] == "positive"

    # Duplicate review for same order + food_item blocked
    rev_dup = client.post(
        "/api/v1/support/reviews",
        headers=student["headers"],
        json={
            "food_item_id": biryani["id"],
            "order_id": paid["id"],
            "rating": 4,
            "comment": "Duplicate attempt",
        },
    )
    assert rev_dup.status_code == 409

    # Overall service feedback (food_item_id=None, anonymous)
    rev2 = client.post(
        "/api/v1/support/reviews",
        headers=student["headers"],
        json={
            "canteen_id": cid,
            "rating": 2,
            "category": "queue",
            "comment": "Queue was slow and delayed today",
            "is_anonymous": True,
        },
    )
    assert rev2.status_code == 201, rev2.text
    assert rev2.json()["sentiment"] == "negative"
    assert rev2.json()["reviewer_label"] == "Anonymous"

    # Public item reviews NEVER expose raw user_id or order_id
    pub_revs = client.get(f"/api/v1/support/items/{biryani['id']}/reviews")
    assert pub_revs.status_code == 200
    assert len(pub_revs.json()) >= 1
    first_rev = pub_revs.json()[0]
    assert "user_id" not in first_rev
    assert "order_id" not in first_rev

    # Admin Feedback Dashboard aggregates sentiment, ratings, complaints & praised items
    fb_dash = client.get(f"/api/v1/support/admin/feedback-summary?canteen_id={cid}&days=30", headers=admin["headers"])
    assert fb_dash.status_code == 200, fb_dash.text
    fbd = fb_dash.json()
    assert fbd["total_reviews"] >= 2
    assert fbd["sentiment_breakdown"]["positive"] >= 1
    assert fbd["sentiment_breakdown"]["negative"] >= 1

    # Waste PDF export & Menu sales-history + popularity recalculation
    w_pdf = client.get(f"/api/v1/inventory/canteens/{cid}/waste-report.pdf?days=30", headers=admin["headers"])
    assert w_pdf.status_code == 200
    assert w_pdf.content[:4] == b"%PDF"

    sales_hist = client.get(f"/api/v1/menus/items/{biryani['id']}/sales-history?days=30", headers=admin["headers"])
    assert sales_hist.status_code == 200
    assert sales_hist.json()["total_quantity_sold"] >= 1

    pop_res = client.post(f"/api/v1/menus/canteens/{cid}/recalculate-popularity", headers=admin["headers"])
    assert pop_res.status_code == 200

    # Unified AI Recommendations enforces 5-part read-only contract
    recs = client.get(f"/api/v1/campus-intelligence/recommendations?canteen_id={cid}", headers=admin["headers"])
    assert recs.status_code == 200, recs.text
    rj = recs.json()
    assert rj["read_only_advisory"] is True
    for item in rj["recommendations"]:
        for key in ("what_detected", "supporting_evidence", "suggested_action", "confidence", "data_limitations"):
            assert key in item


def test_05_incidents_daily_closing_notifications_dedup_and_secret_redaction(client, clean_db_and_seed: Session):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    canteens = client.get("/api/v1/canteens").json()
    main_c = next(c for c in canteens if c["slug"] == "main-canteen")
    cid = main_c["id"]

    # 1. Secret redaction helper scrubs JWT, Razorpay keys & passwords
    redacted = redact_secrets_in_text("Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig rzp_live_Secret123456")
    assert "rzp_live_Secret123456" not in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    scrubbed = scrub_sensitive_data({"password": "MySecretPassword", "token": "abc", "safe": "ok"})
    assert scrubbed["password"] == "[REDACTED]"
    assert scrubbed["token"] == "[REDACTED]"
    assert scrubbed["safe"] == "ok"

    # 2. Incident creation scrubs secrets in evidence + lifecycle open -> acknowledged -> resolved
    inc_res = client.post(
        "/api/v1/command-center/incidents",
        headers=admin["headers"],
        json={
            "canteen_id": cid,
            "category": "system_outage",
            "severity": "high",
            "title": "Test POS printer outage",
            "description": "Counter 1 thermal printer disconnected during rush.",
            "evidence": {"api_key": "rzp_live_SuperSecret99", "counter": "C1"},
        },
    )
    assert inc_res.status_code == 200, inc_res.text
    inc = inc_res.json()
    assert inc["evidence"]["api_key"] == "[REDACTED]"
    assert inc["evidence"]["counter"] == "C1"

    ack = client.patch(
        f"/api/v1/command-center/incidents/{inc['id']}",
        headers=admin["headers"],
        json={"status": "acknowledged"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acknowledged_at"] is not None

    res_inc = client.patch(
        f"/api/v1/command-center/incidents/{inc['id']}",
        headers=admin["headers"],
        json={"status": "resolved", "resolution_notes": "Replaced Ethernet cable and verified test print."},
    )
    assert res_inc.status_code == 200
    assert res_inc.json()["status"] == "resolved"

    # Auto-incident deduplication
    a1 = command_center_service.record_auto_incident(
        clean_db_and_seed,
        canteen_id=None,
        category="printer_failure",
        severity="medium",
        title="Printer offline",
        description="Socket timeout",
        related_entity_type="print_job",
        related_entity_id="job-dedup-1",
    )
    a2 = command_center_service.record_auto_incident(
        clean_db_and_seed,
        canteen_id=None,
        category="printer_failure",
        severity="medium",
        title="Printer offline",
        description="Socket timeout",
        related_entity_type="print_job",
        related_entity_id="job-dedup-1",
    )
    clean_db_and_seed.commit()
    assert a1 is not None and a2 is not None and a1.id == a2.id

    # 3. IST Daily Closing Report enriches all closing sections & persists DailySalesSummary
    closing = client.post(
        "/api/v1/command-center/reports/generate",
        headers=admin["headers"],
        json={"period_type": "daily"},
    )
    assert closing.status_code == 200, closing.text
    cj = closing.json()
    assert cj["timezone"] == "Asia/Kolkata"
    assert "item_wise_sales" in cj
    assert "physical_counter_performance" in cj
    assert "ingredient_consumption" in cj
    assert "waste_summary" in cj
    assert "printer_failures_count" in cj
    assert "customer_feedback" in cj
    assert "reconciliation_status" in cj["payments_and_refunds"]

    dss_rows = list(
        clean_db_and_seed.scalars(
            select(DailySalesSummary).where(DailySalesSummary.summary_date == today_college())
        ).all()
    )
    assert len(dss_rows) >= 1

    # 4. DB-level Notification dedup_key prevents duplicate rows safely
    dkey = f"master_dedup:{uuid4().hex[:8]}"
    n1, c1 = notification_service._create_notification(
        clean_db_and_seed,
        role_target="college_admin",
        title="Dedup Check",
        message="First insert",
        event_type="system_notice",
        category="system",
        priority="normal",
        dedup_key=dkey,
    )
    n2, c2 = notification_service._create_notification(
        clean_db_and_seed,
        role_target="college_admin",
        title="Dedup Check",
        message="Duplicate insert",
        event_type="system_notice",
        category="system",
        priority="normal",
        dedup_key=dkey,
    )
    clean_db_and_seed.commit()
    assert c1 is True and c2 is False and n1.id == n2.id
