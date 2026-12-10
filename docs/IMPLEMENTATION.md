# 架构与实现说明

本文面向研发与代码评审人员，说明 CAXA 图纸上传助手的当前源码架构、关键数据流、容错状态机及重点修复设计。

---

## 1. 总体架构与模块地图

项目当前并行维护两套桌面界面：正式 `main` 使用 **Tkinter**，
`feat/qt6-frontend` 使用 **PySide6 / Qt6**。两套界面共享 Python 业务编排和
C# x86 子进程（`caxa_helper.exe`），不依赖云端服务。上传、创建、删除、解除
挂接和流程写入仍只通过 EAP SDK；查询页允许 helper 复用 CAXA 自带配置和
`CxDalDatabaseMgr` 执行代码内固定的只读查询。

```text
app/
├── upload_main.py            # Tk 正式端入口、事件循环、busy 冻结、拖放与右键菜单
├── qt_main.py                # PySide6/Qt6 预览端入口
├── query_view.py             # Tk 独立只读查询页、文档表、预览/版本/流程视图
├── query_service.py          # 独立 CAXA 查询会话、版本下载、逐页 PDF 渲染与打包导出
├── clipboard_files.py        # Windows CF_HDROP 真实文件剪贴板
├── diagnostics.py            # 脱敏诊断包、日志/SQLite 快照与清单
├── design_tree.py            # 只读 ProductFolder/Product/Part 设计树 SQLite 缓存
├── query_logic.py            # 查询树、文档分类、版本/流程展示的纯逻辑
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
│   ├── upload_page.py        # Qt6 上传页
│   ├── upload_design_tree.py # Qt6 上传页右侧设计树、计划变更覆盖层与定位
│   ├── upload_tree.py        # Qt6 层级树、拖放和关系编辑
│   ├── query_page.py         # Qt6 设计树、查询、取消、定位、文档与预览
│   ├── query_preview.py      # Qt6 PDF 预览控件
│   ├── query_dialogs.py      # Qt6 查询结果选择与业务对话框
│   ├── upload_dialogs.py     # Qt6 上传编辑与确认对话框
│   ├── workers.py            # Qt 后台任务适配
│   └── theme.py              # Qt 主题与统一样式
└── caxa/
    ├── bridge.py             # 单锁子进程管线、stderr 300 行排空、非幂等写超时不重放
    ├── fixture_bridge.py     # 无 CAXA 环境下兼容查询服务的只读快照桥接
    ├── uploader.py           # 面向 CAXA 业务的 Part/Product/Drawing/Relation/Workflow 操作
    └── caxa_helper/
        └── caxa_helper.cs    # .NET Framework 4 / x86 COM 调用 CAXA EAP SDK 与弹窗守卫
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
- **会话缓存系列目录**：helper 只读命令 `product_folder_index` 在会话内递归一次 ProductFolder 树（不扫描目录下 Product），Python 端 `load_series_folder_index()` 与 `resolve_series_product_folder()` 动态匹配实际目录名与别名组（`OM/OV/OW → OW系列`、`LSYZ`、`GPZ`、`QT`、精确 `NS`、`SFC/SFD`、`HT合同特殊/HGB系列` 等），`03.W6.*` 留白交人工指定。

### 3.3 已有原件与真实关系预检

- `discover_existing_original_parts()` 按组件图号查询 CAXA 设计树已有 Part；`existing_relation_type()` 读取父件当前真实子关系：
  - 若父子已存在同类关系（归属或借用），预检置 `existing_relation=True` 并默认 `upgrade_only=True`，在 `active_relations_for_upload()` 中剔除该边避免重复挂接；
  - 若父子之间尚无同一条关系，且子件已在设计树存在原件，则把计划的 `own` 关系强制转为 `borrow` 并受 `upgrade_only` / `upgrade_only_user_set` 控制。

---

## 4. SQLite 日志、防重与恢复状态机（`journal.py`、`recovery_verifier.py`）

### 4.1 持久化结构与锁保护

- SQLite 启用 `WAL` 模式与 `busy_timeout=5000`，核心表包含：
  - `tasks`：以 `batch_id + server + port + user`（缺 `batch_id` 时兼容回退选中项内容摘要）确定任务身份；
  - `operations`：按 `upload`、`relation`、`workflow` 分阶段记录 `status`、远端 `object_id`、`class_id`、`class_name`、`iterator_no`、`link_type`、`detail` JSON（含源文件 SHA-256、流程覆盖 `drawing_ids` 等）；
  - `device_state`：按主机 `MachineGuid + 计算机名` 哈希保存本机 `PlmComApi.dll` 注册标记。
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

## 6. `CaxaBridge` 与 `caxa_helper.exe`（`bridge.py`、`caxa_helper.cs`）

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

---

## 7. UI 并发模型、配置安全与自动更新

- **UI 并发隔离**：点击执行上传、预检、核实、撤回借用时由 `set_busy(True)` 冻结全部输入控件与菜单操作；后台工作线程只读取 `snapshot_settings()` / `snapshot_manifest()` 产出的只读字典副本，所有 UI 变更通过事件队列回到主线程；`_poll_events()` 在 `finally` 中安全重调度（附带窗口 `winfo_exists()` 销毁防护），日志文本框硬上限 5,000 行。
- **配置与 DPAPI**：`config.py` 通过同目录临时文件 + `fsync` + `os.replace` 原子保存设置，避免写入中途截断；Windows DPAPI 调用显式声明 64 位指针/结构体 ctypes 参数与返回签名（`argtypes`/`restype`），防止 64 位地址截断导致解密异常。
- **自动更新器（`update_checker.py`）**：严格校验 GitHub Release API 与资产下载地址 HTTPS 合法性，强制逐块核对 `sha256:` digest；替换旧 EXE 时先写出临时新文件与 `.old-时间戳` 备份，再以原子替换更新原安装路径，若替换或新版首次拉起失败则自动回滚旧文件并记录 `%LOCALAPPDATA%\caxa_upload_journal\update_error.log`。

---

## 8. 性能优化要点

1. **Part 优先免扫全库**：已有 `03` 整机不再加载全库上千个 Product 索引，直接精确查 Part。
2. **会话内索引与回读缓存**：helper 在单次连接会话中缓存 `product_folder_index` 与 `product_folder_paths`；每轮关系补齐回读内缓存节点查重但不跨轮缓存关系证据（保障每次回读真实有效）。
3. **单次长连接复用**：同批上传与后续回读尽量复用同一登录进程，只在出现 `EAP` 会话不可逆故障或显式超时时才重建 helper 进程。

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

`product_folder_paths`、`part_info`、`drawing_history`、`related_objects`
和现有 `query_objects` 继续复用。新增命令全部登记在
`bridge.READ_COMMANDS`，丢失响应时可安全重试。

查询性能的关键路径不使用全库 `product_folder_paths`。`query_part_navigation`
从 Product 的 `RelatedProductFolders()` 直接向上读取 `Parent`，避免首次查询
构建完整目录索引。现场同一查询从约 `34.9s` 降至约 `0.34s`。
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

## 15. 统一 Part 上下文、设计树定位与查询解析（设计稿，尚未实现）

本节记录下一步重构的统一边界。当前版本仍使用下文列出的分散实现；本轮只先
固化设计和验收要求，不改变现有代码行为。

### 15.1 当前重复路径

- 查询页顶部搜索：`search_parts()` 找到图号后调用 `navigate()`，再单独调用
  `documents()`。
- 查询页设计树点击：已经拿到 `part_id/identity`，仍调用 `navigate()` 和
  `documents()`；两项都完成后才显示属性。
- 查询页“定位到设计树”：缓存未命中时自行组合 Product 上下文、父链 SQL、根零件
  SQL 和子项 SQL。
- 上传页右侧设计树搜索和“在设计树里定位”：另有一套相似的
  `navigate → product_context → parent chain → root part → children` 实现。
- `query_part_navigation` 内部还会重复候选搜索、刷新 Part、Product 上下文、
  父链和全部直接子项；其中多项对“只显示属性”并非必需。

结果是同一 Part 在查询搜索、设计树点击、查询页定位、上传页定位中走不同数据源、
不同缓存和不同取消逻辑，性能与错误表现不一致。

### 15.2 统一数据模型：`PartContext`

所有入口统一解析为同一个可序列化对象，至少包含：

- `part`：`part_id / identity / name / MaterialNo / description / creator /
  creationdate / lastmodifier / lastmodifydate`；
- `products`：实际 Product、规范化 ProductFolder 路径和产品名称；
- `own_parents`：只包含 `reference=False` 的真实归属父级；
- `children_summary`：直接子项总数、归属数、借用数；
- `children`：仅在调用方明确需要时返回，支持完整或分页；
- `design_path`：ProductFolder → Product → 根 Part → 目标 Part 的规范化节点链；
- `document_summary`：文档数量和分类计数；
- `documents`：仅在第二阶段或明确请求时返回；
- `source` 与 `timings`：标明 SQL/EAP/缓存来源及各阶段耗时。

`PartContext` 只描述只读事实，不负责 UI 展示、上传计划或远端写。

### 15.3 公共组件边界

公共能力必须封装为“只读解析与定位服务”，不能把查询页和上传页的整个设计树
控件做成一个大而全的公共控件。页面保留各自的布局、菜单、上传计划覆盖层和
业务操作；两页只共同依赖稳定的数据与定位接口。

依赖方向固定为：

```text
查询页 / 上传页协调层
        ↓
PartContextResolver / DesignTreeLocator 公共接口
        ↓
PartContext / DesignPath 等领域对象
        ↓
DesignTreeCache / CaxaQueryService / helper
```

- `PartContextResolver` 负责搜索候选、按 ID 解析上下文、按需分阶段加载文档、
  子项和大小；调用方只传图号、`part_id`、已知提示、所需 section 和取消令牌。
- `DesignTreeLocator` 负责把 `DesignPath` 映射到 SQLite 缓存节点，并调用公共
  展开算法；它不知道查询页属性表或上传计划，也不直接操作页面控件。
- 查询页和上传页各自保留页面协调器，将公共结果转换为本页控件状态。上传页的
  “新增/升版”覆盖层读取 `PartContext`，但不得把计划节点写回公共解析模型。
- 公共模块不得导入 `qt_ui.query_page`、`qt_ui.upload_design_tree` 或上传计划
  状态；页面可依赖公共模块，公共模块不得反向依赖页面。
- 公共服务按账号/连接会话实例化，不设跨账号全局单例。同一会话内负责同
  `part_id` 请求去重；页面切换和取消由调用方持有的请求令牌控制。
- 查询页发起“为此图纸升版”时，只向主窗口/上传页协调层发送明确的文档升级
  请求 DTO；不得直接修改上传页控件或读取其内部状态。上传页负责校验、加入
  计划并给出结果。
- 文件大小补全是独立的低优先级能力，不并入 `basic/context/documents` 主路径，
  也不得让页面依赖其完成时序。

### 15.4 统一解析入口

拟提供两个逻辑入口：

1. `resolve_part_by_id(part_id, hints=None, include=...)`
   - 设计树点击、上传页定位和当前查询结果都应优先走此入口；
   - `hints` 可携带树节点已有的 `identity/name/product_id/folder_path/parent_id`；
   - Part 基础属性、Product 上下文、父链和子项统计优先使用固定只读 SQL；
   - 父链在 Product 根 Part 停止，只接受可从 `root` 到达的完整 ProductFolder 路径。
2. `resolve_part_by_query(text, include=...)`
   - 顶部搜索框使用；
   - 先 `search_parts_sql` 做图号/名称候选排序；
   - 唯一结果立即转 `resolve_part_by_id`；多结果先让操作员选择；
   - 同图号多个 Part、路径不唯一或 SQL 不可用时，按现有规则阻止或回退 EAP。

helper 侧应形成一个固定只读组合命令，或明确编排现有固定只读 SQL；不得新增任意
SQL、表名或连接参数。建议避免重复调用当前重型 `query_part_navigation`，而是在
`part_id` 已知时只请求属性、上下文和调用方要求的子项。

### 15.5 统一设计树路径解析

- `PartContext.design_path` 是查询页和上传页唯一可信的定位结果。
- `DesignTreeCache` 负责把 `design_path` 映射为可展开的节点 ID，并提供
  “只展开目标链、保留其他展开分支”的唯一实现。
- 借用分支只用于展示借用关系，不作为原件归属路径；同一 Part 有多个非借用归属
  或根路径不唯一时必须阻止自动定位。
- 上传页的“预计新增/图纸新增/图纸升版/工艺文档新增/工艺文档升版”只作为
  `design_path` 叶节点上的计划覆盖层，不参与路径计算。

### 15.6 UI 分阶段加载

查询页和上传页共享同一顺序：

1. `basic`：用设计树行或搜索结果立即显示图号、名称、Object ID 和已知宿主路径；
2. `context`：补齐物料编码、ProductFolder、Product、真实归属上级和子项统计；
3. `documents`：填充文档页签；
4. `sizes`：后台补充文件大小，不阻塞属性和导航；
5. `design_path`：缓存命中则立即展开，未命中才在后台补齐精确路径。

每次点击递增统一的 `context_generation`。返回结果必须同时匹配当前
`part_id/identity/account/cache_path`，旧回包不得覆盖新选择。

### 15.7 缓存、请求去重与取消

- 内存缓存键统一为 `(account_key, part_id)`，图号只作为索引，不作为主键。
- 同一 `part_id` 的并发解析合并为一个 in-flight 请求；重复点击等待同一结果。
- `DesignTreeCache` 持久缓存 ProductFolder、Product、Part 路径和可失效的
  `PartContext` 摘要；文档和高频变化字段保留短 TTL 或每次读取。
- 新搜索、切换 Part、切换账号或关闭页面时，取消旧请求并使旧回包失效。
- 文件大小补全不得占用导航主锁；至少应成为可取消低优先级任务，并在新导航开始
  时主动让路。

### 15.8 迁移顺序

1. 先补 `PartContext`、`DesignPath`、公共 resolver/locator 接口和离线契约测试；
2. 将查询页顶部搜索改为 `resolve_part_by_query`；
3. 将查询页设计树点击改为 `part_id` 优先并分阶段显示；
4. 将查询页定位、上传页搜索/定位统一到 `design_path` 解析；
5. 删除各页面重复的 `navigate/parent/root/children` 编排；
6. 将查询页“为此图纸升版”改为显式升级请求 DTO，不跨页访问控件；
7. 最后调整文件大小补全的锁与取消策略，并做现场性能对比。
