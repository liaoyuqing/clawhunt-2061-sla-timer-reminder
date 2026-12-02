"""五个阶段的计时起点推导。

上游业务表由其他工单负责，本仓库不建它们的表；这里只定义「从一份实体快照里取哪个字段
作为 started_at」。调用方把上游实体以 dict 形式传进来，本模块负责取值与归一化，
这样阶段语义集中在一处，接入上游时只改这一个文件。

归一化约定：
- demand_review / ai_match_review / staff_followup 直接沿用上游事件时刻，保留时分秒。
- offline_meeting / deal_record 以「约见日」为基准，统一归一化到当天 09:00，
  这样 30 个自然日的到期时刻是稳定的，不随约见的具体钟点抖动。
"""
from __future__ import annotations

from datetime import datetime

from .calendar_workday import business_day_start, owning_business_day
from .constants import (
    ENTITY_TYPE_DEMAND_ITEM,
    ENTITY_TYPE_DEAL,
    ENTITY_TYPE_MATCH_BATCH,
    ENTITY_TYPE_MEETING,
    ENTITY_TYPE_OPPORTUNITY,
    STAGE_AI_MATCH_REVIEW,
    STAGE_DEAL_RECORD,
    STAGE_DEMAND_REVIEW,
    STAGE_OFFLINE_MEETING,
    STAGE_STAFF_FOLLOWUP,
)


class StageInputError(ValueError):
    """上游快照缺少计时起点字段。"""


def _require(payload: dict, key: str) -> datetime:
    value = payload.get(key)
    if not isinstance(value, datetime):
        raise StageInputError(f"上游快照缺少 datetime 字段 {key}")
    return value


def meeting_based_start(payload: dict) -> datetime:
    """约见类阶段的起点：约见日当天 09:00。"""
    moment = _require(payload, "meeting_date")
    return business_day_start(owning_business_day(moment), moment.tzinfo)


def started_at_for(stage: str, payload: dict) -> datetime:
    """按阶段从上游快照取计时起点。"""
    if stage == STAGE_DEMAND_REVIEW:
        return _require(payload, "submitted_at")
    if stage == STAGE_AI_MATCH_REVIEW:
        return _require(payload, "batch_completed_at")
    if stage == STAGE_STAFF_FOLLOWUP:
        return _require(payload, "opportunity_created_at")
    if stage in (STAGE_OFFLINE_MEETING, STAGE_DEAL_RECORD):
        return meeting_based_start(payload)
    raise StageInputError(f"未知阶段 {stage}")


STAGE_SOURCE_FIELDS: dict[str, str] = {
    STAGE_DEMAND_REVIEW: "submitted_at",
    STAGE_AI_MATCH_REVIEW: "batch_completed_at",
    STAGE_STAFF_FOLLOWUP: "opportunity_created_at",
    STAGE_OFFLINE_MEETING: "meeting_date",
    STAGE_DEAL_RECORD: "meeting_date",
}

ENTITY_TYPE_BY_STAGE_SOURCE: dict[str, str] = {
    STAGE_DEMAND_REVIEW: ENTITY_TYPE_DEMAND_ITEM,
    STAGE_AI_MATCH_REVIEW: ENTITY_TYPE_MATCH_BATCH,
    STAGE_STAFF_FOLLOWUP: ENTITY_TYPE_OPPORTUNITY,
    STAGE_OFFLINE_MEETING: ENTITY_TYPE_MEETING,
    STAGE_DEAL_RECORD: ENTITY_TYPE_DEAL,
}
