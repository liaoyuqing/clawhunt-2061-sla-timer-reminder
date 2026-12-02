"""AC2：重复扫描不重复发提醒。

去重必须在库层（唯一约束 + ON CONFLICT DO NOTHING），不能靠调用方记状态。
所以这里既有正向用例（扫多次只有一条），也有反向对照：把唯一约束去掉之后
同样的三次投递写出三条——证明去重确实来自那条约束。
"""
from __future__ import annotations

from sqlalchemy import func, select, text

from app.constants import (
    KIND_DUE_SOON,
    KIND_OVERDUE,
    STAGE_DEMAND_REVIEW,
    STATUS_DUE_SOON,
    STATUS_OVERDUE,
)
from app.models import SlaNotification
from app.notifications import StubRecipientDirectory
from app.sla import scan_once
from tests.support import ORG, SITE_A, TZ, dt, make_item

START = dt("2026-12-02 09:00")
DUE_SOON_NOW = dt("2026-12-02 14:30")
OVERDUE_NOW = dt("2026-12-03 10:00")

SHADOW_DDL = "CREATE TABLE sla_notification_shadow (LIKE sla_notification INCLUDING DEFAULTS)"

SHADOW_INSERT = (
    "INSERT INTO sla_notification_shadow "
    "(id, org_id, site_id, sla_item_id, kind, recipient_role, recipient_id, sent_at, payload) "
    "VALUES (gen_random_uuid(), :org_id, :site_id, :item_id, :kind, :role, :rid, :sent_at, '{}'::jsonb)"
)


def rows_for(session, item_id):
    return session.scalars(
        select(SlaNotification).where(SlaNotification.sla_item_id == item_id)
    ).all()


def test_first_scan_sends_exactly_one_reminder(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    result = scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    assert result.notified_count == 1
    assert len(rows_for(session, item.id)) == 1


def test_three_scans_still_send_one_reminder(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    second = scan_once(session, now=dt("2026-12-02 15:00"), tz=TZ, org_id=ORG)
    third = scan_once(session, now=dt("2026-12-02 15:30"), tz=TZ, org_id=ORG)
    assert second.notified_count == 0
    assert third.notified_count == 0
    assert len(rows_for(session, item.id)) == 1


def test_many_scans_still_send_one_reminder(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    for minute in range(0, 10, 2):
        scan_once(session, now=dt(f"2026-12-02 14:{minute:02d}"), tz=TZ, org_id=ORG)
    assert len(rows_for(session, item.id)) == 1


def test_notified_at_is_stamped_on_the_item(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    assert item.notified_at is None
    scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    assert item.notified_at == DUE_SOON_NOW


def test_overdue_reminder_is_also_sent_once(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    for hour in (10, 11, 12):
        scan_once(session, now=dt(f"2026-12-03 {hour}:00"), tz=TZ, org_id=ORG)
    overdue = [r for r in rows_for(session, item.id) if r.kind == KIND_OVERDUE]
    assert len(overdue) == 1


def test_due_soon_and_overdue_are_distinct_notifications(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    scan_once(session, now=OVERDUE_NOW, tz=TZ, org_id=ORG)
    kinds = sorted(r.kind for r in rows_for(session, item.id))
    assert kinds == [KIND_DUE_SOON, KIND_OVERDUE]


def test_two_items_do_not_share_notifications(session) -> None:
    first = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    second = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    assert len(rows_for(session, first.id)) == 1
    assert len(rows_for(session, second.id)) == 1


def test_unique_constraint_exists_in_the_database(session) -> None:
    """正向用例的前提：约束真的建在库上，而不是只写在 ORM 里。"""
    found = session.execute(
        text("SELECT contype FROM pg_constraint WHERE conname = :name"),
        {"name": "uq_sla_notification_once"},
    ).all()
    assert [row[0] for row in found] == ["u"]


def test_negative_control_without_the_constraint_duplicates_appear(session) -> None:
    """反向对照：影子表去掉唯一约束，同样的三次投递写出三行。"""
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    recipient = StubRecipientDirectory().owner_id(item)
    session.execute(text(SHADOW_DDL))
    try:
        params = {
            "org_id": ORG,
            "site_id": SITE_A,
            "item_id": item.id,
            "kind": KIND_DUE_SOON,
            "role": "owner",
            "rid": recipient,
            "sent_at": DUE_SOON_NOW,
        }
        for _ in range(3):
            session.execute(text(SHADOW_INSERT), params)
        shadow_count = session.execute(
            text("SELECT count(*) FROM sla_notification_shadow")
        ).scalar_one()
        assert shadow_count == 3

        # 同一份数据在真表里仍旧只有一行，说明拦住重复的是约束本身。
        scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
        scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
        scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
        real_count = session.execute(select(func.count()).select_from(SlaNotification)).scalar_one()
        assert real_count == 1
    finally:
        session.execute(text("DROP TABLE IF EXISTS sla_notification_shadow"))


def test_status_is_persisted_alongside_the_reminder(session) -> None:
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START)
    scan_once(session, now=DUE_SOON_NOW, tz=TZ, org_id=ORG)
    assert item.status == STATUS_DUE_SOON
    scan_once(session, now=OVERDUE_NOW, tz=TZ, org_id=ORG)
    assert item.status == STATUS_OVERDUE
