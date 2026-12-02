"""测试用的小工具：固定时区、固定租户、固定时刻。"""
from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from app.constants import STAGE_ENTITY_TYPES
from app.models import SlaRule
from app.sla import create_sla_item

TZ = ZoneInfo("Asia/Shanghai")

# 固定租户与会所，便于在日志里一眼认出是哪条数据。
ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
ORG_OTHER = uuid.UUID("11111111-1111-4111-8111-222222222222")
SITE_A = uuid.UUID("22222222-2222-4222-8222-222222222222")
SITE_B = uuid.UUID("33333333-3333-4333-8333-333333333333")


def dt(text_value: str) -> datetime:
    """把 '2026-12-02 09:00' 解析成带 +08:00 的时刻。"""
    return datetime.fromisoformat(text_value).replace(tzinfo=TZ)


def make_item(
    session,
    *,
    stage: str,
    started_at: datetime,
    entity_id: uuid.UUID | None = None,
    site_id: uuid.UUID = SITE_A,
    org_id: uuid.UUID = ORG,
    entity_type: str | None = None,
):
    """按阶段建一条计时项；实体类型默认按阶段取。"""
    return create_sla_item(
        session,
        org_id=org_id,
        site_id=site_id,
        entity_type=entity_type or STAGE_ENTITY_TYPES[stage],
        entity_id=entity_id or uuid.uuid4(),
        stage=stage,
        started_at=started_at,
    )


def make_rule(
    session,
    *,
    stage: str,
    scope: str = "default",
    site_id=None,
    workdays: int | None = None,
    calendar_days: int | None = None,
    org_id: uuid.UUID = ORG,
    created_at: datetime | None = None,
):
    """直接写一条时限规则，跳过接口层，用于 AC4 的会所覆盖场景。"""
    kwargs = {}
    if created_at is not None:
        kwargs["created_at"] = created_at
    rule = SlaRule(
        org_id=org_id,
        site_id=site_id,
        stage=stage,
        scope=scope,
        limit_workdays=workdays,
        limit_calendar_days=calendar_days,
        **kwargs,
    )
    session.add(rule)
    session.flush()
    return rule
