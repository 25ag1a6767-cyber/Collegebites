"""Automated cafeteria foundation: 30-min prep deadline, SLA warnings, delay flag, and separate Kitchen QR credentials.

Revision ID: 2a3b4c5d6e7f
Revises: 1f9a2b3c4d5e
Create Date: 2026-12-03 15:45:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "2a3b4c5d6e7f"
down_revision: Union[str, Sequence[str], None] = "1f9a2b3c4d5e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_exists(conn: sa.Connection, table: str, col: str) -> bool:
    insp = sa.inspect(conn)
    if not insp.has_table(table):
        return False
    return col in {c["name"] for c in insp.get_columns(table)}


def _idx_exists(conn: sa.Connection, table: str, idx: str) -> bool:
    insp = sa.inspect(conn)
    if not insp.has_table(table):
        return False
    return idx in {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    conn = op.get_bind()
    dialect = conn.dialect.name
    uuid_type = sa.Uuid(as_uuid=True)

    # 1. Orders: authoritative 30-minute deadline, persistent delay & warning timestamps
    order_cols = [
        ("prep_deadline_at", sa.Column("prep_deadline_at", sa.DateTime(timezone=True), nullable=True)),
        ("is_delayed", sa.Column("is_delayed", sa.Boolean(), nullable=False, server_default=sa.false())),
        ("delayed_at", sa.Column("delayed_at", sa.DateTime(timezone=True), nullable=True)),
        ("warning_10_sent_at", sa.Column("warning_10_sent_at", sa.DateTime(timezone=True), nullable=True)),
        ("warning_5_sent_at", sa.Column("warning_5_sent_at", sa.DateTime(timezone=True), nullable=True)),
        ("delay_notified_at", sa.Column("delay_notified_at", sa.DateTime(timezone=True), nullable=True)),
    ]
    for name, col in order_cols:
        if not _col_exists(conn, "orders", name):
            op.add_column("orders", col)

    if not _idx_exists(conn, "orders", "ix_orders_active_deadline"):
        op.create_index("ix_orders_active_deadline", "orders", ["status", "prep_deadline_at", "is_delayed"])

    # Allow counter_id to remain NULL on unpaid PAYMENT_PENDING orders until payment confirmation
    if dialect == "postgresql" and _col_exists(conn, "orders", "counter_id"):
        op.alter_column("orders", "counter_id", existing_type=uuid_type, nullable=True)

    # Backfill prep_deadline_at = confirmed_at + 30 minutes for existing confirmed orders
    if dialect == "postgresql":
        conn.execute(
            sa.text(
                """
                UPDATE orders
                SET prep_deadline_at = COALESCE(confirmed_at, created_at) + INTERVAL '30 minutes'
                WHERE payment_status = 'CONFIRMED' AND prep_deadline_at IS NULL
                """
            )
        )

    # 2. OrderQRCodes: separate Kitchen QR credential hash & single-use tracking
    qr_cols = [
        ("kitchen_qr_token_hash", sa.Column("kitchen_qr_token_hash", sa.String(128), nullable=True)),
        ("kitchen_qr_payload_encoded", sa.Column("kitchen_qr_payload_encoded", sa.String(512), nullable=True)),
        ("kitchen_qr_used_at", sa.Column("kitchen_qr_used_at", sa.DateTime(timezone=True), nullable=True)),
        (
            "kitchen_qr_scanned_by_user_id",
            sa.Column(
                "kitchen_qr_scanned_by_user_id",
                uuid_type,
                sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_order_qr_kitchen_scanner_user"),
                nullable=True,
            ),
        ),
    ]
    if dialect == "sqlite":
        with op.batch_alter_table("order_qr_codes") as batch_op:
            for name, col in qr_cols:
                if not _col_exists(conn, "order_qr_codes", name):
                    batch_op.add_column(col)
    else:
        for name, col in qr_cols:
            if not _col_exists(conn, "order_qr_codes", name):
                op.add_column("order_qr_codes", col)

    if not _idx_exists(conn, "order_qr_codes", "ix_order_qr_codes_kitchen_qr_token_hash"):
        op.create_index(
            "ix_order_qr_codes_kitchen_qr_token_hash",
            "order_qr_codes",
            ["kitchen_qr_token_hash"],
            unique=True,
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _idx_exists(conn, "order_qr_codes", "ix_order_qr_codes_kitchen_qr_token_hash"):
        op.drop_index("ix_order_qr_codes_kitchen_qr_token_hash", table_name="order_qr_codes")
    if conn.dialect.name == "sqlite":
        with op.batch_alter_table("order_qr_codes") as batch_op:
            for col in ("kitchen_qr_scanned_by_user_id", "kitchen_qr_used_at", "kitchen_qr_payload_encoded", "kitchen_qr_token_hash"):
                if _col_exists(conn, "order_qr_codes", col):
                    batch_op.drop_column(col)
    else:
        for col in ("kitchen_qr_scanned_by_user_id", "kitchen_qr_used_at", "kitchen_qr_payload_encoded", "kitchen_qr_token_hash"):
            if _col_exists(conn, "order_qr_codes", col):
                op.drop_column("order_qr_codes", col)

    if _idx_exists(conn, "orders", "ix_orders_active_deadline"):
        op.drop_index("ix_orders_active_deadline", table_name="orders")
    if conn.dialect.name == "postgresql" and _col_exists(conn, "orders", "counter_id"):
        null_cnt = conn.execute(sa.text("SELECT COUNT(*) FROM orders WHERE counter_id IS NULL")).scalar() or 0
        if int(null_cnt) == 0:
            op.alter_column("orders", "counter_id", existing_type=sa.Uuid(as_uuid=True), nullable=False)
    for col in ("delay_notified_at", "warning_5_sent_at", "warning_10_sent_at", "delayed_at", "is_delayed", "prep_deadline_at"):
        if _col_exists(conn, "orders", col):
            op.drop_column("orders", col)
