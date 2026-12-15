# 核心架构约束（稳定维护）

## 0. 状态与适用范围

**状态：现行有效。生效日期：2026-12-11。**

Qt6 PartContext、DesignPath、DesignTreeStore、统一 Locator 和查询/设计树公共
解析链已经完成落地并通过离线验收。自本文生效起，该能力进入稳定维护阶段：

- 不再引用 2026-12-10 的“预览分支一次性重构授权”作为整体重写依据；旧授权
  已归档到 [`archive/refactor/2026-12-10_preview_rewrite_gate.md`](archive/refactor/2026-12-10_preview_rewrite_gate.md)。
- 后续改动必须保护已确认的业务行为、公共入口、缓存身份和写安全边界。
- 数据结构、协议或调用链的破坏性调整必须作为独立架构变更，完成兼容/迁移、
  回归和现场验收，不能以“重构尚未结束”为由直接替换。

本文约束查询页、上传页设计树、PartContextResolver、DesignTreeLocator、
DesignTreeLoader、DesignTreeStore、PartReadPort/QueryService、helper 只读协议
及其测试。CAXA EAP 写入、上传状态机、journal、恢复核实和借用撤回继续受
[`BUSINESS_REQUIREMENTS.md`](BUSINESS_REQUIREMENTS.md) 约束。

## 1. 单一公共解析边界

1. Part 查询、Product/ProductFolder 解析、owner/borrow 路径判定和设计树节点
   定位必须通过公共 `PartContextResolver` 与 `DesignTreeLocator` 完成。
2. 查询页和上传页不得自行组合 `search -> navigation -> parents -> roots ->
   children`，不得各自维护一套图号拼接或 `folder_paths[0]` 规则。
3. 页面依赖领域结果和窄接口，不直接依赖 helper 命令、SQL 表名、缓存 schema
   或稳定 node ID 的构造算法。
4. `DesignTreeLocator.locate()` 是唯一定位入口。`PartContext` 作为可选输入；
   Locator 内部选择“复用已解析上下文”或“执行完整解析”。页面不得选择快速/
   慢速策略，不得绕过 Locator。
5. 已有完整上下文时必须复用 basic、Product、owner chain、Product-root edge
   和 canonical folder；不得重新搜索、重读父链或重新解析 Product。
6. 上传计划节点、计划关系和文档变更覆盖层继续由上传页拥有。覆盖层只引用
   已确认的现网锚点，不得写入基础设计树缓存。
7. 预检已经确认并显示的计划父级必须作为上传锚点持久化到清单；写入时按
   `part_id` 和 identity 重新验证。不得在预检后丢弃该结果，再按短图号重新
   自动推导父级。

## 2. 领域模型与状态语义

1. `part_id` 是同一账号内 Part 的主键；图号用于搜索、显示和实测一致性校验。
2. `reference` 使用 `OWNER / BORROW / UNKNOWN` 三态。UNKNOWN 不得被猜成 owner
   或 borrow；无法证明唯一路径时返回 `INCOMPLETE` 或 `AMBIGUOUS`。
3. `ReadResult` 必须区分 `NOT_REQUESTED / LOADED / EMPTY / PARTIAL / ERROR /
   CANCELLED`，并保留 source、complete、freshness、warnings、errors、timing
   和 generation。
4. 路径结论使用 `RESOLVED / AMBIGUOUS / NOT_FOUND / INCOMPLETE / CYCLE /
   CANCELLED`。空列表不能同时表示“确认不存在”和“读取失败”。
5. 同一图号多个 Part、同一 Part 多个 owner 父级、多个有效 ProductFolder 或
   无法唯一复核的借用位置，均不得静默取第一个候选。
6. `complete` 表示本次读取流程完成，不等于数据仍新鲜；freshness 必须单独记录。

## 3. 设计树与缓存约束

1. ProductFolder 必须使用 canonical display path，并验证其从设计树根可达。
2. Part-Part 与 Product-Part 边使用稳定关系身份。node ID 必须由边类型、
   parent、link class 和 link ID 构造，不能依赖结果到达顺序。
3. `node_write_seq` 保护节点事实；`children_generation` 保护直接子项集合；
   children 分页先写 staging，完整、同源、游标前进且身份校验通过后原子切换。
4. 新 generation 失败时保留旧 active snapshot，并标记 stale；旧请求不得覆盖
   新快照。账号、cache path 或 session generation 不匹配的提交必须拒绝。
5. 路径定位只写入所需的路径骨架；展开时由同一 Loader/Direct SQL 补齐真实
   直接子项。定位完成后必须补齐路径上每个 ProductFolder/Product/Part 层级，
   表现与逐级手工展开一致，不能停在只显示目标行的骨架状态。
6. 父级补载结果若不包含刚定位的目标，必须中止缓存换代并保留旧骨架，不能清空
   用户当前定位。
7. 刷新 Product 根零件时只删除真正消失或关系身份变化的子树；仍存在的节点应
   保留已加载子项，避免逐级补全过程中破坏目标路径。
8. 预检结果可增量种入系列目录、Product 和整机 Part，但必须标记为 stale/partial，
   只用于即时展示与锚点，不能冒充完整的现网设计树。
9. ProductFolder 索引必须缓存 canonical path、folder ID 和 folder 对象映射。
   展开目录直接复用对象读取直接 Product，禁止每次点击重新从根目录递归查找。

## 4. 并发、取消与调度

1. QueryPage 与上传页各自拥有查询服务和 helper 会话；可共享代码与账号 SQLite，
   不得共享一个能被任一页面 `abort()` 的单例会话。
2. 普通选择切换使用请求级 `CancellationToken`；只有会话所有者关闭/重建连接
   时才终止 helper。
3. section single-flight 键至少包含账号、Part、session generation 和 section；
   waiter 取消只解除自己的订阅，不影响其他订阅者。`CancellationToken.on_cancel()`
   必须返回幂等退订函数并在 waiter 结束或门控释放时卸载回调。当且仅当同一
   single-flight 条目的全部订阅者都取消（`waiters == 0`）时，允许正在执行的当前
   helper 命令自然完成，但必须在下一分页或下一 section 边界取消 `shared_token`
   并终止共享任务；已标记放弃的条目不得再接收后续新订阅者，新请求须创建新条目。
4. 文件大小补全、预取和后台刷新不得长期阻塞 basic、documents、locator 或
   children 等交互请求。调度需保留优先级和 aging。
5. helper 瞬态失败重建后必须递增 session generation，旧缓存、旧 single-flight
   和旧 UI 回包全部失效。

## 5. 读写与数据库边界

1. 上传、创建对象、关系写入、流程写入、写前权威查重和写后权威回读只走 CAXA
   EAP SDK。
2. 公共查询路径只允许代码内固定只读 SQL。当前 allowlist 必须集中维护，任何
   新入口都需要单独评审、参数校验、EAP 回退和回归测试。
3. helper 不得接受任意 SQL、表名、连接串或数据库凭据；数据库配置和密码解密
   继续由 CAXA 自带组件完成。
4. `WITH (NOLOCK)` 查询结果只用于展示、搜索和派生缓存，不得替代上传安全校验。
5. 短目录名、短图号或名称前缀不能直接证明唯一路径；需要 canonical/membership
   证据。

## 6. 性能约束

1. 空缓存展示定位不得同步构建全库 ProductFolder→Product path 索引。
2. Product 的 canonical folder 应由目标 Product 的目录关系解析；该关系返回的
   顶层单段路径同样是 membership 证据，可直接用于物化。用户自行输入的短目录
   名仍须通过 canonical/membership 证据消歧。
3. 搜索结果已经取得 `PartContext` 时，定位复用其上下文，Locator 不应产生额外
   Product/父链查询。
4. 查询页和上传页应在后台预热 helper、目录骨架及 folder 对象映射；预热不得
   阻塞首屏绘制。
5. 设计树展开优先使用固定只读 SQL；EAP 仅作窄回退。目录已缓存时的首次展开目标
   为百毫秒以内，映射命中后应达到毫秒级。
6. 搜索结果超过单页时必须提供分页/明确截断提示。当前 helper 搜索上限为 500，
   UI 每页 100 项；达到上限必须要求细化关键词。
7. 预检确认的新建 Part 父级必须通过 `planned_parent_code` /
   `planned_parent_part_id` 传给上传执行。已有唯一父级 Part ID 时，上传前
   只做 identity 复核，不得重新执行短图号 `OP_Contain` 搜索。

## 7. 兼容与变更控制

1. 稳定维护阶段必须优先兼容现有调用者和缓存；破坏性变更需版本化协议、迁移
   方案、回滚策略和明确发布说明。
2. Tk 查询页仍依赖的公共 API 必须保留同名、同语义的窄封装。
3. helper 协议新增命令必须同步更新 `READ_COMMANDS`/写命令边界、FixtureBridge、
   helper 指纹、构建记录和验收矩阵。
4. SQLite 派生缓存可以在明确迁移/重建方案下调整 schema；上传 journal 的执行
   语义和恢复证据不得作为查询重构的附带改动。
5. 任何修复必须优先落在公共组件，不能先修一个页面再复制到另一个页面。

## 8. 验证门槛

涉及查询/设计树的行为改动至少完成：

- 相关定向回归；
- 全量单元测试；
- `compileall` 和 `git diff --check`；
- 适用的独立、边界、UI、工艺 UI 外部验收；
- Qt 启动冒烟；
- 修改 helper 时重编 x86 EXE、校验源码/EXE 指纹并执行真实 CAXA 只读探针；
- 涉及上传锚点、关系、流程时完成相应写边界回归和现场小批验收。

历史重构过程、评审正文、逐日验证记录和临时施工规范统一归档到
[`archive/refactor/`](archive/refactor/)。活跃文档只保留当前规则、现行架构、
当前验证状态和未完成事项。

## 9. 不可接受的做法

- 在页面重新拼接 ProductFolder/root/parent/children；
- 以图号代替 `part_id` 作为缓存和解析主键；
- 假设 `part_id -> node_id` 一对一；
- 使用 `folder_paths[0]`、`products[0]`、`find_part_nodes()[0]` 静默消歧；
- 将计划节点写入基础设计树缓存；
- 把 stale/partial 预检缓存当作权威设计树；
- 用文件大小下载或后台全量索引阻塞交互导航；
- 只补目标行而不加载真实父级兄弟集合；
- 对 `ok=true + errors`、`complete=false` 或 UNKNOWN reference 退化成成功空集合；
- 以旧“一次性重写”授权否定当前稳定 API、缓存和兼容要求。
