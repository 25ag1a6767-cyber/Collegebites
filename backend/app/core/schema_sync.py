"""
Idempotent runtime schema synchronization for serverless deployments.

Ensures databases deployed before running manual `alembic upgrade head`
(for example Neon/PostgreSQL behind Vercel FastAPI cold starts) automatically
receive missing tables, columns, indexes, and backfills once per cold start
without per-request overhead.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger("collegebites.schema_sync")

_REQUIRED_PRINT_JOB_COLS = (
    "canteen_id",
    "payment_id",
    "printer_device_id",
    "idempotency_key",
    "max_retries",
    "payload_checksum",
    "total_bytes",
    "total_segments",
    "last_printed_byte_offset",
    "last_printed_segment_index",
    "resume_mode",
    "paused_reason",
    "paused_at",
    "started_at",
    "completed_at",
    "next_retry_at",
    "claimed_by_agent",
)


def _schema_needs_sync(insp) -> bool:
    # Skip empty/uninitialized databases (those belong to `alembic upgrade head` or `Base.metadata.create_all`)
    if not insp.has_table("receipts") or not insp.has_table("receipt_print_jobs"):
        return False
    if not insp.has_table("printer_devices"):
        return True
    receipt_cols = {c["name"] for c in insp.get_columns("receipts")}
    if "user_id" not in receipt_cols:
        return True
    job_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
    return any(col not in job_cols for col in _REQUIRED_PRINT_JOB_COLS)


def _try_alembic_upgrade(target_engine: Engine) -> bool:
    backend_root = Path(__file__).resolve().parents[2]
    ini_path = backend_root / "alembic.ini"
    migrations_dir = backend_root / "migrations"
    if not ini_path.exists() or not migrations_dir.exists():
        return False
    try:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(ini_path))
        cfg.set_main_option("script_location", str(migrations_dir))
        cfg.set_main_option("sqlalchemy.url", target_engine.url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")
        return True
    except Exception as exc:
        logger.warning("Alembic auto-upgrade fell back to idempotent DDL check: %s", exc)
        return False


def _ensure_indexes(conn: Connection, statements: Iterable[str]) -> None:
    for sql in statements:
        conn.execute(text(sql))


def _apply_idempotent_ddl(target_engine: Engine) -> None:
    from app.models.payment import PrinterDevice

    dialect = target_engine.dialect.name
    uuid_type = "UUID" if dialect == "postgresql" else "CHAR(32)"
    ts_type = "TIMESTAMPTZ" if dialect == "postgresql" else "DATETIME"

    PrinterDevice.__table__.create(bind=target_engine, checkfirst=True)

    with target_engine.begin() as conn:
        if dialect == "postgresql":
            # Transaction-scoped lock safe with PgBouncer transaction pooling
            conn.execute(text("SELECT pg_advisory_xact_lock(78451239)"))

        insp = inspect(conn)

        # 1. Sync receipt_print_jobs columns (migration c3d4e5f6a7b8)
        job_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
        job_col_defs: list[tuple[str, str]] = [
            ("canteen_id", f"{uuid_type} REFERENCES canteens(id) ON DELETE CASCADE"),
            ("payment_id", f"{uuid_type} REFERENCES payments(id) ON DELETE SET NULL"),
            ("printer_device_id", f"{uuid_type} REFERENCES printer_devices(id) ON DELETE SET NULL"),
            ("idempotency_key", "VARCHAR(120)"),
            ("max_retries", "INTEGER NOT NULL DEFAULT 10"),
            ("payload_checksum", "VARCHAR(64)"),
            ("total_bytes", "INTEGER NOT NULL DEFAULT 0"),
            ("total_segments", "INTEGER NOT NULL DEFAULT 0"),
            ("last_printed_byte_offset", "INTEGER NOT NULL DEFAULT 0"),
            ("last_printed_segment_index", "INTEGER NOT NULL DEFAULT 0"),
            ("resume_mode", "VARCHAR(32) NOT NULL DEFAULT 'exact_offset'"),
            ("paused_reason", "VARCHAR(255)"),
            ("paused_at", ts_type),
            ("started_at", ts_type),
            ("completed_at", ts_type),
            ("next_retry_at", ts_type),
            ("claimed_by_agent", "VARCHAR(120)"),
        ]
        for col_name, col_def in job_col_defs:
            if col_name not in job_cols:
                if dialect == "postgresql":
                    conn.execute(text(f"ALTER TABLE receipt_print_jobs ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                else:
                    conn.execute(text(f"ALTER TABLE receipt_print_jobs ADD COLUMN {col_name} {col_def}"))

        _ensure_indexes(
            conn,
            [
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_canteen_id ON receipt_print_jobs (canteen_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_payment_id ON receipt_print_jobs (payment_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_printer_device_id ON receipt_print_jobs (printer_device_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_receipt_print_jobs_idempotency_key ON receipt_print_jobs (idempotency_key)",
                "CREATE INDEX IF NOT EXISTS ix_print_jobs_status_created ON receipt_print_jobs (status, created_at)",
                "CREATE INDEX IF NOT EXISTS ix_print_jobs_canteen_status_created ON receipt_print_jobs (canteen_id, status, created_at)",
            ],
        )

        # 2. Sync receipts.user_id + backfill (migration 1f9a2b3c4d5e)
        receipt_cols = {c["name"] for c in insp.get_columns("receipts")}
        if "user_id" not in receipt_cols:
            if dialect == "postgresql":
                conn.execute(
                    text("ALTER TABLE receipts ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE SET NULL")
                )
            else:
                conn.execute(
                    text("ALTER TABLE receipts ADD COLUMN user_id CHAR(32) REFERENCES users(id) ON DELETE SET NULL")
                )

        _ensure_indexes(
            conn,
            [
                "CREATE INDEX IF NOT EXISTS ix_receipts_user_id ON receipts (user_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipts_user_created ON receipts (user_id, created_at)",
            ],
        )
        conn.execute(
            text(
                """
                UPDATE receipts
                SET user_id = (
                    SELECT orders.customer_id
                    FROM orders
                    WHERE orders.id = receipts.order_id
                )
                WHERE user_id IS NULL
                """
            )
        )


def ensure_production_schema(target_engine: Engine) -> bool:
    """
    Verify and synchronize missing migration tables/columns once per process.
    Returns True if schema updates were applied, False if already up to date.
    """
    insp = inspect(target_engine)
    if not _schema_needs_sync(insp):
        return False

    has_alembic = insp.has_table("alembic_version")
    if has_alembic and not os.environ.get("PYTEST_CURRENT_TEST"):
        _try_alembic_upgrade(target_engine)
        insp_after = inspect(target_engine)
        if not _schema_needs_sync(insp_after):
            logger.info("Database schema synchronized via Alembic upgrade head.")
            return True

    _apply_idempotent_ddl(target_engine)
    logger.info("Database schema synchronized via idempotent DDL guard.")
    return True
