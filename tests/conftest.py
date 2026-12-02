"""pytest 公共夹具。

每个用例跑在真实 PostgreSQL 16 上：会话开始时重建 public schema 并 `alembic upgrade head`，
这样测试同时验证了迁移脚本本身；用例之间清表，互不干扰。
"""
from __future__ import annotations

import pathlib
import sys

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.db import create_db_engine, create_session_factory  # noqa: E402

TRUNCATE_ALL = "TRUNCATE sla_notification, sla_scan_run, sla_item, sla_rule RESTART IDENTITY CASCADE"


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings.from_env()


@pytest.fixture(scope="session")
def engine(settings):
    eng = create_db_engine(settings)
    with eng.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")

    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    factory = create_session_factory(engine)
    instance = factory()
    try:
        yield instance
    finally:
        instance.rollback()
        instance.close()
    with engine.begin() as connection:
        connection.execute(text(TRUNCATE_ALL))
