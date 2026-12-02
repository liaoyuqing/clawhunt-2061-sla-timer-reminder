"""会员空间平台 · 商机流转五阶段 SLA 计时与超时提醒。

模块划分：
- app.config：运行期配置（全部来自环境变量）
- app.models：sla_item / sla_rule / sla_notification / sla_scan_run 四张表
- app.calendar_workday：工作日与工作小时计算（与 S3-SOP 的 compute_due 同口径）
- app.integrations.sop：S3-SOP compute_due 的对接点（ComputeDuePort 协议 + StubSopComputeDue 桩）
- app.sla：截止时间计算（经 compute_due 端口）、状态推进、扫描与提醒派发
- app.notifications：通知接口桩与投递台账
- app.api：FastAPI 接入层
"""

__version__ = "1.0.0"