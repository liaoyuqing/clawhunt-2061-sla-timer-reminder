"""status 落库演示：同一行被四轮扫描改写的过程，每一步都直接从库里读 status。

    python scripts/demo_status_states.py

用于人工对账与留证（断言在 tests/test_sla_item_status.py）。脚本写入演示组织的数据，
跑完自己清理干净。
"""
from __future__ import annotations

import pathlib
import sys
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, text

from app.config import Settings
from app.constants import STAGE_DEMAND_REVIEW, STAGE_ENTITY_TYPES
from app.db import create_db_engine, create_session_factory
from app.models import SlaItem, SlaNotification, SlaRule, SlaScanRun
from app.sla import create_sla_item, scan_once

ORG = uuid.UUID("66666666-6666-4666-8666-666666666666")
SITE = uuid.UUID("77777777-7777-4777-8777-777777777777")

ROUNDS = (
    ("2026-12-02 13:59", "截止前 4 个工作小时之外"),
    ("2026-12-02 14:30", "进入截止前 4 个工作小时"),
    ("2026-12-03 10:00", "已过截止时间"),
    ("2026-12-04 09:00", "超时满 1 个工作日"),
)


def parse(value: str, zone: ZoneInfo) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=zone)


def purge(session) -> None:
    for model in (SlaNotification, SlaScanRun, SlaItem, SlaRule):
        session.execute(delete(model).where(model.org_id == ORG))
    session.flush()


def db_status(session, item_id) -> str:
    session.expire_all()
    return session.execute(
        text("SELECT status FROM sla_item WHERE id = :id"), {"id": item_id}
    ).scalar_one()


def db_kinds(session, item_id) -> str:
    rows = session.execute(
        text("SELECT kind FROM sla_notification WHERE sla_item_id = :id ORDER BY kind"),
        {"id": item_id},
    ).scalars().all()
    return ",".join(rows) if rows else "-"


def main() -> int:
    settings = Settings.from_env()
    zone = ZoneInfo(settings.timezone)
    engine = create_db_engine(settings)
    session = create_session_factory(engine)()
    try:
        purge(session)
        item = create_sla_item(
            session,
            org_id=ORG,
            site_id=SITE,
            entity_type=STAGE_ENTITY_TYPES[STAGE_DEMAND_REVIEW],
            entity_id=uuid.uuid4(),
            stage=STAGE_DEMAND_REVIEW,
            started_at=parse("2026-12-02 09:00", zone),
        )
        session.flush()
        print(f"计时项 {item.id}")
        print(f"起点 2026-12-02 09:00，截止 {item.due_at.strftime('%Y-%m-%d %H:%M')}")
        print()
        print(f"{'建项后':<12}{'on_time':<12}{db_status(session, item.id):<12}{db_kinds(session, item.id)}")
        for moment, note in ROUNDS:
            result = scan_once(session, now=parse(moment, zone), tz=zone, org_id=ORG)
            print(
                f"{moment:<12}"
                f"{note:<12}"
                f"{db_status(session, item.id):<12}"
                f"{db_kinds(session, item.id)}"
            )
            print(
                f"  本轮：扫描 {result.scanned_count}，提醒 {result.notified_count}，"
                f"升级 {result.escalated_count}，临期 {result.due_soon_count}，超时 {result.overdue_count}"
            )
        print()
        print("同一行 id 不变，status 被就地改写；演示数据清理")
        purge(session)
        session.commit()
        return 0
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())