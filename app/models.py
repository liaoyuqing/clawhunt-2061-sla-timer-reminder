"""SLA 四张表：sla_item / sla_rule / sla_notification / sla_scan_run。

统一约定（与平台技术约定一致）：id 为 UUID 主键、业务表带 org_id / site_id、
created_at / created_by / updated_at / deleted_at 四件套、软删除只置 deleted_at。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .constants import (
    ENTITY_TYPES,
    LEVELS,
    NOTIFICATION_KINDS,
    RECIPIENT_ROLES,
    RULE_SCOPES,
    STAGES,
    STATUSES,
)


def _in_clause(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    """声明式基类。"""


class TimestampMixin:
    """业务表统一的时间戳与软删除列。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SlaItem(Base, TimestampMixin):
    """一个实体在一个阶段上的 SLA 计时项。"""

    __tablename__ = "sla_item"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "site_id", "entity_type", "entity_id", "stage",
            name="uq_sla_item_entity_stage",
        ),
        CheckConstraint(_in_clause("entity_type", ENTITY_TYPES), name="ck_sla_item_entity_type"),
        CheckConstraint(_in_clause("stage", STAGES), name="ck_sla_item_stage"),
        CheckConstraint(_in_clause("status", STATUSES), name="ck_sla_item_status"),
        CheckConstraint(_in_clause("level", LEVELS), name="ck_sla_item_level"),
        Index("ix_sla_item_status_due", "status", "due_at"),
        Index("ix_sla_item_site_stage", "org_id", "site_id", "stage"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="on_time")
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False, server_default="default")


class SlaRule(Base, TimestampMixin):
    """时限参数。scope=default 为全局默认，scope=site 为会所级覆盖。"""

    __tablename__ = "sla_rule"
    __table_args__ = (
        CheckConstraint(_in_clause("stage", STAGES), name="ck_sla_rule_stage"),
        CheckConstraint(_in_clause("scope", RULE_SCOPES), name="ck_sla_rule_scope"),
        CheckConstraint(
            "(limit_workdays IS NULL) <> (limit_calendar_days IS NULL)",
            name="ck_sla_rule_single_limit",
        ),
        CheckConstraint(
            "(scope = 'default' AND site_id IS NULL) OR (scope = 'site' AND site_id IS NOT NULL)",
            name="ck_sla_rule_scope_site",
        ),
        CheckConstraint("limit_workdays IS NULL OR limit_workdays > 0", name="ck_sla_rule_workdays_pos"),
        CheckConstraint(
            "limit_calendar_days IS NULL OR limit_calendar_days > 0",
            name="ck_sla_rule_calendar_pos",
        ),
        # 同一会所同一阶段只能有一条覆盖规则；default 规则每阶段只有一条（site_id 为空，
        # 普通唯一约束对 NULL 不去重，所以用部分唯一索引）。
        Index(
            "uq_sla_rule_site_stage",
            "org_id", "site_id", "stage",
            unique=True,
            postgresql_where=text("scope = 'site' AND deleted_at IS NULL"),
        ),
        Index(
            "uq_sla_rule_default_stage",
            "org_id", "stage",
            unique=True,
            postgresql_where=text("scope = 'default' AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    limit_workdays: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limit_calendar_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False, server_default="default")


class SlaNotification(Base):
    """已发出的提醒。唯一约束 (sla_item_id, kind, recipient_id) 是「同一事项不重复发送」
    的库层保证：重复投递走 ON CONFLICT DO NOTHING，插入行数为 0 即视为已发过。"""

    __tablename__ = "sla_notification"
    __table_args__ = (
        UniqueConstraint(
            "sla_item_id", "kind", "recipient_id",
            name="uq_sla_notification_once",
        ),
        CheckConstraint(_in_clause("kind", NOTIFICATION_KINDS), name="ck_sla_notification_kind"),
        CheckConstraint(
            _in_clause("recipient_role", RECIPIENT_ROLES), name="ck_sla_notification_role"
        ),
        Index("ix_sla_notification_item", "sla_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    sla_item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sla_item.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient_role: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class SlaScanRun(Base):
    """一次扫描的台账，便于核对「扫了多少、提醒了几条、升级了几条」。"""

    __tablename__ = "sla_scan_run"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scanned_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    notified_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    escalated_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
