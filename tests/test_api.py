"""接口层用例：只验证入参校验、事务与序列化，业务判定仍在 app.sla。"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api import create_app
from tests.conftest import TRUNCATE_ALL
from tests.support import ORG, ORG_OTHER, SITE_A, dt

ITEM_BODY = {
    "org_id": str(ORG),
    "site_id": str(SITE_A),
    "entity_type": "demand_item",
    "stage": "demand_review",
    "started_at": "2026-12-02T09:00:00+08:00",
}


@pytest.fixture()
def client(settings, engine):
    app = create_app(settings)
    with TestClient(app) as instance:
        yield instance
    with engine.begin() as connection:
        connection.execute(text(TRUNCATE_ALL))


def post_item(client, **overrides):
    body = dict(ITEM_BODY)
    body["entity_id"] = str(uuid.uuid4())
    body.update(overrides)
    return client.post("/sla/items", json=body)


def test_healthz_reports_the_timezone(client) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["timezone"] == "Asia/Shanghai"
    assert body["scan_interval_minutes"] == 30


def test_create_a_default_rule(client) -> None:
    response = client.post(
        "/sla/rules",
        json={
            "org_id": str(ORG),
            "stage": "demand_review",
            "limit_workdays": 2,
            "scope": "default",
        },
    )
    assert response.status_code == 201
    assert response.json()["limit_workdays"] == 2


def test_rule_with_two_limits_is_rejected(client) -> None:
    response = client.post(
        "/sla/rules",
        json={
            "org_id": str(ORG),
            "stage": "demand_review",
            "limit_workdays": 2,
            "limit_calendar_days": 5,
            "scope": "default",
        },
    )
    assert response.status_code == 400


def test_rule_with_unknown_scope_is_rejected(client) -> None:
    response = client.post(
        "/sla/rules",
        json={
            "org_id": str(ORG),
            "stage": "demand_review",
            "limit_workdays": 2,
            "scope": "global",
        },
    )
    assert response.status_code == 400


def test_create_an_item_and_read_back_the_due_at(client) -> None:
    response = post_item(client)
    assert response.status_code == 201
    body = response.json()
    assert datetime.fromisoformat(body["due_at"]) == dt("2026-12-03 09:00")
    assert body["status"] == "on_time"
    assert body["level"] == "default"


def test_item_with_a_mismatched_entity_type_is_rejected(client) -> None:
    response = post_item(client, entity_type="meeting")
    assert response.status_code == 400


def test_scan_endpoint_advances_and_notifies(client) -> None:
    post_item(client)
    first = client.post(
        "/sla/scan",
        json={"now": "2026-12-02T14:30:00+08:00", "org_id": str(ORG)},
    )
    assert first.status_code == 200
    assert first.json()["scanned_count"] == 1
    assert first.json()["notified_count"] == 1

    second = client.post(
        "/sla/scan",
        json={"now": "2026-12-02T15:00:00+08:00", "org_id": str(ORG)},
    )
    assert second.json()["notified_count"] == 0


def test_items_can_be_filtered_by_status(client) -> None:
    post_item(client)
    post_item(client)
    client.post("/sla/scan", json={"now": "2026-12-03T10:00:00+08:00", "org_id": str(ORG)})
    overdue = client.get("/sla/items", params={"org_id": str(ORG), "status": "overdue"}).json()
    assert len(overdue) == 2
    on_time = client.get("/sla/items", params={"org_id": str(ORG), "status": "on_time"}).json()
    assert on_time == []


def test_notifications_are_listed_per_item(client) -> None:
    created = post_item(client).json()
    client.post("/sla/scan", json={"now": "2026-12-02T14:30:00+08:00", "org_id": str(ORG)})
    rows = client.get("/sla/notifications", params={"sla_item_id": created["id"]}).json()
    assert len(rows) == 1
    assert rows[0]["kind"] == "due_soon"
    assert rows[0]["recipient_role"] == "owner"


def test_items_of_another_org_are_not_listed(client) -> None:
    post_item(client)
    post_item(client, org_id=str(ORG_OTHER))
    rows = client.get("/sla/items", params={"org_id": str(ORG)}).json()
    assert len(rows) == 1
