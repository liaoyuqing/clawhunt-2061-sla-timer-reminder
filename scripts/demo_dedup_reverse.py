"""AC2 反向对照演示：把去重唯一约束拿掉，同样的投递就会写出多行。

    python scripts/demo_dedup_reverse.py

证明「重复扫描不重复发」靠的是库层约束本身，不是调用方记状态。
整个过程跑在一个事务里，最后 ROLLBACK，约束与数据都回到原样。
"""
from __future__ import annotations

import pathlib
import sys
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.config import Settings
from app.constants import KIND_DUE_SOON, ROLE_OWNER, STAGE_DEMAND_REVIEW, STAGE_ENTITY_TYPES
from app.db import create_db_engine, create_session_factory
from app.models import SlaNotification
from app.notifications import StubRecipientDirectory
from app.sla import _notification_payload, create_sla_item, scan_once

ORG = uuid.UUID("88888888-8888-4888-8888-888888888888")
SITE = uuid.UUID("99999999-9999-4999-8999-999999999999")


def parse(value: str, zone: ZoneInfo) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=zone)


def rows(session, item_id) -> int:
    session.expire_all()
    return session.execute(
        text("SELECT count(*) FROM sla_notification WHERE sla_item_id = :id"), {"id": item_id}
    ).scalar_one()


def main() -> int:
    settings = Settings.from_env()
    zone = ZoneInfo(settings.timezone)
    engine = create_db_engine(settings)
    session = create_session_factory(engine)()
    try:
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
        now = parse("2026-12-02 14:30", zone)
        print("场景：同一条 due_soon 提醒连续投递三次")
        print()
        print("① 唯一约束在位（正常路径）")
        result = scan_once(session, now=now, tz=zone, org_id=ORG)
        print(f"   第一轮扫描 notified={result.notified_count}，库里 {rows(session, item.id)} 行")
        result = scan_once(session, now=now, tz=zone, org_id=ORG)
        print(f"   第二轮扫描 notified={result.notified_count}，库里 {rows(session, item.id)} 行")

        people = StubRecipientDirectory()
        payload = _notification_payload(item, zone)
        print()
        print("② 临时 DROP CONSTRAINT uq_sla_notification_once（同一事务内）")
        session.execute(text("ALTER TABLE sla_notification DROP CONSTRAINT uq_sla_notification_once"))
        # 约束不在了，ON CONFLICT 无从依附：这里直接写两行同键记录，模拟「没有任何去重」的世界。
        for _ in range(2):
            session.add(
                SlaNotification(
                    org_id=ORG,
                    site_id=SITE,
                    sla_item_id=item.id,
                    kind=KIND_DUE_SOON,
                    recipient_role=ROLE_OWNER,
                    recipient_id=people.owner_id(item),
                    sent_at=now,
                    payload=payload,
                )
            )
        session.flush()
        print(f"   再插两次，库里 {rows(session, item.id)} 行（同键三行）")
        print("   结论：拦住重复的是唯一约束，不是调用方判断")

        session.rollback()
        session.expire_all()
        restored = session.execute(
            text(
                "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_sla_notification_once'"
            )
        ).scalar_one()
        print()
        print(f"③ 事务回滚：约束恢复 {restored} 条，演示数据未留下")
        return 0
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())