"""Alembic 环境：连接参数全部来自环境变量（app.config.Settings）。"""
from __future__ import annotations

from alembic import context
from sqlalchemy import pool

from app.config import Settings
from app.db import create_db_engine
from app.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    raise SystemExit("本仓库只支持在线迁移（offline 模式没有库可连）")


def run_migrations_online() -> None:
    settings = Settings.from_env()
    engine = create_db_engine(settings)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            poolclass=pool.NullPool,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
