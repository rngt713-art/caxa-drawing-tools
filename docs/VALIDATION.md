# 验证状态面板

本文只记录当前验证基线、当前构建指纹、现场状态和待验收入口。按日期累计的
历史验证、重构施工记录和旧构建结果已归档至
[`archive/refactor/2026-12-11_validation_history.md`](archive/refactor/2026-12-11_validation_history.md)。

## 1. 当前验证基线

截至 2026-12-11：

| 检查 | 当前结果 |
| --- | --- |
| Python 字节码编译 | `python -m compileall -q app` 通过 |
| 全量单元测试 | `python -m unittest discover -s tests -q`：`435` 项通过，`skipped=2` |
| 独立验收 | `19` 项通过 |
| 边界/C# 源码验收 | `9` 项通过 |
| 真实 Tk UI 验收 | `49` 项通过 |
| 仅工艺文档 Tk UI 验收 | `2` 项通过 |
| 外部验收合计 | `79` 项通过 |
| Git 空白/补丁检查 | `git diff --check` 通过 |
| Qt6 启动 | 离屏 `MainWindow` 成功加载“上传 / 图纸查询”双页签并通过启动冒烟 |

本轮文档治理还会执行 Markdown 相对链接和过期口径检查；结果记录在本文末。

## 2. 当前构建指纹

正式发布仍为 `v1.3.3`：

| 工件 | SHA-256 |
| --- | --- |
| `dist/图纸上传助手.exe` | `5eb1eb7f6fd813cdf0e996a80a970ad2f66aa51f09d3a11044d0fec5c40a5419` |

当前 Qt6 预览分支：

| 工件 | SHA-256 | 说明 |
| --- | --- | --- |
| `app/caxa/caxa_helper/caxa_helper.cs` | `7ea5835cf2686e4418ab3de1ad5a953b94ff604748d9b8f8aee16a953418ac37` | ProductFolder 对象缓存与当前只读查询命令 |
| `app/caxa/caxa_helper/caxa_helper.exe` | `dc2f9bc05fc6377628e62b07e0d2c035f4af59f91bdb42992bb8d996b74ac534` | 当前 x86 helper |
| `outputs/release-v1.4.0-qt6-preview.41/CAXA-Drawing-Uploader-Qt6-Preview.exe` | `0472bff48c5297b91d97723f61e4bba9e58ee3e86172fca60608339522f36852` | 搜索结果分页版 |
| `outputs/CAXA-Qt6-preview.41-搜索结果分页版.zip` | `d4f9fd041ee31f263f92d42b89d65dc44949033205feb9aa6723bb440ec0e50b` | 当前现场验收包 |

代码基线为 `b5532148bfebb92abe33b1376575be3f94d329d7`。本轮只调整文档，
不改变上述运行工件。

## 3. 当前现场状态

| 模块 / 功能 | 当前状态 | 证据或下一步 |
| --- | --- | --- |
| 查询页 Part 搜索 | **本机真实 CAXA 只读通过** | `V1` 返回 `366` 项，目标位于第 `295` 项，可在第 3 页选择 |
| 空缓存设计树定位 | **本机真实 CAXA 只读通过** | 目录预热后目标查询约 `0.77–0.80s`；不再触发全库 ProductFolder path 扫描 |
| 定位后父级兄弟集合 | **本机真实 CAXA 只读通过** | 路径上各级补全为 `complete`，目标选中与滚动位置保持 |
| ProductFolder 展开 | **本机真实 CAXA 只读通过** | 目录索引完成后 `10–17ms`；索引预热约 `2s` |
| Locator 上下文复用 | **本机真实 CAXA 只读通过** | 完整 `PartContext` 定位约 `6.7ms`，数据库命令数为 `0` |
| 查询取消与会话重建 | **离线通过，待现场回归** | 验证普通切换只取消请求；关闭/重建会话才终止 helper |
| 跨账号缓存隔离 | **离线通过，待现场回归** | 账号、缓存路径和 `session_generation` 不匹配时拒绝提交 |
| 上传现网锚点复核 | **离线通过，待业务小批写测** | 进入写入前重新验证 Part、Product、Folder 和现有文档；失败即阻断 |
| 上传计划 overlay | **离线通过，待现场验收** | 计划节点和关系不得写入基础设计树缓存 |
| 业务小批上传、关系与流程 | **待工作机验收** | 必须按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) 安排真实写测，待核实任务禁止重传 |

## 4. 当前验收入口

查询和设计树在现场按 [`BUILD_AND_TEST.md`](BUILD_AND_TEST.md) §4.4 的
`U0–U30` 执行。重点包括：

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
- 活跃文档中已无“一次性重构授权仍有效”“直接重构实施顺序”等施工期口径；
- 运行代码、helper、EXE 和 ZIP 均未修改或重建。
