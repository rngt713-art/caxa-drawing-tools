# CAXA 2011r3 内部接口、抓包与踩坑手册

本文汇总针对 **CAXA 协同管理 2011（EAP 2011r3）** 客户端的实测抓包证据、对象模型关系、SDK 异常行为与现场故障排查方案，主要供修改 helper C# 源码、`uploader.py` 与排查线上问题使用。

---

## 1. 核心对象模型与 ClassID 速查表

| ClassID | 类名 / 内部名称 | 业务含义与角色说明 |
| ---: | --- | --- |
| `1002` | `Drawing` / `drawing` | 二维工程图纸（CAD/PDF），上传后必须校验返回真实 ClassID 为 `1002` |
| `1003` | `CappDocument` | 工艺文档（`J/M/P/T/Z` 单字母前缀文档），必须校验返回真实 ClassID 为 `1003` |
| `1008` | `Person` | CAXA 人员对象（例如 `审核账号` Person `66`、DCC Person `8`） |
| `1012` | `Product` | 产品根节点，关键业务产品：`01` 通用件、`02` 半成品、`04` 虚拟件（归通用件组件管理体系），以及各 `03` 系列产品 |
| `1013` | `EAPProductFolderEntity` | 产品目录（ProductFolder），顶层与二级目录（如 `HT合同特殊/HGB系列`）均为此类 |
| `1019` | `Part` | 零部件主对象，拥有唯一图号 `IdentityNo` 与物料编码 `MaterialNo` |
| `1036` | `ProductPartLink` | 产品总装件关联：Product 侧角色 **`ProdWithTopAssembly`**，Part 侧角色 **`TopAssemblyInProd`** |
| `1037` | `Part2Part` | 零件父子关系对象：`Reference=false` 为唯一归属、`Reference=true` 为可多父的借用 |
| `2466` | `WFProcessInst` | 审核流程实例（正常启动运行中状态 `state = 2`，`OPEN__RUNNING`） |
| `2467` | `WFActivityInst` | 流程活动实例 |
| `2468` | `WFWorkitem` | 流程待办工作项（审核通过后 `state = 3`，`submit_mode = "通过"`） |
| `2593` | `WFWorkitemPerform` | 工作项执行人关系：工作项侧 `AssignmentOfPerson`，人员侧 `AssignmentPerform` |
| `3064` / `3066` | `File` / `vaultfile` | 上传创建的文件对象与库内存储对象 |
| `3221` / `3224` / `3225` | `drawingItr` / `drawingRevcmp` / `drawingItrfile` | 图纸版次及与版本/文件的关联；追加版次复用了 `1002` master 与 `drawingRev`，只追加新版次链 |
| `3305` | `WFInstObjDocument` | 流程「关联对象」底层关系（非普通 `WFAssociatedObject`）：流程侧 `WFInstanceWithDocument`，文档侧 `DocumentOfWFInstance` |

> **关键业务认知**：CAXA `Part.MaterialNo` 对应界面上的“物料编码”；`part_info.parents` 中部分字段（如 `parent_identity`/`parent_name`）在 EAP 读取时可能为空，判断真实父子链接必须优先以 `link_endpoints[].roleA / roleB` 为准。

---

## 2. 审核打印工作流抓包与调用链

通过抓取客户端往 `8900/tcp`（文件与对象）及 `8903/tcp`（Workflow Server）的二进制 RPC 通信，确认「审核打印」流程的标准参数与调用链如下：

- **固定流程参数**：`WFTemplate = 1`、`WFProcessTemplate = 31`、`process_def_id = "2"`、`activity_def_id = "4"`、审核人 `Person ID = 66`、`DCC Person ID = 8`。
- **上传端发流程链路（`start_workflow`）**：
  1. `CxDalWfConnection.connect(user_id)`；
  2. `CxDalWfProcess.create(1, 31, "2", name, description, notify)`（创建成功即锁定并回传 `created_process_instance_id`）；
  3. 逐条创建 `WFInstObjDocument(3305)` 关联本批全部确认的 Drawing(`1002`) 与 CappDocument(`1003`)；
  4. `designate_dynamic_performer(process_id, "2", "4", 1, "66")` 指定审核人；
  5. `CxDalWfProcess.start(process_id)`；
  6. 回读 `WFProcessInst.state == 2` 及 `WFInstanceWithDocument` 集合校验无遗漏。
- **主管审核端（独立工具）工作项动作**：`CWfWorkItemStub.Pick(workitem_id)` 接收 → 发布全部关联图纸 → `DesignateNextPerformer(workitem_id, "2", "5", 1, "8")` 转 DCC → `Submit(workitem_id, "通过")`。

---

## 3. 高级查询抓包与 SDK 反查路径

2026-11-26 抓包证实 CAXA 客户端「高级查询」绕过 `8900/tcp` EAP RPC，直接连接 SQL Server `1433/tcp` 执行 `T_Product` + `T_ProductPartLink` + `T_Part` 联表过滤 `IdentityNo LIKE @P1`。

上传、建对象、删除、解除挂接和流程写入仍严禁直接访问 SQL Server。查询页
后来获准复用 CAXA 自带配置执行固定只读查询，但本节的 Product 反查仍使用
已登录的 EAP `ObjectStore.NewQuery()` + `QueryCondition`
（`find_product_by_part`），不需要另建数据库连接：

1. 查询主类设定为 `Product`，起始范围可设对应 `ProductClassification`（如按实际结构检索）；
2. 通过 `ProductPartLink(1036)` 固定双侧角色：`ProdWithTopAssembly`（Product）与 `TopAssemblyInProd`（Part）；
3. 过滤条件匹配目标整机 `Part.IdentityNo`；
4. 再结合会话内缓存的 `product_folder_paths` / `product_folder_index` 读取 Product 真实所在目录。

**现场实证案例**（说明为何不能按图号前缀猜测 Product 编号或目录）：
- 整机 Part `03.HT.HGB05-05025B`（ID `44135`）挂接在 Product `687`（`03.HT.HGB05-05025`，位于 `HT合同特殊/HGB系列`）；
- 整机 Part `03.HX21.E20H-03L`（ID `44510`）挂接在 Product `1377`（`03.HX21.E20H-01`，位于 `HX系列`）。

---

## 4. `LinkSubPart` 事故与低层安全回退

- **事故背景（2026-11-21）**：部分客户端调用高层 `LinkSubPart()` 时会直接在**未建链状态**下抛出“未将对象引用设置到对象的实例”；而若高层调用后异常但不经检查就直接强行重试低层建链，则又存在**部分写入后重复建链或串父级**的风险；并且同一子件借用到第二台整机时，高层 `LinkSubPart` 可能误移动或复用首条归属边。
- **最终安全策略**：
  1. **只走独立低层借用**：多父级借用（`reference=True`）固定调用低层 `NewOneLevelLink(1037, parent, child)` 插入独立 `Part2Part` 关系，禁止替换为 `LinkSubPart`。
  2. **新零件归属建链（`CmdLinkPartCore`）**：
     - 建链前与 `LinkSubPart` 异常恢复时**优先从子件侧执行 O(1) 权威 EAP 关系查询**（`ObjectStore.NewQuery()` 查询 `Part2Part(1037)`，条件固定为 `QueryRoleB` = `SubAssemblyPart` / `child.IdentityNo`），严格校验 `RoleAObject.ObjectId == parentId && RoleBObject.ObjectId == childId` 且端点可读；若遇到不可读端点仍 fail-closed 报错并保留 `uncertain`，仅当子件侧查询不可用或 `reference` 文本无法解析时回退 `FindPart2PartChild(parent, childId)`。
     - **2026-12-14 现场性能实证**：过去建链前统一调用 `FindPart2PartChild` 扫描 `parent.Children(null)`，耗时与父级已有子项数呈线性正比（约 `58 ms/子件`）；`T20261214165156-a93a8c` 批中 6 个新建 `04.*` 子件挂接到 `04.06`(322)/`04.08`(463)/`04.10`(452)/`04.13`(1,164)/`04.19`/`04.22` 等大父级共消耗 **`199.2s`**（占整批 `249s` 的 80%），而从新建子件侧查询边数仅为 `0` 或个位数；
     - `LinkSubPart` 抛异常时**必须先刷新并回读**父子关系：确认已存在则返回现有 link ID；确认不存在才允许安全走 `NewOneLevelLink(1037, ...)` 回退；回读仍异常则保留 `WriteError`（`uncertain`）交上层人工核实。
- **撤回边界（`CmdUnlinkPartRelation`）**：仅凭经核实的 `parent_id`/`child_id`/`link_id` 在服务端复核后删除指定 `Part2Part` 链接，批内原地撤回场景强制传入 `require_reference=true` 验证为借用边。

---

## 5. `PlmComApi.dll` 注册、运行 PATH 与 EAP 缓存机制

### 5.1 Win32 Error 126 / `0x8007007E` 与依赖 PATH

- 现场排查发现即使 32 位 CLSID `{F7950E30-7112-4D20-8610-2196CBDE2511}` 与 `PlmComApi.dll` 存在，若系统 `PATH` 缺少 EAP 运行目录，32 位 `LoadLibraryW` 仍会报 `126`（`0x8007007E`，找不到指定模块）。2026-12-21 在当前机器上复测：保留注册项但把 CAXA 目录从 32 位进程 `PATH` 去掉即可稳定复现；仅保留 EAP `template\script`、EAP `bin`、CAXABOM `bin`、CAXAEDM `bin` 四个目录时激活恢复正常。
- helper 在注册及每次 `login` 前调用 `EnsureCaxaDependencyPath()`，按去重顺序把存在目录前置到当前进程 `PATH`：
  - 所选 `PlmComApi.dll` 所在 `template\script` 与对应 EAP `bin`
  - 注册表卸载项中实际 `CAXA EAP` 安装位置下的各版本 `bin` / `template\script`
  - 实际 `CAXABOM\bin`、`CAXAEDM\bin`，以及标准 Program Files 回退路径
- `FindPlmComApiDll()` 先查 32/64 位 COM 注册项，再查卸载信息中的真实安装位置和标准目录；候选文件必须存在且 PE 头为 x86，避免备份恢复后旧注册路径或错误架构 DLL 被拿来重注。
- **提权 UAC 注册**：通过 `ShellExecute + runas` 启动高权限子进程时不一定会继承父进程临时修改的 `PATH`，因此生成临时 `.cmd`，在提权脚本内部显式注入完整依赖 `PATH` 后再调用 32 位 `SysWOW64\regsvr32.exe` 并把真实退出码回写到结果文件。默认先尝试 `TryActivateExistingPlmCom()`，已可激活则跳过 UAC；注册退出码为 0 后还必须再次激活 COM 成功，才返回 `registered=true`。
- **强制重注**：`CAXA_FORCE_PLM_REGISTRATION=1` 会把 `force=true` 传给 helper，跳过注册前激活短路并真正重新调用 `regsvr32`，随后仍执行激活校验与设备标记刷新。UAC 取消会返回明确的 `uac_cancelled` 状态且不写设备标记。
- **设备标记边界**：上传端继续信任 `journal.sqlite3` 中按设备保存的注册标记，同一设备后续上传不做 COM 检查；重装/整机恢复导致标记与本机注册状态不一致属于罕见情况，按约定人工删除 `journal.sqlite3` 或使用强制重注变量处理，不改成每次上传实时探测。

### 5.2 EAP 缓存刷新与字段兼容

- **必须优先 `Refresh()`**：CAXA SDK 反射与现场实测（如 `Drawing 20475` 实际已升到 `l.2`、回读仍卡在 `l.1`）证明低层 `Retrieve()` 无法使父级图纸列表及历史版本缓存失效。`CmdPartDrawings(refresh=true)` 与 `CmdDrawingHistory` 必须优先调用实体的 `Refresh()`，失败时再回退 `Retrieve()`。
- **同文档多版次问题已定性（2026-12-08）**：2026-12-08 现场诊断包实证同一
  文档连续追加多个同大小版次的根因是旧版 `ClickDialogPrimaryButton` 对导入
  确认对话框的三级同步 `SendMessageTimeoutPtr` 超时穿透重入 `OnOK`；现已改为
  异步 `PostMessageW` 并增加按 `_uploadSequence` 隔离的 `importClickedSeq`
  单次点击锁与 `IsWindowEnabled(dlg)` 校验（早期按“未定性”补充时间线仅为
  当时排查过程）。
- **CAXA EAP 瞬态读取中断（2026-12-10 现场实测）**：CAXA EAP 只读会话偶发返回
  `行为传播执行被终止`，且一旦触发，同一 helper 进程内的后续读取会持续失败，
  必须关闭并重启 helper 进程才能恢复；`dc4d8af` 已针对 `READ_COMMANDS` 允许的
  只读请求实施“销毁会话 → 重建重试一次”。重构后重起 helper 时必须同步递增
  `session_generation`，写命令严禁重试。
- **文件名与版次字段兼容**：部分环境下 `part_drawings` 的实际文件名保存在 `name` 字段而 `file_name` 为空，恢复核对逻辑必须同时匹配两者；同时不能用旧 `DocumentOfWFInstance` 历史流程关联判定禁止升版，反审回到「设计」态的图纸可正常追加版次。
- **文件代号字段兼容（2026-12-09 现场确认）**：界面“文件代号”有值时，
  `IEAPDrawingEntity.DrawNo` 仍可能返回空；必须继续调用实例属性
  `GetValueAsString("drawno")`，必要时再试 `"DrawNo"`。helper 的
  `DrawingDrawNo()` 统一处理该回退，`part_drawings`、`query_part_documents`
  和重复对象匹配均不得直接信任汇总属性 `DrawNo`。Python 端还应从规范文件名
  前缀解析图号，作为第二道只读兜底。
- **导入/追加区分**：上传弹窗中的“在现有版本上追加新的版次”底层是在同一 `Drawing(1002)` 与同一 `drawingRev` 下追加 `drawingItr(3221) + File(3064)`；不能将其与 `EAPDrawingEntity.NewRelease()`（`new_release`）混淆。
- **低层 `InputFileToPart` 一次只允许尝试一个类**：该调用是写入，
  返回 `null` 或抛异常不能证明没有创建对象。过去按
  `CappDocument → Document → Drawing → CappDocument` 连续回退，存在对同一
  PDF 连续导入并误追加版次的风险。尽管 2026-12-08 已另案确认 `P03` /
  `03.HT.HGB03-06150` 重复版次的实际现场触发源是导入框同步超时重入，仍必须
  坚持单类单次安全规则：只调用当前图纸类型对应的单个类，结果不明时停止并
  待核实，不得换类重放，并记录实际尝试次数。

---

## 6. 弹窗自动确认与客户端阻塞排查

- **严格守卫矩阵**：
  1. **导入文件确认对话框**：精确标题、正文及 `Button` 类归一化匹配（兼容 `确定(O)` / `&确定` / `IDOK`），在 `upload` 命令作用域且窗口归属约束下处理；
  2. **对象已经存在提示框**：必须限定当前 helper PID 与当前目标文件名，且通过 WPF UI Automation（`AutomationElement`）选中「追加新的版次」单选框并回读 `SelectionItemPattern` 验证选中状态后才允许点击「确定」（避免过去 `BM_CLICK` 仅点到文本标签导致误操作）；
   - 唯一命中并完成作用域校验后，先把该窗口恢复、置顶并尝试激活，再读取
     UI Automation 子树；后台或最小化的模态框可能没有可用的已渲染控件树。
   - `%TEMP%\caxa_autoconfirmer.log` 记录激活结果（窗口是否可见、是否在前台）
     和后续控件状态，并会随脱敏诊断包一并导出。
  3. **同一用户已经登陆提示框**：精确校验标题“提示框”、正文“同一个用户已经登”与错误码 `0x83060607`，且绑定 `_loginInProgress` 与当前 helper PID；
  4. **关系删除确认框**：仅在 helper 自身执行关系删除且窗口归属当前 PID 时点击“是”。
- **客户端模态阻塞**：若本机桌面上的 CAXA 客户端停留在“确定退出系统吗？”或授权模态提示框，后台 helper `login` 通信会长时间无响应；排障时需先检查并关掉客户端阻塞模态框。

---

## 7. 原始抓包与事件归档追溯

- 工作流抓包原始分析：[caxa_workflow_capture_analysis_20261105.md](archive/caxa_workflow_capture_analysis_20261105.md)
- 高级查询 SQL 抓包原文：[caxa_advanced_search_capture_20261126.md](archive/caxa_advanced_search_capture_20261126.md)
- `LinkSubPart` 空引用事故日志：[INCIDENT_20261121_LINKSUBPART.md](archive/INCIDENT_20261121_LINKSUBPART.md)
- 早期业务与真机发现原文：[BUSINESS_AND_CAXA_FINDINGS_20261106.md](archive/BUSINESS_AND_CAXA_FINDINGS_20261106.md)

## 8. 图纸查询、版本、流程与本地查看

### 8.1 Drawing/CappDocument 属性

`class_attributes(1002)` 和 `class_attributes(1003)` 均包含：

- `drawno`, `location`, `filetype`, `pageno`, `pagesize`, `checker`,
  `verifyman`, `name`, `description`, `creator`, `creationdate`,
  `lastmodifier`, `lastmodifydate`, `state`, `checkoutflag`, `WfState`。

现场 Drawing `22869` 的 `WfState=结束`、`creator=王迟瑞`、
`filetype=PDF`，说明列表状态和创建信息可直接读取。

### 8.2 历史版本与临时文件

`drawing_history` 返回 `EAP2DDrawingIteratorEntity`。每个历史项包含：

- `ObjectID`
- `IteratorNo`
- `Creator` / `CreationDate`
- `Description`
- `FileType`
- `TempFilePath`

样例：

`...\CAXA EAP\1.0\temp~~\3221-62940\04.22.HX18E20H-01 排气组件.PDF`

2026-11-30 再次现场只读核验时，样例的三个 `TempFilePath` 已经全部不存在，
证明该路径只能当临时线索，不能作为长期缓存或“查看”源。

#### 8.2.1 `DownLoadFile` 参数与版本下载

`IEAPDrawingEntity.DownLoadFile(string filePath, bool IsConvert)` 和
`IEAPDrawingIteratorEntity.DownLoadFile(string filePath, bool IsConvert)`
的参数名虽然是 `filePath`，但其内部先调用 `Path.GetDirectoryName(filepath)`，
随后交给 `IDocmentManager.DownloadIterationFile(iterator, filepath, IsConvert)`。
因此必须传入**完整目标文件路径**，不能传目录；传目录时返回失败且不生成文件。

查询页为每次下载创建唯一的 `.download-*` 临时目录，helper 返回真实写入文件后，
Python 再以 `document_id + version_object_id + size + extension` 命名移动到
`%LOCALAPPDATA%\caxa_query_cache`。历史版本分别调用对应
`EAP2DDrawingIteratorEntity`，当前版本调用 `IEAPDrawingEntity`。

### 8.3 Part 真实上级与 Product 上下文

- `IEAPPartEntity.ParentParts()` 在 2011r3 的部分对象上返回字段全空的占位行；
  `ParentProducts()` 也可能为空。
- 真实上级使用 `PartPartLink(1037)` 高级查询：
  - `condition.QueriedClassID = 1037`
  - 查询角色 B 为 `SubAssemblyPart`，目标 Part 类为 `Part`，
    `IdentityNo` 精确匹配
  - 原始查询角色 A 为 `ParentAssemblyPart`
  - 结果 `RoleAObject` 是真实上级 Part，`RoleBObject` 是查询 Part
  - Part2Part 借用标志属性名是小写 `reference`
- 整机/根 Part 的实际 Product 使用 `ProductPartLink(1036)`：
  - 查询角色 B `TopAssemblyInProd` 精确匹配总装 Part
  - 原始查询角色 A `ProdWithTopAssembly` 返回 Product
- `01/02/04` 固定 Product 先按 Product `IdentityNo` 精确查询；未命中时才走
  总装关系全库查询。现场 `03.HT.HGB05-05025B` 命中 Product `687`，
  `03.HX21.E20H-03L` 命中 Product `1377`。
- 查询页向上寻找 Product 时只沿 `reference=False` 的归属边；借用上级不进入
  初始左树。
- ProductFolder 路径不能为一次查询递归构建全库目录索引。实测首次查询因此耗时
  约 `34.9s`，同会话第二次因索引已缓存降到 `0.195s`。正确快路径是：
  - `IEAPProductEntity.RelatedProductFolders()` 取当前 Product 的直接目录；
  - `IEAPProductFolderEntity.Parent` 逐级向上拼接实际路径；
  - 只在已有完整目录索引时才复用索引兜底，不为查询强制扫描全部目录。
  改动后同一首轮 `query_part_navigation` 约 `0.34s`。

### 8.4 图纸关联流程

对 Drawing/CappDocument 使用
`related_objects(class_id, object_id, role_name="DocumentOfWFInstance")`
可以取得关联流程对象。返回集合会同时混入：

- `WFProcessInst`
- `WFActivityInst`
- `WFWorkitem`

查询页只保留 `WFProcessInst`。类属性包含：

`process_def_id`, `state`, `start_time`, `end_time`, `template_id`,
`name`, `description`, `creator`, `creationdate`。

当前审核打印流程样例 `template_id=1`。

### 8.5 外部查看与缩略图

`viewermap.xml` 同时存在三种方式：

- `opentype=0`：ActiveX COM，例如 `CAXAVIEW.CaxaViewCtrl.1`；
- `opentype=1`：ShellExecute；
- `opentype=2`：CreateProcess。

本机 PDF 使用 PdfCraft 外部 EXE；EXB/DWG 使用 CAXA ActiveX，XML 中没有
外部 EXE。Windows Shell `IShellItemImageFactory` 对 PDF/EXB/DWG 实测都只
返回文件类型图标，不是图纸内容缩略图。

因此查询页的 PDF 预览采用：

- 读取 PDF 总页数并按当前页后台渲染 PNG；支持逐页翻页、旋转和缩放；
- Tk 使用 Canvas + `PhotoImage`，Qt 使用 `QGraphicsView/QPixmap`；
- EXB/DWG 及其它文件提示右键“查看”；
- “查看”遵循 Windows 文件关联。

### 8.6 CAXA 客户端设计树加载方式（2026-12-01）

- “图文档”入口为 `RuntimeToolByBCG.exe -a caxavault`。
- 首屏只加载“产品大类”和“回收站”两个根节点，速度很快。
- 首次展开“产品大类”时，客户端保持到 SQL Server `1433/tcp` 的连接，直接通过
  `CDatabaseEx` / `CCxDalPersistenceManager` 执行 TDS 查询。
- 全端口抓包显示一次展开触发约 2,080 次 `T_PartDrawing`/`T_drawing` 查询和
  2,041 次 `T_PartPartLink`/`T_Part` 查询；这是逐节点 N+1 加载，期间客户端
  出现“未响应”。因此“客户端启动秒开”是根节点首屏，不等于一次读取完整设计树。

EAP SDK 中对应的只读能力：

- `product_folder_index`：读取完整 ProductFolder 目录树，现场 76 个目录约
  `1.6s`。
- `products_in_folder(folder_path)`：只读取一个目录的直接 Product，现场
  “通用件”约 `0.1s`。
- `product_root_parts(product_id)`：读取 Product 的直接根 Part，现场约 `1.3s`。
- `part_children(part_id)`：使用 `ObjectStore.NewQuery()` 查询
  `Part2PartLink (1037)` 的 RoleA/RoleB，再读取借用标记与数量。
  481 个子项从高层 `Part.Children()` 的约 `56s` 降到约 `7.5s`，结果数量一致。
- `part_children_page(part_id, start, limit)`：helper 在进程内保存查询迭代游标，
  每次只解析一页端对象。`01.10` 的 481 个子项按 40 项分页：
  第一页约 `3.8s`，后续每页约 `0.32s`，总计约 `7.3s`。Qt 树在第一页返回后
  立即显示，并持续追加后续页。
- `search_parts_sql(keyword, limit)`：固定查询 `T_Part`，条件为
  `Recycle_ID=0` 且 `IdentityNo` 或 `name` 包含关键词。排序依次为图号完全
  匹配、图号前缀、图号包含、名称完全匹配、名称前缀、其余名称包含。关键词
  最多取前 200 个字符，结果默认 100、最大 500，单引号在拼入固定模板前转义。

原生客户端更快是因为它在一条 SQL 中直接 JOIN 出 Link 和子 Part 身份/名称。
2026-12-01 已确认可复用 CAXA 自己的数据库管理器：

- `CxDalDatabaseMgr.config_path` 指向 CAXA
  `template\CommData`；`create_database()` 由 CAXA DLL 内部读取并解密
  `DBCfg.xml`。
- helper 不读取、记录或保存数据库密码。
- 公共只读查询路径允许使用固定的只读 `SELECT` 白名单，其中设计树部分用于
  `T_PartPartLink + T_Part` 的 Part 直接子项查询，参数只有已校验的正整数
  `part_id`。
- `01.10` 的 481 个直接子项通过该只读 JOIN 返回约 `0.03s`。
- `part_parents_sql(part_id)` 固定 JOIN `T_PartPartLink` 的 RoleA 父 Part 与
  `T_Part`，返回父级身份、名称和 `reference`；用于无缓存定位父链，参数只有
  已校验的正整数 `part_id`。
- `product_root_parts_sql(product_id)` 固定 JOIN `T_ProductPartLink` 的 RoleB
  Part 与 `T_Part`，返回 Product 的直接根零件；用于定位链停止点和根节点缓存。
- `query_product(keyword)` 固定查询 `T_Product.[name]`，避免 SDK
  `_svc.QueryProduct()` 在部分名称组合上抛出索引越界；返回名称、图号和对象 ID。
- 纯中文名称查询通过 `search_parts_sql` 现场返回约 `0.04-0.30s`，不再走
  全产品树递归 `find_part`。
- 只允许公共只读查询白名单的 `part_children_sql`、`part_parents_sql`、
  `product_root_parts_sql`、`query_product` 与 `search_parts_sql` 五个固定入口
  使用该路径；上传、写前查重/写后强刷新回读、关系删除/解除、建对象和流程写入
  继续严格走 EAP SDK。

实现不得保存数据库账号，也不得开放任意 SQL、表名或连接参数。只读 SQL 失败时
必须回退 EAP；Qt 上传与查询端使用上述固定只读路径按节点后台加载，并持久化到本机
只读设计树缓存。

### 8.7 工艺文档借用关系（2026-12-04）

程序集反射确认 `IEAPPartEntity.ReferenceToMe(IEAPEntityBase)` 的对象分派：

- 粘贴对象是 `IEAPPartEntity` 时，使用 `SubAssemblyPart` 引用；
- 粘贴对象是 `IEAPDrawingEntity` 时，使用 `DrawingInPart` 引用；
- 工艺文档借用即对目标 Part 调用
  `ReferenceToMe(sourceCappDocument)`，内部执行
  `LifecycleControl.Reference(targetRaw, "DrawingInPart", documentRaw, true)`。

因此工艺文档借用与零件借用共享 `Reference=True` 语义，但不能复用
`Part2PartLink(1037)`。读取目标 Part 的文档关系时，
`Part.GetAllMaterDrawing()` 的 `CompositeEntity.Link` 可转换为
`IEAPPart2DrawingEntity`，其 `Reference` 明确区分归属与借用。

安全实现顺序：

1. 从来源 Part 的实际文档集合确认目标 `CappDocument(1003)`；
2. 目标必须是唯一 `02.*` 半成品或 `03.*` 整机 Part；
3. 用 `document.GetLink(targetPart)` 检查已有关系；
4. 已有 `Reference=True` 直接复用，已有 `Reference=False` 阻止；
5. 调用 `targetPart.ReferenceToMe(document)`；
6. 刷新双方后再次 `GetLink()`，必须看到 `Reference=True`。

写入结果无法回读时按 uncertain 记录，禁止自动重放。

### 8.8 统一只读查询契约与 helper 变更（2026-12-10）

配合 `feat/qt6-frontend` `PartContext + DesignPath + DesignTreeStore` 重构（`06bb619`），`caxa_helper.cs` 与 `CaxaBridge` 对只读查询契约补充以下明确语义：

1. **`part_basic_by_id`（列入 `bridge.py::READ_COMMANDS`）**：仅通过 EAP `GetPart(part_id)` 读取单个 Part 标量属性（`part_id`、`identity`、`name`、`MaterialNo`、`description` 及创建/修改信息），不再像 `query_part_navigation` 那样附带检索、Product 扫表或枚举 children/parents/link 诊断；用于点击设计树节点与多候选消歧后的按 ID 首屏展示。
2. **严格三态 `TryParseReferenceFlag`**：helper 侧统一用 `TryParseReferenceFlag(object raw, out bool value)` 解析 `Part2Part` 的 `reference` 与相关布尔标志，对 `null`、`DBNull` 及未识别字符串不再静默回退为 `false`，而是输出 `null` 与 `warnings`，交由 Python 端统一映射为 `ReferenceState.UNKNOWN` 并在路径定位中拦截。
3. **稳定边身份（`link_id` / `link_class_id`）**：`product_root_parts_sql` / `product_root_parts` 与 `part_parents_sql` / `part_children_sql` 统一返回 `link_id` 与 `link_class_id`，使缓存层可直接以稳定边节点 ID（`product-root:` / `part-edge:`）防重放覆盖。
4. **搜索截断指示（`search_parts_sql`）**：使用固定 `TOP (limit + 1)` 准确输出 `truncated` 与 `has_more` 标志，供 Python 搜索层在列表截断时禁止自动盲选。
5. **目录索引新鲜度与会话代数**：`product_folder_paths` 不再遍历每个目录的 `RelatedProducts` 构建全库 Product 反向路径表，而是复用目录骨架索引，并以目标 Product 的 `RelatedProductFolders()` 解析 canonical 路径；`product_folder_index` / `find_product_folder` 暴露 `built_at`、`session_generation` 与 `force_refresh` 参数，并缓存 canonical path、folder ID 和 `IEAPProductFolderEntity`。Python `CaxaBridge` 在因瞬态错误（如 `"行为传播执行被终止"`）销毁并重建 helper 进程重新登录时递增 `session_generation`，使内存 single-flight 键与 helper 侧会话索引同步失效。
6. **`related_objects` 的 Product canonical folder**：查询
   `TopAssemblyInProd` 时可请求 `folder_paths`。helper 不展开 ProductFolder
   下的所有 Product，而是在目录骨架索引中缓存
   `folder_id -> canonical path`，再按目标 Product 的
   `RelatedProductFolders()` 返回完整路径。禁止把只有叶子名的短路径
   （如 `V1`）直接当作唯一设计树路径；短路径仍须经过完整路径消歧。
7. **ProductFolder 展开对象缓存**：`product_folder_index` 构建目录骨架时同时
   保存 canonical path、folder ID 和 `IEAPProductFolderEntity`。之后
   `products_in_folder` 直接复用对象读取 `RelatedProducts`；禁止每次点击都从
   全部根目录执行 `FindProductFolderRecursive()`。
8. **单边关系窄查询与轻量身份核验**：`find_part_relation` 优先通过子件侧
   `Part2PartLink(1037)` EAP 查询返回单条关系的 `exists` / 三态 `reference` /
   `link_id` / `link_class_id`，仅当子件查询接口不可用时回退父级 `Children`
   枚举；不可读端点返回错误，绝不把未知状态当作“不存在”。上传预检、建链前后
   核对和整批最终回读使用该命令；缓存 Part 的身份确认使用
   `part_basic_by_id`，不再为身份校验调用会枚举完整关系树的 `part_info`。
   `find_product_folder` 对 canonical 路径优先复用目录对象缓存，短名称和
   非规范输入才保留递归兼容回退。
