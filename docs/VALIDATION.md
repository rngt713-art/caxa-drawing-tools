# 验证状态面板

本文只记录当前验证基线、当前构建指纹、现场状态和待验收入口。按日期累计的
历史验证、重构施工记录和旧构建结果已归档至
[`archive/refactor/2026-12-11_validation_history.md`](archive/refactor/2026-12-11_validation_history.md)。

## 1. 当前验证基线

截至 2026-12-17：

| 检查 | 当前结果 |
| --- | --- |
| Python 字节码编译 | `python -m compileall -q app tests` 通过 |
| 全量单元测试 | `python -m unittest discover -s tests -p "test_*.py"`：`477` 项通过，`skipped=2` |
| 独立验收 | `19` 项通过 |
| 边界/C# 源码验收 | `9` 项通过 |
| 真实 Tk UI 验收 | `49` 项通过 |
| 仅工艺文档 Tk UI 验收 | `2` 项通过 |
| 外部验收合计 | `79` 项通过 |
| Git 空白/补丁检查 | `git diff --check` 通过 |
| Qt6 启动 | 离屏 `MainWindow` 成功加载“上传 / 图纸查询”双页签并通过启动冒烟 |

本轮文档治理还会执行 Markdown 相对链接和过期口径检查；结果记录在本文末。

## 2. 当前构建指纹

正式发布为 `v1.4.1`：

| 工件 | SHA-256 |
| --- | --- |
| `dist/图纸上传助手.exe`（Qt6 正式上传端） | `24b5f2a5e1b7bf2d15b97d4e1b7a5a62ae1c6bd54e2d6efbf0fd21b3d29f60c5` |
| `dist/图纸识别助手.exe` | `0681c911090c35102f2da047d2e09948e72be37dc2ae52e3d0a980386e36107e` |

当前正式构建：

| 工件 | SHA-256 | 说明 |
| --- | --- | --- |
| `app/caxa/caxa_helper/*.cs`（6 文件聚合） | `528ff2e6ef73a246d769a8c209b9e434027e7cad3ee4354840ad2579c053d9c6` | Core / Product-Part / SQL-Read / Write-Workflow / Link-Program / DialogGuard 聚合指纹 |
| `app/caxa/caxa_helper/caxa_helper.exe` | `4328de44ad2f9a47866aec99bef9558086146cc7cb6734cd6471c2c49b5c26d4` | 当前 x86 helper（6 个 partial class 文件重新编译） |
| `outputs/release-v1.4.1/CAXA-Drawing-Uploader-v1.4.1.exe` | `24b5f2a5e1b7bf2d15b97d4e1b7a5a62ae1c6bd54e2d6efbf0fd21b3d29f60c5` | 正式 Release 版本化上传端（内嵌 helper） |
| `outputs/release-v1.4.1/CAXA-Drawing-Uploader.exe` | `24b5f2a5e1b7bf2d15b97d4e1b7a5a62ae1c6bd54e2d6efbf0fd21b3d29f60c5` | 自动更新稳定资产名（同版本化 EXE） |

当前 `main` 已合并 `feat/qt6-frontend`，正式上传端使用 `app/qt_main.py` 构建；
代码包含 Qt6 上传/查询、多页 PDF 预览与导出、Product 目录窄解析、Part 关系
窄查询、预检父级锚点复用、“已有原件仅升版与已有关系区分”、F-01～F-08
架构治理以及 F-06/F-07/F-09 结构拆分。正式 `v1.4.1` 已重新构建并通过实际图纸
小批测试。

## 3. 当前现场状态

| 模块 / 功能 | 当前状态 | 证据或下一步 |
| --- | --- | --- |
| 查询页 Part 搜索 | **本机真实 CAXA 只读通过** | `V1` 返回 `366` 项，目标位于第 `295` 项，可在第 3 页选择 |
| 借用子项搜索结果定位 | **本机真实 CAXA 只读通过** | `03.NA.050200-T01` 下 5 个借用子项在无特殊上下文时均通过公共重解析定位 |
| 空缓存设计树定位 | **本机真实 CAXA 只读通过** | 目录预热后目标查询约 `0.77–0.80s`；不再触发全库 ProductFolder path 扫描 |
| 定位后父级兄弟集合 | **本机真实 CAXA 只读通过** | 路径上各级补全为 `complete`，目标选中与滚动位置保持 |
| ProductFolder 展开 | **本机真实 CAXA 只读通过** | 目录索引完成后 `10–17ms`；索引预热约 `2s` |
| Locator 上下文复用 | **本机真实 CAXA 只读通过** | 完整 `PartContext` 定位约 `6.7ms`，数据库命令数为 `0` |
| Product 目录路径解析 | **离线通过，待工作机只读复测** | `product_folder_paths` 只读取目标 `RelatedProductFolders()`，不扫描目录内全部 Product |
| 单边 Part 关系核验 | **离线通过，待工作机写测** | `find_part_relation` 通过子件侧 EAP 查询确认 exists/reference；旧 helper 兼容回退 `part_info` |
| 预检父级锚点复用 | **本机真实 CAXA 只读通过** | `04.13.V132-01` 从设计树缓存解析到 `04.13 / 14369` 约 `0.115s`，上传将按 Part ID 复核 |
| 查询取消与会话重建 | **离线通过，待现场回归** | 验证普通切换只取消请求；关闭/重建会话才终止 helper |
| 跨账号缓存隔离 | **离线通过，待现场回归** | 账号、缓存路径和 `session_generation` 不匹配时拒绝提交 |
| 上传现网锚点复核 | **离线通过，待业务小批写测** | 进入写入前重新验证 Part、Product、Folder 和现有文档；失败即阻断 |
| 已有原件仅升版与已有关系区分 | **离线通过，待工作机复测** | 预检观察字段合并回 UI/清单；上传先实时复核关系再算默认值；仅升版直接挂既有 Part，不解析或写入关系；已有 `own` 不再被强制改写成 `borrow` |
| 既有不规范图号单文档升版 | **离线通过，待真机复测** | `Z01` 等既有文档可由查询页定位并直接追加版次；普通新上传仍阻止 |
| 上传计划 overlay | **离线通过，待现场验收** | 计划节点和关系不得写入基础设计树缓存 |
| 业务小批上传、关系与流程 | **待工作机验收** | 必须按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) 安排真实写测，待核实任务禁止重传 |

## 4. 当前验收入口

查询和设计树在现场按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4.4 的
`U0–U33` 执行。重点包括：

1. 连续切换 Part、目录、搜索结果和左右设计树，不出现旧结果覆盖新选择；
2. 查询中取消后立即重查，且只关闭必要的请求或会话；
3. 空 SQLite 缓存、短目录名、同名产品和多路径候选；
4. 查询结果分页、500 项截断提示和完整图号直达；
5. 上传锚点在当前会话重新验证，账号切换后不复用旧锚点；
6. helper 瞬态错误重建后，旧缓存、旧 single-flight 和旧 UI 回包全部失效；
7. 下载文件大小和后台预热不阻塞 basic、documents、Locator 和 children。

## 5. 历史验证入口

- 2026-12-11 文档治理前的完整验证面板：
  [`archive/refactor/2026-12-11_validation_history.md`](archive/refactor/2026-12-11_validation_history.md)
- 2026-12-11 文档治理前的完整交接记录：
  [`archive/refactor/2026-12-11_handoff_history.md`](archive/refactor/2026-12-11_handoff_history.md)
- 重构过程、评审和提交区间索引：
  [`archive/refactor/README.md`](archive/refactor/README.md)
- 早期正式版的按日期验证记录：
  [`archive/VALIDATION_20261106.md`](archive/VALIDATION_20261106.md)
- 阶段性能与历史现场修复：
  [`archive/FIXES_AND_PERFORMANCE_20261113.md`](archive/FIXES_AND_PERFORMANCE_20261113.md)

## 6. 文档治理验证

2026-12-11 的文档重构已完成以下检查：

- `git diff --check` 通过；
- 11 份受影响或新建文档中的 `187` 个相对链接全部存在；
- 活跃文档中已无要求按旧施工顺序继续整体重写、或宣称旧授权仍有效的表述；
- 文档治理阶段未修改运行代码或 helper；随后完成的定位修复与 preview.46
  构建单独记录在 §7。

2026-12-14 最终复核：40 份 Markdown 文档中的 `195` 个相对链接全部存在；
活跃文档已清除施工阶段沿用旧表述，以及派生缓存不经迁移调整表结构、无需兼容
路径的残留口径。

## 7. 2026-12-11 借用子项定位修复

诊断包里没有保存最后一次定位的父件/子件参数，因此先按当时的真实操作顺序做
了无缓存重放。搜索阶段加载父件 `03.NA.050200-T01` 的 5 个借用子项；随后
Locator 通过普通路径重新解析父件时返回 `NOT_FOUND`。记录显示：

- 搜索阶段的 `part_children_sql` 返回 5 条，目标
  `child_id=30213 / link_id=60503` 存在；
- Locator 在匹配借用边之前，父件 owner 路径重解析已经失败，因此没有再发起
  子项查询；
- 失败后单独再查同一父件，仍返回同样的 5 条；同一参数连续查询 10 次，
  结果指纹和条数完全一致。

因此根因不是“服务器两次返回不同”，也不是缓存里缺少子件。普通重解析已经取得
Product `1394`、root edge `1394 → 32799` 和 canonical folder `NA系列`；失败
发生在 Top 级单段路径被错误地视为“不足以证明 membership”，导致 stale/partial
根中缺少 `NA系列` 节点时直接返回 `NOT_FOUND`，借用边匹配没有执行。

公共重解析路径也同步修正：`92c8674` 刻意保留 stale 快照，避免展示定位同步
重建全量 ProductFolder 索引，这一点继续保留；问题在于 `26bd751` 把
`membership_verified` 限定为路径必须包含 `/`。实际 helper 的
`CanonicalProductFolderPaths()` 已经证明 Product 所属目录，顶层 `NA系列`
同样属于 canonical membership。因此现在只放开 Product 关系返回的 canonical
路径，用户自行输入的短目录名仍不会直接查询或静默消歧。显式刷新和上传锚点仍按
原设计强制实时校验。

验证：

- 新增“顶层 canonical folder 可在空/部分设计树中重解析”回归；
- 回归把目标 ProductFolder 的实时 products 读取设为失败，确认公共重解析不再
  依赖目录节点已经物化；
- 回归新增顶层单段 canonical folder 的重解析成功路径，并继续断言用户手输短
  folder hint 不会被直接查询；
- 全量单元测试 `441` 项通过（`skipped=2`）；
- 4 套外部验收 `79` 项全部通过；
- preview.46 已构建并通过 12 秒启动冒烟；
- 本机真实 CAXA 只读验证 `03.NA.050200-T01` 下 5 个借用子项全部
  `RESOLVED`。

## 8. 2026-12-11 预检有界复核与计划定位修复

诊断包显示，首次预检已命中目录 `03.HT.HSG10-37 → HT合同特殊`，但填写系列
产品名称后再次预检会加载 `1727` 个 Product。根因是精确 Part、Product
identity、名称和目录均未命中后，代码仍把全量 Product 索引当作必要的否定证据。

现在产品名称明确视为“拟创建名称”：

- 精确 Part、Product identity 和 `name + ProductFolder` 查完即结束；
- 均未命中且目录存在时返回 `requires_product_name=false`；
- Product/Part 标记为待创建，不再调用 `list_products`；
- 全量根零件反查只保留给已有 Part、Product identity 异常的兼容上传场景。

预检结果同时写回清单项的 Product/Part/Folder 状态，即使临时预检对象丢失，
定位仍可直接落到已确认 ProductFolder。

当时还尝试增加“预检 settings 会话内快照，控件为空时回退”的连接修复。该假设
已被 2026-12-14 的诊断推翻，相关快照逻辑和测试已撤销；真实原因见 §10。

真实验收：

- 任务 `T20261211164122-288d63` 已完成；
- Product：`2056 / 03.HT.HSG10-37 / HSG10-37`，目录 `HT合同特殊`；
- 整机 Part：`44808 / 03.HT.HSG10-37`；
- 工艺文档：`15477 / P03.HT.HSG10-37.pdf / CappDocument / a.1`；
- “审核打印”流程：`16517`，状态“运行中”；
- 独立只读回读确认 ProductFolder、Part、文档和流程关系均存在；
- 创建完成后同目标预检约 `3.9s`；
- 回归覆盖新品名未命中时不触发全量 `list_products`；
- 当时全量单元测试 `439` 项通过（`skipped=2`），4 套外部验收 `79` 项通过；
- 当时 preview.45 已构建并通过 12 秒启动冒烟。

查询页主搜索和设计树逻辑没有修改。用户已完成查询页真机测试，除“借用粘贴”
外，其余功能均通过；“为此图纸升版”已成功升版，但发现两个 CAXA 弹窗未自动
处理，该问题记录在下节并已修复，仍需用 preview.46 真机复测。

## 9. 2026-12-14 单图升版弹窗自动确认修复

本机 `caxa_autoconfirmer.log` 在 `2026-12-14 14:45:49` 记录重复对象框：

```text
skip scope_denied(... upload=True,auto=False,allow_dup=False)
```

代码核查确认单图升版向 `upload_bundle()` 传入的是旧值
`auto_confirm="yes"`，而 helper 仅在 `auto_confirm="append_iteration"` 时启用
自动确认。因此“导入文件确认”和“重复对象”两个弹窗都不会被处理。

修复：

- 单图升版改为 `auto_confirm="append_iteration"`；
- `QtUpgradeDrawingDialog` 生成清单项时写入 `explicit_upgrade=True`；
- 上传器即使旧 Drawing 预读漏匹配，也把用户明确选择的升版意图作为允许重复框
  追加新版次的证据；
- 普通新图上传仍禁止自动追加版次；
- 组件、整机图纸、02/03 工艺文档的所有 `attach_file()` 分支均传递显式升版意图。

验证：

- 新增“预读漏匹配但显式单图升版仍允许 duplicate append”回归；
- 新增“单图升版向 worker 传入 append_iteration auto-confirm”Qt 回归；
- 定向 `66 + 17 + 9` 项测试通过；
- 全量 `441` 项单测、4 套外部验收 `79` 项通过；
- preview.46 已构建并通过 12 秒启动冒烟；
- “为此图纸升版”仍需用 preview.46 做一次真机弹窗回归。

## 10. 2026-12-14 上传锚点复核连接参数映射修复

现场截图中所有连接字段均已填写，预检日志也确认成功连接
`192.168.1.28:8900`，但点击上传后仍出现
`QueryServiceError: 请填写 CAXA 服务器地址`。诊断包中的配置快照同样包含完整
服务器、端口、用户名和加密密码，上传日志停在预检完成之后，没有进入 CAXA 写入。

根因是两套 settings schema 在边界处混用：

- 预检和上传任务使用 `ip / port / user / password`；
- 只读查询服务使用 `server_ip / server_port / user / password`；
- 上传锚点复核把上传 settings 直接交给 `CaxaQueryService.connect()`，导致
  `server_ip` 被读成空值。

修复：

- 在 `upload_ui_logic.query_connection_settings()` 集中完成 schema 映射；
- 上传锚点准备和 `service.connect()` 使用同一份映射结果；
- 撤销周五新增的 `_last_precheck_settings` 快照及空控件回退逻辑；
- 新增“上传锚点复核收到 `server_ip/server_port`”回归。

验证：

- 定向 Qt 回归 `18` 项通过；
- 全量单元测试 `442` 项通过（`skipped=2`）；
- 4 套外部验收 `79` 项通过；
- preview.47 已构建并通过 12 秒离屏启动冒烟；
- 需在工作机用 preview.47 复测“预检完成后开始上传”。

## 11. 2026-12-14 大父级挂接查重线性慢退化优化（O(1) 子件侧 EAP 查询）

`CAXA-诊断包-20261214_165814.zip`（任务 `T20261214165156-a93a8c`，12 张有效图总耗时 `4m09s`）证实：

- 12 张 PDF 上传（`attach_complete`）合计仅 `34.5s`，6 条借用建链与最终回读仅 `3s`；
- 真正占用 **`199.2s`**（占整批 `249s` 的 80%）的是第 7~12 张新建 `04.*` 组件挂接大父级阶段：`04.06`（322 子项，`18.4s`）、`04.08`（463 子项，`27.1s`）、`04.10`（452 子项，`27.3s`）、`04.13`（1,164 子项，`67.2s`）、`04.19`（`19.6s`）、`04.22`（`39.6s`），均摊约 **`58 ms/子件`**。
- 根因是 `app/caxa/caxa_helper/caxa_helper.cs::CmdLinkPartCore` 建链前及 `LinkSubPart` 异常恢复时无条件调用 `FindPart2PartChild()`，遍历并解析 `parent.Children(null)` 的全部历史子项。

修复：

- 在 `caxa_helper.cs` 新增 `TryFindPart2PartLinkByChildQuery()`，保持 100% 权威 EAP 只读路径（不走 `WITH (NOLOCK)` SQL），改为通过 `ObjectStore.NewQuery()` 按 `QueriedClassID = 1037`、`QueryRoleB`（`SubAssemblyPart` = `child.IdentityNo`）从子件侧查询关系，严格核验 `RoleAObject.ObjectId == parentId && RoleBObject.ObjectId == childId` 与 `reference`；
- 遇到 `RoleAObject` / `RoleBObject` 不可读时同样 fail-closed 抛出 `unreadable Part2Part endpoint` 返回 `uncertain` 阻断重复建链；仅当子件查询不可用或字段无法解析时回退 `FindPart2PartChild()`；
- 使用 `build_helper.ps1 -Force` 重新编译 `caxa_helper.exe`。

验证：

- `tests/test_helper_link_readback.py` 新增 `test_child_query_avoids_parent_children_enumeration`（覆盖子件侧确认不存在、`existing=true` 复用、`LinkSubPart` 异常恢复、`RoleAObject==null` 返回 `uncertain` 且断言 `Parent.ChildrenCalls == 0`）；
- `test_helper_*.py` 27 项通过；`compileall` 通过；全量单元测试 `443` 项通过（`skipped=2`）；4 套外部验收 `79` 项全部通过（独立 `19`、边界/C# `9`、真实 Tk UI `49`、纯工艺 `2`）；
- preview.48 已构建，需在工作机验证 `04.*` 大父级挂接一批图的耗时下降效果。

## 12. 2026-12-15 既有不规范图号单文档升版

现场历史数据中存在 `Z01` 等在旧命名规则下留下的 CAXA 文档。普通新上传继续按
现行图号规则阻止，但查询页需要允许对已经存在的具体文档执行“为此图纸升版”。

架构处理：

- 不新增独立写入管道；查询页只产生带 `target_part_id` 的显式单文档升级请求；
- `QtUpgradeDrawingDialog` 生成
  `explicit_upgrade + existing_original + single_document_upgrade` 上下文；
- `drawing_bundle.item_problems()` 只在该完整上下文成立时放宽历史图号格式，
  普通上传包仍返回“图号格式无效”；
- `CaxaUploader.upload_item()` 仍走同一暂存、journal、重复版次确认和写后回读
  链路，但直接对已确认 Part ID 调用 `attach_file()`，不创建 Part、不改目录、
  关系或物料编码；
- `collect_machine_targets()` 忽略显式单文档升级，避免预创建任何 Product/Part。

验证：

- 新增普通 `Z01` 新建被阻止、显式既有文档升版被允许的 bundle 回归；
- 新增查询页历史图号升版入口和请求上下文回归；
- 新增升版对话框 `Z01` 清单项回归；
- 新增上传器使用 `target_part_id` 直接升版且不调用查询/创建 Part 的回归；
- 全量单元测试 `447` 项通过（`skipped=2`）；
- 4 套外部验收 `79` 项通过；
- preview.48 已构建并通过 12 秒离屏启动冒烟。

## 13. 2026-12-15 全量扫描收口：目标 Product 目录与单边关系窄查询

针对 2026-12-15 架构审计确认的两类热路径宽枚举完成收口：

- `product_folder_paths` 不再调用 `EnsureProductFolderPaths` 遍历每个目录的
  `RelatedProducts`，改为复用 helper 目录骨架索引和目标 Product 的
  `CanonicalProductFolderPaths()` / `RelatedProductFolders()`；删除旧的
  全库 Product 路径反向索引构建代码。
- `CmdFindProductFolder` 对 canonical 路径优先复用已缓存的 folder ID 和
  `IEAPProductFolderEntity`，只有短名称或非规范输入才执行递归兼容查找。
- helper 新增只读 `find_part_relation`（`part_relation_v1`）：按
  `parent_id + child_id` 走子件侧 `Part2PartLink(1037)` EAP 查询，返回
  `exists`、三态 `reference`、`link_id` 和 `link_class_id`；仅当子件查询接口
  不可用时回退父级枚举，不可读端点保持 fail-closed。
- 上传预检、`link_relation()` 写入前后核对、`verify_relation_pairs()` 最终
  回读和 `_verify_cached_relation()` 优先使用 `find_part_relation`；旧 helper
  或缺少契约标记的测试桥仍兼容回退 `part_info`。
- `verify_cached_part()` 改用 `part_basic_by_id`，不再为单个 Part 身份确认
  调用会枚举完整子项和关联的 `part_info`。
- `ensure_machine()` 上传阶段改用 `allow_full_index=False`；若仍需创建
  Product，只允许对已知系列目录执行有界的 `find_product_in_folder()`，
  不再回落到全量 `list_products`。
- `find_part_relation` 已登记 `bridge.READ_COMMANDS`，并同步到
  `FixtureBridge`、C# 离线夹具和关系读回回归。

验证：

- 新增 Product 目录窄解析、目录缓存复用、单边关系窄查询、窄查询失败阻断、
  轻量 Part 身份确认和新建 Product 不触发全量索引回归；
- 全量单元测试 `452` 项通过（`skipped=2`）；
- 4 套外部验收 `79` 项通过（独立 `19`、边界/C# `9`、真实 Tk UI `49`、
  纯工艺 `2`）；
- `python -m compileall -q app`、`git diff --check` 通过；
- helper 源码与 x86 EXE 已重编：
  - 源码 SHA-256 `0eaebb147761ccce949d3f21f273fc46d9766d6fc038cb117d22903456aab794`
  - EXE SHA-256 `4d42575f52e4a818f601c72fae45098e08ce03563e9244d41d6056026d771cb6`
- preview.49 已构建并通过 12 秒离屏启动冒烟：
  - EXE SHA-256 `c063c5607cc72dc8f0b7babe601413fd60e39a5923a29df443e8af30c2d491e2`
  - ZIP SHA-256 `9ae2c80005242a94a4381a1606ebcb3e82ea5d81550215b6641a7ca7d92ced36`

## 14. 2026-12-15 预检父级槽点传递到上传执行

现场任务 `T20261215145924-73fc3c` 中，预检和设计树已确认
`04.13.V132-01` 应在既有 `04.13` 下新建，但上传 trace 的
`explicit_parent` 为空。上传阶段重新从短图号候选解析父级，
`query_parts("04.13")` 现场冷态耗时约 `64.7s`，而真正 PDF helper
挂接仅约 `3.2s`。

根因是预检 placement 只用于展示，未形成上传执行锚点：

- 自动图号关系只会在父级也属于本批时生成，既有 `04.13` 不在本批；
- 设计树 overlay 能显示计划位置，但 item 快照没有父级 Part ID；
- `upload_bundle` 只能看到空 `parent_code`，于是重新调用
  `resolve_parent_part()`。

修复：

- 预检新增 `resolve_planned_parent_anchors()`：按最近图号候选从设计树缓存
  查父级 Part，并用 `part_basic_by_id` 做 live identity 复核；
- 将 `planned_parent_code`、`planned_parent_part_id`、父级名称和来源写入
  item，随上传快照持久化；
- 设计树和上传清单优先使用同一 planned parent 字段生成 overlay；
- `upload_item()` 增加 `explicit_parent_id`，`resolve_parent_part()` 对已确认
  Part ID 只做身份复核，不再调用短图号 `query_parts`；
- 预检锚点失效时以 `resolve_parent_anchor` 阻断，不静默重新选父级；
- item 被人工修改或预检计划父级发生变化时清除旧锚点，要求重新预检。

验证：

- 本机真实 CAXA 只读探针：
  `04.13.V132-01 -> 04.13 / 14369`，缓存父级解析与 live 复核合计约
  `0.115s`，未调用 `query_parts("04.13")`；
- 新增设计树 planned overlay、预检缓存父级解析、Part ID 直接解析和
  `upload_bundle` 透传回归；
- 全量单元测试 `456` 项通过（`skipped=2`）；
- preview.50 已构建并通过 12 秒离屏启动冒烟：
  - EXE SHA-256 `3412dc79e52d0b6ff3a4a7ecb18d303235cb696b2ef05aa0852cdbdc545b692d`
  - ZIP SHA-256 `ac05aa452825056c18013d317c3d6ab8526de9d12004a08dc3bb3a0b5fa8cfc0`

## 15. 2026-12-15 P0/P1 架构审查遗留项修复与 AST 守卫（F-01 至 F-05）

依据 [`2026-12-15_Caxa_Qt6_架构审查与分级修复排期_校正版.md`](archive/review/2026-12-15_Caxa_Qt6_架构审查与分级修复排期_校正版.md)，完成 P0/P1 全部 5 项遗留问题修复（`caxa_helper.cs` 与 `TaskJournal` 持久化等级均未改动）：

- **F-01（三态 `reference` 防退化）**：新增零依赖 [`app/reference_state.py`](../app/reference_state.py) 并在 `part_context.py` 重导出；清理 `uploader.py`、`upload_core.py`、`query_service.py`、`query_logic.py` 和 `DesignTreeCache._row_to_node()` 中的 `bool(reference)` 退化，遇到 `UNKNOWN` 时写边界（`own_part_parent_ids`、02 半成品检查、多 Product 总装件消歧）严格 fail-closed，`DesignTreeCache` 与 Qt 展示明确区分 `"未知"`（`reference=None`）。
- **F-02（取消回调与 single-flight 语义）**：`CancellationToken.on_cancel()` 返回幂等退订函数并新增 `callback_count` 观测；`_PriorityCommandGate.acquire()` 与 `PartContextResolver._resolve_single_flight()` 在 `finally` 中强制退订并释放 waiter；统一锁管理 `waiters` 与 `abandoned`，确认全部订阅者取消（`waiters == 0`）后停止后续分页/section，且后续新请求不加入已放弃条目。
- **F-03（短连接 SQLite 设置）**：`DesignTreeCache._connect()` 每次建连均显式设置 `PRAGMA synchronous=NORMAL` 和 `PRAGMA temp_store=MEMORY`；`TaskJournal` 保持默认完整落盘。
- **F-04（Qt 页面边界封堵）**：在 `DesignTreeCache` 下沉窄查询接口；`UploadDesignTreePanel` 移除 `design_tree.product_node_id` 与 `_normalize_folder_path` 穿透；`QtQueryPage.open_uploaded_version()` 统一经由 `PartContextResolver.search()` + `resolve()` 解析，移除 `service.navigate()` / `service.documents()` 兼容路径。
- **F-05（AST 架构守卫）**：新增 [`tests/test_architecture_guards.py`](../tests/test_architecture_guards.py)（纯 AST 检测并附带合成负样本自测）。

验证结果（全部在最终代码改动后执行）：

- `python -m compileall -q app tests` 与 `git diff --check` 通过；
- 全量离线单元测试 `python -m unittest discover -s tests -q`：**`477` 项通过（`skipped=2`）**；
- 4 套外部验收脚本（`tests/run_external_acceptance.py`）：**`79` 项全部通过**（`independent_acceptance.py` 19、`boundary_acceptance.py` 9、`ui_acceptance.py` 49、`process_only_ui_acceptance.py` 2）；
- Qt 离屏启动冒烟（`QT_QPA_PLATFORM=offscreen` 实例化并正常关闭 `MainWindow`）通过（`CAXA 图纸工具 v1.4.0`）。

## 16. 2026-12-16 F-06/F-07/F-08/F-09 结构拆分

- **F-06（`DesignTreeLocator`）**：`_locate_owner_from_context()` 收口为
  `_locate_owner(..., context=ctx, prefer_cache=False)` 的兼容包装；统一复用
  context 的 Product canonical folder 与 `root_edges`，保留
  `DesignTreeLocator.locate()` 唯一入口和原错误/歧义语义。文件由 1,716 行降到
  1,563 行。
- **F-07（`CaxaQueryService` 内部子服务）**：新增
  `app/query_errors.py`、`app/document_preview_service.py` 和
  `app/drawing_export_service.py`；`CaxaQueryService` 保持全部公共签名不变并
  委托 PDF 预览/页数计算和图纸包/图号清单导出，主文件降到约 2,577 行。
  `PartReadAdapter`、helper 会话与优先级闸门继续留在门面内。
- **F-08（`caxa_helper.cs` 多文件拆分）**：拆成 6 个 `partial class CaxaHelper`
  文件；`build_helper.ps1` 与 `build_all.ps1` 改为显式编译 6 文件集合并按文件名
  排序聚合源码 SHA-256；`tests/_support.py::read_helper_source()` 统一读取完整
  helper 源码。x86 重编通过：
  - helper 聚合源码 SHA-256
    `528ff2e6ef73a246d769a8c209b9e434027e7cad3ee4354840ad2579c053d9c6`
  - helper EXE SHA-256
    `4328de44ad2f9a47866aec99bef9558086146cc7cb6734cd6471c2c49b5c26d4`
- **F-09（上传计划覆盖层）**：`planned_node_id()`、
  `document_change_node_id()`、`_item_has_existing_original()` 与
  `collect_planned_tree_nodes()` 移至
  [`app/qt_ui/upload_plan_overlay.py`](../app/qt_ui/upload_plan_overlay.py)；
  `upload_design_tree.py` 保留同名导入兼容现有调用。Qt 页面状态机仍待后续拆分。

验证结果：

- `python -m unittest discover -s tests -p "test_*.py"`：`477` 项通过，`skipped=2`；
- helper 定向测试：`28` 项通过；
- 4 套外部验收：`79` 项全部通过（19 + 9 + 49 + 2）；
- x86 `build_helper.ps1 -Force` 编译成功并更新 `build/caxa_helper.json`；
- `python -m compileall -q app tests` 与 `git diff --check` 通过。

## 17. 2026-12-17 正式 v1.4.1 构建与发布

- 实际图纸小批测试由用户在 `v1.4.0` Qt6 测试包上完成并通过；按用户要求，正式
  `v1.4.1` 只更新版本号与正式构建入口，不重复运行全套测试和启动冒烟。
- `build_all.ps1` 的 `-Uploader` / `-All` 正式上传端已切换到 `qt_main.py`，产出
  固定名 `dist/图纸上传助手.exe`；`-QtPreview` 仅保留为开发者预览副本。
- 正式构建结果：
  - `图纸上传助手.exe`：`24b5f2a5e1b7bf2d15b97d4e1b7a5a62ae1c6bd54e2d6efbf0fd21b3d29f60c5`
  - `图纸识别助手.exe`：`0681c911090c35102f2da047d2e09948e72be37dc2ae52e3d0a980386e36107e`
  - 内嵌 `caxa_helper.exe` 提取复核：`4328de44ad2f9a47866aec99bef9558086146cc7cb6734cd6471c2c49b5c26d4`
- Release 资产位于 `outputs/release-v1.4.1/`；稳定更新资产名为
  `CAXA-Drawing-Uploader.exe`，版本化副本为 `CAXA-Drawing-Uploader-v1.4.1.exe`，
  两者哈希相同。

## 18. 2026-12-21/22 恢复环境注册、登录诊断与 03 整机名称

### 18.1 `PlmComApi.dll` 自动注册与 EAP PATH

现场重装并恢复备份后复测：

- 正常系统 PATH 下 32 位 COM 激活成功；从 32 位进程 PATH 移除 CAXA 目录后，
  即使 CLSID 与 DLL 均存在仍稳定返回 `0x8007007E`；
- 仅保留 EAP `template\script`、EAP `bin`、CAXABOM `bin`、CAXAEDM `bin`
  四目录时激活恢复。

实现：

- helper 从 32/64 位 COM 注册项、Windows 卸载信息实际安装目录与标准路径查找
  x86 `PlmComApi.dll`，并按真实安装位置收集 EAP/CAXABOM/CAXAEDM 目录注入进程
  与提权注册脚本 PATH；
- `ensure_plm_com_registered` 接受 `force=true`，强制重新执行 32 位
  `regsvr32.exe`；注册后必须再次实例化 COM 验证，UAC 取消返回
  `uac_cancelled`；
- 上传端继续信任 `journal.sqlite3` 的设备标记；重装且标记失配属于罕见情况，
  按约定删除数据库或使用 `CAXA_FORCE_PLM_REGISTRATION=1`，不做每次上传探测。

### 18.2 DPAPI 密码恢复与登录错误诊断

- `D:\caxahelper\config.json` 实测用户名和服务器正确，但
  `caxa_password_enc` / `query_caxa_password_enc` 均为空；查询页复用上传页配置，
  实际发送的是空密码。
- `config.get_password_status()` 区分“空密码”与“非空旧密文无法在当前 Windows
  用户解密”；后者在上传页/独立查询页要求重新输入，禁止自动保存时覆盖为空。
- 服务端返回用户名或密码错误且本次密码为空时，错误信息明确提示重新输入 CAXA
  密码。

### 18.3 03 整机名称与上传树层级

用户确认的业务规则：

- 上传端不读取 PDF 标题栏，不新增 OCR/文本提取；整机名称只由人工字段、现网
  Part 名称或整机图名称确定。
- 有 03 整机图时，整机图自身就是整机 Part 节点；组件图和整机工艺文档均为其
  直接下级。只有工艺文档时，显示仅用于上传计划的虚拟整机零件层。
- 虚拟整机名称初始允许为空；预检从现网 Part 名称或整机图名称推断不出时标为
  必填，并在开始上传前阻止。
- 复用已有空名 Part 时补写名称并回读；已有非空名称不覆盖。旧 helper 不支持
  `ensure_part_name` 时仅 warning，不阻断文档挂接。

实现与验证：

- helper 新增 `ensure_part_name`：仅当 Part 名称为空时
  `Name = requested; Update()`，随后重新 `GetPart` 校验；
- `CaxaUploader.ensure_machine()` 与单文档升版路径调用该命令；
- `collect_machine_targets()` 写入 `machine_part_name_resolved`；
  预检写 `machine_part_name_inferred`、`machine_part_name_required`、
  `machine_part_name_locked`，`upload_bundle()` 对必填缺失做核心门禁；
- Qt 上传树按“系列产品 → 整机 Part → 子图纸/工艺文档”展示；虚拟整机节点
  支持双击/右键改名，名称必填时红色标记并阻止上传；
- 新增 C# 行为夹具验证空名补写、已有名保留和回读失败三种路径。

验证结果（最终代码）：

- 全量单元测试：`495` 项通过（`skipped=2`）；
- 外部验收：`79` 项通过（19 + 9 + 49 + 2）；
- `compileall`、helper x86 编译、Qt 离屏 12 秒启动冒烟通过；
- helper 源码 SHA-256
  `3cb9a6329170ea95062390ad7dbb27fc0dc88b9a345c22852b2c642b12cb7087`；
  helper EXE SHA-256
  `1adfff5de08fdddcbc82a9ac04ffd84d7802b81a487d6620b633d25912f4940e`；
- 本地工件
  `outputs/release-v1.4.1-machine-part-name-fix/图纸上传助手.exe`，
  SHA-256 `1202e9c2e772fc77761f1c6aea83684eb7d5fcc7d8ada970953fa1be2713af66`。

## 19. 2026-12-22 仅工艺文档预检定位修复与整机名称示例

### 19.1 现场复现与根因

- 仅包含 `Z03/P03/T03...` 工艺文档、没有同批 `03.*` 整机图时，预检完成后
  点击工艺文档行（例如 `Z03.HE.055250W-21P04`），右侧设计树仍显示
  “待预检定位：Z03... 尚未在 CAXA 确定位置，请先点击「规范并预检」”。
- 工艺文档本身不是最终挂接宿主；它应上传为 `CappDocument` 并挂到其对应的
  `03.*` 整机 Part 下。实际错误是计划覆盖层没有为该整机目标生成计划 Part/
  Product，导致无法定位预计上传位置。
- 根因在公共 [`upload_plan_overlay.py`](../app/qt_ui/upload_plan_overlay.py)：
  `collect_planned_tree_nodes()` 仅遍历 `by_code` 中的上传条目来调用
  `_resolve_placement()`。仅有工艺文档时 `by_code` 中没有 `03.*` 整机图条目，
  `_resolve_placement("03.*")` 直接返回 `None`，工艺文档 placement 和
  `machine_products` 计划节点均未生成，`resolve_upload_tree_target()` 因而退化
  为 `pending_precheck`。

### 19.2 修复

- `collect_planned_tree_nodes()` 对 `machine_products` 中缺少整机 Part 的
  `03.*` 目标合成计划 placement，不再要求同批必须存在整机图上传条目。
- 已有 Product、缺少整机 Part 时，在现有 Product 下生成计划 Part 节点；Part
  显示名称取预检确认的 `effective_machine_part_name`，不使用 Product 名称。
- Product 不存在但系列目录已存在时，在目录下生成计划 Product；工艺文档
  placement 锚定到该计划整机位置，文档变更覆盖节点挂到计划整机 Part 下。
- `resolve_upload_tree_target()` 对上述场景返回 `planned_new`，选中工艺文档
  后定位其宿主计划整机位置，不再退回“待预检定位”。
- 整机零件名称输入框示例由“天然气压缩机系统”统一改为更明确的“空气压缩机”：
  上传层级树行内编辑与完整信息编辑对话框保持一致。

### 19.3 验证

- 新增 3 项定向回归：已有 Product 缺 Part 的计划定位、缺 Product 但有目录时的
  计划 Product、计划整机 Part 在右侧设计树中的实际挂载渲染；
- 设计树回归文件 `23` 项全部通过；
- 全量单元测试 `498` 项通过（`skipped=2`）；
- 4 套外部验收 `79` 项全部通过（独立 19、边界/C# 9、真实 Tk UI 49、纯工艺
  Tk 2）；
- `compileall` 与 `git diff --check` 通过；
- 本次不升版本、不重建 helper/EXE、不发布 Release。

## 20. 私有设计变更扩展的公开仓库隔离

2026-12-26 对 K3 WISE 的只读权限探针确认：其本地无界面登录组件返回给调用
进程的共享 SQL Server 技术连接具有高权限，并不只限于本功能所需的三类业务
写入。公开认证调用和数据库写入源码会扩大该既有风险的可利用范围。

经业务方明确决定，设计变更功能采用“内网可信用户、操作员本人 K3 账号、仅三个
固定写入口、技术连接只在内存”的过渡方案，同时从公共仓库排除全部私有源码。

当前基线：

- 公共仓库仅保留可选扩展挂载点、通用设计树信号和本节风险说明；
- K3 认证桥、连接解析、表结构、固定 SQL、事务、撤回实现、测试、真机探针和
  调研报告均保存在私有仓库；
- `private_extensions/` 被公共仓库 `.gitignore` 排除；
- 没有私有扩展时，公共构建不显示“设计变更”页签，也不启用“添加到设变清单”；
- 私有实现只在受控工作区构建和调优，其产物不得作为公共 Release 上传；
- 该功能预计随网页 ERP 接管设变后下线。

2026-12-26 在包含私有扩展的受控工作区完成公共项目全量回归：`503` 项单元
测试全部通过，`compileall` 与 `git diff --check` 通过。私有扩展自身的 13 项
回归、商品新建回滚/实建和设变单强制回滚结果记录在私有仓库验证文档中。

公共仓库的验证要求是：`git ls-files` 不得包含上述私有源码或凭据；主窗口在
缺少私有扩展时必须保持现有“上传 / 图纸查询”双页签行为。私有事务、界面和
真机结果记录在私有仓库的验证文档中。
