# 历史归档：2026-12-11 文档治理前的项目交接记录

> **归档状态（2026-12-11）**：本文是文档治理前的完整 HANDOFF，保留 preview.29
> 至 preview.41 的重构、现场修复和验证上下文。当前状态以
> [`docs/HANDOFF.md`](../../HANDOFF.md)、
> [`VALIDATION.md`](../../VALIDATION.md) 和
> [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md) 为准。

**状态**：正式 GitHub Release 仍为 **`v1.3.3`**。Release 目标远端
提交为 `7bcb90ba7b3d4f0fe0c011f772c83b331ee3eea6`，内容树与本地代码提交
`7fc1b3f` 一致；后续文档提交继续推进 `main`。

- v1.3.3 Release：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.3.3`
- v1.3.2 Release（历史）：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.3.2`
- v1.3.1 Release（历史）：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.3.1`
- v1.3.0 Release（历史）：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.3.0`
- 稳定更新资产：`CAXA-Drawing-Uploader.exe`
- 版本兼容资产：`CAXA-Drawing-Uploader-v1.3.0.exe`
- GitHub 资产 SHA-256：
  `5eb1eb7f6fd813cdf0e996a80a970ad2f66aa51f09d3a11044d0fec5c40a5419`

> 继续改代码、重构或处理外部评审前，请先读 [`BUSINESS_REQUIREMENTS.md`](../../BUSINESS_REQUIREMENTS.md)、[`IMPLEMENTATION.md`](../../IMPLEMENTATION.md)，涉及 helper/CAXA 接口时加读 [`CAXA_INTERNALS.md`](../../CAXA_INTERNALS.md)。

> PartContext 一次性重构的目标架构优先原则已升为
> [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md)。该声明只在 Qt6 预览分支尚未
> 正式发版、尚未合并时有效；合并或正式发布后不得继续据此进行整体重写。

## 当前 Qt6 预览分支（2026-12-10 PartContext + DesignPath + DesignTreeStore 统一查询架构重构）

- **架构重构与交叉审核收口完成（基础提交 `06bb619`，文档基线 `5f6b9a4`，本轮已收口目录快照/唯一性门禁/TTL/LRU/`navigate()` 委托；尚未构建新的预览 EXE / Release，所有改动留在 `feat/qt6-frontend`，`main` 保持 `0a26bd2` 未改动）**：
  - 新增统一领域模型与单飞/并发上下文解析层 [`app/part_context.py`](../../../app/part_context.py)：定义 `ReferenceState`（三态 `OWN / BORROW / UNKNOWN`）、`ReadState`、`FreshnessState`、`PathState`、`PathIntent`、`RequestPriority`、`CancellationToken`、`DesignPath`、`OwnerChainEvidence`、`PartContext`、`LocateResult`、`UpgradeDocumentRequest` 与 `PartReadPort`，并通过 `PartContextResolver`（基于 `(account_key, part_id, session_generation, section_name)` single-flight 复用、先沿父链爬升再定位所属产品）统一各端查询路径。
  - 升级本机 SQLite 设计树存储至 Schema `v3` 并拆出加载/定位/UI 展开层：[`app/design_tree.py`](../../../app/design_tree.py)（基于 `part_edge_node_id` / `product_root_node_id` 稳定节点 ID、单调 `node_write_seq`、`children_staging` 暂存换代机制、`canonical_account_key`）、[`app/design_tree_loader.py`](../../../app/design_tree_loader.py)（`DesignTreeLoader`）、[`app/design_tree_locator.py`](../../../app/design_tree_locator.py)（`DesignTreeLocator`：`OWNER` / `BORROW_DISPLAY` / `PRODUCT` / `FOLDER` / `UPLOAD_ANCHOR`）及 [`app/qt_ui/design_tree_presenter.py`](../../../app/qt_ui/design_tree_presenter.py)（共享保留其余展开分支的链展开器）。
  - C# helper、桥接与统一服务/夹具契约重整：[`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) 与重编 [`app/caxa/caxa_helper/caxa_helper.exe`](../../../app/caxa/caxa_helper/caxa_helper.exe) 新增 `part_basic_by_id`、`link_id` / `link_class_id` / 严格三态 `reference`、`TOP (limit + 1)` `truncated` / `has_more` 及目录索引 `built_at` / `session_generation` / `force_refresh`；[`app/caxa/bridge.py`](../../../app/caxa/bridge.py) 将 `part_basic_by_id` 纳入 `READ_COMMANDS` 并在 helper 重建连接时递增 `session_generation`；[`app/caxa/fixture_bridge.py`](../../../app/caxa/fixture_bridge.py) 与 [`app/query_service.py`](../../../app/query_service.py) 同步实现 `PartReadPort` 与边界取消控制，并完整保留 `app/query_view.py`（Tk）同名公共接口与 [`app/query_logic.py`](../../../app/query_logic.py) 归一化兼容。
  - Qt6 双页 UI 收口到公共架构：[`app/qt_ui/query_page.py`](../../../app/qt_ui/query_page.py) 改由 `PartContextResolver` / `DesignTreeLoader` / `DesignTreeLocator` 驱动、Part 点击即显与后台取消下载大小，单图升版改为发射 `upgradeDrawingRequested`；[`app/qt_ui/upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py)、[`app/qt_ui/upload_page.py`](../../../app/qt_ui/upload_page.py) 与 [`app/qt_main.py`](../../../app/qt_main.py) 改用统一解析/定位与选区去抖合并、经 `MainWindow` 路由单图升版与写后增量失效同步，同时保留 `CaxaUploader` / `upload_core.py` / `recovery_verifier.py` 写前后权威 EAP 回读隔离。
- **Helper 校验和（`build/caxa_helper.json` 已同步更新）**：
  - `app/caxa/caxa_helper/caxa_helper.cs` SHA-256：`cc059e4f57bb38a3648ce460681317ce9fb4a6225d65686fe6639ca92cb188a6`
  - `app/caxa/caxa_helper/caxa_helper.exe` SHA-256：`3b7ece075118dc65481b8d43009b7930991c892da2dee15bb6611e9138b97eb4`
- **本轮全量离线验证**：
  - `python -m compileall -q app`：通过（exit 0）。
  - 全量单元测试 `python -m unittest discover -s tests -q`：**`423` 项运行通过**（`skipped=2`，含 [`tests/test_helper_part_read_contracts.py`](../../../tests/test_helper_part_read_contracts.py)、[`tests/test_part_context_refactor.py`](../../../tests/test_part_context_refactor.py) `12` 项与 [`tests/test_upload_design_tree_regressions.py`](../../../tests/test_upload_design_tree_regressions.py) `16` 项等全部设计树/Qt 回归）。
  - 4 套外部验收脚本：`tests/acceptance/independent_acceptance.py`（`19` 项通过）、`boundary_acceptance.py`（`9` 项通过）、`ui_acceptance.py`（`49` 项通过）、`process_only_ui_acceptance.py`（`2` 项通过），共 **`79` 项全部通过**。
  - Qt6 `MainWindow` 离屏启动冒烟（`QT_QPA_PLATFORM=offscreen`）：成功创建 `上传`、`图纸查询` 双页签并正常关闭。
- **待真机验证重点与已保留的保守边界**：
  - 已完成交叉审核闭环收口：部分目录刷新不再覆盖删旧目录并校验根 `children_state='complete'` / `freshness='fresh'`；分页跨源切换拒绝标记 `complete`；上传页不再直调 `query_product_read` 或取 `folder_paths[0]`；多目录无 hint 返回 `AMBIGUOUS`、校验不完整无 hint 返回 `INCOMPLETE`；内存 `_section_cache` 已启用分项 TTL（60s–600s）+ `OrderedDict` LRU 上限；`CaxaQueryService.navigate()` 内部已改为委托 `PartContextResolver`。
  - 仍保留 3 项有意保守边界：① helper `EnsureProductFolderPaths` 局部目录错误时不固化整份索引（粗粒度安全兜底），② Schema `v3` 与内存 `freshness` / TTL 参数待真机统计后按需微调，③ `WITH (NOLOCK)` 只读 SQL 严格不进入上传写前查重/写后回读。
  - 在工作机实测重建后的 `caxa_helper.exe`（`part_basic_by_id`、SQL `link_id` / `link_class_id`、目录索引错误恢复、`"行为传播执行被终止"` 触发 helper 重连后 `session_generation` 递增、查询页与上传页右侧设计树真机点击/搜索/借用定位与单图升版写后同步），以及 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.4 `U0–U22` 中依赖真实 CAXA 客户端的条目。

### 上一里程碑：preview.33（2026-12-10 设计树定位修复与 `5675c12` 文档校准）

- **查询瞬态修复功能提交：`dc4d8af`。**
- preview.33 已包含查询瞬态错误恢复和 stage/detail 诊断强化；预览 EXE
  SHA-256 `2a4bc352ee50aba6f6fc07d558463a5c2f6ed5b9ac963f17a595f8e22de36d65`。
- **最近补充修复（基于 `09e6b7b`）**：
  - 修复 [`app/qt_ui/upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py) `_locate_and_select` 后台定位未缓存零件/图纸时在 `chain` 赋值前读取 `chain[0][0]` 触发的 `UnboundLocalError`，改为先拉取并写入产品根零件缓存再计算归属父链。
  - [`tests/test_upload_design_tree_regressions.py`](../../../tests/test_upload_design_tree_regressions.py) 新增冷缓存零件远端定位回归（`10` 项全部通过）；全量离线单元测试 **`394` 项通过**（`skipped=2`）。
  - 查询偶发 `行为传播执行被终止`：确认是 CAXA EAP 会话瞬态错误；只读 allowlist 遇到该精确错误时重建 helper 会话并重试一次，写命令仍不重试；查询错误弹窗补 stage/detail。
- GitHub 远端上一基线：`09e6b7b` / `28583f9`（导入框单次点击锁合并与 `preview.32` 预发布）。
- 本轮已纳入的 5 个原有修复与记录提交：
  - `1f75a63` 忽略 `.pdf` 前空白；
  - `a0dd5b8` NFKC 归一化全/半角括号并忽略名称空白；
  - `c9a605c` helper 通过 `drawno/DrawNo` 回退暴露文件代号；
  - `bf6a2ea` 记录单图升版误导入诊断；
  - `0183381` 修正取消任务时间线。
- 私有开发仓库新增合成夹具 `fixtures/caxa/2026-12-09/`，覆盖空 `DrawNo`、
  有效 `drawno`、中文/英文括号名称、两个 Drawing 和取消任务不重传。公开
  仓库仅保留 `FixtureBridge` 兼容代码和临时快照回归；私有提交为
  `b5acb4fafa5c025e2755050c209ccd90f137b3a3`。
- 上传页右侧设计树已标记全部受影响文档：`新增`、`图纸新增`、`图纸升版`、
  `工艺文档新增`、`工艺文档升版`。预检按宿主 Part 当前文档页签与同图号匹配
  结果分类，既有文档节点挂在真实归属 Part 下。
- 最新离线验证：`compileall` 通过；全量单测 **`428` 项通过**；4 套外部验收
  **`79` 项全部通过**（独立 `19`、纯工艺 `2`、UI `49`、边界/C# `9`）。
- 查询瞬态错误修复后已重建 preview.33：
  `outputs/release-v1.4.0-qt6-preview.33/CAXA-Drawing-Uploader-Qt6-Preview.exe`
  SHA-256 `2a4bc352ee50aba6f6fc07d558463a5c2f6ed5b9ac963f17a595f8e22de36d65`；
  12 秒启动冒烟通过。
- PartContext 重构后审查问题已修复，并重建 preview.34：
  `outputs/release-v1.4.0-qt6-preview.34/CAXA-Drawing-Uploader-Qt6-Preview.exe`
  SHA-256 `d096d34caa64824edf5c1114084a43ccf4476f799cad8cd06499b50730a4a16b`；
  分发 ZIP `outputs/CAXA-Qt6-preview.34-PartContext重构版.zip`
  SHA-256 `4b217905f00a1b294df4db95d1350e3724db0e65476a6986c5772569eba287fa`；
  12 秒启动冒烟通过。
- 搜索结果定位性能与 `(未命名)` 节点修复后已重建 preview.35：
  `outputs/release-v1.4.0-qt6-preview.35/CAXA-Drawing-Uploader-Qt6-Preview.exe`
  SHA-256 `615a7b83346c96218a0ce129be09035ae3a07b4cfed9e3b286375cba5c87d603`；
  ZIP `outputs/CAXA-Qt6-preview.35-搜索结果定位修复版.zip`
  SHA-256 `1bb2900904fc55daab7ae09443e76d75090183bb2b4b20c880871db10210660c`。
- Tk 与 Qt 查询页、单图升版预览均已支持 PDF 多页翻页、左右旋转 90°、
  适应窗口、100%/加减缩放、`Ctrl+滚轮` 和拖拽，不再只显示第一页。
- preview.32 已重建并通过 12 秒启动冒烟：
  `outputs/release-v1.4.0-qt6-preview.32/CAXA-Drawing-Uploader-Qt6-Preview.exe`
  SHA-256 `2c3ebf4d453f599a33445f3b8835aa78469b33931cb82324f944086627fcd8fe`。
- helper 源码 SHA-256
  `cc059e4f57bb38a3648ce460681317ce9fb4a6225d65686fe6639ca92cb188a6`；
  helper EXE SHA-256
  `3b7ece075118dc65481b8d43009b7930991c892da2dee15bb6611e9138b97eb4`。
- 分发 ZIP：
  `outputs/CAXA-Qt6-preview.32-设计树变更标记版.zip`
  SHA-256 `53a7422073af11155de216216eda61ae7b9a94f76e1a08252ae8bfefea2bece2`。
- GitHub prerelease：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.4.0-qt6-preview.32`
  目标提交 `5128923`；上传 EXE、ZIP 和 `SHA256SUMS.txt`。该版本仍为预览
  prerelease，不代表正式 `v1.4.0` Release；后续 `521f0a6`、`51922f4`
  不在该预览资产内。
- 本地 onedir 测试目录：
  `outputs/release-v1.4.0-qt6-preview.32-onedir-test`，仅用于验证；
  实际分发继续使用 onefile。
- `agent-mcp/requirements.txt` 已按 `.gitattributes` 统一为 LF，工作树干净。

### PartContext 重构状态：代码与审查闭环完成，待真机验收

- 查询页、上传页和设计树已统一切换到 `PartContextResolver` /
  `DesignTreeLocator` / `DesignTreeLoader` / `DesignTreeStore`。
- 查询取消为请求级 token；上传开始前执行现网锚点复核；children generation、
  section force refresh、TTL/LRU 和写后失效均已补强。
- 查询顶部搜索先显示 basic + documents，再后台加载 products、owner chain 和
  children；owner chain 发现的 Product 会回填 products section。
- 最新验证基线为 `434` 项单测、`79` 项外部验收、`compileall`、helper 依赖
  PlanOnly 和真实 CAXA 只读探针通过；`01.62.15.1690` 定位约 21ms，下一步只做
  工作机小批真机验收。
- 详细设计与验收仍见 [`IMPLEMENTATION.md`](../../IMPLEMENTATION.md) §15、
  [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.4。

### 2026-12-11 定位后兄弟集合补全

- 查询页和上传页定位不再停在 design-path 骨架。目标父节点未完整时继续加载全部
  直接子项，并在重挂树节点后恢复目标选中；已有完整缓存时不重复读取。
- 新增查询页与上传页同级补全回归。当前只读热路径实测：搜索 `68.8ms`，
  `basic + documents` `164.2ms`，装配上下文 `44.1ms`；冷登录约 `1.9s`。
- 已重建 preview.36：
  `outputs/release-v1.4.0-qt6-preview.36/CAXA-Drawing-Uploader-Qt6-Preview.exe`
  SHA-256 `db3b9560a9b4277b673a35e151b744de9547ecc1cbd4398e69888252a61790d4`；
  ZIP `outputs/CAXA-Qt6-preview.36-定位同级补全版.zip`
  SHA-256 `ea35e7cfdf886b42b5d09d9047fbfa0051fd6c1917d3dac026114249641fa911`；
  12 秒启动冒烟通过（父进程 + onefile 子进程共 2 个实例）。

### 2026-12-11 空缓存定位、逐级加载与 preview.37

- 用户确认原报告中的约 `2s` 不是实际量级；空缓存 `V1311011-02` 实际接近
  `10s`，原生 CAXA 同样没有本地模型。按空 SQLite 缓存复现后，旧 Locator 为
  `36.1–37.9s`，其中 `product_folder_paths` 占 `34.2–36.2s`。
- `related_objects` 现为目标 Product 返回 canonical `folder_paths`，helper
  仅使用目录骨架的 `folder_id -> path` 映射；完整路径可直接作为定位证据，
  短路径仍禁止直接查询。启动时预热查询 helper 和目录骨架，避免首个查询承担
  登录与目录索引。
- 定位改为逐级补全路径上每个 ProductFolder/Product/Part，并保留同一根零件的
  已加载子树；中间层只写缓存、不重绘，目标直接父级完成后一次挂载并恢复选中。
- 预热后现场只读复测：搜索 `42.5ms`、basic+documents `168.2ms`、context
  `58.8ms`、Locator `12ms`、全路径补全 `484.6ms`，合计约 `0.77s`。最终
  `W6系列 → W6系列/V1 → V1311000 → V1311010 → V1311011 → V1311011-02`
  各级均 `complete`，无需刷新。
- helper 源码 SHA-256
  `0b4273abb0321399a6fdacef40df399d3d422dadafa57d7f7464e5c5e6cf4d43`；
  EXE `72ef1ffb02e250a346a05a73688bb88e69ed808db9984fceec0ce6261cd6c93f`。
- preview.37 EXE SHA-256
  `9f547f5ac50c3580a8fdfbf6ec5076f12c4cbff185c9b2dfe5fd7f282dbbaeab`；
  ZIP `outputs/CAXA-Qt6-preview.37-空缓存定位与逐级加载版.zip`
  SHA-256 `24a34c09f3cfd126fb4529c498c6fc544a5a4fac1397e5b0001f1ea94612ab23`；
  12 秒启动冒烟通过。

### 2026-12-11 搜索结果 PartContext 直接用于定位与 preview.38

- QueryPage 现在按 `part_id` 保留搜索阶段已经取得的完整 `PartContext`；同一
  目标定位不再重新搜索，也不再读取 Product、owner chain 或 Product-root 边。
  `OwnerChainEvidence` 已携带 root edge，定位写入设计树只需内存操作。
- 新入口保留 `part_id`、图号、唯一 Product 和唯一 canonical folder 校验；
  上下文不完整或歧义时回退原有 Locator。
- 空缓存探针（目录已预热）：搜索 `38.6ms`、basic+documents `176.7ms`、
  context `56.2ms`、上下文定位 `11.1ms` 且零数据库命令、缺失层级子项 SQL
  `558ms`，查询动作合计约 `0.84s`。
- preview.38 EXE SHA-256
  `64f82dff0c5beb529bc310827cea39c0029208f5a422605d9701850a2dee9592`；
  ZIP `outputs/CAXA-Qt6-preview.38-复用搜索结果定位版.zip`
  SHA-256 `baa28191e12922693d0bd1b7b554cec4083d149fefdc3ebc86cf16be60265b07`；
  12 秒启动冒烟通过。

### 2026-12-11 Locator 单一公共入口与 preview.39

- 根据用户确认的架构边界，`DesignTreeLocator` 继续作为查询页和上传页唯一定位
  核心，不再由页面选择快速/慢速路径。页面始终调用同一
  `locate(..., context=...)`；Locator 内部根据 PartContext 完整度选择复用或
  完整解析。
- `OwnerChainEvidence` 保存 Product-root 边；完整搜索上下文定位无需再次读取
  Product、父链或根关系。上下文缺失或歧义时由同一个 Locator 回退完整解析。
- 公共 Locator 复测 `6.7ms`、数据库命令 `0`；路径缺失层级直接子项 SQL 约
  `490ms`，用户查询动作合计约 `0.80s`。
- preview.39 EXE SHA-256
  `2c87bfa5389eddf61bb3f50c657f6eac2d87a95808551e38f62b0c2f29d68bd9`；
  ZIP `outputs/CAXA-Qt6-preview.39-Locator统一入口版.zip`
  SHA-256 `bfb2218d152c166ea683da9125ff63bc4a961e441f58330e610f1a72fae94d95`；
  12 秒启动冒烟通过。

### 2026-12-11 ProductFolder 展开对象缓存与 preview.40

- 现场 OF 系列首次展开约 `200–300ms`。实测旧 helper 在目录索引完成后仍需
  `153ms`，根因是每次点击都从全部根目录递归查找目标 ProductFolder。
- `product_folder_index` 现在同时缓存 canonical path、folder ID 和
  ProductFolder 对象；`products_in_folder` 直接复用对象读取
  `RelatedProducts`。查询页和上传页预连接会后台执行一次目录索引预热。
- 最终复测：首次目录索引约 `2s`；索引完成后 OF 系列直接读取
  `10.0–10.3ms`，含 SQLite 提交的 Loader 约 `17ms`。
- Helper 源码 SHA-256
  `7ea5835cf2686e4418ab3de1ad5a953b94ff604748d9b8f8aee16a953418ac37`；
  EXE `dc2f9bc05fc6377628e62b07e0d2c035f4af59f91bdb42992bb8d996b74ac534`。
- preview.40 EXE SHA-256
  `f75180658c8a4812f922bbc46bb443bad7abcf0bcee557bea799fe7c3f32439e`；
  ZIP `outputs/CAXA-Qt6-preview.40-ProductFolder毫秒展开版.zip`
  SHA-256 `971334ed91dea4e1f4d7bf35f1f232f321fd7d7723aa91fb2cad3a5cd3def18a`；
  12 秒启动冒烟通过。

### 2026-12-11 搜索结果分页与 preview.41

- 现场 `V1` 真实返回 `366` 项，`01.21.01.V1-01` 位于第 `295` 项；旧窗口
  只请求前 `100` 项且没有翻页，因此目标不可见。
- 查询页现在请求最多 `500` 项；多结果窗口按 `100` 项/页提供上一页、下一页、
  页码和总数。超过 500 项明确提示结果未完整，要求细化关键词。
- 新增结果窗口分页/筛选回归。全量单测更新为 `435` 项。
- preview.41 EXE SHA-256
  `0472bff48c5297b91d97723f61e4bba9e58ee3e86172fca60608339522f36852`；
  ZIP `outputs/CAXA-Qt6-preview.41-搜索结果分页版.zip`
  SHA-256 `d4f9fd041ee31f263f92d42b89d65dc44949033205feb9aa6723bb440ec0e50b`；
  12 秒启动冒烟通过。

### 远端新增修复 `22a2c30`

- 远端确认同一图纸重复写入多版次的根因是旧版
  `ClickDialogPrimaryButton` 连续同步重入导入确认框；`a02aa07` 已改为单次
  非阻塞 `PostMessageW`，`22a2c30` 再增加按 `_uploadSequence` 隔离的
  `importClickedSeq` 单次点击锁和 `IsWindowEnabled(dlg)` 守卫。
- 已保留远端新增的静态守卫回归；合并后以本地重新编译的 helper 指纹为准。
- 远端提交已拣选为本地 `fad886d`。

### 工作机合并基线（2026-12-07～2026-12-09：`9affebc` / `preview.29`）

- **工作区路径**：
  `C:\Users\user\Documents\Codex\2026-11-04\bang\release\caxa-drawing-tools\work\qt6-preview`
- **当前分支与基线**：`feat/qt6-frontend`。本地 `12e024d` 包含 W30 完整目录定位
  修复；远端 `a02aa07` 的现场诊断修复已拣选为 `9affebc`，两边已合并到同一
  历史线。`agent-mcp/requirements.txt` 的用户原有差异仍未纳入提交。
- **最新现场诊断包（2026-12-07）**：`CAXA-诊断包-20261207_170112.zip`，任务 `T20261207165400-54dc41`（9 张图最终均经「核实待定结果」回读确认完成，并成功发起流程 `16480`），客户端实测构建为 `1.4.0`（打包机旧 `helper.exe` SHA-256 `14ecdddb...`）。
- **已修复核心问题（离线全量回归通过，`caxa_helper.exe` 已重编译提交，待工作机真机复核）**：
  1. **【P0 必现，已修复】每上传一张图（升版与新图均必现）报 `ValueError: Circular reference detected` 并落入待核实**：
     - **根因**：[`app/caxa/uploader.py`](../../../app/caxa/uploader.py) `attach_file` 把可变 `r.get("diag")` 的直接引用存入 `self.last_upload_trace` 后，又将 `list(self.last_upload_trace)` 写回 `r["diag"]["upload_trace"]`，形成自引用环；[`app/upload_core.py`](../../../app/upload_core.py) 写 `OP_OK` 及异常分支 `detail` 时调用 `json.dumps(...)` 连续触发未捕获 `ValueError`，中断整批任务并将已写入项留在 `OP_RUNNING`。
     - **已完成修复**：
       1. 在 [`app/caxa/uploader.py`](../../../app/caxa/uploader.py) 新增祖先栈无环深拷贝 `_detach_trace_value`，在 `_trace_upload`、`helper_upload_response`（排除嵌套 `upload_trace`）与收尾写回 `r_diag["upload_trace"]` 时彻底断链，同时在 `pre_read_done` 补充记录前 8 条已有图纸的 `object_id / name / draw_no / class_name / iterator_no` 摘要；
       2. 在 [`app/upload_core.py`](../../../app/upload_core.py) 新增防环容错的 `_safe_json_dumps`，替换所有 journal `detail` 序列化调用；
       3. 在 [`tests/test_uploader_rules.py`](../../../tests/test_uploader_rules.py) 新增 `_safe_json_dumps` 断环回归（区分真正自环与普通共享引用）以及真实 `CaxaUploader + upload_core.upload_bundle` 非空 `diag`（覆盖新图上传与已有图纸升版 `append_iteration`）回归测试。
  2. **【P1 偶发，已修复】升版重复对象提示框“有时会自动点，有时又不会”**：
     - **诊断日志实证与对应处理（`logs/caxa_autoconfirmer.log` & `logs/ui_upload_log.txt`）**：
       - **情形 A（安全守卫拦截：`01.21.01.SFD2-17`）**：`drawing_count: 1` 但 `pre_read_match=false`，Python 按安全规则下发 `allow_dup=False`、`scope_denied` 拦截属预期保护；已在 `pre_read_done` 补充已有图纸摘要，便于后续直接核实名称/图号差异。
       - **情形 B（已激活前台但回读 `选中=False`：`01.21.01.SFD2-17-06`）**：已在 [`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) `SelectOptionAndVerify` 严格保留 `IsButtonControl(h)` + `BM_GETCHECK == 1` 验真守卫，新增提前已选中检查及 `WM_LBUTTONDOWN` + `WM_LBUTTONUP` 回退（绝不强行 `BM_SETCHECK` 伪造选中态），并输出详细 UIA/控件诊断日志。
       - **情形 C（导入确认框阻塞 1 秒引起的抢点竞态：`01.21.01.SFD2-17-01-02` / `-0702`）**：将 `ClickDialogPrimaryButton` 改为异步 `PostMessageW`（优先 `WM_COMMAND + ctrl_id`）避免在 `OnOK` 同步导入期间阻塞轮询线程；`ActivateAutoDialog` 已可见且前台时跳过多余 `ShowWindowAsync` 重绘，`StartDialogAutoConfirmer` 在 `_autoEnabled` 期间轮询间隔缩至 80ms；已在 [`tests/test_helper_confirmation_guards.py`](../../../tests/test_helper_confirmation_guards.py) 新增对应静态守卫断言。
- **最新构建与测试基线（2026-12-09）**：
  - `app/caxa/caxa_helper/caxa_helper.cs` SHA-256：`7a97173f522c26dbf75a1f93215ee12db1e3070254ea9ccf9317b91afaab0664`
  - `app/caxa/caxa_helper/caxa_helper.exe` SHA-256：`f9621bb6292dcfa07a4b26dc035597b9b83a02bef5e9e94d82427e112ee03b35`（文件代号回退后重新编译）
  - 离线验收：`compileall` 通过；全量离线单测 **380 项通过**；4 套外部验收
    脚本 **79 项全部通过**（独立 `19`、纯工艺 `2`、UI `49`、边界/C# `9`）。
  - 当前预览包：`outputs/release-v1.4.0-qt6-preview.29/CAXA-Drawing-Uploader-Qt6-Preview.exe`
    SHA-256 `9f291092fb0f9dbb07a519404eff747db4c17b4af8d79a4798745f6daf7e44d2`；
    已通过 12 秒启动冒烟。
  - 使用 `D:\caxahelper` 凭据只读实测 `05.05.10.000101`：父链完整命中，
    优化路径合计约 `78.7ms`；原 EAP 根零件路径约 `1331.6ms`。
  - 工作机验证重点：使用 `preview.29` 实测新图上传与多张旧图批量升版，确认不再
    出现 `Circular reference detected` 报错，且重复对象提示框自动选中并确认
    稳定无滞后；同时用未缓存账号复测 `05.05.10.0001`、`W30` 和上传页右键本地定位。
  - 用户已手动上传图纸，现场复测不得重传；`preview.29` 合并导入框单次点击锁。

## 当前 Qt6 预览分支历史记录（2026-12-03）

- 分支：`feat/qt6-frontend`
- 历史功能提交：
  `ae9d643 feat(qt): add copyable properties and persist reused config`（此后已推进至 `71e9d34` → `c921da3` → `cd00fda` → `f772707`）
- 状态：`1.4.0` 预发布审计完成，待工作机现场小批验收和正式 Release。
- `VERSION` 与 `app/version.py` 均为 `1.4.0`。
- `f27ac2c` 已将产品节点改为按显示名称排序；零件仍按图号排序。
- 查询属性表支持鼠标拖选和显式复制菜单；复用上传页配置发起查询时保存上传页
  当前连接设置，并合并最新配置文件，避免覆盖查询页设置。
- 工艺文档支持 `Ctrl` / `Shift` 多选，右键“借用”后切换到目标 `02.*`
  半成品或 `03.*` 整机“工艺文档”页签并右键“粘贴”；通过 EAP
  `ReferenceToMe` 创建 `DrawingInPart / Reference=True`，不复制文件。
  粘贴后停留工艺文档页；已有借用按 no-op，已有归属阻止，写后必须回读。
  归属/借用文档沿用设计树绿色/橙色关系色。
- 上传页只有手工借用计划、没有待上传 PDF 时，“开始上传”自动走关系专用流程，
  不要求文件，也不新增入口。
- **同文档重复版次问题已定性（2026-12-08 更新）**：早期（2026-12-04）曾怀疑低层
  `InputFileToPart` 换类回退或 CAXA 内部重复写入，现经 `a02aa07` + 2026-12-08 李秋雨新包
  (`CAXA-诊断包-20261208_152311.zip`) 与 12-07 闫戎包对照实证，确认为旧版 `ClickDialogPrimaryButton`
  对「导入文件确认对话框」的 3 级 `SendMessageTimeoutPtr` 同步超时穿透重入（弹出双嵌套重复框），
  现已通过异步 `PostMessageW`（`a02aa07`）与 `importClickedSeq` 单次锁 + `IsWindowEnabled` 校验彻底封堵。
- 打包导出记忆 `last_export_dir`，并新增默认勾选的“只导出最新版本”；同图号
  多条记录按创建时间/版次/Object ID 取舍。
- 关键能力：PySide6 上传/查询页、逐级设计树、账号隔离 SQLite 缓存、查询结果
  反向定位、图号/名称混合查询、查询取消、脱敏诊断包、ERP/Excel 图号清单导出
  和设计树排序。
- Part 直接子项优先复用 CAXA `CxDalDatabaseMgr` 固定只读 JOIN，`01.10`
  的 481 子项约 `0.03s`；SQL 失败回退 EAP 分页。
- Part 搜索通过 `search_parts_sql` 同时匹配 `IdentityNo` 与 `name`，排序为
  图号精确、前缀、包含、名称精确、前缀、其余包含；现场名称查询约
  `0.04-0.30s`。SQL 失败才回退带超时的 EAP 查询。
- 查询中主按钮切换为“取消”，会直接终止在途 helper、使旧请求编号失效并恢复
  输入；下一次查询重新登录 helper，无需重启应用。
- 上传预检新增预计挂接上级汇总：树和预检窗口同时显示 `01.*` 零件的计划
  归属/借用父级，同系列借用及宽前缀借用会标黄提醒，仅升版明确标注不写关系。
- 工艺文档 `-EN` 后缀在推导整机时忽略；旧包中的 `03.*-EN` 自动迁移。人工
  修改派生整机号时二次确认，确认后允许上传并记录覆盖证据。
- 写入和破坏性操作仍只允许 EAP SDK；直连数据库只限查询页固定只读 SQL。
- 当前只读 SQL 例外仅限 `part_children_sql`、`part_parents_sql`、
  `product_root_parts_sql`、`query_product` 与 `search_parts_sql`；
  `BUSINESS_REQUIREMENTS.md` 已写明，不得扩展为通用 SQL 接口。
- 当前预览工件：
  - helper 源码 SHA-256
    `5531cb545e02a80393040551eb87c4be736b0aafe674293c91f6f8da284d1e3e`
  - helper EXE SHA-256
    `4a8210c81cd9fc4bddf5cb9d4e74cf054e9c59ddde7372f2b7d438c836b6fc72`
  - 当前本地预览 EXE：
    `outputs/release-v1.4.0-qt6-preview.15/CAXA-Drawing-Uploader-v1.4.0-qt6-preview.15.exe`
  - 预览 EXE SHA-256
    `08204fbfe8a8cb308779a8d4ce06aae04858b03c05af43c581973ac1ec3a56ef`
- 下一步按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.3 完成现场小批验收；
  详细证据见 [`VALIDATION.md`](../../VALIDATION.md) §1.1、§2.5、§2.6。

### 后续架构迁移：已评估，暂缓

- 当前单文件约 `48.9 MiB`，仍可接受；现阶段不以极限体积为目标。
- Tauri 壳 + Python Sidecar、Rust 重写 `bridge.py`、Rust 重写
  `uploader.py` 性能热点均已作为候选方案评估，但暂不实施。
- 当前瓶颈主要来自 CAXA EAP、SQL Server、UIA 弹窗和 helper，Rust 重写
  Python 通信胶水层的直接性能收益需要实测，预计远低于迁移成本。
- 体积主要来自 Qt6、PDFium/Pillow 和 Python 运行时。提前迁移会同时引入
  WebView2、跨语言 IPC 和进程生命周期复杂度，暂不划算。
- 决策门槛：等待同事完成充分现场测试，Qt6 预览版功能稳定并合并到 `main`
  后，再从 `main` 另开架构分支，评估纯 Rust 或纯 Go 重写整个程序，以最小
  体积、启动速度、稳定性和部署复杂度为目标重新选型。
- 迁移前继续维护当前 Qt6 主线，不拆出 Rust 通信层，也不把关系分类、上传
  状态机和恢复规则迁出 Python。

### 正式版分发策略：签名 + onedir

- 当前 Qt6 预览阶段继续使用 PyInstaller onefile，不专门修复退出时偶发的
  `Failed to remove temporary directory: ...\_MEI...` 警告。
- 该警告来自引导器清理临时解压目录时仍有子进程或文件句柄占用，已记录为
  已知退出清理竞争，不影响已验证的 CAXA 上传结果。
- 正式版计划先进行数周现场测试并收敛缺陷，再切换为 **Authenticode 签名 +
  onedir 分发**。
- 正式构建应同时签名主程序、helper 及需要签名的随包可执行文件，并使用安装包
  或压缩目录交付，保留桌面/开始菜单快捷方式。
- onedir 目标是消除每次启动解压、降低杀毒扫描和启动延迟，并从根本上避免
  `_MEI` 临时目录清理警告；版本升级改用安装目录受控更新。
- 在正式切换前，继续使用 onefile 预览包收集现场问题，不改变当前分发方式。

---

## 1. 本轮已完成工作（`v1.2.6` → `main`）

1. **P0 / P1 核心缺陷全量修复并编通 `caxa_helper.exe`**：
   - 同步私有仓库 CAXA 2011r3 7-DLL 引用至 `.gitignore` 忽略的 `vendor/caxa-2011r3/`（未混入 `System.Web.Extensions.dll` 以规避 `CS1703`），重新编译并通过 `caxa_helper.exe`（SHA-256 `5a439f23bb775c037229ec367f58edff654e2482f94609a894a91c9032d5e3d2`）。
   - 修复 C# 侧 `SendMessageTimeoutW` P/Invoke 入口缺失、Win32 控件点击类校验、弹窗守卫 `_autoLock` + `FindOwnedWindowByTitle` 死锁风险、`JavaScriptSerializer.MaxJsonLength` 溢出、序列化异常处理、空引用防护及流程/图纸 ClassID 兜底。
   - 修复 Python 侧 `TaskStaging` 泄漏、`product_folder_index` 归入 `READ_COMMANDS`、`CaxaBridge` 关闭与状态锁定、`half_product_target_state` 异常阻断、`apply_manual_borrows` 待核实边界、64-bit DPAPI ctypes 签名、0 字节陈旧锁清理、更新器 HTTPS 校验及 Tk UI 队列异常/销毁防护与 `borrow_to` 命名清理。
2. **新增「仅限本批新建借用的原地撤回」**：
   - 在四道硬护栏保护下支持右键原地撤回同批误挂的 CAXA 借用边（`OP_UNLINKED` 记录 + 服务端 `require_reference=true` 二道校验，绝不删 Part、归属边或历史借用）。
3. **P3 仓库卫生与文档按主题整合**：
   - 清理仓库历史残留大二进制与重复审查文件，对齐 `pack_source.ps1` / `.bat` / `config.example.json` / `smoke.cs`。
   - 将原 16 份交叉重复文档整合重写为 7 份专题活跃文档，并将历史过程文档移入 [`docs/archive/`](../../archive/) 保留追溯。
4. **2026-11-30 借用撤回边界补强**：
   - 任务锁忙碌或已有待核实操作时只阻止撤回并保留撤回入口，不再误改关系状态；
   - 重新加载原始清单时读取 `OP_UNLINKED` 墓碑，已撤回借用不会自动复活；
   - 原地撤回仍标记为测试功能，README 已要求上传前先预检并核对关系；
   - 按用户要求未提升版本号，未重跑全量测试；定向回归 52 项通过
     （8 项撤回核心、2 项 UI 逻辑、42 项真实 Tk UI）。
5. **2026-11-30 图纸查询页**：
   - 已新增 helper 只读聚合、完整文档属性、显式版本下载、流程反查和
     ProductPartLink 兜底命令；
   - 已新增独立 `CaxaQueryService`、有限关系树、分类文档表、PDF 预览、
     工作版本、流程表和 Windows 文件关联查看；
   - 查询使用独立 helper 会话，不需要上传任务锁或 journal；
   - 现场只读验证了 `04.22.HX18E20H-01`、`03.HT.HGB05-05025B`、
     `03.HX21.E20H-03L`、`01.21.01.SFD2-17-01-01` 与
     `04.13.HX21E20H-06` 的 Part/Product/归属/子项/文档/版本/流程；
   - 按用户要求仍保持 `v1.2.6`，未提升版本。

---

## 2. 当前待办：工作机真机验收

当前工作树已完成 **351 项离线测试全绿**（278 单测、2 项可选识图依赖跳过；
73 项独立/边界/Tk 验收），并在本机 CAXA 客户端完成查询页只读实测。上传写入
仍按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4 与
[`VALIDATION.md`](../../VALIDATION.md) §3 完成小批真机复核：

1. 重点验证 **T5（仅限本批新建借用原地撤回）**、**T3（重复图号 UIA 弹窗与版次刷新回读）** 与 **T4（待核实自动恢复及独立发起流程）**。
2. 确认真机小批无误后，再按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §5 升级 `VERSION`、`app/version.py`、打包构建最终 EXE 并发布 GitHub Release。

---

## 3. 明确边界与已知限制

- **无 Authenticode 签名**：打包出的 EXE 仍无商业代码签名证书，现场需允许运行（GitHub SHA-256 仅作传输完整性校验，不作为独立发布者身份根）。
- **单机日志与并发范围**：SQLite 操作日志与 PID 文件锁只覆盖单机防重与重启恢复，不承诺跨机器并发提交去重。
- **已弃用 / 冻结模块**：`recognize_*` 视觉识图模块处于弃用状态；`agent-mcp/` 仅为一次性示例，不随正式上传端迭代维护。
- **多字母前缀**：`ZJ03.*` 等多字母前缀仍按业务规则拒绝，需明确业务变更确认后才会放宽。

---

## 5. 2026-11-30 图纸与装配关系查询新功能

状态：**已实现，已完成本机现场只读验证，尚未打包发布**。

- 新增顶级“图纸查询”标签页，只读，与上传页完全分离。
- Part 图号精确唯一查询；左侧显示
  ProductFolder → Product → 归属上级 → 原件 → 全部直接子级。
- 初版不显示原件借用上级；子级同时显示归属与借用。
- 文档只显示右侧分类表，不进入左树。
- PDF 当时先支持第一页嵌入预览，后续已扩展为多页翻页、旋转与缩放；
  EXB/DWG 及其它文件不嵌入预览，提示右键查看。
- 文档右键固定“查看 / 工作版本 / 流程”。
- 查看全部遵循 Windows 文件关联；文件先由 helper 下载到应用缓存。
- 工作版本、流程列按 CAXA 截图显示；图号反查流程使用
  `DocumentOfWFInstance` 后筛 `WFProcessInst`。
- 查询页支持复用上传配置；取消后使用独立 CAXA 配置。
- 左树点击其他 Part 会切换其直接文档，并显示物料编码、产品目录、归属上级和
  子项统计；右键“查看”缓存文件保留图纸显示名；页面样式与上传页统一。
- CAXA 临时文件已在本机全部过期，正式实现使用
  `DownLoadFile(完整目标文件路径, false)` + 独立查询缓存。
- 当前代码新增：
  - `app/query_logic.py`
  - `app/query_service.py`
  - `app/query_view.py`
  - helper 命令 `query_part_navigation`、`query_part_documents`、
    `download_document_version`、`drawing_workflows`、
    `find_products_by_part`
- 当前构建：
  - helper 源码 `9cf17b8de1844de343a87082fa5fa34ff7060741c98ead95f549a5ce4488f372`
  - helper EXE `fae493f7d8da76b48fb7dca02048485aae349fa945bb7740d9c5092316400a4b`
  - `dist/图纸上传助手.exe`
    `5eb1eb7f6fd813cdf0e996a80a970ad2f66aa51f09d3a11044d0fec5c40a5419`
- 当前待办仅为现场业务验收，并按现场策略决定是否发版。

## 6. 无 CAXA 离线开发

已实现 `FixtureBridge` 和 `CAXA_FIXTURE_ROOT` 离线启动模式；查询页在夹具模式
下不需要真实服务器或账号，并明确显示“离线夹具模式”。私有开发仓库包含
ProductFolder/Product 结构快照、合成 Part/文档/版次/流程、合成文件模板、
快照 SHA-256 校验和离线启动脚本。

该快照只用于查询页、文件名解析、树/文档归一化、PDF 预览、文件复制和纯
Python 回归。CAXA SDK、COM、权限、弹窗、缓存刷新、真实写入和网络性能仍需
在公司客户端验证。公开仓库不包含快照或真实业务文档。

## 7. 2026-12-01 Qt 预览版实现与验收记录

分支：`feat/qt6-frontend`

- 查询页左侧新增“设计树 / 查询结果”标签页。
- 设计树首屏只读取 ProductFolder；目录、产品、根 Part、Part 子项按展开动作
  逐级后台读取。
- 本机按账号缓存到 SQLite，再次启动先显示缓存。
- 查询结果右键新增“定位到设计树位置”。
- 新增 helper 命令 `products_in_folder`、`part_children_page` 和
  `part_children_sql`。
- 现场性能：目录 76 项约 1.6s；目录产品约 0.1s；产品根 Part 约 1.3s；
  `01.10` 的 481 个直接子项通过 CAXA 只读数据库约 0.03s。
- EAP 40 项分页保留为回退：第一页约 3.8s，后续每页约 0.32s。
- 当前全量单测 328 项通过；真实 Tk UI 49 项、工艺 Tk UI 2 项通过；
  边界验收 9 项和 `compileall` 通过。最新 HEAD 尚未重新构建预览 EXE。
- 产品排序修复后在 `2565702` 基础上再次通过 328 项单测和 `compileall`；
  属性复制与配置持久化后再通过 328 项；预览 EXE 重建和 12 秒启动冒烟通过。
- 名称查询改为 `search_parts_sql` 固定只读查询，图号/名称同时子串匹配；
  纯中文正常路径不再递归扫描全产品树。SQL 不可用时才回退 EAP。
- 查询期间按钮切换为“取消”，会终止在途 helper 并恢复输入；下一次查询重新登录。
- 现场名称查询：`排气组件` 约 0.30s，`压缩机机头` 约 0.04s，
  `防爆箱` 约 0.05s；`01.10` 首项正确。
- 当前本地预览 EXE：
  `outputs/release-v1.4.0-qt6-preview.4/CAXA-Drawing-Uploader-v1.4.0-qt6-preview.4.exe`
  SHA-256 `fd3646c97242edeace6656013c3f5de6552b37cae1a22ef1f6b3a17a4f3f0713`。

### 待现场验收

1. 删除旧 EXE，启动上述预览版并确认版本。
2. 验证中文名称、名称片段、图号、图号前缀和名称+图号文件名查询。
3. 验证查询中“取消”后可继续查询，无需重启。
4. 验证 `01.10` 大量子项加载、缓存命中及再次打开速度。
5. 验证右键“定位到设计树位置”对目录、产品、根 Part、归属/借用子项。
6. 如现场数据库配置不可用，确认自动回退 EAP 分页且写入路径不受影响。
7. 确认查询页的 SQL 仍只有 `part_children_sql`、`part_parents_sql`、
   `product_root_parts_sql`、`query_product` 与 `search_parts_sql` 五个
   固定入口，上传和所有关系/流程写入继续走 EAP。
