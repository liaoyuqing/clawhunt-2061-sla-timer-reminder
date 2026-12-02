"""S3-SOP `compute_due` 的对接点。

需求原文要求「工作日计算复用 S3-SOP 的 compute_due」「依赖 S3-SOP（可先用接口桩或 mock）」。
S3-SOP 尚未落地，本模块把对接点固定成三个东西：

1. `ComputeDuePort`：唯一调用契约，`compute_due(stage, started_at, limit) -> datetime`。
   建项与扫描只依赖这个协议，不依赖任何具体实现。
2. `StubSopComputeDue`：默认桩，用本仓库 app/calendar_workday.py 的 add_workdays /
   add_calendar_days 顶替 S3-SOP 的实现，口径与需求一致（前四阶段工作日、第五阶段自然日）。
3. `DEFAULT_COMPUTE_DUE`：app/sla.py 的全局默认注入点。

替换方式：S3-SOP 落地后新增一个实现 ComputeDuePort 的类（本地实现或远程客户端），
把 `app/sla.py` 里 `compute_due_at(..., port=...)` 的传入值换成它即可；
`create_sla_item(session, ..., port=...)` 已经把这个参数透传下来，调度与扫描代码一行不用改。
"""
from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from ..calendar_workday import add_calendar_days, add_workdays
from ..constants import Limit


class ComputeDueError(ValueError):
    """时限既没有 workdays 也没有 calendar_days。"""


@runtime_checkable
class ComputeDuePort(Protocol):
    """S3-SOP 的 compute_due 契约：给阶段、起点、时限，返回截止时间。"""

    def compute_due(self, *, stage: str, started_at: datetime, limit: Limit) -> datetime:
        ...


class StubSopComputeDue:
    """S3-SOP 落地前的本地桩：用本仓库的工作日基元算出与 S3-SOP 同口径的截止时间。

    这是**默认实现**，不是第三方服务；扫描与建项只认 ComputeDuePort，换实现不影响调用方。
    """

    def compute_due(self, *, stage: str, started_at: datetime, limit: Limit) -> datetime:
        if limit.workdays is not None:
            return add_workdays(started_at, limit.workdays)
        if limit.calendar_days is not None:
            return add_calendar_days(started_at, limit.calendar_days)
        raise ComputeDueError(f"阶段 {stage} 的时限既没有 workdays 也没有 calendar_days")


DEFAULT_COMPUTE_DUE: ComputeDuePort = StubSopComputeDue()