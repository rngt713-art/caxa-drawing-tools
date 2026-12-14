# 项目交接（HANDOFF）

> 当前快照日期：2026-12-14。开始修改查询、设计树、helper 或上传写链路前，
> 先读 [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)、
> [`BUSINESS_REQUIREMENTS.md`](BUSINESS_REQUIREMENTS.md)、
> [`IMPLEMENTATION.md`](IMPLEMENTATION.md)；涉及 C# helper 时加读
> [`CAXA_INTERNALS.md`](CAXA_INTERNALS.md)。

## 当前状态

- 正式 GitHub Release 仍为 `v1.3.3`。
- 当前维护分支为 `feat/qt6-frontend`，代码基线
  `b5532148bfebb92abe33b1376575be3f94d329d7`
  （`fix(query): paginate multi-result part search`）。
- Qt6 查询、设计树和 PartContext 统一架构已完成，现已进入稳定维护阶段。
  当前约束见 [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)。
- 当前测试包为 `v1.4.0-qt6-preview.47`，包含搜索分页、统一
  `DesignTreeLocator.locate()` 入口、搜索 `PartContext` 复用、空缓存逐级加载
  ProductFolder 对象缓存、顶层 canonical folder 重解析，以及预检/上传的
  有界 Product 复核。
- 本轮修复了“填写新品名后再次预检仍扫描全量 Product 索引”和预检后无法按
  已确认锚点定位的问题，以及单图升版两个 CAXA 对话框未自动确认的问题。
  preview.47 还修复了上传锚点复核把上传设置 `ip/port` 直接传给查询服务
  `server_ip/server_port` 入口的问题；周五增加的预检 settings 快照回退已撤销。
- **2026-12-14 批量上传第 9 张起变慢诊断与优化（已合入最新 `caxa_helper.exe`，待打包下一预览版并在工作机小批复测）**：
  - `CAXA-诊断包-20261214_165814.zip`（任务 `T20261214165156-a93a8c`，12 张有效图总耗时 `4m09s`）实证：12 张 PDF 上传合计仅 `34.5s`、6 条借用建链 + 回读仅 `3s`，但第 7~12 张新建 `04.*` 组件挂接大父级（`04.06` 322 子项 `18.4s`、`04.08` 463 子项 `27.1s`、`04.10` 452 子项 `27.3s`、`04.13` 1,164 子项 `67.2s`、`04.19` `19.6s`、`04.22` `39.6s`）合计耗时 `199.2s`（约 **`58 ms/子件`**），根因是 [`app/caxa/caxa_helper/caxa_helper.cs`](../app/caxa/caxa_helper/caxa_helper.cs) `CmdLinkPartCore` 调用 `FindPart2PartChild()` 对父节点枚举全量 `parent.Children(null)`。
  - 已实现并重编：新增 `TryFindPart2PartLinkByChildQuery()`，在 `CmdLinkPartCore` 建链前查重与 `LinkSubPart` 异常恢复时优先走子件侧权威 EAP 查询 `ObjectStore.NewQuery()`（`QueriedClassID=1037`、`QueryRoleB` 匹配 `child.IdentityNo`，严格校验 `RoleAObject.ObjectId == parentId && RoleBObject.ObjectId == childId` 与 `reference`），仅当子件查询不可用或字段无法解析时回退 `FindPart2PartChild()`，并将失败安全语义（不可读端点抛异常阻断重复插入）完整保留。[`tests/test_helper_link_readback.py`](../tests/test_helper_link_readback.py) 已补充 O(1) 离线回归。
- 查询页主搜索和设计树逻辑没有修改。用户已完整真机测试查询页；除“借用粘贴”
  和“为此图纸升版”外，其余部分均通过。“借用粘贴”继续待验收；“为此图纸升版”
  已完成升版，但弹窗自动确认问题仍需用 preview.47 真机复测。

## 当前验证与工件

- 最新离线基线：`443` 项单元测试（`skipped=2`）、`4` 套外部验收共 `79` 项、
  `compileall` 通过（`caxa_helper.exe` 已按 O(1) 建链查重优化重编，需重打 Qt 预览包后真机验证大父级挂接耗时）。
- helper 源码 SHA-256：
  `1d5772878cc65fa634f01c141a42a9cfa2da96acea7a3cd131e6ba77b69b0a07`
- helper EXE SHA-256：
  `34038002d2f4f758298ee43608916d1b11005a9adace06e6744d6e23a11e85aa`
- 上一预览包 preview.47 EXE SHA-256（不含本次 helper 性能优化）：
  `7d3650bdc953e1527471cf8013f2f3a6ec515cbe70c636b502c783de7e34d6c0`
- preview.47 ZIP：
  `outputs/CAXA-Qt6-preview.47-上传连接参数修复版.zip`
  SHA-256 `8beef3c33952debc03cde8f77108c4a00403424b1d7a905f1989e27cd1ce9451`
- 本机真实 CAXA 只读探针已完成：预热后空缓存目标查询约 `0.77–0.80s`；
  OF 系列目录展开约 `10–17ms`；`V1` 的 `366` 项结果可按 `100` 项/页翻看。
- `03.NA.050200-T01` 下 5 个借用子项在不传例外上下文时全部通过公共重解析定位。
  重复读取同一父件 `children` 10 次结果完全相同，失败不在服务端返回差异，而在
  顶层 `NA系列` canonical 路径被错误地要求必须包含 `/`。
- 真实上传 `P03.HT.HSG10-37.pdf` 已完成：Product `2056`
  `03.HT.HSG10-37 / HSG10-37`，目录 `HT合同特殊`，整机 Part `44808`，
  CappDocument `15477`；“审核打印”流程实例 `16517` 已运行。
- 创建后的同目标预检约 `3.9s`；预检和写前 Product 复核均不再加载
  `1727` 个 Product 的全量索引。
- 单图升版日志已确认旧包使用 `auto_confirm=yes`，helper 实际记录
  `auto=False / allow_dup=False`，导致导入确认和重复对象框都需手工点击。
  preview.46 改为 `append_iteration`，并把用户明确选择的升版意图作为允许追加
  版次的证据；待真机复测弹窗自动处理。

详细验证和现场矩阵见 [`VALIDATION.md`](VALIDATION.md)，构建与验收步骤见
[`BUILD_AND_TEST.md`](BUILD_AND_TEST.md)。

## 下一验证事项

1. 按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4.4 完成工作机 `U0–U33`
   现场验收，重点是连续切换、取消后重查、空缓存定位、搜索结果分页、
   上传锚点和跨账号缓存隔离。
2. 查询页“借用粘贴”仍需单独真机验收。“为此图纸升版”的弹窗自动确认已修复，
   待用 preview.47 真机复测。
3. 复测 helper 瞬态错误 `"行为传播执行被终止"` 触发的会话重建与
   `session_generation` 失效；旧结果不得覆盖新会话或新请求。
4. 在业务现场完成上传页设计树的连续操作验收，确认定位后父级兄弟
   集合完整、上传计划 overlay 不写入基础缓存。
5. 使用小批图验证上传、关系写入和流程发起。涉及真实 CAXA 写入前必须由
   操作员明确安排测试范围；待核实任务不得重传。
6. 业务现场验证通过后，再决定 Qt6 预览版合并与正式发版。发版必须重新构建
   工件、校验指纹并完成签名/分发方案评审。

## 不可破坏的边界

- 所有定位经公共 `DesignTreeLocator.locate()`；页面不得自行组合搜索、父链、
  Product 根和 children 查询，也不得选择“快速/慢速”策略。
- `part_id` 是账号内 Part 主键；图号用于搜索、显示和一致性校验。
- 无法证明唯一路径时返回 `AMBIGUOUS` 或 `INCOMPLETE`，不得静默取
  `folder_paths[0]`、`products[0]` 或第一个候选。
- 预检种入的目录、Product 和整机 Part 是 stale/partial 展示与锚点，不是完整
  现网快照。
- 查询允许代码内固定只读 SQL；上传、创建、关系写入、流程写入、写前权威查重
  和写后权威回读只走 EAP SDK。
- 上传计划节点、关系 overlay 和菜单状态归上传页所有，不得写入基础设计树缓存。

## 历史记录

重构施工期授权、评审、逐日交接和逐日验证已移至
[`archive/refactor/`](archive/refactor/README.md)。归档只用于追溯，不覆盖
当前架构约束、业务规则和验证结果。
