"""AC4：会所级时限覆盖生效，且不外溢到别的会所与别的阶段。

规则解析顺序：会所覆盖 > 全局默认 > 内置默认。同一阶段存在多条会所规则时取最近生效的一条。
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.constants import (
    LEVEL_DEFAULT,
    LEVEL_SITE_OVERRIDE,
    STAGE_AI_MATCH_REVIEW,
    STAGE_DEAL_RECORD,
    STAGE_DEMAND_REVIEW,
    STAGE_STAFF_FOLLOWUP,
)
from app.sla import resolve_limit
from tests.support import ORG, SITE_A, SITE_B, dt, make_item, make_rule

START = dt("2026-12-02 09:00")

DROP_SITE_INDEX = "DROP INDEX uq_sla_rule_site_stage"
CREATE_SITE_INDEX = (
    "CREATE UNIQUE INDEX uq_sla_rule_site_stage ON sla_rule (org_id, site_id, stage) "
    "WHERE scope = 'site' AND deleted_at IS NULL"
)


def test_site_override_changes_the_due_at(session) -> None:
    """默认 1 个工作日；A 会所覆盖成 5 个工作日。"""
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=5)
    overridden = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_A)
    plain = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_B)
    assert overridden.due_at == dt("2026-12-09 09:00")
    assert plain.due_at == dt("2026-12-03 09:00")


def test_site_override_sets_the_level(session) -> None:
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=5)
    overridden = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_A)
    plain = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_B)
    assert overridden.level == LEVEL_SITE_OVERRIDE
    assert plain.level == LEVEL_DEFAULT


def test_global_default_rule_applies_without_a_site_override(session) -> None:
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="default", workdays=3)
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_A)
    assert item.due_at == dt("2026-12-07 09:00")
    assert item.level == LEVEL_DEFAULT


def test_site_override_can_use_calendar_days(session) -> None:
    """会所把成交记录收紧成 7 个自然日。"""
    make_rule(session, stage=STAGE_DEAL_RECORD, scope="site", site_id=SITE_A, calendar_days=7)
    item = make_item(session, stage=STAGE_DEAL_RECORD, started_at=dt("2026-12-03 09:00"), site_id=SITE_A)
    assert item.due_at == dt("2026-12-10 09:00")


def test_site_override_can_shorten_the_limit(session) -> None:
    """员工跟进默认 3 个工作日，A 会所收紧到 2 个。"""
    make_rule(session, stage=STAGE_STAFF_FOLLOWUP, scope="site", site_id=SITE_A, workdays=2)
    item = make_item(session, stage=STAGE_STAFF_FOLLOWUP, started_at=START, site_id=SITE_A)
    assert item.due_at == dt("2026-12-04 09:00")


def test_site_override_does_not_leak_to_other_stages(session) -> None:
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=5)
    other = make_item(session, stage=STAGE_AI_MATCH_REVIEW, started_at=START, site_id=SITE_A)
    assert other.due_at == dt("2026-12-04 09:00")
    assert other.level == LEVEL_DEFAULT


def test_soft_deleted_rule_is_ignored(session) -> None:
    rule = make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=5)
    rule.deleted_at = dt("2026-12-01 00:00")
    session.flush()
    item = make_item(session, stage=STAGE_DEMAND_REVIEW, started_at=START, site_id=SITE_A)
    assert item.due_at == dt("2026-12-03 09:00")
    assert item.level == LEVEL_DEFAULT


def test_newest_active_site_rule_wins(session) -> None:
    """同一会所同一阶段存在多条时取最近生效的一条。

    正常数据下部分唯一索引保证只有一条有效规则；这里临时摘掉索引，才能造出
    「历史规则仍在表里」的情形，验证解析器的排序而不是索引的约束。
    """
    session.execute(text(DROP_SITE_INDEX))
    old = make_rule(
        session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A,
        workdays=7, created_at=dt("2026-11-01 09:00"),
    )
    try:
        make_rule(
            session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A,
            workdays=2, created_at=dt("2026-12-01 09:00"),
        )
        resolved = resolve_limit(session, org_id=ORG, site_id=SITE_A, stage=STAGE_DEMAND_REVIEW)
        assert resolved.limit.workdays == 2
        assert resolved.level == LEVEL_SITE_OVERRIDE
    finally:
        # 把造出来的重复行清掉，索引才能按原定义建回去。
        session.execute(text("DELETE FROM sla_rule WHERE id = :id"), {"id": old.id})
        session.execute(text(CREATE_SITE_INDEX))


def test_site_scope_requires_a_site_id(session) -> None:
    with pytest.raises(IntegrityError):
        make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=None, workdays=5)
    session.rollback()


def test_site_scope_rejects_a_default_rule_with_site_id(session) -> None:
    with pytest.raises(IntegrityError):
        make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="default", site_id=SITE_A, workdays=5)
    session.rollback()


def test_duplicate_active_site_rule_is_rejected(session) -> None:
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=5)
    with pytest.raises(IntegrityError):
        make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="site", site_id=SITE_A, workdays=4)
    session.rollback()


def test_duplicate_default_rule_is_rejected(session) -> None:
    make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="default", workdays=2)
    with pytest.raises(IntegrityError):
        make_rule(session, stage=STAGE_DEMAND_REVIEW, scope="default", workdays=3)
    session.rollback()


def test_only_one_of_the_two_limits_is_allowed(session) -> None:
    with pytest.raises(IntegrityError):
        make_rule(
            session, stage=STAGE_DEMAND_REVIEW, scope="default",
            workdays=2, calendar_days=5,
        )
    session.rollback()
