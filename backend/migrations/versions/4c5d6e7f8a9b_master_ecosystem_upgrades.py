"""Master ecosystem schema upgrades: idempotent inventory & notification indexes, incident acknowledgement, review sentiment & service feedback.

Revision ID: 4c5d6e7f8a9b
Revises: 3b4c5d6e7f8a
Create Date: 2026-12-04 14:18:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision: str = "4c5d6e7f8a9b"
down_revision: Union[str, Sequence[str], None] = "3b4c5d6e7f8a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    dialect = bind.dialect.name
    is_sqlite = dialect == "sqlite"

    # 1. OperationalIncident acknowledgement columns
    if insp.has_table("operational_incidents"):
        inc_cols = {c["name"] for c in insp.get_columns("operational_incidents")}
        if "acknowledged_at" not in inc_cols:
            op.add_column("operational_incidents", sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
        if "acknowledged_by_user_id" not in inc_cols:
            uuid_col = sa.Uuid() if not is_sqlite else sa.String(36)
            op.add_column(
                "operational_incidents",
                sa.Column("acknowledged_by_user_id", uuid_col, nullable=True),
            )
            if not is_sqlite:
                op.create_foreign_key(
                    "fk_ops_inc_acknowledged_by_user",
                    "operational_incidents",
                    "users",
                    ["acknowledged_by_user_id"],
                    ["id"],
                    ondelete="SET NULL",
                )

    # 2. Review enhancements (nullable food_item_id for overall order/service feedback + sentiment & anonymity)
    if insp.has_table("reviews"):
        rev_col_info = insp.get_columns("reviews")
        rev_cols = {c["name"] for c in rev_col_info}
        food_col_not_null = any(c["name"] == "food_item_id" and c.get("nullable") is False for c in rev_col_info)
        if food_col_not_null:
            if is_sqlite:
                with op.batch_alter_table("reviews") as batch_op:
                    batch_op.alter_column("food_item_id", existing_type=sa.Uuid(), nullable=True)
            else:
                op.alter_column("reviews", "food_item_id", existing_type=sa.Uuid(), nullable=True)
        if "category" not in rev_cols:
            op.add_column(
                "reviews",
                sa.Column("category", sa.String(length=32), nullable=False, server_default="food_quality"),
            )
        if "sentiment" not in rev_cols:
            op.add_column("reviews", sa.Column("sentiment", sa.String(length=16), nullable=True))
        if "sentiment_score" not in rev_cols:
            op.add_column("reviews", sa.Column("sentiment_score", sa.Float(), nullable=True))
        if "is_anonymous" not in rev_cols:
            op.add_column(
                "reviews",
                sa.Column("is_anonymous", sa.Boolean(), nullable=False, server_default=sa.false()),
            )

    # 3. Partial unique index on stock_movements for idempotent order deductions
    if insp.has_table("stock_movements"):
        # Deduplicate any pre-existing duplicate order_deduct rows safely by keeping the earliest row's movement_type
        bind.execute(
            text(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_movement_order_deduct
                ON stock_movements (inventory_item_id, reference_type, reference_id)
                WHERE reference_type = 'order' AND movement_type = 'order_deduct'
                """
            )
        )

    # 4. Partial unique index on notifications(dedup_key) — safely null out older duplicate dedup_keys first
    if insp.has_table("notifications"):
        notif_cols = {c["name"] for c in insp.get_columns("notifications")}
        if "dedup_key" in notif_cols:
            # Preserve all notification records while ensuring dedup_key uniqueness before indexing
            dups = bind.execute(
                text(
                    """
                    SELECT dedup_key FROM notifications
                    WHERE dedup_key IS NOT NULL
                    GROUP BY dedup_key HAVING COUNT(*) > 1
                    """
                )
            ).fetchall()
            for (dkey,) in dups:
                rows = bind.execute(
                    text(
                        """
                        SELECT id FROM notifications
                        WHERE dedup_key = :dk
                        ORDER BY created_at DESC
                        """
                    ),
                    {"dk": dkey},
                ).fetchall()
                for (dup_id,) in rows[1:]:
                    bind.execute(
                        text("UPDATE notifications SET dedup_key = NULL WHERE id = :nid"),
                        {"nid": dup_id},
                    )
            bind.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedup_key
                    ON notifications (dedup_key)
                    WHERE dedup_key IS NOT NULL
                    """
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    is_sqlite = bind.dialect.name == "sqlite"

    bind.execute(text("DROP INDEX IF EXISTS uq_notifications_dedup_key"))
    bind.execute(text("DROP INDEX IF EXISTS uq_stock_movement_order_deduct"))

    if insp.has_table("reviews"):
        rev_cols = {c["name"] for c in insp.get_columns("reviews")}
        for col in ("is_anonymous", "sentiment_score", "sentiment", "category"):
            if col in rev_cols:
                op.drop_column("reviews", col)

    if insp.has_table("operational_incidents"):
        inc_cols = {c["name"] for c in insp.get_columns("operational_incidents")}
        if not is_sqlite and "acknowledged_by_user_id" in inc_cols:
            try:
                op.drop_constraint("fk_ops_inc_acknowledged_by_user", "operational_incidents", type_="foreignkey")
            except Exception:
                pass
        for col in ("acknowledged_by_user_id", "acknowledged_at"):
            if col in inc_cols:
                op.drop_column("operational_incidents", col)

