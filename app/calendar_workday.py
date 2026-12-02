"""工作日 / 工作小时计算。

口径与 S3-SOP 的 compute_due 保持一致，本仓库自实现一份（不依赖其他工单的代码）。

口径定义（README 与交付正文同步写明）：
1. 工作日 = 周一至周五；**不处理法定节假日**（本单没有节假日日历，节假日顺延由业务侧
   通过 sla_rule 覆盖时限解决）。
2. 一个工作日的起算时刻是 09:00：当天 09:00 之前的时刻仍然归属上一个工作日，
   所以「周一 09:00 之前」算作上一个工作日的尾巴。
3. 每个工作日的可用工作时段是 09:00-18:00，合计 9 个工作小时。
4. 「加 N 个工作日」保留起算时刻的时分秒，遇到周末顺延到下一个工作日；
   「减 N 个工作小时」只在工作时段内扣减，跨日时回退到上一个工作日的 18:00 继续扣减。
5. 第五阶段用自然日（30 天），与工作日语义无关。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo

BUSINESS_DAY_START_HOUR = 9
BUSINESS_DAY_END_HOUR = 18
WORKING_HOURS_PER_DAY = BUSINESS_DAY_END_HOUR - BUSINESS_DAY_START_HOUR


def is_business_day(day: date) -> bool:
    """周一至周五为工作日。"""
    return day.weekday() < 5


def previous_business_day(day: date) -> date:
    """严格早于 day 的最近一个工作日。"""
    cursor = day - timedelta(days=1)
    while not is_business_day(cursor):
        cursor -= timedelta(days=1)
    return cursor


def next_business_day(day: date) -> date:
    """严格晚于 day 的最近一个工作日。"""
    cursor = day + timedelta(days=1)
    while not is_business_day(cursor):
        cursor += timedelta(days=1)
    return cursor


def business_day_start(day: date, tz: tzinfo | None = None) -> datetime:
    """工作日起点 09:00。"""
    return datetime.combine(day, time(BUSINESS_DAY_START_HOUR, 0), tzinfo=tz)


def business_day_end(day: date, tz: tzinfo | None = None) -> datetime:
    """工作日终点 18:00。"""
    return datetime.combine(day, time(BUSINESS_DAY_END_HOUR, 0), tzinfo=tz)


def owning_business_day(moment: datetime) -> date:
    """返回时刻 moment 归属的工作日。

    09:00 之前的时刻仍属于上一个工作日（周一 09:00 之前算上个工作日）；
    周末的任意时刻都归属最近一个工作日。
    """
    day = moment.date()
    if is_business_day(day) and moment.timetz().replace(tzinfo=None) >= time(BUSINESS_DAY_START_HOUR, 0):
        return day
    return previous_business_day(day)


def add_workdays(moment: datetime, days: int) -> datetime:
    """加 N 个工作日，保留时分秒；周末顺延。days 为 0 时原样返回。"""
    if days == 0:
        return moment
    step = 1 if days > 0 else -1
    remaining = abs(days)
    cursor = moment.date()
    while remaining:
        cursor = cursor + timedelta(days=step)
        if is_business_day(cursor):
            remaining -= 1
    return moment.replace(year=cursor.year, month=cursor.month, day=cursor.day)


def subtract_working_hours(moment: datetime, hours: float) -> datetime:
    """在工作时间轴上往前推 hours 个工作小时。

    只消耗工作时段 09:00-18:00 的时间；越过工作日边界时回退到上一个工作日的 18:00。
    """
    remaining = timedelta(hours=hours)
    cursor = moment
    while remaining > timedelta(0):
        day = owning_business_day(cursor)
        window_start = business_day_start(day, cursor.tzinfo)
        window_end = business_day_end(day, cursor.tzinfo)
        if window_start <= cursor <= window_end:
            available = cursor - window_start
            if available >= remaining:
                return cursor - remaining
            remaining -= available
        else:
            available = window_end - window_start
            if available >= remaining:
                return window_end - remaining
            remaining -= available
        cursor = business_day_end(previous_business_day(day), cursor.tzinfo)
    return cursor


def add_calendar_days(moment: datetime, days: int) -> datetime:
    """加 N 个自然日（第五阶段成交记录用）。"""
    return moment + timedelta(days=days)