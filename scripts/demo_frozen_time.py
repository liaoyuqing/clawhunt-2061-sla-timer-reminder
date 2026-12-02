"""冻结时间演示：把五个阶段的到期时刻与三轮扫描的结果打出来。

用于人工对账与留证，不参与断言（断言在 tests/ 里）。用法：

    python scripts/demo_frozen_time.py

脚本会往库里写一个 demonstration 组织的数据，跑完自己清理干净。
"""
from __future__ import annotations

import pathlib
import sys
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.config import Settings
from app.constants import (
    STAGE_AI_MATCH_REVIEW,
    STAGE_DEAL_RECORD,
    STAGE_DEMAND_REVIEW,
    STAGE_ENTITY_TYPES,
    STAGE_LABELS,
    STAGE_OFFLINE_MEETING,
    STAGE_STAFF_FOLLOWUP,
)
from app.db import create_db_engine, create_session_factory
from app.models import SlaItem, SlaNotification, SlaRule, SlaScanRun
from app.sla import SCAN_INTERVAL_MINUTES, close_item, create_sla_item, scan_once
from app.stages import started_at_for

ORG = uuid.UUID("44444444-4444-4444-8444-444444444444")
SITE = uuid.UUID("55555555-5555-4555-8555-555555555555")

ROUNDS = (
    ("2026-12-02 14:30", "首个截止前 4.5 个工作小时"),
    ("2026-12-03 10:00", "需求发布已超时"),
    ("2026-12-04 09:00", "超时满 1 个工作日"),
)


def parse(value: str, zone: ZoneInfo) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=zone)


def purge(session) -> None:
    for model in (SlaNotification, SlaScanRun, SlaItem, SlaRule):
        session.execute(delete(model).where(model.org_id == ORG))
    session.flush()


def main() -> int:
    settings = Settings.from_env()
    zone = ZoneInfo(settings.timezone)
    engine = create_db_engine(settings)
    session_factory = create_session_factory(engine)
    session = session_factory()
    try:
        purge(session)

        submitted = parse("2026-12-02 09:00", zone)
        meeting = parse("2026-12-03 09:00", zone)
        payloads = {
            STAGE_DEMAND_REVIEW: {"submitted_at": submitted},
            STAGE_AI_MATCH_REVIEW: {"batch_completed_at": submitted},
            STAGE_STAFF_FOLLOWUP: {"opportunity_created_at": submitted},
            STAGE_OFFLINE_MEETING: {"meeting_date": meeting},
            STAGE_DEAL_RECORD: {"meeting_date": meeting},
        }
        order = (
            STAGE_DEMAND_REVIEW,
            STAGE_AI_MATCH_REVIEW,
            STAGE_STAFF_FOLLOWUP,
            STAGE_OFFLINE_MEETING,
            STAGE_DEAL_RECORD,
        )

        print(f"时区 {settings.timezone}；扫描周期 {SCAN_INTERVAL_MINUTES} 分钟")
        print()
        print(f"{'阶段':<8}{'计时起点':<20}{'截止时间':<20}")
        items = []
        for stage in order:
            started = started_at_for(stage, payloads[stage])
            item = create_sla_item(
                session,
                org_id=ORG,
                site_id=SITE,
                entity_type=STAGE_ENTITY_TYPES[stage],
                entity_id=uuid.uuid4(),
                stage=stage,
                started_at=started,
            )
            items.append(item)
            print(
                f"{STAGE_LABELS[stage]:<8}"
                f"{started.strftime('%Y-%m-%d %H:%M'):<20}"
                f"{item.due_at.strftime('%Y-%m-%d %H:%M'):<20}"
            )
        session.flush()

        print()
        for index, (moment, note) in enumerate(ROUNDS, start=1):
            result = scan_once(session, now=parse(moment, zone), tz=zone, org_id=ORG)
            print(
                f"第 {index} 轮 {moment}（{note}）："
                f"扫描 {result.scanned_count}，"
                f"提醒 {result.notified_count}，"
                f"升级 {result.escalated_count}，"
                f"临期 {result.due_soon_count}，"
                f"超时 {result.overdue_count}"
            )

        print()
        print("各计时项的提醒条数：")
        for item in items:
            count = session.execute(
                select(SlaNotification).where(SlaNotification.sla_item_id == item.id)
            ).scalars().all()
            kinds = ",".join(sorted(row.kind for row in count)) or "无"
            print(f"  {STAGE_LABELS[item.stage]:<8}{item.status:<10}{kinds}")

        print()
        print("清理演示数据")
        for item in items:
            close_item(session, item)
        session.flush()
        purge(session)
        session.commit()
        return 0
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
