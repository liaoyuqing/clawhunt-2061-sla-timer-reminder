# 会员空间平台 · 商机流转五阶段 SLA 计时与超时提醒

本仓库实现工单 2061 的后端部分：给商机流转的五个阶段各挂一个计时项，算出截止时间，
再由一个每 30 分钟跑一次的扫描任务负责「快到期提醒」「已超时提醒」「超时满一个工作日升级」。

## 1. 五个阶段的时限口径

| 阶段 | 键值 | 时限 | 计时起点 |
| --- | --- | --- | --- |
| 需求发布 | `demand_review` | 1 个工作日 | 需求提交时刻 |
| AI 匹配审核 | `ai_match_review` | 2 个工作日 | 匹配批次完成时刻 |
| 员工跟进 | `staff_followup` | 3 个工作日 | 商机创建时刻 |
| 线下对接 | `offline_meeting` | 约定约见日过后 1 个工作日 | 约见日的 09:00 |
| 成交记录 | `deal_record` | 30 个自然日 | 约见日的 09:00 |

前四个阶段按工作日推进，第五个阶段按自然日推进——这是本单最容易做错的一处，
`app/sla.py` 的 `compute_due_at` 用两条分支分别处理，`tests/test_ac1_frozen_time.py` 用
2026-12-02 09:00 这个冻结点逐个钉住了五个到期时刻。

## 2. 工作日与工作小时的定义

- 工作日 = 周一至周五。**法定节假日与调休不参与计算**，见第 8 节的取舍说明。
- 可用时段 = 09:00–18:00，共 9 个工作小时；「截止前 4 个工作小时」按这个时段回退。
- 09:00 之前的时刻归属于上一个工作日：周一 08:30 算作上周五的延续。
- 时刻一律先换算到 `SLA_TZ`（默认 Asia/Shanghai）再按墙上时间运算，
  避免 timestamptz 被驱动按 UTC 返回后把 09:00 当成 01:00。

几个容易踩的例子（都写成了用例）：

- 周三 09:00 提交 + 3 个工作日 = 下周一 09:00，周末不计。
- 周五 09:00 提交 + 1 个工作日 = 下周一 09:00。
- 周一 09:00 到期，往前 4 个工作小时 = 上周五 14:00。
- 周四 15:30 完成匹配 + 2 个工作日 = 下周一 15:30，时分秒原样保留。

## 3. 表结构

四张表全部带 `org_id`、`site_id` 与 `created_at / created_by / updated_at / deleted_at` 四件套，
软删除只置 `deleted_at`，物理行永不删除。

- `sla_item`：一个实体在一个阶段上的一条计时项。
  唯一约束 `(org_id, site_id, entity_type, entity_id, stage)` 保证同一实体同一阶段只有一条。
  **`status` 是持久化列**（`String(16) NOT NULL`，默认 `on_time`），取值由 check 约束
  `ck_sla_item_status` 限定为 `on_time / due_soon / overdue`；建项时按「现在」算一次写入，
  之后每轮扫描重算并**回写同一行**，所以查表即得当前状态，不必重跑扫描。
  另建 `ix_sla_item_status_due (status, due_at)` 支持「按状态找快到期的项」。
- `sla_rule`：时限参数。`limit_workdays` 与 `limit_calendar_days` 二选一（check 约束强制），
  `scope` 为 `default`（全局默认）或 `site`（会所覆盖）。
- `sla_notification`：已发出的提醒。唯一约束 `(sla_item_id, kind, recipient_id)` 是
  「同一事项不重复发送」的库层保证。
- `sla_scan_run`：每轮扫描的台账，记 `scanned_count / notified_count / escalated_count`。

会所级覆盖的落法：`sla_rule` 只有一列 `site_id`，`default` 规则该列为空。
因为普通唯一约束对 NULL 不去重，这里用两个**部分唯一索引**分别约束：

```sql
CREATE UNIQUE INDEX uq_sla_rule_site_stage ON sla_rule (org_id, site_id, stage)
    WHERE scope = 'site' AND deleted_at IS NULL;
CREATE UNIQUE INDEX uq_sla_rule_default_stage ON sla_rule (org_id, stage)
    WHERE scope = 'default' AND deleted_at IS NULL;
```

## 4. 状态与提醒

状态三档，由「现在」和截止时间直接算出，不依赖上一轮扫描的结果；算完立刻写回
`sla_item.status`（同一行就地改写，不新增行），外部查询看到的永远是最近一轮扫描的结果：

| 状态 | 判定 |
| --- | --- |
| `on_time` | 现在 < 截止时间 − 4 个工作小时 |
| `due_soon` | 截止时间 − 4 个工作小时 ≤ 现在 ≤ 截止时间 |
| `overdue` | 现在 > 截止时间 |

扫描每 30 分钟一次，对每条未删除的计时项做三件事：

1. `due_soon` → 给负责人发一条 `due_soon` 提醒。
2. `overdue` → 给负责人发一条 `overdue` 提醒；同时把 `notified_at` 盖上首次提醒时刻。
3. `overdue` 且超时已满 1 个**工作日** → 给所属会所主管发一条 `escalate` 升级，`escalated_at` 记录时刻。

去重不是靠调用方记状态：`DbNotificationPort.send` 用 `ON CONFLICT DO NOTHING` 打向
`uq_sla_notification_once`，插入行数为 0 就表示这条提醒此前已经发过，调用方据此不再计数。
`tests/test_ac2_no_duplicate.py` 里既有「扫十次只有一条」的正向用例，也有一张去掉唯一约束的
影子表做反向对照——同样的三次投递在影子表里写出三行，证明拦住重复的是约束本身。

## 5. 运行方式

依赖安装与迁移：

```
pip install -r requirements.txt
$env:SLA_DB_HOST="db.internal.example"   # 其余变量见 .env.example
python -m alembic upgrade head
python scripts/seed_default_rules.py --org-id <org-uuid>
```

手动跑一轮扫描（`--now` 便于对账与复跑）：

```
python scripts/run_sla_scan.py --org-id <org-uuid> --now 2026-12-02T14:30:00+08:00
```

常驻服务：

```
uvicorn app.main:app --port 8000   # 监听地址按部署要求配置
```

扫描任务的调度器不在本仓库：由部署侧的定时器每 30 分钟调一次 `POST /sla/scan`，
或直接 `python scripts/run_sla_scan.py`。`SCAN_INTERVAL_MINUTES` 常量与
`SLA_SCAN_INTERVAL_SECONDS` 环境变量只用于校验与文档，不负责真的起定时器。

接口一览：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查，回显时区与扫描周期 |
| POST | `/sla/rules` | 新建时限规则（default / site） |
| GET | `/sla/rules` | 按组织列出规则 |
| POST | `/sla/items` | 建计时项并算出 `due_at` |
| GET | `/sla/items` | 按组织 / 会所 / 状态查计时项 |
| GET | `/sla/notifications` | 按计时项查已发提醒 |
| POST | `/sla/scan` | 扫一轮，返回四个计数 |

## 6. 测试

全部用例跑在真实 PostgreSQL 16 上：会话开始时重建 schema 并 `alembic upgrade head`，
因此测试同时验证了迁移脚本本身；用例之间清表，互不干扰。时刻全部由用例注入，
没有 `sleep`，也不读系统时钟。

```
python -m pytest -q
```

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_calendar_workday.py` | 工作日 / 工作小时基元的边界 |
| `tests/test_ac1_frozen_time.py` | AC1：五阶段截止时间 |
| `tests/test_ac2_no_duplicate.py` | AC2：重复扫描不重复发（含反向对照） |
| `tests/test_ac3_escalation.py` | AC3：超时满 1 个工作日升级 |
| `tests/test_ac4_site_override.py` | AC4：会所级覆盖 |
| `tests/test_scan.py` | 扫描范围、软删除跳过、台账 |
| `tests/test_migration.py` | 约束与索引真的建在库上 |
| `tests/test_api.py` | 接口校验与序列化 |
| `tests/test_sla_item_status.py` | status 落库与回写（直接读库断言，含非法值被 check 拒） |
| `tests/test_sop_compute_due.py` | S3-SOP compute_due 对接点（假 port 断言调用经过协议） |

运行日志见 `docs/checks/`：`pytest-full.log`（全量）、`demo-scan.log`（冻结时间与三轮扫描）、
`ac-states.log`（同一行 status 的改写过程）、`ac2-reverse.log`（去掉唯一约束即写多行）、
`alembic-roundtrip.log`（迁移可逆）。

## 7. 对接点

### 7.1 S3-SOP 的 `compute_due`

需求要求「工作日计算复用 S3-SOP 的 compute_due」，S3-SOP 尚未落地，因此在
`app/integrations/sop.py` 里先把对接点固定成协议 + 桩：

| 名字 | 角色 |
| --- | --- |
| `ComputeDuePort` | 唯一调用契约：`compute_due(*, stage, started_at, limit) -> datetime` |
| `StubSopComputeDue` | 默认桩，用 `app/calendar_workday.py` 顶替 S3-SOP，口径一致 |
| `DEFAULT_COMPUTE_DUE` | 全局默认注入点，`app/sla.py` 的 `compute_due_at` 在不传 `port` 时用它 |

建项与扫描只依赖协议：`compute_due_at(..., port=...)` 与 `create_sla_item(..., port=...)`
都能注入自定义实现。S3-SOP 落地后新增一个实现 `ComputeDuePort` 的类（本地实现或远程客户端），
在注入点替换即可，扫描、提醒与状态推进代码一行不用改。`tests/test_sop_compute_due.py`
用假 port 返回固定时刻，断言 `due_at` 确实来自 port 而不是绕过它自己算。

### 7.2 通知与收件人

通知不做真实投递，`app/notifications.py` 里 `NotificationPort` 是唯一入口，当前实现
`DbNotificationPort` 只把提醒落库。接真实 IM / 短信时新增一个实现类替换即可，扫描逻辑不用改。
负责人和会所主管的取值同理，`RecipientDirectory` 目前是 `StubRecipientDirectory`，
用 `uuid5` 从实体维度派生稳定 id——稳定是去重的前提，同一个计时项每次扫描必须算出同一个
`recipient_id`，否则唯一约束形同虚设。真实部署换成查组织架构的实现。

`StubRecipientDirectory` 只是本地桩：`uuid5` 只在桩内部用于稳定去重，派生结果不对外暴露、
不代表任何真实用户 id，也不参与鉴权。真实部署必须替换为查组织架构的 `RecipientDirectory`
实现（返回真实的负责人 / 会所主管 id），否则提醒不会落到真人身上。

## 8. 取舍与已知边界

- **不含法定节假日与调休**：只按周一至周五推进。中国的节假日安排逐年公布、还有调休，
  硬编码进代码会过期，正确做法是接入一张工作日日历表。本单交付不引入这张表，
  `app/calendar_workday.py` 里的 `is_business_day` 是唯一的判定口，
  后续接入日历只需要改这一个函数。
- **不处理跨时区**：单个部署按一个业务时区运行，`SLA_TZ` 全局生效。
- **升级只升一级**：升级给会所主管后不再继续往上，也不重复发送。
- **计时项关闭用软删除**：阶段完成时调用 `close_item` 置 `deleted_at`，不额外加 `completed_at`，
  保持四张表结构与平台约定一致；关闭后扫描不再看它，但历史提醒与状态仍在行上可查。
