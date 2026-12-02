"""status 是持久化列：建项写一次，每轮扫描重算并写回同一行。

预检指出「sla_item 没有持久化的 status 列」，实际上 status 列、ck_sla_item_status 约束
与回写逻辑都在 0001 迁移里，只是缺少逐条钉住它的用例。这个文件补上：
全部断言都绕过 ORM 缓存直接读库（SELECT status FROM sla_item），证明状态真的落盘。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.constants import STAGE_DEMAND_REVIEW, STATUS_DUE_SOON, STATUS_ON_TIME, STATUS_OVERDUE
from app.sla import scan_once
from tests.support import dt, make_item


def db_status(session, item_id) -> str:
    """绕过 ORM 直接读库，确认 status 落盘而不是停在内存里。"""
    session.expire_all()
    row = session.execute(
        text("SELECT status FROM sla_item WHERE id = :id"), {"id": item_id}
    ).scalar_one()
    return row


def test_new_item_writes_on_time_to_the_table(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    service_status = session.execute(
        text("SELECT status FROM sla_item WHERE id = :id"), {"id": item.id}
    ).scalar_one()
    assert service_status == STATUS_ON_TIME
    assert db_status(session, item.id) == STATUS_ON_TIME


def test_scan_writes_due_soon_back_to_the_row(session) -> None:
    """截止 2026-12-03 09:00，提醒起点是 12-02 14:00；14:30 扫描后库里应是 due_soon。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    assert db_status(session, item.id) == STATUS_ON_TIME
    result = scan_once(session, now=dt("2026-12-02 14:30"))
    assert result.due_soon_count == 1
    assert result.overdue_count == 0
    assert db_status(session, item.id) == STATUS_DUE_SOON


def test_scan_writes_overdue_back_to_the_row(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    result = scan_once(session, now=dt("2026-12-03 10:00"))
    assert result.overdue_count == 1
    assert db_status(session, item.id) == STATUS_OVERDUE


def test_same_row_is_rewritten_from_due_soon_to_overdue(session) -> None:
    """两轮扫描改的是同一行：行数不变、id 不变、status 被就地改写。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    item_id = item.id
    scan_once(session, now=dt("2026-12-02 14:30"))
    assert db_status(session, item_id) == STATUS_DUE_SOON
    scan_once(session, now=dt("2026-12-03 10:00"))
    assert db_status(session, item_id) == STATUS_OVERDUE
    total = session.execute(
        text("SELECT count(*) FROM sla_item WHERE entity_id = :eid"), {"eid": item.entity_id}
    ).scalar_one()
    assert total == 1


def test_soft_deleted_item_keeps_its_last_status(session) -> None:
    """软删除后扫描不再碰它，行上的状态停在关闭前那一档。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    item.deleted_at = dt("2026-12-02 10:00")
    session.flush()
    result = scan_once(session, now=dt("2026-12-03 10:00"))
    assert result.scanned_count == 0
    assert db_status(session, item.id) == STATUS_ON_TIME


def test_check_constraint_rejects_an_unknown_status(session) -> None:
    """ck_sla_item_status 真的在库上：写非法状态被数据库拒绝。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=dt("2026-12-02 09:00"))
    with pytest.raises(IntegrityError):
        session.execute(
            text("UPDATE sla_item SET status = :s WHERE id = :id"),
            {"s": "not_a_status", "id": item.id},
        )
    session.rollback()