"""把五个阶段的默认时限写进 sla_rule（scope=default）。

不写也能跑：resolve_limit 在没有 DB 规则时用 constants.BUILTIN_DEFAULT_LIMITS 兜底。
但运营要在线调参时，需要这些行存在，改起来才不用发版。
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.config import ConfigError, Settings
from app.constants import BUILTIN_DEFAULT_LIMITS, SCOPE_DEFAULT
from app.db import create_db_engine, create_session_factory
from app.models import SlaRule


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="写入五阶段默认时限")
    parser.add_argument("--org-id", required=True, help="组织 id")
    parser.add_argument("--actor", default="seed", help="created_by")
    args = parser.parse_args(argv)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"配置缺失：{exc}", file=sys.stderr)
        return 2

    org_id = uuid.UUID(args.org_id)
    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    inserted = 0
    try:
        with factory() as session:
            for stage, limit in BUILTIN_DEFAULT_LIMITS.items():
                exists = session.scalars(
                    select(SlaRule.id).where(
                        SlaRule.org_id == org_id,
                        SlaRule.stage == stage,
                        SlaRule.scope == SCOPE_DEFAULT,
                        SlaRule.deleted_at.is_(None),
                    )
                ).first()
                if exists is not None:
                    print(f"skip {stage}：已存在默认规则")
                    continue
                session.add(
                    SlaRule(
                        org_id=org_id,
                        site_id=None,
                        stage=stage,
                        limit_workdays=limit.workdays,
                        limit_calendar_days=limit.calendar_days,
                        scope=SCOPE_DEFAULT,
                        created_by=args.actor,
                    )
                )
                inserted += 1
            session.commit()
    finally:
        engine.dispose()

    print(f"inserted={inserted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
