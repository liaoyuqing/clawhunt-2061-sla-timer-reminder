"""工作日 / 工作小时基元的边界测试（不连库）。

五个阶段的截止时间都建立在这几个函数上，先把它们钉死，AC1 才有意义。
"""
from __future__ import annotations

from datetime import date

from app.calendar_workday import (
    add_calendar_days,
    add_workdays,
    business_day_start,
    is_business_day,
    next_business_day,
    owning_business_day,
    previous_business_day,
    subtract_working_hours,
)
from tests.support import dt


def test_wednesday_is_business_day() -> None:
    assert is_business_day(date(2026, 12, 2)) is True


def test_saturday_is_not_business_day() -> None:
    assert is_business_day(date(2026, 12, 5)) is False


def test_sunday_is_not_business_day() -> None:
    assert is_business_day(date(2026, 12, 6)) is False


def test_previous_business_day_from_monday_is_friday() -> None:
    assert previous_business_day(date(2026, 12, 7)) == date(2026, 12, 4)


def test_next_business_day_from_friday_is_monday() -> None:
    assert next_business_day(date(2026, 12, 4)) == date(2026, 12, 7)


def test_owning_business_day_before_nine_belongs_to_previous_day() -> None:
    """周一 08:30 仍归属上一个工作日（周五）。"""
    assert owning_business_day(dt("2026-12-07 08:30")) == date(2026, 12, 4)


def test_owning_business_day_at_nine_belongs_to_same_day() -> None:
    assert owning_business_day(dt("2026-12-07 09:00")) == date(2026, 12, 7)


def test_owning_business_day_on_saturday_belongs_to_friday() -> None:
    assert owning_business_day(dt("2026-12-05 14:00")) == date(2026, 12, 4)


def test_business_day_start_is_nine() -> None:
    assert business_day_start(date(2026, 12, 2), dt("2026-12-02 09:00").tzinfo) == dt("2026-12-02 09:00")


def test_add_workdays_one_steps_to_thursday() -> None:
    assert add_workdays(dt("2026-12-02 09:00"), 1) == dt("2026-12-03 09:00")


def test_add_workdays_three_crosses_the_weekend() -> None:
    """周三 + 3 个工作日 = 下周一，周末不计。"""
    assert add_workdays(dt("2026-12-02 09:00"), 3) == dt("2026-12-07 09:00")


def test_add_workdays_from_friday_lands_on_monday() -> None:
    assert add_workdays(dt("2026-12-04 09:00"), 1) == dt("2026-12-07 09:00")


def test_add_workdays_zero_is_identity() -> None:
    moment = dt("2026-12-05 15:30")
    assert add_workdays(moment, 0) == moment


def test_add_workdays_keeps_wall_clock_time() -> None:
    assert add_workdays(dt("2026-12-02 15:30"), 2) == dt("2026-12-04 15:30")


def test_subtract_working_hours_within_the_same_day() -> None:
    assert subtract_working_hours(dt("2026-12-03 15:00"), 4) == dt("2026-12-03 11:00")


def test_subtract_working_hours_crosses_to_previous_day() -> None:
    """09:00 往前 4 个工作小时要退到前一天的 14:00。"""
    assert subtract_working_hours(dt("2026-12-03 09:00"), 4) == dt("2026-12-02 14:00")


def test_subtract_working_hours_crosses_the_weekend() -> None:
    """周一 09:00 往前 4 个工作日小时要退到周五 14:00。"""
    assert subtract_working_hours(dt("2026-12-07 09:00"), 4) == dt("2026-12-04 14:00")


def test_add_calendar_days_counts_weekends() -> None:
    assert add_calendar_days(dt("2026-12-03 09:00"), 30) == dt("2027-01-02 09:00")
