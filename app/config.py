"""运行期配置。

安全口径：连接信息与调度参数一律从环境变量读取，**不提供任何默认值**。
缺失即启动失败，避免误连共享库、误用默认时区或默认扫描周期。
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from sqlalchemy.engine import URL


class ConfigError(RuntimeError):
    """环境变量缺失或不合法。"""


def _required(name: str) -> str:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        raise ConfigError(f"缺少必需的环境变量 {name}")
    return value.strip()


@dataclass(frozen=True)
class DatabaseConfig:
    """PostgreSQL 连接参数（口令只存在于内存）。"""

    host: str
    port: int
    user: str
    password: str
    name: str

    def to_url(self) -> URL:
        """拼装 SQLAlchemy URL；URL.create 会自行对口令做百分号编码。"""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.name,
        )


@dataclass(frozen=True)
class Settings:
    """进程级配置。"""

    database: DatabaseConfig
    timezone: str
    sla_scan_interval_seconds: int

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database=DatabaseConfig(
                host=_required("SLA_DB_HOST"),
                port=int(_required("SLA_DB_PORT")),
                user=_required("SLA_DB_USER"),
                password=_required("SLA_DB_PASSWORD"),
                name=_required("SLA_DB_NAME"),
            ),
            timezone=_required("SLA_TZ"),
            sla_scan_interval_seconds=int(_required("SLA_SCAN_INTERVAL_SECONDS")),
        )