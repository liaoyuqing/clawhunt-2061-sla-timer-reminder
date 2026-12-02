"""五阶段 SLA 的领域常量。

把这些值集中在一处，模型层的 CHECK 约束、迁移、扫描任务和测试共用同一份定义，
避免枚举值在四个地方各写一遍后漂移。
"""
from __future__ import annotations

from dataclasses import dataclass

# ---- 实体类型 ----
ENTITY_TYPE_DEMAND_ITEM = "demand_item"
ENTITY_TYPE_MATCH_BATCH = "match_batch"
ENTITY_TYPE_OPPORTUNITY = "opportunity"
ENTITY_TYPE_MEETING = "meeting"
ENTITY_TYPE_DEAL = "deal"

ENTITY_TYPES: tuple[str, ...] = (
    ENTITY_TYPE_DEMAND_ITEM,
    ENTITY_TYPE_MATCH_BATCH,
    ENTITY_TYPE_OPPORTUNITY,
    ENTITY_TYPE_MEETING,
    ENTITY_TYPE_DEAL,
)

# ---- 五个阶段 ----
STAGE_DEMAND_REVIEW = "demand_review"
STAGE_AI_MATCH_REVIEW = "ai_match_review"
STAGE_STAFF_FOLLOWUP = "staff_followup"
STAGE_OFFLINE_MEETING = "offline_meeting"
STAGE_DEAL_RECORD = "deal_record"

STAGES: tuple[str, ...] = (
    STAGE_DEMAND_REVIEW,
    STAGE_AI_MATCH_REVIEW,
    STAGE_STAFF_FOLLOWUP,
    STAGE_OFFLINE_MEETING,
    STAGE_DEAL_RECORD,
)

STAGE_LABELS: dict[str, str] = {
    STAGE_DEMAND_REVIEW: "需求发布",
    STAGE_AI_MATCH_REVIEW: "AI 匹配",
    STAGE_STAFF_FOLLOWUP: "员工跟进",
    STAGE_OFFLINE_MEETING: "线下对接",
    STAGE_DEAL_RECORD: "成交记录",
}

# 每个阶段只对一种实体生效，创建 sla_item 时据此校验。
STAGE_ENTITY_TYPES: dict[str, str] = {
    STAGE_DEMAND_REVIEW: ENTITY_TYPE_DEMAND_ITEM,
    STAGE_AI_MATCH_REVIEW: ENTITY_TYPE_MATCH_BATCH,
    STAGE_STAFF_FOLLOWUP: ENTITY_TYPE_OPPORTUNITY,
    STAGE_OFFLINE_MEETING: ENTITY_TYPE_MEETING,
    STAGE_DEAL_RECORD: ENTITY_TYPE_DEAL,
}

# 前四阶段走工作日，第五阶段走自然日。
STAGE_TIME_BASIS: dict[str, str] = {
    STAGE_DEMAND_REVIEW: "workday",
    STAGE_AI_MATCH_REVIEW: "workday",
    STAGE_STAFF_FOLLOWUP: "workday",
    STAGE_OFFLINE_MEETING: "workday",
    STAGE_DEAL_RECORD: "calendar_day",
}

# ---- 状态 ----
STATUS_ON_TIME = "on_time"
STATUS_DUE_SOON = "due_soon"
STATUS_OVERDUE = "overdue"
STATUSES: tuple[str, ...] = (STATUS_ON_TIME, STATUS_DUE_SOON, STATUS_OVERDUE)

# ---- 通知 ----
KIND_DUE_SOON = "due_soon"
KIND_OVERDUE = "overdue"
KIND_ESCALATE = "escalate"
NOTIFICATION_KINDS: tuple[str, ...] = (KIND_DUE_SOON, KIND_OVERDUE, KIND_ESCALATE)

ROLE_OWNER = "owner"
ROLE_SITE_MANAGER = "site_manager"
RECIPIENT_ROLES: tuple[str, ...] = (ROLE_OWNER, ROLE_SITE_MANAGER)

# ---- 规则 ----
SCOPE_DEFAULT = "default"
SCOPE_SITE = "site"
RULE_SCOPES: tuple[str, ...] = (SCOPE_DEFAULT, SCOPE_SITE)

LEVEL_DEFAULT = "default"
LEVEL_SITE_OVERRIDE = "site_override"
LEVELS: tuple[str, ...] = (LEVEL_DEFAULT, LEVEL_SITE_OVERRIDE)


@dataclass(frozen=True)
class Limit:
    """一条时限：工作日与自然日二选一。"""

    workdays: int | None = None
    calendar_days: int | None = None

    def __post_init__(self) -> None:
        if (self.workdays is None) == (self.calendar_days is None):
            raise ValueError("时限必须且只能给定 workdays 或 calendar_days 其中之一")
        value = self.workdays if self.workdays is not None else self.calendar_days
        if value is None or value <= 0:
            raise ValueError("时限必须为正整数")


# 内置默认时限。DB 里没有对应 sla_rule 时用它兜底，保证功能可用且口径唯一。
BUILTIN_DEFAULT_LIMITS: dict[str, Limit] = {
    STAGE_DEMAND_REVIEW: Limit(workdays=1),
    STAGE_AI_MATCH_REVIEW: Limit(workdays=2),
    STAGE_STAFF_FOLLOWUP: Limit(workdays=3),
    STAGE_OFFLINE_MEETING: Limit(workdays=1),
    STAGE_DEAL_RECORD: Limit(calendar_days=30),
}

# 截止前多少个工作小时开始提醒负责人。
DUE_SOON_WORKING_HOURS = 4

# 超时多少个工作日之后升级会所主管。
ESCALATION_WORKDAYS = 1
