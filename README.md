# CAXA 图纸上传与只读查询工具 v1.4.1

用于把扫描或可读工程图 PDF 识别、拆页、命名，并上传到 CAXA 协同管理
2011，可选建立设计树借用关系并发起“审核打印”流程。内置独立
“图纸查询”页，可按图号或名称只读查看装配层级、文档属性、PDF 多页预览、
工作版本和审核流程。

## 发布与源码

- Agent 的拆图、聊天核对与提交示例见 [CAXA 图纸交接 MCP](agent-mcp/README.md)，可[下载示例 ZIP](agent-mcp/caxa-agent-mcp-example-v0.1.0.zip)。

- GitHub Releases 分发上传端 EXE、版本说明和 SHA-256 校验文件。
- 源码统一从公开仓库 clone：
  `https://github.com/rngt713-art/caxa-drawing-tools.git`
- 版本号以仓库根目录 `VERSION`、Git tag `vX.Y.Z` 和界面标题标识。日常安装
  EXE 固定名为 `图纸上传助手.exe`，不再把版本号写进文件名。
- 源码与正式 Release 版本：`v1.4.1`。当前 `main` 正式版采用
  PySide6/Qt6 双页签界面，并保留 Tk 兼容入口与独立识别端。

## 当前状态

- Windows 客户端，PySide6/Qt6 上传与查询界面，C# x86 helper 调用 CAXA EAP
  2011r3；Tk 上传/查询代码和独立识别端继续保留兼容。
- 当前正式版提供 PySide6/Qt6 上传与查询双页签；查询页左侧支持 ProductFolder
  首屏、逐级展开的只读设计树、从查询结果反向定位，以及查询中可直接取消。
- PartContext、DesignPath 与统一设计树定位架构已完成并进入稳定维护阶段
  （`06bb619` 及后续稳定性补强：`PartContextResolver`、`DesignTreeLoader`、
  `DesignTreeLocator`、`part_basic_by_id`、三态 `ReferenceState`、SQLite Schema `v3`
  分代隔离与部分刷新快照保护、内存 section TTL/LRU、单命令优先级调度闸门
  `_PriorityCommandGate`、helper 重连 `session_generation` 失效机制，以及
  `CaxaQueryService.navigate()` 内部委托 `PartContextResolver`），同时保留
  [核心架构约束](docs/CORE_CONSTRAINTS.md) 定义的统一 Locator 入口、缓存身份、
  写安全边界与 Tk 同名公共 API 兼容。旧的一次性重构授权和评审已移至
  [重构归档](docs/archive/refactor/README.md)，只用于追溯。
- 上传端可独立运行，不依赖 Qwen 或识别模块；查询页的 PDF 预览使用
  轻量 `pypdfium2 + Pillow` 逐页渲染，不会引入 Qwen 或 OCR。上传、建对象、关系变更
  和流程写入仍只走 EAP SDK；只有查询页允许通过 helper 复用 CAXA 自带配置和
  `CxDalDatabaseMgr` 执行代码内固定的只读查询。
- 识别端可调用本机 Qwen 视觉服务，人工核对后导出上传包。
- 从 [GitHub Releases](https://github.com/rngt713-art/caxa-drawing-tools/releases/latest) 下载正式上传端，内置同版本 helper。
- 正式 EXE 每天首次启动会在后台检查 GitHub 最新 Release。发现新版后按钮变为
  “下载 vX.Y.Z”；点击后下载版本化 EXE、校验 GitHub SHA-256，并直接覆盖当前
  EXE，随后重启到新版。
- 自动更新保持原 EXE 路径和文件名不变，桌面快捷方式、开始菜单快捷方式不会
  因版本文件名变化而失效。覆盖时如果旧 EXE 短暂被占用，更新器会限时重试。
- 03 系列目录在预检时读取一次 CAXA 实际 ProductFolder 索引，按目录名称中的
  字母自动匹配；支持 `LSYZ两室一站`、`GPZ钢瓶组`、`QT其他成品`、
  精确目录 `NS`、`SFC防爆箱`、`SFD防爆箱`，以及
  `HT合同特殊/HGB系列` 等嵌套路径。`OM/OV/OW` 统一使用 `OW系列`；
  历史目录 `NS防爆箱` 和设计目录 `W6` 保持人工指定。
- 同一界面清单使用稳定 `batch_id`，追加勾选或只处理部分行不会重传已确认项。
- 最新离线回归：`477` 项单元测试（`skipped=2`）、`4` 套外部验收共 `79` 项
  （独立 `19`、边界/C# `9`、真实 Tk UI `49`、工艺 Tk UI `2`）及 Qt6 离屏启动
  冒烟全部通过；正式版 `v1.4.1` 使用统一
  `DesignTreeLocator.locate()` 入口，并包含搜索 `PartContext` 复用定位、
  顶层 canonical folder 重解析、预检有界 Product 复核、上传连接参数映射修复、
  既有 `Z01` 等不规范图号单文档升版、目标 Product 目录窄解析、单边关系窄查询、
  预检父级 Part 锚点复用、ProductFolder 对象缓存、多结果分页、启动预热和
  逐级完整加载。实际图纸小批验收已通过，记录详见
  [验证记录](docs/VALIDATION.md)。
- 私有开发仓库新增 `fixtures/caxa/2026-12-09` 合成离线夹具，用于复现
  `DrawNo` 为空、`drawno` 有值的重复 Drawing 场景，并固化取消任务不得重传的
  时间线；公开仓库只保留兼容桥接代码和动态回归。
- 新增只读“图纸查询”页：同一图号唯一查到 Part 后，左侧只显示
  ProductFolder → Product → 真实归属上级 → 原件 → 直接子项；右侧按
  Drawing、工艺文档、3D 文档和其它分类显示属性，PDF 可逐页预览，
  EXB/DWG 等通过右键“查看”交给 Windows 文件关联。工作版本和各版本文件大小由
  helper 显式下载到本地查询缓存，不依赖 CAXA `temp~~` 临时目录长期存在。
- 点击左树中的其他 Part 会切换右侧文档表，并显示该零件的图号、物料编码、
  产品目录、真实归属上级和子项统计等属性。
- 查询框可按 Part 图号和名称做子串匹配，支持文件名粘贴、图号前缀和缺字；
  图号完全匹配、前缀匹配、包含匹配排在名称命中之前，多个结果会显示
  “名称 / 代号”选择表。名称搜索优先复用 CAXA 只读数据库，不可用时才回退
  EAP；查询期间主按钮切换为“取消”，取消会终止当前 helper 会话并允许立即重新查询。
- 上传预检会在树中显示每个 `01.*` 零件的预计归属/借用上级；同一系列借用
  会醒目提醒，选择“仅升版”时明确标注不会写入关系。
- 工艺文档图号末尾 `-EN` 只表示语言版本，推导整机时自动忽略；人工修改整机号
  会在保存前再次确认，并允许确认后按人工属性上传。
- 当前正式版支持导出脱敏诊断包、按 ERP/Excel 图号清单批量导出图纸，以及设计树
  名称/图号排序；查询取消、SQL 回退、缓存完整性和后台线程清理已加固。
- 上传页右侧设计树会标出全部受影响文档，并用 `【新增】`、`【图纸新增】`、
  `【图纸升版】`、`【工艺文档新增】`、`【工艺文档升版】` 区分计划变更。
- 查询属性文字支持鼠标拖选和复制；复用上传页配置查询时，会自动持久化上传页
  当前连接设置，并保留设计树排序等其他最新配置。
- 工艺文档查询表支持 `Ctrl` / `Shift` 多选，右键“借用”后切换到目标
  `02.*` 半成品或 `03.*` 整机“工艺文档”页签并右键“粘贴”；通过 CAXA EAP 建立
  `Reference=True` 借用关系，不复制或移动文件。归属/借用文档沿用设计树
  绿色/橙色关系色，粘贴后停留工艺文档页，重复粘贴按已存在处理，目标已有归属
  关系时阻止。
- 上传页只有“借用已有零件”计划、没有待上传 PDF 时，点击“开始上传”只建立
  借用关系，不要求或上传图纸。
- 上传流程保留结构化诊断 trace，记录上传前查询、helper 原始返回、写后回读和
  journal 状态时间线，供异常排查与写后回读核验（2026-12-08 连续重复版次根因已
  定性为导入框同步超时重入并改用异步投递与单次点击锁收敛）。
- 打包导出会记住上次保存目录，并提供默认勾选的“只导出最新版本”；同图号多条
  记录只保留创建时间/版次最新的一条。
- 文档表右键可选择“复制图纸”，或按 `Ctrl+C` 将真实图纸文件以 Windows
  文件剪贴板格式复制，可直接粘贴到资源管理器或作为邮件附件。
- 右键“查看”缓存的文件名与右侧文档表名称一致；内部目录仍按文档、版本和大小
  隔离，避免不同版本覆盖。
- 查询页可复用上传页 CAXA 配置，也可保存一套独立 CAXA 配置；查询使用独立
  helper 会话和独立忙状态，不碰上传任务锁、上传计划或待核实写入。界面沿用
  上传页的白色面板、蓝色主按钮和现有表格样式。
- 预检会读取 CAXA 中已有原件及其真实关系：已有归属或借用关系保持一致时
  默认只升版，不重复建链；当前父级下没有同一条关系时才把已有原件的计划
  归属改为借用。
- 「撤回 CAXA 借用（仅限本批）」目前属于测试功能，尚未完成工作机大规模
  验收。建议不要一边拖拽/调整关系一边批量上传；开始上传前先完整预检并逐项
  核对父子关系，首次使用请用小批图纸验证。
- 上传功能区提供独立“发起审核打印”按钮；它只补发已确认上传的流程，不重传 PDF。
- “核实待定结果”按图号/文件名自动回读后台证据，不要求现场填写内部对象 ID。
- 表单、关系、文件绑定、SQLite 操作日志、重试防重和流程回读均已覆盖离线测试。
- helper 在注册和登录前会把 CAXA EAP 的 `bin`、`template\script` 及常见
  CAXA PLM 运行目录加入当前进程 PATH，避免客户端安装缺 PATH 导致
  `PlmComApi.dll` 报 `0x8007007E`。
- CAXA 用户名必须填写；密码允许为空，以支持未设置密码的现场账号。
- 03 Product 优先按整机图号复用；未命中时按“系列产品名称完全一致且位于目标
  系列目录”复用，避免同名系列产品已存在时重复新建。
- CAXA 服务端对象类型、真实权限、追加版次和审核打印流程仍需在工作机做小批验收。

## 目录

```text
app/                 Python/Tk 与 C# helper 源码
tests/               离线回归与验收脚本
docs/                按主题整理的业务、架构、CAXA 接口、构建测试文档与历史归档
release/             发布说明与历史构建
build_all.ps1        工作机构建脚本
pack_source.ps1      源码交付包脚本
```

## 直接使用

现场应先做小批验收。需要从源码重建时按下文运行 `build_all.ps1 -All`。构建与测试步骤见
[构建与测试指南](docs/BUILD_AND_TEST.md)。

1. 在工作机安装兼容的 CAXA 协同管理 2011 客户端。
2. 从 GitHub Releases 下载并运行 `图纸上传助手.exe`。首次使用请填写 CAXA 服务器地址。
3. 导入识别助手生成的上传包，或拖入按 `图号 名称.pdf` 命名的 PDF。
   导入时会按图号的直接上级前缀自动建立组件层级，例如
   `...-01-03-01` 自动挂到本批已有的 `...-01-03`。
   `01.x.*` 子件挂到同一 `01.x.*` 系列父级时默认建立
   `reference=False` 归属关系；`x` 不同则默认借用。
   普通组件先在 Product `01 通用件` 下建立唯一的 `reference=False` 归属路径。
   `Z02.*` 工艺文档可挂到对应 Product `02 半成品` 下的 `02.*` Part。
   只有 `J02/M02/P02/T02/Z02` 或 `J03/M03/P03/T03/Z03` 工艺文档时，
   预检仍会识别目标半成品/整机：02 要求既有 Part；03 可在既有系列目录下
   补建 Product 和整机 Part。
   每台新设备首次上传会强制注册一次 PlmComApi，并把设备级
   `registration_id` 写入 `journal.sqlite3`；后续上传不再执行 COM 检查。
4. 首次使用填写当前 CAXA 账号。密码使用 Windows DPAPI 保存，不进入仓库。
5. 03 整机在层级树中按系列产品目录分组，03 整机是目录子级；
   同一目录可包含多台 03 整机。双击清单中的对应系列产品行，或右键选择
   “修改/新建计划产品名称”，输入后按回车保存到当前上传计划。
   新建产品会挂到对应 CAXA 系列目录，例如 `03.HW.* → HW系列`；
   `03.HT.HGB.* → HT合同特殊/HGB系列`，其他 `03.HT.* → HT合同特殊`。
   系列目录必须在 CAXA 中预先存在，上传端不允许创建；目录缺失时会在上传任何
   图纸/Part/Product 前阻止。Product 可复用，或按整机图号新建后挂入既有目录。
   新建或复用 Part 会把“物料编码”写成图号。
   `Z03.*` 工艺文档挂到整机时，整机物料编码仍使用 `03.*`，不会带 `Z` 前缀。
6. 在“上传图纸”层级树中确认父子关系，并按需勾选“发起审核打印流程”。
   流程会关联本批已确认的 Drawing 和 J03/M03/Z03 等 CappDocument。
   每个组件只有一个归属父级，但可以借用到多个 03 整机或其他上级。
   上传完成后会复核整批借用关系；任一关系未落链会补建，仍失败则阻止流程。
   产品查找使用精确代号查询，预检不再逐条扫描设计树。

发生超时、helper 中断或结果不明时，程序会把该项标为“待核实”，不会自动重放
非幂等写入。可使用界面中的核实入口或 `app/upload_recover.py` 人工确认。

## 构建

在工作机安装 Python 3.11+、CAXA 2011r3、PyInstaller、`tkinterdnd2`、
`Pillow`、`pypdfium2` 与 `PySide6` 后运行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -All
```

`-All` 会编译 helper，并把 helper 嵌入两个 PyInstaller one-file 程序。
只构建上传端时使用：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -Uploader
```

受访问控制的私有扩展若位于 `private_extensions/`，还需要安装
`python-tds==1.17.1`；构建脚本会自动收集该目录。公开仓库不包含任何私有扩展
源码或凭据，缺少该目录时只构建“上传 / 图纸查询”双页签。具体隔离原因见
[`docs/VALIDATION.md`](docs/VALIDATION.md) §20。

上传端由 `app/qt_main.py` 构建，固定名为 `图纸上传助手.exe`。发布新版本时先更新 `VERSION` 和
`app/version.py`，再提交、打 tag、构建并上传 Release。

需要单独构建开发者预览副本时仍可使用：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -QtPreview
```

产物为 `dist\CAXA-Drawing-Uploader-Qt6-Preview.exe`。正式版 `v1.4.1` 的实际
分发继续使用 onefile，安装文件名固定为 `图纸上传助手.exe`；onedir 仅用于本地测试。

helper 必须由安装了 CAXA 2011r3 引用 DLL 的工作机从
`app/caxa/caxa_helper/caxa_helper.cs` 编译。不要用旧 EXE 冒充新源码。

## 测试

```powershell
python -m unittest discover -s tests -v
python tests\run_external_acceptance.py tests\acceptance\independent_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\boundary_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\ui_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\process_only_ui_acceptance.py
```

测试不会连接 CAXA、启动 helper 或访问业务服务器。
新增测试包含提取真实 C# 上传边界的独立编译/故障注入，以及真实 PDF 拆分、
渲染、合并、上传包往返；缺少 Windows C# 编译器或识图依赖时相应测试会跳过。

## 关键约束

- CAXA 操作没有跨对象事务。上传、关系建立和流程发起分别确认；任一步骤失败或
  不确定时，不自动发起流程。
- 新零件先在 `01 通用件` 的图号层级建立，再按需建立 `reference=True` 借用；
  借用关系本身不负责创建缺失零件。
- 新图上传统一使用本任务独占暂存文件，始终上传用户当时选择的 PDF 内容。
- 操作日志只提供单机恢复和防重，不承诺跨机器 exactly-once。同一批次应由一人提交。
- `ZJ03.*` 多字母前缀目前仍按当前业务规则拒绝，需现场确认后再调整。

## 外部 Agent 接入

- 可用 [CAXA 图纸交接 MCP 示例](agent-mcp/README.md) 拆页、生成上传包，并在
  聊天中逐项核对图纸、产品、归属与借用关系。扫描件识别由 Agent 已有的视觉或
  OCR 工具完成。操作员可以在图纸上传助手里处理上传包。
- 要在聊天内提交，先在有 CAXA 客户端的工作机预检，并运行示例的 `test_chat_confirmation` 确认测试。
  操作员在已验证客户端的 MCP 确认表单中亲自输入“确认上传”。普通聊天回复或
  Agent 参数不能代替批准。已核对的 DSH 0.2.1-rc.3 可备图和核对，实际上传请
  转图纸上传助手界面。WorkBuddy 等客户端能否提交，以确认测试结果为准。
- 聊天提交沿用上传助手的检查与写入流程。CAXA 弹窗仅由上传助手的 helper
  在本次登录或上传作用域内对当前目标自动确认。请通过上传助手界面或示例提交。
  遇到“待核实”，由操作员在上传助手核实。

更完整的信息见 [文档索引](docs/README.md)、
[现行架构约束](docs/CORE_CONSTRAINTS.md)、
[业务规则](docs/BUSINESS_REQUIREMENTS.md)、
[实现说明](docs/IMPLEMENTATION.md)、
[重构过程归档](docs/archive/refactor/README.md)、
[CAXA 内部接口与抓包](docs/CAXA_INTERNALS.md)、
[构建与真机测试](docs/BUILD_AND_TEST.md) 和
[验证记录](docs/VALIDATION.md)。
