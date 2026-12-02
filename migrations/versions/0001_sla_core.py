"""initial SLA tables

Revision ID: 0001_sla_core
Revises:
Create Date: 2026-12-02
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_sla_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sla_item",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'on_time'")),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("level", sa.String(length=16), nullable=False, server_default=sa.text("'default'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("entity_type IN ('demand_item', 'match_batch', 'opportunity', 'meeting', 'deal')", name="ck_sla_item_entity_type"),
        sa.CheckConstraint("stage IN ('demand_review', 'ai_match_review', 'staff_followup', 'offline_meeting', 'deal_record')", name="ck_sla_item_stage"),
        sa.CheckConstraint("status IN ('on_time', 'due_soon', 'overdue')", name="ck_sla_item_status"),
        sa.CheckConstraint("level IN ('default', 'site_override')", name="ck_sla_item_level"),
        # 一个实体在一个阶段只能有一条计时项，重复建会被这条唯一约束拦下。
        sa.UniqueConstraint(
            "org_id", "site_id", "entity_type", "entity_id", "stage",
            name="uq_sla_item_entity_stage",
        ),
    )
    op.create_index("ix_sla_item_status_due", "sla_item", ["status", "due_at"])
    op.create_index("ix_sla_item_site_stage", "sla_item", ["org_id", "site_id", "stage"])

    op.create_table(
        "sla_rule",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("limit_workdays", sa.Integer(), nullable=True),
        sa.Column("limit_calendar_days", sa.Integer(), nullable=True),
        sa.Column("scope", sa.String(length=16), nullable=False, server_default=sa.text("'default'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("stage IN ('demand_review', 'ai_match_review', 'staff_followup', 'offline_meeting', 'deal_record')", name="ck_sla_rule_stage"),
        sa.CheckConstraint("scope IN ('default', 'site')", name="ck_sla_rule_scope"),
        sa.CheckConstraint(
            "(limit_workdays IS NULL) <> (limit_calendar_days IS NULL)",
            name="ck_sla_rule_single_limit",
        ),
        sa.CheckConstraint(
            "(scope = 'default' AND site_id IS NULL) OR (scope = 'site' AND site_id IS NOT NULL)",
            name="ck_sla_rule_scope_site",
        ),
        sa.CheckConstraint("limit_workdays IS NULL OR limit_workdays > 0", name="ck_sla_rule_workdays_pos"),
        sa.CheckConstraint(
            "limit_calendar_days IS NULL OR limit_calendar_days > 0",
            name="ck_sla_rule_calendar_pos",
        ),
    )
    op.create_index(
        "uq_sla_rule_site_stage",
        "sla_rule",
        ["org_id", "site_id", "stage"],
        unique=True,
        postgresql_where=sa.text("scope = 'site' AND deleted_at IS NULL"),
    )
    op.create_index(
        "uq_sla_rule_default_stage",
        "sla_rule",
        ["org_id", "stage"],
        unique=True,
        postgresql_where=sa.text("scope = 'default' AND deleted_at IS NULL"),
    )

    op.create_table(
        "sla_notification",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "sla_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sla_item.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("recipient_role", sa.String(length=16), nullable=False),
        sa.Column("recipient_id", sa.String(length=64), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("payload", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint("kind IN ('due_soon', 'overdue', 'escalate')", name="ck_sla_notification_kind"),
        sa.CheckConstraint("recipient_role IN ('owner', 'site_manager')", name="ck_sla_notification_role"),
        # 「同一事项不重复发送」的库层保证：同一计时项 + 同一提醒种类 + 同一收件人只允许一条。
        sa.UniqueConstraint(
            "sla_item_id", "kind", "recipient_id",
            name="uq_sla_notification_once",
        ),
    )
    op.create_index("ix_sla_notification_item", "sla_notification", ["sla_item_id"])

    op.create_table(
        "sla_scan_run",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scanned_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("notified_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("escalated_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    op.drop_table("sla_scan_run")
    op.drop_index("ix_sla_notification_item", table_name="sla_notification")
    op.drop_table("sla_notification")
    op.drop_index("uq_sla_rule_default_stage", table_name="sla_rule")
    op.drop_index("uq_sla_rule_site_stage", table_name="sla_rule")
    op.drop_table("sla_rule")
    op.drop_index("ix_sla_item_site_stage", table_name="sla_item")
    op.drop_index("ix_sla_item_status_due", table_name="sla_item")
    op.drop_table("sla_item")
