"""跑一轮 SLA 扫描。

调度器不在本仓库：用 cron / systemd timer / 容器常驻进程每 30 分钟调一次本脚本即可，
README 给了两种挂法。脚本本身是幂等的——重复跑不会重复发同一通知。
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.config import ConfigError, Settings
from app.db import create_db_engine, create_session_factory
from app.sla import scan_once


def _parse_uuid(value: str | None) -> uuid.UUID | None:
    return uuid.UUID(value) if value else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跑一轮五阶段 SLA 扫描")
    parser.add_argument(
        "--now",
        default=None,
        help="扫描时刻（ISO 8601，带时区）；缺省取系统当前时间",
    )
    parser.add_argument("--org-id", default=None, help="只扫这个组织")
    parser.add_argument("--site-id", default=None, help="只扫这个会所")
    args = parser.parse_args(argv)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"配置缺失：{exc}", file=sys.stderr)
        return 2

    tz = ZoneInfo(settings.timezone)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(tz)
    if now.tzinfo is None:
        now = now.replace(tzinfo=tz)

    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            result = scan_once(
                session,
                now=now,
                tz=tz,
                org_id=_parse_uuid(args.org_id),
                site_id=_parse_uuid(args.site_id),
            )
            session.commit()
    finally:
        engine.dispose()

    print(
        json.dumps(
            {
                "scanned_at": now.isoformat(),
                "run_id": str(result.run_id),
                "scanned_count": result.scanned_count,
                "due_soon_count": result.due_soon_count,
                "overdue_count": result.overdue_count,
                "notified_count": result.notified_count,
                "escalated_count": result.escalated_count,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
