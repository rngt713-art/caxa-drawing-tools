# 历史归档：2026-12-11 文档治理前的验证记录

> **归档状态（2026-12-11）**：本文是文档治理前的完整验证面板，保留按日期累计
> 的离线测试、现场只读、构建指纹和真机记录。当前有效基线以
> [`docs/VALIDATION.md`](../../VALIDATION.md)、
> [`HANDOFF.md`](../../HANDOFF.md) 和
> [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md) 为准。

本文记录当前主干代码与发布基线的最新离线验证结果、构建指纹及工作机真机验收矩阵。早期按时间记录的阶段性全量验证日志已归档至 [`docs/archive/VALIDATION_20261106.md`](../../archive/VALIDATION_20261106.md)。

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

### 1.1 Qt6 预览分支历史基线（2026-12-01）

- 分支：`feat/qt6-frontend`
- 最新功能提交：`f2a77a5 fix(query): support name search and cancellation`
- 当时 `VERSION` 与 `app/version.py` 仍为 `1.3.3`；本地预览产物另用
  `v1.4.0-qt6-preview.4` 标识，尚未发布正式 Release。

| 工件 | SHA-256 | 说明 |
| --- | --- | --- |
| `app/caxa/caxa_helper/caxa_helper.cs` | `4f99727e97c0b1b0bdddb54c1557be06f7eb8e4ee2c2423dff154a94e2daee9c` | 设计树分页、只读 SQL、名称搜索 |
| `app/caxa/caxa_helper/caxa_helper.exe` | `d44ebd62a02152ebcdc38e93d74e8bf1c11dc10357711d5872da82a0333edf69` | 基于 CAXA 2011r3 引用编通的 x86 helper |
| `dist/CAXA-Drawing-Uploader-Qt6-Preview.exe` | `fd3646c97242edeace6656013c3f5de6552b37cae1a22ef1f6b3a17a4f3f0713` | `-EN` 工艺文档与人工整机覆盖修复后的本地预览 EXE |

### 1.2 历史远端审计基线（2026-12-02）

- 分支：`feat/qt6-frontend`
- 远端/本地 HEAD：
  `2565702 chore(release): harden v1.4.0 from full audit and prepare pre-release`
- 源码版本：`VERSION` 与 `app/version.py` 均为 `1.4.0`。
- helper 源码 SHA-256：
  `20759128b187235865ec0a91896751fdba08956821308821a9e5701fdaef1807`
- helper EXE SHA-256：
  `bdba92c8e4daab7d572a019ec8802449772836ee71a10ae92e92026cb743befb`
- 本地预览 `v1.4.0-qt6-preview.8` SHA-256：
  `9a087d30feec53d3e37fab860ea04514a5fcbdb6feb3a3408d1bab11b0fb5929`

### 1.3 2026-12-09 文件代号回退与离线夹具基线

- 分支：`feat/qt6-frontend`
- GitHub 远端基线：`28583f9 Merge remote-tracking branch
  'origin/feat/qt6-frontend' into feat/qt6-frontend`
- 本轮本地修复与记录：
  - `1f75a63 fix(upload): ignore whitespace before pdf suffix`
  - `a0dd5b8 fix(upload): normalize fullwidth punctuation in drawing names`
  - `c9a605c fix(helper): expose drawing code for duplicate matching`
  - `bf6a2ea docs: record single-upgrade duplicate diagnosis`
  - `0183381 docs: clarify canceled upgrade task timeline`
- helper 源码 SHA-256：
  `7a97173f522c26dbf75a1f93215ee12db1e3070254ea9ccf9317b91afaab0664`
- helper EXE SHA-256（preview.30 重编）：
  `b70f24de0d7974fef109be57516211f381a018f4c0b29c17a92f98fc81634830`
- preview.32 EXE SHA-256：
  `2c3ebf4d453f599a33445f3b8835aa78469b33931cb82324f944086627fcd8fe`
- 私有开发仓库新增离线夹具：`fixtures/caxa/2026-12-09/`。
- 验证：`compileall` 通过；全量离线单测当前 `394` 项通过；4 套外部验收
  `79` 项全部通过（独立 `19`、纯工艺 `2`、UI `49`、边界/C# `9`）；
  preview.32 已通过 12 秒启动冒烟。

### 1.4 2026-12-10 PartContext 统一架构重构基线（`06bb619`）

- 分支：`feat/qt6-frontend`（`06bb619 refactor(query): unify PartContext, DesignPath and DesignTreeStore`，`main` 保持 `0a26bd2` 未改动；暂未构建新的预览 EXE / Release）。
- helper 源码 SHA-256（已更新 `build/caxa_helper.json`）：
  `cc059e4f57bb38a3648ce460681317ce9fb4a6225d65686fe6639ca92cb188a6`
- helper EXE SHA-256（基于 `caxa_helper.cs` 重新编译）：
  `3b7ece075118dc65481b8d43009b7930991c892da2dee15bb6611e9138b97eb4`
- 离线验收基线：`compileall` 通过；全量单元测试 `417` 项通过（`skipped=2`）；`4` 套外部验收 `79` 项通过（独立 `19`、边界/C# `9`、真实 Tk UI `49`、纯工艺 Tk UI `2`）；Qt6 `MainWindow` 离屏启动冒烟通过（详见 §2.44）。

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
- 当时首版只嵌入预览 PDF 第一页，后续已扩展为多页翻页、旋转与缩放。
- 其它文件统一提示右键查看，外部打开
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
  分类文档表、当前文件大小补全和当时的 PDF 第一页预览。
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
  工作版本表全部列在默认宽度内可见，当时的 PDF 第一页可完整缩放进放大后的预览区。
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
- 真实 Tk 界面验证：查询 `SYN.01.ROOT` 返回 4 个文档，当时加载 PDF 第一页成功，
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
- `search_parts_sql` 使用固定 `SELECT`，关键词最多 200 字符、结果默认 100、
  最大 500，单引号转义；SQL 不可用时回退 EAP 查询。
- 查询中主按钮切换为“取消”。取消会终止当前 helper 进程、使旧请求编号失效并
  立即恢复输入，下一次查询会重新登录 helper。
- 代码验证：
  - `python -m compileall -q app tests` 通过；
  - 单元测试 `297` 项通过；
  - 边界/C# 源码验收 `9` 项通过；
  - helper x86 编译通过；
  - PyInstaller 预览 EXE 构建和启动冒烟通过。
- 离线夹具 `tests/test_qt_frontend.py` 覆盖“测试根件”名称查询、设计树展开、
  结果定位和预览切换；`tests/test_query_feature.py` 覆盖只读 SQL 搜索入口和
  `abort()` 终止在途 bridge。

### 2.7 2026-12-01 安全阀误借用日志分析

- 附件日志 SHA-256：
  `003d02e160650c39da35d01ca71bec7b6fe76b0512c5f735170f3400a5494b56`。
- 任务 `T20261201153656-a2e04d` 记录了 7 条图纸上传和 1 条审核打印流程
  `16431`，没有 `relation` 操作，也没有对应 `decision` 记录。
- 因此错误借用不是该任务新写入的关系；上传开始时借用边已经存在，日志无法
  进一步证明它来自旧上传包、旧版本自动推导还是人工挂接。
- 代码审查确认仍存在需要人工复核的组合：零件已是 CAXA 原件，但计划前缀父级
  下没有现有关系时，兼容逻辑会把计划归属降为借用；如果批内最近前缀比正确
  归属更宽，就可能出现“更具体归属 + 更宽借用”并存。
- 新增预计挂接上级显示和同系列借用提醒后，全量单元测试 `297` 项通过；Qt
  前端、关系规则、UI 逻辑、已有原件规则及 `compileall` 均通过。
- 同步回归：边界/C# 源码验收 `9` 项、真实 Tk UI `49` 项、工艺专用 Tk UI
  `2` 项；PyInstaller 预览 EXE 重建及 12 秒启动冒烟通过。

### 2.8 2026-12-01 中英文铭牌与人工整机覆盖

- `M03.NA.030250-T01EX-EN` 正确推导为工艺文档，所属整机为
  `03.NA.030250-T01EX`；末尾 `-EN` 只保留在工艺文档图号中。
- 旧上传包中 `machine=03.NA.030250-T01EX-EN` 会在加载时迁移为正确整机号。
- 人工把所属整机改为其他值时，保存前出现第二次确认弹窗；确认后记录
  `manual_machine_override` 并允许后续上传，取消则仍停留在编辑窗口。
- 人工覆盖与当前推导值/确认值绑定，图号或整机号更新后旧授权失效。
- 新增 bundle 校验和 Qt 编辑框回归后，全量单元测试 `297` 项通过；
  `compileall` 通过。

### 2.9 2026-12-02 v1.4.0 远端审计验证

- `914afd2`：设计树 SQL、缓存完整性、取消、helper 进程清理和 Qt6 UX 加固。
- `3f9721a`：新增脱敏诊断包、ERP/Excel 图号清单导出、设计树排序。
- `2565702`：更新器 HTTPS 重定向与缓存完整性加固、构建版本一致性、窗口关闭
  防护和上传编辑关系同步。
- 当前 HEAD 验证：
  - 单元测试 `325` 项通过；
  - 边界/C# 源码验收 `9` 项通过；
  - 真实 Tk UI `49` 项、工艺 Tk UI `2` 项通过；
  - `python -m compileall -q app tests` 通过。
- 尚未在拉取后重新构建和冒烟当前 `1.4.0` 预览 EXE。

### 2.10 2026-12-02 OF 系列产品排序修复

- 现象：`OFT114` 出现在 `OFT110` 之前，随后才是 `OFT110–113、115`。
- 缓存证据：`OFT114` 的 `identity=03.OF.015-06012`，而相邻产品
  `identity` 为空或 `OFT111`；界面显示的是产品 `name`。
- 根因：产品节点使用隐藏 `identity` 作为排序键，导致有 `03.*` 代号的产品被
  排到名称形产品之前。
- 修复：`design_tree.sort_design_rows()` 对产品使用 `name` 排序；零件继续使用
  `identity`，目录继续使用名称。
- 回归：新增 `OFT110/OFT111/OFT114/OFT115` 混合 identity 测试；全量 325 项
  单元测试及 `compileall` 通过；helper x86、预览 EXE 重建和启动冒烟通过。

### 2.11 2026-12-03 属性复制与复用配置持久化

- 查询属性表单元格改为透明只读输入框，文字可用鼠标拖选、`Ctrl+C` 或原生右键
  菜单复制，保留原有表格布局。
- 初次实现发现底层 QTableWidgetItem 文本与透明输入框叠加，已改为 item 只保存
  复制数据、不绘制文字，消除重影和裁切。
- 每个单元格增加显式右键菜单（复制选中文字、属性值、属性与值、全选）和
  单元格级 Ctrl+C；自动化鼠标拖选与复制通过。
- 复用上传页配置时，查询开始前调用上传页保存接口；相同连接签名只保存一次，
  输入发生变化后再次保存。
- 上传页保存前重新读取最新配置，只更新服务器、端口、账号、密码及上传设置，
  不覆盖查询页的复用标志、独立查询配置和设计树排序。
- 验证：328 项单元测试、Qt 前端 17 项、`compileall` 通过。
- 预览 EXE `v1.4.0-qt6-preview.8` 重建及 12 秒启动冒烟通过。

### 2.12 2026-12-04 工艺文档跨整机借用

- 需求：查询页 `CappDocument` 支持 `Ctrl` / `Shift` 多选，右键“借用”后切换到
  目标 `02.*` 半成品或 `03.*` 整机“工艺文档”页签，再右键“粘贴”；只新建
  借用关系，不复制、移动、升版或重新上传文件，也不提供归属粘贴。没有借用
  内容时不显示“粘贴”。
- EAP 方法已通过程序集元数据确认：`IEAPPartEntity.ReferenceToMe()` 对
  `IEAPDrawingEntity` 执行 `LifecycleControl.Reference(..., "DrawingInPart",
  ..., true)`，与借用零件使用相同的 `Reference=True` 语义。
- helper 新增 `borrow_process_document`，只接受 ClassID `1003`、`02.*`
  或 `03.*` 目标 Part；已有借用按 no-op 成功，已有归属冲突阻止，写后刷新并回读
  `DrawingInPart / Reference=True`，不能确认时标记 uncertain。
- 查询文档接口新增 `reference/link_object_id/link_class_id`；文档颜色沿用
  设计树关系色，`Reference=False` 为绿色、`Reference=True` 为橙色。
- 粘贴完成刷新文档后强制切回“工艺文档”页签，便于立即核对成功项。
- 上传页未勾选待上传图纸、但存在手工借用计划时，“开始上传”自动转到既有
  `start_manual_borrow()`，只执行关系写入；不新增独立按钮。
- 离线验证：
  - 单元测试 `333` 项通过；
  - 独立验收 `19` 项、边界/C# 源码验收 `9` 项通过；
  - 真实 Tk UI `49` 项、工艺专用 Tk UI `2` 项通过；
  - `python -m compileall -q app tests` 通过；
  - helper x86 重编成功；
  - Qt6 预览 EXE 重建及 12 秒启动冒烟通过。
- 当前工件：
  - helper 源码 SHA-256
    `5531cb545e02a80393040551eb87c4be736b0aafe674293c91f6f8da284d1e3e`
  - helper EXE SHA-256
    `4a8210c81cd9fc4bddf5cb9d4e74cf054e9c59ddde7372f2b7d438c836b6fc72`
  - `outputs/release-v1.4.0-qt6-preview.15/CAXA-Drawing-Uploader-v1.4.0-qt6-preview.15.exe`
    SHA-256
    `08204fbfe8a8cb308779a8d4ce06aae04858b03c05af43c581973ac1ec3a56ef`
- 仍待真实 CAXA 小批验证：来源文档关系回读、目标已有借用 no-op、目标已有
  归属阻止、绿色显示和 `Reference=True` 现场证据。

### 2.13 2026-12-04 新文档上传回读误判

- 现场 journal SHA-256：
  `6807dc58a55bd928966092a7654ced00ea52e902b1f2b266853a50bfd6fdd907`
- 最新任务 `T20261204113108-4f9861` 的 journal 只保留每个文档最终 upsert
  状态；目标 `Z03.HG.020100A-11P02` 最终记录为
  `CappDocument / 15354 / b.2 / 已确认成功`，没有保留中间尝试次数。
- 现场实际结果是最终判定成功，没有进入待核实；journal 的 upsert 结构也没有
  保留中间尝试，当前不能据此确定三份版本的产生原因。
- 本轮不修改上传成功/待核实或重试逻辑，只扩展上传全流程 trace。下一次复现后
  依据完整时间线判断是重复 helper 调用、重复批内条目、人工重试还是 CAXA 写入
  行为。
- trace 已落地：记录 staging、机械解析、上传前图纸列表、helper 调用耗时与原始
  返回、写后版次回读、类型校验和最终成功事件；成功 journal 的 `detail` 同时
  保存 `upload_diag` 与 `upload_trace`。
- 新版“导出诊断包”已包含 `journal/journal.sqlite3` 和
  `logs/ui_upload_log.txt`，复现时必须使用包含本轮 trace 的预览包导出诊断包；
  旧版生成的诊断包不包含这些事件。
- 回归：全量单元测试 `335` 项、独立验收 `19`、边界/C# 验收 `9` 项通过。

### 2.14 2026-12-04 打包导出路径与最新版本

- 打包导出记住上次选择的基础目录；下次打开优先使用，目录不存在时回退桌面/
 用户目录。
- 新增默认勾选的“只导出最新版本”：同一 `ClassID + 图号` 多条记录时按
  创建时间、iterator 数字、Object ID 排序保留最新一条；关闭后维持全部导出。
- 定向回归覆盖配置合并与路径回填、最新记录选择；Qt 导出夹具测试通过。

### 2.15 2026-12-04 升版重复框未自动激活

- 现场诊断包
  `CAXA-诊断包-20261204_162603.zip`（SHA-256
  `b263cb9a91c034319b5e4667aa030a60370dcf1944f7446438806bc26a18ef80`）
  对应的任务 `T20261204162437-e5d189` 在
  `01.21.03.120002 防护罩.pdf`、基线 `e.1 / history=8` 后一直停留在“执行中”。
- 诊断包中的 helper 指纹为
  `4a8210c81cd9fc4bddf5cb9d4e74cf054e9c59ddde7372f2b7d438c836b6fc72`，
  与 preview.10–15 一致；`duplicate_policy=append_iteration` 也正确，因此不是
  旧 helper 或策略未启用。
- 原自动确认只在后台直接读取 UI Automation，没有恢复、置顶或前台激活唯一命中
  的重复对象框。现场观察为长时间无响应后才发现弹窗位于后台，代码具备确定性
  缺口；原诊断包又未收集 `%TEMP%\caxa_autoconfirmer.log`，无法补齐最后的
  `visible/is_foreground` 证据。
- 修复保持原严格守卫：仅当窗口属于当前 helper PID、标题正文、目标文件名和
  当前 upload 作用域全部唯一匹配时，才恢复、置顶、尝试激活并记录结果；随后
  才用 UIA 选中“追加新的版次”、勾选“应用到所有”和点击“确定”。
- 脱敏诊断包新增 `logs/caxa_autoconfirmer.log`，可直接区分“窗口未命中”、
  “窗口在后台/不可见”、“单选框未选中”和“确定按钮未点击”。
- 验证：全量单元测试 `335` 项（`21` 项可选环境跳过）、确认守卫定向 `4` 项、
  诊断包定向 `3` 项、Qt6 前端 `19` 项、`compileall` 通过；helper x86 和
  Qt6 EXE 重建通过，启动后取得主窗口 `CAXA 图纸工具 v1.4.0`。
- 新工件：
  - helper 源码 SHA-256
    `4b346ae141143a057b2b2339fc86dcfe8fe2f3d41e23ed11091ee996463c5526`
  - helper EXE SHA-256
    `7e454d02b9006c41b30fc9fe06bbc168023016887fd293fe2aaa64e8295e6028`
  - preview.16 EXE SHA-256
    `ef5883cdca301784be8c1dbe9f59ab09dc6f002d2a00b8ea5f897788d9c6f799`
  - 修复包 SHA-256
    `9a2178788b740776f43497658ba55bf5e4c3a5c227800b3ebb6fcbe55682111f`
- 仍需同事在真实 CAXA 客户端上传 1 个已有图号，核对自动选择、版次递增和新增
  自动确认日志；若仍失败，应直接导出包含该日志的新诊断包。

### 2.16 2026-12-04 单张 CAPP 文档连续产生多个版次

- 现场 journal
  `journal(1).sqlite3`（SHA-256
  `6807dc58a55bd928966092a7654ced00ea52e902b1f2b266853a50bfd6fdd907`）
  的任务 `T20261204113108-4f9861` 最终确认成功，但 journal 只保留最终状态，
  不含中间上传尝试。
- 现场截图显示 `P03.HG.020100A-11P02.pdf` 在 `11:31:31`–`11:31:42`
  产生 `a / a.1 / a.2 / a.3` 四个同大小版次；同批 T03/J03/M03 均正常。
- 当前证据能确认的是：同一 helper 任务在 11 秒内对同一个 `CappDocument`
  发生了多次写入。用户同时明确没有看到追加版次对话框，因此不能把原因写成
  “自动确认重复对象框多次”。
- 高概率候选路径是低层导入回退：`InputFileToPart` 返回空或抛异常后，旧代码
  仍按 `CappDocument → Document → Drawing → CappDocument` 继续写入。第一次
  调用可能已经创建/追加，后续候选类再次导入同名文件；四个候选类与截图四个
  版次吻合，但低层 API 是否会在一次调用内部重复写入仍需现场 trace 区分。
- 修复后低层导入只使用当前图纸类型对应的一个类，并记录
  `low_import_classes / low_attempt_count / low_ok_class / low_empty_class`；
  返回空、异常或回读不明确时停止待核实，不再换类重放。
- “重复框未激活”表现为停在弹窗并等待；本问题没有观察到重复框，表现为同一
  PDF 被连续写入。两者可能共享同名对象导入链路，但目前不能认定有相同的
  弹窗自动确认原因。
- 验证：全量单元测试 `336` 项（`21` 项可选环境跳过）、低层单类导入守卫
  `5` 项、Qt6 前端 `19` 项、`compileall` 通过；helper x86 和 Qt6 EXE
  重建通过，启动后取得主窗口 `CAXA 图纸工具 v1.4.0`。
- 新工件：
  - helper 源码 SHA-256
    `fa7f3cf232773a3d78994b83e104e5eaab2f524a5052be3679c3ab02f1faf821`
  - helper EXE SHA-256
    `abb6cfff98022a11c4fdc27fb45eacee566fe906c285f39194e90e3248cbd853`
  - preview.17 EXE SHA-256
    `1f3568d3342c863e847b27b2f47bd1a9661a769d1ae4adcd5976bc9bcde8a895`
  - 修复包 SHA-256
    `e5c93ea9f6bc3ea98a8671dbb8479e3ede4e318dd4018f27112ce13cebc6593c`
- 仍需现场只传 1 个 P03 工艺文档，核对只增加 1 个版次；随后上传一小批
  T03/J03/M03/P03，确认诊断 trace 中每份文档仅有一次 `helper_upload_start`，
  且内部 `low_attempt_count=1`。若仍有多个版次而 trace 也只有一次
  `InputFileToPart`，则应转向 CAXA 低层 API 单次调用内部重复写入，不再归因于
  helper 换类重试。

### 2.17 2026-12-05 PySide6 Qt6 三项联动（升版并排对照、精确版本与只读证据、上传页右侧设计树）

- **升版前对照 CAXA 当前版**：`QtUpgradeDrawingDialog` 默认保持本地 PDF 单栏预览；展开
  「对照 CAXA 当前版」后左右并排展示来源头（本地待上传 PDF / CAXA 现网当前版），现网侧
  显示图号、文档类型和版次，采用后台只读加载，并在切换目标（`set_target`）或关闭窗口时
  通过单调请求号与目标令牌丢弃迟到回包，避免串图。同时保留扫描件免重命名直传、目标图号/文件名
  锁定以及现有上传与流程配置。
- **上传结果打开对应版本与待核实只读证据**：
  - `upload_ui_logic.apply_upload_result` 补齐 `iterator_no` 透传并在状态失效时一并清理；
  - 已确认成功上传行支持右键「查看本次上传」，跳转查询页并按 `drawing_id + class_id + iterator_no`
    定位并下载精确 `version_object_id`（即使现网已有更新版次也打开本次上传版）；缺版次或
    旧 journal 缺字段时自动降级展示该文档版本历史并明确提示「本次版次未能精确定位」。
  - 待核实行右键及 `PendingRecoveryDialog` 均支持「查看现网证据…」，打开只读 `PendingEvidenceDialog`，
    展示写前版次、写前历史数量、当前只读回读结果和待核实状态；复用账号/服务器校验，只读查看绝不发起上传
    也不自动解除待核实。
- **上传页右侧展开设计树**：新增「显示设计树」按钮与可拖宽/收起右侧面板（`UploadDesignTreePanel`），
  复用 `DesignTreeCache` 与只读查询服务：
  - 选中已有原件同步定位并只展开目标路径（保留用户手动展开的其他分支），本批存在计划借用时
    提供「计划借用到 …」跳转按钮；
  - 无原件且预检确认位置后显示高对比浅/暗色「预计新增」计划节点，随预检和计划变更同步更新；
  - 尚未确定位置显示「待预检定位」，绝不凭图号猜测路径；
  - 右侧设计树右键菜单仅有「添加到上传页」一项且对计划节点不开放，添加后按普通外部对象处理，
    不自动创建归属或借用关系。
- 回归范围：`python -m compileall -q app tests` 通过；`tests/test_qt_linkage_features.py` 新增 8 项
  专项测试全部通过；全量离线单元测试 `355` 项通过（`skipped=2` 为已有非本批环境可选跳过项）；
  4 套外部验收脚本全部通过（独立验收 `19`、纯工艺上传验收 `2`、UI 验收 `49`、边界/C# 验收 `9`）。
  实机 CAXA 客户端仍需完成工作机联调验收清单。

### 2.18 2026-12-05 上传与查图联动复核

- 用户确认「为此图纸升版」只对具体文档行开放。对照按对象 ID 和类型
  回读，能定位具体版次时按该版次下载，下载缓存按文件内容区分。
- 「查看本次上传」核对本批文档和 CAXA 服务，允许同一服务上的查询账号
  与上传账号不同。成功行缺版次时打开已确认文档的历史。
- 上传清单的待核实入口限制在本批的实际操作。独立核实窗口继续用于查看
  已选历史任务。
- 右侧设计树按预检确认的位置挂载计划项，覆盖重复挂载、迟到回包、已有
  Product 和未创建根 Part 的情况。搜索复用现有零件只读查询。
- 365 项离线单元测试和 79 项外部验收全部通过。真实 CAXA 验收以工作机结果为准。

### 2.19 2026-12-05 异常退出残留运行态收敛

- 现场反馈：程序异常终止后，任务和操作可能永久停留在“进行中 / 执行中”，
  数据库无法区分仍在执行与崩溃后遗留的僵尸状态。
- 修复：`TaskJournal` 打开时检查任务锁 PID。持有锁的进程仍存活时不做修改；
  PID 已退出、锁陈旧，或锁已消失且超过 10 秒保护期时，保留操作阶段和
  `detail`，把残留 `OP_RUNNING` 原子转换为 `OP_PENDING`，任务改为
  `待核实 / aborted`，提示回读 CAXA 后再人工确认。
- 该处理不判断上传成功，也不会自动重放远端写；仍进入统一“核实待定结果”流程。
- 定向验证新增：死锁转换、活锁保护、原有孤儿运行态兼容；`test_recovery`
  共 `22` 项通过。

### 2.20 2026-12-07 W30 设计树定位失败

- 现场 Product `W3020000 / W30` 的导航数据同时出现短目录 `W30` 和真实完整
  路径 `W6系列/W30`。旧定位逻辑直接使用 `folder_paths[0]`，生成了
  `folder:w30 -> product:1403` 的孤立缓存分支；该父目录不在设计树根链中，
  因此肉眼存在的 `W3021209` 及其子件无法展开定位。
- 修复：新增 `DesignTreeCache.folder_path_exists()`；定位产品或子件时先选择
  能从 `root` 到达的完整目录。若只收到短目录名，则通过
  `products_in_folder()` 返回的规范 `folder_path` 修正缓存键。
- 产品行缓存命中、网络补链和子件补链共用 `resolve_cached_product_folder()`，
  不再分别使用 `folder_paths[0]`。
- 新增回归覆盖 `["W30", "W6系列/W30"]`，确认只查询并使用
  `W6系列/W30`，短路径不会进入产品缓存。`test_theme_and_linkage` 共 `8` 项通过。

### 2.21 2026-12-07 真实图纸测试：每图循环引用报错与升版框偶发不自动点

- 现场诊断包：`CAXA-诊断包-20261207_170112.zip`，任务 `T20261207165400-54dc41`
  （9 张图纸与关系最终全部经「核实待定结果」自动回读确认成功，并成功发起流程 `16480`）。
- **每张图均弹出 `ValueError: Circular reference detected` 并中断任务（已定位根因）**：
  - `app/caxa/uploader.py` 的 `attach_file()` 把 `r.get("diag")` 的直接引用写入
    `self.last_upload_trace` 后，又将 `list(self.last_upload_trace)` 写回 `r["diag"]["upload_trace"]`，
    形成字典自引用环；随后 `app/upload_core.py` 写成功或失败 journal `detail` 时调用
    `json.dumps(...)` 连续触发 `ValueError: Circular reference detected` 逃出循环，导致已挂接成功的
    图纸未能落库为 `OP_OK`。因既有离线 stub 未返回 `diag`，原有单测未覆盖到该路径。
- **升版重复框“有时自动点、有时不点”的现场日志证据（`logs/caxa_autoconfirmer.log`）**：
  1. `01.21.01.SFD2-17` 虽已有 1 份图纸但 `_find_matching_drawing` 未命中（`matched: false`），
     按安全守卫下发 `allow_dup=False`，`scope_denied` 拦截不点属预期保护（等待 78.4s）；
  2. `01.21.01.SFD2-17-06` 已激活且前台可见（`allow_dup=True`, `visible_after=True`），但
     `SelectOptionAndVerify` 耗时 243ms 回读 `“在现有版本上追加新的版次”选中=False`；
  3. `01.21.01.SFD2-17-01-02` / `-0702` 因导入确认框同步 `BM_CLICK`（`1000ms` 超时阻塞）
     叠加 `250ms` + `200ms` 延迟约 1.1–1.5s，与人工点击发生竞态；而未抢点的 `-0801` / `-10` 均
     正常自动选中并点击确定。
- 当前状态：**已完成 P0/P1 修复、重编译 `caxa_helper.exe` 并完成全量离线验证（待工作机打包实测）**。
  - [`app/caxa/uploader.py`](../../../app/caxa/uploader.py) 已引入祖先栈断环深拷贝 `_detach_trace_value` 切断 `last_upload_trace` 与 `r["diag"]` 的双向引用，并在 `pre_read_done` 补充最多 8 条已有图纸摘要；
  - [`app/upload_core.py`](../../../app/upload_core.py) 已启用带断环容错的 `_safe_json_dumps` 保护所有 journal `detail` 序列化；
  - [`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) 已加固 `SelectOptionAndVerify`（限定 `IsButtonControl`、增补 `WM_LBUTTONDOWN/UP` 回退、严格保留 `BM_GETCHECK == 1` 回读验真），改写 `ClickDialogPrimaryButton` 为异步 `PostMessageW` 消除 1s 同步导入阻塞，并在 `_autoEnabled` 期间缩至 80ms 轮询；
  - 重新编译产物指纹：`caxa_helper.cs` SHA-256 `09eaac6ff4cb3f9c9955d4143330293e18847ed01a4e2024575ce230c9b779b1`，`caxa_helper.exe` SHA-256 `14f9126f5764d6bd0eb4fc3b025bbcf6b416026f868787a1d22443dd5df15da7`；
  - 回归验证：`python -m compileall -q app tests` 通过；定向回归（含新增非空 `diag` 新图/升版端到端与助手确认守卫测试）`100` 项通过；全量离线单元测试 **`371` 项通过（`skipped=2`）**；4 套外部验收脚本 **`79` 项全部通过**（独立 `19`、纯工艺 `2`、UI `49`、边界/C# `9`）。工作机拉取更新并重打 EXE 后需实机复核批量升版弹窗。

### 2.22 2026-12-08 W30 与现场诊断修复合并验证

- 合并内容：本地 `12e024d` 的 W30 完整目录定位修复，与远端
  `a02aa07` 的诊断循环引用/重复对象框确认修复合并为 `9affebc`。
- 使用 `.qt-preview-venv` 的 Python 3.14 环境执行：
  `compileall` 通过；全量离线单测 **`372` 项通过**；4 套外部验收脚本
  **`79` 项全部通过**（独立 `19`、纯工艺 `2`、UI `49`、边界/C# `9`）。
- helper 指纹与远端修复一致：
  `caxa_helper.cs` `09eaac6ff4cb3f9c9955d4143330293e18847ed01a4e2024575ce230c9b779b1`；
  `caxa_helper.exe` `14f9126f5764d6bd0eb4fc3b025bbcf6b416026f868787a1d22443dd5df15da7`。
- 新预览包 `preview.22` 已重建并通过 12 秒启动冒烟：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `e7a81dee4dcbb47bb48acfb603f09d650e705d828459a185a53cded089a139c1`。
- 当前状态：合并、离线验证和预览包完成；仍需工作机重点复测多张旧图批量升版、
  新图上传，以及 W30 设计树反向定位。

### 2.23 2026-12-08 上传页设计树性能与预检缓存利用

- 原因确认：
  - 上传页设计树首次使用时没有像查询页一样预连接 helper；
  - 预检信息此前只用于已有/预计新增判断和挂接位置展示，没有把已确认的目录、
    Product、整机 Part 写入设计树缓存；
  - 预检完成回调重复调用两次 `refresh_tree()`，会重复触发计划覆盖层和定位；
  - 选中上传行会触发自动定位，目标不在缓存时仍可能重新执行
    `navigate → products_in_folder → product_root_parts → part_children`。
- 修复：显示设计树时后台预连接 helper；新增
  `DesignTreeCache.merge_precheck_machine_nodes()` 增量合并预检确认节点，保留
  同级节点并以 `partial` 状态继续懒加载；预检完成只刷新一次计划树。
- 回归：新增预检节点增量合并、helper 预热和预检回调单次刷新测试。
  `compileall` 通过；全量离线单测 **`375` 项通过**；4 套外部验收
  **`79` 项全部通过**。
- 新预览包 `preview.23` 已重建并通过 12 秒启动冒烟：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `a0b98299f83735f579248a9febbf993e2f533bf722bff472c6fead806874597e`。
- 仍需现场用同一批数据对比首次展开、连续选择不同上传行和目录重新展开的响应
  时间；普通已有零件缺少完整父级链时仍会回退远端查询，这是当前保留的行为。

### 2.24 2026-12-08 上传页右键本地设计树定位

- 用户确认上传清单右键定位应直接作用于上传页右侧设计树，并删除菜单中的
  “查看现网图纸”半句。
- 菜单文案改为「在设计树里定位」；执行时若设计树收起则自动展开，然后
  使用当前上传计划、关系和预检信息定位现网原件或预计新增节点，不再切换到
  「图纸查询」页。
- 新增菜单触发与右侧设计树自动展开回归；`compileall` 通过；全量离线单测
  **`376` 项通过**；外部验收 **`79` 项全部通过**。
- preview.24 已重建并通过 12 秒启动冒烟：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `6b59a77f21425b55f7ac5c5c88f4c2a4bf5063f67dc0876b84bc56516ef07bec`。

### 2.25 2026-12-08 定位菜单文案精简

- 用户确认删除“这个”，右键文案最终为「在设计树里定位」。
- Qt 联动与主题联动定向测试共 `22` 项通过；`compileall` 和 12 秒启动冒烟通过。
- preview.25：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `077453f3b5c01e40a6b7302fc5ded836c384a9bca14307e756c49d9460078c6d`。

### 2.26 2026-12-08 无缓存设计树定位失败与性能

- 现场：查询 `05.05.10.0001` 已找到 Part `22565` 和真实归属上级
  `05.05.10 模具`，但定位设计树报“未找到图号 05 的原件”。
- 根因：
  - `query_part_navigation` 用 EAP `IdentityNo OP_Contain` 取前 500 条后筛精确图号；
    短图号 `05` 很容易被大量包含结果截断。
  - 定位父链对每一级祖先再次执行完整 `query_part_navigation`，且没有在产品根
    Part 处停止，导致不必要的 EAP 往返和错误。
- 修复：
  - 精确零件选择优先调用固定只读 `search_parts_sql`，EAP 仅作回退。
  - 新增固定只读 `part_parents_sql`，按 Part ID 从
    `T_PartPartLink + T_Part` 返回父级和借用标志。
  - `build_owner_chain_to_roots()` 在 Product 根 Part 立即停止，再由
    `part_children_sql` 向下展开；查询页和上传页设计树共用。
- 验证：`compileall` 通过；全量离线单测 **`378` 项通过**；外部验收
  **`79` 项全部通过**；helper x86 编译通过。当前本机配置登录返回 false，
  未完成现场只读 SQL 探针。
- helper 指纹：
  `caxa_helper.cs` `f60f624515ff1f5b6189c5b5c17a114a6e2f3c60aa923383e87e8b81cc225b4f`；
  `caxa_helper.exe` `5caa9ae1a78bd288da0579c95b7fe055e4d4e63ec7628a2fe9d3c9bf09580663`。
- preview.26 已通过 12 秒启动冒烟：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `8959da8075d9397990d5f4bcaf493136ccd8fdc1389ac07aaf69f576a311b7bd`。
- 现场仍需用 `05.05.10.0001` 和另一个未缓存账号复测，并记录定位耗时。

### 2.27 2026-12-08 D:\caxahelper 凭据只读实测

- 使用 `D:\caxahelper\config.json` 只读登录，未记录或回显密码。
- 目标 `05.05.10.000101`（Part `22565`）链路验证：
  `05 (10000) → 05.05 (10426) → 05.05.10 (10427) → 05.05.10.000101 (22565)`。
- 新增 `product_root_parts_sql` 固定只读联表后，现场耗时：
  - 精确搜索约 `56.8ms`
  - Product 根零件 SQL 约 `8.5ms`
  - 父链 SQL 约 `5.3ms`
  - 子项 SQL 约 `8.1ms`
  - 优化路径合计约 `78.7ms`
- 同一会话 `query_part_navigation` 约 `312.2ms`；若仍用 EAP
  `product_root_parts`，合计约 `1331.6ms`。
- 验证：全量离线单测 **`379` 项通过**；外部验收 **`79` 项全部通过**；
  helper x86 编译和 12 秒启动冒烟通过。
- helper 指纹：
  `caxa_helper.cs` `bfed3a24a128257b66c5fc6a68ce73a4cd23b5ae31c0d0c43393f1a615767327`；
  `caxa_helper.exe` `0b2290361577f09daf104d5830d015f74d8ff41ace94948ce6f3817206d5269e`。
- preview.27：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `7c664c4d510910837ba47e10fc9d32f4ef1ed5bb58edfd56caa77cd9f207844a`。

### 2.28 2026-12-08 诊断包索引越界复现与修复

- 诊断包：
  `CAXA-诊断包-20261208_152107.zip`，SHA-256
  `1b2244c544f84ff4595d9d85ff8aef811ed5ca6f11214e2645d37582f8e1bef8`。
- 失败任务 `T20261208152046-b61fbf` 没有 upload/relation/workflow operation
  记录，确认失败发生在写 CAXA 之前，诊断包中无待核实写入。
- 使用诊断中的两项 `03.HT.HGB-80300SFD`、`03.HEW.008030-21S01`
  和 `D:\caxahelper` 凭据做只读复现，错误精确来自：
  `find_products_by_name("HEW50-30 氦气压缩机") → query_product →
  _svc.QueryProduct() → ArgumentOutOfRangeException(index)`。
- 修复：`query_product` 改为固定只读 SQL 查询 `T_Product.[name]`；Python
  仍按完整名称精确过滤并按实际 ProductFolder 消歧。
- 修复后只读复测：`03.HT.HGB-80300SFD` 命中既有 Part `43771`；
  `03.HEW.008030-21S01` 命中手动上传后的既有 Part `44774`，未执行任何重传。
- 全量离线单测 **`380` 项通过**；回归测试固定检查 `CmdQueryProduct`
  使用 `T_Product` 且不再调用 `_svc.QueryProduct`。
- preview.28 已通过 12 秒启动冒烟：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `77eec9340082e9f6bd9f62cc36a1035d95d80b30209a49b26bcf283f2b08b066`；
  helper `4b6ffb1d58b66a68c05ab4dd40e62a858f9334e8e068b84e315aeb6fd16390c1`。
### 2.29 2026-12-08 同图重复上传多版次彻底定性与导入确认单次锁加固

- 现场诊断包：`CAXA-诊断包-20261208_152311.zip`（李秋雨 `E:\workbuddy docs`，客户端仍为 `f772707` 旧 `helper.exe` SHA-256 `14ecdddb...`），任务 `T20261208152138-7d0887`（`03.HT.HGB03-06150 氮气增压机.pdf`，实测回读版次 `a.2`，随后因旧版 P0 `Circular reference detected` 进入待核实）。
- **根因完全闭合（横跨 12-04 李秋雨 / 12-07 闫戎 / 12-08 李秋雨三份现场证据）**：
  - 旧版 [`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) `ClickDialogPrimaryButton` 对「导入文件确认对话框」连续尝试 1000ms 同步 `SendMessageTimeoutPtr(BM_CLICK)` → `IDOK` 1000ms 同步 `SendMessageTimeoutPtr(BM_CLICK)` → `PostMessageW(WM_COMMAND, 1)`。一旦 CAXA 在 `OnOK` 内同步导入超过 1 秒或弹出模态重复框阻塞主窗体消息泵，超时后仍会继续向下穿透重入触发 2–3 次确认；
  - `logs/caxa_autoconfirmer.log` 直接抓到**双嵌套「对象已经存在提示框」同屏实证**：
    - `2026-12-08 15:21:46.123`：`hwnd=1772232`（可用）与 `hwnd=855316, vis=True, en=False`（被压在底层的第二个弹窗）并存，`15:23:01.320` 内层关闭后底层 `hwnd=855316` 浮现，`allow_dup=False` 仍产生 `a.2`；
    - 与 2026-12-07 闫戎包 `01.21.01.SFD2-17`（`hwnd=22092800` + `hwnd=1516798, en=False`，在 `allow_dup=False` 下产生 `a.3`）及 2026-12-04 李秋雨 `P03.HG.020100A-11P02`（`a/a.1/a.2/a.3`）现象高度一致。
- **本轮加固与重构产物**：
  - 在 `a02aa07` 已改为非阻塞 `PostMessageW` 的基础上，于 [`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) `StartDialogAutoConfirmer()` 为「导入文件确认对话框」补齐 `importClickedSeq != uploadSequence` 单次点击锁与 `IsWindowEnabled(dlg)` 状态守卫，并在日志记录 `hwnd / pid / seq`。
  - 在 [`tests/test_helper_confirmation_guards.py`](../../../tests/test_helper_confirmation_guards.py) 补充 `importClickedSeq` 与 `IsWindowEnabled(dlg)` 静态守卫断言。
  - 远端提交原指纹：`caxa_helper.cs` `78fbc88a420bedac06193dc3d5d55fbae3295ce700002bcfbc33ec9529923c34`，`caxa_helper.exe` `8b6abb0b90334ad43dce801588d469ddadd939a8fed844c6f14451c41434019e`。
- **离线验证结果**：
  - `python -m compileall -q app tests`：通过；
  - `test_helper_confirmation_guards`（`8` 项）+ `test_uploader_rules`（`58` 项）：`66` 项全部通过；
  - 边界/C# 源码验收 `boundary_acceptance.py`：`9` 项全部通过；
  - 全量离线单元测试 `python -m unittest discover -s tests -p "test_*.py" -q`：**`371` 项通过（`skipped=2`）**。
  - 待现场验证：工作机拉取最新分支（含本地设计树性能优化如需一并发布请先推送合流）并重打包 EXE 分发给李秋雨等同事，实测旧图纸升版只追加 1 个版次、不再叠出多余版次或触发循环引用报错。

### 2.30 2026-12-09 合并远端导入框单次点击锁

- 远端 `22a2c30` 已拣选为本地 `fad886d`，保留远端静态守卫回归并叠加本地
  设计树 SQL 定位、Product 名称 SQL 查询和「在设计树里定位」。
- 合并后重新编译：
  `caxa_helper.cs` `809a8e7f19c144dfd1f375edbe53ba1ad809b43fb19d054b428fbccb1a414b94`；
  `caxa_helper.exe` `d4a279dbba4a40f15db047e85c9668517bb282c0567a27731c3078b298616a9a`。
- 验证：`compileall` 通过；全量离线单测 **`380` 项通过**；4 套外部验收
  **`79` 项全部通过**；helper x86 编译通过。
- preview.29：
  `CAXA-Drawing-Uploader-Qt6-Preview.exe`
  `9f291092fb0f9dbb07a519404eff747db4c17b4af8d79a4798745f6daf7e44d2`；
  12 秒启动冒烟通过。

### 2.31 2026-12-09 `.pdf` 前空格导致重复 Drawing

- 现场两行名称放大核对后差异为中文括号和历史空格：旧名
  `钣金（二潜水瓶防爆箱） .pdf`，本次目标
  `钣金 (二潜水瓶防爆箱).pdf`，包含全/半角括号及空白差异。
- 12 月 7 日 journal `T20261207165400-54dc41` 的 target filename 为
  `01.21.01.SFD2-17 钣金 (二潜水瓶防爆箱).pdf`，`append_iteration=false`，
  结果 `remote_id=36203 iterator=a.3`。
- 12 月 9 日复测又在同一 Part `44305` 下出现 Drawing `36221 / a.1`，说明
  修复前仍会新建文档。
- helper 复核发现 `summary drawing.DrawNo` 对这两个文档返回空，但实例属性
  `drawno` 有值；现已增加 `DrawingDrawNo()` 回退，只读查询可返回
  `01.21.01.SFD2-17`。
- 修正：`_find_matching_drawing()` 优先使用文件代号，代号为空时从规范文件名
  前缀解析；名称比较使用 Unicode NFKC 并忽略空白，使中文/英文括号和空格差异
  匹配，中文名或其他实质字符差异仍保持不匹配。

### 2.32 2026-12-09 单图升版误走新图导入

- 任务 `T20261209094140-78d193` 的日志显示“为此图纸升版”先显示
  “导入文件确认对话框”，自动确认后 helper 返回新 Drawing `36221 / a.1`，
  并继续启动流程 `16488`；这不是原地追加版本。
- 该次上传的 `pre_read_done` 中已有 Drawing `35759` 的 `draw_no` 为空，
  `pre_read_match=false`；名称同时存在中文/英文括号及空白差异，于是被当作
  新文档。
- 修复后 helper 通过 `DrawingDrawNo()` 从 `drawno` 回退读取文件代号，两个
  Drawing 均能返回 `01.21.01.SFD2-17`；单图升版应先命中已有 Drawing，再走
  CAXA 重复对象对话框追加版次。
- 本次日志证明“导入文件确认框”是 CAXA 导入路径的前置对话框，不能仅凭它
  判断已经变成新图纸；真正判定应以前置 `draw_no/name` 匹配结果为准。
- 时间线更正：`09:41` 的任务 `T20261209094140-78d193` 是上一轮错误导入，
  生成了 `36221/a.1` 和流程 `16488`。之后用户取消的升版测试为
  `T20261209094456-b3c51a`（09:44）和 `T20261209095922-e7dc0d`（09:59）；
  两次都看到 2 个 Drawing、`attached=false`，Drawing 数量保持 2，没有新增
  对象。09:59 任务仍为待核实，应在 UI 确认未写入，禁止重传。
- 修正后 helper 指纹：`caxa_helper.cs`
  `7a97173f522c26dbf75a1f93215ee12db1e3070254ea9ccf9317b91afaab0664`；
  `caxa_helper.exe`
  `f9621bb6292dcfa07a4b26dc035597b9b83a02bef5e9e94d82427e112ee03b35`。
- preview.30 重新编译 helper 后 EXE 指纹为
  `b70f24de0d7974fef109be57516211f381a018f4c0b29c17a92f98fc81634830`；
  源码指纹不变。

### 2.33 2026-12-09 文件代号回退私有离线夹具

- 私有开发仓库新增合成快照 `fixtures/caxa/2026-12-09/`，公开仓库不包含结构
  快照。
  私有仓库提交为 `b5acb4fafa5c025e2755050c209ccd90f137b3a3`。
  快照中 Part `44305` 下有 Drawing `35759`、`36221`；两条文档的汇总
  `draw_no` 故意为空，`drawno` 均为 `01.21.01.SFD2-17`。
- `35759` 保留中文全角括号和 `.pdf` 前空格；`36221` 使用英文半角括号。
  `FixtureBridge` 按 `draw_no → drawno → DrawNo` 顺序回填文件代号，确保
  `CaxaUploader._find_matching_drawing()` 优先命中旧 Drawing `35759`。
- `task-timeline.json` 固化：`T20261209094140-78d193` 是上一轮错误导入，
  生成 `36221/a.1` 和流程 `16488`；`T20261209094456-b3c51a` 已确认未写入；
  `T20261209095922-e7dc0d` 仍待核实。两个取消任务均不得重传。
- 私有仓库 `fixtures/verify_snapshot.py` 校验通过：77 个 ProductFolder、
  141 个 Product、977 个 Part。
- 公开测试 `test_private_draw_no_fallback_fixture_contract` 在临时目录构造同形
  快照，验证夹具桥回填、上传匹配、Drawing 数量不变和取消任务禁止重试。
  `test_fixture_bridge` 2 项、`test_uploader_rules` 63 项定向通过；全量离线
  单测 `385` 项通过。
- preview.30 已重建并通过 12 秒启动冒烟，EXE SHA-256
  `be6b0f2e50052f2d1bbd8ee0242010e1a5860e0f98d683a077ed7e6317914d73`。

### 2.34 2026-12-09 单图升版把 `.PDF` 带入所属整机推导

- 现场“为此图纸升版”弹出参数校验错误：
  期望 `03.HEW.008030-21S01.PDF`，当前 `03.HEW.008030-21S01`。括号仅是
  “当前值”说明，两个值实际相差末尾 `.PDF`。
- 单图升版在 Drawing `draw_no` 为空时回退使用 `name/file_name`。原
  `normalize_code()` 只做大写和标点归一化，没有剥离文件名后缀，导致
  `Z03.HEW.008030-21S01.PDF` 仍被识别为工艺文档图号，进而把 `Z03.* → 03.*`
  推导成 `03.HEW.008030-21S01.PDF`。
- 修复：图号归一化统一剥离末尾 `.PDF`；文件展示名仍保留扩展名。新增规则
  回归和真实 `QtUpgradeDrawingDialog` 回归，确认代码变成
  `Z03.HEW.008030-21S01`、所属整机为 `03.HEW.008030-21S01`，校验无错误。
- 验证：全量离线单测 `387` 项通过；4 套外部验收 `79` 项全部通过。
- preview.31 已重建并通过 12 秒启动冒烟，EXE SHA-256
  `55b3cb4cafe183054bd716c8e9e660c1bf4af310d9d38f61747aec3564e2b98e`；
  分发 ZIP SHA-256
  `d213f27d9ae089e2a224554f7d2461984b906cd799875cd443678e2baec8c1eb`。

### 2.35 2026-12-09 设计树标记全部计划文档变更

- 原设计树只显示预检确认的 `预计新增` Part，已有图纸升版、已有宿主下新增
  图纸、工艺文档新增/升版没有节点，无法看出完整影响范围。
- 预检新增 `document_states`：对每个受影响宿主 Part 只读取一次
  `part_drawings`，复用与上传相同的文件代号和名称匹配规则，记录宿主是否已有
  文档及同图号文档的 object/class/iterator。
- 设计树覆盖层扩展为全部计划文档变更，名称前缀和类型列使用
  `【新增】`、`【图纸新增】`、`【图纸升版】`、`【工艺文档新增】`、
  `【工艺文档升版】`。
- 已有 Drawing/CappDocument 变更作为合成文档节点挂到真实归属 Part；新增 Part
  仍显示为一个 `【新增】` Part 节点。借用分支不重复挂计划变更，点击上传清单
  行会选中对应变更节点。
- 新增文档状态、五类变更分类、真实 Part 下挂载和标签回归。
- 验证：全量离线单测 `390` 项通过；4 套外部验收 `79` 项全部通过。
- preview.32 已重建并通过 12 秒启动冒烟，EXE SHA-256
  `2c3ebf4d453f599a33445f3b8835aa78469b33931cb82324f944086627fcd8fe`；
  分发 ZIP SHA-256
  `53a7422073af11155de216216eda61ae7b9a94f76e1a08252ae8bfefea2bece2`。
- GitHub prerelease
  `v1.4.0-qt6-preview.32` 已发布到目标提交 `5128923`，上传 EXE、ZIP 和
  `SHA256SUMS.txt`；GitHub 回读 digest 与本地 SHA-256 一致。该 tag 为预览
  prerelease，不是正式 `v1.4.0` Release。

### 2.36 2026-12-09 修复上传页设计树远端定位未缓存零件 `UnboundLocalError`

- **问题根因**：拉取远端 `09e6b7b` 后代码审阅发现，[`app/qt_ui/upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py)
  `UploadDesignTreePanel._locate_and_select()` 的后台线程 `_worker()` 在循环 `for prod in product_contexts:` 中先读取 `chain[0][0]` 检查根零件缓存，而后才通过 `query_logic.build_owner_chain_to_roots(...)` 给 `chain` 赋值；当上传页定位缓存中尚未收录的普通零件或图纸变更时，会直接触发 `UnboundLocalError`。
- **修复内容**：
  - 改为先调 `_product_root_parts(pid)` 并写入 `cache.replace_product_roots([prod_node], roots)`，再由 `root_ids` 调用 `build_owner_chain_to_roots(...)` 计算 `chain`，校验 `chain[0][0] in root_ids` 及根零件缓存节点存在后逐级加载子项。
  - 在 [`tests/test_upload_design_tree_regressions.py`](../../../tests/test_upload_design_tree_regressions.py) 新增 `test_cold_part_locate_loads_remote_chain_without_unbound_local_error`，在空零件缓存下完整跑通 `navigate → products_in_folder → product_root_parts_sql → part_parents_sql → part_children_sql` 远端定位并验证真实归属 Part 下挂载变更节点。
- **验证结果**：
  - `python -m compileall -q app tests`：通过；
  - 定向回归（`test_upload_design_tree_regressions` `10` 项 + `test_qt_linkage_features` + `test_theme_and_linkage` + `test_query_feature`）：沙箱 `58/59` 通过（仅 `test_file_clipboard_contains_real_file_drop` 受沙箱剪贴板权限限制）；
  - 宿主机全量离线单元测试 `python -m unittest discover -s tests -p "test_*.py" -q`：**`391` 项通过（`skipped=2`）**。

### 2.37 2026-12-10 文档与当前实现一致性校准

- PDF 预览已从早期“仅第一页”升级为逐页渲染：Tk 使用 Canvas +
  `PhotoImage`，Qt 使用 `QGraphicsView/QPixmap`；两边均支持前后翻页、
  `PgUp/PgDn`、左右旋转 90°、适应窗口、100%/加减缩放、`Ctrl+滚轮` 和拖拽。
- 文档已同步当前模块地图、上传页右侧设计树、`document_states` 变更分类、
  脱敏诊断包、图号清单批量导出、ZIP/CSV 导出和设计树排序。
- GitHub 发布状态已按 API 核实：`v1.4.0` 和
  `v1.4.0-qt6-preview.32` 均为 prerelease，正式最新仍为 `v1.3.3`。
- 预览分支可创建测试 prerelease；实际分发继续 onefile，onedir 仅用于本地测试。
- 当前全量离线单元测试 `394` 项通过，`compileall` 通过。

### 2.38 2026-12-10 无缓存 Part 点击性能诊断（重构前）

- 当前查询页点击设计树 Part 后串行执行
  `query_part_navigation → query_part_documents`，全部返回后才显示属性。
- 只读现场实测（登录完成后）：
  - 简单 Part 合计约 `243–577ms`；
  - `04.22.HX18E20H-01` 首次导航约 `654ms`，父链约 `547ms`；
  - `03.HX21.E20H-03L` 文档读取约 `325ms`，5 份文件补大小约 `979ms`；
  - 冷会话额外登录约 `1.9s`；
  - 同图号 SQL 搜索约 `30–60ms`。
- 主要冗余为设计树已有 `part_id` 仍重新做图号候选搜索、Product 上下文、父链和
  子项聚合；随后文档命令再次刷新 Part。后台文件下载与导航共用查询锁，连续点击
  时会产生额外排队。
- 统一 `PartContext/design_path` 重构方案已写入
  [`IMPLEMENTATION.md`](../../IMPLEMENTATION.md) §15；本轮未修改运行代码，待重构后
  用 §4.4 U0–U20 做性能和一致性验收。

### 2.39 2026-12-10 外部全面评审复核与重构基线

- 对基于 `e91a136` 的外部评审逐项对照实际代码；按 ID 重复完整导航、
  ProductFolder 规则不一致、父链失败语义折叠、多 `node_id` 选择规则分散、
  后台缓存写入绕过请求编号、`abort()` 为会话级取消、`part_info` 过重等结论
  均已从源码确认。
- 采纳 `PartContextResolver + DesignTreeLocator`、按 section 加载、
  owner/borrow 路径意图、canonical ProductFolder、来源/完整性证据和固定只读
  helper 边界；同时增加 `DesignTreeLoader`、cache `write_seq` 和 QueryService
  优先级闸门，覆盖原评审中仍需补强的分页与后台任务路径。
- 不采纳原评审的渐进兼容落地方式。Qt6 预览分支直接切换到最终接口和两页调用点，
  合入前删除旧 `navigate/parent/root/children` 定位编排，不保留过渡开关。
- 进一步复核后明确：`DesignTreeCache` 和 `CaxaQueryService` 不是公共架构边界，
  分别退到 `DesignTreeStore` 与 `PartReadPort` 适配器之后；实现可按需改造或重建
  派生缓存。`DesignPath` 归 Locator 输出，不属于 Resolver 的 section。
- 保留“分阶段实现”，其含义是按依赖拆分提交和测试，不是保留旧接口、双路径或
  分批交付半成品。
- 宿主环境复核：`python -m unittest discover -s tests -p "test_*.py" -q`
  共 **391 项通过**；`python -m compileall -q app tests` 通过。
- 本轮仅更新重构方案和验收文档，未修改 Python/C# 运行代码，也未连接真实 CAXA。

### 2.40 2026-12-10 查询偶发“行为传播执行被终止”诊断与恢复

- 现场诊断包 `CAXA-诊断包-20261210_155836.zip` 中，查询 `400410` 后选择
  `01.74.02.40041000-Z2`；搜索候选已返回，失败发生在其后的选中文档加载链路。
- 现场部署 helper SHA-256 为 `860471…`（对应 preview.29）。使用同一 helper、
  同一 CAXA 服务和同一目标对象连续执行 `navigate + documents` 3 次均成功；
  再用两个独立 helper 会话并发执行各 8 次也全部成功，因此不是该图号、权限或
  关系数据导致的确定性失败，而是 CAXA EAP 会话偶发终止只读操作。
- 统一重构会删除选图后的重型 `query_part_navigation`，可明显缩小触发面，但
  文档读取仍需要 EAP，不能仅凭重构保证不再发生，因此先做兼容修复。
- [`app/caxa/bridge.py`](../../../app/caxa/bridge.py) 对只读 allowlist 增加窄范围恢复：
  仅当 helper 返回精确的 `行为传播执行被终止` 时，丢弃当前 helper 会话、重新登录
  并重试一次；写命令、未知命令、超时和普通业务错误仍保持原有单次语义。
- [`app/qt_ui/query_page.py`](../../../app/qt_ui/query_page.py) 的错误状态和弹窗现在附带
  helper stage/detail，后续诊断包可直接区分搜索、导航、文档或下载阶段。
- [`tests/test_bridge_protocol.py`](../../../tests/test_bridge_protocol.py) 新增瞬态只读
  错误重试、写命令不重试和永久业务错误不重试 3 项回归。
- 验证：`compileall` 通过；全量离线单元测试 **394 项通过**。
- 已重建 onefile 预览包
  `outputs/release-v1.4.0-qt6-preview.33/CAXA-Drawing-Uploader-Qt6-Preview.exe`，
  SHA-256 `2a4bc352ee50aba6f6fc07d558463a5c2f6ed5b9ac963f17a595f8e22de36d65`；
  12 秒启动冒烟通过。

### 2.41 2026-12-10 PartContext 最终施工规范二次复核

- 已通读整合版施工规范和第十五节二次深入评审。两份文档确认继续采用“目标架构
  一次定稿、旧路径整体退场、按依赖分阶段实现和验收”，不恢复兼容双轨。
- 已把二次评审的关键修订并入主方案：类型化 `ReadResult`、`reference` 三态、
  稳定 relation node ID、node write seq 与 children generation 分离、
  staging/finalize、freshness 与 complete 分离、三层取消语义、section 级
  single-flight waiter 隔离、调度 aging、stale-while-revalidate、上传锚点复核。
- 对“现有包装函数会把 `ok=false` 变成空列表”的表述做了边界校准：
  `CaxaBridge.call()` 当前会对 `ok=false` 抛错，真实调用不会直接得到空集合；
  仍必须在新 `PartReadPort` 边界显式保留状态，尤其处理 `ok=true + errors` 的
  部分成功，不能把正确性依赖于某个调用者恰好经过 bridge 异常分支。
- 本轮继续只更新文档；当前运行代码仍是修复瞬态只读错误后的 `preview.33`，
  PartContext/DesignTree 直接重构尚未开始。

### 2.42 2026-12-10 PartContext 评审归档与核心约束升级

- 新增 [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md)，将“本次重构最高原则”提升为
  仓库级核心约束，明确“实现目标架构优先，旧方案不构成约束”。
- 明确生效窗口：仅在 `feat/qt6-frontend` 尚未正式发版、尚未合并到 `main`/稳定
  分支时有效；合并、正式发布或进入稳定维护阶段后立即终止，不得继续据此整体
  重写公共 API、helper 协议、缓存 schema 或调用链。
- 四份评审文档已归档到 `docs/archive/review/` 并逐项核对内容。Markdown 统一
  为仓库 LF 规范；其中“一次性迁移建议”源文件为 CRLF，归档后只做换行规范化：
  - `2026-12-10_PartContext_全面评审.md`
    `E750FF30B0F10D8AEAB348753B157C07E7C1A9898269531ADA0AC233B6572EE1`
  - `2026-12-10_PartContext_一次性迁移建议.md`
    `2698D3217633FBE3A4C7D8A61A9BA3E2385580424A20FDE42BB7D0BCB872E30D`
  - `2026-12-10_PartContext_施工规范_整合最新版.md`
    `CEDF6ACF1571039FFD3A6283C62F0EDCEBE7559746B108E633859D66F99B5CB3`
  - `2026-12-10_PartContext_施工补充规范_二次深入评审.md`
    `8BBBE310336F753F3C0908BAEA6949C8A051862E68216A7F8B617DF39AEF3A3F`
- `AGENTS.md`、根 README、文档索引、实施文档和 HANDOFF 已同步核心约束入口与
  终止条件。本轮仅修改文档，不改变运行代码。

### 2.43 2026-12-10 PartContext 施工约束补充与基线文档校准

- 按用户确认的 5 项施工决策，同步校准 [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md)、
  [`IMPLEMENTATION.md`](../../IMPLEMENTATION.md)、
  [`BUSINESS_REQUIREMENTS.md`](../../BUSINESS_REQUIREMENTS.md)、
  [`CAXA_INTERNALS.md`](../../CAXA_INTERNALS.md) 与
  [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md)：
  1. **Tk 兼容与分支隔离**：`app/query_view.py` 依赖的公共查询方法保留同名且
     相同业务语义，内部实现允许重写并委托到新公共架构；重构不触及 `main` 分支；
  2. **离线夹具同步重写**：`FixtureBridge` 专为无 CAXA 机器开发验证准备，随新
     `PartReadPort` / helper 协议一并重写，并补充 `U21` 验收项；
  3. **写链路强一致读边界**：`CaxaUploader`、`upload_core.py` 与
     `recovery_verifier.py` 的写前查重、写后 `refresh=True` 回读及借用端点核验
     保持权威 EAP 读取，严禁经过设计树缓存或 `WITH (NOLOCK)` 只读 SQL；
  4. **瞬态重建与 `session_generation` 联动**：记录 `dc4d8af` 现场观察（原 helper
     会话一旦出现 `行为传播执行被终止` 会持续失败，关闭重启 helper 进程即恢复），
     要求重构后 `CaxaBridge` 重启 helper 时同步递增 `session_generation`（新增
     `U22` 验收项），`part_basic_by_id` 纳入 `READ_COMMANDS`；
  5. **校准基线冲突与笔误**：修正 `IMPLEMENTATION.md` §15.12 末尾与 §15.8 冲突的
     SQLite schema 禁止表述（明确仅禁止重写 `journal.py` 日志表），并将只读
     SQL 范围、重复版次已定性结论及查询页受控写入口从过时文档文案中对齐，保持
     主分支逻辑不受影响。
- 本轮仅更新文档，不修改实现代码、不构建预览 EXE、未触及 `main` 分支。

### 2.44 2026-12-10 PartContext + DesignPath + DesignTreeStore 统一查询架构重构与离线全量验证

- 按 [`IMPLEMENTATION.md`](../../IMPLEMENTATION.md) §15 与 [`CORE_CONSTRAINTS.md`](../../CORE_CONSTRAINTS.md) 完成统一查询/设计树架构重构（分支 `feat/qt6-frontend`，未触及 `main` `0a26bd2`，暂未构建新预览 EXE）：
  - **新增公共架构与契约模块**：[`app/part_context.py`](../../../app/part_context.py)（三态 `ReferenceState`、DTO、`CancellationToken`、`PartReadPort`、单飞/爬升定位产品的 `PartContextResolver`）、[`app/design_tree_loader.py`](../../../app/design_tree_loader.py)、[`app/design_tree_locator.py`](../../../app/design_tree_locator.py) 与 [`app/qt_ui/design_tree_presenter.py`](../../../app/qt_ui/design_tree_presenter.py)。
  - **SQLite 设计树 Schema `v3` 与缓存安全**：[`app/design_tree.py`](../../../app/design_tree.py) 升级到 Schema `v3`（含 `part_edge_node_id` / `product_root_node_id` 稳定边节点 ID、`node_write_seq`、分层 `children_staging` 换代提交及 `canonical_account_key` 账号规范化）。
  - **C# Helper 与桥接/服务适配**：[`app/caxa/caxa_helper/caxa_helper.cs`](../../../app/caxa/caxa_helper/caxa_helper.cs) 重编生成 [`app/caxa/caxa_helper/caxa_helper.exe`](../../../app/caxa/caxa_helper/caxa_helper.exe) 并更新 `build/caxa_helper.json`（源码 SHA-256：`cc059e4f57bb38a3648ce460681317ce9fb4a6225d65686fe6639ca92cb188a6`；EXE SHA-256：`3b7ece075118dc65481b8d43009b7930991c892da2dee15bb6611e9138b97eb4`）；[`app/caxa/bridge.py`](../../../app/caxa/bridge.py) 同步维护 `session_generation`；[`app/caxa/fixture_bridge.py`](../../../app/caxa/fixture_bridge.py)、[`app/query_logic.py`](../../../app/query_logic.py) 与 [`app/query_service.py`](../../../app/query_service.py) 实现 `PartReadPort` 并保持 Tk 查询页公共调用签名与语义不变。
  - **Qt6 UI 与路由解耦**：[`app/qt_ui/query_page.py`](../../../app/qt_ui/query_page.py)、[`app/qt_ui/upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py)、[`app/qt_ui/upload_page.py`](../../../app/qt_ui/upload_page.py) 与 [`app/qt_main.py`](../../../app/qt_main.py) 统一收口到公共解析与定位链，选区去抖合并后经信号路由单图升版与写后缓存刷新；`CaxaUploader` / `upload_core.py` / `recovery_verifier.py` 写链路仍保持强制只读 EAP 直读隔离。
- **全量离线验证（最终代码改动后实测）**：
  - `python -m compileall -q app`：通过（exit 0）。
  - `python -m unittest discover -s tests -q`：**`417` 项通过**（`skipped=2`，在可访问 `LOCALAPPDATA` 与 Windows 剪贴板的环境执行；含 `tests/test_helper_part_read_contracts.py`、`tests/test_part_context_refactor.py`、`tests/test_design_tree.py`、`tests/test_theme_and_linkage.py` 9 项、`tests/test_qt_frontend.py` 19 项、`tests/test_qt_linkage_features.py` 16 项、`tests/test_upload_design_tree_regressions.py` 15 项等全套单测）。
  - 外部验收脚本（通过 `tests/run_external_acceptance.py`）：
    - `tests/acceptance/independent_acceptance.py`：**`19` 项通过**；
    - `tests/acceptance/boundary_acceptance.py`：**`9` 项通过**；
    - `tests/acceptance/ui_acceptance.py`：**`49` 项通过**；
    - `tests/acceptance/process_only_ui_acceptance.py`：**`2` 项通过**。
  - Qt6 离屏启动冒烟（`QT_QPA_PLATFORM=offscreen`）：`MainWindow` 成功实例化并加载 `['上传', '图纸查询']` 双页签后正常关闭（`SMOKE_OK`）。
- **`BUILD_AND_TEST.md` §4.4 `U0–U22` 状态**：
  - 上述离线与夹具/Qt/C# helper 编译契约覆盖 `U0–U22` 的核心离线场景（单飞取消、严格三态 `reference`、稳定 `link_id` 分页、generation 并发隔离、`AMBIGUOUS` 保护、Tk 兼容与 `FixtureBridge` 离线对齐、`session_generation` 重建等）；真实 CAXA 客户端 SQL/EAP 与 `"行为传播执行被终止"` 现场复现仍待工作机实测。

### 2.45 2026-12-10 GPT 交叉审核闭环收口（目录快照保护、唯一性门禁、Section TTL/LRU 与 `navigate()` 委托）

- 基于对照 `feat/qt6-frontend`（`06bb619` / `5f6b9a4`）开展的交叉审核与源码核查，在保留 `main`（`0a26bd2`）未改动与权威 EAP 写边界的前提下，完成 6 项审核修复与 2 项同源死角补强：
  1. **部分目录刷新不破坏既有缓存**：[`app/design_tree.py`](../../../app/design_tree.py) 新增 `DesignTreeStore.mark_folders_stale()` 与 `replace_skeleton(..., complete=...)` 守卫；[`app/design_tree_loader.py`](../../../app/design_tree_loader.py) `load_folders()` 仅在 `LOADED / EMPTY` 且 `complete=True` 时替换活跃目录集合，否则仅将根标记为 `stale` 而保留全部旧目录；[`app/design_tree_locator.py`](../../../app/design_tree_locator.py) 的 `_ensure_folders_loaded()` 与 `_locate_folder()` 缓存快速路径改为同步校验根节点 `children_state='complete'` 与 `freshness='fresh'`。
  2. **children 分页中途切源阻断**：`DesignTreeLoader.load_part_children()` 检测同一刷新代次内前后页 `res.source` 切换（如 SQL 回退到 EAP）时中止并拒绝标记 `complete`，避免异源游标拼出伪完整快照并保留旧活跃快照。
  3. **取消自动挑选 `folder_paths[0]` 并收回页面直调 `Port`**：移除 [`app/qt_ui/upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py) 中直接调用 `resolver.port.query_product_read()` 及 `folder_paths[0]` 默认赋值；Product 代号解析与目录候选展开统一收归 `DesignTreeLocator._locate_product()`，多目录无显式 hint 时严格返回 `PathState.AMBIGUOUS`。
  4. **不完整目录/根校验严禁误判为 `PathState.RESOLVED`**：`DesignTreeLocator._locate_product()` 与 `_locate_owner()` 在 `index_incomplete` / `any_incomplete` 为真且无显式目录 hint 精确锁定时，即使仅剩 1 条已验证候选也返回 `PathState.INCOMPLETE` 并保留 `candidates`。
  5. **内存 section cache 增加分项 TTL、LRU 上限与 5 元组失效修复**：[`app/part_context.py`](../../../app/part_context.py) 为 `PartContextResolver._section_cache` 增加按 section 的默认 TTL（`documents: 60s`、`children/children_summary: 120s`、`products/owner_chain: 180s`、`basic: 300s`、`sizes: 600s`）、`OrderedDict` LRU 上限淘汰（默认 `512` 条）及 `invalidate()` 对含 `root_ids` 的 5 元组缓存键兼容拆包。
  6. **`CaxaQueryService.navigate()` 内部改为委托 `PartContextResolver`**：[`app/query_service.py`](../../../app/query_service.py) 中的 `navigate()` 不再直发 `query_part_navigation`，改为在保留同名同返回契约下通过 `PartContextResolver.search()` + `resolve()`（结合必要目录路径与直接归属父级兜底）组装结果，并在 [`app/part_context.py`](../../../app/part_context.py) 抽出 `PartContext.to_legacy_navigation()` 供 `QtQueryPage` 与 `CaxaQueryService` 共用。
- **本轮全量离线验证（最终代码改动后实测）**：
  - `python -m compileall -q app`：通过（exit 0）。
  - `python -m unittest discover -s tests -q`：**`423` 项通过**（`skipped=2`，含 [`tests/test_part_context_refactor.py`](../../../tests/test_part_context_refactor.py) 新增至 `12` 项与 [`tests/test_upload_design_tree_regressions.py`](../../../tests/test_upload_design_tree_regressions.py) 新增至 `16` 项，涵盖上述全部修复与同源死角）。
  - 外部验收脚本（通过 `tests/run_external_acceptance.py`）：`independent_acceptance.py` **`19`** 项、`boundary_acceptance.py` **`9`** 项、`ui_acceptance.py` **`49`** 项、`process_only_ui_acceptance.py` **`2`** 项，共 **`79` 项全部通过**。
  - Qt6 离屏启动冒烟（`QT_QPA_PLATFORM=offscreen`）：`MainWindow` 正常实例化并加载 `['上传', '图纸查询']` 后退出（`SMOKE_OK`）。

### 2.46 2026-12-11 重构后审查问题修复与 preview.34

- 查询取消改为纯请求级 token 取消，不再调用 `CaxaQueryService.abort()`；关闭/
  重建会话才允许 helper 级终止。
- 上传“开始上传”后台任务前增加现网锚点复核。预检确认的整机 Part、Product、
  Folder 和已有原件通过 `UPLOAD_ANCHOR + prefer_cache=False` 在当前会话重新验证；
  任一锚点失败则不进入 `upload_bundle`。
- `abort_children_generation()` 只在实际取消当前 staging generation 时标记 stale；
  已被新 generation 取代的旧请求失败不会再污染新快照。
- section single-flight 将 force refresh 与普通缓存读分开；以请求启动序号保护
  section 缓存写入，旧普通结果不能覆盖较新的强制刷新。
- 删除 QueryPage 的完整 `PartContext` 私有事实缓存，全部点击回到 Resolver
  section TTL/LRU；写后失效通过设计树缓存按图号反查 part_id。
- 顶部搜索改为两阶段：basic + documents 先显示并解除查询忙碌，products、
  owner_chain 和 children 在后台补齐后更新树与属性。
- Owner chain 发现的 Product 会回填 `products` section，公共模型不再同时出现
  `products=EMPTY` 与 owner evidence 有 Product 的矛盾。
- Resolver children 达 500 页上限时明确标记 PARTIAL，不再静默 complete。
- 回归：
  - 全量单元测试 **428 项通过**；
  - `compileall` 通过；
  - 外部验收 **79 项全部通过**（独立 19、边界/C# 9、真实 Tk UI 49、纯工艺 2）；
  - helper x86 依赖 PlanOnly 通过；
  - 真实 CAXA 只读探针：`01.40.04.31NPT` 的 basic/products/owner_chain/documents
    均为 LOADED，Locator 返回稳定 `part-edge` 节点；未执行 CAXA 写入。
- 新预览包：
  - `outputs/release-v1.4.0-qt6-preview.34/CAXA-Drawing-Uploader-Qt6-Preview.exe`
    SHA-256 `d096d34caa64824edf5c1114084a43ccf4476f799cad8cd06499b50730a4a16b`
  - ZIP `outputs/CAXA-Qt6-preview.34-PartContext重构版.zip`
    SHA-256 `4b217905f00a1b294df4db95d1350e3724db0e65476a6986c5772569eba287fa`
  - 12 秒启动冒烟通过。

### 2.47 2026-12-11 搜索结果设计树定位性能与名称修复

- 现场样本 `01.62.15.1690` 的 owner chain 正确：
  `01.62 标准件 → 01.62.15 全螺纹螺柱 → 01.62.15.1690 全螺纹螺柱`。
- 根因一：`part_parents_sql` 只返回父节点信息，edge.child identity/name 为空；
  `upsert_path_skeleton()` 错误使用 edge 子节点字段，导致新路径节点显示
  `(未命名)`。现已优先使用 owner-chain 的 chain_nodes 回填 identity/name。
- 根因二：设计树已有 Product 节点时，Locator 仍调用
  `product_folder_paths_read()`，触发 helper 全量 ProductFolder path 索引，现场约
  `34–38s`。现在优先从 SQLite 按 `product_id` 读取 Product 节点及其父目录，
  缓存命中时不再执行全量路径索引，也不重复 EAP membership 校验。
- 普通展示定位允许复用 stale 目录根链；上传锚点和显式刷新仍强制实时重建。
- 现场只读复测（登录完成后）：
  - 搜索约 `57ms`；
  - basic / products / owner_chain / children 合计约 `103ms`；
  - Locator 约 `21ms`；
  - 路径名称完整，不再出现两个 `(未命名)`。
- 验证：全量单测 **430 项通过**，`compileall` 通过，外部验收 **79 项全部通过**。
- preview.35：
  - EXE SHA-256
    `615a7b83346c96218a0ce129be09035ae3a07b4cfed9e3b286375cba5c87d603`
  - ZIP `outputs/CAXA-Qt6-preview.35-搜索结果定位修复版.zip`
    SHA-256 `1bb2900904fc55daab7ae09443e76d75090183bb2b4b20c880871db10210660c`
  - 12 秒启动冒烟通过。

### 2.48 2026-12-11 定位后父级兄弟集合补全与当前查询热路径复测

- 现场表现：搜索结果定位到 `01.21.01.V1-01-14 上盖板` 后，父节点
  `01.21.01.V1-01 钣金(V1箱体)` 只显示目标这一行；期望与正常展开一致，显示
  完整同级子项并保持目标选中。
- 根因：`DesignTreeLocator` 按设计只把目标链骨架写入缓存，祖先和父节点保留
  `children_state=unknown/partial`。展开器把骨架中的目标项误认为已经足以完成
  定位，随后只展开该父节点，没有继续调用 `DesignTreeLoader` 补齐直接子项。
  当前账号缓存中该父节点已存在 15 个完整直接子项，因此不是 CAXA 关系缺失。
- 修复：[`query_page.py`](../../../app/qt_ui/query_page.py) 与
  [`upload_design_tree.py`](../../../app/qt_ui/upload_design_tree.py) 在定位完成后检查
  目标真实父节点；父节点未完整时异步加载其直接子项，重挂树节点后恢复目标选中
  和滚动位置。父节点已有 `complete` 快照时不再远端读取。
- 回归：[`test_qt_frontend.py`](../../../tests/test_qt_frontend.py) 新增查询页“定位后
  必须显示同级骨架”测试；[`test_upload_design_tree_regressions.py`](../../../tests/test_upload_design_tree_regressions.py)
  新增上传页同级补全与选中保持测试。修复前查询页测试稳定失败，修复后通过。
- 当前查询热路径只读探针（`01.21.01.V1-01-14`，登录后）：
  - 搜索 `68.8ms`；
  - 首阶段 `basic + documents` 共 `164.2ms`（`part_basic_by_id` `59.1ms`、
    `query_part_documents` `104.9ms`）；
  - 后台装配阶段共 `44.1ms`，其中 4 级 `part_parents_sql` 合计约 `7.5ms`，
    其余为 Product 与直接子项读取；
  - 登录后交互合计约 `277.1ms`；冷启动连接/登录单次约 `1.9s`。
- 历史结论修正：上述 `277ms` 只覆盖已缓存设计树的热路径，不能代表无缓存
  定位。用户现场确认无缓存 `V1311011-02` 实际接近 10 秒，原生 CAXA 也没有
  本地模型；后续 §2.49 复测确认慢点仍是 Locator 的全量 ProductFolder path
  索引，而不是登录或父链 SQL。
- 验证：全量单测 `432` 项、4 套外部验收 `79` 项、`compileall` 和
  `git diff --check` 全部通过。
- preview.36：
  - EXE SHA-256
    `db3b9560a9b4277b673a35e151b744de9547ecc1cbd4398e69888252a61790d4`
  - ZIP
    `outputs/CAXA-Qt6-preview.36-定位同级补全版.zip`
    SHA-256 `ea35e7cfdf886b42b5d09d9047fbfa0051fd6c1917d3dac026114249641fa911`
  - 12 秒启动冒烟通过。

### 2.49 2026-12-11 空缓存 V1311011-02 定位与逐级补全修复

- 复现使用完全空的 SQLite 设计树缓存。修复前 Locator `36.1–37.9s`，命令耗时
  显示 `product_folder_index` 约 `1.6s`、`product_folder_paths` 约
  `34.2–36.2s`；搜索、`basic + documents` 和 owner chain 合计不足 `400ms`。
- 根因：`part_products_read -> related_objects` 只返回 Product ID/图号/名称，
  `ProductRef.folder_paths` 为空，Locator 因此调用全库 ProductFolder path
  索引。之前“已有 Product 节点时不走全量索引”的修复不覆盖空缓存路径。
- Helper 修复：`related_objects` 请求 Product 的 `folder_paths` 时，通过
  `_svc.GetProduct(product_id)` 取得 Product 所属目录 ID；目录骨架索引同时
  缓存 `folder_id -> canonical path`，返回完整路径 `W6系列/V1`。后续查询直接
  命中该映射，不再构建 ProductFolder 全库 Product path 索引。
- Locator 修复：完整 canonical path 来自 Product 自身所属目录关系，可作为
  membership 证据直接定位；短路径 `V1` 仍然禁止直接查询。只有完整路径证据
  缺失或校验失败时才回退目录枚举。
- 空缓存现场只读复测：
  - 目录骨架预热后，搜索 `42.5ms`、`basic + documents` `168.2ms`、
    owner chain `58.8ms`；
  - Locator `12.0ms`，仅调用一次
    `product_root_parts_sql` `1.6ms`，不再出现 `product_folder_paths`；
  - 逐级补全 `W6系列`、`W6系列/V1`、Product `V1311000`、
    `V1311000 → V1311010 → V1311011 → V1311011-02` 共 `484.6ms`；
  - 启动预热已完成时，用户查询动作合计约 `0.77s`；完全冷进程仍需登录和
    首次目录骨架预热，约 `4s`，但不再出现 10–36 秒索引。
- 缓存修复：刷新 Product 下的根零件时只删除真正消失或关系身份变化的子树；
  相同根零件保留其已加载子项。逐级补全先写缓存、暂不重绘上层，最后直接父级
  完成后一次挂载，避免目标路径在中间层被清空后依赖手动刷新。
- 最终路径所有祖先均为 `complete`：
  `根 → W6系列 → W6系列/V1 → V1311000 → V1311000 → V1311010 →
  V1311011 → V1311011-02`。
- 验证：全量单测 `434` 项、4 套外部验收 `79` 项、`compileall` 和
  `git diff --check` 全部通过。
- Helper 指纹：源码
  `0b4273abb0321399a6fdacef40df399d3d422dadafa57d7f7464e5c5e6cf4d43`；
  EXE `72ef1ffb02e250a346a05a73688bb88e69ed808db9984fceec0ce6261cd6c93f`。
- preview.37：
  - EXE SHA-256
    `9f547f5ac50c3580a8fdfbf6ec5076f12c4cbff185c9b2dfe5fd7f282dbbaeab`
  - ZIP `outputs/CAXA-Qt6-preview.37-空缓存定位与逐级加载版.zip`
    SHA-256 `24a34c09f3cfd126fb4529c498c6fc544a5a4fac1397e5b0001f1ea94612ab23`
  - 12 秒启动冒烟通过。

### 2.50 2026-12-11 定位复用搜索 PartContext

- 用户指出：搜索阶段已经取得 Product、完整层级和目标属性，定位不应再次解析。
  代码核查确认此前 `QtQueryPage` 只保留 legacy navigation 字典，没有保存完整
  `PartContext`；点击定位时仅把 `part_id/identity` 再交给 Locator，导致
  Product、owner chain 和 root edge 被重复读取。
- `OwnerChainEvidence` 现在保存已经读取过的 Product-root 边；QueryPage 按
  `part_id` 保留最近 32 个完整 `PartContext`。同一目标点击定位仍只调用公共
  `DesignTreeLocator.locate(context=ctx)`；Locator 内部直接使用 canonical
  folder、Product、完整 owner chain 和 root edge 写入 `DesignPath`，不再重新
  解析。页面不选择快速/慢速策略。
- 新入口仍保留完整校验：必须匹配 `part_id`、图号、唯一 Product 和唯一
  ProductFolder；上下文不完整、歧义或账号切换时回退原有 Locator，不静默猜测。
- 真实空缓存探针（目录骨架已预热）：
  - 搜索 `38.6ms`；
  - `basic + documents` `176.7ms`；
  - owner chain/context `56.2ms`；
  - 公共 `DesignTreeLocator.locate(context=ctx)` `6.7ms`，数据库命令数为 `0`；
  - 路径缺失层级直接子项 SQL 合计约 `490ms`；
  - 用户查询动作合计约 `0.80s`。
- 验证：全量单测 `434` 项、4 套外部验收 `79` 项、`compileall` 和
  `git diff --check` 全部通过。
- preview.39：
  - EXE SHA-256
    `2c87bfa5389eddf61bb3f50c657f6eac2d87a95808551e38f62b0c2f29d68bd9`
  - ZIP `outputs/CAXA-Qt6-preview.39-Locator统一入口版.zip`
    SHA-256 `bfb2218d152c166ea683da9125ff63bc4a961e441f58330e610f1a72fae94d95`
  - 12 秒启动冒烟通过。

### 2.51 2026-12-11 ProductFolder 首次展开从递归查找改为对象复用

- 现场反馈空缓存 `productfolder`（如 `OF系列`）点击有 `200–300ms` 延迟。独立
  helper 探针复测：旧实现目录索引完成后，每次
  `products_in_folder("OF系列")` 仍约 `153ms`；冷会话第一次调用约 `1.95s`。
- 根因：`product_folder_index` 只返回目录行，没有保留 ProductFolder 对象。
  `CmdProductsInFolder` 每次都调用 `FindProductFolderRecursive()` 从全部根目录
  查找目标，再读取 `RelatedProducts`。
- 修复：目录索引同时缓存 `folder_id → ProductFolder 对象` 和
  `canonical path → folder_id`；`products_in_folder` 优先直接复用对象，只枚举
  该目录的直接 Product。替换为同一 canonical path 的 folder 对象后才回退递归
  查找。
- 查询页和上传页的 helper 预热在连接后调用一次后台
  `product_folders_read()`，确保 SQLite 目录行可见前 helper 映射也已建立。
- 最终真实只读复测：
  - 首次目录索引约 `2.0s`，属于启动/目录同步预热；
  - 索引完成后 `OF系列` `products_in_folder` `10.0–10.3ms`；
  - `DesignTreeLoader.load_folder_products` 含 SQLite 提交约 `17ms`。
- 验证：全量单测 `434` 项、4 套外部验收 `79` 项、`compileall` 和
  `git diff --check` 全部通过。
- Helper 指纹：源码
  `7ea5835cf2686e4418ab3de1ad5a953b94ff604748d9b8f8aee16a953418ac37`；
  EXE `dc2f9bc05fc6377628e62b07e0d2c035f4af59f91bdb42992bb8d996b74ac534`。
- preview.40：
  - EXE SHA-256
    `f75180658c8a4812f922bbc46bb443bad7abcf0bcee557bea799fe7c3f32439e`
  - ZIP `outputs/CAXA-Qt6-preview.40-ProductFolder毫秒展开版.zip`
    SHA-256 `971334ed91dea4e1f4d7bf35f1f232f321fd7d7723aa91fb2cad3a5cd3def18a`
  - 12 秒启动冒烟通过。

### 2.52 2026-12-11 搜索结果分页与 V1 现场样本

- 现场反馈搜索 `V1` 找不到 `01.21.01.V1-01`。真实只读复测：
  `V1` 共返回 `366` 项；目标排第 `295` 项，位于旧版默认前 `100` 项之外；
  结果窗口此前没有翻页按钮。
- 查询页现在单次向 helper 请求最多 `500` 项，多结果窗口按 `100` 项一页提供
  “上一页 / 下一页”、当前页码和匹配总数。超过 `500` 项时显示
  “仅载入前 500 项，请细化关键词”，不再让用户误以为结果完整。
- 目标 `01.21.01.V1-01 / Part 44459 / 钣金(V1箱体)` 可在第 3 页找到；
  其后 16 个直接子件也在后续页中。直接搜索完整图号或 `V1-01` 时目标进入
  高优先级结果。
- 回归：新增结果窗口 250 项夹具，验证每页 100 项、第 3 页 50 项、页码、
  前后按钮、快速筛选和“超过 500”提示。
- 验证：全量单测 `435` 项、4 套外部验收 `79` 项、`compileall` 和
  `git diff --check` 全部通过。
- preview.41：
  - EXE SHA-256
    `0472bff48c5297b91d97723f61e4bba9e58ee3e86172fca60608339522f36852`
  - ZIP `outputs/CAXA-Qt6-preview.41-搜索结果分页版.zip`
    SHA-256 `d4f9fd041ee31f263f92d42b89d65dc44949033205feb9aa6723bb440ec0e50b`
  - 12 秒启动冒烟通过。

## 3. 真机验证状态矩阵

下表区分**历史版本已在工作机/抓包验证过的功能**与**在 `79e5c28` 修改后仍待工作机小批验证的内容**：

| 模块 / 功能点 | 历史真机验证情况 | `79e5c28` 后当前状态 | 说明 |
| --- | --- | --- | --- |
| 基础登录、`PlmComApi` 设备注册与 EAP PATH 注入 | 已于 `v1.1.x` 在多台现场机验证 | **待回归确认** | `79e5c28` 加固了空密码、弹窗锁 `_autoLock` 与退出清洁注销 |
| 整机 Part 优先查询 & `product_folder_index` | 已在 `v1.2.6` 现场只读实测（76 目录/39 顶层，4 台整机约 0.25s） | **待回归确认** | 本轮将 `product_folder_index` 补充归入 `READ_COMMANDS` |
| 归属 / `NewOneLevelLink(1037)` 借用与 `LinkSubPart` 回读回退 | 已在 `v1.2.1+` 多批真机实测并核对 `link_endpoints` | **待回归确认** | `79e5c28` 新增 `link_class_id` 返回与空引用防御 |
| 自动追加版次弹窗（UIA）与 `Refresh()` 版次刷新 | 已部分验证，部分老旧复现依赖客户端状态 | **待真机验证** | 本轮修复了 `SendMessageTimeoutPtr` EntryPoint、`ClickChildContaining` 按钮类判定与防死锁，须真机实际触发一次重复框回归 |
| 「核实待定结果」自动回读与独立「发起审核打印」 | 线下全覆盖 | **待真机验证** | 需工作机现场实测写中断恢复与补发流程 |
| **仅限本批新建借用的原地撤回** | *新功能* | **待真机首次验证** | 已完成单测与 UI 离线全覆盖，须按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.2 `T5` 完成工作机实测 |
| 自动覆盖更新器（`update_checker.py`） | 已在 `v1.2.0+` Release 链验证思路 | **待回归确认** | 本轮加固了 HTTPS 校验与替换失败回滚；待下一正式 Release 实测 |
| **Qt6 设计树、名称搜索与取消** | 2026-12-01 已在公司 CAXA 客户端完成只读验证 | **功能完成，待业务现场小批验收** | 名称搜索、`01.10` 子项加载和取消已现场验证；仍需按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.3 完成目录、回退、缓存和反向定位验收 |
| **重复 Drawing 文件代号回退与名称归一化** | 2026-12-09 已用现场只读数据确认 `drawno` 有值、汇总 `DrawNo` 为空 | **离线夹具完成，待真机升版复测** | 必须用新包验证已有 Drawing 先命中文件代号，再进入“追加新的版次”；取消任务保持待核实且禁止重传 |
| **PartContext + DesignPath + DesignTreeStore 统一查询架构与重构后 helper** | 本机真实 CAXA 已完成热路径、空缓存 Part、Locator 上下文复用、OF 目录展开和 V1 多结果分页复测 | **定位、加载、目录展开与搜索分页通过，待业务现场验收** | `435` 项单测 + `79` 项外部验收 + `compileall` 全通；预热完成后查询动作约 `0.8s`，OF 目录展开约 `10–17ms`，V1 的 366 项可按 100 项/页翻看；须按 [`BUILD_AND_TEST.md`](../../BUILD_AND_TEST.md) §4.4 `U0–U30` 完成现场连续切换、取消、上传锚点和跨账号验收 |

---

## 4. 历史验证与归档链接

- 全量按日期追加的历史验证明细（`v1.0.0` ~ `v1.2.6` 各阶段测试项、真机任务号及对象 ID 核对）：[`docs/archive/VALIDATION_20261106.md`](../../archive/VALIDATION_20261106.md)。
- 阶段性能测量数据与历史现场修复记录：[`docs/archive/FIXES_AND_PERFORMANCE_20261113.md`](../../archive/FIXES_AND_PERFORMANCE_20261113.md)。
