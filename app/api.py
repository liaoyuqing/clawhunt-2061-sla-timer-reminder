"""FastAPI 接入层。

只做三件事：校验入参、开事务、把领域函数的结果序列化回去。
业务规则全在 app.sla 里，接口层不含任何时限判定。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .constants import RULE_SCOPES
from .db import create_db_engine, create_session_factory
from .models import SlaItem, SlaNotification, SlaRule
from .sla import SCAN_INTERVAL_MINUTES, SlaError, create_sla_item, scan_once


class ItemCreate(BaseModel):
    org_id: uuid.UUID
    site_id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    stage: str
    started_at: datetime
    actor: str | None = None


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    stage: str
    started_at: datetime
    due_at: datetime
    status: str
    level: str
    notified_at: datetime | None
    escalated_at: datetime | None


class RuleCreate(BaseModel):
    org_id: uuid.UUID
    site_id: uuid.UUID | None = None
    stage: str
    limit_workdays: int | None = None
    limit_calendar_days: int | None = None
    scope: str
    actor: str | None = None


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID | None
    stage: str
    limit_workdays: int | None
    limit_calendar_days: int | None
    scope: str


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sla_item_id: uuid.UUID
    kind: str
    recipient_role: str
    recipient_id: str
    sent_at: datetime


class ScanRequest(BaseModel):
    """扫描时刻由调用方给定，方便复跑与冻结时间对账。"""

    now: datetime
    org_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None


class ScanResponse(BaseModel):
    run_id: uuid.UUID
    scanned_count: int
    notified_count: int
    escalated_count: int
    due_soon_count: int
    overdue_count: int


def create_app(settings: Settings) -> FastAPI:
    """按给定配置组装应用。测试传入测试库配置，生产从环境变量组装。"""
    engine = create_db_engine(settings)
    session_factory = create_session_factory(engine)
    tz = ZoneInfo(settings.timezone)

    app = FastAPI(
        title="会员空间平台 · 商机流转五阶段 SLA",
        version="1.0.0",
        description="五阶段截止时间计算、状态推进与提醒/升级扫描。",
    )

    def get_session() -> Session:
        session = session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @app.get("/healthz")
    def healthz() -> dict:
        return {
            "status": "ok",
            "timezone": settings.timezone,
            "scan_interval_minutes": SCAN_INTERVAL_MINUTES,
        }

    @app.post("/sla/rules", response_model=RuleOut, status_code=201)
    def add_rule(body: RuleCreate, session: Session = Depends(get_session)) -> SlaRule:
        if body.scope not in RULE_SCOPES:
            raise HTTPException(status_code=400, detail=f"scope 只能是 {RULE_SCOPES}")
        if (body.limit_workdays is None) == (body.limit_calendar_days is None):
            raise HTTPException(status_code=400, detail="limit_workdays 与 limit_calendar_days 必须二选一")
        rule = SlaRule(
            org_id=body.org_id,
            site_id=body.site_id,
            stage=body.stage,
            limit_workdays=body.limit_workdays,
            limit_calendar_days=body.limit_calendar_days,
            scope=body.scope,
            created_by=body.actor,
        )
        session.add(rule)
        session.flush()
        return rule

    @app.get("/sla/rules", response_model=list[RuleOut])
    def list_rules(
        org_id: uuid.UUID = Query(...),
        stage: str | None = Query(None),
        session: Session = Depends(get_session),
    ) -> list[SlaRule]:
        statement = select(SlaRule).where(
            SlaRule.org_id == org_id, SlaRule.deleted_at.is_(None)
        )
        if stage is not None:
            statement = statement.where(SlaRule.stage == stage)
        return list(session.scalars(statement.order_by(SlaRule.stage, SlaRule.scope)).all())

    @app.post("/sla/items", response_model=ItemOut, status_code=201)
    def add_item(body: ItemCreate, session: Session = Depends(get_session)) -> SlaItem:
        try:
            return create_sla_item(
                session,
                org_id=body.org_id,
                site_id=body.site_id,
                entity_type=body.entity_type,
                entity_id=body.entity_id,
                stage=body.stage,
                started_at=body.started_at,
                actor=body.actor,
            )
        except SlaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/sla/items", response_model=list[ItemOut])
    def list_items(
        org_id: uuid.UUID = Query(...),
        site_id: uuid.UUID | None = Query(None),
        status: str | None = Query(None),
        session: Session = Depends(get_session),
    ) -> list[SlaItem]:
        statement = select(SlaItem).where(SlaItem.org_id == org_id, SlaItem.deleted_at.is_(None))
        if site_id is not None:
            statement = statement.where(SlaItem.site_id == site_id)
        if status is not None:
            statement = statement.where(SlaItem.status == status)
        return list(session.scalars(statement.order_by(SlaItem.due_at)).all())

    @app.get("/sla/notifications", response_model=list[NotificationOut])
    def list_notifications(
        sla_item_id: uuid.UUID = Query(...),
        session: Session = Depends(get_session),
    ) -> list[SlaNotification]:
        statement = (
            select(SlaNotification)
            .where(SlaNotification.sla_item_id == sla_item_id)
            .order_by(SlaNotification.sent_at, SlaNotification.kind)
        )
        return list(session.scalars(statement).all())

    @app.post("/sla/scan", response_model=ScanResponse)
    def run_scan(body: ScanRequest, session: Session = Depends(get_session)) -> ScanResponse:
        result = scan_once(
            session,
            now=body.now,
            tz=tz,
            org_id=body.org_id,
            site_id=body.site_id,
        )
        return ScanResponse(
            run_id=result.run_id,
            scanned_count=result.scanned_count,
            notified_count=result.notified_count,
            escalated_count=result.escalated_count,
            due_soon_count=result.due_soon_count,
            overdue_count=result.overdue_count,
        )

    return app
