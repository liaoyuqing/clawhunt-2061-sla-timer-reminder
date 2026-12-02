"""通知接口桩。

本单不接真实 IM / 短信网关：`NotificationPort` 是唯一投递入口，当前实现只把记录写进
`sla_notification` 表。接真实通道时新增一个实现类替换 `DbNotificationPort` 即可，
扫描逻辑不用改。README 的「对接点」一节写明这一点。

去重不靠调用方的 if：`ON CONFLICT DO NOTHING` 命中 `uq_sla_notification_once`
（sla_item_id, kind, recipient_id），插入行数为 0 就表示这条提醒此前已经发过。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .constants import ROLE_OWNER, ROLE_SITE_MANAGER
from .models import SlaItem, SlaNotification

_RECIPIENT_NAMESPACE = uuid.UUID("6f2f0b7e-2a4c-5a2f-9d61-3c1f8a4b7e10")


class RecipientDirectory(Protocol):
    """负责人 / 会所主管的取值口。真实部署由组织架构服务实现。"""

    def owner_id(self, item: SlaItem) -> str: ...

    def site_manager_id(self, item: SlaItem) -> str: ...


class StubRecipientDirectory:
    """桩实现：用 uuid5 从实体维度派生出稳定 id。

    稳定是去重的前提——同一个 sla_item 每次扫描必须算出同一个 recipient_id，
    否则唯一约束形同虚设。接真实组织架构后，这里换成查人的实现即可。
    """

    def _derive(self, item: SlaItem, role: str) -> str:
        key = f"sla/{item.org_id}/{item.site_id}/{item.entity_type}/{item.entity_id}/{item.stage}/{role}"
        return str(uuid.uuid5(_RECIPIENT_NAMESPACE, key))

    def owner_id(self, item: SlaItem) -> str:
        return self._derive(item, ROLE_OWNER)

    def site_manager_id(self, item: SlaItem) -> str:
        return self._derive(item, ROLE_SITE_MANAGER)


class NotificationPort(Protocol):
    """投递口。返回 True 表示本次真的发出去（此前没发过）。"""

    def send(
        self,
        *,
        item: SlaItem,
        kind: str,
        recipient_role: str,
        recipient_id: str,
        payload: dict,
        now: datetime,
    ) -> bool: ...


class DbNotificationPort:
    """把提醒落库的实现；库层唯一约束负责去重。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def send(
        self,
        *,
        item: SlaItem,
        kind: str,
        recipient_role: str,
        recipient_id: str,
        payload: dict,
        now: datetime,
    ) -> bool:
        statement = (
            pg_insert(SlaNotification)
            .values(
                org_id=item.org_id,
                site_id=item.site_id,
                sla_item_id=item.id,
                kind=kind,
                recipient_role=recipient_role,
                recipient_id=recipient_id,
                sent_at=now,
                payload=payload,
            )
            .on_conflict_do_nothing(
                index_elements=["sla_item_id", "kind", "recipient_id"],
            )
            .returning(SlaNotification.id)
        )
        return self._session.execute(statement).fetchone() is not None


class RecordingNotificationPort:
    """测试替身：只在内存里记调用，不落库。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send(
        self,
        *,
        item: SlaItem,
        kind: str,
        recipient_role: str,
        recipient_id: str,
        payload: dict,
        now: datetime,
    ) -> bool:
        self.calls.append(
            {
                "sla_item_id": item.id,
                "kind": kind,
                "recipient_role": recipient_role,
                "recipient_id": recipient_id,
                "payload": payload,
                "now": now,
            }
        )
        return True
