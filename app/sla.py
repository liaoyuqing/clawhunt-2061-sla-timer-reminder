"""五阶段 SLA 的截止时间计算、状态推进与扫描任务。

对外只有四个入口：
- resolve_limit / compute_due_at：算截止时间（AC1 的被测对象）
- create_sla_item：建计时项
- classify_status：把「现在」映射到 on_time / due_soon / overdue
- scan_once：一轮扫描，负责提醒与升级（AC2 / AC3 的被测对象）

所有时间计算都先把入参换算到业务时区，再按墙上时间做工作日运算，
避免 timestamptz 被驱动按 UTC 返回后把 09:00 当成 01:00。

截止时间的实际计算交给 S3-SOP 的 compute_due 对接点（app/integrations/sop.py）：
`compute_due_at` 只校验阶段，然后把参数转给 `ComputeDuePort`，默认实现是本地桩
`StubSopComputeDue`。S3-SOP 落地后换 port 实现即可，建项与扫描代码不用改。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, tzinfo

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .calendar_workday import add_workdays, subtract_working_hours
from .integrations.sop import DEFAULT_COMPUTE_DUE, ComputeDuePort
from .constants import (
    BUILTIN_DEFAULT_LIMITS,
    DUE_SOON_WORKING_HOURS,
    ESCALATION_WORKDAYS,
    KIND_DUE_SOON,
    KIND_ESCALATE,
    KIND_OVERDUE,
    LEVEL_DEFAULT,
    LEVEL_SITE_OVERRIDE,
    Limit,
    ROLE_OWNER,
    ROLE_SITE_MANAGER,
    SCOPE_DEFAULT,
    SCOPE_SITE,
    STAGE_ENTITY_TYPES,
    STAGE_LABELS,
    STAGES,
    STATUS_DUE_SOON,
    STATUS_ON_TIME,
    STATUS_OVERDUE,
)
from .models import SlaItem, SlaRule, SlaScanRun
from .notifications import (
    DbNotificationPort,
    NotificationPort,
    RecipientDirectory,
    StubRecipientDirectory,
)

# 扫描周期。调度器本体不在本仓库（README 给 cron / 常驻挂法），
# 这里只作为配置校验与文档用的常量。
SCAN_INTERVAL_MINUTES = 30


class SlaError(ValueError):
    """阶段未知、实体类型与阶段不匹配、时限非法。"""


@dataclass(frozen=True)
class ResolvedLimit:
    """解析出的时限，以及它来自默认规则还是会所覆盖。"""

    limit: Limit
    level: str


@dataclass(frozen=True)
class ScanResult:
    """一轮扫描的结果，字段与 sla_scan_run 一一对应。"""

    run_id: uuid.UUID
    scanned_count: int
    notified_count: int
    escalated_count: int
    due_soon_count: int
    overdue_count: int


def localize(moment: datetime, tz: tzinfo | None) -> datetime:
    """换算到业务时区；tz 为空时按入参自带时区处理。"""
    return moment if tz is None else moment.astimezone(tz)


def resolve_limit(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    stage: str,
) -> ResolvedLimit:
    """取某会所某阶段的时限：会所覆盖优先，其次默认规则，最后内置默认。

    同一阶段可能同时存在 default 与 site 两条规则：先按 scope 倒序（'site' > 'default'）
    取覆盖，再按 created_at 倒序取最近生效的一条。
    """
    if stage not in STAGES:
        raise SlaError(f"未知阶段 {stage}")
    statement = (
        select(SlaRule)
        .where(SlaRule.org_id == org_id, SlaRule.stage == stage, SlaRule.deleted_at.is_(None))
        .where(
            or_(
                and_(SlaRule.scope == SCOPE_SITE, SlaRule.site_id == site_id),
                SlaRule.scope == SCOPE_DEFAULT,
            )
        )
        .order_by(SlaRule.scope.desc(), SlaRule.created_at.desc(), SlaRule.id.desc())
        .limit(1)
    )
    rule = session.scalars(statement).first()
    if rule is None:
        return ResolvedLimit(limit=BUILTIN_DEFAULT_LIMITS[stage], level=LEVEL_DEFAULT)
    level = LEVEL_SITE_OVERRIDE if rule.scope == SCOPE_SITE else LEVEL_DEFAULT
    return ResolvedLimit(
        limit=Limit(workdays=rule.limit_workdays, calendar_days=rule.limit_calendar_days),
        level=level,
    )


def compute_due_at(
    *,
    stage: str,
    started_at: datetime,
    limit: Limit,
    port: ComputeDuePort | None = None,
) -> datetime:
    """由计时起点与时限算出截止时间，实际计算走 S3-SOP 的 compute_due 对接点。

    这里的职责只剩「校验阶段」和「选 port」：默认注入 `StubSopComputeDue`，
    测试可以传入任何实现 ComputeDuePort 的假 port，断言调用确实经过协议。
    工作日类时限由 port 走 add_workdays（保留时分秒、周末顺延），自然日类走
    add_calendar_days——第五阶段「成交记录」是 30 个自然日，走第二个分支。
    """
    if stage not in STAGES:
        raise SlaError(f"未知阶段 {stage}")
    resolver: ComputeDuePort = port or DEFAULT_COMPUTE_DUE
    return resolver.compute_due(stage=stage, started_at=started_at, limit=limit)


def create_sla_item(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    stage: str,
    started_at: datetime,
    actor: str | None = None,
    port: ComputeDuePort | None = None,
    now: datetime | None = None,
) -> SlaItem:
    """建一条计时项；同一实体同一阶段重复创建会被唯一约束拦下。

    `port` 透传给 compute_due_at，测试可以塞假 port 断言对接点被调用；
    `now` 用来在建项时算一次状态（新项一律 on_time，但仍按传入时刻算，避免读系统时钟）。
    """
    expected_entity = STAGE_ENTITY_TYPES.get(stage)
    if expected_entity is None:
        raise SlaError(f"未知阶段 {stage}")
    if entity_type != expected_entity:
        raise SlaError(f"阶段 {stage} 只接受实体类型 {expected_entity}，收到 {entity_type}")

    resolved = resolve_limit(session, org_id=org_id, site_id=site_id, stage=stage)
    due_at = compute_due_at(stage=stage, started_at=started_at, limit=resolved.limit, port=port)
    created_status = classify_status(due_at=due_at, now=now if now is not None else started_at)
    item = SlaItem(
        org_id=org_id,
        site_id=site_id,
        entity_type=entity_type,
        entity_id=entity_id,
        stage=stage,
        started_at=started_at,
        due_at=due_at,
        status=created_status,
        level=resolved.level,
        created_by=actor,
    )
    session.add(item)
    session.flush()
    return item


def reminder_threshold(due_at: datetime, tz: tzinfo | None = None) -> datetime:
    """截止前 4 个工作小时的提醒起点。"""
    return subtract_working_hours(localize(due_at, tz), DUE_SOON_WORKING_HOURS)


def escalation_threshold(due_at: datetime, tz: tzinfo | None = None) -> datetime:
    """超时满 1 个工作日的升级起点。注意是工作日，不是自然日。"""
    return add_workdays(localize(due_at, tz), ESCALATION_WORKDAYS)


def classify_status(*, due_at: datetime, now: datetime, tz: tzinfo | None = None) -> str:
    """把「现在」映射成三档状态。"""
    local_due = localize(due_at, tz)
    local_now = localize(now, tz)
    if local_now < subtract_working_hours(local_due, DUE_SOON_WORKING_HOURS):
        return STATUS_ON_TIME
    if local_now <= local_due:
        return STATUS_DUE_SOON
    return STATUS_OVERDUE


def _notification_payload(item: SlaItem, tz: tzinfo | None) -> dict:
    """提醒内容。落到 sla_notification.payload，供下游通道渲染。"""
    return {
        "stage": item.stage,
        "stage_label": STAGE_LABELS.get(item.stage, item.stage),
        "entity_type": item.entity_type,
        "entity_id": str(item.entity_id),
        "due_at": localize(item.due_at, tz).isoformat(),
        "status": item.status,
        "level": item.level,
    }


def scan_once(
    session: Session,
    *,
    now: datetime,
    tz: tzinfo | None = None,
    port: NotificationPort | None = None,
    directory: RecipientDirectory | None = None,
    org_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> ScanResult:
    """扫一轮：推进状态、截止前 4 个工作小时提醒负责人、超时提醒负责人、
    超时满 1 个工作日升级会所主管。同一事项不会重复发送。"""
    notifier: NotificationPort = port or DbNotificationPort(session)
    people: RecipientDirectory = directory or StubRecipientDirectory()

    run = SlaScanRun(org_id=org_id, site_id=site_id, started_at=now)
    session.add(run)
    session.flush()

    statement = select(SlaItem).where(SlaItem.deleted_at.is_(None))
    if org_id is not None:
        statement = statement.where(SlaItem.org_id == org_id)
    if site_id is not None:
        statement = statement.where(SlaItem.site_id == site_id)
    items = session.scalars(statement.order_by(SlaItem.due_at, SlaItem.id)).all()

    scanned = len(items)
    notified = 0
    escalated = 0
    due_soon_count = 0
    overdue_count = 0

    for item in items:
        status = classify_status(due_at=item.due_at, now=now, tz=tz)
        if item.status != status:
            item.status = status

        if status == STATUS_ON_TIME:
            continue

        payload = _notification_payload(item, tz)

        # 分支一：进入截止前最后 4 个工作小时 → 提醒负责人
        if status == STATUS_DUE_SOON:
            due_soon_count += 1
            sent = notifier.send(
                item=item,
                kind=KIND_DUE_SOON,
                recipient_role=ROLE_OWNER,
                recipient_id=people.owner_id(item),
                payload=payload,
                now=now,
            )
            if sent:
                notified += 1
                item.notified_at = now
            continue

        # 分支二：已超时 → 提醒负责人
        overdue_count += 1
        sent = notifier.send(
            item=item,
            kind=KIND_OVERDUE,
            recipient_role=ROLE_OWNER,
            recipient_id=people.owner_id(item),
            payload=payload,
            now=now,
        )
        if sent:
            notified += 1
            item.notified_at = now

        # 分支三：超时满 1 个工作日 → 升级所属会所主管（只发一次）
        if localize(now, tz) >= escalation_threshold(item.due_at, tz):
            sent = notifier.send(
                item=item,
                kind=KIND_ESCALATE,
                recipient_role=ROLE_SITE_MANAGER,
                recipient_id=people.site_manager_id(item),
                payload=payload,
                now=now,
            )
            if sent:
                escalated += 1
                item.escalated_at = now

    run.finished_at = now
    run.scanned_count = scanned
    run.notified_count = notified
    run.escalated_count = escalated
    session.flush()

    return ScanResult(
        run_id=run.id,
        scanned_count=scanned,
        notified_count=notified,
        escalated_count=escalated,
        due_soon_count=due_soon_count,
        overdue_count=overdue_count,
    )


def close_item(session: Session, item: SlaItem, *, closed_at: datetime | None = None) -> None:
    """阶段完成：软删除计时项，后续扫描不再看它。

    沿用统一软删除约定，不额外加 completed_at 字段，保持表结构与交底一致。
    """
    item.deleted_at = closed_at if closed_at is not None else datetime.now(tz=item.started_at.tzinfo)
    session.flush()
