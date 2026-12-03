"""College Owner role, read-only permission, and analytics query indexes.

Revision ID: 3b4c5d6e7f8a
Revises: 2a3b4c5d6e7f
Create Date: 2026-12-03 20:15:00.000000
"""

from datetime import datetime, timezone
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = "3b4c5d6e7f8a"
down_revision: Union[str, Sequence[str], None] = "2a3b4c5d6e7f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _idx_exists(conn: sa.Connection, table: str, idx: str) -> bool:
    insp = sa.inspect(conn)
    if not insp.has_table(table):
        return False
    return idx in {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    # 1. Analytics performance indexes (non-blocking reads for owner analytics dashboard)
    if insp.has_table("orders") and not _idx_exists(conn, "orders", "ix_orders_payment_confirmed_at"):
        op.create_index("ix_orders_payment_confirmed_at", "orders", ["payment_status", "confirmed_at"])
    if insp.has_table("payments") and not _idx_exists(conn, "payments", "ix_payments_status_confirmed_at"):
        op.create_index("ix_payments_status_confirmed_at", "payments", ["status", "confirmed_at"])
    if insp.has_table("order_items") and not _idx_exists(conn, "order_items", "ix_order_items_order_food"):
        op.create_index("ix_order_items_order_food", "order_items", ["order_id", "food_item_id"])

    # 2. Ensure COLLEGE_OWNER role and read-only owner_analytics:view permission exist
    if insp.has_table("roles") and insp.has_table("permissions") and insp.has_table("role_permissions"):
        now = datetime.now(timezone.utc)
        dialect = conn.dialect.name
        is_sqlite = dialect == "sqlite"

        def _new_id():
            u = uuid.uuid4()
            return u.hex if is_sqlite else u

        role_id = conn.execute(sa.text("SELECT id FROM roles WHERE name = 'COLLEGE_OWNER'")).scalar()
        if not role_id:
            role_id = _new_id()
            conn.execute(
                sa.text(
                    """
                    INSERT INTO roles (id, name, display_name, description, is_system, created_at, updated_at)
                    VALUES (:id, 'COLLEGE_OWNER', 'College Owner', 'Read-only executive cafeteria analytics role', :is_sys, :now, :now)
                    """
                ),
                {"id": role_id, "is_sys": 1 if is_sqlite else True, "now": now},
            )

        perm_id = conn.execute(sa.text("SELECT id FROM permissions WHERE code = 'owner_analytics:view'")).scalar()
        if not perm_id:
            perm_id = _new_id()
            conn.execute(
                sa.text(
                    """
                    INSERT INTO permissions (id, code, resource, action, description, created_at, updated_at)
                    VALUES (:id, 'owner_analytics:view', 'owner_analytics', 'view', 'Read-only College Owner analytics access', :now, :now)
                    """
                ),
                {"id": perm_id, "now": now},
            )

        link_exists = conn.execute(
            sa.text(
                "SELECT 1 FROM role_permissions WHERE role_id = :role_id AND permission_id = :perm_id"
            ),
            {"role_id": role_id, "perm_id": perm_id},
        ).scalar()
        if not link_exists:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO role_permissions (id, role_id, permission_id, created_at, updated_at)
                    VALUES (:id, :role_id, :perm_id, :now, :now)
                    """
                ),
                {"id": _new_id(), "role_id": role_id, "perm_id": perm_id, "now": now},
            )


def downgrade() -> None:
    conn = op.get_bind()
    if _idx_exists(conn, "order_items", "ix_order_items_order_food"):
        op.drop_index("ix_order_items_order_food", table_name="order_items")
    if _idx_exists(conn, "payments", "ix_payments_status_confirmed_at"):
        op.drop_index("ix_payments_status_confirmed_at", table_name="payments")
    if _idx_exists(conn, "orders", "ix_orders_payment_confirmed_at"):
        op.drop_index("ix_orders_payment_confirmed_at", table_name="orders")
    # Preserve any existing COLLEGE_OWNER user assignments safely on downgrade; remove role only if unused
    insp = sa.inspect(conn)
    if insp.has_table("roles") and insp.has_table("user_roles"):
        role_id = conn.execute(sa.text("SELECT id FROM roles WHERE name = 'COLLEGE_OWNER'")).scalar()
        if role_id:
            assigned = conn.execute(
                sa.text("SELECT COUNT(*) FROM user_roles WHERE role_id = :rid"), {"rid": role_id}
            ).scalar() or 0
            if int(assigned) == 0:
                conn.execute(sa.text("DELETE FROM role_permissions WHERE role_id = :rid"), {"rid": role_id})
                conn.execute(sa.text("DELETE FROM roles WHERE id = :rid"), {"rid": role_id})
