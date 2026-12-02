"""迁移产物的结构断言。

这些用例直接查 catalog：表、唯一约束、部分唯一索引、check 约束都在，
才算「库层保证」成立，而不只是 ORM 里写了几行声明。
"""
from __future__ import annotations

from sqlalchemy import text

EXPECTED_TABLES = {"sla_item", "sla_rule", "sla_notification", "sla_scan_run"}

EXPECTED_CHECKS = {
    "ck_sla_item_entity_type",
    "ck_sla_item_stage",
    "ck_sla_item_status",
    "ck_sla_item_level",
    "ck_sla_rule_stage",
    "ck_sla_rule_scope",
    "ck_sla_rule_single_limit",
    "ck_sla_rule_scope_site",
    "ck_sla_rule_workdays_pos",
    "ck_sla_rule_calendar_pos",
    "ck_sla_notification_kind",
    "ck_sla_notification_role",
}


def test_all_four_tables_exist(session) -> None:
    rows = session.execute(
        text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema()"
        )
    ).scalars().all()
    assert EXPECTED_TABLES.issubset(set(rows))


def test_notification_uniqueness_is_enforced(session) -> None:
    row = session.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = :name AND contype = 'u'"
        ),
        {"name": "uq_sla_notification_once"},
    ).scalar_one()
    assert "sla_item_id" in row
    assert "kind" in row
    assert "recipient_id" in row


def test_item_uniqueness_covers_org_site_entity_stage(session) -> None:
    row = session.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = :name"
        ),
        {"name": "uq_sla_item_entity_stage"},
    ).scalar_one()
    for column in ("org_id", "site_id", "entity_type", "entity_id", "stage"):
        assert column in row


def test_rule_unique_indexes_are_partial(session) -> None:
    rows = session.execute(
        text(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE tablename = 'sla_rule' AND indexname = ANY(CAST(:names AS text[]))"
        ),
        {"names": ["uq_sla_rule_site_stage", "uq_sla_rule_default_stage"]},
    ).all()
    definitions = {name: definition for name, definition in rows}
    assert set(definitions) == {"uq_sla_rule_site_stage", "uq_sla_rule_default_stage"}
    assert "WHERE" in definitions["uq_sla_rule_site_stage"]
    assert "deleted_at IS NULL" in definitions["uq_sla_rule_site_stage"]
    assert "WHERE" in definitions["uq_sla_rule_default_stage"]


def test_all_check_constraints_are_present(session) -> None:
    rows = session.execute(
        text("SELECT conname FROM pg_constraint WHERE contype = 'c'")
    ).scalars().all()
    assert EXPECTED_CHECKS.issubset(set(rows))


def test_alembic_is_at_head(session) -> None:
    version = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "0001_sla_core"
