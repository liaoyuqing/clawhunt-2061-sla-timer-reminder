"""扫描任务本身的用例：范围过滤、软删除跳过、扫描台账。"""
from __future__ import annotations

from sqlalchemy import select

from app.constants import (
    STAGE_DEMAND_REVIEW,
    STATUS_DUE_SOON,
    STATUS_ON_TIME,
    STATUS_OVERDUE,
)
from app.models import SlaScanRun
from app.sla import close_item, scan_once
from tests.support import ORG, ORG_OTHER, SITE_A, SITE_B, TZ, dt, make_item

START = dt("2026-12-02 09:00")


def test_scan_keeps_an_item_on_time_before_the_window(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-02 10:00"), tz=TZ, org_id=ORG)
    assert item.status == STATUS_ON_TIME


def test_scan_marks_an_item_due_soon(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-02 14:00"), tz=TZ, org_id=ORG)
    assert item.status == STATUS_DUE_SOON


def test_scan_marks_an_item_overdue(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-03 09:30"), tz=TZ, org_id=ORG)
    assert item.status == STATUS_OVERDUE


def test_scan_run_records_the_counts(session) -> None:
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    result = scan_once(session, now=dt("2026-12-02 14:30"), tz=TZ, org_id=ORG)
    run = session.get(SlaScanRun, result.run_id)
    assert run is not None
    assert run.scanned_count == 2
    assert run.notified_count == 2
    assert run.escalated_count == 0


def test_scan_run_records_start_and_finish(session) -> None:
    moment = dt("2026-12-02 14:30")
    result = scan_once(session, now=moment, tz=TZ, org_id=ORG)
    run = session.get(SlaScanRun, result.run_id)
    assert run.started_at == moment
    assert run.finished_at == moment
    assert run.org_id == ORG


def test_soft_deleted_item_is_not_scanned(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    close_item(session, item)
    result = scan_once(session, now=dt("2026-12-02 14:30"), tz=TZ, org_id=ORG)
    assert result.scanned_count == 0
    assert result.notified_count == 0


def test_closed_item_keeps_its_history(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=dt("2026-12-02 14:30"), tz=TZ, org_id=ORG)
    close_item(session, item, closed_at=dt("2026-12-02 16:00"))
    scan_once(session, now=dt("2026-12-03 10:00"), tz=TZ, org_id=ORG)
    assert item.deleted_at == dt("2026-12-02 16:00")
    assert item.status == STATUS_DUE_SOON  # 关闭后不再被推进到 overdue


def test_scan_can_be_limited_to_one_site(session) -> None:
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_A)
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_B)
    result = scan_once(session, now=dt("2026-12-02 14:30"), tz=TZ, org_id=ORG, site_id=SITE_A)
    assert result.scanned_count == 1


def test_scan_can_be_limited_to_one_org(session) -> None:
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, org_id=ORG)
    make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, org_id=ORG_OTHER)
    result = scan_once(session, now=dt("2026-12-02 14:30"), tz=TZ, org_id=ORG)
    assert result.scanned_count == 1


def test_scan_run_is_appended_every_time(session) -> None:
    for minute in (0, 30):
        scan_once(session, now=dt(f"2026-12-02 14:{minute:02d}"), tz=TZ, org_id=ORG)
    runs = session.scalars(select(SlaScanRun)).all()
    assert len(runs) == 2
