# Qt6 预览分支：PartContext 与设计树定位重构施工补充规范

> 本文是 `docs/IMPLEMENTATION.md` 第十五节《统一 Part 上下文、设计树定位与查询解析（直接重构方案）》的补充评审与施工约束，不替代第十五节。两者冲突时，本文列出的明确修订项优先；原方案中未被本文修改的边界和决策继续有效。
>
> 审查目标分支：`feat/qt6-frontend`  
> 主要核对文件：`app/query_service.py`、`app/design_tree.py`、`app/query_logic.py`、`app/caxa/caxa_helper/caxa_helper.cs`、`app/qt_ui/query_page.py`、`app/qt_ui/upload_design_tree.py` 及相关测试。
>
> 本文基于当前分支文件的静态审查编写；没有修改仓库代码，没有编译 C# x86 helper，也没有连接真实 CAXA 环境执行测试。

---

## 1. 总体结论

**第十五节的目标架构可行，可以作为直接重构的主方案。** 不需要退回兼容旧接口的渐进方案，也不需要把两个 Qt 页面合并成一个 QWidget。重构应在同一功能分支内完成所有调用点切换，完成验收后再作为一个整体进入下一预览版。

但第十五节当前仍偏向“模块和职责设计”，尚未完全达到可以让多个实现任务并行施工、且不会各自解释接口语义的程度。施工前建议将本文第 2 至第 8 节纳入实现约束，尤其是以下五项：

1. 所有只读数据访问必须保留成功、空结果、部分结果、失败、取消等状态，不能把失败包装成空列表。
2. `reference` 必须具备严格、可表达未知的解析语义；未知关系绝不能默认成 owner 或 borrow。
3. Part 关系的缓存节点必须有稳定的 link 身份，不能依赖“先出现的关系占用基础 node_id”。
4. 缓存必须对“节点字段”和“某父节点的 children 集合”分别进行版本保护；仅在节点行上增加一个 `write_seq` 不够。
5. 请求取消、single-flight、后台刷新和缓存新鲜度需要有明确语义，避免 UI 已取消但后台仍错误提交，或一个页面取消时影响另一个页面。

另外，当前代码中已经存在与这些要求直接相关的风险：

- `CaxaQueryService.part_parents_sql()`、`product_root_parts_sql()`、`part_children_sql()` 没有统一检查 helper 响应的 `ok` 字段；错误响应可能表现为空集合。
- `CaxaQueryService.documents()` 直接把响应交给 `normalize_documents()`，没有在服务边界处理 helper 的 `errors` 字段和部分读取语义。
- `query_logic.build_owner_chain_to_roots()` 将无根、无父、多个父级、环、深度超限、读取异常等情况都折叠为 `[]`。
- `query_logic.normalize_navigation()` 使用 Python `bool()` 归一化 `reference`；字符串 `"false"` 会被判为 True。
- C# helper 的 `ParseReferenceFlag()` 对 null、DBNull 和无法识别的字符串回退为 false；父级/子级读取代码的局部异常处理也会把关系标志默认成 false。
- `DesignTreeCache._insert_part_children_rows()` 以 parent + part 作为基础 node_id，只有发现重复 ID 才追加 link ID；重复页重放时存在关系覆盖风险。
- 当前 children 页缓存更新是直接追加或替换，没有独立的集合 generation 来隔离一轮完整刷新和上一轮残留数据。

因此，建议按第十五节直接重构，但不要把这些旧行为带进新接口。

## 2. 对第十五节的明确修订

### 2.1 修订 15.6：读取接口不得返回“看似成功的空列表”

现有 `CaxaQueryService` 的部分包装函数只提取 `response.get("items")` 或 `response.get("parents")`，没有统一判断 `response["ok"]`。当 helper 返回 `{ "ok": false, "error": ... }` 时，调用方可能收到 `[]`，从而把读取失败当成“没有父级”或“没有根 Part”。

新架构必须在 `PartReadPort` 边界处理 helper 响应，不允许页面或 Resolver 自己猜测 `ok`、`complete`、`errors` 的含义。

**修订要求：**

- `PartReadPort` 的每个方法返回带状态的结果对象，而不是直接返回 `list` 或 `dict`。
- `ok=false` 必须变成 `ERROR`，保留 helper error、命令名和诊断信息。
- `ok=true` 但 `complete=false` 或存在未解决的读取错误时，按实际返回内容标记 `PARTIAL` 或 `ERROR`。
- 只有明确完成的查询且结果数量为零，才允许标记 `EMPTY`。
- helper 响应中的 `source`、`elapsed_ms`、`count`、`has_more`、`next_serial`、`next_link_id`、`errors`、`warnings` 等字段必须由适配层保留，不得在转换成领域 DTO 时丢弃。
- 不要用异常作为唯一的失败载体。网络/进程故障可抛出传输异常，但 helper 返回的业务错误、无数据和部分数据仍应通过有类型的结果表达。

特别需要检查 `documents()`：当前 helper 文档命令即使捕获到部分枚举异常，也可能以 `ok=true` 返回 `documents` 和 `errors`。新适配层必须将其映射成 `PARTIAL`（有部分文档）或 `ERROR`（没有可用文档且读取失败），不能把它当作完整 `LOADED`。

### 2.2 修订 15.4：`reference` 必须是三态数据

`reference` 的业务含义是区分 owner relation 与 borrow relation。它是路径算法的关键证据，不是可以宽松转换的普通显示字段。

建议领域层定义：

```python
class ReferenceState(Enum):
    OWNER = "owner"          # 已确认 reference=False
    BORROW = "borrow"        # 已确认 reference=True
    UNKNOWN = "unknown"      # 缺失、格式异常或来源不可信
```

禁止以下写法出现在新解析链路中：

```python
bool(raw.get("reference"))
```

严格解析规则：

- 布尔 `False/True` 分别映射 OWNER/BORROW。
- 明确数值 `0/1` 可以映射；超出约定范围的数值视为 UNKNOWN。
- 明确文本 `false/true`、`no/yes`、`0/1` 及已验证的 CAXA 本地化值可以映射。
- null、空字符串、无法识别的枚举值、读取异常均映射 UNKNOWN。
- UNKNOWN 不得参与 owner 路径，不得被当作 borrow 展示路径；必须保留警告并使相关路径结果至少为 INCOMPLETE。

C# helper 也应采用同一原则。当前 `ParseReferenceFlag()` 对 null/DBNull 和异常输入默认 false，调用处 catch 后也写 false，这会把“无法读取”伪装成“非借用”。应改为 `TryParseReferenceFlag(out bool value)` 或返回可空布尔，并把 UNKNOWN 传递到 Python。不要只修 Python，因为 helper 已经可能提前把未知值变成 false。

另外，`query_logic.normalize_navigation()`、`normalize_documents()` 和 `CaxaQueryService.part_parents_sql()` 中所有涉及借用标志的归一化路径，都应使用同一个严格解析函数。

### 2.3 修订 15.7：Part 节点身份必须以关系边为基础

当前缓存基础 ID：

```text
part:{parent_node_id}:{part_id}
```

重复关系出现时再补 `:l{link_id}`。这种“首条关系占基础 ID、后续关系带后缀”的分配方式依赖到达顺序，不适合作为稳定身份：

- 分页重试同一条 link 时，基础 ID 可能已被另一条关系使用。
- 多条相同 child Part 的 link 顺序变化时，原基础 ID 对应的实际 link 可能改变。
- 重放已写入的重复页时，如果候选 `:l{link_id}` 已存在，当前逻辑可能回退到基础 ID 并覆盖另一条边。
- 同一 Part 在同一父 Part 下存在 owner/borrow 或多条不同 link 时，仅靠 child Part ID 无法区分关系。

**新规则：有可靠 link 身份时，始终使用稳定关系 ID，不再只对重复项追加 link ID。**

建议：

```text
part-edge:{parent_node_id}:{link_class_id}:{link_id}
```

节点记录仍保存 `object_id=child_part_id`。若 link ID 缺失：

- 如果可以证明同一 parent-child 只有唯一关系，可以使用明确标记的 fallback key；
- 如果存在多个候选关系或不能证明唯一，标记 INCOMPLETE/AMBIGUOUS，不得用列表序号伪造稳定 ID。

同时，`PathEdge` 至少需要包含：

```python
PathEdge(
    parent_kind,
    parent_id,
    child_kind,
    child_id,
    link_class_id,
    link_id,
    reference_state,
    serial_no,
)
```

`reference_state` 不应只保留 bool。`link_class_id` 和 `link_id` 应作为边的身份组成部分；对 Part-Part SQL，helper 当前输出 link ID，但 Python 正规化应完整保留。父级 SQL 当前没有显式输出 `link_class_id`，建议 helper 一并输出，避免在多个关系类型混用时依赖 Python 硬编码推断。

Product-Part 根关系与 Part-Part 关系是不同边类型。`DesignPath` 应明确其 `edges` 是仅表示 Part-Part owner 链，还是包含 Folder-Product、Product-Part 根关系；不要用一组只有整数 ID 的通用边而丢失端点类型。 当前 `product_root_parts_sql` 查询只返回 root Part 的对象字段，没有返回 Product-Part link ID/serial；若最终 DesignPath 需要把 Product-root membership 作为可追溯边，helper 必须补出该关系身份。

### 2.4 修订 15.8：节点版本和 children 集合版本分开

`write_seq` 不能只作为 nodes 表每行的单一写版本。至少需要区分：

1. **节点事实版本**：Part 的身份、名称、属性、reference 等节点字段。
2. **children 集合版本**：某个 parent node 的直接关系集合，包括分页进度、完成状态和关系边集合。

一次刷新 children 是针对一个集合的整体任务。旧请求 A 开始、更新请求 B 后开始，B 先完成后 A 才返回时，A 不得把 B 的新集合覆盖掉。更重要的是：A 的第一页和 B 的第二页不能拼成一个逻辑上不存在的 children 列表。

建议定义：

```python
CacheCommitContext(
    account_key,
    cache_path,
    request_id,
    session_generation,
    node_write_seq,
    children_generation,
    expected_parent_node_id,
    page_cursor,
    cancellation_state,
    complete,
)
```

规则：

- 版本由 SQLite 在事务内原子分配，不能只靠各页面进程内计数器。
- 请求开始刷新某个 parent 的 children 集合时，分配新的 `children_generation`。
- 每一页必须写入相同 generation；页游标、父节点、账号和 generation 全部匹配才能提交。
- 只有最后一页明确 `has_more=false` 且本轮没有取消、错误、重复/断页异常时，才能把该 generation 标记 complete。
- 新 generation 开始后，旧 generation 可以继续供 UI 作为 stale 快照展示，但不能混入新 generation 的 children。
- 新 generation 完整后，在同一事务中切换 active generation，并清理旧集合；如果新一轮失败，保留旧 active 快照并标记 stale，不能让失败刷新破坏旧缓存。
- `append_part_children()` 必须具备幂等语义：同一页、同一 link 重放不会重复插入，也不会覆盖不同 link。
- 账号、cache path 或 session generation 不匹配的提交必须拒绝；返回明确的 `REJECTED_STALE`/`ACCOUNT_MISMATCH` 等结果，不能静默成功。

实现可以用 staging 表，也可以在同一 nodes 表中增加 generation 并维护 active generation；不要求引入 ORM。关键是集合版本必须与节点字段版本分开。

### 2.5 修订 15.9：请求级取消不能等同于 helper 进程终止

当前 `CaxaQueryService.abort()` 会提升 cancel generation，并停止/abort 当前 bridge。它实际上是会话/传输层级取消，不是一个独立命令的安全 Future 取消。

新架构中的 `CancellationToken` 需要定义三个层次：

- **排队前取消**：任务尚未开始，可立即从调度队列移除。
- **命令边界取消**：当前 CAXA 命令已完成，在 Resolver 的 section 边界、分页边界检查 token；后续命令不再发送。
- **进行中命令取消**：只有 bridge/helper 已明确支持命令级取消时才可真正中断。否则只能标记调用方不再接受结果，等待当前命令完成；不能宣称已经即时停止 CAXA 操作。

因此：

- 用户切换 Part 或关闭局部面板时，默认取消该请求的后续编排和 UI 回调，不要直接调用 `service.abort()`。
- 只有关闭/重建当前 QueryService 会话，或用户明确要求终止整个服务会话时，才使用 helper 级 abort。
- 当前命令结束后必须检查 token，再决定是否继续请求下一个 section 或分页。
- 被取消的请求不得提交 complete 缓存；如果命令结果本身是完整、只读、同账号且未因会话中断而不可信的数据，可按明确策略作为预热数据，但必须与“请求取消”及“数据有效性”分开判断。
- 一个页面的取消不能取消另一个页面的 helper 会话。第十五节规定两页面各自持有 Service/Resolver，应保持。

### 2.6 修订 15.5/15.9：single-flight 应按 section 去重且取消隔离

仅用 `(part_id, sections, generation)` 作为 single-flight key，只能合并完全相同的 section 集合。以下情况仍会重复读取：

- 请求 A 要 `basic + products`；请求 B 同时要 `basic`。
- 请求 A 要 `basic + documents`；请求 B 要 `documents`。
- 页面点击同一节点两次但第二次只补另一个 section。

建议按 `(account_key, part_id, session_generation, section_name)` 进行 section 级 single-flight；Resolver 再把调用方需要的 section 组合成 PartContext。

取消也必须按 waiter 隔离：一个页面取消自己的等待，不应取消仍被另一个调用方需要的共享 section 读取。可通过 waiter/subscriber 计数实现：调用方取消时只解绑自己；当无等待者且任务尚未进入不可中断命令时，才取消后续编排。

不要让两个页面跨 helper 会话共享正在执行的底层命令。可共享的是账号缓存和领域结果，不是可被任一页面终止的 COM/helper 会话。

---

## 3. 建议补充的正式接口契约

第十五节 15.3 的模块划分合理，但建议增加一个明确的接口契约小节。以下是建议签名，不要求逐字照抄；施工时必须保持同等语义。

### 3.1 通用读取结果

```python
class ReadState(Enum):
    LOADED = "loaded"          # 已成功读取，且结果完整
    EMPTY = "empty"            # 已成功读取，确认没有记录
    PARTIAL = "partial"        # 有可用数据，但读取不完整或有局部错误
    ERROR = "error"            # 没有可安全使用的结果
    CANCELLED = "cancelled"    # 请求已取消

@dataclass(frozen=True)
class ReadResult(Generic[T]):
    value: T | None
    state: ReadState
    source: str
    started_at: datetime
    completed_at: datetime
    complete: bool
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    timing_ms: int | None = None
    request_id: str = ""
    account_key: str = ""
    session_generation: int = 0
```

约束：

- `LOADED` 必须 `complete=True` 且 value 有效。
- `EMPTY` 必须是完整读取确认的空结果，不允许由缺少字段或 helper error 推导。
- `PARTIAL` 可携带部分 value，但 `complete=False`；调用方必须显式接受部分结果。
- `ERROR/CANCELLED` 不提供可被当成正常空集合的 value。
- section 自己有独立来源与时间，不使用一个全局 `source="SQL"`。
- `complete` 表示本次读取任务完整，不代表它与其他 SQL/EAP 命令处在同一事务快照，也不代表缓存永不过期。

Python 若尚未支持所需语法版本，可用 `Generic[T]` 实现，不以语法糖为目标。

### 3.2 PartReadPort

```python
class PartReadPort(Protocol):
    def search_parts(self, query: PartSearchQuery) -> ReadResult[PartSearchResult]: ...
    def get_part_basic(self, part_id: int) -> ReadResult[PartBasic]: ...
    def get_part_parents(self, part_id: int) -> ReadResult[list[PartParentRelation]]: ...
    def get_product_root_parts(self, product_id: int) -> ReadResult[list[PartRef]]: ...
    def get_product_folder_paths(self, product_id: int) -> ReadResult[list[CanonicalFolderPath]]: ...
    def get_products_in_folder(self, folder_path: CanonicalFolderPath) -> ReadResult[list[ProductRef]]: ...
    def get_part_children_page(self, part_id: int, cursor: ChildrenCursor | None, limit: int) -> ReadResult[ChildrenPage]: ...
    def get_part_documents(self, part_id: int) -> ReadResult[list[PartDocument]]: ...
    def get_document_sizes(self, document_refs: list[DocumentRef]) -> ReadResult[dict[DocumentRef, int]]: ...
```

说明：

- `PartReadPort` 只暴露领域所需的固定只读操作，不暴露任意 SQL、表名或连接参数。
- C# helper 的命令响应先由 `CaxaQueryService` 适配成 `ReadResult`，Resolver 不应该认识原始 JSON 字段。
- `get_part_basic()` 是新增的窄接口，只读 Part 标量字段，不枚举 Children、Parents、Products、关联对象或诊断关系。
- `get_part_parents()` 必须保留 `link_id`、`link_class_id`、`serial_no` 和三态 reference。
- `get_part_children_page()` 返回显式 cursor、has_more 和 page completeness，重复请求同一 cursor 必须幂等。
- 文档读取保留各记录的 document class/object ID 与 borrow relation ID；不得用图号、文件名或路径替代文档对象身份。
- `get_document_sizes()` 是低优先级元数据补全，不应成为 basic、定位或 documents 首屏的前置依赖。

### 3.3 DesignTreeStore

```python
class DesignTreeStore(Protocol):
    def get_node(self, node_id: NodeId) -> DesignTreeNode | None: ...
    def find_part_nodes(self, part_id: int) -> list[DesignTreeNode]: ...
    def find_folder_candidates(self, path: str) -> list[DesignTreeNode]: ...
    def get_children(self, parent_node_id: NodeId, generation: int | None = None) -> ChildrenSnapshot: ...
    def begin_children_refresh(self, parent_node_id: NodeId, context: CacheCommitContext) -> ChildrenGeneration: ...
    def append_children_page(self, generation: ChildrenGeneration, page: ChildrenPage, context: CacheCommitContext) -> CacheCommitResult: ...
    def finalize_children_refresh(self, generation: ChildrenGeneration, context: CacheCommitContext) -> CacheCommitResult: ...
    def abandon_children_refresh(self, generation: ChildrenGeneration, reason: str) -> None: ...
```

建议把现有缓存的 `replace_*`、`append_*` 作为内部实现方法，不让 UI 或 Resolver 直接依赖。`DesignTreeStore` 负责缓存一致性、节点/边身份和原子提交，不负责从 CAXA 获取数据。

### 3.4 PartContextResolver

```python
search(query: PartSearchQuery, token: CancellationToken | None = None) -> PartSearchResult

resolve(
    part_id: int,
    *,
    expected_identity: str = "",
    hints: ResolveHints | None = None,
    sections: frozenset[PartSection] = frozenset({PartSection.BASIC}),
    token: CancellationToken | None = None,
) -> PartContext
```

`PartContext` 是若干独立 section 的聚合对象，不是一个必须全成功的事务：

- basic 成功、documents 失败时，Part 属性仍然可以展示。
- products 成功、owner_chain 未请求时，不得把 owner_chain 当成 EMPTY。
- owner_chain 部分读取失败时，不能以已读到的一段父链冒充完整路径。
- 一个 section 重试不应清掉其他已成功且仍有效的 section。
- 请求的 section 必须明确记录；未请求 section 为 NOT_REQUESTED，禁止以 `None` 同时表示未请求和确认没有数据。

### 3.5 DesignTreeLocator 与 PathResolution

建议定义结构化状态和原因：

```python
class PathState(Enum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"
    INCOMPLETE = "incomplete"
    CYCLE = "cycle"
    CANCELLED = "cancelled"

@dataclass(frozen=True)
class PathResolution:
    state: PathState
    path: DesignPath | None
    candidates: tuple[DesignPath, ...]
    reason: str
    evidence: tuple[PathEvidence, ...]
    warnings: tuple[str, ...]
```

状态含义必须固定：

- `RESOLVED`：所有必需关系和 Product root 证据完整，并且在给定 intent/hints 下唯一。
- `AMBIGUOUS`：已经找到两个或以上有效候选路径，当前 hints 不足以选择。
- `NOT_FOUND`：必需数据读取完整，确认没有符合条件的路径/成员关系。应通过 `reason` 细分无 Product membership、无 owner parent、目标对象不存在等原因。
- `INCOMPLETE`：数据读取失败、缺字段、UNKNOWN reference、分页未完成、ProductFolder 索引不完整或根链证据不闭合，不能确认存在或不存在。
- `CYCLE`：沿真实 owner 边再次访问已访问节点；不能仅仅因为候选父级 ID 已在 `seen` 中就静默丢弃。
- `CANCELLED`：调用方取消，不得降级为 NOT_FOUND。

多个 owner parent、多个 Product root、一个 Part 属于多个 Product、多个 ProductFolder 路径，都应通过同一个候选路径集合模型进行消歧。

---

## 4. 路径算法的补充规则

### 4.1 owner chain 必须返回证据，而不只是 Part ID 列表

现有 `build_owner_chain_to_roots()` 对每级 parent 过滤 reference 后，只要唯一 parent ID 不满足条件就返回 `[]`；它还会把已访问节点从候选里过滤掉，无法区分真正的环和没有父级。

新算法建议采用显式 DFS/链式遍历，至少记录：

- 当前 Part ID、identity；
- 原始 parent relation rows（包括 owner、borrow、unknown）；
- 被选中的 edge（link class/id、serial、reference state）；
- 已访问节点集合；
- 到达的 Product ID 和 Product root Part ID；
- 遍历深度与退出原因。

不要在收集候选阶段删除环边；应先保留边，再在遍历时检测 cycle 并返回 CYCLE。环不一定意味着整个 Part 的所有路径都不可用：若图上还有另一条独立且完整的 owner 路径，算法可以分别评估候选，但环边自身不能进入有效路径。

### 4.2 多根、多产品、多目录必须统一建模

一个 Product 可以关联多个 root Part；一个 Part 也可能通过不同 Products 或 Folder 路径被定位。`DesignPath.root_part_id` 虽然是单值字段，但不能据此假设 Product 只有一个 root。

建议：

- 对每个 Product root 单独构建候选链。
- 每个候选必须从目标 Part 连续沿 owner 边到达其中一个有效 root。
- 结果按完整路径去重，而不是仅按目标 Part ID 去重。
- 如果有多个有效路径，先匹配显式 `product_id/folder_path/parent_id/link_id` hints；仍有多个时返回 AMBIGUOUS。
- 不能用 `products[0]`、`folder_paths[0]` 或 `root_parts[0]` 代替消歧。

### 4.3 borrow display 的最小定位证据

`BORROW_DISPLAY` 需要定位的是一条特定的借用关系，不是“这个 Part 的任意借用出现位置”。

- 显式 `link_id + link_class_id` 是最强定位键。
- `parent_id` 只有在该 parent-child 之间恰好只有一条有效 borrow link 时才足够。
- 同一 parent-child 有多条 borrow link 时，只有 parent_id 不够，必须继续要求 link ID 或返回 AMBIGUOUS。
- reference UNKNOWN 的关系不得显示成已确认的借用关系。
- borrow display path 不得被保存为 OWNER canonical path，也不得拿去验证 Product root 可达性。

### 4.4 ProductFolder 路径保留展示形式与比较键

现有路径 key 会做分隔符统一、去掉空段并 `casefold()`。新方案应把“用于显示/回传的 canonical path”和“用于缓存查询的 normalized key”分开：

```python
CanonicalFolderPath(display_path, lookup_key, product_id, evidence)
```

- canonical display path 保留 CAXA 返回的原始大小写和规范分段。
- lookup key 只用于查找，不可直接覆盖显示值。
- 如果 CAXA 的产品目录命名允许仅大小写不同的两个目录，当前 casefold key 会发生碰撞；施工时应以真实 CAXA 语义确认。如果不允许，写成经过验证的约束和测试，而不是默认为真。
- 不要擅自把 `.`、`..`、Unicode 兼容字符或全角字符折叠成另一个路径；只有 CAXA 接口明确规定等价时才能规范化。
- 缓存根可达、folder 查询成功和 Product membership 成功是三项不同证据，必须全部满足才可把路径标成 canonical。

---

## 5. 缓存新鲜度、分页与一致性

### 5.1 complete 和 fresh 是两个维度

`children_state=complete` 只表示上一次读取在当时完成了分页，不能表示当前 CAXA 数据仍然未变化。建议缓存元数据分别记录：

- `load_state`: unknown / partial / complete / error；
- `freshness`: fresh / stale / expired；
- `loaded_at` 与 `last_validated_at`；
- `source`、`account_key`、`session_generation`；
- `content_generation` 或集合 generation。

不要只依赖 `updated_at` 判断新鲜度。它可能只是本地写入时间，不一定是 CAXA 数据更新时间。

### 5.2 建议采用 stale-while-revalidate

- 已有 complete 缓存可立即用于首屏展示，但若超过对应 TTL，应标 stale 并后台刷新。
- fresh 缓存允许直接命中；stale 缓存允许临时展示，但不能冒充已验证的当前事实。
- 对定位结果，缓存可用于快速候选定位；如果业务要求确认当前 owner/borrow 关系，则需要刷新关键关系证据。
- 账号切换、服务器切换、helper 会话 generation 改变后，不应将旧 session 的结果标为 fresh。
- TTL 不建议在本文写死一个全局数值。按目录骨架、Product membership、Part basic、children 和 documents 分别设定；首轮可以保守配置，再用真实调用耗时和数据变化频率调整。

### 5.3 children 分页与刷新必须有代次

推荐流程：

1. 开始刷新 parent children 时分配新 generation。
2. 每页携带相同 generation、父节点 ID 和 cursor 写入 staging/新集合。
3. 相同 cursor 重试时按稳定 link identity 幂等 upsert。
4. 检测 cursor 是否前进；重复 cursor、重复 page token 或游标回退视为分页异常。
5. 收到 `has_more=false` 后，核对本轮错误、计数和 relation identity，才允许 finalize。
6. finalize 原子切换 active generation。
7. 取消/失败的 generation 不得被标成 complete，也不得和旧 active generation 混合。

目前 helper 的 children SQL 是按 `(SerialNO, OBJ_ID)` 做 keyset 分页，比 OFFSET 更合适；但 SQL 使用 `NOLOCK`，并发关系变更时仍不能保证所有页来自同一个数据库快照。应在结果中记录观察时间和页游标；如果现场验证发现并发变更会导致漏项/重复，应通过刷新后复核、稳定边 ID 去重或明确的重新扫描策略处理，不能把分页技术本身当成事务快照。

### 5.4 NOLOCK 与跨命令一致性边界

当前固定只读 SQL 使用 `WITH (NOLOCK)`。它不提供跨命令的事务快照，甚至单条读取也可能看到未提交/变化中的数据。因此：

- `complete=True` 仅代表本次命令/分页流程按接口规则完成，不代表整个 PartContext 在一个原子时刻读取。
- 每个 section 分别记录 `started_at/completed_at/source`。
- Locator 组合多个 section 时，应保留组成路径的证据，而不是只给最终路径一个 `source`。
- 对路径的关键身份关系，可用按 ID 的 `PartBasic` 或专门关系读取做一致性复核；身份不匹配时返回 INCOMPLETE/ERROR。
- 不因追求一致性擅自引入任意 SQL 或修改只读 allowlist；是否调整 SQL isolation 应单独经过 CAXA DAL 兼容性验证。


### 5.5 helper 内部索引也需要 freshness/invalidation

SQLite 不是唯一缓存层。当前 C# helper 的 ProductFolder path index 会在 `EnsureProductFolderPaths()` 首次访问后保存在 helper 进程的静态字段中，后续 `product_folder_paths` 读取可能复用该索引。新方案必须把它视为一个独立的 helper-session cache：

- helper 登录/会话切换时初始化或清空；
- 需要刷新目录事实时有明确的 invalidate/refresh 入口，不能只重建 Python SQLite 就假定 helper 索引已刷新；
- helper 内索引必须暴露 build time、complete/errors 和 session generation；
- 若索引构建存在局部错误，不得把缺失 Product path 当作确认无路径；
- 全局 `_productFolderPathErrors` 使任何一个目录错误都可能令整个 path index `complete=false`。这是安全但过度粗粒度的状态。建议进一步记录失败的目录/子树覆盖范围，让 Locator 区分目标 Product 的路径是否受影响；在无法证明不受影响时仍返回 INCOMPLETE。
---

## 6. 调度和性能策略

### 6.1 优先级闸门按单条 helper 命令调度

`PartContextResolver.resolve()` 是多段操作，不应独占 helper 直到整个 Context 完成。建议每条 PartReadPort 调用都是调度单元：命令完成后释放 helper 通道，由调度器选择下一条任务。

优先级：

1. INTERACTIVE：用户当前选择需要的 basic、路径证据、documents、children 当前页。
2. VISIBLE_PREFETCH：当前树展开附近、即将显示的相关节点。
3. BACKGROUND：文件大小、非当前分支预取、低优先级目录刷新。

不能只写“高优先级先于剩余后台项”，还要处理公平性：持续的 INTERACTIVE 流量不能让 BACKGROUND 永远饿死。建议引入等待时长 aging 或最大连续前台批次；后台任务按单文件/单页边界让出，不允许在队列里占住一个长事务。

### 6.2 sizes 不应阻塞 documents

documents 列表应先返回现有元数据。文件大小如果来自 CAXA TempFilePath、网络文件访问或下载，应独立补齐：

- 文件大小为空/0 不能直接解释为文件不存在；需保留大小来源和读取状态。
- 同一个 document identity 的 size 请求可以去重。
- 当前页面不再展示该文档时可取消后续 size 请求，但不要中断其他用户/页面仍需要的同一请求。
- size 结果只更新 size section，不得重置 documents 列表或路径状态。

### 6.3 首屏和树展开的调用预算

首屏建议最多请求：search 候选、basic、必要的 products/owner path 证据、documents。不要自动加载完整 children、文件大小、PDF 页面内容或所有 ProductFolder。

树展开只请求当前节点的 direct children 页。路径定位需要构造目标链时，只构造链上的节点和边；不要为了补全每级祖先的兄弟项而递归下载整棵树。

需要记录按 section 的 `timing_ms`、命令次数、cache hit/miss、fallback 次数和分页次数。性能验收同时看“首个可见结果时间”和“完整信息全部到齐时间”，不要只比较一个总耗时。

---

## 7. 搜索、身份校验与数据边界

### 7.1 搜索结果不是 PartContext

`search()` 只返回候选集、匹配原因、排序/相关性、查询是否完整以及来源。建议 `PartSearchResult` 至少包含：

```python
PartSearchResult(
    query,
    normalized_query,
    candidates,
    state,
    complete,
    truncated,
    source,
    warnings,
)
```

当候选数量达到 limit，helper 是否还有更多结果必须明确。若不能确认已完整枚举，应 `truncated=True` 或 PARTIAL，不能把当前候选集当作完整唯一性证据。

### 7.2 ID 是主键，identity 是校验值

- `part_id` 是当前账号/数据库上下文中的 Part 对象 ID。
- `identity`/图号用于展示、搜索、交叉校验，不得用于缓存主键。
- `expected_identity` 不匹配时必须失败并保留实际值；不能静默按实际 identity 重新搜索并切换到另一个对象。
- `PartBasic` 至少返回 `part_id`、identity、name、class_id（如果 helper 可可靠提供）、关键属性、refresh 状态和来源。
- CAXA 可能在对象删除、回收、重建或不同环境中复用 ID；因此 ID 的作用域是 account/database scope，而非全局永久身份。

### 7.3 账号缓存 scope 必须定义完整

现有 `account_cache_path()` 使用 server_ip、server_port、user 和 fixture root 形成文件名。新设计应明确缓存隔离作用域是否还包含 CAXA 数据库、租户、工作区或环境标识（如果连接设置中存在这些字段）。

- 不把密码写入缓存路径或 meta 明文。
- `account_key` 和 `cache_path` 必须由同一个规范化 connection scope 生成，避免两者计算规则不一致。
- 如果服务部署确实只有 IP/Port/User 三项决定数据库空间，就把这个假设写入代码注释和测试。
- 打开缓存时核对 meta 中的 scope fingerprint；不匹配则拒绝复用或重建，不能仅因为路径文件名相同就相信数据属于当前账号。

### 7.4 SQL/EAP fallback 必须记录原因

SQL 和 EAP 都是只读事实来源，但 fallback 不是简单“try/except 然后返回 list”。结果要记录：

- 首选来源及失败原因；
- fallback 来源及其完整性；
- 两种来源是否可能使用不同过滤条件；
- 读取耗时；
- 是否出现两种来源互相矛盾。

SQL 失败而 EAP 返回空集合时，只有 EAP 明确完整枚举，才能 EMPTY。EAP 也失败则 ERROR；EAP 部分异常则 PARTIAL。不要让 SQL 失败信息在 fallback 成功后完全消失，它应保留在 warnings/evidence 中。


### 7.5 不同 intent 对 freshness 的要求不同

`OWNER`/`BORROW_DISPLAY` 用于只读树展示时，可以按策略展示 stale 缓存并明确标识；`UPLOAD_ANCHOR` 则是上传业务后续写操作所依赖的真实锚点，不能只凭历史 SQLite 缓存认定仍然有效。

- 上传锚点在进入后续可能产生 CAXA 写入的流程前，必须使用当前账号/服务器会话重新验证 Part ID、expected identity、Product membership 和必要的 Folder/owner 关系。
- 验证失败、数据来源不完整或缓存 scope 不匹配时，阻止生成可执行的锚点 DTO；不要静默退回 stale 缓存。
- `LocateResult` 应暴露 `freshness` 和 `verified_at`，由调用方明确是否满足当前 intent 的门槛。
- 这项校验只验证锚点，不得改变或重写既有上传状态机、上传事务和恢复逻辑。
---

## 8. 页面迁移和业务边界补充

### 8.1 页面只协调请求，不持有解析事实

QueryPage 和 UploadDesignTreePanel 可以拥有各自 UI 状态、当前选择、展开状态和请求 generation；但下面这些逻辑只能有一份公共实现：

- Part basic 解析；
- Product membership 和 ProductFolder canonical 校验；
- owner chain / borrow display path 解析；
- children SQL/EAP fallback、分页、去重与完整性判断；
- 缓存节点查找与路径候选消歧。

页面不能直接调用 `CaxaQueryService` 的底层 Part 查询，也不能直接写 `DesignTreeCache`。页面可以消费 `LocateResult`，然后用 presenter 将确定的目标链映射到自己的 `QTreeWidget`。

### 8.2 presenter 只能操作展示树

`design_tree_presenter.py` 可以负责：按已确认 node/path 展开目标祖先、保留其他已展开分支、恢复滚动位置、选中目标项。

它不得：

- 发起 CAXA 查询；
- 决定 owner/borrow；
- 做 ProductFolder canonical 化；
- 写 SQLite；
- 读取或修改上传计划；
- 因为树控件中没有 item 就推断 CAXA 对象不存在。

### 8.3 上传计划 overlay 继续隔离

计划节点是 UI/上传业务模型，不是 CAXA 事实。`UPLOAD_ANCHOR` 只返回真实缓存/远端确认的 Part、Product 或 Folder 锚点；计划新增 Part、升版意图和待借用关系由 UploadDesignTreePanel 在显示阶段叠加。

- overlay node ID 使用独立命名空间，不能与真实 node ID 冲突。
- overlay 清理不能删除真实节点或真实 children。
- 真实锚点刷新后，overlay 通过稳定目标 ID 重新挂载。
- `borrow_process_document` 是 EAP 写操作，不能放进 Resolver/Locator/Loader，也不能因为只读 Context 刷新而触发。
- 查询页“为此图纸升版”只发显式文档升级请求 DTO，由主窗口/上传页协调器决定如何处理；查询页不能直接改上传页面内部控件或计划状态。

### 8.4 版本/文档/PDF 不进入 PartContext 首屏解析

PartContext 的 `documents` section 只负责列出 Part 关联的文档事实。版本历史、工作流、PDF 多页预览、导出和文件下载仍由查询页已有服务按用户操作触发；它们不应被塞进一个大 `PartContext`，也不应阻塞 Part 属性与设计树路径。

---

## 9. 施工实施顺序建议

保留第十五节 15.11 的“目标架构一次性设计、分阶段实现与验收”，但建议把实施顺序细化如下。阶段是提交与验证切片，不是运行时兼容阶段；任何中间状态都不作为预览版发布。

### Phase 0：冻结基线和真实关系夹具

- 记录开始施工的精确 commit SHA、Python/Qt/PySide/C# 编译工具链和 391 项（或施工开始时重新统计的实际）单测结果。
- 保存现有查询页、上传页的关键现场行为截图/日志，尤其是目标链展开、保留其他分支、计划 overlay、borrow display。
- 至少建立 owner 唯一链、同 Part 多 Product、多个 ProductFolder 路径、borrow link、同父同子多 link、多个 owner parent、多个 root、缺 parent、环、SQL 失败/EAP fallback、账号切换等夹具。
- 夹具应明确 link ID、link class ID、serial、reference 的原始输入值，包含 null、数字、字符串 `"false"` 等边界。

### Phase 1：领域 DTO、严格解析器和 Result Envelope

- 完成 `ReadResult`、SectionState、ReferenceState、PathState、PartRef、PathEdge、DesignPath、PartContext、LocateResult、分页 Cursor 等 DTO。
- 先写纯 Python 测试，确保状态语义、严格 bool parser、图路径判定和 identity 校验正确。
- 把 `build_owner_chain_to_roots()` 重构成返回结构化 `PathResolution`/路径候选，停止用空 list 表达错误。

### Phase 2：PartReadPort 和 helper 只读命令

- 新增 `part_basic_by_id`，不调用 `query_part_navigation`。
- 统一所有只读命令响应的 `ok/complete/errors/source/timing` 适配。
- 父级与子级结果完整保留 link ID、link class ID、serial、reference 三态。
- SQL 失败走窄 EAP fallback；禁止用完整导航命令作为按 ID 父链 fallback。
- 先对 helper 做 x86 编译，再用 fixture/mock 测试协议；最后才做 CAXA 真机只读对比。

### Phase 3：DesignTreeStore 与缓存 schema

- 定义 node identity、relation identity、children generation、node write version、active snapshot、freshness。
- 增加 schema version 检查和一次性缓存重建机制；不为旧 schema 保留兼容读写分支。
- 实现幂等页提交、旧 generation 拒绝、账号 scope 校验、原子 finalize、失败刷新保留旧快照。
- 对重复 link 的 node ID 编写分页顺序变化、同页重放、重试和跨页重叠测试。

### Phase 4：DesignTreeLoader 和优先级调度

- Loader 负责 ProductFolder/Product/roots/children 的按需读取、分页、fallback、缓存提交和 freshness。
- scheduler 的单条 helper 命令调度、取消边界、前台优先、aging、公平性与 size 单文件让出。
- 验证 QueryService 两个实例同时访问同一 SQLite 文件时，数据不互相覆盖。

### Phase 5：PartContextResolver 与 DesignTreeLocator

- Resolver 实现 search、按 ID basic、按需 section、section cache 和 single-flight。
- Locator 实现 OWNER、BORROW_DISPLAY、PRODUCT、FOLDER、UPLOAD_ANCHOR intents。
- 验证多 Product、多根、多目录、多 owner、borrow link、环和 incomplete 的状态均可解释。
- 解析结果必须能回答“为何选这条路径”以及“还有哪些候选/证据缺失”。

### Phase 6：Qt 页面切换

- 先 QueryPage，迁移搜索、树节点点击、定位、basic/documents/context 分离更新。
- 再 UploadDesignTreePanel，迁移搜索、冷定位、children lazy load 和分页。
- 保留两个页面各自的 widget、样式、菜单、data roles、上传计划 overlay 和选择同步。
- 共用 presenter 只做展开和选中，不承担业务判断。

### Phase 7：删除旧路径与验收

- 删除页面 `_nav_cache` 及重复的 ProductFolder、Product roots、owner parents、children 编排。
- 删除不再使用的旧导航包装；确有其他功能需要的 helper 单独证明调用点后保留。
- 全量单测、静态类型/compileall、Qt offscreen 测试、C# x86 编译、现场 CAXA 只读对比、并发与取消回归全部通过。
- 完成验收后整体切换预览版，不保留新旧运行时开关。

---

## 10. 新增验收矩阵

以下是对第十五节原有测试矩阵的补充，不替代原有 U0-U7 和现有测试。

| 类别 | 必测场景 | 通过标准 |
| --- | --- | --- |
| Result Envelope | helper `ok=false`、空结果、`complete=false`、局部 errors | ERROR/EMPTY/PARTIAL 不混淆；错误原因保留 |
| Reference | bool、0/1、`"true"`、`"false"`、null、DBNull、未知字符串、读取异常 | UNKNOWN 不进入 owner 或 borrow path |
| Parent graph | 0 个 parent、1 个 owner、多个 owner、borrow-only、unknown edge、cycle、深度上限 | 每种情况有明确 PathState/reason，不用空 list 折叠 |
| Product roots | 0、1、多个 root；目标自身是 root；多个 root 可达 | 唯一路径 RESOLVED，多路径 AMBIGUOUS，读取失败 INCOMPLETE |
| Folder | 短路径、canonical 路径、多路径、membership 不符、root 不可达、大小写碰撞 | 不静默取首项；完整路径与 lookup key 分离 |
| Link identity | 同一 parent-child 单 link、多 link、owner+borrow、link ID 重复页 | node ID 与 link 稳定绑定，重放不覆盖其他关系 |
| Pagination | 同页重试、跨页重复、cursor 不前进、页缺失、取消最后一页 | 只允许完整 generation finalize；旧快照不被破坏 |
| Cache concurrency | A 旧请求晚于 B 新请求完成；两个页面写同一 DB；account/cache path 切换 | 旧版本拒绝；两个实例不互相覆盖 |
| Single-flight | basic 与 basic+documents 并发；多个页面等待同 section；一个 waiter 取消 | 重叠 section 去重；取消只解绑自己的 waiter |
| Freshness | fresh 命中、stale 首屏+刷新、刷新失败、账号切换 | stale 可展示但标 stale；刷新失败保留旧 active snapshot |
| Cancellation | 排队前、命令中、命令间、页面切换、关闭 Service | 取消语义准确；局部取消不误杀 helper 会话 |
| Query identity | 已知 ID 不触发 search/navigation；expected identity 不符 | 不重新按图号搜索、不静默切换对象 |
| Page separation | 查询页和上传页同时打开、分别取消、同时定位 | 两个 helper 会话隔离；共享缓存版本正确 |
| Upload overlay | 计划节点新增/删除、真实锚点刷新、overlay 重挂 | overlay 永不写入基础树缓存 |
| Write boundary | Resolver/Locator/Loader 全流程 | 无 EAP 写命令；只有用户显式操作触发上传/借用写入 |

### 必须增加的针对性回归测试

1. `part_parents_sql` helper 返回 `ok=false`，Resolver 得到 ERROR/INCOMPLETE，不得得到 EMPTY。
2. `product_root_parts_sql` 返回错误时不能形成“没有 root”的 NOT_FOUND。
3. `documents` 返回部分文档和 errors 时必须为 PARTIAL。
4. `reference="false"` 必须解析为 OWNER；未知值必须是 UNKNOWN，而不是 OWNER/BORROW。
5. 两条同 parent/child 不同 link_id 的边，按相反顺序加载仍保持相同 node_id 映射。
6. 重复提交第二条重复关系的同一页，不得覆盖第一条关系。
7. children generation A 先启动、B 后启动；B 完整提交后 A 才提交，A 必须被拒绝。
8. B 只加载了一半后取消，旧 active generation 应继续可展示且标 stale，不能把半份数据标 complete。
9. 同时请求 basic 与 basic+documents 时，basic 底层读取应只执行一次；basic waiter 取消不能取消 documents waiter。
10. 一个 Product 有多个 root Part，目标 Part 经两个 root 可达时返回 AMBIGUOUS；明确 root/product hint 后才 RESOLVED。
11. borrow display 同一 parent-child 有多个 link，只提供 parent_id 时返回 AMBIGUOUS。
12. 两个 QueryService 实例连接同一账号、共用 cache path，分别查询和取消，彼此的 helper 会话不能被终止。

---

## 11. 不建议再扩大的范围

为了避免重构失控，以下内容不应成为本次任务的顺手重写对象：

- 不合并 QueryPage 和 UploadDesignTreePanel 的 Qt widget。
- 不改上传业务的主状态机、上传事务、恢复逻辑、写入顺序和重试策略。
- 不把 `borrow_process_document` 等 EAP 写操作纳入 Resolver/Locator/Loader。
- 不引入通用 ORM、任意 SQL query builder 或泛型 Repository 框架。
- 不新增一次性返回 Part 所有 section 的“大而全” helper 命令。
- 不为追求所谓一致性而未经验证地更换 CAXA 数据库访问机制或读取隔离级别。
- 不让 PDF、导出、工作流、版本历史成为 PartContext basic/路径解析的前置依赖。
- 不把缓存完整性、数据新鲜度、路径唯一性三个概念混为一个 `complete` 标志。

## 12. 对第十五节原文建议直接修改的位置

| 第十五节位置 | 建议调整 |
| --- | --- |
| 15.4 领域对象与状态 | 增加 `ReferenceState.UNKNOWN`；明确 SectionState、PathState、ReadState 是不同维度；定义成功空、失败空与未请求的区别 |
| 15.5 搜索与按 ID 解析 | 增加 search completeness/truncated；按 section single-flight；PartContext 支持局部成功 |
| 15.6 helper 与数据访问 | `PartReadPort` 一律返回 ReadResult；所有响应检查 `ok/complete/errors`；严格保留来源、耗时、link identity；父链 fallback 不得用完整导航命令 |
| 15.7 设计树路径与缓存定位 | Part node ID 使用稳定 link identity；补充多 root、多产品、多目录和 borrow 多 link 规则；PathEdge 增加端点类型 |
| 15.8 缓存提交与并发 | `node_write_seq` 和 `children_generation` 分离；分页 staging/finalize；旧 active snapshot 保留；增加 freshness 元数据和 schema version |
| 15.9 服务所有权、取消与优先级 | 区分 waiter 取消、命令边界取消和 helper 会话终止；single-flight 取消隔离；调度增加 aging/fairness |
| 15.11 实施顺序 | 在 QueryService 迁移前完成 Result Envelope 与严格 parser；缓存 schema/边身份在 Loader 前完成；将并发、重放、取消测试纳入早期阶段 |
| 15.12 不可接受的做法 | 允许为新契约必要调整 SQLite schema；禁止无关的全量重写，而不是禁止必要 schema 升级 |

---

## 13. 最终施工判断

**可以按第十五节施工，但建议先把本文第 2 节的修订写回主方案，再开始实现。** 其中最关键的是：

1. `PartReadPort` 不再返回裸 list；helper 的错误、部分结果和空结果必须可区分。
2. `reference` 改为严格三态，UNKNOWN 不可参与 owner/borrow 路径。
3. Part 节点以稳定 link identity 建模；重复 link、分页重放必须幂等。
4. 节点字段与 children 集合分开做版本控制，分页按 generation 原子切换。
5. UI 请求取消不等同于终止整个 helper 会话；single-flight 必须按 section 且取消隔离。
6. complete 与 fresh 分开，保留 stale 快照并后台刷新。

其余内容属于把方案落实成可测试的契约和边界，不要求扩大产品功能范围。

**推荐施工口径：目标架构一次性设计、旧路径一次性退场、实现按依赖分阶段完成、每阶段有自动化测试、全部通过后整体验收。** 这既符合 Qt6 预览分支没有历史兼容包袱的实际，也能避免“直接重构”变成一次性大改却难以定位数据错误。
