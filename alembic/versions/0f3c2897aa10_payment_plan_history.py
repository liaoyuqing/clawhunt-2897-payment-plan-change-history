"""payment plan change history tables

Revision ID: 0f3c2897aa10
Revises:
Create Date: 2026-12-04
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0f3c2897aa10"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_payment_plan",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("contract_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("installment_no", sa.BigInteger(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("amount_due_fen", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("amount_received_fen", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("invoice_status", sa.String(length=24), nullable=False, server_default="none"),
        sa.Column("invoice_no", sa.String(length=64), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("merged_into_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["merged_into_id"], ["crm_payment_plan.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_crm_payment_plan_org_id", "crm_payment_plan", ["org_id"])
    op.create_index("ix_crm_payment_plan_site_id", "crm_payment_plan", ["site_id"])
    op.create_index("ix_crm_payment_plan_contract_id", "crm_payment_plan", ["contract_id"])
    op.create_index("ix_crm_payment_plan_merged_into", "crm_payment_plan", ["merged_into_id"])
    op.create_index("ix_crm_payment_plan_contract_no", "crm_payment_plan", ["contract_id", "installment_no"])

    op.create_table(
        "crm_payment_receipt",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("receipt_no", sa.String(length=64), nullable=False),
        sa.Column("amount_fen", sa.BigInteger(), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False, server_default="bank_transfer"),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["plan_id"], ["crm_payment_plan.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_crm_payment_receipt_org_id", "crm_payment_receipt", ["org_id"])
    op.create_index("ix_crm_payment_receipt_plan", "crm_payment_receipt", ["plan_id"])
    op.create_index("ix_crm_payment_receipt_contract", "crm_payment_receipt", ["contract_id"])
    op.create_index("ix_crm_payment_receipt_no", "crm_payment_receipt", ["org_id", "receipt_no"], unique=True)

    op.create_table(
        "crm_change_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False, unique=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("actor_id", sa.String(length=64), nullable=False),
        sa.Column("actor_name", sa.String(length=128), nullable=True),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_crm_change_log_object", "crm_change_log", ["object_type", "object_id", "seq"])
    op.create_index("ix_crm_change_log_operation", "crm_change_log", ["operation_id"])
    op.create_index("ix_crm_change_log_org_reason", "crm_change_log", ["org_id", "reason"])
    op.create_index("ix_crm_change_log_object_type", "crm_change_log", ["object_type"])
    op.create_index("ix_crm_change_log_object_id", "crm_change_log", ["object_id"])


def downgrade() -> None:
    op.drop_table("crm_change_log")
    op.drop_table("crm_payment_receipt")
    op.drop_table("crm_payment_plan")
