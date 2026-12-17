# 构建、离线测试与真机验收指南

本文档覆盖私有 CAXA 依赖配置、x86 helper 与上传端打包、全量离线测试、工作机小批真机验收以及正式发布流程。

---

## 1. 环境准备与私有引用依赖

公开仓库**不包含** CAXA 2011r3 专有互操作 DLL。在无完整 CAXA 安装包的普通开发/构建机上，可从对应的私有依赖仓库同步所需 DLL 到仓库根目录 `vendor/caxa-2011r3/`（该目录已在 `.gitignore` 中忽略，绝不可提交进公开仓库）。

### `vendor/caxa-2011r3/` 允许与禁止清单

- **必需放入的 7 个 CAXA 引用 DLL**（加校验清单 `SHA256SUMS.txt`）：
  1. `Caxa.EAP.Common.dll`
  2. `Caxa.EAP.EDM.dll`
  3. `Caxa.EAP.Entity.dll`
  4. `Caxa.EAP.Interface.dll`
  5. `Caxa.EAP.Model.dll`
  6. `Caxa.EAP.Product.dll`
  7. `Caxa.EAP.Workflow.dll`
- **绝对禁止放入 `System.Web.Extensions.dll`**：
  - .NET Framework 4 默认编译器配置文件 `C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.rsp` 已内置引用系统 `System.Web.Extensions.dll`。若额外把该 DLL 放入 `vendor/caxa-2011r3/` 并传给 `csc.exe`，会导致重复程序集编译错误 **`CS1703`**。
  - 仓库构建脚本固定由本机 .NET Framework 提供 `System.Web.Extensions` 与 WPF UI Automation（`UIAutomationClient` / `UIAutomationTypes`）。

---

## 2. 编译命令

环境要求：PowerShell 7（`pwsh`）、Python 3.11+、PyInstaller、
`tkinterdnd2`、`Pillow`、`pypdfium2`、`PySide6` 与 `.NET Framework 4`
x86 `csc.exe`。Tk 上传端和 Qt6 预览端的 PDF 多页预览均通过
`--collect-all pypdfium2` 打包；Qt6 构建显式排除 `tkinter` 和
`tkinterdnd2`。

### 2.1 编译 `caxa_helper.exe`（x86）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\app\caxa\caxa_helper\build_helper.ps1 -Force
```

- 脚本优先读取 `vendor/caxa-2011r3/`，缺失时自动回退检索本机已安装的 CAXA 客户端目录。
- 编译成功后输出源码与 `caxa_helper.exe` 的 SHA-256，并在本机 `build/caxa_helper.json` 记录对应指纹，防止打包时误嵌入与当前源码不匹配的旧二进制。

### 2.2 编译上传端单文件 EXE

```powershell
# 查看依赖与构建检查（不产生产物）
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -PlanOnly

# 仅构建上传端（要求先通过 build_helper.ps1 生成对应指纹，或使用 -All 一并编）
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -Uploader -Force

# 同时重编 helper 与上传端
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -All -Force
```

- 上传端产出固定文件名 `图纸上传助手.exe`（嵌入 `app/assets/app-icon.ico` 与对应 PNG 图标，内含当前 `caxa_helper.exe`）。
- 如需构建纯净源码归档用于内部分发，可执行 `.\pack_source.ps1`（默认排除 `vendor/`、`config.json`、`caxa_helper.exe`、`dist/build` 及测试临时目录）。

### 2.3 编译 Qt6 上传端

正式上传端使用 `app/qt_main.py`，由 `-Uploader` 和 `-All` 构建为固定文件名
`图纸上传助手.exe`。需要单独生成开发者预览副本时仍可使用：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -QtPreview
```

- 正式产物：`dist/图纸上传助手.exe`；开发者预览产物：
  `dist/CAXA-Drawing-Uploader-Qt6-Preview.exe`。
- 构建前同样校验 `caxa_helper.exe` 必须与当前 6 个 helper `.cs` 文件的聚合编译记录一致。
- 产物嵌入图标、`pypdfium2` 和当前 helper，排除 Tk 相关模块。
- 当前正式版本为 `v1.4.1`。实际分发继续使用 onefile，onedir 仅作为本地测试构建。
- 每次替换预览 EXE 后先关闭旧进程，再核对文件 SHA-256 和窗口内版本号。

---

## 3. 离线全量测试套件

所有离线测试不依赖 CAXA 服务器或真实 `caxa_helper.exe`，可在任意具备 Python 与 `.NET csc.exe` 的机器运行：

```powershell
# 1. Python 字节码语法检查
python -m compileall -q app

# 2. 单元测试与核心回归
python -m unittest discover -s tests -q

# 3. 四组外部独立/边界/真实 Tk UI 验收
python tests\run_external_acceptance.py tests\acceptance\independent_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\boundary_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\ui_acceptance.py
python tests\run_external_acceptance.py tests\acceptance\process_only_ui_acceptance.py
```

- 缺少 `pypdf`/`pypdfium2` 或 `.NET csc.exe` 时，对应少量用例会自动跳过并在测试摘要如实提示；`boundary_acceptance.py` 会直接抽取 `caxa_helper.cs` 真实方法源码做独立编译与故障注入测试。
- Qt6 预览回归位于 `tests/test_qt_frontend.py`、`tests/test_design_tree.py` 和
  `tests/test_query_feature.py`。`test_qt_frontend.py` 需要可用的 PySide6，
  覆盖设计树展开、名称查询、结果定位和 PDF 预览切换；
  `test_query_feature.py` 覆盖只读 SQL 搜索入口和 `abort()` 取消。

### 3.1 无 CAXA 离线夹具

只读结构快照保存在私有开发仓库
`rngt713-art/caxa-drawing-tools-private`，最新快照为
`fixtures/caxa/2026-12-09/`。该快照覆盖 `DrawNo` 汇总属性为空、`drawno`
实例属性有值、中文/英文括号名称差异、同一 Part 下两个 Drawing，以及
2026-12-09 的错误导入/取消任务时间线。私有仓库校验：

```powershell
python fixtures\verify_snapshot.py
```

将快照根目录设置到
`CAXA_FIXTURE_ROOT` 后，查询页会使用 `app/caxa/fixture_bridge.py`，不会启动
`caxa_helper.exe`、读取上传账号或连接网络：

```powershell
$env:CAXA_FIXTURE_ROOT = "D:\caxa-drawing-tools-private\fixtures\caxa\2026-12-09"
python .\app\upload_main.py
```

离线模式会显示“离线夹具模式”，无需填写服务器、端口和用户名。快照应包含
`manifest.json`、Product/Part/关系/文档/版次/流程 JSONL 和合成文件模板。
私有仓库的 `fixtures/verify_snapshot.py` 会校验清单、全部文件 SHA-256 和
文件代号回退断言。

该环境适用于查询页、文件名解析、树和文档归一化、PDF 预览、Windows 文件
复制及纯 Python 回归。CAXA SDK、COM、权限、弹窗、缓存刷新、真实写入和网络
性能仍必须在公司客户端验证。快照禁止包含账号密码、DPAPI 密文、上传日志和
真实 PDF/EXB/DWG/3D 文件。

---

## 4. 工作机真机验证清单与探测脚本

在正式对外发版或修改 CAXA 写入逻辑后，需在安装有 **CAXA 协同管理 2011 客户端**的工作机上执行小批实测。

### 4.1 快捷只读探测与日志检查（PowerShell）

```powershell
# 1. 验证 helper 会话与指定 Part 的链接/挂图回读（注意替换为实际测试账号与密码）
@(
  '{"cmd":"login","server_ip":"192.168.1.28","server_port":8900,"user":"测试账号","password":"<密码>"}'
  '{"cmd":"part_info","part_id":43921}'
  '{"cmd":"part_drawings","part_id":43921,"refresh":true}'
  '{"cmd":"logout"}'
) | .\app\caxa\caxa_helper\caxa_helper.exe

# 2. 查看自动确认弹窗守卫日志
Get-Content "$env:TEMP\caxa_autoconfirmer.log" -Tail 50
```

导出的诊断包现在也包含 `logs/caxa_autoconfirmer.log`。若升版长时间停在
“执行中”，先检查其中是否有唯一窗口命中、`visible_after`、`is_foreground`
以及单选框状态，避免只凭界面现象判断。

### 4.2 核心真机验收用例表

| 编号 | 测试场景 | 关键操作与核对要点 | 预期通过标准 |
| :--- | --- | --- | --- |
| **T1** | **命名规范与工艺文档** | 拖入带中文名的 `Z03.*.pdf`、错误多字母 `ZJ03.*`、双空格 `01.*`，使用「一键规范文件名」及双击修正 | 单字母工艺文档自动裁去中文名，双空格自动规范，错误前缀标红阻断并可改号重规范 |
| **T2** | **树预检、03 系列与已有原件** | 覆盖含多台 `03` 整机（如 `HW`/`HT.HGB`/`GPZ`/`OW`/`W6`）、`04` 多整机借用及设计树已有原件 | Part 优先命中复用已有 `03`；`product_folder_index` 动态匹配正确；`04` 在 `01 通用件` 唯一归属、多 `03` 下各自借用；已有关系默认勾选 `☑ 仅升版` 不重写；预计上级列显示完整归属/借用计划，仅升版标注不写关系 |
| **T3** | **已发布拦截、追加版次与反审升版** | 混选“发布”与“设计”（含曾走过流程后反审退回“设计”的图纸），策略选 `append_iteration` | “发布”图报错拦截并阻断自动流程；“设计”图（含反审）自动确认弹窗选定“追加新的版次”并刷新回读验证 `iterator_no` 递增 |
| **T4** | **独立发起流程与待核实恢复** | 模拟/筛选仅确认上传与关系的记录，或制造 `OP_PENDING` 后使用「核实待定结果」与「发起审核打印」 | 核实窗口不需手填内部 ID，后台自动回读证据或批确认未写入；独立「发起审核打印」不重传 PDF 仅补发关联 `1002+1003` 文档的流程 |
| **T5** | **仅限本批新建借用原地撤回** *(新增)* | 同批上传并新建一条借用到错误 `03` 整机，**未发流程前**右键选择「撤回 CAXA 借用（仅限本批）…」；另验证已有借用、`reference=False` 归属及已发流程后右键行为 | 仅本批新建 `borrow` 边允许撤回，写前按 `parent_id` 回读且服务端校验 `require_reference=true`；撤回后 CAXA 中该借用边消失而父子 Part/图纸均完好；历史借用、归属边及已发流程任务不可撤回 |
| **T6** | **弹窗边界与空密码/依赖 PATH** | 清空密码登录未设密测试账号；上传期间手工在 CAXA 客户端开启其他无关弹窗 | 空密码可保存并登录；无关人工弹窗与缺失 EAP PATH 机器均不发生误点或 `0x8007007E` |
| **T7** | **只读图纸查询与预览** | 查询 `03` 整机、`04` 组件和 `01` 子件；粘贴带中文名文件名；输入 `01.21.01.SFD2-17` 做前缀查询；右键和 `Ctrl+C` 复制图纸 | 文件名自动提取图号；多个命中显示名称/代号选择表；点击其他 Part 后切换文档并显示属性；剪贴板含真实 `CF_HDROP` 文件，可在资源管理器粘贴；PDF 可逐页预览并测试旋转、缩放和拖拽 |

### 4.3 Qt6 上传与查询端验收

Qt6 正式上传端在 T7 基础上追加以下检查：

1. 分别输入完整图号、图号前缀、纯中文名称和名称片段；确认
   `IdentityNo` 和 Part 名称都参与子串匹配。
2. 输入 `01.10`、`压缩机机头`、`排气组件`、`防爆箱`，确认图号完全匹配优先于
   名称包含匹配，结果表可选择后继续查询。
3. 启动一个慢查询后点击“取消”，确认当前 helper 被终止、输入立即恢复，随后可
   直接重新查询且无需重启应用。
4. 展开 `01.10` 的 481 个直接子项，确认 SQL 路径约百毫秒内返回；禁用或破坏
   只读数据库路径后，确认自动回退 EAP 40 项分页且仍可在前台取消。
5. 验证 ProductFolder、Product、根 Part 和子项逐级展开；重新打开应用后先显示
   SQLite 缓存，再后台刷新。
6. 从查询结果右键“定位到设计树位置”，分别验证目录、产品、根 Part、归属子项和
   借用子项；定位失败不得清空既有缓存。
7. 确认查询页只执行代码内固定 `SELECT`。上传、创建、删除、解除挂接和流程写入
   仍必须走 EAP SDK；不得新增任意 SQL 输入、表名参数或数据库账号配置。
8. 在来源零件“工艺文档”页签用 `Ctrl` / `Shift` 多选文档，右键“借用”；
   切换到设计树中的 `02.*` 半成品或 `03.*` 整机，进入其“工艺文档”页签
   右键“粘贴”。
9. 确认目标整机出现全部选中文档且文件未复制/移动；重复粘贴只返回“已存在”，
   目标已有 `Reference=False` 归属关系时应阻止。确认没有借用内容时菜单不显示
   “粘贴”；归属文档显示绿色、借用文档显示橙色，与设计树关系色一致。
10. 上传页不添加任何 PDF，只使用“借用已有零件”建立一条既存 Part 间的借用
    计划，然后点击“开始上传”；确认仅执行关系写入，不上传、升版或新建图纸/Part。
11. 打包导出关闭后重新打开，确认回填上次目录；构造同图号多条记录，分别验证
    “只导出最新版本”开启时仅保留一条、关闭时按原规则全部导出。

### 4.4 统一 Part 上下文与设计树解析验收（重构后）

| 编号 | 场景 | 预期 |
| :--- | --- | --- |
| **U0** | 查询页、上传页同时使用公共解析/定位接口 | 公共模块不反向依赖任一页面；页面只消费领域结果；内部 SQL、缓存和去重调整不要求修改页面契约 |
| **U1** | 从查询设计树点击无缓存 Part | 图号/名称/Object ID 立即显示；属性和文档分阶段补齐，不先等待文档下载 |
| **U2** | 顶部搜索完整图号、名称片段、多候选 | 唯一结果进入同一 `PartContext`；多候选先人工选择；重复图号阻止 |
| **U3** | 查询结果“定位到设计树” | 与上传页对同一 Part 得到完全相同的 `design_path` 和节点 |
| **U4** | 上传页搜索框定位、上传行定位 | 复用相同缓存和解析器，不重复客户端父链/根零件编排 |
| **U5** | 构造 SQL 失败、父链不唯一、借用分支重复 | 按统一规则回退或阻止；不得选中借用路径或猜测短目录 |
| **U6** | 上一 Part 正在补文件大小，立即点击另一 Part | 新导航不被旧下载阻塞，旧大小任务可取消 |
| **U7** | 连续快速切换 Part/账号 | 旧线程和旧回包不能覆盖当前选择；账号间缓存不串用 |
| **U8** | 已知 `part_id` 点击 Part | 不调用 `search_parts_sql`、EAP `query_parts` 或 `query_part_navigation`；只按 ID 读取所需 section |
| **U9** | Product 有多个有效 ProductFolder，或 Part 有多个 owner 父级 | 显式 hint 命中时可定位；否则返回 `AMBIGUOUS` 并保留候选，不取第一个 |
| **U10** | 从借用子项定位，或同一 Part 同时有 owner/borrow 节点 | `borrow_display` 必须匹配指定 parent/link 且为 `reference=True`；owner 路径不经过借用边 |
| **U11** | SQL 成功返回空、SQL/EAP 全部失败、分页中断 | 分别得到 `EMPTY`、`ERROR`、`PARTIAL`；空列表不能覆盖失败语义 |
| **U12** | 旧请求在新请求之后完成并尝试写缓存 | cache `write_seq` 拒绝旧写入；旧 UI 回包不能覆盖当前选择 |
| **U13** | helper `ok=false`、`ok=true+errors`、complete=false | 分别映射为 `ERROR`、`PARTIAL/ERROR`、`PARTIAL`；不能退化成空列表 |
| **U14** | `reference` 输入 false/true、0/1、字符串、null、DBNull、未知值 | 三态严格解析；UNKNOWN 具 warning 且使路径 INCOMPLETE |
| **U15** | 同一 parent-child 有两条不同 link，分页顺序互换或同页重放 | 每条边始终映射到相同稳定 node ID，重放不覆盖另一条关系 |
| **U16** | children generation A 先开始、B 后开始并在 A 前完成 | A 的页提交被拒绝；不同 generation 的页不能拼接，失败刷新保留旧 active snapshot |
| **U17** | basic 与 basic+documents 并发，其中一个 waiter 取消 | basic 只读取一次；取消只解除自己的 waiter，不影响另一个订阅者 |
| **U18** | fresh 命中、stale 展示后刷新失败、账号切换 | stale 可展示但明确标记；刷新失败保留旧快照；账号切换后旧结果不能写入 |
| **U19** | 上传锚点仅由 stale 缓存构成或 scope 不匹配 | 必须当前会话重新验证 Part/Folder/owner 证据；失败时阻止生成可执行锚点 |
| **U20** | helper 内部 ProductFolder 索引局部失败或会话重建 | 索引返回 build time/errors/session generation；无法证明目标未受影响时返回 INCOMPLETE |
| **U21** | 重构后运行 Tk 查询页（`app/query_view.py`）与 `FixtureBridge` 离线夹具 | Tk 公共调用保留同名与相同语义并跑通 Tk 验收；`FixtureBridge` 同步支持新命令/envelope/三态 `reference` 且离线回归全绿 |
| **U22** | 只读查询触发 `"行为传播执行被终止"` | helper 关闭并重建进程后仅单次只读重试，`session_generation` 递增并失效旧会话索引；写命令不重试 |
| **U23** | `part_parents_sql` 返回父信息但 edge child identity/name 为空 | 路径骨架使用 owner-chain chain_nodes 回填，所有中间/目标节点显示真实图号名称，不出现 `(未命名)` |
| **U24** | 设计树已有 Product 节点，搜索结果需要定位 | 按 product_id 复用 SQLite Product+父目录，不调用全量 product_folder_paths；stale 展示可完成，上传锚点/显式刷新仍强制实时校验 |
| **U25** | 现场 `01.62.15.1690` 搜索定位性能 | 登录后搜索约 60ms、context 约 100ms、Locator 约 20ms；完整链显示 `01.62 标准件 → 01.62.15 全螺纹螺柱 → 01.62.15.1690 全螺纹螺柱` |
| **U26** | 从查询结果或上传行定位到路径骨架中的 Part/文档变更 | 定位后逐级补齐路径上所有 ProductFolder/Product/Part 的直接子项并保持目标选中；父级补载结果不含目标时中止缓存换代并保留旧骨架 |
| **U27** | 空/部分设计树缓存中定位 Product 根零件下的 Part，含 `NA系列` 这类顶层单段 canonical 路径 | 直接使用 Product 自身关系返回的 canonical folder membership，不调用全量 `product_folder_paths`；用户手输的短目录名仍不得直接当唯一路径；随后逐级加载路径，目标出现后无需手动刷新 |
| **U28** | 搜索结果已取得 PartContext 后点击定位 | 同一 `part_id` 直接复用 Product、owner chain、root edge 和 canonical folder；Locator 不再调用搜索、父链、Product 或目录查询，只补齐缺失层级的直接子项 |
| **U29** | 缓存已有目录列表但 helper 会话刚启动，首次展开 `OF系列` 等 ProductFolder | 预热同时建立 `path → folder 对象` 映射；展开时直接枚举 `RelatedProducts`，不再递归查找全部根目录，稳定耗时目标小于 20ms |
| **U30** | 搜索 `V1` 得到 366 项，目标位于第 295 项 | 多结果窗口按 100 项分页，可翻到第 3 页找到 `01.21.01.V1-01`；超过 500 项明确提示结果未完整 |
| **U31** | 03 整机 Part、Product identity、精确名称均不存在，用户已填写系列产品名称 | 预检返回 `requires_product_name=false`、目录已确认、Product/Part 待创建；不得调用全量 `list_products`；定位直接落在目标 ProductFolder |
| **U32** | 预检成功后上传页连接控件为空，或临时预检对象丢失 | 定位和上传复用预检成功时的已验证连接/清单状态；账号或服务器发生新输入时旧快照立即失效 |
| **U33** | 查询页“为此图纸升版”，旧 Drawing 预读命中或漏匹配 | helper 使用 `append_iteration` 自动确认导入文件框和重复对象框；用户明确选择升版时允许重复框追加新版次，新图上传仍禁止自动追加 |

---

## 5. 正式发版流程

**仅在工作机真机小批验收全部通过后**执行以下步骤：

> 正式版分发基线：现场测试数周并完成缺陷收敛后，由 onefile 切换为
> **Authenticode 签名 + onedir 安装包**。当前预览阶段继续使用 onefile；
> `_MEI` 临时目录清理警告暂作为已知退出时序问题，不在预览阶段单独修复。

1. 同步更新仓库根目录 [`VERSION`](../VERSION) 与 [`app/version.py`](../app/version.py) 为目标语义化版本号 `X.Y.Z`。
2. 在纯净工作树提交改动，确认未夹带 `vendor/`、本地配置或测试缓存，打 annotated tag `vX.Y.Z`。
3. 在具备有效 `vendor/caxa-2011r3/`（或真机 CAXA 引用）的环境下执行 `.\build_all.ps1 -All -Force` 生成最终 `图纸上传助手.exe`，记录其 SHA-256。
4. 推送 commit 与 tag 到远端公开仓库，创建 GitHub Release，上传核心资产 `图纸上传助手.exe`（或与兼容规则匹配的最新稳定命名）与版本说明，确保 GitHub API 返回资产的 `sha256:` digest 以供现场端自动覆盖更新使用。
