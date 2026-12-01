# 验证状态面板

本文记录当前主干代码与发布基线的最新离线验证结果、构建指纹及工作机真机验收矩阵。早期按时间记录的阶段性全量验证日志已归档至 [`docs/archive/VALIDATION_20261106.md`](archive/VALIDATION_20261106.md)。

---

## 1. 当前验证基线与构建指纹

- **当前正式发布版本**：`v1.3.3`
- **GitHub Release**：
  `https://github.com/rngt713-art/caxa-drawing-tools/releases/tag/v1.3.3`
- **Release 目标远端提交**：`7bcb90ba7b3d4f0fe0c011f772c83b331ee3eea6`
  （内容树与本地代码提交 `7fc1b3f` 一致；后续文档提交继续推进 `main`）
- **上一个正式发布版本**：`v1.3.2`
- **Release 目标远端提交**：`c499fda54984c99b52eb2523190c989b4492aeb3`
  （内容树与本地代码提交 `c053538` 一致；后续文档提交继续推进 `main`）
- **上一个正式发布版本**：`v1.3.1`
- **上一个正式发布版本**：`v1.3.0`
- **最新构建产物指纹**（无代码修改之下的对应构建）：

| 工件路径 | SHA-256 | 说明 |
| --- | --- | --- |
| `app/caxa/caxa_helper/caxa_helper.cs` | `9cf17b8de1844de343a87082fa5fa34ff7060741c98ead95f549a5ce4488f372` | v1.3.2 文件名解析、前缀查询和精简导航 |
| `app/caxa/caxa_helper/caxa_helper.exe` | `fae493f7d8da76b48fb7dca02048485aae349fa945bb7740d9c5092316400a4b` | 本地基于 CAXA 2011r3 引用编通的 x86 helper |
| `dist/图纸上传助手.exe` | `5eb1eb7f6fd813cdf0e996a80a970ad2f66aa51f09d3a11044d0fec5c40a5419` | v1.3.3 真实文件剪贴板、文件名查询和结果选择表的 64 位单文件构建 |

---

## 2. 当前离线全量验证（2026-11-30）

以下套件全部运行通过（**合计 351 项用例通过**；未连接 CAXA 服务）：

| 套件 | 执行命令 | 结果 | 覆盖说明 |
| --- | --- | --- | --- |
| 字节码编译检查 | `python -m compileall -q app` | **通过** | 全部 Python 模块语法无误 |
| 单元测试与回归 | `python -m unittest discover -s tests -q` | **278 通过**（`skipped=2`） | 新增 Windows 文件剪贴板、文件名解析、前缀查询、查询树、离线夹具和 PDF 预览回归；2 个跳过仍为可选识图依赖 |
| 独立验收 | `python tests\run_external_acceptance.py tests\acceptance\independent_acceptance.py` | **19 通过** | 核心上传业务契约与故障路径 |
| 边界与 C# 源码提取 | `python tests\run_external_acceptance.py tests\acceptance\boundary_acceptance.py` | **9 通过** | 提取真实 `caxa_helper.cs` 方法独立编译及故障注入校验 |
| 真实 Tk UI 验收 | `python tests\run_external_acceptance.py tests\acceptance\ui_acceptance.py` | **43 通过** | 层级树编辑、拖拽、已有原件切换、核实窗口、借用撤回、查询页独立 busy 与固定右键菜单 |
| 仅工艺文档 Tk UI | `python tests\run_external_acceptance.py tests\acceptance\process_only_ui_acceptance.py` | **2 通过** | 纯 `Z02`/`Z03` 工艺文档批次界面与补建逻辑 |

> 注：以上离线测试不连接真实 CAXA；实际只读查询另行在 CAXA 客户端验证。

---

### 2.1 2026-11-30 借用撤回边界补强

- 任务锁忙碌或本批已有待核实操作时，撤回只返回阻止错误，不修改关系状态；
  回归覆盖 `undo_borrow_busy`、`undo_borrow_pending_block` 且不调用远端解绑。
- 撤回成功后的 `OP_UNLINKED` 作为本批墓碑；重新加载原始清单时移除对应关系，
  显式重新挂接成功后墓碑失效。
- 定向回归：`test_undo_batch_borrow` 8 项、`BatchBorrowUndoLogicTests` 2 项、
  真实 Tk UI 验收 42 项通过。按用户要求未重新执行全量测试。
- 原地撤回仍属于测试功能，必须在工作机小批验收后再扩大使用范围。

### 2.2 2026-11-30 图纸查询功能可行性核验

- `query_parts` 精确命中 Part `31911 / 04.22.HX18E20H-01`。
- `part_drawings` 返回 Drawing `22869` 及当前版次 `b.2`。
- `drawing_history` 返回 `a.1/b.1/b.2`、创建人、创建时间和历史对象 ID；
  `TempFilePath` 可作为临时线索，但正式实现应显式缓存下载。
- Drawing 反查 `DocumentOfWFInstance` 成功取得 `WFProcessInst`
  `10990/10991/11003/14163`；需过滤 activity/workitem。
- `WFProcessInst` 类属性包含 `template_id`、状态、创建人和时间。
- Windows Shell 对 PDF/EXB/DWG 只返回文件图标，不能用作嵌入预览。
- 由此确定首版只嵌入预览 PDF 第一页；其它文件统一提示右键查看，外部打开
  遵循 Windows 文件关联。

### 2.3 2026-11-30 图纸查询功能实现验证

- 公共 Notebook 已加入“上传 / 图纸查询”；上传 busy 不改变查询按钮状态，
  查询页右键固定为“查看 / 工作版本 / 流程”。
- helper x86 重新编译成功；新增命令全部纳入 `READ_COMMANDS`，定向协议测试覆盖
  `query_part_navigation`、`query_part_documents`、
  `download_document_version`、`drawing_workflows` 和
  `find_products_by_part`。
- 现场只读结果：
  - `04.22.HX18E20H-01 / Part 31911`：实际 Product `04 虚拟件`，
    ProductFolder `通用件`，真实归属上级 `04.22`；两个借用整机上级不进入初始树。
  - `03.HT.HGB05-05025B / Part 44135`：通过 ProductPartLink 命中 Product
    `687`，目录 `HT合同特殊/HGB系列`。
  - `03.HX21.E20H-03L / Part 44510`：命中 Product `1377`，目录 `HX系列`；
    4 个直接借用子项的图号与名称均由 Part2Part 端点补齐。
  - `01.21.01.SFD2-17-01-01 / Part 44309`：真实归属上级
    `01.21.01.SFD2-17-01 / 44308`，Product `01 通用件`。
  - `04.13.HX21E20H-06 / Part 44511`：只显示非借用归属 `04.13` 和 Product
    `04 虚拟件`；借用整机 `03.HX21.E20H-03L` 被过滤。
- Drawing `22869` 当前版与历史 `a.1 / 47928`、`b.1 / 62939`、
  `b.2 / 62940` 均通过完整目标文件路径成功下载；大小分别为
  `344258 / 344258 / 363619` 字节。`pypdfium2` 第一页渲染成 PNG 后目视确认
  为真实排气组件图纸，不是文件图标。
- `DocumentOfWFInstance` 返回 4 个 `WFProcessInst`
  `10990 / 10991 / 11003 / 14163`，均映射模板 `审核打印`；
  activity/workitem 被过滤。
- 真实 Tk 查询页现场截图验证了 `HX系列 → 产品 → 整机 → 借用子项`、
  分类文档表、当前文件大小补全和 PDF 第一页预览。
- 性能定位与修复：
  - 原首次 `query_part_navigation` 为 `34.909s`，同一 helper 会话第二次
    `0.195s`；身份、Part 和 Document 查询均低于 `0.7s`，说明不是 CAXA 数据
    本身或本地元数据缓存陈旧。
  - 慢点在首次查询触发 `EnsureProductFolderPaths()`，递归构建全库 ProductFolder
    索引。改为当前 Product 的 `RelatedProductFolders()` + `Parent` 快路径后，
    一个 `03` 样例的导航命令降到 `0.34s`。
  - 现场复核确认 `0.34s` 不是端到端查询：`04.22.HX18E20H-01` 的实际导航仍需
    `5.9s`，其中 `part_info` 诊断约 `1.9s`，Product 上下文约 `3.9s`；首次
    进入查询页还需约 `2s` 登录独立 helper。
  - v1.3.1 删除聚合查询不需要的 `part_info` 诊断和历史计数，改用
    `TopAssemblyInProd` / `SubAssemblyPart` 角色直取。现场导航降为
    `04：0.69s`、`03：0.45s`；文档列表为 `0.30s / 0.07s`。
  - 查询标签页选中后在后台预连接 CAXA；完成预连接后，从点击查询到列表显示
    实测约 `0.95s`。
  - 查询页只持久缓存显式下载文件和预览 PNG；Part/文档/版本/流程元数据每次
    搜索实时读取。
- UI 复核：右侧文档表与预览/版本区已调整为主窗口高度约 `38% / 62%`；
  工作版本表全部列在默认宽度内可见，PDF 第一页可完整缩放进放大后的预览区。
- 查看缓存文件改用图纸显示名保存，单元测试覆盖中文名称、扩展名保留和 Windows
  非法字符清理；内部唯一性由 `documents/class_id_drawing_id/version/size`
  目录保证。
- 现场点击 `03.HX21.E20H-03L` 下的借用子项 `01.75.HX300E-B 说明书` 后，
  右侧文档表切换为该零件的 2 个文档，下方属性显示物料编码、Product `01 通用件`、
  ProductFolder `通用件`、真实归属上级和子项统计。
- v1.3.2 现场验证：
  - 查询 `01.21.01.SFD2-17` 返回 21 个名称/代号匹配项，选择
    `01.21.01.SFD2-17-01 / 防爆箱主体` 后约 `1.3s` 加载。
  - 粘贴 `01.21.01.SFD2-17-01 防爆箱主体.pdf` 后约 `1.0s` 直接加载。
  - 右键“复制”和 `Ctrl+C` 均复制当前图纸显示名。
- v1.3.3 现场验证：
  - 再次核清需求后，“复制”改为真实文件而不是名称。
  - PDF `01.21.01.SFD2-17-01 防爆箱主体.pdf` 成功写入 Windows `CF_HDROP`。
  - 剪贴板回读得到完整文件路径，可在资源管理器或邮件附件区域粘贴。
- 查询页已套用上传页的白色面板、蓝色查询按钮、Toolbar 按钮、Treeview 标题和
  勾选控件样式。
- 离线验证：278 项单元测试通过（2 项可选识图依赖跳过）；独立验收 19 项、
  边界/C# 源码提取 9 项、真实 Tk UI 43 项、工艺专用 Tk UI 2 项通过。

### 2.4 2026-11-30 无 CAXA 离线夹具验证

- 新增 `FixtureBridge`，实现查询页所需的只读导航、文档、版本下载、流程和
  ProductFolder 快照读取协议。
- 设置 `CAXA_FIXTURE_ROOT` 后，查询页自动进入“离线夹具模式”，无需填写
  CAXA 服务器、端口或用户名；查询使用独立 bridge，不启动 helper 子进程。
- 私有开发快照规模：76 个 ProductFolder、139 个 Product、973 个合成 Part、
  834 个合成文档、2502 个合成版次和 139 个合成流程；真实文档内容全部替换为
  明显标注的 `SYNTHETIC` 占位模板。
- 私有仓库快照清单和全部文件 SHA-256 校验通过。
- 真实 Tk 界面验证：查询 `SYN.01.ROOT` 返回 4 个文档，加载 PDF 第一页成功，
  端到端约 `0.157s`。
- 定向回归：`test_query_feature` 10 项、`test_fixture_bridge` 1 项及
  `compileall` 通过；私有仓库内再次执行 11 项定向回归和离线 UI 探针通过。

### 2.5 2026-12-01 Qt 设计树

- 抓包确认 CAXA 客户端设计树为 1433 直连的逐节点查询；一次刷新约产生
  2,080 次图纸查询和 2,041 次父子关系查询，界面会短时无响应。
- 新增 EAP 只读命令：
  - `products_in_folder`：现场 76 个目录读取约 `1.6s`，单目录产品约 `0.1s`。
  - `part_children`：481 个直接子项约 `7.5s`，结果数与高层
    `Part.Children()` 的 481 项一致。
  - `part_children_page`：40 项一页，第一页约 `3.8s`，后续每页约
    `0.32s`，总计约 `7.3s`；Qt 树在第一页即开始显示并持续追加。
  - `part_children_sql`：通过 CAXA 自带只读数据库管理器查询 481 个直接子项，
    约 `0.03s`；EAP 分页继续作为失败回退。
- Qt 查询页左侧新增“设计树 / 查询结果”标签页；设计树首屏只显示 ProductFolder。
- Product、根 Part 和 Part 子项按展开动作后台读取，并持久化到账号隔离的
  SQLite 缓存。
- 查询结果右键新增“定位到设计树位置”；离线夹具覆盖目录展开、产品展开、
  Part 子项展开和反向定位。
- 当前 Qt + 离线全量单测共 **290 项通过**。

### 2.6 2026-12-01 名称查询与取消

- 纯中文名称查询新增只读 SQL 路径，同时匹配 Part 图号和名称。
- 现场验证：
  - `排气组件`：约 0.30s；
  - `压缩机机头`：约 0.04s，首项 `01.10`；
  - `防爆箱`：约 0.05s。
- 图号 `01.10` 排序在名称中包含该字符串的结果之前。
- 查询中主按钮切换为“取消”，会终止当前 helper 进程并立即恢复输入。

## 3. 真机验证状态矩阵

下表区分**历史版本已在工作机/抓包验证过的功能**与**在 `79e5c28` 修改后仍待工作机小批验证的内容**：

| 模块 / 功能点 | 历史真机验证情况 | `79e5c28` 后当前状态 | 说明 |
| --- | --- | --- | --- |
| 基础登录、`PlmComApi` 设备注册与 EAP PATH 注入 | 已于 `v1.1.x` 在多台现场机验证 | **待回归确认** | `79e5c28` 加固了空密码、弹窗锁 `_autoLock` 与退出清洁注销 |
| 整机 Part 优先查询 & `product_folder_index` | 已在 `v1.2.6` 现场只读实测（76 目录/39 顶层，4 台整机约 0.25s） | **待回归确认** | 本轮将 `product_folder_index` 补充归入 `READ_COMMANDS` |
| 归属 / `NewOneLevelLink(1037)` 借用与 `LinkSubPart` 回读回退 | 已在 `v1.2.1+` 多批真机实测并核对 `link_endpoints` | **待回归确认** | `79e5c28` 新增 `link_class_id` 返回与空引用防御 |
| 自动追加版次弹窗（UIA）与 `Refresh()` 版次刷新 | 已部分验证，部分老旧复现依赖客户端状态 | **待真机验证** | 本轮修复了 `SendMessageTimeoutPtr` EntryPoint、`ClickChildContaining` 按钮类判定与防死锁，须真机实际触发一次重复框回归 |
| 「核实待定结果」自动回读与独立「发起审核打印」 | 线下全覆盖 | **待真机验证** | 需工作机现场实测写中断恢复与补发流程 |
| **仅限本批新建借用的原地撤回** | *新功能* | **待真机首次验证** | 已完成单测与 UI 离线全覆盖，须按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4.2 `T5` 完成工作机实测 |
| 自动覆盖更新器（`update_checker.py`） | 已在 `v1.2.0+` Release 链验证思路 | **待回归确认** | 本轮加固了 HTTPS 校验与替换失败回滚；待下一正式 Release 实测 |

---

## 4. 历史验证与归档链接

- 全量按日期追加的历史验证明细（`v1.0.0` ~ `v1.2.6` 各阶段测试项、真机任务号及对象 ID 核对）：[`docs/archive/VALIDATION_20261106.md`](archive/VALIDATION_20261106.md)。
- 阶段性能测量数据与历史现场修复记录：[`docs/archive/FIXES_AND_PERFORMANCE_20261113.md`](archive/FIXES_AND_PERFORMANCE_20261113.md)。
