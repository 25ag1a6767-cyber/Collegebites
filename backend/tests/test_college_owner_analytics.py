import json
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time_utils import now_college
from app.models.college import Canteen, Counter
from app.models.menu import FoodItem
from app.models.order import Order, OrderItem
from app.models.payment import Payment, PaymentReconciliation
from tests.conftest import login_as


def _owner_login(client, identifier: str, password: str) -> dict:
    resp = client.post("/api/owner/auth/login", json={"identifier": identifier, "password": password})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {
        "headers": {"Authorization": f"Bearer {data['access_token']}"},
        "token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "user": data["user"],
    }


def test_college_owner_provisioning_auth_isolation_and_rbac(client):
    # 1. Non-admins cannot create College Owner accounts
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")
    resp = client.post(
        "/api/v1/admin/owners",
        headers=manager["headers"],
        json={
            "full_name": "Unauthorized Owner",
            "email": "unauth.owner@collegebites.edu",
            "password": "StrongPassword@123",
        },
    )
    assert resp.status_code == 403

    # Canteen manager also cannot sneak COLLEGE_OWNER via /admin/users/staff
    resp_staff = client.post(
        "/api/v1/admin/users/staff",
        headers=manager["headers"],
        json={
            "full_name": "Sneaky Owner",
            "email": "sneaky@collegebites.edu",
            "password": "StrongPassword@123",
            "employee_code": "OWN-999",
            "designation": "Owner",
            "role_names": ["COLLEGE_OWNER"],
        },
    )
    assert resp_staff.status_code == 403

    # 2. Super Admin creates a dedicated COLLEGE_OWNER account cleanly
    super_admin = login_as(client, "superadmin@collegebites.edu", "Admin@12345")
    created = client.post(
        "/api/v1/admin/owners",
        headers=super_admin["headers"],
        json={
            "full_name": "Dr. Rajeshwar Rao",
            "email": "chairman@aceec.ac.in",
            "phone": "+919000112233",
            "password": "OwnerSecure@2026",
        },
    )
    assert created.status_code == 201, created.text
    owner_user = created.json()
    assert owner_user["roles"] == ["COLLEGE_OWNER"]
    assert owner_user["user_kind"] == "owner"

    # Combining COLLEGE_OWNER with operational role is rejected
    bad_mix = client.patch(
        f"/api/v1/admin/users/{owner_user['id']}/roles",
        headers=super_admin["headers"],
        json={"role_names": ["COLLEGE_OWNER", "college_admin"]},
    )
    assert bad_mix.status_code == 400

    # List owners works for Super Admin
    owners_list = client.get("/api/v1/admin/owners", headers=super_admin["headers"])
    assert owners_list.status_code == 200
    assert any(o["email"] == "chairman@aceec.ac.in" for o in owners_list.json())

    # 3. Unified /auth/login ALSO works for COLLEGE_OWNER (issuing strictly isolated owner_analytics scope),
    # while /api/owner/auth/login strictly rejects all non-owners (even super_admin!)
    owner_on_std = client.post(
        "/api/v1/auth/login",
        json={"identifier": "chairman@aceec.ac.in", "password": "OwnerSecure@2026"},
    )
    assert owner_on_std.status_code == 200, owner_on_std.text
    std_owner_headers = {"Authorization": f"Bearer {owner_on_std.json()['access_token']}"}
    assert client.get("/api/owner/analytics/overview", headers=std_owner_headers).status_code == 200
    assert client.get("/api/v1/admin/users", headers=std_owner_headers).status_code == 403
    assert client.get("/api/v1/kitchen/orders", headers=std_owner_headers).status_code == 403

    for email, pw in (
        ("student@collegebites.edu", "Student@12345"),
        ("kitchen@collegebites.edu", "Staff@12345"),
        ("manager@collegebites.edu", "Staff@12345"),
        ("admin@collegebites.edu", "Admin@12345"),
        ("superadmin@collegebites.edu", "Admin@12345"),
    ):
        r = client.post("/api/owner/auth/login", json={"identifier": email, "password": pw})
        assert r.status_code == 403, f"{email} should be blocked from owner login"

    # 4. Unauthenticated & non-owner callers (even super_admin) are blocked from /api/owner/analytics/*
    owner_endpoints = (
        "/api/owner/analytics/overview",
        "/api/owner/analytics/sales",
        "/api/owner/analytics/products",
        "/api/owner/analytics/orders",
        "/api/owner/analytics/payments",
        "/api/owner/analytics/operations",
    )
    for ep in owner_endpoints:
        assert client.get(ep).status_code == 401
        assert client.get(ep, headers=super_admin["headers"]).status_code == 403
        assert client.get(ep, headers=manager["headers"]).status_code == 403

    # 5. Owner authenticates via /api/owner/auth/login and gets strictly isolated read-only session
    owner = _owner_login(client, "chairman@aceec.ac.in", "OwnerSecure@2026")
    assert client.get("/api/owner/auth/me", headers=owner["headers"]).status_code == 200

    # Owner MUST be blocked (403) from all admin, kitchen, inventory, pickup, order, menu-mutation, customer endpoints
    forbidden_for_owner = [
        ("GET", "/api/v1/admin/users"),
        ("GET", "/api/v1/admin/orders"),
        ("GET", "/api/v1/reports/dashboard"),
        ("GET", "/api/v1/reports/live-operations"),
        ("GET", "/api/v1/kitchen/orders"),
        ("GET", "/api/v1/inventory/suppliers"),
        ("POST", "/api/v1/inventory/ingredients"),
        ("GET", "/api/v1/customers/profile"),
        ("GET", "/api/v1/orders/my"),
        ("GET", "/api/v1/notifications/my"),
        ("POST", "/api/v1/orders/checkout"),
        ("POST", "/api/v1/pickup/handover"),
    ]
    for method, path in forbidden_for_owner:
        res = client.request(method, path, headers=owner["headers"], json={})
        assert res.status_code == 403, f"COLLEGE_OWNER should get 403 on {method} {path}, got {res.status_code}"

    # 6. Refresh preserves owner scope, and logout revokes the session immediately
    refreshed = client.post("/api/owner/auth/refresh", json={"refresh_token": owner["refresh_token"]})
    assert refreshed.status_code == 200, refreshed.text
    new_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    assert client.get("/api/owner/analytics/overview", headers=new_headers).status_code == 200

    logout_res = client.post("/api/owner/auth/logout", headers=new_headers)
    assert logout_res.status_code == 200
    assert client.get("/api/owner/analytics/overview", headers=new_headers).status_code == 401


def test_college_owner_analytics_empty_state_has_no_fake_data(client):
    owner = _owner_login(client, "owner@collegebites.edu", "Owner@12345")
    res = client.get("/api/owner/analytics/overview", headers=owner["headers"])
    assert res.status_code == 200, res.text
    body = res.json()

    # Zero orders exist -> every revenue/business metric must report has_data=False and None (never fake values)
    so = body["sales_overview"]
    assert so["today_sales"]["has_data"] is False
    assert so["today_sales"]["amount"] is None
    assert so["yesterday_sales"]["has_data"] is False
    assert so["yesterday_sales"]["amount"] is None
    assert so["this_week_sales"]["has_data"] is False
    assert so["this_month_sales"]["has_data"] is False
    assert so["total_completed_orders"]["has_data"] is False
    assert so["total_completed_orders"]["count"] is None
    assert so["average_order_value"]["has_data"] is False
    assert so["average_order_value"]["amount"] is None

    bo = body["business_overview"]
    assert bo["total_items_sold_today"]["has_data"] is False
    assert bo["most_selling_item"]["has_data"] is False
    assert bo["least_selling_item"]["has_data"] is False
    assert bo["daily_sales_growth"]["has_data"] is False
    assert bo["total_successful_payments"]["has_data"] is False
    assert bo["failed_payments"]["has_data"] is False
    assert bo["failed_payments"]["excluded_from_revenue"] is True

    charts = body["charts"]
    assert charts["today_hourly_sales"]["has_data"] is False
    assert charts["last_7_days_sales"]["has_data"] is False
    assert charts["top_5_items"]["has_data"] is False


def test_college_owner_analytics_verified_financial_accuracy_and_deduplication(client, clean_db_and_seed: Session):
    db = clean_db_and_seed
    main_canteen = db.scalar(select(Canteen).where(Canteen.slug == "main-canteen"))
    assert main_canteen is not None
    counters = list(
        db.scalars(
            select(Counter).where(Counter.canteen_id == main_canteen.id).order_by(Counter.code.asc())
        ).all()
    )
    assert len(counters) == 2
    c1, c2 = counters[0], counters[1]

    biryani = db.scalar(select(FoodItem).where(FoodItem.slug == "chicken-dum-biryani"))
    dosa = db.scalar(select(FoodItem).where(FoodItem.slug == "masala-dosa"))
    coffee = db.scalar(select(FoodItem).where(FoodItem.slug == "cold-coffee"))
    assert biryani and dosa and coffee

    # Use deterministic IST midday timestamps (12:00 PM IST today and 12:00 PM IST yesterday)
    now_ist = now_college("Asia/Kolkata")
    today_noon = now_ist.replace(hour=12, minute=0, second=0, microsecond=0)
    if today_noon > now_ist:
        today_noon = now_ist - timedelta(minutes=20)
    yest_noon = (now_ist - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)

    def _add_order(
        *,
        order_no: str,
        counter_id,
        status: str,
        pay_status: str,
        total: Decimal,
        created_at: datetime,
        confirmed_at=None,
        ready_at=None,
        completed_at=None,
        guest_name: str = "Secret Student PII",
        guest_phone: str = "+919999888877",
        items: list[tuple[FoodItem, int]] = (),
        payments: list[tuple[str, str, Decimal, datetime | None]] = (),
    ) -> Order:
        o = Order(
            order_number=order_no,
            canteen_id=main_canteen.id,
            counter_id=counter_id,
            is_guest=True,
            guest_name=guest_name,
            guest_phone=guest_phone,
            status=status,
            payment_status=pay_status,
            payment_method="upi",
            subtotal_amount=total,
            discount_amount=Decimal("0.00"),
            tax_amount=Decimal("0.00"),
            total_amount=total,
            created_at=created_at,
            confirmed_at=confirmed_at,
            ready_at=ready_at,
            completed_at=completed_at,
        )
        db.add(o)
        db.flush()
        for fi, qty in items:
            line = (fi.base_price * Decimal(qty)).quantize(Decimal("0.01"))
            db.add(
                OrderItem(
                    order_id=o.id,
                    food_item_id=fi.id,
                    item_name=fi.name,
                    quantity=qty,
                    unit_price=fi.base_price,
                    line_subtotal=line,
                    tax_amount=Decimal("0.00"),
                    line_total=line,
                )
            )
        for idx, (provider, p_st, p_amt, p_conf) in enumerate(payments):
            p = Payment(
                order_id=o.id,
                provider=provider,
                method="upi",
                provider_order_id=f"rzo_{order_no}_{idx}_{uuid4().hex[:6]}",
                provider_payment_id=f"rzp_{order_no}_{idx}_{uuid4().hex[:6]}" if p_st == "CONFIRMED" else None,
                amount=p_amt,
                status=p_st,
                confirmed_at=p_conf,
                created_at=created_at,
            )
            db.add(p)
            db.flush()
            if p_st == "CONFIRMED" and idx == 0 and status not in ("CANCELLED", "REJECTED"):
                db.add(
                    PaymentReconciliation(
                        payment_id=p.id,
                        order_id=o.id,
                        gateway_provider=provider,
                        expected_amount=p_amt,
                        settled_amount=p_amt,
                        discrepancy_amount=Decimal("0.00"),
                        status="matched",
                        reconciled_at=p_conf,
                    )
                )
        return o

    # 1) Today: Verified paid & COMPLETED order at Counter 1 -> ₹135 (1 Biryani ₹80 + 1 Dosa ₹55), 10m prep, 15m total
    _add_order(
        order_no="CB-OWN-TODAY-1",
        counter_id=c1.id,
        status="COMPLETED",
        pay_status="CONFIRMED",
        total=Decimal("135.00"),
        created_at=today_noon,
        confirmed_at=today_noon,
        ready_at=today_noon + timedelta(minutes=10),
        completed_at=today_noon + timedelta(minutes=15),
        items=[(biryani, 1), (dosa, 1)],
        payments=[("razorpay", "CONFIRMED", Decimal("135.00"), today_noon)],
    )

    # 2) Today: Verified paid PREPARING order at Counter 2 -> ₹80 (1 Biryani), WITH DUPLICATE CONFIRMED PAYMENT ROW!
    # Revenue must count ₹80 ONCE (never ₹160!).
    _add_order(
        order_no="CB-OWN-TODAY-2-DUP",
        counter_id=c2.id,
        status="PREPARING",
        pay_status="CONFIRMED",
        total=Decimal("80.00"),
        created_at=today_noon + timedelta(minutes=5),
        confirmed_at=today_noon + timedelta(minutes=5),
        items=[(biryani, 1)],
        payments=[
            ("razorpay", "CONFIRMED", Decimal("80.00"), today_noon + timedelta(minutes=5)),
            ("razorpay", "CONFIRMED", Decimal("80.00"), today_noon + timedelta(minutes=6)),
        ],
    )

    # 3) Today: FAILED payment order -> ₹500 (MUST NOT count toward revenue)
    _add_order(
        order_no="CB-OWN-FAILED-1",
        counter_id=None,
        status="PAYMENT_FAILED",
        pay_status="FAILED",
        total=Decimal("500.00"),
        created_at=today_noon + timedelta(minutes=7),
        items=[(biryani, 5)],
        payments=[("razorpay", "FAILED", Decimal("500.00"), None)],
    )

    # 4) Today: PENDING unpaid order -> ₹400 (MUST NOT count toward revenue)
    _add_order(
        order_no="CB-OWN-PENDING-1",
        counter_id=None,
        status="PAYMENT_PENDING",
        pay_status="PENDING",
        total=Decimal("400.00"),
        created_at=today_noon + timedelta(minutes=8),
        items=[(dosa, 4)],
        payments=[("razorpay", "PENDING", Decimal("400.00"), None)],
    )

    # 5) Today: CANCELLED order even with CONFIRMED payment -> ₹300 (MUST NOT count toward completed sales/revenue)
    _add_order(
        order_no="CB-OWN-CANCELLED-1",
        counter_id=c1.id,
        status="CANCELLED",
        pay_status="CONFIRMED",
        total=Decimal("300.00"),
        created_at=today_noon + timedelta(minutes=9),
        confirmed_at=today_noon + timedelta(minutes=9),
        items=[(coffee, 6)],
        payments=[("razorpay", "CONFIRMED", Decimal("300.00"), today_noon + timedelta(minutes=9))],
    )

    # 6) Yesterday: Verified paid & COMPLETED order at Counter 1 -> ₹100 (2 Cold Coffee ₹50)
    _add_order(
        order_no="CB-OWN-YEST-1",
        counter_id=c1.id,
        status="COMPLETED",
        pay_status="CONFIRMED",
        total=Decimal("100.00"),
        created_at=yest_noon,
        confirmed_at=yest_noon,
        ready_at=yest_noon + timedelta(minutes=8),
        completed_at=yest_noon + timedelta(minutes=12),
        items=[(coffee, 2)],
        payments=[("razorpay", "CONFIRMED", Decimal("100.00"), yest_noon)],
    )

    db.commit()

    owner = _owner_login(client, "owner@collegebites.edu", "Owner@12345")

    # --- 1. Overview ---
    ov_res = client.get("/api/owner/analytics/overview", headers=owner["headers"])
    assert ov_res.status_code == 200, ov_res.text
    ov = ov_res.json()

    assert ov["sales_overview"]["today_sales"]["amount"] == 215.0  # 135 + 80 (NO failed/pending/cancelled/duplicate!)
    assert ov["sales_overview"]["today_sales"]["orders_count"] == 2
    assert ov["sales_overview"]["yesterday_sales"]["amount"] == 100.0
    assert ov["sales_overview"]["yesterday_sales"]["orders_count"] == 1
    assert ov["sales_overview"]["total_completed_orders"]["count"] == 2
    assert ov["sales_overview"]["total_completed_orders"]["today_count"] == 1
    assert ov["sales_overview"]["average_order_value"]["amount"] == 105.0  # (135 + 80 + 100) / 3

    assert ov["business_overview"]["total_items_sold_today"]["quantity"] == 3  # 1 Biryani + 1 Dosa + 1 Biryani
    assert ov["business_overview"]["daily_sales_growth"]["has_data"] is True
    assert ov["business_overview"]["daily_sales_growth"]["growth_percent"] == 115.0
    assert ov["business_overview"]["daily_sales_growth"]["direction"] == "up"
    assert ov["business_overview"]["most_selling_item"]["item_name"] == biryani.name
    assert ov["business_overview"]["most_selling_item"]["quantity_sold"] == 2
    assert ov["business_overview"]["least_selling_item"]["has_data"] is True
    assert ov["business_overview"]["least_selling_item"]["item_name"] == dosa.name
    assert ov["business_overview"]["least_selling_item"]["quantity_sold"] == 1
    assert ov["business_overview"]["total_successful_payments"]["count"] == 3
    assert ov["business_overview"]["total_successful_payments"]["amount"] == 315.0
    assert ov["business_overview"]["failed_payments"]["count"] == 1
    assert ov["business_overview"]["failed_payments"]["amount"] == 500.0

    # --- 2. Sales ---
    sales_res = client.get("/api/owner/analytics/sales?preset=last_7_days", headers=owner["headers"])
    assert sales_res.status_code == 200
    sales = sales_res.json()
    assert sales["summary"]["total_revenue"] == 315.0
    assert sales["summary"]["total_verified_orders"] == 3

    # Custom date range validation
    assert client.get("/api/owner/analytics/sales?preset=invalid", headers=owner["headers"]).status_code == 400
    assert (
        client.get(
            "/api/owner/analytics/sales?preset=custom&start_date=2026-12-03&end_date=2026-12-01",
            headers=owner["headers"],
        ).status_code
        == 400
    )
    today_iso = now_ist.date().isoformat()
    custom_today = client.get(
        f"/api/owner/analytics/sales?start_date={today_iso}&end_date={today_iso}",
        headers=owner["headers"],
    )
    assert custom_today.status_code == 200
    assert custom_today.json()["summary"]["total_revenue"] == 215.0

    # --- 3. Products ---
    prod_res = client.get("/api/owner/analytics/products?preset=last_7_days", headers=owner["headers"])
    assert prod_res.status_code == 200
    prod = prod_res.json()
    assert prod["summary"]["total_items_sold"] == 5  # 2 Biryani + 2 Coffee + 1 Dosa
    assert prod["summary"]["total_item_revenue"] == 315.0
    assert prod["lowest_selling_available"] is True
    assert prod["lowest_selling_items"][0]["item_name"] == dosa.name

    # --- 4. Orders ---
    ord_res = client.get("/api/owner/analytics/orders?preset=today", headers=owner["headers"])
    assert ord_res.status_code == 200
    ords = ord_res.json()
    assert ords["summary"]["total_orders"] == 5
    assert ords["summary"]["verified_paid_orders"] == 2
    assert ords["summary"]["completed_orders"] == 1
    assert ords["summary"]["cancelled_orders"] == 1
    assert ords["summary"]["failed_orders"] == 1
    assert ords["summary"]["pending_payment_orders"] == 1

    # --- 5. Payments ---
    pay_res = client.get("/api/owner/analytics/payments?preset=today", headers=owner["headers"])
    assert pay_res.status_code == 200
    pays = pay_res.json()
    assert pays["summary"]["successful_razorpay_count"] == 2
    assert pays["summary"]["successful_razorpay_amount"] == 215.0
    assert pays["summary"]["total_verified_payment_amount"] == 215.0
    assert pays["summary"]["duplicate_confirmed_records_excluded"] == 1
    assert pays["summary"]["failed_payments_count"] == 1
    assert pays["summary"]["failed_payments_amount"] == 500.0
    assert pays["summary"]["pending_payments_count"] == 1
    assert pays["summary"]["pending_payments_amount"] == 400.0
    assert pays["reconciliation"]["matched_count"] == 2

    # --- 6. Operations (strictly the 2 existing cafeteria counters + accurate processing times) ---
    ops_res = client.get("/api/owner/analytics/operations?preset=today", headers=owner["headers"])
    assert ops_res.status_code == 200
    ops = ops_res.json()
    assert len(ops["counters"]) == 2
    by_code = {c["counter_code"]: c for c in ops["counters"]}
    assert by_code["C1"]["orders_count"] == 1
    assert by_code["C1"]["revenue"] == 135.0
    assert by_code["C2"]["orders_count"] == 1
    assert by_code["C2"]["revenue"] == 80.0
    assert ops["processing_time"]["has_reliable_timestamps"] is True
    assert ops["processing_time"]["avg_prep_minutes"] == 10.0
    assert ops["processing_time"]["avg_fulfillment_minutes"] == 15.0

    # --- 7. Strict Zero-PII Check across ALL 6 owner analytics payloads ---
    for payload in (ov, sales, prod, ords, pays, ops):
        serialized = json.dumps(payload)
        for forbidden_token in ("Secret Student PII", "9999888877", "rzp_", "rzo_", "guest_phone", "customer_email"):
            assert forbidden_token not in serialized, f"PII/secret token '{forbidden_token}' leaked in owner analytics!"
