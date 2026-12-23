# 架构与实现说明

本文面向研发与代码评审人员，说明 CAXA 图纸上传助手的当前源码架构、关键数据流、容错状态机及重点修复设计。

---

## 1. 总体架构与模块地图

项目正式 `main` 使用 **PySide6 / Qt6** 上传与查询双页签界面，同时保留
**Tkinter** 上传/查询兼容代码和独立识别端。各入口共享 Python 业务编排和
C# x86 子进程（`caxa_helper.exe`），不依赖云端服务。上传、创建、删除、解除
挂接、流程写入及写前/写后安全校验仍只通过 EAP SDK；公共只读查询路径允许
helper 复用 CAXA 自带配置和 `CxDalDatabaseMgr` 执行代码内固定的只读查询白名单。

```text
app/
├── upload_main.py            # Tk 兼容上传入口、事件循环、busy 冻结、拖放与右键菜单
├── qt_main.py                # 正式 PySide6/Qt6 上传/查询入口与双页签/升版/写后同步路由
├── part_context.py           # 领域 DTO、三态 ReferenceState、ReadResult、PathState、PartReadPort 与 PartContextResolver
├── query_view.py             # Tk 独立只读查询页、文档表、预览/版本/流程视图
├── query_service.py          # CaxaQueryService 门面：PartReadPort、单命令优先级闸门、Tk 同名兼容与版本下载
├── query_errors.py           # 查询/取消共享异常，供门面与内部子服务复用
├── document_preview_service.py # PDF 页数、预览渲染与缓存（门面委托）
├── drawing_export_service.py # 单零件/子项/图号清单批量导出与 ZIP/清单（门面委托）
├── clipboard_files.py        # Windows CF_HDROP 真实文件剪贴板
├── diagnostics.py            # 脱敏诊断包、日志/SQLite 快照与清单
├── design_tree.py            # DesignTreeStore SQLite Schema v3 缓存（稳定边节点 ID、node_write_seq、children_staging 与 freshness）
├── design_tree_loader.py     # 目录、产品、根 Part 与分页子项加载、SQL/EAP 回退与分代缓存提交
├── design_tree_locator.py    # ProductFolder 规范路径/成员校验、OWNER/BORROW/PRODUCT/FOLDER/UPLOAD_ANCHOR 消歧与节点定位
├── query_logic.py            # 查询树、三态关系、文档分类、版本/流程展示的纯逻辑
├── upload_ui_logic.py        # 冻结快照、层级树展示模型、图号迁移、待核实业务文案格式化
├── upload_core.py            # 核心编排：预检、分类落盘、三阶段执行、补链回读、本批借用撤回
├── relations.py              # canonical relations 建模、成环/多归属检查、动态系列目录匹配
├── drawing_bundle.py         # manifest.json 校验、图号解析（01/02/03/04 与单字母工艺文档）
├── staging.py                # TaskStaging 任务独占 PDF 暂存、校验与原子提交
├── journal.py                # SQLite（WAL）持久化日志、批次防重、PID 任务锁与设备状态
├── recovery_verifier.py      # 面向业务证据的只读自动回读核实（上传/关系/流程）
├── upload_recover.py         # 命令行恢复工具（list / confirm / no-write / release-lock）
├── config.py                 # 原子配置保存与 Windows 64-bit DPAPI 凭据加密
├── update_checker.py         # GitHub Releases 每日后台检查、SHA-256 校验与原子覆盖更新
├── version.py                # 版本读取与比较（对应仓库根 VERSION）
├── qt_ui/
│   ├── design_tree_presenter.py # 两页共用的保留其余展开分支的目标链展开器
│   ├── upload_page.py        # Qt6 上传页与单图升版协调入口
│   ├── upload_design_tree.py # Qt6 上传页右侧设计树、覆盖层渲染与公共定位接入
│   ├── upload_plan_overlay.py # 纯 Python 上传计划覆盖层、计划节点 ID 与已有原件判定
│   ├── upload_tree.py        # Qt6 层级树、拖放和关系编辑
│   ├── query_page.py         # Qt6 设计树、查询、取消、定位、文档与预览
│   ├── query_preview.py      # Qt6 PDF 预览控件
│   ├── query_dialogs.py      # Qt6 查询结果选择与业务对话框
│   ├── upload_dialogs.py     # Qt6 上传编辑与确认对话框
│   ├── workers.py            # Qt 后台任务适配
│   └── theme.py              # Qt 主题与统一样式
└── caxa/
    ├── bridge.py             # 单锁子进程管线、stderr 300 行排空、session_generation 递增、非幂等写超时不重放
    ├── fixture_bridge.py     # 无 CAXA 环境下同步实现 PartReadPort / 新 helper 只读协议与三态 reference 的离线夹具
    ├── uploader.py           # 面向 CAXA 业务的 Part/Product/Drawing/Relation/Workflow 操作
    └── caxa_helper/
        ├── caxa_helper.cs    # Core：字段、基础工具与对象查找
        ├── PlmProductPartCommands.cs # PLM、登录、Product/ProductFolder 与 Part 命令
        ├── SqlReadCommands.cs # 固定只读 SQL、分页、导航与只读查询命令
        ├── WriteDocumentWorkflowCommands.cs # 创建、上传、文档写入/读取与流程
        ├── LinkAndProgramCommands.cs # Part 建链、关系窄查询与协议主循环
        └── DialogGuard.cs    # Win32/UIA 自动确认与弹窗守卫
```

> **边界提示**：`app/recognize_*` 等视觉识别模块已弃用；`agent-mcp/` 仅为冻结的一次性接入示例，与正式上传端核心演进保持隔离。

---

## 2. 文件暂存与内容绑定（`staging.py`）

- `TaskStaging` 为每次任务建立独占暂存目录，将用户选中的本地源文件复制到规范目标文件名（由 `expected_drawing_filename()` 生成），写入过程采用「先写临时文件 + 校验 SHA-256/文件大小 + Windows 大小写不敏感重名检查 + 原子替换」。
- 上传阶段 `uploader.upload_item()` **只读取暂存目录内的副本字节**，在写入前再次复核指纹，确保用户编辑图号或移动本地原文件后不会误传或污染源文件。
- 异常路径（如 `prepare` 阶段冲突、校验失败）自动清理临时文件并保障句柄/目录 `close()` 不泄漏。

---

## 3. 关系模型、已有原件与目录索引（`relations.py`、`upload_core.py`）

### 3.1 Canonical 关系来源

- 导入旧格式包（`assemblies` / `manual_borrows` / `item.parent_code`）时一次性归一化迁移为单一 `relations` 集合，后续增删改全在 `relations` 上进行，界面删除的边不会因刷新而复活。
- 分类决策在任何远端写操作之前写入 SQLite（`kind="decision"`），重启或重试时优先读取已记录决策。
- 归属/借用确定后先检查**有向成环**与**多 `reference=False` 归属**冲突。

### 3.2 `03` 整机查找与系列目录索引

- **整机 Part 优先**：`find_existing_machine_part()` 在预检和上传前先按 `03.*` 图号精确查询 Part；唯一命中直接复用，多条命中以 `machine_part_duplicate` 阻止；仅未命中时才走 `find_product_for_machine()`（先 `ProductPartLink` 反查，再回退精确 `IdentityNo` 与 `名称 + ProductFolder` 消歧）。
- **有界 Product 复核**：预检和写前检查中，精确 Part、Product identity、
  `名称 + ProductFolder` 均未命中时，用户填写的名称视为拟创建名称，直接计划
  创建 Product；该路径不得加载全量 Product 索引。全量根零件反查只保留给已有
  Part、Product identity 异常的兼容场景。
- **会话缓存系列目录**：helper 只读命令 `product_folder_index` 在会话内递归一次 ProductFolder 树（不扫描目录下 Product），Python 端 `load_series_folder_index()` 与 `resolve_series_product_folder()` 动态匹配实际目录名与别名组（`OM/OV/OW → OW系列`、`LSYZ`、`GPZ`、`QT`、精确 `NS`、`SFC/SFD`、`HT合同特殊/HGB系列` 等），`03.W6.*` 留白交人工指定。
- **整机 Part 名称**：`collect_machine_targets()` 解析现网预检回填的名称、人工 `machine_part_name`、整机图 `name` 并写入 `machine_part_name_resolved`。上传端自身不读取或 OCR PDF 标题栏；只有工艺文档的计划初始允许名称为空，预检无法从现网整机 Part 或整机图推断时写入 `machine_part_name_required=true`，Qt 上传页将其标为必填并阻止开始上传，`upload_bundle()` 也执行同样门禁。`CaxaUploader.ensure_machine()` 新建 Part 后调用 helper `ensure_part_name` 回读，复用已有空名 Part 时补写，已有非空名称原样保留。helper 命令只在 Part 名称为空时执行 `Name + Update()`，写后重新 `GetPart` 校验。
- **工艺文档树层级**：`UploadTreeWidget` 有整机图时以 03 整机图行作为整机 Part 父节点，组件图与工艺文档作为同级下级；只有工艺文档时创建仅展示的整机零件节点作为父级，不把它当作可上传条目或 CAXA 实体。
- **仅工艺文档的计划覆盖层**：`collect_planned_tree_nodes()` 在 `by_code` 没有 `03.*` 整机图条目时，会从预检确认的 `machine_products` 及工艺文档的 `machine` 宿主合成整机计划位置。已有 Product、缺少整机 Part 时生成挂在该 Product 下的计划 Part 行（名称取 `effective_machine_part_name`，不使用 Product 名称）；Product 缺失且目录存在时生成目录下的计划 Product。工艺文档 placement 锚定到该整机计划位置，`document_overlays_by_parent` 再挂到计划整机 Part，`resolve_upload_tree_target()` 返回 `planned_new` 而不再退化为 `pending_precheck`。

### 3.3 已有原件与真实关系预检

- `discover_existing_original_parts()` 按组件图号查询 CAXA 设计树已有 Part；`existing_relation_type()` 读取父件当前真实子关系：
  - 若父子已存在同类关系（归属或借用），预检置 `existing_relation=True` 并默认 `upgrade_only=True`，在 `active_relations_for_upload()` 中剔除该边避免重复挂接；
  - 若父子之间尚无同一条关系，且子件已在设计树存在原件，则把计划的 `own` 关系强制转为 `borrow` 并受 `upgrade_only` / `upgrade_only_user_set` 控制。
- 观察字段与计划字段分离：`existing_relation`、`existing_relation_type`、`existing_original` 只表示 CAXA 现网观察结果，`source` / `link_type` / `manual_override` 表示可执行计划；归一化、UI 预检结果合并和 bundle 重载都必须保留观察字段，并在重新预检时清除已失效的旧观察值。
- 上传执行顺序固定为：先实时 `refine_relations_from_tree()` 复核关系，再调用 `apply_existing_original_rules()` 计算已有原件默认值和 `upgrade_only`，最后用 `active_relations_for_upload()` 生成关系待办。已有边类型不得被无条件改写为 `borrow`；只有该边在 CAXA 中不存在时，才允许把计划 `own` 转为 `borrow`。
- 对已有原件勾选 `upgrade_only=True` 时，即使还存在自动匹配或人工指定的关系计划，也只执行 PDF 升版：上传器直接按既有 Part 挂接文档，不解析归属/借用父级，不写入或核验关系；流程只由已确认上传结果决定。

---

## 4. SQLite 日志、防重与恢复状态机（`journal.py`、`recovery_verifier.py`）

### 4.1 持久化结构与锁保护

- SQLite 启用 `WAL` 模式与 `busy_timeout=5000`，核心表包含：
  - `tasks`：以 `batch_id + server + port + user`（缺 `batch_id` 时兼容回退选中项内容摘要）确定任务身份；
  - `operations`：按 `upload`、`relation`、`workflow` 分阶段记录 `status`、远端 `object_id`、`class_id`、`class_name`、`iterator_no`、`link_type`、`detail` JSON（含源文件 SHA-256、流程覆盖 `drawing_ids` 等）；
  - `device_state`：按主机 `MachineGuid + 计算机名` 哈希保存本机 `PlmComApi.dll` 注册标记；上传端继续信任该标记以跳过后续 COM 检查，首次注册或 `CAXA_FORCE_PLM_REGISTRATION=1` 时由 helper 校验 PATH、实际重注并回读 COM 激活结果。
- **任务级独占锁**：`run_lock` 通过 PID 文件锁保护“查建任务 + 远端写操作”，并集成 Win32 `_pid_alive()` 存活性检测与 0 字节陈旧异常锁清理，避免多开并发写同时防止死锁卡死。
- **异常退出残留状态收敛**：`TaskJournal` 初始化时调用
  `reconcile_orphan_running_operations()`。任务锁 PID 仍存活时保持
  `OP_RUNNING`；死锁、陈旧锁或超过保护期且锁已消失的 `OP_RUNNING` 会保留
  原阶段和 `detail`，转换为 `OP_PENDING`，同时把任务标为 `TASK_PENDING /
  aborted`。该转换只表示远端结果不明，不触发任何 CAXA 重放。

### 4.2 状态流转与后台自动核实

- **写前落盘**：任意非幂等写入前写入 `OP_RUNNING`；进程崩溃或下次加载任务时，`OP_RUNNING` 自动视为 `OP_PENDING`（待核实），**绝不自动重放**。
- **只读后台核实**：UI 点击「核实待定结果」只做列表多选，随后由 `_recovery_worker()` 在后台线程调用 `recovery_verifier.py`：
  - 上传：按宿主 Part + 目标文件名/后缀刷新回读 `part_drawings(refresh=True)` 验证 `object_id`、`class_id`、`iterator_no`；
  - 关系：调用 `verify_relation_pairs()` 按父件 `link_endpoints` 校验证实关系已存在；
  - 流程：调用只读 `workflow_info` 严格比对 `state == 2` 与关联文档 ID 集合。
- 人工确认“未写入”时，通过 `mark_no_write_in_plan()` 清除行内旧 ID/版次恢复为“待上传”，并在 `batch_id` 与当前 CAXA 账号一致时支持立即重试。

---

## 5. 仅限本批新建借用的原地撤回实现

为在不引入全量删改风险的前提下支持同批误挂借用的原地修正，撤回链路贯通以下四层：

1. **范围筛选（`journal.py` / `upload_core.py::batch_undoable_borrows`）**：仅筛选当前任务 `batch_id` 下满足 `stage="relation"`、`status="OP_OK"`、`link_type="borrow"` 且 `detail` 携带 `created_by_batch=True` 与 `parent_id/child_id/link_id/link_class_id` 的边；若任务存在 `OP_PENDING` 或已确认/待核实的流程记录，则整体拒绝撤回。
2. **写前真实回读与锁检查（`upload_core.py::undo_batch_borrow` & `uploader.py::unlink_batch_borrow`）**：获取任务级 `run_lock` 后按 `parent_id` 回读 `part_info(refresh=True)` 的 `link_endpoints`，确认目标 `link_id` 依然存在且 `reference=True`。
3. **C# 二道硬防线（`caxa_helper.cs::CmdUnlinkPartRelation`）**：接收参数 `require_reference=true`，实际调用删除前再次查验目标 `Part2Part` 链接属性确实为借用引用关系（`Reference == true`），仅删除链接关系自身，绝不删除任何 `Part` 或图纸实体，且删后复核确认已从父子列表消失。
4. **日志与界面同步（`upload_main.py`）**：
   - 结果不确定时写回 `OP_PENDING`（`relation_unlink_uncertain`）；
   - 撤回成功后把 `operations` 记录更新为 `OP_UNLINKED`，`upload_main.py` 右键菜单「**撤回 CAXA 借用（仅限本批）…**」在受 `set_busy()` 保护的状态下完成二次确认对话框后清理本地对应关系边，不引发重新挂接复活。

补充实现边界：

- `undo_batch_borrow()` 在取得锁之前不执行任何远端写。`JournalBusy` 与
  已有待核实操作改为 `undo_borrow_busy` / `undo_borrow_pending_block`
  阻止错误，不抛出 `PendingVerificationError`，因此 UI 不会误把目标关系
  改成待核实，也不会丢失 `created_by_batch` 撤回入口。
- `batch_unlinked_borrows()` 读取本批当前时点的 `OP_UNLINKED` 墓碑。
  加载清单时先移除对应本地关系，再恢复仍可撤回的 `OP_OK` 关系；
  原始 `manifest.json` 重新打开不会复活已撤回借用。
- 墓碑使用当前 upsert 后的 operations 记录：同一关系重新挂接成功并写入
  `OP_OK` 后，旧墓碑自然失效，允许后续按新证据再次撤回。

上传页“开始上传”在以下条件会自动转到既有 `start_manual_borrow()`：

- 当前没有勾选任何带图号的待上传 PDF；
- 方案中存在 `link_type=borrow` 且来源为手工计划、或子件不在本批图号中的
  既有对象关系。

该分支只调用 `apply_manual_borrows()`，只读查找已存在的父/子 Part 并写入
`reference=True` 借用关系；不创建 Part、不检查 PDF 内容、不上传或升版文档。
“规范并预检”遇到同一纯关系方案时只提示无需图纸预检，不弹阻断错误。不另设
“仅建立借用关系”按钮。

---

## 6. `CaxaBridge` 与 `caxa_helper.exe`（`bridge.py`、helper partial 文件集合）

- **源码组织与构建指纹**：`caxa_helper` 由 6 个 `partial class CaxaHelper` 的
  `.cs` 文件组成（见 §1 模块地图）。`build_helper.ps1` / `build_all.ps1` 只编译
  这 6 个固定文件，按文件名排序拼接后计算聚合 SHA-256 并写入
  `build/caxa_helper.json`；同目录 `dump_api.cs` / `smoke.cs` 不参与 helper 构建。
- **子进程管线**：`CaxaBridge` 使用同一把锁串行管理子进程启动、`login` 状态与标准输入/输出收发；启动后立即启动独立后台线程持续排空 `stderr` 并保留最近 300 行，避免缓冲区写满挂死并在超时/崩溃时作为诊断附加到 `CaxaError.detail`。
- **读写命令分界**：
  - `READ_COMMANDS`（包含 `product_folder_index`、`part_info`、`part_drawings`、`find_product_by_part`、`workflow_info` 等）查询超时可安全报错并按规则清理会话；
  - `WRITE_COMMANDS`（包含 `upload`、`create_part`、`link_part`、`unlink_part_relation`、`start_workflow` 等）发生 `timed_out` 或 `response_lost` 一律标记 `uncertain=True` 交上层待核实，**禁止重试**。
- **C# 健壮性加固**：
  - 每次序列化前捕获异常、扩大 `JavaScriptSerializer.MaxJsonLength = int.MaxValue` 防大图纸树超限，并在异常退出路径确保 clean logout；
  - 写命令在 `Insert()`、`LinkSubPart`、物料更新或流程建链发生局部异常时统一输出结构化 `WriteError` 证据（`partial`/`uncertain`/已知对象 ID）；
  - 弹窗自动确认器使用 `_autoLock` 与受限查找 `FindOwnedWindowByTitle` 避免锁内死锁，严格校验 `Button` 控件类型、Win32 返回码与 UIA `SelectionItem`/`Toggle` 状态。
- **新文档重复版次诊断**：当前不改变 `attached`、成功/待核实和重试逻辑，只增加
  结构化 trace。每个上传项记录：
  - 上传前 `part_drawings` 查询耗时、匹配文档及其 iterator/history；
  - staging 文件名、大小、SHA-256 和 helper `upload` 调用开始/结束时间；
  - helper 原始返回中的 `attached/method/object_id/class_id/iterator_no/partial`
    及诊断字段；
  - 写后刷新查询、目标文档定位、版次/历史比较和最终分类；
  - journal 从 `OP_RUNNING` 到最终状态的关键转换。
- **上传诊断断环与序列化兜底**：
  - `uploader._detach_trace_value()` 使用祖先栈深拷贝 trace，允许普通共享引用，
    遇到真实循环引用时写入 `<circular-ref>`；
  - helper 原始响应中的嵌套 `upload_trace` 在写入 `last_upload_trace` 前剔除，
    收尾时再写回断环副本，避免 `r["diag"]` 与 trace 相互引用；
  - `upload_core._safe_json_dumps()` 先正常序列化，遇到 `TypeError`/`ValueError`
    时递归清洗为无环 JSON；诊断字段问题不得逃出上传循环并覆盖实际写入结果。
- `CaxaUploader._find_matching_drawing()` 先做 Unicode NFKC 归一化，使全角/
  半角括号等兼容字符等价，再忽略空白；图号、中文名或其他实质字符不同仍不会
  匹配，避免把不同图纸误合并。
- `relations.normalize_code()` 统一剥离末尾 `.PDF`。单图升版在 `draw_no`
  为空时可以从 Drawing 文件名回退提取图号，但 `.PDF` 不得进入图号或
  `Z03.* → 03.*` 的所属整机推导。
- helper 的 `DrawingDrawNo()` 优先读取 `DrawNo`，为空时回退实例属性
  `drawno/DrawNo`；`part_drawings`、`query_part_documents` 和上传匹配均使用
  该值。Python 端若仍收到空 `draw_no`，再从规范文件名的图号前缀解析。
  离线 `FixtureBridge` 使用同一回退顺序，保证合成快照能覆盖现场属性差异。
- 私有开发仓库的 `fixtures/caxa/2026-12-09/` 固化同一 Part 下中文/英文括号
  名称、空 `draw_no`、有效 `drawno`、两个 Drawing 和三次任务时间线。公开
  回归在临时目录构造同形快照，断言上传匹配命中旧 Drawing，以及 `09:44`、
  `09:59` 取消任务没有新增对象且不得重传。
- **重复对象框确认加固**：
  - `SelectOptionAndVerify` 只匹配真实 Button 控件，先读已有选中态，再依次使用
    UI Automation、`BM_CLICK` 和 `WM_LBUTTONDOWN/UP`，每次都以
    `BM_GETCHECK == 1` 回读成功为准；
  - 导入确认按钮改用 `PostMessageW`，自动确认轮询在启用期间缩短到 80ms，避免
    同步 `BM_CLICK` 阻塞轮询或与人工点击抢点。
- **单图升版自动确认**：`explicit_upgrade=True` 随清单项传到上传器；即使旧
  Drawing 预读暂时漏匹配，用户明确选择“为此图纸升版”也会授权重复对象框选择
  “追加新的版次”。单图升版传给 helper 的 `auto_confirm` 必须为
  `append_iteration`，普通新图上传仍禁止自动追加。
- **既有不规范图号单图升版**：查询页为已存在文档生成
  `explicit_upgrade + existing_original + single_document_upgrade + target_part_id`
  上下文；`drawing_bundle.item_problems()` 只在四项同时成立时放宽旧图号格式，
  普通新上传仍阻止。`CaxaUploader.upload_item()` 继续作为唯一写入口，经同一
  暂存、journal、重复版次确认和写后回读链路，直接对 `target_part_id` 调用
  `attach_file()`；该模式不创建 Part、不迁移图号和目录、不修改物料编码。

---

## 7. UI 并发模型、配置安全与自动更新

- **UI 并发隔离**：点击执行上传、预检、核实、撤回借用时由 `set_busy(True)` 冻结全部输入控件与菜单操作；后台工作线程只读取 `snapshot_settings()` / `snapshot_manifest()` 产出的只读字典副本，所有 UI 变更通过事件队列回到主线程；`_poll_events()` 在 `finally` 中安全重调度（附带窗口 `winfo_exists()` 销毁防护），日志文本框硬上限 5,000 行。
- **配置与 DPAPI**：`config.py` 通过同目录临时文件 + `fsync` + `os.replace` 原子保存设置，避免写入中途截断；Windows DPAPI 调用显式声明 64 位指针/结构体 ctypes 参数与返回签名（`argtypes`/`restype`），防止 64 位地址截断导致解密异常。空密文表示合法的空密码，非空密文在当前 Windows 用户下解密失败则单独报告；上传页和独立查询配置都会要求重新输入，禁止把恢复备份后解不开的旧密文静默覆盖为空密码。
- **自动更新器（`update_checker.py`）**：严格校验 GitHub Release API 与资产下载地址 HTTPS 合法性，强制逐块核对 `sha256:` digest；替换旧 EXE 时先写出临时新文件与 `.old-时间戳` 备份，再以原子替换更新原安装路径，若替换或新版首次拉起失败则自动回滚旧文件并记录 `%LOCALAPPDATA%\caxa_upload_journal\update_error.log`。

---

## 8. 性能优化要点

1. **Part 优先免扫全库**：已有 `03` 整机不再加载全库上千个 Product 索引，直接精确查 Part。
2. **会话内索引与回读缓存**：helper 在单次连接会话中缓存 `product_folder_index`（目录骨架、canonical path、folder ID 和目录对象）；`product_folder_paths` 只解析目标 Product 自身的 `RelatedProductFolders()`，不再遍历每个目录的 `RelatedProducts` 构建全库反向路径表。每条 Part 关系优先通过子件侧 EAP 查询读取，旧 helper 才回退 `part_info`；每轮关系补齐回读内缓存节点查重但不跨轮缓存关系证据（保障每次回读真实有效）。
3. **单次长连接复用**：同批上传与后续回读尽量复用同一登录进程，只在出现 `EAP` 会话不可逆故障或显式超时时才重建 helper 进程。
4. **ProductFolder 对象复用**：会话首次目录索引同时缓存 canonical path、folder ID 和 ProductFolder 对象；目录展开直接枚举缓存对象的 `RelatedProducts`，避免每次从根目录递归查找。查询页与上传页预连接会后台构建该映射。

## 9. 图纸与装配关系查询标签页（已实现）

本节以正式 Tk 端为主线；Qt6 预览端复用相同查询服务、数据协议和只读边界，
界面差异及设计树扩展见 §10。

### 9.1 UI 结构

- 主窗口顶部使用 `ttk.Notebook`：
  - `上传`：保持现有上传界面和状态机；
  - `图纸查询`：由 `app/query_view.py::DrawingQueryView` 实现的独立只读页。
- 查询页主体已经落地：
  - 顶部：图号输入、查询、账号复用复选框及独立账号配置；
  - 中部：左右分栏，左树右表；
  - 右侧：上文档表、下预览/工作版本/流程；
  - 右侧垂直分栏初始约 `38% / 62%`，文档区更小，预览/版本区更大；
    用户仍可拖动分割条调整。
  - 右键菜单：查看、工作版本、流程。
- 查询页使用独立 `CaxaQueryService`、`CaxaBridge`、忙状态和后台线程，不读写
  上传 `manifest`、上传 journal 任务锁或待核实列表。
- `app/query_logic.py` 负责有限层级树、文档分类、大小/状态文案、版本和流程
  归一化；该模块可离线单测。
- 左树选择事件会区分目录、产品、原件和直接子项。选择 Part 时后台重新读取其
  直接文档，右侧表格同步切换，并在下方显示图号、物料编码、产品目录、归属上级
  和子项统计等属性。
- 查询输入由 `normalize_query_input()` 兼容图号、`图号 中文名称.pdf` 和名称片段。
  多个命中时通过 `choose_part_search_result()` 打开有限结果表，避免静默选择。
- 文档表右键菜单和 `Ctrl+C` 共用 `_copy_selected_document()`：先下载当前版本
  PDF/EXB/DWG 等原文件到查询缓存，再通过 `clipboard_files.set_file_clipboard()`
  写入 Windows `CF_HDROP`，同时提供 Unicode 路径文本格式。
- 查询页复用上传页的 `Panel.TFrame`、`Upload.TButton`、`Toolbar.TButton`、
  `Drawings.Treeview` 和 `Panel.TCheckbutton` 样式。

### 9.2 helper 只读命令

实际新增或聚合以下只读命令：

1. `query_part_navigation`
   - 精确查唯一 Part；
   - `Part.ParentParts()` 在当前 EAP 2011r3 常返回空占位；真实归属上级通过
     `PartPartLink(1037)` + `ParentAssemblyPart` / `SubAssemblyPart` 精确反查，
     并读取小写 `reference` 属性过滤借用上级；
   - 显示器 Product 上下文沿真实归属链向上寻找，`ProductPartLink(1036)` 负责
     `03.*` 整机与实际 Product 的关联；`01/02/04` 固定产品先走精确 Product
     查询，避免每次都执行全库总装关系查询；
   - 借用上级初版不返回，但借用子级必须返回。
2. `query_part_documents`
   - 返回 `1002/1003`、3D 和其它文档的当前属性；
   - 至少包括名称、文件状态、文件类型、创建人、创建时间、描述、复查员、
     核对、历史数、临时元数据文件大小。
3. `download_document_version`
   - 将指定 Drawing/CappDocument 的当前或历史版本显式下载到应用缓存；
   - CAXA SDK `DownLoadFile(filePath, IsConvert)` 的参数是完整目标文件路径，
     不能传目录；实践优先由 `IDocmentManager.DownloadIterationFile` 写入唯一
     临时缓存目录；
   - 不依赖 `CAXA EAP\1.0\temp~~` 长期存在；
   - 文件名和扩展名保留，供 Windows 文件关联打开。
4. `drawing_workflows`
   - 通过 Drawing 的 `DocumentOfWFInstance` 关系反查；
   - 仅返回 `WFProcessInst`；
   - 返回状态、创建人、创建时间、描述、`template_id`。
5. `find_products_by_part`
   - 使用 `ProductPartLink(1036)` 的
     `ProdWithTopAssembly` / `TopAssemblyInProd` 角色反查 Product；
   - 作为 Part 直属 Product 关系为空时的只读兜底。
6. `find_part_relation`
   - 按 `parent_id` + `child_id` 通过子件侧 `Part2PartLink(1037)` EAP
     查询返回单条关系的 `exists`、三态 `reference`、`link_id` 和
     `link_class_id`；
   - 子件查询不可用时才回退父级 `Children` 枚举，不可读端点保持 fail-closed；
   - 上传关系预检、逐条建链前后核对和整批最终回读优先使用该窄命令。

`product_folder_paths`、`part_info`、`drawing_history`、`related_objects`
和现有 `query_objects` 继续复用。`product_folder_paths` 现在按目标 Product
解析 canonical 目录；`verify_cached_part` 使用 `part_basic_by_id`，
`part_info` 保留给完整诊断和旧 helper 兼容回退。新增命令全部登记在
`bridge.READ_COMMANDS`，丢失响应时可安全重试。

查询性能的关键路径不再构建全库 ProductFolder→Product 反向路径索引。
`query_part_navigation` 与 `product_folder_paths` 都从目标 Product 的
`RelatedProductFolders()` 解析所属目录，目录骨架索引只遍历 ProductFolder
本身并缓存 canonical path、folder ID 和目录对象。现场同一查询从约 `34.9s`
降至约 `0.34s`。
- 反向定位前，`resolve_cached_product_folder()` 将产品目录候选解析为
  `DesignTreeCache.folder_path_exists()` 能从 `root` 到达的完整路径。CAXA
  导航返回的短目录名只作为查询提示；若接口返回规范目录，以规范目录重写缓存键，
  防止 `folder:w30 -> product:*` 这类孤立分支导致真实节点无法展开。

### 9.3 PDF 预览

- `CaxaQueryService.pdf_page_count()` 读取总页数，
  `render_pdf_page()` 将页码限制在有效范围后调用
  `render_pdf_preview(page_index=...)`。每页由后台 worker 使用
  `pypdfium2 + Pillow` 渲染 PNG，并按 PDF 路径、大小、修改时间、目标尺寸和
  页码生成缓存键。
- Tk 预览在后台线程下载/渲染，主线程用 Canvas + `PhotoImage` 显示，支持
  上一页/下一页、`PgUp/PgDn`、左右旋转 90°、适应窗口、100%/加减缩放、
  `Ctrl+滚轮` 和拖拽。
- Qt 预览使用 `QtPdfPreviewWidget`：`QGraphicsView` + `QPixmap` 显示当前页，
  工具栏与快捷键提供同样的翻页、旋转、缩放和拖拽；单图升版对话框的本地 PDF
  与 CAXA 对照区均复用该控件。
- 查询页先显式下载到 `%LOCALAPPDATA%\caxa_query_cache`，再渲染；CAXA 临时
  目录只作 SDK 内部中间路径。
- EXB/DWG 及其它类型不进入嵌入预览；选择后显示“右键查看”，避免引入
  ActiveX 嵌入和额外 CAD 渲染依赖。
- PyInstaller 上传端通过 `--collect-all pypdfium2` 打包 PDFium 运行文件。

### 9.4 外部打开

- 所有“查看”统一调用 Windows 文件关联。
- 下载缓存必须保留原扩展名，例如 `.pdf`、`.exb`、`.dwg`。
- Windows 关联失败时提示配置关联，不静默改用其他程序。

### 9.5 缓存与并发

- 缓存按 `document_id + version_object_id + extension + size` 命名，避免不同
  版本混用。
- 唯一缓存目录仍包含文档/版本/大小键，但缓存文件本身按 CAXA 显示名称保存，
  例如 `03.HX21.E20H-03 呼吸空气压缩机.pdf`；Windows 文件关联打开时显示同一名称。
- 不缓存可变的 Part/文档元数据；每次搜索仍读取当前 CAXA 结果。持久缓存仅保存
  已显式下载的文件和 PDF 预览 PNG，避免显示过期图纸或流程状态。
- 查询初始列表先用 CAXA 现有元数据快速显示；缺失文件大小在后台逐项下载当前
  版本补齐，切换新查询后旧补全任务在下一文件前退出。
- helper 下载、外部打开和查询均可超时；查询失败不清空已有结果。
- UI 使用独立后台 worker，不阻塞上传页，也不复用上传 helper 进程。
- “工作版本”和“流程”表按当前右侧宽度重新分配列宽，避免描述、文件大小和
  基线列在默认窗口中只显示半列。

## 10. Qt 预览版查询、设计树与定位

- 查询页 PDF 预览和单图升版对照均使用 `QtPdfPreviewWidget`。翻页时只请求目标
  页 PNG，旋转和缩放优先作用于已加载页面图；切换文档或版本时旧请求编号失效，
  防止迟到页图覆盖当前文档。
- 查询页左侧使用 `QTabWidget`，包含“设计树”和“查询结果”两个标签页。
- `app/design_tree.py::DesignTreeCache` 按服务器、端口和用户名隔离 SQLite
  缓存；不同账号不共享设计树。
- 首屏只同步 `product_folder_index`。展开目录调用
  `products_in_folder`，展开产品调用 `product_root_parts`，展开零件调用
  `part_children`；每次只读取一个直接层级。
- 大量 Part 子项使用 `part_children_page`，默认每页 40 项。helper 保存当前查询
  迭代游标，Qt 每收到一页立即追加节点并继续后台读取下一页。
- 查询页优先使用 `part_children_sql`：通过 CAXA 自带 `CxDalDatabaseMgr`
  读取固定只读 JOIN，数据库连接配置由 CAXA DLL 内部处理。SQL 失败时自动回退
  到 EAP `part_children_page`。
- Part 搜索优先调用固定只读 `search_parts_sql`，同时匹配 `IdentityNo` 与
  `name`；排序依次为图号完全匹配、图号前缀、图号包含、名称完全匹配、名称
  前缀、其余名称包含。关键词最多取前 200 个字符，结果上限默认 100、最大
  500；SQL 字面量会转义单引号。
- 名称查询正常路径不再调用全产品树递归 `find_part`。只有只读 SQL 路径失败时，
  才按兼容逻辑回退 `query_parts` 或 `find_part`；回退调用有超时，并可通过
  “取消”终止。
- 查询期间主按钮切换为“取消”。`CaxaQueryService.abort()` 会清空当前 bridge
  和账号会话，`CaxaBridge.abort()` 不等待收发锁、直接终止在途 helper；Qt 页面
  同时递增查询、导航、下级树和预览请求编号，使旧线程结果失效。输入控件随即
  恢复，下一次查询重新登录 helper，不再要求重启应用。
- `part_children` 使用 `Part2PartLink(1037)` 的 EAP 高级查询，不再调用会枚举
  所有子对象完整属性的高层 `Part.Children()`。
- 设计树节点保存 `kind/object_id/identity/name/reference/parent_id`，点击 Part
  节点复用查询页的文档、预览、版本和流程读取。
- “查询结果”右键“定位到设计树位置”会沿真实非借用上级回溯 Part 路径，加载
  对应目录、产品和各级 Part 缓存后展开并选中目标节点。
- 所有设计树读取均为后台线程；主界面不等待 CAXA 返回，失败时继续显示已有缓存。
- 查询属性表使用透明只读 `QLineEdit` 作为单元格编辑器，支持鼠标拖选、复制和
  原生右键菜单；属性排序关闭，保持业务字段顺序。
- 查询页复用上传页配置时按连接签名持久化一次。上传页保存前重新读取最新配置，
  仅覆盖上传字段，保留 `query_reuse_upload_config`、设计树排序等并发新配置。
- `part_children_sql`、`part_parents_sql`、`product_root_parts_sql`、
  `query_product` 和 `search_parts_sql` 是当前设计树的固定只读 SQL 入口，
  均不接受任意 SQL、表名或数据库连接参数。连接由
  `CxDalDatabaseMgr` 从 CAXA 自身配置建立，helper 不读取、记录或保存数据库
  密码。不得把该例外扩展到写入或通用查询接口。
- 无缓存定位先用 `query_logic.build_owner_chain_to_roots()` 从目标 Part 向上
  读取非借用父级，遇到 Product 根 Part 立即停止，再用 `part_children_sql`
  自上而下展开。父链优先调用 `part_parents_sql`，根零件优先调用
  `product_root_parts_sql` 固定 JOIN；SQL 不可用时才逐级回退 EAP。
- `query_part_navigation` 的精确图号选择优先调用 `search_parts_sql`，避免
  EAP `OP_Contain` 对 `05` 等短图号只返回前 500 条时漏掉精确原件。
- Product 名称查找的 `query_product` 改为固定查询 `T_Product`，避免
  `_svc.QueryProduct()` 在部分名称/数据组合上抛出
  `ArgumentOutOfRangeException(index)`；返回仍按名称精确过滤并用实际
  ProductFolder 消歧。
- 上传页右侧设计树复用同一 `DesignTreeCache` 账号缓存。预检完成后
  `apply_precheck_info()` 调用 `merge_precheck_machine_nodes()`，把已知的
  ProductFolder、Product 和整机 Part 增量合并；合并保留原有同级节点，新节点
  标记为 `partial`，展开时仍按正常懒加载补齐完整兄弟集合。
- 上传页显示设计树时由 `warm_connection()` 后台预连接 `CaxaQueryService`，
  避免第一次展开或选中上传行时再承担 helper 登录耗时。预检回调删除重复的
  `refresh_tree()`，一次计划刷新同时完成计划变更覆盖层和定位。
- 上传清单右键「在设计树里定位」直接调用
  `QtUploadPage.locate_in_side_design_tree()`：设计树隐藏时先展开右侧面板，
  再复用当前上传计划、关系和预检信息定位现网原件或计划变更节点。该入口不再
  向主窗口发出切到查询页的定位请求。
- 预检信息用于已有原件/计划变更判断、挂接父级、计划节点和已知机器树节点；
  普通已有零件若只有图号与 Part ID、无法确认产品目录与父级链，仍保留按需
  `navigate` 的真实路径回退，禁止根据图号猜测缓存位置。
- 预检为每个受影响宿主 Part 读取一次 `part_drawings`，复用上传的
  `draw_no/name` 匹配规则生成 `document_states`。右侧设计树据该状态区分
  `新增`、`图纸新增`、`图纸升版`、`工艺文档新增`、`工艺文档升版`：
  已有 Drawing/CappDocument 作为合成文档节点挂在真实归属 Part 下，新增 Part
  仍显示为 `【新增】` Part 节点，借用分支不重复挂计划变更。

## 11. 上传前预计挂接上级

- `relations.relation_parent_preview()` 按零件汇总全部计划关系，分别返回
  `own_parents`、`borrow_parents`、是否仅升版和关系提醒。
- Tk 的“所属图号 / 预计上级”和 Qt 的“预计挂接上级”列直接显示
  `归属 X；借用 Y`；选择仅升版时追加“不写关系”。
- CAXA 预检结果窗口使用同一汇总数据列出预计挂接位置，最多展示 40 行，完整
  结果保留在层级树。
- `01.*` 零件出现同一系列借用时生成提醒；借用父级是子件图号前缀时使用更强
  的“更宽图号前缀”说明。提醒不改变自动关系，也不阻止上传，操作员仍需通过
  关系行人工确认或勘误。
- 对既不在本批、也没有显式 own relation 的新组件，预检调用
  `resolve_planned_parent_anchors()`：按最近图号候选从 `DesignTreeCache`
  查唯一父级 Part，再以 `part_basic_by_id` 复核 live identity，把
  `planned_parent_code`、`planned_parent_part_id`、名称和来源写回 item。
- 上传页设计树 overlay 与上传清单都使用同一 planned parent 字段；上传执行
  通过 `explicit_parent_id` 直接复用已复核 Part ID，不再按短图号运行
  `query_parts`。锚点身份失效时以 `resolve_parent_anchor` 阻断；人工修改
  item 或切换到不同 own relation 时清除旧锚点，必须重新预检。
- 该汇总只读取本地规范化后的 `relations`，不产生额外 CAXA 查询。

## 12. 工艺文档 `-EN` 与人工机型覆盖

- `drawing_bundle.process_machine_code()` 是工艺文档推导所属整机/半成品的唯一
  入口。它先去掉单字母前缀，再仅移除末尾 `-EN`；普通零件和整机图号不走该规则。
- `load_bundle()` 在字段校验前调用 `migrate_legacy_process_machines()`，只修复
  `machine == process_machine_code(code) + "-EN"` 的旧格式，不覆盖其他人工值。
- `machine_override_candidate()` 检测工艺文档的整机号是否偏离推导值；
  `manual_machine_override` 保存 `inferred_machine` 与 `confirmed_machine`。
- Qt/Tk 编辑窗口在结构校验通过后，如存在派生冲突会再次确认。确认后记录覆盖，
  后续预检和上传通过 `item_problems()` 接受；取消则留在编辑窗口。
- 覆盖记录与当前图号和当前整机号绑定。任一值变化后旧记录失效，必须重新确认。

## 13. 工艺文档跨整机借用

- `query_part_documents` 从 `CompositeEntity.Link as IEAPPart2DrawingEntity`
  返回 `reference`、`link_object_id`、`link_class_id`；查询表沿用设计树关系色：
  `Reference=False` 为归属绿色，`Reference=True` 为借用橙色。
- 服务层新增 `CaxaQueryService.borrow_process_document()`，命令
  `borrow_process_document` 是单次非幂等写入，超时或响应丢失不得自动重放。
- helper 的 `CmdBorrowProcessDocument` 只接受 `source_part_id`、
  `target_part_id`、`document_id=1003`：
  1. 从来源 Part 的 `GetAllMaterDrawing()` 中确认文档确实属于该来源；
  2. 目标 `IdentityNo` 必须以 `02.` 或 `03.` 开头；
  3. 通过 `document.GetLink(targetPart)` 检查已有关系，借用关系直接作为成功
     no-op，归属关系阻止；
  4. 调用目标 Part 的 `ReferenceToMe(document)`。CAXA EAP 内部执行
     `LifecycleControl.Reference(targetRaw, "DrawingInPart", documentRaw, true)`；
  5. 刷新目标 Part 与文档后再次 `GetLink()`，只有 `Reference=True` 才算成功。
- Qt 工艺文档表启用 `ExtendedSelection`，支持 `Ctrl` / `Shift` 多选。来源表
  右键“借用”只把文档和来源 Part 放入应用内借用剪贴板，不执行远端写。
- 用户切换到目标 `02.*` 半成品或 `03.*` 整机后，在其“工艺文档”页签右键
  “粘贴”；该操作只
  执行借用写入，不提供归属粘贴，因此菜单不额外区分粘贴类型。
- 借用剪贴板为空时，“粘贴”动作不加入可见右键菜单；只有成功执行过“借用”
  后才显示。
- 粘贴时逐个文档执行 `borrow_process_document`，任意一项结果不确定时停止后续
  写入并提示人工核实；每次粘贴结束后清空借用剪贴板。
- 前端只传对象 ID 和固定命令；目标整机 ID 由已登录查询会话的
  `query_part_navigation` 解析。所有校验和关系写入仍在 helper 内再次执行。
- 写入返回 false、关系回读不到或抛异常后是否已写入无法确认时，界面提示刷新
  目标整机文档并人工核实，不提供自动重试。

## 14. 打包导出、诊断包与设计树排序

- `config.DEFAULTS` 新增 `last_export_dir`；`QtExportDrawingsDialog` 初始化时
  读取该目录，存在则作为默认输出目录。
- 点击“开始导出”并通过目录校验后，先合并当前配置并写入 `last_export_dir`，
  失败或取消导出也不会忘记本次选择。
- `latest_only` 从 Qt 选项传入 `export_drawings_package()` 和
  `export_drawings_by_code_list()`。
- `query_logic.select_latest_export_documents()` 按
  `ClassID + DrawNo/名称提取图号` 分组，用创建时间、iterator 数字、
  Object ID 依次排序，仅保留最新记录；被去除数量写入
  `version_duplicates_skipped` 并计入过滤跳过。
- 关闭选项时维持原行为：所有记录都导出，同名目标继续添加 `_(2)` 等唯一后缀。
- 导出范围支持当前零件、当前零件加全部直接子项、递归全部下级，或粘贴
  ERP/Excel/文本图号清单按图号批量导出；可按文档类别、PDF/CAD/全部文件类型和
  全部/仅发布状态过滤，支持平面目录或按零件分目录、CSV 清单和可选 ZIP，
  并可在运行中取消。
- `diagnostics.py::export_diagnostic_bundle()` 生成脱敏 ZIP：配置中的
  password/token/cookie/auth/DPAPI 字段替换为占位符，最近任务和待核实操作生成
  摘要，SQLite 通过只读备份合并 WAL；日志单文件最多保留末尾 5 MiB，设计树
  SQLite 超过 50 MiB 时不直接打包并记录跳过原因。包内 `manifest.json`
  记录每个包含项的大小、总大小及跳过项。
- 设计树排序支持图号/名称各自升序或降序，选择写入
  `design_tree_sort_mode`；产品按显示名称排序，Part/根零件按图号排序。上传页
  保存配置时会重新读取最新配置，不能覆盖查询页刚写入的排序模式。

## 15. 统一 Part 上下文、设计树定位与查询解析

> **状态（2026-12-11 起）**：本节描述 `feat/qt6-frontend` 的现行架构。统一
> `PartContextResolver` / `DesignTreeLocator` / `DesignTreeLoader` /
> `DesignTreeStore` 已落地，查询页、上传页、`FixtureBridge`、Tk 同名公共接口
> 和 `CaxaQueryService.navigate()` 均使用同一解析链。后续变更须遵守
> [`CORE_CONSTRAINTS.md`](CORE_CONSTRAINTS.md)，保留现有兼容与迁移边界。

仍保留三项有意设计的保守边界：target-scoped `product_folder_paths` 在目录骨架
局部失败时仍通过目标目录关系和目录树复查证明路径，无法证明时返回不完整；
Schema `v3` 与内存 `freshness` / TTL 参数按现场耗时逐步校准；固定只读
`WITH (NOLOCK)` SQL 始终排除在上传写前查重和写后回读之外。

当前公共入口已经是稳定维护边界。页面、helper 协议和派生缓存可以继续优化，
但破坏性调整必须提供兼容或迁移方案，不能用“预览版可随意替换”作为理由删除
已确认的公共语义。

固定只读 SQL allowlist、EAP 写入边界和上传计划覆盖层继续保留。页面依赖
Resolver/Locator/Loader 及其领域结果，不直接拼接 helper 命令、SQL 表名或缓存
node ID。`DesignTreeCache` 是实现层；其派生数据可经评审后迁移或重建，上传
journal 与写后权威回读不属于查询缓存。

### 15.1 统一架构解决的既有问题

- 查询页搜索拿到候选后放弃已知 `part_id`，重新调用
  `query_part_navigation(identity)`，再串行读取文档。
- 查询页点击设计树节点时已有 `part_id`，仍重新按图号搜索候选、读取 Product、
  父链和全部直接子项。
- `query_part_navigation` 返回后，`query_part_documents` 又会重新读取并刷新
  Part；属性、上下文和文档被错误地绑成一个首屏事务。
- 查询页与上传页各自实现 ProductFolder、Product root、owner parents 和直接
  children 的编排；上传页冷定位仍直接使用 `folder_paths[0]`。
- `build_owner_chain_to_roots()` 用 `[]` 同时表示无父级、多父级、查询失败、
  根缺失、字段不足和环，调用方无法区分“确认不存在”与“读取不完整”。
- 同一 `part_id` 在缓存中可能有 owner、borrow 和多 Product 上下文等多个
  `node_id`；两页目前分别采用“第一个根链可达节点”等局部规则。
- 页面 request id 只能在回调阶段阻止旧结果覆盖 UI；后台 worker 在回调前已经
  可能写入共享 SQLite，缺少账号、请求版本和完整性约束。
- `CaxaQueryService.abort()` 是 helper 会话级取消，不能作为跨页面共享任务的
  单个 Future 取消；文件大小补全还会与前台导航争用同一服务锁。

### 15.2 现行架构决策

1. `part_id` 是当前账号内的对象主键；图号只用于搜索、展示和一致性校验。
2. `PartContext` 只保存 CAXA 只读事实；上传计划、菜单和控件状态不属于领域模型。
3. 数据加载状态与路径结论分开表达，不能再用空列表承载所有失败。
4. `owner` 与 `borrow_display` 是两种明确路径意图；借用位置不能成为原件归属。
5. ProductFolder 必须 canonical、从缓存根可达并核验 Product membership。
6. 多个有效路径不得静默取第一个；无足够证据时返回歧义或不完整。
7. 查询页和上传页分别拥有 `CaxaQueryService`，共享代码、领域对象和账号 SQLite，
   不共享可被任意页面 `abort()` 的 helper 会话；页面只依赖 `PartReadPort`。
8. 上传计划覆盖层继续由上传页拥有，只把已确认的真实 Part/路径作为锚点。
9. `DesignTreeCache` 是实现细节，位于 `DesignTreeStore` 接口之后。SQLite
   schema 调整必须提供迁移或重建路径；不引入 ORM 或通用 Repository 框架。
10. helper 只增加必要的固定只读命令；不提供任意 SQL、表名或连接参数。
11. `reference` 使用 `OWNER / BORROW / UNKNOWN` 三态；UNKNOWN 不得进入 owner
    或 borrow 路径。
12. `PartReadPort` 返回带状态、来源、完整性和证据的类型化 `ReadResult`；成功
    空、部分成功、失败、取消和未请求必须可区分。
13. 节点事实版本与 children 集合 generation 分开；分页必须先写 staging，完整
    结束后再原子切换 active snapshot。
14. `complete` 只表示本次读取流程完成，不等于数据仍 fresh；缓存 freshness
    单独记录并在 stale 时后台刷新。
15. 请求取消分为排队前取消、命令边界取消和会话终止；普通页面切换不能调用
    helper 级 `abort()`。
16. `UPLOAD_ANCHOR` 在进入任何后续写操作前必须用当前账号会话重新验证身份、
    Product membership 和必要关系。
17. **写链路强一致读边界**：`CaxaUploader`、`upload_core.py` 与
    `recovery_verifier.py` 中的写前查重、写后 `refresh=True` 回读及借用关系
    端点核验继续走上传写会话的权威 EAP 路径，严禁接入设计树 SQLite 缓存或
    `WITH (NOLOCK)` 只读 SQL（仅 `query_product` 固定白名单查询允许按既定精确
    比对规则复用）。
18. **Tk 同名 API 兼容与内部重写**：`app/query_view.py` 依赖的公共查询接口保留
    同名与相同业务语义；实际内部实现允许重写并收敛至新公共查询架构，且不得
    影响 `main` 主分支与 Tk 验收。
19. **离线夹具同步契约**：`FixtureBridge`（`app/caxa/fixture_bridge.py`）专为
    无 CAXA 机器开发与离线回归准备，必须与 `PartReadPort` 和 helper 只读协议
    保持同一业务语义。

### 15.3 目标模块

依赖方向固定为：

```text
QtQueryPage / QtUploadPage 页面协调层
        +-- PartContextResolver ----> PartReadPort ----> CaxaQueryService
        +-- DesignTreeLocator ------> PartContextResolver
        |                       \---> DesignTreeStore
        +-- DesignTreeLoader -------> PartReadPort + DesignTreeStore

DesignTreeStore <--- DesignTreeCache (SQLite)
PartReadPort   <--- CaxaQueryService ---> caxa_helper
```

| 模块 | 最终职责 |
| --- | --- |
| `PartReadPort` | 固定只读 CAXA 接口；每个方法返回 `ReadResult[T]`，由 `CaxaQueryService` 实现 |
| `DesignTreeStore` | 节点/关系身份、freshness、children generation 和原子提交接口，由重建后的 SQLite 实现 |
| `app/part_context.py` | 领域 DTO、section 状态、搜索候选、`PartContextResolver`、按 ID/按 query 解析和 section 编排 |
| `app/design_tree_locator.py` | 调用 Resolver 获取必要事实，完成 ProductFolder canonical 校验、owner/borrow 路径选择、路径证据和缓存节点定位 |
| `app/design_tree_loader.py` | 目录、Product roots、Part children 的读取、分页、SQL/EAP fallback 和 cache commit |
| `app/design_tree.py` | `DesignTreeStore` 的 SQLite 实现：树模型、节点 ID、懒加载状态、原子合并和写版本控制 |
| `app/query_service.py` | `PartReadPort` 的实现：helper 会话、固定命令、SQL/EAP 调用、优先级调度和传输层取消 |
| `app/qt_ui/query_page.py` | 查询结果 UI、属性/文档/预览协调，只消费公共服务结果 |
| `app/qt_ui/upload_design_tree.py` | 上传侧树 UI、搜索交互、计划覆盖层和选择同步 |
| `app/qt_ui/design_tree_presenter.py` | 两页共用的目标链展开、保留其他分支和节点挂载适配 |

公共 Python 模块不得导入任一 Qt 页面或上传计划类型。页面不得直接调用
`CaxaQueryService` 的底层 Part 查询或直接读写 `DesignTreeCache`。共享展示工具
只处理 `QTreeWidget` 展开/选中，不拥有查询、缓存写入或业务语义。

### 15.4 领域对象与状态

最终 DTO 使用 dataclass，不接受页面行字典作为公共接口：

```python
PartRef(account_key, part_id, identity, name)
PartBasic(part_id, identity, name, material_no, description, creator, ...)
ReferenceState(OWNER, BORROW, UNKNOWN)
PathEdge(parent_kind, parent_id, child_kind, child_id,
         reference_state, link_class_id, link_id, serial_no)
DesignPath(folder_path, product_id, root_part_id, edges, kind)
ReadResult(value, state, source, complete, freshness,
           warnings, errors, timing_ms, request_id, ...)
PartContext(ref, basic: ReadResult, products: ReadResult,
            owner_chain: ReadResult, children: ReadResult,
            documents: ReadResult, ...)
LocateResult(state, design_path, candidates, node_id, context, warnings)
ResolveContext(request_id, account_key, cache_path, generation, cancel_token)
```

`ReadResult.state` 只使用
`NOT_REQUESTED / LOADED / EMPTY / PARTIAL / ERROR / CANCELLED`。
`LOADING` 属于页面瞬时状态，`STALE` 属于缓存元数据，不混入 section 的最终结果。

路径结论单独使用
`RESOLVED / AMBIGUOUS / NOT_FOUND / INCOMPLETE / CYCLE / CANCELLED`。
成功但为空的 section 标记 `EMPTY`；SQL 与 EAP 均失败标记 `ERROR`；分页未完成
或字段不足标 `PARTIAL`。调用方不得把 `ERROR/PARTIAL` 当作空集合。

每个 section 分别记录 `source`、`loaded_at`、`complete`、`warnings` 和
`timing_ms`。同一 Part 的 Product、owner chain、children 和 documents 可以来自
不同数据源，不能只保留一个全局 `source="SQL"`。

`reference` 的统一解析规则：

- `False / 0 / "false" / "no" / "0"` → `OWNER`；
- `True / 1 / "true" / "yes" / "1"` → `BORROW`；
- null、DBNull、空值、越界数值、未知字符串和读取异常 → `UNKNOWN`；
- C# helper 使用可空/TryParse 语义，Python 使用同一规则，禁止 `bool(value)`；
- `UNKNOWN` 必须产生 warning，并使依赖该边的路径至少为 `INCOMPLETE`。

### 15.5 搜索与按 ID 解析

`PartContextResolver` 提供两个公开入口：

```python
search(query_text, limit=100, token=None) -> PartSearchResult
resolve(part_id, expected_identity="", hints=None,
        sections=frozenset({"basic"}), token=None) -> PartContext
```

- `search()` 只返回候选与匹配原因，不隐式加载导航树或文档。
- 搜索结果必须标记是否达到 limit、是否 truncated、查询是否完整；达到 limit 且
  无法确认总数时不能据此声明对象唯一。
- 唯一候选后，页面使用候选自带的 `part_id` 调用 `resolve()`。
- 同一图号多个 Part 继续阻止自动选择；多图号或多名称候选由操作员选择。
- 已知 `part_id` 时禁止调用 `search_parts_sql()`、`query_parts()` 或
  `query_part_navigation()` 重新查找对象。
- `expected_identity` 存在时必须校验；不一致时明确失败，不能静默切换对象。
- `hints` 可携带 `identity/name/product_id/folder_path/parent_id/link_id`，
  只能减少查询，不能替代真实关系和权限校验。
- section single-flight 键为
  `(account_key, part_id, session_generation, section_name)`；重叠集合共享已请求的
  section，取消只解除当前 waiter，不取消其他订阅者仍需要的 section。

section 按需加载：

| Section | 内容 | 主要调用 |
| --- | --- | --- |
| `basic` | 身份与 Part 标量属性 | 搜索选择、树节点点击 |
| `products` | Product 与 ProductFolder 候选 | 属性、定位 |
| `owner_chain` | 非借用父链与 Product root 证据 | 设计树定位 |
| `children_summary` | 子项数量/归属/借用统计 | 页面摘要 |
| `documents` | Drawing/CappDocument | 查询页文档面板 |
| `sizes` | 文档大小补全 | 后台低优先级 |

查询页收到唯一搜索结果或设计树节点后，先用节点已知字段立即渲染，再请求
`basic`；`documents` 和 `context` 独立完成并分别更新 UI。任何请求
都不得默认等待文档下载、文件大小或完整 children。

`design_path` 不是 `PartContext` 的 section。它由 `DesignTreeLocator` 在
Resolver 提供的 Product/owner 证据之上生成；`LocateResult` 可携带本次使用的
`PartContext`，但 Context 本身不依赖缓存树或界面节点。

### 15.6 helper 与数据访问

新增一个极窄固定只读命令 `part_basic_by_id`：

- 输入仅 `part_id`；
- `GetPart(id)`，必要时 Refresh/Retrieve；
- 只返回 Object ID、图号、名称、MaterialNo、描述、创建/修改字段、来源、警告和
  耗时；
- 不枚举 `Children()`、`ParentParts()`、`ParentProducts()`、所有关联对象或底层
  诊断关系；
- 读取失败返回错误，不能伪装成空 Part。

现有固定命令继续按 section 组合：

- 搜索：`search_parts_sql`，按既定条件回退 EAP；
- Product roots：`product_root_parts_sql`，失败回退 EAP；
- 父级：`part_parents_sql`，SQL 不可用且已有 identity 时才回退导航；
- 子项：`part_children_sql/page`，失败回退 EAP 分页；
- ProductFolder：继续使用受控目录接口并做 canonical/membership 校验；
- 文档：`query_part_documents` 仅服务 `documents` section。

`part_products_read` 的 `related_objects` 请求同时携带 `folder_paths`。helper
只在目录骨架索引中维护 `folder_id -> canonical path`，不扫描目录内所有
Product；返回的完整 Product 路径可直接作为 owner locate 的目录证据。空缓存
首次定位不得触发全库 Product 反向路径索引；当前 `product_folder_paths`
只按目标 Product 的目录关系解析。这里要区分两种
来源：Product 自身关系返回的 `folder_paths` 是 canonical membership，即使
顶层目录只有一个路径段，也可直接在空/部分缓存中物化；用户自行输入的短叶子
名称仍不得绕过完整路径消歧。

`PartReadPort` 不返回裸 `list/dict`。每个只读结果必须使用统一 envelope，至少
保留 `protocol_version/ok/request_id/data/completeness/source/observed_at/
warnings/errors/timing`。`ok=false` 必须是 `ERROR`；`ok=true` 但存在未解决
`errors` 或 `complete=false` 必须是 `PARTIAL/ERROR`；只有完整确认的空集合才是
`EMPTY`。当前 `CaxaBridge.call()` 已会在 `ok=false` 时抛错，新适配层不能依赖
某个调用者恰好经过该分支而丢失结构化状态。

ProductFolder/Product path index、helper 会话级索引也必须暴露构建时间、
complete/errors 和 session generation；Python 缓存重建不能自动假定 helper 内
索引已经刷新。索引局部失败时，无法证明目标 Product 不受影响就必须返回
`INCOMPLETE`。

不在首版新增“大而全”的 PartContext helper 命令。先用现有窄命令组合并通过
`timings` 观察瓶颈；只有现场证据表明固定 SQL 往返仍是主耗时，才评估增加专用
只读组合命令。

补充协议与瞬态重建约定：

- `part_basic_by_id`、`find_part_relation` 必须纳入
  `CaxaBridge.READ_COMMANDS`（仅只读 allowlist 允许幂等重放，写命令严禁重试）。
- `dc4d8af` 针对 CAXA EAP 瞬态错误 `"行为传播执行被终止"` 的只读重试是兼容修复：
  实测在原 helper 会话内该错误会持续失败，关闭并重建 helper 进程后可恢复。当前
  版本中，一旦 `CaxaBridge` 因该瞬态错误或会话重建丢弃并重起 helper 进程，
  `PartReadPort` / `CaxaQueryService` **必须递增
  `session_generation`**，使旧会话的 single-flight 键
  `(account_key, part_id, session_generation, section_name)` 与 helper 内部
  `ProductFolder` 索引代次同步失效。
- `FixtureBridge` 须同步更新并覆盖当前命令集（含 `part_basic_by_id`、
  `find_part_relation`、`part_parents_sql`、`product_root_parts_sql`、
  `query_product`）、统一
  envelope、稳定 link identity 与三态 `reference`。

### 15.7 设计树路径与缓存定位

`DesignTreeLocator` 接收 `part_id + hints + path intent`，内部按需调用
`PartContextResolver` 获取 Product 和 owner chain，再映射到 `DesignTreeStore`：

- `OWNER`：每一级必须只有一条 `reference=False` 边，并最终到达 Product root；
- `BORROW_DISPLAY`：必须提供当前借用父节点、parent ID 或 link ID，且边为
  `reference=True`；
- `PRODUCT` / `FOLDER`：校验 canonical folder、Product membership 和根链；
- `UPLOAD_ANCHOR`：只定位预检确认的现网锚点，不返回计划虚拟节点。

路径规则：

1. ProductFolder 只接受完整路径，且 `folder_path_exists()` 验证从 `ROOT_NODE_ID`
   可达；目录查询结果必须包含目标 Product。Product 自身关系返回的 canonical
   路径可作为 membership 证据，即使它是顶层单段路径；用户提供的短名称不享受
   此放宽。
2. 多个有效目录路径先采用显式 hint；无 hint 时返回 `AMBIGUOUS`。
3. 目标本身是 Product root Part 时可直接结束；否则 owner 父级必须逐级闭合。
4. 零个 owner 父级且未到 root 属于 `INCOMPLETE/NOT_FOUND`；多个 owner 父级属于
   `AMBIGUOUS`；回到已访问 Part 属于 `CYCLE`。
5. `find_part_nodes(part_id)` 返回多个节点时按 intent、祖先边和 hint 筛选；筛完
   仍不唯一则返回候选，不取列表第一个。
6. 有可靠 `link_id` 时，Part 边节点 ID 始终使用稳定关系身份，例如
   `part-edge:{parent_node_id}:{link_class_id}:{link_id}`；不得让首条关系占用
   基础 ID、后续关系才追加 link 后缀。link 缺失且无法证明唯一时必须返回
   `INCOMPLETE/AMBIGUOUS`。
7. Product-Part 根关系与 Part-Part 关系必须是不同边类型；若 DesignPath 要宣称
   根 membership 可追溯，`product_root_parts_sql` 必须返回对应 Product-Part
   link 身份。
8. canonical folder 的 display path 与 casefold lookup key 分开保存；不能因为
   查询 key 折叠大小写就覆盖真实显示值，也不能未经 CAXA 语义验证就假定仅
   大小写不同的目录不存在。
9. Part-Part 父链查询通常只返回父节点信息；路径骨架中的子节点身份和名称必须
   优先从 owner-chain `chain_nodes` 回填，不得用空 edge child 字段生成
   `(未命名)` 节点。
10. `prefer_cache=True` 的展示定位先按 `product_id` 查询 SQLite Product 节点及
   其父目录。命中时直接使用该 canonical 根链，不调用
   `product_folder_paths_read()` 触发全库 Product 反向路径索引，也不重复 EAP membership；仅缓存缺失、
   `prefer_cache=False`、上传锚点或显式刷新时执行实时校验。
11. 已有 rooted 目录快照即使 stale，普通展示定位也可以先使用并附 warning；
    不应为了一个已知路径同步重建全部 ProductFolder 索引。上传锚点不受此放宽。
12. 定位只构造目标链需要的节点和边，可把祖先 `children_state` 保留为
   `unknown/partial`；在节点实际展开时再由 `DesignTreeLoader` 懒加载完整兄弟项。
13. 计划节点永远不写入基础缓存，只在页面渲染阶段挂到确认锚点下。

### 15.8 缓存提交与并发

缓存是派生数据。现有表必须能同时表达对象、稳定关系边、DesignNode 路径实例
和 children generation。schema 调整须作为独立的派生缓存变更，提供明确的迁移
或重建方案、版本判断、回滚边界和回归验证；不得在无关修复中顺带改变 schema，
也不得让旧进程、旧账号或旧 session 的数据写入新结构。

- `node_write_seq` 保护节点字段事实；
- `children_generation` 保护某父节点的直接关系集合；
- 每页必须携带相同 generation、parent、cursor、account/cache scope；
- children 先写 staging；只有最后一页 `has_more=false`、无取消/错误、cursor
  严格前进且关系身份核对通过后，才能在事务内原子切换 active generation；
- 新 generation 失败时保留旧 active snapshot 并标 stale，不能破坏旧缓存；
- 相同 cursor/page 重放按稳定 link identity 幂等 upsert，不重复插入或覆盖不同边；
- 账号、cache path、session generation 或 collection generation 不匹配的提交
  返回 `REJECTED_STALE/ACCOUNT_MISMATCH`，不能静默成功；
- 分页中断、取消和部分读取只能写 `partial/error`，不能写 `complete`。

UI 结果有效性判断与缓存提交分开：

- 用户仅切换到别的 Part，但同账号完整只读结果仍有效的，可以作为后台预热提交；
- 账号/服务器切换、显式取消、缓存路径变化或读取不完整时禁止提交；
- 回包还要匹配 `account_key/cache_path/part_id/generation` 才允许更新当前页面。

三层缓存边界保持不变：

1. `DesignTreeCache`：持久目录/Product/Part 路径和已加载 children；
2. `PartContextResolver`：按 `(account_key, part_id, session_generation)` 缓存短期
   PartContext section；
3. 页面状态：当前选择、展开分支、文档选中、上传计划，不回写领域对象。

`complete` 和 `fresh` 是两个维度。至少保存 `load_state/freshness/loaded_at/
last_validated_at/source/account_key/session_generation/collection_generation`。
允许 stale-while-revalidate：旧快照可先显示并标记 stale，后台刷新失败时继续保留
旧 active snapshot。`UPLOAD_ANCHOR` 不受纯展示用 stale 放宽规则约束。

### 15.9 服务所有权、取消与优先级

- QueryPage 和 UploadDesignTreePanel 各自持有 QueryService 与 Resolver 实例；
- 两页可使用相同账号缓存文件，但不共享可终止的 helper 会话；
- `CaxaQueryService.abort()` 只由当前会话所有者用于关闭或显式会话取消；
- Resolver 使用请求级 `CancellationToken`，在 section 之间和分页之间检查；
- Resolver 按 `(account_key, part_id, session_generation, section_name)` 做
  section 级 single-flight；重叠 section 组合共享已请求部分；
- 不跨两个页面合并底层 helper 请求。

取消语义进一步固定为：

- 排队前取消：直接从调度队列移除；
- 命令边界取消：当前命令完成后停止后续 section/分页并丢弃 UI 回包；
- 进行中命令取消：只有 bridge/helper 真正支持命令级中断时才能声称已停止，
  否则等待当前命令结束；
- `service.abort()` 只用于会话所有者关闭/重建会话，不用于普通切换 Part；
- single-flight 使用 waiter/subscriber 计数，普通页面取消只解除自己的订阅；
- section 一旦已经取得同账号完整只读结果，可按明确策略作为缓存预热提交，但
  必须与该页面是否仍需要 UI 回包分开判断。

`CaxaQueryService` 增加内部优先级调用闸门：

- `INTERACTIVE`：basic、documents、locator、children 展开；
- `BACKGROUND`：文件大小、预取、可延后目录刷新。

同一 helper 仍在途命令完成后再切换下一条，但高优先级排队项必须先于剩余后台项；
后台任务在每个文件/分页边界检查 token。它不能伪装成命令级硬取消，也不能靠再开
一个同账号 helper 来解决优先级。

调度以单条 helper 命令为单元，不按整个 PartContext 长时间占住 helper。优先级为
`INTERACTIVE / VISIBLE_PREFETCH / BACKGROUND`，并加入等待时长 aging 或最大连续
前台批次，避免后台任务永久饥饿。

### 15.10 Qt 页面公共入口

QueryPage：

- 顶部搜索只调用 `resolver.search()`；选择后使用候选 `part_id` 调 `resolve()`；
- 搜索/激活得到的 `PartContext` 保存在页面短生命周期表中；同一 `part_id`
  点击定位时仍只调用公共 `DesignTreeLocator.locate(context=ctx)`。Locator
  内部复用 Product、owner chain、Product-root 边和 canonical folder，页面
  不选择解析策略，也不维护第二套拼接逻辑；
- 树节点点击立即显示已知图号/名称/Object ID，再补 basic、documents、context；
- 查询结果和设计树定位统一调用 `DesignTreeLocator`；
- 删除页面 `_nav_cache`、ProductFolder helper、owner/root/children 编排；
- 只能通过 Resolver/Locator/Loader 访问 Part 和设计树，不直接调用
  `CaxaQueryService` 的 Part 查询或操作 `DesignTreeCache`；
- 文档、版本、流程、PDF 预览和导出继续由页面与 QueryService 承担。

UploadDesignTreePanel：

- 搜索调用同一 `resolver.search()`；
- 上传行定位由 `resolve_upload_tree_target()` 生成 intent/hints 后调用 Locator；
- 懒加载 children、分页、SQL/EAP fallback 改用 `DesignTreeLoader`；
- 保留计划新增/图纸升版/CAPP 覆盖层、菜单、拖放和选择同步；
- 删除冷定位中的 `navigate → parents → roots → children` 重复编排。
- 与 QueryPage 使用相同 Resolver/Locator/Loader 接口，只保留上传计划 overlay。

上传锚点进入后续写操作前必须重新验证 `part_id/expected_identity`、Product
membership 和必要关系；scope 不匹配、数据不完整或只存在 stale 缓存时必须阻止
生成可执行锚点 DTO。

查询页“为此图纸升版”改为明确的文档升级请求 DTO，发送给主窗口/上传页协调器；
查询页不得直接修改上传控件或读取上传计划内部状态。

`app/qt_ui/design_tree_presenter.py` 只共享“按路径展开并保留其他分支”的展示
算法。两页继续保留各自 QTreeWidget、样式、菜单和数据角色。

### 15.11 变更与验收入口

查询/设计树变更先确认影响的是领域契约、Resolver、Locator、Loader、Store、
helper 只读命令、页面投影还是上传计划覆盖层，并把修复放在对应公共组件。
页面不得复制解析逻辑，helper 新增命令必须同步更新 `READ_COMMANDS`、边界
校验、`FixtureBridge`、指纹与现场只读探针。

离线门槛为全量单测、`compileall`、`git diff --check`、适用外部验收和 Qt 启动
冒烟；修改 helper 时还必须重编 x86 EXE。现场验收按
[`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4.4 的 `U0–U33` 执行，当前基线与
工件指纹见 [`VALIDATION.md`](VALIDATION.md)。

### 15.12 不可接受的做法

- 把两个页面合并成一个通用设计树 QWidget；
- 以图号代替 `part_id` 作为解析/缓存主键；
- 假设 `part_id -> node_id` 一对一；
- 使用 `folder_paths[0]`、`products[0]` 或 `find_part_nodes()[0]` 决定路径；
- 用 `part_info` 作为轻量点击接口；
- 新增一次性返回所有 section 的巨大 helper 命令；
- `reference` 未知值默认解释为 owner 或 borrow；
- 依赖到达顺序把首条关系占用基础 node ID；
- 把不同 generation 的 children 页拼成一个 complete 集合；
- 把“本次读取 complete”解释成“当前数据 fresh”；
- 跨页面共享一个可任意 `abort()` 的 QueryService 单例；
- 让文件大小下载长期霸占导航调用通道；
- 把上传计划节点写入基础设计树缓存；
- 将上传写前查重、写后 `refresh=True` 回读或借用端点核验接入设计树缓存或
  `WITH (NOLOCK)` 只读 SQL；
- helper 进程因瞬态错误关闭重建后继续复用旧 `session_generation`；
- 把查询缓存优化扩展到上传任务日志（`journal.py`）的 schema，或顺带拆分
  PDF、导出、上传状态机等无关模块；`DesignTreeCache` 派生缓存若要调整，必须
  有明确迁移/重建方案并单独验收。
