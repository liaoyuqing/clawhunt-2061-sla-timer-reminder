"""外部系统对接层。

本包只放「依赖其他工单/外部系统」的端口与桩，领域逻辑仍留在 app 下：
- app.integrations.sop：S3-SOP 的 compute_due 对接点（协议 + 本地桩）
"""