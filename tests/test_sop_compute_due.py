"""S3-SOP compute_due 对接点：调用真的经过 ComputeDuePort，默认实现是本地桩。

需求要求「工作日计算复用 S3-SOP 的 compute_due」，S3-SOP 未落地前用协议 + 桩固定对接点。
这里用假 port 断言 compute_due_at 与 create_sla_item 都走协议，而不是绕过它自己算。
"""
from __future__ import annotations

from datetime import datetime

from app.calendar_workday import add_calendar_days, add_workdays
from app.constants import STAGE_DEAL_RECORD, STAGE_DEMAND_REVIEW, Limit
from app.integrations.sop import (
    DEFAULT_COMPUTE_DUE,
    ComputeDuePort,
    StubSopComputeDue,
)
from app.sla import compute_due_at, create_sla_item
from tests.support import ORG, SITE_A, dt, make_item

import uuid

FROZEN = dt("2026-12-02 09:00")
FIXED_DUE = dt("2030-01-01 09:00")


class FixedPort:
    """假 port：记下每次调用参数，返回一个固定时刻，用来证明调用确实经过协议。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def compute_due(self, *, stage: str, started_at: datetime, limit: Limit) -> datetime:
        self.calls.append({"stage": stage, "started_at": started_at, "limit": limit})
        return FIXED_DUE


def test_compute_due_at_delegates_to_the_injected_port() -> None:
    port = FixedPort()
    due = compute_due_at(
        stage=STAGE_DEMAND_REVIEW,
        started_at=FROZEN,
        limit=Limit(workdays=1),
        port=port,
    )
    assert due == FIXED_DUE
    assert len(port.calls) == 1
    assert port.calls[0]["stage"] == STAGE_DEMAND_REVIEW
    assert port.calls[0]["started_at"] == FROZEN


def test_default_port_is_the_local_stub() -> None:
    assert isinstance(DEFAULT_COMPUTE_DUE, StubSopComputeDue)
    assert isinstance(StubSopComputeDue(), ComputeDuePort)


def test_stub_matches_the_workday_and_calendar_day_basics() -> None:
    stub = StubSopComputeDue()
    workday_due = stub.compute_due(
        stage=STAGE_DEMAND_REVIEW, started_at=FROZEN, limit=Limit(workdays=1)
    )
    calendar_due = stub.compute_due(
        stage=STAGE_DEAL_RECORD, started_at=dt("2026-12-03 09:00"), limit=Limit(calendar_days=30)
    )
    assert workday_due == add_workdays(FROZEN, 1) == dt("2026-12-03 09:00")
    assert calendar_due == add_calendar_days(dt("2026-12-03 09:00"), 30) == dt("2027-01-02 09:00")


def test_create_sla_item_plumbs_the_port_through(session) -> None:
    """建项路径也走端口：假 port 返回的固定时刻直接成为 due_at。"""
    port = FixedPort()
    item = create_sla_item(
        session,
        org_id=ORG,
        site_id=SITE_A,
        entity_type="demand_item",
        entity_id=uuid.uuid4(),
        stage=STAGE_DEMAND_REVIEW,
        started_at=FROZEN,
        port=port,
    )
    assert item.due_at == FIXED_DUE
    assert item.status == "on_time"
    assert port.calls and port.calls[0]["stage"] == STAGE_DEMAND_REVIEW


def test_real_frozen_scenario_still_uses_the_stub(session) -> None:
    """不传 port 时回到默认桩，AC1 的五个到期时刻不受对接层影响。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=FROZEN)
    assert item.due_at == dt("2026-12-03 09:00")