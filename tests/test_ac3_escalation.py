"""AC3：超时满 1 个工作日后升级会所主管，且只升级一次。

升级的判定是「超时时长 >= 1 个工作日」，不是「>= 1 个自然日」；跨周末的用例专门盯这一点。
"""
from __future__ import annotations

from sqlalchemy import select

from app.constants import (
    KIND_DUE_SOON,
    KIND_ESCALATE,
    KIND_OVERDUE,
    ROLE_SITE_MANAGER,
    STAGE_DEMAND_REVIEW,
)
from app.models import SlaNotification
from app.notifications import StubRecipientDirectory
from app.sla import escalation_threshold, scan_once
from tests.support import ORG, TZ, dt, make_item

START = dt("2026-12-02 09:00")
DUE = dt("2026-12-03 09:00")


def rows_for(session, item_id, kind=None):
    statement = select(SlaNotification).where(SlaNotification.sla_item_id == item_id)
    if kind is not None:
        statement = statement.where(SlaNotification.kind == kind)
    return session.scalars(statement).all()


def test_no_escalation_on_the_due_day(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-03 17:00"), tz=TZ, org_id=ORG)
    assert rows_for(session, item.id, KIND_ESCALATE) == []
    assert item.escalated_at is None


def test_escalation_at_exactly_one_workday(session) -> None:
    """超时满 1 个工作日的瞬间（次日 09:00）就要升级。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    result = scan_once(session, now=dt("2026-12-04 09:00"), tz=TZ, org_id=ORG)
    assert result.escalated_count == 1
    assert len(rows_for(session, item.id, KIND_ESCALATE)) == 1


def test_escalation_happens_after_two_workdays(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-07 09:00"), tz=TZ, org_id=ORG)
    assert len(rows_for(session, item.id, KIND_ESCALATE)) == 1


def test_escalation_goes_to_the_site_manager(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-04 09:00"), tz=TZ, org_id=ORG)
    escalate = rows_for(session, item.id, KIND_ESCALATE)
    assert len(escalate) == 1
    assert escalate[0].recipient_role == ROLE_SITE_MANAGER
    assert escalate[0].recipient_id == StubRecipientDirectory().site_manager_id(item)


def test_escalation_payload_carries_the_stage(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-04 09:00"), tz=TZ, org_id=ORG)
    payload = rows_for(session, item.id, KIND_ESCALATE)[0].payload
    assert payload["stage"] == STAGE_DEMAND_REVIEW
    assert payload["due_at"] == DUE.isoformat()


def test_escalated_at_is_stamped(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-04 09:00"), tz=TZ, org_id=ORG)
    assert item.escalated_at == dt("2026-12-04 09:00")


def test_escalation_is_sent_only_once(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    for moment in ("2026-12-04 09:00", "2026-12-04 09:30", "2026-12-04 10:00"):
        scan_once(session, now=dt(moment), tz=TZ, org_id=ORG)
    assert len(rows_for(session, item.id, KIND_ESCALATE)) == 1


def test_on_time_item_is_never_escalated(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-01 10:00"), tz=TZ, org_id=ORG)
    assert rows_for(session, item.id) == []
    assert item.status == "on_time"


def test_escalation_threshold_skips_the_weekend(session) -> None:
    """周五 09:00 到期 → 升级点在周一 09:00；周六只是超时，还没满 1 个工作日。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-03 09:00"))
    assert item.due_at == dt("2026-12-04 09:00")
    assert escalation_threshold(item.due_at, TZ) == dt("2026-12-07 09:00")

    scan_once(session, now=dt("2026-12-05 10:00"), tz=TZ, org_id=ORG)
    assert rows_for(session, item.id, KIND_OVERDUE) != []
    assert rows_for(session, item.id, KIND_ESCALATE) == []

    scan_once(session, now=dt("2026-12-07 09:00"), tz=TZ, org_id=ORG)
    assert len(rows_for(session, item.id, KIND_ESCALATE)) == 1


def test_overdue_reminder_precedes_the_escalation(session) -> None:
    """同一次扫描里，超时提醒发负责人、升级发主管，两条都在。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    result = scan_once(session, now=dt("2026-12-04 10:00"), tz=TZ, org_id=ORG)
    kinds = sorted(r.kind for r in rows_for(session, item.id))
    assert kinds == [KIND_ESCALATE, KIND_OVERDUE]
    assert result.notified_count == 1  # 超时提醒（负责人）
    assert result.escalated_count == 1  # 升级（会所主管），单独计数
