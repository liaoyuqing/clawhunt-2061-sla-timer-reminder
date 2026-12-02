"""AC1：冻结时间测试——五个阶段的截止时间计算全部正确。

全部用例注入固定的 now（2026-12-02 09:00 周三），不 sleep、不读系统时钟。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.constants import (
    ENTITY_TYPE_DEMAND_ITEM,
    ENTITY_TYPE_MEETING,
    STAGE_AI_MATCH_REVIEW,
    STAGE_DEAL_RECORD,
    STAGE_DEMAND_REVIEW,
    STAGE_OFFLINE_MEETING,
    STAGE_STAFF_FOLLOWUP,
    STATUS_DUE_SOON,
    STATUS_ON_TIME,
    STATUS_OVERDUE,
)
from app.sla import SlaError, classify_status, create_sla_item
from app.stages import StageInputError, started_at_for
from tests.support import SITE_A, dt, make_item

FROZEN_NOW = dt("2026-12-02 09:00")


def test_demand_review_due_is_one_workday_later(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=FROZEN_NOW)
    assert item.due_at == dt("2026-12-03 09:00")


def test_ai_match_review_due_is_two_workdays_later(session) -> None:
    item = make_item(session, stage=STAGE_AI_MATCH_REVIEW, started_at=FROZEN_NOW)
    assert item.due_at == dt("2026-12-04 09:00")


def test_staff_followup_due_is_three_workdays_later(session) -> None:
    item = make_item(session, stage=STAGE_STAFF_FOLLOWUP, started_at=FROZEN_NOW)
    assert item.due_at == dt("2026-12-07 09:00")


def test_offline_meeting_due_is_one_workday_after_the_meeting(session) -> None:
    item = make_item(session, stage=STAGE_OFFLINE_MEETING, started_at=dt("2026-12-03 09:00"))
    assert item.due_at == dt("2026-12-04 09:00")


def test_deal_record_due_is_thirty_calendar_days_later(session) -> None:
    """第五阶段是 30 个自然日，不是 30 个工作日。"""
    item = make_item(session, stage=STAGE_DEAL_RECORD, started_at=dt("2026-12-03 09:00"))
    assert item.due_at == dt("2027-01-02 09:00")


def test_friday_submission_rolls_over_to_monday(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-04 09:00"))
    assert item.due_at == dt("2026-12-07 09:00")


def test_ai_match_review_keeps_the_completion_wall_clock(session) -> None:
    """批次 15:30 完成，两个工作日后仍是 15:30。"""
    item = make_item(session, stage=STAGE_AI_MATCH_REVIEW, started_at=dt("2026-12-02 15:30"))
    assert item.due_at == dt("2026-12-04 15:30")


def test_all_five_stages_start_at_default_level(session) -> None:
    starts = {
        STAGE_DEMAND_REVIEW: dt("2026-12-02 09:00"),
        STAGE_AI_MATCH_REVIEW: dt("2026-12-02 09:00"),
        STAGE_STAFF_FOLLOWUP: dt("2026-12-02 09:00"),
        STAGE_OFFLINE_MEETING: dt("2026-12-03 09:00"),
        STAGE_DEAL_RECORD: dt("2026-12-03 09:00"),
    }
    for stage, started in starts.items():
        item = make_item(session, stage=stage, started_at=started)
        assert item.level == "default", stage
        assert item.status == STATUS_ON_TIME, stage


def test_new_item_is_on_time(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=FROZEN_NOW)
    assert item.status == STATUS_ON_TIME
    assert item.notified_at is None
    assert item.escalated_at is None


def test_demand_review_rejects_a_meeting_entity(session) -> None:
    with pytest.raises(SlaError):
        create_sla_item(
            session,
            org_id=uuid.uuid4(),
            site_id=SITE_A,
            entity_type=ENTITY_TYPE_MEETING,
            entity_id=uuid.uuid4(),
            stage=STAGE_DEMAND_REVIEW,
            started_at=FROZEN_NOW,
        )


def test_unknown_stage_is_rejected(session) -> None:
    with pytest.raises(SlaError):
        create_sla_item(
            session,
            org_id=uuid.uuid4(),
            site_id=SITE_A,
            entity_type=ENTITY_TYPE_DEMAND_ITEM,
            entity_id=uuid.uuid4(),
            stage="not_a_stage",
            started_at=FROZEN_NOW,
        )


def test_duplicate_item_for_same_entity_and_stage_is_rejected(session) -> None:
    entity_id = uuid.uuid4()
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=FROZEN_NOW, entity_id=entity_id)
    with pytest.raises(IntegrityError):
        make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=FROZEN_NOW, entity_id=entity_id)
    session.rollback()


def test_offline_meeting_is_not_overdue_before_nine_on_the_due_day(session) -> None:
    """边界：2026-12-04 09:00 之前不算超时。"""
    item = make_item(session, stage=STAGE_OFFLINE_MEETING, started_at=dt("2026-12-03 09:00"))
    assert classify_status(due_at=item.due_at, now=dt("2026-12-04 08:59"), tz=dt("2026-12-04 08:59").tzinfo) != STATUS_OVERDUE
    assert classify_status(due_at=item.due_at, now=dt("2026-12-04 09:00"), tz=dt("2026-12-04 09:00").tzinfo) == STATUS_DUE_SOON


def test_offline_meeting_is_overdue_right_after_nine(session) -> None:
    item = make_item(session, stage=STAGE_OFFLINE_MEETING, started_at=dt("2026-12-03 09:00"))
    assert classify_status(due_at=item.due_at, now=dt("2026-12-04 09:01"), tz=dt("2026-12-04 09:01").tzinfo) == STATUS_OVERDUE


def test_deal_record_moves_from_due_soon_to_overdue(session) -> None:
    item = make_item(session, stage=STAGE_DEAL_RECORD, started_at=dt("2026-12-03 09:00"))
    tzinfo = dt("2027-01-02 09:00").tzinfo
    assert classify_status(due_at=item.due_at, now=dt("2027-01-02 08:00"), tz=tzinfo) == STATUS_DUE_SOON
    assert classify_status(due_at=item.due_at, now=dt("2027-01-02 10:00"), tz=tzinfo) == STATUS_OVERDUE


def test_meeting_start_is_normalised_to_nine() -> None:
    """约见时刻 14:30 归一化到当天 09:00，30 个自然日的到期时刻才稳定。"""
    payload = {"meeting_date": dt("2026-12-03 14:30")}
    assert started_at_for(STAGE_OFFLINE_MEETING, payload) == dt("2026-12-03 09:00")
    assert started_at_for(STAGE_DEAL_RECORD, payload) == dt("2026-12-03 09:00")


def test_stage_input_requires_the_source_field() -> None:
    with pytest.raises(StageInputError):
        started_at_for(STAGE_DEMAND_REVIEW, {})
