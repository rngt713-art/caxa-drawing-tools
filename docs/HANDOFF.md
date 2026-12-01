# 项目交接记录（HANDOFF）

**状态**：正式版本为 **`v1.3.3`**，GitHub Release 已发布。Release 目标远端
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

> 继续改代码、重构或处理外部评审前，请先读 [`BUSINESS_REQUIREMENTS.md`](BUSINESS_REQUIREMENTS.md)、[`IMPLEMENTATION.md`](IMPLEMENTATION.md)，涉及 helper/CAXA 接口时加读 [`CAXA_INTERNALS.md`](CAXA_INTERNALS.md)。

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
   - 将原 16 份交叉重复文档整合重写为 7 份专题活跃文档，并将历史过程文档移入 [`docs/archive/`](archive/) 保留追溯。
4. **2026-11-30 借用撤回边界补强**：
   - 任务锁忙碌或已有待核实操作时只阻止撤回并保留撤回入口，不再误改关系状态；
   - 重新加载原始清单时读取 `OP_UNLINKED` 墓碑，已撤回借用不会自动复活；
   - 原地撤回仍标记为测试功能，README 已要求上传前先预检并核对关系；
   - 按用户要求未提升版本号，未重跑全量测试；定向回归 52 项通过
     （8 项撤回核心、2 项 UI 逻辑、42 项真实 Tk UI）。
5. **2026-11-30 图纸查询页**：
   - 已新增 helper 只读聚合、完整文档属性、显式版本下载、流程反查和
     ProductPartLink 兜底命令；
   - 已新增独立 `CaxaQueryService`、有限关系树、分类文档表、PDF 第一页预览、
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
仍按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4 与
[`VALIDATION.md`](VALIDATION.md) §3 完成小批真机复核：

1. 重点验证 **T5（仅限本批新建借用原地撤回）**、**T3（重复图号 UIA 弹窗与版次刷新回读）** 与 **T4（待核实自动恢复及独立发起流程）**。
2. 确认真机小批无误后，再按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §5 升级 `VERSION`、`app/version.py`、打包构建最终 EXE 并发布 GitHub Release。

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
- PDF 第一页嵌入预览；EXB/DWG 及其它文件不嵌入预览，提示右键查看。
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

## 7. 2026-12-01 Qt 设计树预览

分支：`feat/qt6-frontend`

- 查询页左侧新增“设计树 / 查询结果”标签页。
- 设计树首屏只读取 ProductFolder；目录、产品、根 Part、Part 子项按展开动作
  逐级后台读取。
- 本机按账号缓存到 SQLite，再次启动先显示缓存。
- 查询结果右键新增“定位到设计树位置”。
- 新增 helper 命令 `products_in_folder` 和 `part_children`。
- 现场性能：目录 76 项约 1.6s；目录产品约 0.1s；产品根 Part 约 1.3s；
  481 个 Part 子项约 7.5s；40 项一页后第一页约 3.8s，后续每页约 0.32s。
- 当前全量单测 290 项通过；Qt 夹具 UI 5 项通过；helper x86 编译通过。
- 2026-12-01 修复名称查询：Part 图号/名称同时子串匹配；纯中文不再递归扫描
  全产品树。查询期间按钮切换为“取消”，可终止当前 helper 进程。
