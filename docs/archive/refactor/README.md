# Qt6 PartContext 重构归档

> 本目录保存 Qt6 查询、设计树定位和 PartContext 统一架构在施工期形成的临时
> 授权、评审、交接与逐日验证记录。归档内容只用于追溯，不覆盖现行
> [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md)、
> [`BUSINESS_REQUIREMENTS.md`](../../BUSINESS_REQUIREMENTS.md) 和
> [`IMPLEMENTATION.md`](../../IMPLEMENTATION.md)。

## 归档范围

- 2026-12-10 预览分支的一次性重写授权及其终止条件；
- PartContext、DesignPath、DesignTreeStore 和统一 Locator 的评审与施工规范；
- 重构阶段按日期追加的交接记录和验证记录；
- 已被稳定性补强取代、但仍可解释设计取舍的现场性能与问题诊断。

## 索引

| 文档 | 内容 |
| --- | --- |
| [2026-12-10_preview_rewrite_gate.md](2026-12-10_preview_rewrite_gate.md) | 旧的一次性重构授权；明确已失效，不得作为当前整体重写依据 |
| [2026-12-11_handoff_history.md](2026-12-11_handoff_history.md) | 文档治理前的完整 HANDOFF，含 preview.29～preview.41 与历史验收上下文 |
| [2026-12-11_validation_history.md](2026-12-11_validation_history.md) | 文档治理前的完整 VALIDATION，含按日期累计的离线、现场和构建记录 |
| [全面评审](../review/2026-12-10_PartContext_全面评审.md) | 重构前的问题盘点与总体评审 |
| [一次性迁移建议](../review/2026-12-10_PartContext_一次性迁移建议.md) | 当时关于一次性迁移的施工建议 |
| [整合施工规范](../review/2026-12-10_PartContext_施工规范_整合最新版.md) | 审核后的目标模块、状态和缓存约束 |
| [二次深入评审](../review/2026-12-10_PartContext_施工补充规范_二次深入评审.md) | 对施工规范的补充与风险复核 |

## 提交与追溯

- `06bb619`：建立统一 PartContext、DesignPath 与 DesignTreeStore 基础架构。
- `4d3beff`：完成审核问题收口。
- `ead5e94`：post-refactor hardening。
- `92c8674`：修复设计树定位性能。
- `08dad7d..b553214`：现场问题修复、Locator 单一入口、目录对象缓存与搜索分页。

当前行为判断顺序始终是：现行架构约束和业务规则优先；本文档只帮助理解这些
规则为何形成，不能替代现行验证结果或恢复已废除的施工口径。
