# 项目交接（HANDOFF）

> 当前快照日期：2026-12-23。开始修改查询、设计树、helper 或上传写链路前，
> 先读 [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)、
> [`BUSINESS_REQUIREMENTS.md`](BUSINESS_REQUIREMENTS.md)、
> [`IMPLEMENTATION.md`](IMPLEMENTATION.md)；涉及 C# helper 时加读
> [`CAXA_INTERNALS.md`](CAXA_INTERNALS.md)。
>
> **3 行速览（方便 `/compact` 或换窗恢复）**
> - **当前目标**：完成 `main @ ba2bec4` 审查确认的 3 项实用问题修复与 `CORE_MODULES` 补录；已完成修改、补齐单测、通过离线验证并提交推送至 `main`，未改 C# helper、未构建 Release。
> - **已修复问题**：`ensure_part_name` 保留 `result=exc.result`（`uncertain=True` 不再丢失）、内联补填 03 整机零件名保留未上传项 `prechecked`/`planned_parent_*` 锚点并实时刷新计划节点名、DPAPI 密码解密失败封堵右侧设计树/复用查询/单图升版旁路、`CORE_MODULES` 补录 3 个拆分模块。
> - **下一步恢复动作**：真机复测 2026-12-22 维护修复及本轮修改后再决定是否升版本发版。

## 当前状态

- **2026-12-23 维护提交审查与修复（基于 `ba2bec4`，覆盖 `55a61c9` + `ba2bec4`，已提交并推送至 `main`）**：
  - 本地仓库已切回 `main` 并快进至 `origin/main`（`ba2bec4`）；保留本地 `feat/qt6-frontend` 分支未删。本轮仅改动 Python 代码、测试和 `docs/HANDOFF.md`，未改 C# helper、未重建 EXE/发版。
  - **架构约束结论**：整体严格遵守 [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)。`ensure_part_name` 保持 EAP 写边界且未加入 `READ_COMMANDS`；借用子件定位保持经公共 `DesignTreeLocator.locate()`；仅工艺文档 03 计划节点完全收口在 [`app/qt_ui/upload_plan_overlay.py`](../app/qt_ui/upload_plan_overlay.py)，不污染基础缓存；COM 注册沿用设备标记信任约定。
  - **已修复并补齐回归的 3 项实用问题 + 1 项守卫补录**：
    1. **[重要 / 写安全]** [`app/caxa/uploader.py`](../app/caxa/uploader.py) `ensure_part_name()` 重抛 `CaxaError` 时补传 `result=exc.result`，保留 C# `CmdEnsurePartName` `WriteError` 返回的 `uncertain=True`。
    2. **[中等 / 交互与锚点]** [`app/qt_ui/upload_page.py`](../app/qt_ui/upload_page.py) `_on_inline_machine_part_committed()` 仅对 `ITEM_DONE` 或含 `drawing_id` 的条目调用 `invalidate_item()`，保留未上传项的 `prechecked` 与 `planned_parent_*` 锚点，并同步更新 `_last_precheck_info["machine_products"]` 中未锁定/未建 Part 的 `effective_machine_part_name` 与 `machine_part_name_required`；[`app/qt_ui/upload_plan_overlay.py`](../app/qt_ui/upload_plan_overlay.py) 合成仅工艺文档 `03.*` 计划 Part 节点时优先读取条目上最新的 `machine_part_name`。
    3. **[中等 / 体验]** DPAPI 密码解密失败时，[`app/qt_ui/upload_page.py`](../app/qt_ui/upload_page.py) `current_connection_settings()` 仅在失败态附带 `"password_decrypt_failed": True`（用户输入密码触发 `textEdited` 后清除），`current_upgrade_config()` 抛 `ui_logic.SettingsError`；[`app/qt_ui/upload_design_tree.py`](../app/qt_ui/upload_design_tree.py) `_query_settings()` 与 [`app/qt_ui/query_page.py`](../app/qt_ui/query_page.py) `_read_upload_connection_settings()` / `_settings()`（复用模式）均拦截至 `QueryServiceError`，不再拿空密码发登录请求。
    4. **[低 / 架构守卫]** [`tests/test_architecture_guards.py`](../tests/test_architecture_guards.py) 的 `CORE_MODULES` 补录 `app/query_errors.py`、`app/document_preview_service.py`、`app/drawing_export_service.py`。
  - **验证结果**：`test_architecture_guards.py` `4/4` 通过（0.424s）、`test_uploader_rules.py` `84/84` 通过（0.645s）、`test_upload_design_tree_regressions.py` `25/25` 通过（1.291s）；全量离线单测 `503` 项中 `500` 通过、`2` 跳过、`1` 失败（仅新加测试 `test_inline_machine_part_commit_preserves_precheck_anchors_and_invalidates_done` 的夹具文件名格式问题），修正夹具文件名后复跑 `test_qt_frontend.py` **`32/32` 全部通过（14.127s）**；`compileall` 与 `git diff --check` 均通过。
- **2026-12-22 维护修复（基线已合入 `main`，`feat/qt6-frontend` 已删除；版本号
  仍为 1.4.1，未发布新 Release）**：
  - 恢复环境后补齐 `PlmComApi.dll` 自动注册：从 COM 注册项、卸载信息和标准
    安装目录定位 x86 DLL，注入真实 EAP/CAXABOM/CAXAEDM PATH，支持
    `CAXA_FORCE_PLM_REGISTRATION=1` 真正强制重注并做注册后 COM 激活校验；
    设备标记仍按原约定信任，不改为每次上传探测。
  - `config.get_password_status()` 区分空密码与 DPAPI 解密失败；解不开的旧
    密文不再被静默覆盖为空，界面要求重新输入。空密码导致服务端拒绝时会追加
    明确提示。
  - 03 整机名称与上传树：上传端不读取 PDF 标题栏。有 03 整机图时，整机图行
    自身是整机 Part 父节点，组件图与工艺文档同为其直接下级；只有工艺文档时
    才显示虚拟整机零件层。虚拟节点名称初始可空，可双击/右键填写；预检若无法
    从现网 Part 名称或整机图名称推断，则标为必填并阻止开始上传。
  - helper 新增 `ensure_part_name`：仅补空名并回读，不覆盖已有非空名称；
    新建整机 Part、已有空名 Part 和单文档升版路径均接入。
  - 仅工艺文档预检定位修复：`upload_plan_overlay` 在无整机图条目时从
    `machine_products` 合成 `03.*` 计划位置；已有 Product 缺 Part 时显示计划
    Part，缺 Product 时显示目录下计划 Product；工艺文档选择返回 `planned_new`
    并挂到计划整机 Part，不再落入 `pending_precheck`。整机名称输入示例改为
    “空气压缩机”。`498` 项单测、`79` 项外部验收、`compileall` 与
    `git diff --check` 通过；未升版本、未重建 EXE/helper、未发布 Release。
  - 最终验证：`495` 项单元测试（`skipped=2`）、4 套外部验收 `79` 项、
    helper x86 编译与 C# 行为测试、`compileall`、Qt 12 秒离屏启动冒烟通过。
  - 测试工件：`outputs/release-v1.4.1-machine-part-name-fix/图纸上传助手.exe`，
    SHA-256 `1202e9c2e772fc77761f1c6aea83684eb7d5fcc7d8ada970953fa1be2713af66`；
    helper SHA-256 `1adfff5de08fdddcbc82a9ac04ffd84d7802b81a487d6620b633d25912f4940e`。
  - 未直接改写现网 Part `44872`；未升版本、未发布新 Release。旧 Tk 兼容
    上传页未同步本轮整机层级/人工名称交互，正式 Qt 上传页已覆盖。
- 正式 GitHub Release 为 `v1.4.1`；`feat/qt6-frontend` 已合并到 `main`。
- 正式上传端由 `app/qt_main.py` 构建为 `图纸上传助手.exe`，采用 PySide6/Qt6
  上传/查询双页签界面；Tk 兼容代码和独立识别端继续保留。
- Qt6 查询、设计树和 PartContext 统一架构已完成，现进入 `main` 稳定维护阶段。
  当前约束见 [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)。
- 正式包 `v1.4.1` 已通过实际图纸小批测试，包含搜索分页、统一
  `DesignTreeLocator.locate()` 入口、空缓存逐级加载、ProductFolder 对象缓存、
  多页 PDF 预览与导出、预检父级锚点复用、单边关系窄查询和上传写安全修复。
- **2026-12-15 P0/P1 架构审查遗留项修复（F-01 至 F-05，代码已合入，待重建现场包复测）**：
  - **F-01 三态 `reference` 防退化**：抽离零依赖 [`app/reference_state.py`](../app/reference_state.py)，彻底清除 `uploader.py`、`upload_core.py`、`query_service.py`、`query_logic.py` 和 `DesignTreeCache._row_to_node()` 中的 `bool(reference)` 折叠，`UNKNOWN` 在归属判定和 02 半成品校验上严格 fail-closed，缓存节点保留 `"reference": None`。
  - **F-02 `CancellationToken` 与 single-flight 收口**：`on_cancel()` 返回幂等退订函数并在 `_PriorityCommandGate.acquire()` 与 `_resolve_single_flight()` `finally` 块强制退订；统一锁管理 `waiters` 与 `abandoned` 标记，全部订阅者取消（`waiters == 0`）后停止后续分页/section，后续新请求新建条目而不加入已放弃任务。
  - **F-03 `DesignTreeCache` 短连接 PRAGMA 修复**：在 `_connect()` 中为每条连接设置 `PRAGMA synchronous=NORMAL` 和 `PRAGMA temp_store=MEMORY`；`TaskJournal` 保持严格持久化不变。
  - **F-04 Qt 页面边界封堵**：`DesignTreeCache` 新增窄查询方法（`find_fresh_product_node`、`find_unique_owner_part_node`、`has_fresh_owner_part_node`、`check_fresh_cached_target`）；`UploadDesignTreePanel` 改用 `part_context.normalize_folder_path` 与本地 UI 计划键，移除 `design_tree._normalize_folder_path` 与 `product_node_id` 穿透；`QtQueryPage.open_uploaded_version()` 彻底移除 `service.navigate()` / `service.documents()` 兼容分支，统一走 `PartContextResolver.search()` + `resolve()`。
  - **F-05 AST 架构守卫**：新增 [`tests/test_architecture_guards.py`](../tests/test_architecture_guards.py) 强制校验核心模块不反向依赖 UI、Qt 页面不穿透私有/节点 ID/`navigate` 边界、写与状态链路不将 `reference` 交给 `bool()`。
- **2026-12-16 F-06 至 F-09 结构拆分（代码已合入，待重建现场包复测）**：
  - **F-06 `DesignTreeLocator`**：`_locate_owner_from_context()` 收口为
    `_locate_owner(..., context=ctx, prefer_cache=False)` 兼容包装；统一复用
    PartContext 的 canonical folder 与 `root_edges`，主文件 1,716→1,563 行。
  - **F-07 `CaxaQueryService`**：拆出 [`query_errors.py`](../app/query_errors.py)、
    [`document_preview_service.py`](../app/document_preview_service.py) 与
    [`drawing_export_service.py`](../app/drawing_export_service.py)；
    门面保留全部公共签名，主文件 3,220→2,577 行。
  - **F-08 helper 多文件**：`caxa_helper.cs` 拆为 6 个 `partial class CaxaHelper`
    文件（Core、Product/Part、SQL/Read、Write/Document/Workflow、
    Link/Program、DialogGuard）；构建脚本改为按固定 6 文件集合编译与聚合哈希，
    测试统一用 `_support.read_helper_source()`。
  - **F-09 上传计划覆盖层**：计划节点 ID、已有原件判断和
    `collect_planned_tree_nodes()` 移至
    [`upload_plan_overlay.py`](../app/qt_ui/upload_plan_overlay.py)，
    `upload_design_tree.py` 保留同名导入。Qt 页面状态机仍待后续拆分。
- **2026-12-15 已有原件仅升版修复（F-00，代码已合入，待重建现场包）**：
  - 诊断任务 `T20261215160748-bac63c` 中 `01.59.OV.03-01/-07` 的 PDF 已写入
    `b.2`，但预检读到的已有 `own` 关系在 UI 合并和 bundle 归一化时丢失；
    上传执行又在实时关系复核前重算 `upgrade_only`，随后把 `existing_original`
    无条件改成 `borrow`，最终以关系类型冲突阻止流程。
  - 已把 `existing_relation` / `existing_relation_type` / `existing_original`
    作为观察字段在 UI、bundle、归一化中保留并刷新失效值；上传改为先实时复核
    关系、再应用已有原件默认值；已有 `own` 边保留 `own`，仅缺失边才转借用。
  - 勾选「仅升版」的已有组件现在直接挂到既有 Part，不解析归属/借用父级，
    不执行任何关系写入。全量单测 `477` 项（`skipped=2`）、外部验收 `79` 项、
    `compileall` 与 `git diff --check` 均通过。
- **2026-12-15 全量扫描收口（preview.49 起合入，preview.50 增加预检父级锚点传递，待工作机复测）**：
  - `product_folder_paths` 改为复用目录骨架索引并以目标 Product 的
    `RelatedProductFolders()` / `CanonicalProductFolderPaths()` 解析路径，
    删除遍历每个目录 `RelatedProducts` 的全库 Product 反向路径表；
  - helper 新增只读 `find_part_relation`，按 `parent_id + child_id` 走子件侧
    权威 EAP 查询；上传预检、`link_relation()` 前后核对和
    `verify_relation_pairs()` 优先使用该窄命令，旧 helper 才回退 `part_info`；
  - `verify_cached_part()` 改用 `part_basic_by_id`，`ensure_machine()` 新建
    Product 时不再默认触发全量 `list_products`；
  - `find_product_folder` 对 canonical 路径复用目录对象缓存，短名称保留递归
    兼容回退。
  - 预检为无显式 own relation 的新组件解析并核验父级 Part，写入
    `planned_parent_code/part_id`；设计树 overlay 和上传执行共用该锚点。
    `04.13.V132-01 → 04.13 / 14369` 本机只读解析约 `0.115s`，上传不再
    重跑短图号 `query_parts("04.13")`。
- 本轮修复了“填写新品名后再次预检仍扫描全量 Product 索引”和预检后无法按
  已确认锚点定位的问题，以及单图升版两个 CAXA 对话框未自动确认的问题。
  preview.48 还允许查询页对既有 `Z01` 等历史不规范图号执行单文档升版，
  同时普通新上传仍严格阻止；周五增加的预检 settings 快照回退已撤销。
- **2026-12-14 批量上传第 9 张起变慢诊断与优化（已合入 preview.48，待工作机小批复测）**：
  - `CAXA-诊断包-20261214_165814.zip`（任务 `T20261214165156-a93a8c`，12 张有效图总耗时 `4m09s`）实证：12 张 PDF 上传合计仅 `34.5s`、6 条借用建链 + 回读仅 `3s`，但第 7~12 张新建 `04.*` 组件挂接大父级（`04.06` 322 子项 `18.4s`、`04.08` 463 子项 `27.1s`、`04.10` 452 子项 `27.3s`、`04.13` 1,164 子项 `67.2s`、`04.19` `19.6s`、`04.22` `39.6s`）合计耗时 `199.2s`（约 **`58 ms/子件`**），根因是 [`app/caxa/caxa_helper/caxa_helper.cs`](../app/caxa/caxa_helper/caxa_helper.cs) `CmdLinkPartCore` 调用 `FindPart2PartChild()` 对父节点枚举全量 `parent.Children(null)`。
  - 已实现并重编：新增 `TryFindPart2PartLinkByChildQuery()`，在 `CmdLinkPartCore` 建链前查重与 `LinkSubPart` 异常恢复时优先走子件侧权威 EAP 查询 `ObjectStore.NewQuery()`（`QueriedClassID=1037`、`QueryRoleB` 匹配 `child.IdentityNo`，严格校验 `RoleAObject.ObjectId == parentId && RoleBObject.ObjectId == childId` 与 `reference`），仅当子件查询不可用或字段无法解析时回退 `FindPart2PartChild()`，并将失败安全语义（不可读端点抛异常阻断重复插入）完整保留。[`tests/test_helper_link_readback.py`](../tests/test_helper_link_readback.py) 已补充 O(1) 离线回归。
- 查询页主搜索和设计树逻辑没有修改。用户已完整真机测试查询页；除“借用粘贴”
  和“为此图纸升版”外，其余部分均通过。“借用粘贴”继续待验收；“为此图纸升版”
  已完成升版，但弹窗自动确认和既有不规范图号兼容仍需用 preview.50 真机复测。

## 当前验证与工件

- **2026-12-22 最新离线基线**：`498` 项单元测试（`skipped=2`）、`4` 套外部
  验收共 `79` 项、helper x86 编译与 C# 行为测试、`compileall` 与 Qt 12 秒
  离屏启动冒烟全部通过。
- 本地维护工件：
  `outputs/release-v1.4.1-machine-part-name-fix/图纸上传助手.exe`；
  SHA-256 `1202e9c2e772fc77761f1c6aea83684eb7d5fcc7d8ada970953fa1be2713af66`。
- helper 6 文件聚合源码 SHA-256：
  `3cb9a6329170ea95062390ad7dbb27fc0dc88b9a345c22852b2c642b12cb7087`；
  helper EXE SHA-256：
  `1adfff5de08fdddcbc82a9ac04ffd84d7802b81a487d6620b633d25912f4940e`。
- 2026-12-17 正式 `v1.4.1` 基线为 `477` 项单元测试与 `79` 项外部验收，
  已按当时最终代码构建并完成实际图纸小批测试；正式 Release 工件仍在
  `outputs/release-v1.4.1/`，不包含 2026-12-21/22 的本地维护修复。
- 2026-12-17 正式基线 helper 6 文件聚合源码 SHA-256：
  `528ff2e6ef73a246d769a8c209b9e434027e7cad3ee4354840ad2579c053d9c6`
- 2026-12-17 正式基线 helper EXE SHA-256：
  `4328de44ad2f9a47866aec99bef9558086146cc7cb6734cd6471c2c49b5c26d4`
- 正式上传端 `dist/图纸上传助手.exe` SHA-256：
  `24b5f2a5e1b7bf2d15b97d4e1b7a5a62ae1c6bd54e2d6efbf0fd21b3d29f60c5`
- 正式 Release 资产目录：
  `outputs/release-v1.4.1/`（版本化 EXE、稳定 EXE、helper、README、
  RELEASE_NOTES 与 `SHA256SUMS-v1.4.1.txt`）。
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

1. 用 2026-12-22 本地测试包（或包含本轮修复的新包）在真实 CAXA 上复测：
   - 有 03 整机图时，组件图与 P03/T03 工艺文档在整机图行下同级展示；
   - 仅有工艺文档时出现虚拟整机零件层，名称初始可空，预检无法从现网 Part 或整机图名称推断时变为必填并阻止上传，人工填写后可正常建 Part；
   - 复用已有空名整机 Part 时自动补名并回读，已有非空名称不被覆盖。
2. 查询页“借用粘贴”与单图升版（弹窗自动确认及 `Z01` 等既有不规范图号单文档升版）真机复测；使用小批图验证上传、关系写入和流程发起（待核实任务不得重传）。
3. 若现场验收通过，再决定是否升版本并重建正式包/发布新 Release；当前本地测试包仍显示 `1.4.1`，没有改版本号或写正式 Release。
4. 旧 Tk 兼容上传页尚未同步“整机 Part 层级/人工整机名称”交互；正式 Qt 上传页已完成，若仍需维护 Tk 入口则另补兼容。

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
