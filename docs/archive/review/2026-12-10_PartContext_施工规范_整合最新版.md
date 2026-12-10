# Qt6 PartContext 与设计树定位重构施工规范（整合版）

> **文档定位**：本文件是 `feat/qt6-frontend` 分支 PartContext、设计树定位与查询解析重构的整合版施工规范。它整合了原 `docs/IMPLEMENTATION.md` 第十五节、前两轮代码评审，以及后续明确的“架构目标优先、旧实现不构成约束”原则。
>
> **适用范围**：仅限 Qt6 预览分支的只读查询、Part 上下文解析、设计树路径定位、缓存和相关 UI 调用链。它不是主分支上传状态机的重构方案。

---

## 0. 本次重构的最高原则

### 0.1 目标架构优先，旧实现非约束

本次工作不是围绕现有代码做抽象包装，而是根据真实业务语义、数据一致性要求、CAXA 数据访问限制和 UI 使用场景，重新设计一套正确、可测试、可维护的架构。

必须遵守：

1. **先定义领域模型、数据契约、状态语义和验收标准，再决定复用哪些代码。**
2. 旧代码只提供业务知识、已验证的数据访问经验、现场兼容性信息、性能基线和回归测试依据；不构成技术约束。
3. Python API、类结构、模块边界、helper 命令、参数/返回格式、缓存 schema、SQLite 表结构、节点 ID、缓存合并算法和查询流程均允许重设计或整体替换。
4. 可以删除旧接口并让所有 Qt 调用点一次性切换到新接口；不要求旧 API 兼容，不保留长期双轨，也不为旧调用方保留无实际价值的兼容层。
5. 旧 SQLite 缓存属于派生数据。若新模型需要不同 schema，可以直接废弃旧缓存、删除旧数据库并从 CAXA 重建；不要求迁移历史缓存。
6. 模块命名和层级（例如 Resolver、Locator、Loader、Store、Port）只是职责划分的候选方案，不是必须采用的固定架构。如果更简单的结构能完整满足契约，应优先选择更简单的方案。
7. 不以“改动范围大”或“旧代码已经存在”为理由保留错误模型、重复查询、模糊状态或不可靠缓存写入。
8. 分阶段实施是为了控制依赖和验证风险，不代表需要渐进兼容旧实现。预览分支在完成验收前不作为正式发布版本；合入/发布前必须完成新架构切换并删除旧调用链。

### 0.2 需要保护的是业务语义，不是旧实现

以下行为和边界必须继续正确：

- 查询页搜索、选择、树节点点击、文档查看、版本/流程查看、PDF 预览和批量导出。
- 上传页设计树定位、懒加载、分页、搜索、选择同步。
- 上传计划 overlay：计划新增、图纸升版、计划关系、菜单、拖放和计划节点展示仍由上传侧拥有。
- 上传计划虚拟节点不得写入只读基础设计树缓存。
- CAXA 真实写操作继续走既有 EAP 写入边界；PartContext/Resolver/Locator 等只读解析层不得执行写操作。
- `borrow_process_document` 等真实写命令继续作为独立业务用例，不得混入只读上下文解析。
- 主分支成熟上传状态机、任务 journal、恢复核实、撤回借用、上传幂等/不确定结果处理不属于本次范围，不得因 Qt6 预览分支重构而修改主分支实现。

### 0.3 旧实现的使用方式

审查旧代码时只回答以下问题：

- 业务上实际需要什么数据？
- 哪些 CAXA/EAP/COM 调用在现场已验证可用？
- 哪些查询存在性能成本或线程限制？
- 哪些边界条件已经出现过？
- 哪些测试和 fixture 能作为回归证据？

不得把“当前已有某函数/某表/某命令”直接推导为“新架构必须继续使用它”。

---

## 1. 范围、边界与非目标

### 1.1 本次范围

- Part 搜索候选与按 ID 解析。
- Part 基础属性、Product 上下文、ProductFolder 路径、owner 父链、borrow 展示路径、children、documents 等只读数据。
- 设计树领域模型、路径身份、缓存模型、缓存新鲜度和并发提交。
- C# helper 只读命令协议及 Python 传输/调度层（必要时可重写）。
- QueryPage 和 UploadDesignTreePanel 的公共解析/定位调用。
- 相关测试、性能基线、现场只读验收。

### 1.2 明确不做

- 不重构 Tk 主分支。
- 不重写上传状态机、上传 journal、恢复流程、EAP 写入业务。
- 不合并查询页和上传页的 QWidget/QTreeWidget。
- 不把上传计划 overlay 变成基础树数据。
- 不顺手重构 PDF 预览、版本下载、导出打包等与本次目标无直接关系的模块；但如果它们依赖被删除的旧查询 API，应为它们定义清晰的新消费接口。
- 不为追求抽象层数量而引入 ORM、通用 Repository 框架或不必要的依赖注入容器。

---

## 2. 领域模型：先确定“对象、关系、路径、展示节点”不是同一件事

### 2.1 核心概念

新模型至少应能明确表达以下概念。具体类名和字段可在设计阶段调整，但语义不能混淆。

| 概念 | 含义 | 身份原则 |
|---|---|---|
| `Part` | CAXA 中的零件对象 | 当前账号/库范围内以 `part_id` 为对象主键 |
| `Product` | CAXA 产品对象 | 以 `product_id` 标识 |
| `ProductFolder` | 产品所在目录 | 使用 canonical 完整路径或稳定目录 ID |
| `Relationship/Edge` | 父 Part 与子 Part 之间的一条真实关系 | 需要稳定关系身份；有 `link_id` 时必须保留 |
| `DesignNode/Instance` | 某个对象在某个设计树上下文中的实例 | 路径身份，不等同于 Part 对象身份 |
| `DesignPath` | 从 ProductFolder/Product root 到目标 Part 的一条有证据路径 | 由目录、产品、root、边序列和路径意图组成 |
| `PartContext` | 某个 Part 的只读事实集合 | 不依赖 UI 节点，也不依赖上传计划 |
| `SectionState` | 一个数据分区的加载结果状态 | 区分未加载、空、部分、失败、取消和完整 |
| `DataEvidence/Freshness` | 数据来源、观察时间、完整性和版本信息 | 不能把不同时间点的数据伪装成同一事务快照 |

### 2.2 Part 与树节点必须分离

- `part_id` 标识 CAXA Part 对象；图号只用于搜索、展示和一致性校验。
- 一个 Part 可以出现在多个 Product、多个父级路径、多个 owner/borrow 展示上下文中。
- 因此 `part_id -> node_id` 不是一对一关系。
- 不能把缓存中的第一个 Part 节点当作唯一节点。
- 同一父子 Part 之间如果存在多条 link，必须以稳定关系 ID（如 `link_id + link_class_id`）区分，不能只用 `(parent_id, child_id)` 合并。

### 2.3 owner 与 borrow 是不同路径语义

- `OWNER` 路径表示归属关系链，只有明确确认的非借用关系才能进入 owner chain。
- `BORROW_DISPLAY` 表示为了 UI 展示而从某个借用父节点进入子件；它不改变子件的原件归属。
- `BORROW_DISPLAY` 必须有当前父节点、关系 ID 或等价的明确上下文，不允许仅凭 Part ID 随机选一条借用边。
- 借用位置不能作为 owner root，也不能被当成 Product 的原件路径。
- 如果同一 Part 存在多个合法 owner 路径，返回多候选/歧义，不得静默选择第一条。

### 2.4 关系类型必须严格解析

`reference` 不应只用 Python `bool()` 或 C# 默认 false 表示。

建议领域值：

- `OWNER` / `FALSE`
- `BORROW` / `TRUE`
- `UNKNOWN`

以下输入必须明确处理：布尔值、0/1、`"true"`/`"false"`、大小写字符串、空值、DBNull、无法识别的枚举值。

- 未知值不能默认当作 owner。
- 未知值不能默认当作 borrow。
- 对路径解析而言，`UNKNOWN` 应使相关路径变为 `INCOMPLETE` 或明确错误，而不是静默过滤。
- helper 与 Python 端必须共享一致的解析规则，并有跨语言测试。

---

## 3. PartContext 与数据契约

### 3.1 按需解析，而不是一次性加载所有内容

Part 上下文应按 section 加载。至少评估以下分区：

| Section | 内容 | 常见触发场景 |
|---|---|---|
| `basic` | Object ID、图号、名称及必要标量属性 | 搜索选择、树节点点击 |
| `products` | Product、ProductFolder 候选及关联证据 | 属性展示、路径定位 |
| `owner_chain` | owner 父边、Product root 证据 | 原件设计树定位 |
| `children` | 直接子项及分页/完整性信息 | 展开树节点 |
| `documents` | Drawing、CappDocument 等文档记录 | 文档面板 |
| `sizes` | 文件大小等可延迟补充字段 | 后台补全 |

可按实际业务合并或拆分 section，但不能让文档、文件大小、全量 children 或重型诊断字段成为基本 Part 点击的隐式前置条件。

### 3.2 搜索与按 ID 解析分离

建议至少提供语义清晰的两个能力：

```python
search_parts(query, *, limit, token) -> SearchResult
resolve_part(part_id, *, expected_identity=None, sections=..., hints=None, token=None) -> PartContext
```

契约要求：

- `search_parts()` 只负责候选搜索，不隐式加载完整导航、文档和全部 children。
- 搜索候选应包含可直接使用的 `part_id`、图号、名称和匹配证据。
- 唯一候选被选中后，直接按 `part_id` 解析。
- 已知 `part_id` 时，不得再次调用按图号搜索或完整 navigation 作为对象识别步骤。
- `expected_identity` 存在时必须核验；不一致应显式失败，不得静默换成另一个对象。
- 多个相同图号候选不得自动选第一个。
- `hints`（如 Product、folder、parent、link）只能减少查询或帮助消歧，不能替代真实关系校验。

### 3.3 统一结果 envelope

所有只读命令应使用统一、可版本化的结果协议。建议概念结构：

```json
{
  "protocol_version": 1,
  "ok": true,
  "request_id": "opaque-id",
  "data": {},
  "completeness": "complete",
  "source": "eap",
  "observed_at": "2026-12-10T12:00:00Z",
  "warnings": [],
  "error": null,
  "timing": {}
}
```

字段可调整，但必须满足：

- 命令成功与数据为空是两回事。
- 查询失败不得通过返回空数组伪装成功。
- `ok=false` 必须携带稳定错误类别和可诊断信息。
- 部分结果必须显式标注 `partial` 和缺失原因。
- 返回数据应能追踪 request、来源、观察时间和耗时。
- 协议应有版本字段；不要求兼容旧 helper 协议，可以在同一预览分支中统一升级 Python 与 C# 两端。

### 3.4 Section 状态与路径结论分离

Section 状态建议：

- `NOT_REQUESTED`
- `LOADED`
- `EMPTY`
- `PARTIAL`
- `ERROR`
- `CANCELLED`

`LOADING` 是 UI/任务执行中的瞬时状态；`STALE` 是缓存新鲜度元数据，不应与最终读取结果混为一谈。

路径解析结论建议：

- `RESOLVED`
- `AMBIGUOUS`
- `NOT_FOUND`
- `INCOMPLETE`
- `CYCLE`
- `CANCELLED`

不要再用 `[]` 同时表示“无父级、没有 root、多个父级、读取失败、数据不完整、环或深度超限”。

---

## 4. DesignPath 与定位规则

### 4.1 路径必须携带关系证据

一个可验证的 `DesignPath` 至少要能表达：

- canonical `folder_path`
- `product_id`
- `root_part_id`
- 从 root 到目标 Part 的有序 Part ID 序列
- 每一级关系的 `parent_id`、`child_id`、`reference`、`link_id`、`link_class_id`
- `path_kind`：`OWNER` 或 `BORROW_DISPLAY`
- 路径来源、观察时间、完整性和必要的消歧证据

路径不能只保存一串 Part ID，否则无法区分同一父子之间多条关系，也无法证明借用展示路径的来源。

### 4.2 Owner 路径

- 从目标 Part 向上逐级读取 owner parent。
- 每一级必须确认关系类型为 owner。
- 到达已确认的 Product root 才能判定路径闭合。
- 零个 owner parent 且当前 Part 不是 root：根据证据返回 `NOT_FOUND` 或 `INCOMPLETE`，不能伪造根链。
- 多个 owner parent：`AMBIGUOUS`。
- 访问到已访问 Part：`CYCLE`。
- 超过合理深度上限：显式 `INCOMPLETE`/`DEPTH_LIMIT`，不得静默返回空路径。
- 不得因为某一条父边查询失败就自动改走完整 `query_part_navigation`。如果有独立、受控的 fallback，应明确记录 fallback 来源与结果完整性；没有可用 fallback 就返回 `INCOMPLETE`。

### 4.3 Borrow display 路径

- 只能由明确的当前借用父节点/关系上下文发起。
- 必须确认边为 `BORROW`。
- 必须以 `link_id`（若可用）消歧。
- 不得把 borrow parent 继续当作 owner chain 向上追溯。
- 如果同一子件有多条借用关系，UI 应根据当前树上下文定位，而不是按数据库返回顺序选第一条。

### 4.4 ProductFolder canonicalization

- 路径使用规范化后的完整相对路径或稳定目录 ID，不使用短目录名作为身份。
- 必须验证目录从缓存根节点可达。
- 必须验证 Product 确实属于该目录。
- 同一 Product 多个合法目录时，优先使用明确 hint；无 hint 且不能唯一确定时返回 `AMBIGUOUS`。
- 不得使用 `folder_paths[0]` 作为定位规则。
- 路径大小写、分隔符和 Unicode 归一化规则应集中定义并测试。
- 缓存缺失不代表远端不存在；需要区分“远端确认不存在”和“本地缓存尚未加载”。

### 4.5 缓存节点定位

- 一个 Part 可能对应多个 DesignNode。
- 根据 `path_kind`、祖先关系、Product、folder、link ID 和显式 hint 筛选候选。
- 候选仍不唯一时返回多个候选，不得使用 `find_part_nodes()[0]`。
- 定位只需创建/补齐目标路径需要的节点；祖先的兄弟 children 集合可以保持 `unknown/partial`，不应为了定位强制读取全量兄弟项。
- 上传计划虚拟节点只能在上传页展示层挂载到已确认的真实锚点下，不进入基础缓存。

---

## 5. 数据访问与 CAXA helper 设计

### 5.1 不预设必须保留现有 helper 命令

现有 `query_part_navigation`、`query_part_documents`、`part_parents_sql`、`part_children_sql`、`product_root_parts_sql` 等命令是当前实现事实，不是目标架构约束。

设计新数据访问层时应先从 section 契约推导需要的查询，再决定：

- 复用现有命令；
- 拆分为更窄的按 ID 命令；
- 合并成有明确事务/快照语义的批量命令；
- 替换 SQL/EAP 查询路径；
- 删除重复或不再使用的命令。

不能为了“保持兼容”保留已被新接口取代的旧命令。

### 5.2 允许重新设计命令协议和查询策略

可以评估：

- `part_basic_by_id` 等轻量按 ID 读取；
- 批量读取父边/子边，避免逐层 N+1；
- 一次请求读取同一 section 所需的数据；
- read snapshot token 或 observation context；
- 分页 cursor 与集合 generation；
- SQL 与 EAP fallback 的统一错误/证据协议；
- helper 侧缓存与 Python SQLite 缓存的分层策略；
- 更明确的 helper session lifecycle 和协议版本。

这些是可选设计方向，不是必须照搬的接口清单。最终方案应由性能测试、CAXA API 能力和线程安全约束决定。

### 5.3 CAXA/COM 约束必须显式处理

- 明确 COM 对象的创建线程、调用线程和释放线程约束。
- 如果 CAXA API 要求 STA 或单线程访问，不能为了并发而在多个线程并行访问同一 COM session。
- 可在 helper 内采用串行执行队列、批量命令或多个隔离 session，但必须有现场验证。
- Python 层的并发不能破坏 helper 登录态、COM 对象生命周期或 CAXA 缓存一致性。
- 账号/服务器切换必须隔离 session、缓存和请求结果。
- 只读 SQL 必须使用固定 allowlist；不得提供任意 SQL、表名或连接参数入口。
- `NOLOCK` 等读取方式可能观察到不同时间点的数据。多条 SQL 结果不得宣称来自同一事务快照，除非实现确实提供该保证。

### 5.4 EAP fallback 原则

- fallback 必须在同一 section 契约下返回一致的领域数据。
- fallback 失败时返回 `ERROR` 或 `PARTIAL`，不能回退成空集合。
- 不允许 SQL 父链失败后调用一个重型完整导航命令，只为了掩盖窄查询失败。
- 如果 fallback 会触发刷新、枚举或重型对象访问，必须记录其成本，并确保不会成为基本点击的隐式步骤。
- 每种 fallback 的触发条件、数据来源、完整性和警告必须可观测。

---

## 6. 缓存架构：按新领域模型设计，而不是保护旧 SQLite schema

### 6.1 缓存是派生数据

缓存可以随时重建。新 schema 是否兼容旧 schema 不属于验收目标。

允许：

- 删除旧数据库；
- 改变表结构；
- 将单节点表改为对象/边/路径/节点实例分表；
- 重写 node ID 规则；
- 引入 schema version；
- 改变缓存合并、分页和索引算法。

不允许为了减少迁移工作量而牺牲身份稳定性、路径正确性或并发一致性。

### 6.2 缓存应表达的数据

最终 schema 应根据访问模式设计，至少要考虑：

- account/server/cache namespace；
- Part 对象身份；
- Product 与 canonical ProductFolder；
- 稳定关系边身份（包括 link ID/class ID）；
- DesignNode 路径实例；
- children 集合的加载状态、分页 cursor 和集合 generation；
- section 来源、观察时间、完整性、新鲜度；
- schema version；
- 请求 generation / commit version；
- 必要的索引和清理策略。

不要求必须采用上述每一张表；但不能丢失这些语义。

### 6.3 Freshness 与完整性

- `LOADED` 不等于永远新鲜。
- 缓存记录应区分完整性与新鲜度。
- 至少要能表达 `fresh/stale/unknown` 或等价语义。
- 明确 TTL、显式刷新、stale-while-revalidate 和失败后旧数据保留策略。
- helper 内部 CAXA cache 与 Python SQLite cache 是两层不同缓存，不能把 SQLite 更新时间当成 CAXA 数据新鲜度证明。
- 分页集合应有 collection generation；不同时间的页不能拼成一个貌似完整的 children 集合。
- 失败刷新时，旧数据可以保留供展示，但必须标记 stale，不能伪装成此次请求成功。

### 6.4 并发提交与防旧结果覆盖

UI request ID 只能保护 UI 回调，不能自动保护 SQLite。

缓存提交必须有独立授权上下文，至少能验证：

- account/cache namespace；
- 目标对象/节点/section；
- request generation 或单调 commit version；
- collection generation（针对分页集合）；
- 取消状态；
- 数据完整性；
- 结果来源和观察时间。

要求：

1. 请求版本在任务开始/提交请求时分配，不能在结果返回时才分配。
2. 数据库事务内完成 compare-and-set，旧 generation 不得覆盖新 generation。
3. 取消、账号切换、缓存路径变化和不完整分页不得把集合标为 complete。
4. UI 失去焦点不一定意味着只读结果无效；若同账号、同缓存命名空间且数据完整，允许作为后台预热提交。
5. UI 回调有效性和缓存提交有效性分开判断。
6. 多进程/多线程写入应有明确事务边界与锁策略。

### 6.5 账号隔离

- 缓存身份必须包含实际账号/服务器作用域。
- 不得把密码明文写入缓存路径或可读 meta；可使用安全哈希/稳定匿名标识。
- 账号切换后旧请求不得写入新账号缓存。
- fixture/offline cache 也必须与真实账号缓存隔离。

---

## 7. 并发、取消与任务调度

### 7.1 请求级取消

- 页面取消一个请求，不得终止其他页面或其他 section 的共享服务会话。
- 区分 request cancellation、session shutdown 和 process termination。
- helper session 只能由明确的 session owner 关闭。
- 取消 token 应在 section 边界、分页边界、文件处理边界检查。
- 若正在执行的 COM 命令不可中断，应说明取消是“停止后续步骤/丢弃结果”，不能伪装成命令已被硬中断。

### 7.2 避免共享 abort 的跨页面影响

当前服务若采用跨页面共享且 `abort()` 会终止整个 helper bridge，则任何页面都不能随意调用该方法取消一个普通查询。

可选方案包括：

- 每页独立 helper session；
- 一个明确的 session manager + 请求级队列；
- helper 进程内多请求调度；
- 其他经验证的隔离方式。

不预设必须保留“每页一个 QueryService”或“全局单例”；由会话生命周期、COM 约束和性能测试决定。

### 7.3 优先级与公平性

至少区分交互前台任务和后台任务：

- 前台：basic、路径定位、文档、用户主动展开 children；
- 后台：文件大小、预取、可延后目录刷新。

要求：

- 后台工作不能长期占满前台通道。
- 前台可优先，但后台不能永久饥饿。
- 大批量任务应在文件/分页边界让出执行机会。
- single-flight 去重必须以账号、对象、section、generation 等完整身份为键，不能把不同上下文的请求错误合并。

---

## 8. UI 消费边界

### 8.1 公共解析层不依赖 UI

公共领域/解析模块不得导入 Qt 页面、QWidget、QTreeWidget、上传 manifest 或计划节点类型。

页面可以拥有自己的 view model 和展示逻辑，但不能各自重新实现 Part 路径解析。

### 8.2 QueryPage

- 搜索只负责候选；选择后按候选 `part_id` 解析。
- 树节点点击立即使用已有 ID/图号/名称渲染基础信息。
- basic、documents、context、sizes 分开请求、分开更新。
- 不等待文件大小或全量 children 才展示基本内容。
- 路径定位统一调用公共定位能力。
- 页面不直接调用底层 Part SQL/helper 命令。
- 删除旧页面内重复的 ProductFolder、owner/root/children 编排。
- 文档、版本、流程、PDF 预览和导出继续保留正确行为，但消费新契约。

### 8.3 UploadDesignTreePanel

- 搜索使用公共候选能力。
- 上传行定位先构造明确的 intent/hints，再调用公共定位能力。
- 冷缓存定位不能直接取第一个 folder path。
- children 懒加载、分页和 fallback 使用公共数据访问/加载能力。
- 上传计划 overlay、计划节点、菜单、拖放和选择同步继续留在上传侧。
- 计划节点不能污染基础树缓存。
- 只读定位服务返回真实对象/路径证据，不负责决定上传计划如何展示。

### 8.4 两个页面不要求合并成同一个树控件

可以共享路径展开、祖先定位、保留其他展开分支等纯展示算法；但不应因此合并两个页面的 QWidget、样式、菜单、角色数据和业务状态。

---

## 9. 真实写操作隔离

- Resolver、Locator、Loader、Store 等只读组件不得暴露 CAXA 写操作。
- `borrow_process_document`、上传、创建 Part、建立/删除关系、流程写入等必须留在独立 command/use case。
- 写操作继续遵守 EAP 写入边界、确认要求、非幂等操作不自动重放和结果不确定时待核实等既有规则。
- 本次只读重构不得修改主分支成熟上传状态机。
- 如 Qt6 预览分支需要触发写操作，只能通过现有业务协调边界发起，不得从 PartContext 中直接调用。

---

## 10. 错误、观测与诊断

### 10.1 错误分类

至少区分：

- `NOT_FOUND`
- `AMBIGUOUS`
- `INVALID_INPUT`
- `IDENTITY_MISMATCH`
- `ACCESS_DENIED`
- `SESSION_UNAVAILABLE`
- `QUERY_FAILED`
- `TIMEOUT`
- `CANCELLED`
- `PARTIAL_DATA`
- `STALE_DATA`
- `CYCLE`
- `DEPTH_LIMIT`
- `PROTOCOL_ERROR`

具体枚举可以调整，但 UI 和测试必须能区分“没有数据”与“没有成功读到数据”。

### 10.2 观测字段

每个请求/section 至少可追踪：

- request ID；
- account/cache namespace（脱敏）；
- Part/Product/关系目标 ID；
- 命令与 section；
- source（SQL/EAP/cache/fallback）；
- started/finished/observed 时间；
- duration；
- completeness；
- warning/error category；
- cache hit/miss/stale；
- request generation/collection generation；
- 是否发生 fallback；
- 分页次数与记录数量。

不得记录密码、token 或其他敏感凭据。

---

## 11. 测试与验收

### 11.1 领域单元测试

- `part_id` 与 DesignNode identity 分离。
- 同一 Part 多 Product/多路径/多节点。
- 同一 parent-child 多 link 的消歧。
- `TRUE/FALSE/UNKNOWN` 关系解析。
- 唯一 owner chain。
- 多 owner parent -> `AMBIGUOUS`。
- 无 parent、无 root、目标本身是 root。
- borrow display 只接受明确父节点/link。
- cycle、depth limit。
- identity mismatch。
- ProductFolder canonicalization、root reachability、Product membership。
- 多目录候选不取第一个。
- section `EMPTY` 与 `ERROR/PARTIAL` 区分。

### 11.2 helper 协议测试

- 成功非空、成功空、失败、部分成功。
- 缺字段、错误类型、未知 protocol version。
- `reference` 的 bool/int/string/null/DBNull/非法值。
- SQL 成功与 SQL fallback。
- SQL/EAP 均失败。
- 超时、取消、helper 崩溃、响应丢失。
- 已知 Part ID 的轻量读取不枚举全部 children/parents/linked objects。
- 批量查询结果保留 link identity 和 completeness。
- COM/STA 线程访问符合实际约束。

### 11.3 缓存与并发测试

- 旧请求晚到不能覆盖新结果。
- 分页跨 generation 不能拼接。
- 部分分页不能标记 complete。
- 账号切换后旧请求不能写入新缓存。
- 取消后不提交不完整数据。
- UI 失焦但结果有效时允许后台预热（若设计支持）。
- 多线程/多进程事务竞争。
- schema version 不匹配时按设计重建，不误读旧数据。
- stale 数据展示与刷新失败行为。

### 11.4 UI 回归测试

- 搜索唯一结果、重复图号、多候选。
- 已知 ID 节点点击不重复搜索。
- 查询页 basic/documents/context 分别加载。
- 目标路径展开并保留其他展开分支。
- 多路径时明确选择，不误选。
- Upload 冷缓存定位与 QueryPage 结果一致。
- children 分页、取消和重复展开。
- 上传计划 overlay 不写入基础缓存。
- 计划节点、拖放、菜单、选择同步不回归。
- 文档/版本/流程/PDF 预览/批量导出不回归。

### 11.5 现场集成验收

在有 CAXA/EAP 的 Windows 环境执行：

- helper x86 编译与启动；
- 登录、会话退出和账号切换；
- 真实 Part 基础信息、父边、子边、Product root、ProductFolder、documents 只读对比；
- SQL/EAP fallback；
- 多路径/借用/重复关系样本；
- 查询页与上传页定位结果对照；
- 前台交互与后台文件大小任务竞争；
- 取消、窗口关闭和 helper 崩溃恢复；
- 只读现场对比，不触发任何真实写操作。

### 11.6 性能验收

旧 `VALIDATION.md` 中的历史耗时只能作为参考，不是新架构必须继承的性能上限，也不是当前现场基线。

重构前重新测量并记录：

- 已知 Part ID 的 basic；
- 搜索候选；
- owner path；
- ProductFolder canonicalization；
- children 首屏与分页；
- documents；
- sizes；
- 冷 session 与热 session；
- 多页面前台任务竞争。

重构后用同一环境、同一 fixture/样本比较：

- 已知 ID 点击不得触发重复 search/navigation；
- 基本信息不能被 documents/sizes/全量 children 阻塞；
- 路径定位不应为创建目标链而读取全部兄弟节点；
- 查询往返数、COM 调用数、SQL 次数和端到端耗时均应有记录；
- 若新方案引入额外成本，必须有正确性或一致性收益作为依据。

---

## 12. 实施顺序与提交策略

这是按依赖安排的施工顺序，不是兼容旧架构的渐进迁移。每个阶段都应有可运行测试，但最终交付必须是完整新架构。

### Phase 0：重新确认基线

- 记录当前分支 HEAD、工作区状态和相关文件版本。
- 固化现有单测结果、fixture、性能测量和现场样本。
- 不以旧测试数量作为质量证明；补充缺失的领域和并发测试。
- 明确本次仅改 `feat/qt6-frontend`。

### Phase 1：领域模型与契约

- 完成 Part、Product、Folder、Edge、DesignNode、DesignPath、PartContext、SectionState、Evidence/Freshness 的定义。
- 完成搜索、按 ID 解析、section、定位和错误协议。
- 明确 owner/borrow 规则及多路径歧义。
- 通过纯单元测试。
- 此阶段不要求先复用任何旧 Python API 或 SQLite 表。

### Phase 2：数据访问协议与 helper

- 根据契约设计只读命令和统一 response envelope。
- 决定哪些旧命令复用、拆分、合并或删除。
- 明确 COM/STA/session 生命周期。
- 实现 Python adapter/transport 和 helper 协议测试。
- 不允许为了保留旧调用点而设计新协议。

### Phase 3：缓存与一致性

- 根据新领域模型设计 schema。
- 实现 account isolation、generation/CAS、collection generation、freshness 和原子提交。
- 旧缓存可清空重建。
- 完成并发、分页、取消和账号切换测试。

### Phase 4：解析与定位服务

- 实现按 ID section resolver 和 DesignPath 定位。
- 完成 owner、borrow、ProductFolder、root、cycle、ambiguity 等测试。
- 对路径证据和 fallback 可观测。

### Phase 5：Qt 页面切换

- QueryPage 全部改为新契约。
- UploadDesignTreePanel 全部改为新契约。
- 保留各自 UI 和上传计划 overlay。
- 删除页面内重复的旧路径解析和缓存写入逻辑。

### Phase 6：删除旧实现

- 删除不再使用的旧 API、helper command、包装函数、缓存字段和重复编排。
- 不保留无调用方的兼容层。
- 不保留运行时新旧开关。
- 清理后进行静态搜索，确认旧调用链不存在。

### Phase 7：整体验收

- 全量单测、类型/静态检查（项目已有工具范围内）、compileall。
- helper x86 编译。
- Qt 启动与 UI 冒烟。
- fixture、并发和现场只读验收。
- 性能对比。
- 确认主分支文件/上传状态机未被修改。

---

## 13. 明确禁止的实现方式

1. 围绕现有 `CaxaQueryService` 或 `DesignTreeCache` 的方法签名反向设计新架构。
2. 因为已有 SQLite schema 就默认只允许加列，不允许重建。
3. 因为已有 helper 命令就强制新 Resolver 继续调用它们。
4. 把旧模块名、类名、目录结构视为必须保留的公共 API。
5. 已知 `part_id` 后重新按图号搜索或调用完整 navigation 识别对象。
6. 用 `[]` 同时表示空数据、失败、歧义、环和不完整。
7. 把 `reference` 未知值默认解释为 owner 或 borrow。
8. 用 `folder_paths[0]`、`products[0]`、`find_part_nodes()[0]` 决定路径。
9. 将借用父级当作 owner root。
10. 用重型 `part_info` 作为轻量 Part 点击接口。
11. 用完整 navigation fallback 掩盖窄父链查询失败。
12. 新增一个没有明确性能证据和契约边界的“大而全” helper 命令。
13. 跨页面共享可被任意页面 `abort()` 的 helper session。
14. 仅靠 UI request ID 防止 SQLite 旧结果覆盖。
15. 将不同时间分页结果拼成 complete children 集合。
16. 将上传计划节点写入基础设计树缓存。
17. 将 CAXA 写操作放入只读解析/定位层。
18. 为了“渐进迁移”保留长期双轨、兼容开关或旧接口包装层。
19. 将主分支成熟上传状态机纳入本次重构范围。
20. 为了架构整洁而引入不必要的通用框架或过度抽象。

---

## 14. 代码评审检查清单

### 领域与契约
- [ ] Part object identity 与 DesignNode path identity 分离。
- [ ] Edge 有稳定身份，保留 link ID/class ID。
- [ ] owner/borrow 语义严格区分。
- [ ] `UNKNOWN` 关系类型不会被默认归类。
- [ ] section 状态与路径结论分离。
- [ ] `EMPTY`、`ERROR`、`PARTIAL` 可区分。

### 查询与 helper
- [ ] 已知 ID 直接按 ID 解析。
- [ ] Search 不隐式加载完整上下文。
- [ ] helper 协议有版本和统一错误 envelope。
- [ ] fallback 不伪装成空结果。
- [ ] COM/STA 与 session 生命周期明确。
- [ ] 只读命令不暴露任意 SQL。

### 路径与缓存
- [ ] ProductFolder canonical 且 root-reachable。
- [ ] Product membership 已核验。
- [ ] 多路径不会静默取第一个。
- [ ] 缓存可按新 schema 重建。
- [ ] account isolation 正确。
- [ ] generation/CAS 防止旧结果覆盖。
- [ ] 分页集合有独立 generation。
- [ ] freshness 与 completeness 分开记录。

### UI 与业务边界
- [ ] QueryPage 使用公共解析/定位能力。
- [ ] UploadDesignTreePanel 使用公共解析/定位能力。
- [ ] 两个页面 UI 仍可独立。
- [ ] 上传计划 overlay 仍由上传侧拥有。
- [ ] 计划节点不写入基础缓存。
- [ ] 只读层没有 CAXA 写操作。
- [ ] 主分支上传状态机未被修改。

### 清理与验收
- [ ] 旧调用链已删除。
- [ ] 没有长期双轨或兼容开关。
- [ ] 单元、helper、缓存并发、UI 和现场测试通过。
- [ ] 性能数据有重构前后对比。
- [ ] Qt6 预览分支完整切换后再作为整体交付。

---

## 附录 A：当前代码审查中已知的风险点（作为测试线索，不是架构约束）

以下是审查当前实现时发现的具体风险。它们用于指导测试和避免重复踩坑，不代表新架构必须沿用当前函数或模块。

1. `build_owner_chain_to_roots()` 以空列表表示多种失败原因，无法区分无父级、歧义、查询失败、root 缺失、环和深度超限。
2. Python 多处对 `reference` 使用 `bool(value)`；字符串 `"false"` 会被解释为 True。
3. C# `ParseReferenceFlag()` 对解析失败默认 false，可能把未知关系当作 owner；两端语义不一致。
4. `part_parents_sql` / `part_children_sql` 等返回值需要统一检查 helper 的 `ok`，避免失败响应缺少数组时被转成空集合。
5. 当前 `query_part_navigation` 是重型导航流程，不适合已知 Part ID 的轻量读取。
6. 当前 `part_info` 会枚举 children、parents、products、linked objects 等信息，不应被当成轻量 basic 查询。
7. 当前多条只读 SQL 可能使用 `NOLOCK`，不能宣称这些查询组成同一事务快照。
8. 当前 `CaxaQueryService._call()` 串行化 helper 请求；当前 `abort()` 可能终止整个 bridge，会产生跨请求/跨页面取消风险。
9. 当前页面 request ID 不能单独保护后台 worker 的 SQLite 写入。
10. 当前缓存节点 ID 规则中，Part 节点按 parent node + Part ID 区分是合理方向，但重复 link 的身份仍需稳定化，不能依赖插入顺序。
11. 当前 children 分页若缺少集合 generation，可能把不同时间的页合并为错误集合。
12. 当前 QueryPage 对 ProductFolder 有 root-reachable 与 membership 校验；Upload 冷定位存在直接取首个 folder path 的不一致风险。
13. `find_part_nodes(part_id)` 返回多个节点是正常情况，调用方必须依据路径上下文消歧。
14. `borrow_process_document()` 是实际写入操作，必须留在独立写用例中。
15. 上传计划 overlay 与只读基础树缓存必须继续隔离。

## 附录 B：历史性能数据的使用限制

仓库历史记录中曾出现以下耗时区间：简单 Part 查询约 243–577ms、重型导航约 654ms、父链约 547ms、documents 约 325ms、多个文件大小补全约 979ms、冷 session 额外约 1.9s、搜索约 30–60ms。

这些数字不是本次重构的现状测量，也不是必须达到的验收阈值。施工前必须在当前分支、当前现场环境重新测量；之后用相同环境和样本进行对比。

## 附录 C：本规范与旧文档的关系

- 本文件是本次重构施工要求的整合最新版。
- 原 `docs/IMPLEMENTATION.md` 第十五节可作为现状背景，但其中任何具体模块、接口、缓存结构或实施建议都必须服从本文件第 0 节的最高原则。
- 前两份评审文档中的具体接口和实现方案均为候选设计，不构成必须保留的约束。
- 如实现过程中出现更好的领域模型或更简单可靠的架构，可以调整本文件中的模块划分和具体 API；但必须保留业务语义、数据完整性、路径正确性、并发安全和验收要求。
- 本次不直接修改 GitHub 仓库；本文件供后续施工和代码评审使用。
