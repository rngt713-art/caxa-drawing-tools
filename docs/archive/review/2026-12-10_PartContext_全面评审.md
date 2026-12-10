# Qt6 预览分支：PartContext 公共解析与设计树定位重构全面评审

> **评审对象**：`rngt713-art/caxa-drawing-tools` 的 `feat/qt6-frontend`  
> **评审基线**：`e91a1360500d99637d355c401620b14552ec803a`（2026-12-10，`docs: define shared part resolution boundary`）  
> **评审范围**：Qt6 查询页、上传页右侧设计树、`DesignTreeCache`、`CaxaQueryService`、查询逻辑、C# helper 只读命令及相关离线测试。  
> **不在本次范围内**：主分支已经成熟的上传状态机、SQLite 上传 journal、上传/升版/关系写入/流程恢复实现；不建议借本次公共解析重构改变这些行为。

---

## 0. 结论摘要

**建议实施公共解析与定位重构，但不要推倒现有设计树缓存，也不要把两个页面合并成一个通用树控件。** 现在最有价值的工作不是大规模搬文件，而是把已经存在的两套定位流程收敛到同一套领域结果与路径规则上，同时补齐缓存写入和请求取消的边界。

当前基础其实比“从零建立公共组件”成熟得多：

- 查询页和上传页已经共享 `design_tree.account_cache_path()` 指向的账号隔离 SQLite 缓存。
- 两个页面已经使用相同的 `CaxaQueryService` 接口、固定只读 SQL 命令和 `query_logic.build_owner_chain_to_roots()`。
- `DesignTreeCache` 已经支持懒加载、分页、部分/完整状态、按父节点区分 Part 节点，以及上传预检增量种入节点。
- 上传页的计划新增、图纸新增/升版等虚拟节点已经与基础树数据分离，必须继续保持这个边界。
- 现有回归已经覆盖冷缓存定位、保留展开分支、预检增量缓存、查询取消、账号缓存隔离等关键场景。

不过，当前仍有几处真实的不一致和隐患：

1. **知道 `part_id` 时仍重新按图号执行完整 `navigate()`**，重新搜索、重读 Product、父链和全部直接子项；这是性能和职责上的主要冗余。
2. **查询页与上传页解析 ProductFolder 路径的规则不同**。查询页会检查完整路径是否真实挂在缓存根节点下，并通过目录查询核验 Product；上传页冷定位直接使用 `folder_paths[0]`。这与业务文档要求的完整根路径规则不一致。
3. **父链算法把多种失败都折叠成空列表**。没有父级、SQL/EAP 失败、父级不唯一、环、未到达 Product 根节点，可能最终得到相同的 `[]`，调用方无法可靠地决定重试、回退还是阻止定位。
4. **一个 Part ID 在设计树缓存里可能有多个 node_id**，这是归属/借用和多 Product 显示上下文导致的正常结构；当前若干调用点仍然“找到第一个就用”，没有统一的路径选择规则。
5. **请求编号主要保护 UI 回调，不能单独保护后台线程写 SQLite**。过期定位任务可能在回调被丢弃前已经写入缓存；缓存写入需要自己的账号、请求/版本和完整性约束。
6. **`CaxaQueryService.abort()` 是整个 helper 会话级取消，不是单个请求取消**。公共 Resolver 不能简单地把多个页面、多个订阅者合并到一个可被任意页面终止的共享服务实例。

因此，建议保留 `DesignTreeCache` 和 `CaxaQueryService`，新增两个窄职责服务：

- `PartContextResolver`：以 Part Object ID 为主键解析只读事实，并支持按需分阶段加载。
- `DesignTreeLocator`：把明确的 `DesignPath` 映射到现有 SQLite 节点，负责路径唯一性、目录根链校验、缓存补齐和返回目标 node_id。

页面仍然分别负责自己的 UI、交互和计划覆盖层。公共模块不导入 `qt_ui`，也不拥有上传计划或 CAXA 写入业务。

**实施优先级**：先修复路径一致性和定位结果语义，再增加按 ID 的轻量 Part 查询，随后迁移查询页，最后迁移上传页右侧树。不要先拆 `CaxaQueryService`，也不要重写 SQLite schema。

---

## 1. 当前实现地图：哪些已经是公共能力，哪些仍然重复

### 1.1 当前模块分工

| 模块 | 当前职责 | 本次建议 |
|---|---|---|
| `app/query_service.py` | CAXA 查询会话、固定只读 SQL/EAP 命令、Part/Product/文档/版本/下载/预览/导出 | 保留为 CAXA 访问层；不要把完整 PartContext 编排继续塞进去 |
| `app/query_logic.py` | 查询输入规范化、helper 返回归一化、导航树构建、父链构建、文档/版本/流程规范化 | 保留纯逻辑；把父链函数升级为可表达状态的结果，而不是只返回 list |
| `app/design_tree.py` | SQLite 设计树缓存、节点 ID、懒加载状态、分页写入、预检增量合并、失效标记 | **继续作为唯一持久树缓存**；补少量路径查询/条件写入能力即可 |
| `app/qt_ui/query_page.py` | 查询页设计树、查询结果树、文档/预览/版本/流程、搜索和查询结果定位 | 保留页面行为；移除页面内部的 CAXA 父链/Product/目录解析编排 |
| `app/qt_ui/upload_design_tree.py` | 上传页右侧现网设计树、搜索/定位、计划节点覆盖层、预检缓存种入 | 保留计划覆盖与上传交互；移除重复的现网路径解析 |
| `app/qt_ui/workers.py` | Qt 信号封装的 daemon worker | 保留通用线程适配；需要可取消 token/任务上下文，不宜承担领域取消规则 |
| `app/caxa/caxa_helper/caxa_helper.cs` | CAXA EAP/COM 调用和固定只读 SQL helper 命令 | 只增加必要的按 ID 轻量读取命令，不增加任意 SQL 接口 |

### 1.2 当前的两条冷缓存定位路径

```text
查询页：查询结果中的 Part
  └─ _locate_nav_in_design_tree()
      ├─ 读取 query_page 当前 navigation 中的 Product 上下文
      ├─ resolve_cached_product_folder()
      │   ├─ 检查 ProductFolder 是否已挂在缓存根链
      │   └─ products_in_folder() 核验 Product ID
      ├─ product_root_parts_sql() / EAP fallback
      ├─ part_parents_sql() / navigate(identity) fallback
      ├─ build_owner_chain_to_roots()
      ├─ part_children_sql() / EAP fallback，逐级补缓存
      └─ 返回 node_id，页面展开

上传页：上传清单中的现网 Part
  └─ _locate_and_select()
      ├─ 先查本地缓存
      └─ 冷缓存时 service.navigate(code)
          ├─ 使用 products[0].folder_paths[0] 作为路径
          ├─ product_root_parts_sql() / EAP fallback
          ├─ part_parents_sql() / navigate(identity) fallback
          ├─ build_owner_chain_to_roots()
          ├─ part_children_sql() / EAP fallback，逐级补缓存
          └─ 返回 node_id，页面展开并叠加计划节点
```

两条路径已经共享部分底层接口，但没有共享完整的路径选择策略。尤其是 ProductFolder 的 canonical path 解析，查询页有额外校验，上传页冷定位没有完全复用。

### 1.3 当前数据缓存的真实含义

`DesignTreeCache` 不是简单的 `PartID -> Part` 字典，而是一棵有父子上下文的树：

- `folder_node_id(path)`：目录节点由规范化完整路径决定。
- `product_node_id(product_id, folder_path)`：同一个 Product 可以在不同 ProductFolder 路径下有不同节点。
- `part_node_id(parent_node_id, part_id)`：同一个 Part 在不同父级分支下可以有不同节点。
- `find_part_nodes(part_id)`：因此可能返回多个节点，这是正常情况，不等于数据库重复 Part。
- `part_node_id(parent,child)` 的默认节点还会在同一父级下出现重复 link 时使用 `:l<link_id>` 后缀，避免节点冲突。

这套建模应保留。**Part Object ID 标识 CAXA 对象；node_id 标识该对象在某一条设计树展示路径中的位置。二者不能互相替代。**

---

## 2. 现有代码的主要发现与优先级

以下是本次静态审查发现，不代表每一项都已在现场复现。文中“确定”表示从当前代码路径即可确认；“风险”表示需要专门场景验证后才能定为实际故障。

### 2.1 P1：已有 Part ID 仍走完整按图号导航

**确定的冗余。**

查询页设计树节点保存了 `object_id / identity / name / reference / parent_id`。点击一个未进入内存导航缓存的 Part 时，`_activate_part_identity(part_id, identity)` 仍调用：

```text
service.navigate(identity)
service.documents(navigation.part.object_id)
```

而 `CaxaQueryService.navigate()` 会调用 helper `query_part_navigation`。helper 在 `CmdQueryPartNavigation` 内部又执行：

1. `search_parts_sql` 或 EAP `query_parts` 找候选；
2. 按图号筛选精确命中；
3. `GetPart(part_id)` 并刷新；
4. 解析 Product 上下文；
5. 解析归属父链；
6. 读取该 Part 全部直接子项。

点击事件本身已经知道 Part ID，所以第 1 步是重复的；而属性显示也不一定需要第 4～6 步。随后 `documents(part_id)` 又会在 helper 侧重新 `GetPart`、刷新 Part 并枚举 Drawing/CappDocument。

**建议**：新增按 Object ID 的基础读取入口，先返回 Part 基础属性，再根据 UI 请求的 sections 异步补充 Product、归属链、子项统计、文档。`navigate(identity)` 保留为兼容入口，但内部应该变成“搜索候选 → 确认对象 ID → 按 ID resolve”，不要再维护第二套完整实现。

### 2.2 P1：查询页与上传页 ProductFolder 规范化规则不一致

**确定的不一致，且与业务要求直接相关。**

查询页 `resolve_cached_product_folder()` 做了两层检查：

1. 候选路径必须通过 `cache.folder_path_exists(path)`，即节点从 `ROOT_NODE_ID` 可达；
2. `products_in_folder(path)` 必须能找到目标 Product ID；如果 CAXA 最初返回短目录名，再通过目录查询拿到完整 canonical path 并重新验证。

上传页 `_locate_and_select()` 的冷缓存路径则直接取：

```python
paths = prod.get("folder_paths") or []
p_str = str(paths[0]) if paths else ""
prod_node = design_tree.product_node_id(pid, p_str)
```

上传页虽然之后会按该路径读取产品并写入缓存，但没有等价的统一“候选路径完整性 + Product 归属 + 根节点可达”校验。

这可能导致同一 Product 在查询页与上传页得出不同 node_id，或者以短路径生成不符合真实目录层级的节点。业务要求已经明确：例如 CAXA 同时返回 `W30` 和 `W6系列/W30` 时，应使用能从目录根到达的完整路径，不能建立孤立 Product 分支。

**建议**：把 `resolve_cached_product_folder()` 中的路径归一化、路径根链验证和 Product ID 核验移入 `DesignTreeLocator`，上传页与查询页只传 `product_id + folder_path candidates + preference`。如果有多个有效路径，不允许静默使用 `paths[0]`，按当前父分支/显式 hint 消歧；无法消歧则返回 `AMBIGUOUS`。

### 2.3 P1：父链算法的失败语义不足

`query_logic.build_owner_chain_to_roots()` 目前返回 `list[tuple[int,str]]`，下列情况都可能折叠为 `[]`：

- 没有 Product 根 Part；
- 根 Part 列表读取失败或为空；
- 中间节点不存在归属父级；
- 当前节点有多个非借用父级；
- 出现环或路径超过最大深度；
- 父链查询失败；
- 父级 ID/图号缺失，导致无法继续回退。

调用方很难知道应该重试 SQL、回退 EAP、提示多个归属、还是明确告知 Part 不属于目标 Product。

更具体地，上传页 `parent_rows()` 在 SQL 失败时，如果 `identity_by_id` 没有该节点的图号，就返回空列表；它没有把“无法回退”与“查询成功但无父级”区分开。查询页也有相近逻辑。

`CmdQueryPartNavigation` 本身遇到多个非借用父级只记录 warning；`build_owner_chain_to_roots()` 则拒绝多父链。这两个行为不冲突，但当前调用方需要把 warning/父链状态解释清楚，不能把空链误报为“缓存未命中”。

**建议**：把父链构建返回类型改成明确的 `PathResolution`，至少包括：

- `RESOLVED`：唯一完整链到达 Product 根 Part；
- `NOT_FOUND`：查询完整且确认对象/关系/根路径不存在；
- `AMBIGUOUS`：多个归属父级、多个 Product 或多条可行路径；
- `INCOMPLETE`：SQL/EAP 失败、字段缺失、关系不完整、未能到达根；
- `CYCLE`：检测到环；
- `CANCELLED`：调用方取消。

必须保留已读到的候选父级、关系 ID、数据源与失败详情。`[]` 只能表示“已确认空集合”，不能同时代表失败。

### 2.4 P1：Part ID 与树节点 ID 的选择规则没有统一

`DesignTreeCache.find_part_nodes(part_id)` 可能返回多个 node_id，原因包括：

- 一个 Part 出现在不同 Product 的上下文；
- 同一 Product 有多个有效目录展示位置；
- 一个 Part 是某处的真实归属子项，又在别处作为借用子项出现；
- 同一父子之间在缓存中需要用 Link ID 区分多条关系。

查询页定位缓存命中后，会遍历候选节点，优先使用 `preferred_parent_id` 找直接父节点，否则最终留下第一个根链有效候选。上传页 `_find_cached_node_id()` 会返回第一个“从根可达且祖先链上没有 borrow”的候选。

这些策略分别有局部道理，但不构成一个公共选择契约。**“第一个候选”只是一种排序结果，不是路径唯一性的证据。**

**建议**：`DesignTreeLocator` 不应只接收 `part_id`，还应接收路径意图：

- `OWNER`：规范归属路径，只能经过 `reference=False`；
- `BORROW_DISPLAY`：从当前借用父级展示同一 Part；必须有明确的 `preferred_parent_id` 或边 ID；
- `PRODUCT` / `FOLDER`：定位 Product 或 ProductFolder；
- `UPLOAD_ANCHOR`：由上传预检确认的现网锚点，仍只定位真实节点，计划节点留给页面。

若存在多个 owner path 或多个 Product path，返回候选与 `AMBIGUOUS`，不应默认选择第一个。若有明确 `preferred_parent_id`，必须验证对应父子边真实存在且 `reference` 类型符合路径意图。

### 2.5 P1：请求编号只保护回调，不足以保护缓存写入

查询页和上传页均通过 `_query_request`、`_design_request`、`_locate_request` 等编号阻止旧 worker 的结果覆盖当前 UI。这一点值得保留，但需要注意：不少 worker 在回调之前已经执行 `cache.replace_folder_products()`、`cache.replace_product_roots()`、`cache.replace_part_children()`。

也就是说：

- 旧请求的 `on_result` 可以因为 request_id 不匹配而被丢弃；
- 但旧请求在后台执行期间可能已经向共享 SQLite 写入。

这不一定总是错误：同一账号下一个完整、成功的只读结果有时可以成为缓存预热。但当前没有统一规则说明何时允许过期请求写缓存、何时应该阻止，尤其是分页中断、账号切换、缓存路径切换、查询结果不完整和同一父节点的新旧刷新竞争时。

**建议**：把“UI 结果是否仍然有效”和“数据是否可以写入持久缓存”分开判断。每个 cache write 至少验证：

1. `account_key/cache_path` 与实际请求一致；
2. 读取成功且结果达到写入声明的完整性（`complete` / `partial` 必须准确）；
3. 请求没有被显式取消；
4. 写入版本不早于缓存中已经接受的版本，或通过父节点 revision / 请求序号做 compare-and-set；
5. 写入前再次确认目标父节点与 Product 路径属于该账号缓存。

对于“只是用户切换了选中 Part，但同账号的完整兄弟列表仍然有效”的读取，可以允许作为后台预热写入；对于显式取消、账号切换或分页中断，不得写成 `complete`。

### 2.6 P1：不能把 `CaxaQueryService.abort()` 当作单个请求取消

`CaxaQueryService.abort()` 会递增整个 service 的 `_cancel_generation`、清空当前/连接中的 bridge，并调用底层 `abort()` 或 `stop()`。`_call()` 又通过 `_lock` 串行化同一 helper 会话中的 CAXA 命令。

因此它的语义是“中止这个 Service 实例的在途 helper 会话”，不是“取消这个 PartContext 请求”。当前 QueryPage 自己拥有一个 Service，UploadDesignTreePanel 自己有另一个 Service，所以一个页面不会直接杀掉另一个页面的 helper；但如果未来把 Service 或 Resolver 做成全局共享单例，查询页点击取消就可能把上传页右侧设计树正在使用的 helper 一并终止。

**建议**：公共解析类可以共享代码与领域逻辑，但第一阶段不要把 QueryPage 和 UploadDesignTreePanel 的 `CaxaQueryService` 合并成一个可被任意页面 abort 的实例。先维持每个页面/会话明确的 Service 所有权；Resolver 的取消先采用请求 token + 丢弃结果。只有在设计出 subscriber/reference-count 取消模型后，才考虑跨页面共享 in-flight 请求。CAXA helper 当前是串行命令通道，不能假装支持任意命令级取消。

### 2.7 P2：`part_info` 不适合作为通用轻量 Context 接口

C# helper 的 `CmdPartInfo` 不只是读 Part 属性：它会枚举 `Children()`、父级、父 Product、所有链接对象、Link endpoints，以及多个底层 ObjectStore 关系集合，并且为异常关系补充反射属性。

这很适合诊断关系故障，不适合普通 Part 点击时作为“通用基础资料查询”。当前 QueryPage 的主要浪费来自重复完整 `query_part_navigation`，不意味着应该把它全部替换成 `part_info`。

**建议**：新增一个极窄的 `part_basic_by_id`（或同等命令）：

- 输入只有 `part_id`；
- 使用 EAP `GetPart(id)`，必要时 Refresh/Retrieve；
- 只返回 Object ID、图号、名称、MaterialNo、描述、创建/修改信息以及读取来源/警告；
- 不枚举 children、parents、products、all-linked objects 和底层诊断信息。

Product/父链/children/document 分别使用既有只读接口按需读取。这样不会误把诊断开销变成每次点击的固定成本。

### 2.8 P2：`PartContext` 需要表达“未加载、空结果、失败、不完整”

目前 `query_logic.normalize_navigation()` 把缺失字段归一化为空列表；`PartContext` 设计稿中的 `own_parents=[]` 或 `products=[]` 也容易被解释为“确认没有”。对定位来说，这个区别非常重要：SQL 查询成功返回零父级，与 SQL 失败后没有 EAP fallback 的结果完全不同。

**建议**：每个 section 同时保存数据和加载状态。不要只用 `None/list` 来承载所有状态，建议统一枚举：

`NOT_REQUESTED / LOADING / LOADED / EMPTY / PARTIAL / ERROR / CANCELLED / STALE`。

其中：

- `EMPTY` 表示查询成功且确认集合为空；
- `PARTIAL` 表示分页未完成或部分字段缺失；
- `ERROR` 表示所有允许的数据源均失败；
- `STALE` 表示可显示缓存，但需要刷新。

`DesignTreeCache.children_state` 已有 `unknown / partial / complete` 的类似语义，不要另造一套与它冲突的缓存完成状态；PartContext 的状态是解析 section 状态，树节点的状态仍归缓存层管理。

### 2.9 P2：缓存查询与数据源必须留有证据

当前 SQL/EAP 是不同查询来源：SQL 快速路径来自 CAXA 自带 `CxDalDatabaseMgr`，EAP 是回退路径；固定只读 SQL 使用 `NOLOCK`，所以缓存结果是某个时间点的只读快照，不应被描述成事务一致的权威快照。

**建议**：在 Context/Path 结果保留每个 section 的 `source`、`loaded_at`、`complete`、`warnings` 和必要的 timing。不要只放一个全局 `source="SQL"`：同一个 Part 的 Product、父链、children、documents 可能来自不同来源。

SQL 失败后回退 EAP 时，只有 EAP 也完成读取才能将 section 置为 `LOADED/EMPTY`；两者都失败应是 `ERROR/INCOMPLETE`，不能静默 `return []`。

### 2.10 P2：布尔字段归一化要统一

`query_logic.normalize_navigation()`、`DesignTreeCache._insert_part_children_rows()` 等路径用 `bool(value)` 处理 `reference`。当前 helper 预期返回 JSON boolean，因此正常路径没有直接证据表明出现问题。若测试替身、旧 helper 或某个回退路径返回字符串，`bool("false")` 会得到 `True`。建议在公共纯逻辑中统一实现严格解析 `parse_reference_flag()`，只接受明确的 `true/false/0/1/null` 语义；未知值返回 `None/UNKNOWN`，不能猜成归属或借用。

### 2.11 P2：页面内存导航缓存需要显式绑定账号

QueryPage 的 `_nav_cache` 目前以 `("id", part_id)` 或 `("code", identity)` 为 key，值是 `(navigation, documents)`。它在新查询完成时会清空，也会在部分写操作后失效，但 key 本身不包含账号/服务器签名。

设计树 SQLite 已按服务器、端口、用户名隔离；内存导航缓存应采用同样的身份边界。账号切换后，即使 Object ID 在两个系统中碰巧相同，也不能复用旧账户的 Product/父链/文档上下文。

**建议**：内存缓存由 Resolver 实例按连接身份隔离；如需要在同一对象里缓存多账号，key 至少包含 `(account_key, part_id, context_revision)`。密码不写入 key 或日志；连接身份使用服务器、端口、用户名及必要的会话版本即可。

### 2.12 P2：`CaxaQueryService` 目前职责较多，但不应在本轮大拆

`CaxaQueryService` 除了 Part/Product 查询，还负责文档查询、版本下载、PDF 渲染、图纸包导出和工艺文档借用等能力。它已经是较大的服务模块，但这些能力有共同的 helper 会话和缓存依赖。

这次不要为了新建 Resolver 而顺手把下载、PDF、导出、工艺文档借用全部拆成新的服务。正确的最小边界是：

- `CaxaQueryService`：负责“怎样调用 CAXA”以及 SQL/EAP fallback；
- `PartContextResolver`：负责“为了得到某个 Part 的哪些只读事实，按什么顺序调用哪些接口”；
- `DesignTreeLocator`：负责“如何把已经验证的路径映射成 SQLite 节点”。

文档下载、文件大小、PDF 预览和导出继续由现有 `CaxaQueryService` 的相关方法承担，不属于 PartContext 的核心解析工作。

---

## 3. 建议的目标架构与公共契约

### 3.1 目标依赖方向

```text
QtQueryPage                         QtUploadPage / UploadDesignTreePanel
  - 查询结果树                         - 现网设计树 UI
  - 文档/版本/流程/预览                 - 搜索、定位和添加上传
  - 结果定位                            - 计划变更覆盖层
       │                                      │
       └──────── 页面协调器 / DTO 适配 ────────┘
                          │
             ┌────────────┴────────────┐
             │                        │
       PartContextResolver       DesignTreeLocator
       - 按 ID 取事实               - 校验完整路径
       - 搜索与候选消歧             - 选 owner/borrow 展示路径
       - 分阶段加载                 - 映射 DesignPath -> node_id
       - 来源/完整性状态             - 补齐路径所需缓存节点
             │                        │
             └────────────┬───────────┘
                          │
             DesignTreeCache + CaxaQueryService
                 - SQLite 持久缓存
                 - 固定只读 SQL / EAP 查询
                 - helper 会话与超时
                          │
                    caxa_helper.exe
```

依赖必须单向：`qt_ui` 可以调用 Resolver/Locator；公共模块不得 import `qt_ui.query_page`、`qt_ui.upload_design_tree`、`qt_ui.upload_page` 或上传计划类型。

### 3.2 建议新增的模块，而不是新框架

建议先控制在两个新文件，避免为了抽象再造过多层级：

| 文件 | 主要内容 | 不负责 |
|---|---|---|
| `app/part_context.py` | Part 引用/上下文 DTO、section 状态、解析结果类型、`PartContextResolver` | Qt 控件、SQLite schema、上传计划、写操作 |
| `app/design_tree_locator.py` | `DesignPath`、路径候选解析、ProductFolder canonical path 校验、缓存节点定位与路径补齐 | 查询结果表、上传清单树、计划虚拟节点 |

如果实施中发现多个模块必须共享复杂的 DTO，可再抽 `app/design_tree_models.py`；不建议第一步就建立 `domain/application/infrastructure` 多层目录。

### 3.3 PartRef 与 PartContext

建议把“一个 Part 的稳定身份”与“它加载了哪些信息”分开：

```python
@dataclass(frozen=True)
class PartRef:
    account_key: str
    part_id: int
    identity: str
    name: str = ""

@dataclass
class PartContext:
    ref: PartRef
    basic: dict = field(default_factory=dict)
    products: list[dict] = field(default_factory=list)
    own_parents: list[dict] = field(default_factory=list)
    children_summary: dict = field(default_factory=dict)
    documents: list[dict] = field(default_factory=list)
    owner_path: "PathResolution | None" = None
    section_states: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
```

这只是建议的字段方向，不要求逐字照搬。重点约束如下：

- `part_id` 是 Part 在当前 CAXA 账号/服务器下的对象标识；不能跨账号复用。
- `identity` 是业务图号，不是数据库主键；同图号多个 Part 必须显式处理。
- `products`、`own_parents`、`documents` 的空集合只有在相应 section 状态是 `EMPTY` 时才代表“确实没有”。
- `owner_path` 不应该被设计成永远只有一条强制路径；需要承载 `RESOLVED / AMBIGUOUS / INCOMPLETE / NOT_FOUND` 等状态和候选路径。
- `children_summary` 应尽量由已有查询结果的 total/count 得到；不要为了显示一个子项数量就无条件下载几百条 children。
- `documents` 是按需加载的 section；Basic 查询不应该为了显示图号和名称而等待文档刷新、文件大小或 PDF 预览。
- `sources/timings/warnings` 是诊断证据，不应只保留在 UI 日志里。

### 3.4 DesignPath 应是一条“有证据的对象 ID 边链”

不要只保存一串图号或目录字符串。建议最小结构为：

```python
@dataclass(frozen=True)
class DesignPath:
    folder_path: str                  # canonical full ProductFolder path
    product_id: int
    root_part_id: int
    part_ids: tuple[int, ...]         # root -> target
    edges: tuple[dict, ...]           # parent_id, child_id, reference, link_id
    path_kind: str                    # "owner" or "borrow_display"
```

`part_ids` 只说明经过哪些 Part；`edges` 才说明父子关系和 `reference` 类型。若同一个父子对象对存在多条 link，Link ID 能防止定位时把某一条关系和另一条关系混淆。

**必须区分两种路径语义：**

1. `owner`：规范归属路径。每条 PartPartLink 都必须确认 `reference=False`，并且最终从 Product 根 Part 到达目标 Part。
2. `borrow_display`：借用展示路径。允许 `reference=True`，但必须由当前 UI 的借用父节点、明确的 parent_id 或 link_id 提供上下文；不得把它提升为 Part 的规范归属路径。

Locator 不应仅凭 `part_id` 自动选择一个借用位置。如果一个 Part 在三个整机下被借用，调用方必须指明从哪一个整机分支进入。

### 3.5 路径消歧规则

建议将以下规则固化成纯逻辑并测试：

1. **ProductFolder**：只接受完整 canonical path，且能从 `ROOT_NODE_ID` 沿父目录链到达；目录查询结果必须包含目标 `product_id`。短显示名不得直接当完整路径。
2. **Product**：如果一个 Product 返回多个有效 ProductFolder 路径，先使用显式 `preferred_folder_path`；否则返回多个候选，不得使用第一个。
3. **Product 根 Part**：目标 Part 如果本身就是 Product root Part，路径可直接结束在该根 Part。
4. **归属父链**：每一级必须只有一个有效 `reference=False` 父级；多个则 `AMBIGUOUS`，零个且尚未到 Product root 则 `INCOMPLETE/NOT_FOUND`，不能猜一个前缀父级。
5. **路径闭合**：从 root 到 target 的每一条边都应有真实关系证据；目标必须能从选定 Product root 到达。
6. **借用显示**：只有当前查询树借用子项或调用方提供明确父级时才形成 borrow_display path，并验证该条边的 `reference=True`。
7. **缓存命中**：`find_part_nodes(part_id)` 返回多个节点时按路径语义和显式 hint 筛选；筛完仍有多个候选即返回歧义。
8. **失败策略**：SQL 失败可以回退 EAP；EAP 也失败则返回 `INCOMPLETE`，不能把空结果解释为没有父级。

---

## 4. 公共解析 API 建议

建议 API 以 Object ID 为核心，搜索是单独的候选选择步骤。

### 4.1 `resolve_part_by_query()`：只负责查找候选

```python
outcome = resolver.resolve_part_by_query(
    query_text,
    limit=100,
)
```

返回候选 `PartRef`、相关度和匹配原因，不在内部自动加载完整导航树。当前界面已有图号/名称搜索、多候选对话框和精确图号优先逻辑，应迁移这些规则而不是另写一套。

- 唯一候选：页面可以继续按 Part ID 解析。
- 多个不同图号的名称候选：仍由查询页/上传页的对话框决定选择。
- 同一图号命中多个 Part ID：沿用当前安全策略，明确报重复对象，不能自动取首条。
- PDF 文件名中有明确图号时，保留当前精确图号筛选语义。

### 4.2 `resolve_part_by_id()`：已知 ID 时不再搜索图号

```python
context = resolver.resolve_part_by_id(
    part_id,
    expected_identity=identity,
    hints={
        "product_id": known_product_id,
        "folder_path": known_folder_path,
        "parent_id": known_parent_id,
    },
    include={"basic"},
)
```

`part_id` 已经存在时，不应调用 `search_parts_sql` 或 `query_part_navigation` 来重新找它。Resolver 应使用新增的轻量 helper 命令读取基础属性，并核验 `expected_identity`（如调用方提供）。

`hints` 只是已知证据，不是强制路径结论：

- 已知 Product ID 可以减少 Product 搜索；
- 已知完整 folder path 仍需确认它是 root-reachable 且包含 Product；
- 已知 parent_id 可用于偏好某条 borrow_display 路径，但不能覆盖真实 `reference` 查询结果。

### 4.3 分阶段加载，而不是一个超级 `resolve()`

建议 Resolver 提供显式 section：

| Section | 内容 | 典型调用场景 | 是否阻塞首屏 |
|---|---|---|---|
| `basic` | 图号、名称、Part ID、MaterialNo、基本属性 | 搜索选择、点击 Part | 否，优先 |
| `product_context` | Product、ProductFolder 候选及来源 | 需要显示产品或定位路径 | 否 |
| `owner_chain` | 非借用父链、到 Product root 的证据 | 设计树定位、属性展示上级 | 否 |
| `children_summary` | 直接子项数量、归属/借用数量、来源和完整性 | 页面标题/统计 | 不应默认拉全量 children |
| `children_page` | 直接子项分页数据 | 展开树节点 | 按需 |
| `documents` | Drawing/CappDocument 列表 | 查询页文档面板、点击 Part | 独立请求 |
| `design_path` | 完整 owner/borrow display 路径 | 定位树节点 | 按需 |
| `sizes` | 文件大小补全 | 文档表显示 | 最低优先级 |

不要把 `documents`、`sizes`、PDF 下载或导出放进 `resolve_part_by_id()` 的隐式默认动作。`basic` 完成后应能先显示 Part 身份和基础属性；其他 section 按页面当前可见内容和用户操作补齐。

### 4.4 Helper 的最小变更

建议新增一个只读命令 `part_basic_by_id`（名称可调整）：

- 只做 `GetPart(part_id)`、必要的 Refresh/Retrieve、基础属性读取；
- 不调用 `Children()`、`ParentParts()`、`ParentProducts()`、`RetrieveAllLinksOfObject()` 或完整 ObjectStore 诊断枚举；
- 输出 `part_id/identity/name/MaterialNo/description/creator/creationdate/lastmodifier/lastmodifydate`、`source`、`warnings`、`timings`；
- 读取失败必须返回错误，不能伪装成空 Part。

其余功能优先组合已有命令：

- Product roots：`product_root_parts_sql()`，失败回退 `product_root_parts()`；
- 归属父级：`part_parents_sql()`，失败才按已知 identity 使用 EAP 导航回退；
- 子项：`part_children_sql()` 或 `part_children_sql_page()`，失败回退现有 EAP 分页；
- 搜索：`search_parts_sql()`，按既定规则回退；
- 文档：继续用 `query_part_documents`，但它属于独立 documents section。

当前只读 SQL 仍限制在已经批准的固定命令，不增加任意 SQL、表名或连接参数。所有写入和受控 EAP 写操作继续走现有 helper/EAP 路径。

---

## 5. QueryPage 与 UploadDesignTreePanel 的迁移边界

### 5.1 QueryPage 应迁移的内容

- 顶部搜索：`search_parts()` 改用 `resolve_part_by_query()`；唯一选择后按 ID 加载 Basic/Context/Docs。
- 查询结果树 Part 点击：从行数据已有的 `part_id` 调 `resolve_part_by_id()`；不再 `navigate(identity)`。
- 查询结果定位设计树：删除 QueryPage 自己的父链、ProductFolder、根 Part、children 组合代码，改为 Locator。
- `resolve_cached_product_folder()`：迁入 Locator，避免 QueryPage 保留专属 canonical path 算法。
- 文档、工作版本、流程、PDF 预览、导出继续留在 QueryPage + 现有 QueryService，不迁入公共解析。

### 5.2 UploadDesignTreePanel 应迁移的内容

- 上传页右侧树搜索：候选搜索可调用公共查询入口，结果仍由上传侧的 UI 负责选择。
- 上传清单“在设计树里定位”：从预检结果拿到 `part_id/product_id/folder_path` 时优先按 ID 和 hint 定位；缺少确定性信息才请求 resolver。
- 冷缓存的 owner path 查询和逐级缓存补齐改为 Locator。
- `_request_is_current()` 的账号/请求判断可以继续放在页面协调器，但 cache commit 必须由公共读任务/缓存写入层校验。

**必须保留在上传侧的内容：**

- `resolve_upload_tree_target()`、`collect_planned_tree_nodes()` 和计划变更节点模型；
- 新 Part、Drawing 新增/升版、CAPP 新增/升版的虚拟节点；
- “预计挂接于哪个真实 Part/Product”的预检业务规则；
- `addExternalNodesRequested`、添加至上传清单、拖放、右键菜单和上传清单与树的双向选择。

上传计划覆盖层不得写入 `PartContext`，也不得作为 CAXA 真实路径证据。公共 Locator 只返回现网节点或现网路径；页面最后再把计划节点叠加在对应现网锚点下。

### 5.3 工艺文档跨整机借用不纳入 PartContext

查询页存在工艺文档跨 `02.*` / `03.*` 整机借用的受控 EAP 写入能力。这不是只读上下文解析，不能因为公共模块叫 `PartContextResolver` 就把 `borrow_process_document()`、写后回读、文档来源约束或 `Reference=True` 写入搬进去。

公共 resolver 最多提供来源/目标 Part 的只读事实；写入仍由当前页面协调和既有 CAXA service/helper 承担。

---

## 6. 缓存与并发设计

### 6.1 继续使用现有 DesignTreeCache

不建议重写 SQLite schema。当前 schema 已有：

- `nodes`：`node_id/parent_id/kind/object_id/identity/name/reference/data_json`；
- `children_state/children_total/children_updated_at`；
- `meta`：`account_key/last_sync/folder_products_loaded:*` 等；
- WAL、事务、分页 append/replace、子树清理和预检增量 merge。

这些功能足以支持第一版公共 Resolver/Locator。新增缓存字段应先证明现有 `data_json`、`meta` 和节点完成状态不能表达需求，再考虑 schema migration。

### 6.2 缓存分三层，不互相替代

1. **DesignTreeCache（持久化树缓存）**：保存目录、Product、Part 节点及已加载的直接子项，账号隔离；它不是完整 PartContext 数据库。
2. **Resolver 的短期内存缓存**：以 `(account_key, part_id)` 为主键缓存 PartContext section；避免每次点击重复请求；文档、版本、流程等高变化数据必须按 TTL 或显式刷新策略失效。
3. **页面状态**：当前选中 Part、当前查询结果、当前预览文档、当前展开分支和上传计划；不可写回 Resolver 的公共领域对象。

不要把整份 `navigation + documents` 长期放在 QueryPage 私有 `_nav_cache` 并把它当唯一公共缓存。该缓存可以作为迁移期间的临时兼容层，最终应有账号和 context revision 边界。

### 6.3 同一账号共享缓存，不等于跨页面共享 Service

两个页面可以继续共享同一个 `account_cache_path` 的 SQLite 文件；SQLite 事务负责并发读写。两个页面当前各自持有 `CaxaQueryService`，这有助于避免页面取消时误杀另一页面的 helper 会话。

第一阶段建议：

- 公共 Resolver/Locator 代码一致；
- QueryPage 和 UploadDesignTreePanel 各自持有 Resolver 实例与各自的 QueryService；
- 两者使用相同 account-key 的 DesignTreeCache；
- 同一 Resolver 实例内按 `(account_key, part_id, sections)` 合并重复请求；
- 不跨两个 Service 强行共享一个 in-flight Future。

等以后确实需要跨页面合并请求，再实现带订阅计数的共享任务：页面取消只取消自己的订阅；最后一个订阅者取消时才能尝试停止底层工作。当前 bridge 一次只处理一条 JSON 命令，且 abort 是进程级操作，没必要现在提前引入复杂的跨页任务中枢。

### 6.4 请求上下文与 cache commit

建议每个后台解析任务携带：

```python
@dataclass(frozen=True)
class ResolveRequestContext:
    request_id: int
    account_key: str
    cache_path: str
    cancellation_token: object
    expected_parent_node_id: str = ""
    expected_cache_revision: int = 0
```

Worker 不应直接根据页面当前选中状态决定缓存归属；它应该把“读到的数据”和“是否仍可写缓存”分开。写入前验证账号与缓存路径，完整结果才能标记 `complete`，分页中断保持 `partial`。如果同一节点已经有更新版本，不允许旧读取结果覆盖新结果。

如果一个请求仅因用户选了别的 Part 而失去 UI 资格，但它仍然是同账号、完整、未取消的只读查询，可以允许写入缓存作为预热；但这一规则必须显式定义并测试。不能简单地把所有 stale UI response 都禁止缓存，也不能让所有过期 worker 随意写缓存。

### 6.5 文件大小补全必须让出导航通道

当前验证文档记录了一个 Part 的文档读取约 325ms、多个文件大小补全约 979ms；当这些操作和导航共用同一个 `CaxaQueryService._lock` 时，后台大小补全会让后续点击排队。

建议大小补全作为独立低优先级队列任务：

- 有新的 Part 选择/定位请求时，先完成 Basic/Context/Path；
- 大小任务在文件之间检查 cancellation token 并让出执行机会；
- 新请求可以让旧大小任务停止或暂停；
- PDF 下载和预览仍使用现有下载缓存，不并入 resolver 的路径工作；
- 不要为了优先级简单再启动多个相同账号的 helper 进程，避免登录冲突和 CAXA 会话资源重复。

---

## 7. 推荐迁移顺序

建议按可回退的增量迁移实施，每个阶段都保持 Qt 页面可运行，不一次性替换所有调用路径。

### Phase 0：冻结现状基线

1. 记录当前 HEAD、两个页面冷缓存定位的调用序列和代表性 timing。
2. 选取至少三个数据样本：单一归属路径、跨整机借用子项、多个 ProductFolder 候选或多父异常样本。
3. 对 QueryPage 与 UploadDesignTreePanel 同一 Part 的当前 `node_id/ancestor_path/reference` 结果做对照记录。
4. 不改主分支上传核心，不改 helper 写命令。

### Phase 1：建立纯 Python 领域契约

新增 `PartRef`、`PartContext`、`SectionState`、`PathResolution`、`DesignPath` 和 `ResolveRequestContext`。

先写无 CAXA 的单元测试：空/失败/多候选/借用路径/多 Product/短目录路径/环/多归属等。此阶段不接 UI、不改 helper。

### Phase 2：按 Part ID 读取基础属性

新增 helper `part_basic_by_id` 与 `CaxaQueryService.part_basic_by_id()`，只读标量属性。接入 `PartContextResolver.resolve_part_by_id()`。

测试必须确认：给定 Part ID 时不调用 `search_parts_sql`、`query_parts` 或 `query_part_navigation`；如果 helper 返回的 identity 与调用方预期不一致，明确报错，不能静默换成另一个对象。

### Phase 3：Resolver 组合现有只读查询

Resolver 按 sections 需要调用现有 `product_root_parts_sql`、`part_parents_sql`、`part_children_sql/page`、`documents` 等方法。把 SQL/EAP fallback、来源和完整性状态集中起来；删除页面各自重复的父链查询 provider。

这里不建议首轮增加一个把所有信息一次性返回的巨大 helper 命令。先组合现有固定只读命令，观察 timing 后再决定是否值得增加一个固定组合命令。

### Phase 4：实现 DesignTreeLocator

迁入查询页的 `resolve_cached_product_folder()`，增加 Product membership 和 root-reachable 验证；加入 `owner` 与 `borrow_display` 两种路径意图；路径消歧后才写入 SQLite 并返回 node_id。

这一阶段先让 Locator 有纯缓存与 fake service 测试，不接两个 UI。

### Phase 5：先迁查询页

按顺序迁移：

1. 顶部搜索：候选选择 → `resolve_part_by_id` → Basic/Context/Docs；
2. 设计树点击：已有 ID 优先，不再按图号重新搜索；
3. 查询结果“定位到设计树”：调用 DesignTreeLocator；
4. 旧 `_locate_nav_in_design_tree()` 退化为页面适配层，最后删除其 CAXA 路径编排。

保持文档表、工作版本、流程、PDF 预览和导出行为不变。

### Phase 6：再迁上传页右侧设计树

1. 保留 `resolve_upload_tree_target()` 和预检 anchor 决策；
2. 对现网 anchor 调公共 resolver/locator；
3. 计划节点仍由 `collect_planned_tree_nodes()` 生成并由页面 overlay；
4. 删除 `_locate_and_select()` 中重复的 ProductFolder/父链/root/children 组合；
5. 保留上传页独有的“定位后选择计划变更节点”和保留展开分支能力。

### Phase 7：清理重复代码与优化低优先级任务

确认两个页面走同一 locator 后，再删除未使用的 `navigate → parents → roots → children` 编排、页面级 ProductFolder helper 和重复的路径候选选择逻辑。最后处理大小补全优先级和 Resolver in-flight 去重。

---

## 8. 回归测试与验收标准

现有 `tests/test_design_tree.py`、`tests/test_query_feature.py`、`tests/test_upload_design_tree_regressions.py` 是重构基础，不应另起炉灶。保留现有回归并增补下列测试。

### 8.1 必须有的 Resolver/Locator 单元测试

| 组别 | 场景 | 预期 |
|---|---|---|
| ID 优先 | 已知 `part_id` 查询 | 只调用按 ID 读取，不重新按图号搜索 |
| ID 校验 | 返回 identity 与 hint 不一致 | 明确失败，不改选别的对象 |
| 候选唯一性 | 同一图号命中多个 Part ID | 保留现有重复对象阻止策略，不取第一条 |
| ProductFolder | 只有完整 canonical path 能从 ROOT 到达 | 使用完整路径，不生成短目录孤儿节点 |
| Product 多目录 | 一个 Product 有多个有效目录路径 | 使用显式 preferred path；没有 hint 时返回歧义 |
| Owner path | 每级恰有一个 `reference=False` 父级且到达 root | 返回完整 owner DesignPath |
| 多归属 | 某一级有两个 `reference=False` 父级 | 返回 `AMBIGUOUS`，不选第一条 |
| Borrow display | 当前查询来自借用子项 | 只有指定 parent/link 且确认 `reference=True` 才能定位该借用节点 |
| 无父级 | target 不是 Product root 且父级查完为空 | 返回 `NOT_FOUND/INCOMPLETE`，不能当作合法 root |
| SQL/EAP 失败 | SQL 失败、EAP 成功 | 标记来源 EAP，返回成功结果 |
| 全部失败 | SQL 与 EAP 均失败 | `ERROR/INCOMPLETE`，不能返回空成功 |
| 环 | 父链回到已访问 Part ID | 返回 `CYCLE` |
| 严格布尔 | `"false"`, `False`, `0`, `1`, `None`, `True`, `-1` | 有效值归一化；未知值为 UNKNOWN，不把字符串 false 当 True |
| 缓存选择 | 同一 Part ID 出现 owner、借用等多个 node_id | 按 path intent/hint 选择；不靠列表第一个 |
| 过期 worker | 旧 locator 请求晚于新请求完成 | 旧 UI 不覆盖新选择；cache 只接受满足 revision/完整性规则的结果 |
| 账号切换 | 两个账号 Part ID 相同 | Context 与缓存不串用 |

### 8.2 页面集成验收

| 编号 | 场景 | 预期 |
|---|---|---|
| Q1 | 查询页顶部按完整图号搜索 | 候选选择后按 ID 读取，不重复完整导航搜索 |
| Q2 | 查询页点击缓存未命中的 Part | Basic 信息先显示，Context/Docs 后续补齐 |
| Q3 | 查询页从借用子项“定位到设计树” | 定位到当前查询父级的借用分支，不跳到任意 owner 节点 |
| Q4 | 查询结果 Part 反向定位且目录返回短名/完整名 | 两者均指向唯一 canonical folder，不生成孤儿 Product |
| U1 | 上传页冷缓存定位已预检机器 Part | 使用预检 ID/hint，不重新搜索图号 |
| U2 | 上传页现网 Part 定位 | 与查询页对同一 owner path 得到相同 node_id/ancestor path |
| U3 | 上传计划新增 Part、已有 Part 图纸升版 | overlay 仍显示在预检确认锚点下，公共 resolver 不返回计划节点 |
| U4 | 上传页定位借用目标 | 跳到指定目标父节点；不把借用父级当成 owner parent |
| C1 | 一个页面取消查询 | 不会终止另一个页面独立持有的 helper service |
| C2 | 导航期间有后台 sizes 任务 | 新导航优先，旧 sizes 可暂停/取消，不长期占用 service lock |
| C3 | 账号切换后旧 worker 返回 | 不更新新账号 UI 或新账号缓存 |
| C4 | 缓存中存在旧的完整兄弟集，新刷新只拿到部分页 | 仍标记 partial，不能覆盖成 complete |

### 8.3 性能验收

以 `VALIDATION.md` §2.38 的现有现场基线为参照，不要求每项都达到某个绝对毫秒数；必须用同一 CAXA 环境、同一 Part、同一缓存冷/热状态比较。

最重要的性能判据：

- 已知 `part_id` 的 Part 点击不再执行图号候选搜索；
- Basic 信息不等待 Product/完整父链/全部 children/文档下载；
- 定位只读取构建目标路径必需的层级，不为了得到 children count 拉取所有子件；
- 多次选择同一 Part 可以利用 resolver/cache，不重复执行相同的 ID/context 请求；
- 大小补全不会让新导航长时间排队。

每次对比至少记录 `search_ms/basic_ms/product_context_ms/owner_chain_ms/path_map_ms/documents_ms/cache_ms/total_ms`，并标明 cold/warm、SQL/EAP source、是否 helper 重连。

### 8.4 现有回归不能退化

- `tests/test_design_tree.py`：账号隔离、lazy child cache、partial paging、cache skeleton、precheck merge、orphan cleanup。
- `tests/test_query_feature.py`：图号/中文名称搜索、父链停在 Product root、查询结果 own/borrow 展示、SQL 结果归一化、Service cancel、离线夹具和文档/版本/导出功能。
- `tests/test_upload_design_tree_regressions.py`：计划 overlay、重复定位无 ghost、缓存保留兄弟、cold product/part locate、late result 不覆盖新搜索、预检 cache warmup。

重构完成前后都应运行 `compileall`、单测和当前 Qt 对应的 UI/独立验收；真实 CAXA 验收需使用不会重复上传或修改生产对象的只读样本。**本文件审查过程中没有执行这些测试，也没有连接真实 CAXA。**

---

## 9. 哪些方案不建议采用

| 不建议 | 原因 |
|---|---|
| 把查询页和上传页合并成一个通用设计树 QWidget | 两者 UI、菜单、计划覆盖层和操作语义不同；共享数据协议即可 |
| 以图号作为缓存主键 | 同图号可能重复、同 Part 可能多路径；Object ID 才是当前账号内的对象主键 |
| `part_id -> node_id` 一对一映射 | 同一个 Part 可同时有 owner 和 borrow 展示节点，也可能有多个产品/目录上下文 |
| `products[0]` / `folder_paths[0]` / `find_part_nodes()[0]` | 顺序不是唯一性证据；目录和路径必须通过真实关系消歧 |
| 把 `part_info` 当成统一的轻量读取命令 | 它有全量关系/底层诊断开销，会把诊断热路径化 |
| 新增一个一次性返回 Basic、Products、Parents、Children、Documents、Versions 的大 helper 命令 | 首屏加载和按需读取被重新耦合，任何一个慢 section 都拖慢整体 |
| 把所有 service 做成全局单例并共用 `abort()` | 当前 abort 是 helper 进程级操作，会扩大取消影响面 |
| 为公共解析重写 DesignTreeCache 或引入 ORM/通用 Repository 框架 | 当前 SQLite 缓存已足够支持需求，重写 schema 会扩大风险面 |
| 把上传计划节点写进基础设计树缓存 | 计划节点不是现网事实，可能污染查询页、定位和下一次预检 |
| 本轮同时拆 PDF、导出、工艺借用、上传状态机 | 这些不是本次重复定位问题的必要依赖，扩大变更面而不增加公共解析正确性 |
| 为提速增加任意 SQL/任意表名接口 | 破坏现有只读 SQL allowlist 和账号安全边界；保持固定命令 |

---

## 10. 最终实施建议

### 必须先确定的架构决策

1. `part_id` 是解析主键；图号只用于搜索与一致性校验。
2. `PartContext` 只保存真实 CAXA 只读事实；每个 section 有完整状态和来源。
3. `DesignPath` 以对象 ID 和关系边为证据；区分 owner 与 borrow_display。
4. ProductFolder 路径必须 canonical、root-reachable 且 Product membership 已核验。
5. 一对多路径不自动选第一个；没有足够证据则返回歧义/不完整。
6. 页面取消与缓存提交分开管理；请求失效不等于任意缓存写入都可以继续。
7. 每个页面继续拥有自己的 Service 生命周期；暂不跨页共享可被 `abort()` 终止的 helper。
8. 上传计划 overlay 继续由上传页面拥有，不进入 resolver/locator 的领域模型。

### 建议先做的三个代码改动

按风险/收益排序：

1. **先提取并统一 `resolve_cached_product_folder()`**，让查询页和上传页共用完整路径与 Product membership 校验。改动范围小，直接消除当前两页路径规则差异。
2. **给 `build_owner_chain_to_roots()` 增加有状态的返回值**，将多归属、无根、查询不完整、环分开表达；所有调用点先迁移到新结果，暂时保留旧函数兼容。
3. **新增 `part_basic_by_id` + `resolve_part_by_id()`**，先改 QueryPage 点击已有 Part 的调用链，证明不再重复 `search_parts_sql/query_part_navigation`，再迁移 upload side locate。

这三个点完成后，才值得做完整的 `PartContextResolver`/`DesignTreeLocator` 抽取和清理。若先新增大而全的 Resolver，再把当前有歧义的路径行为一起搬进去，只会把不一致封装得更深。

### 交付边界

本轮重构应交付：

- 领域 DTO 和解析状态契约；
- `PartContextResolver` 与 `DesignTreeLocator`；
- 一条按 ID 读取 Basic 的轻量只读 helper 命令；
- QueryPage 和 UploadDesignTreePanel 使用公共定位结果；
- 保留上传 overlay、查询文档/预览/版本/导出和写入行为；
- 新增离线测试、完整性能对照和少量真实 CAXA 只读验收记录。

不应交付：上传业务状态机重构、远端写入协议改造、任意 SQL、跨页面全局 helper 单例或新的 GUI 大框架。

---

## 11. 代码与文档索引

以下链接均指向本次评审基线 `feat/qt6-frontend`。行号用于快速跳转，代码后续变动后以函数名为准。

### 主要实现

- [`app/design_tree.py`：节点 ID、账号缓存和树缓存](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/design_tree.py#L99)
- [`DesignTreeCache.folder_path_exists/find_part_nodes`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/design_tree.py#L372)
- [`DesignTreeCache.merge_precheck_machine_nodes`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/design_tree.py#L872)
- [`DesignTreeCache._insert_part_children_rows`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/design_tree.py#L1117)
- [`query_logic.normalize_navigation/build_owner_chain_to_roots`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/query_logic.py#L123)
- [`CaxaQueryService.abort/navigate/search_parts`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/query_service.py#L195)
- [`CaxaQueryService.part_children_sql/part_parents_sql`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/query_service.py#L580)
- [`QtQueryPage.resolve_cached_product_folder`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/query_page.py#L78)
- [`QtQueryPage._activate_part_identity`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/query_page.py#L4073)
- [`QtQueryPage._locate_nav_in_design_tree`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/query_page.py#L2865)
- [`UploadDesignTreePanel._find_cached_node_id`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/upload_design_tree.py#L1711)
- [`UploadDesignTreePanel._locate_and_select`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/upload_design_tree.py#L1882)
- [`WorkerHandle`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/qt_ui/workers.py#L13)
- [`C# CmdQueryPartNavigation`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/caxa/caxa_helper/caxa_helper.cs#L5100)
- [`C# CmdPartInfo`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/caxa/caxa_helper/caxa_helper.cs#L2121)
- [`C# CmdPartChildrenSql`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/caxa/caxa_helper/caxa_helper.cs#L2424)
- [`C# CmdPartParentsSql`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/caxa/caxa_helper/caxa_helper.cs#L2547)
- [`C# CmdProductRootPartsSql`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/app/caxa/caxa_helper/caxa_helper.cs#L2628)

### 现有文档与测试

- [`docs/IMPLEMENTATION.md` §10、§15](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/docs/IMPLEMENTATION.md#L328)
- [`docs/BUSINESS_REQUIREMENTS.md` §12](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/docs/BUSINESS_REQUIREMENTS.md#L348)
- [`docs/BUILD_AND_TEST.md` §4.4 U0–U7](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/docs/BUILD_AND_TEST.md#L198)
- [`docs/VALIDATION.md` §2.35–§2.38](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/docs/VALIDATION.md#L780)
- [`tests/test_design_tree.py`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/tests/test_design_tree.py)
- [`tests/test_query_feature.py`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/tests/test_query_feature.py)
- [`tests/test_upload_design_tree_regressions.py`](https://github.com/rngt713-art/caxa-drawing-tools/blob/feat/qt6-frontend/tests/test_upload_design_tree_regressions.py)

---

## 12. 审查限制

本报告基于上述分支 HEAD 的公开源码和仓库文档进行静态审查。没有在本环境编译 C# helper、运行 Windows/Qt UI 测试或连接真实 CAXA，因此：

- 代码路径和职责重复来自实际源码；
- 当前分支文档中记录的测试/现场耗时作为已有项目证据引用，但本次没有独立复跑；
- “可能造成缓存污染/路径误选”的场景已标为风险或验收要求，不能视为已经发生的现场故障；
- 正式实施仍需按 `docs/BUILD_AND_TEST.md` §4.4 完成离线与真机只读验收。

**总评**：当前架构足以支撑这次渐进重构。应把公共边界建立在“按 ID 的只读事实解析”和“有证据的路径定位”上，而不是把现有页面代码机械搬入一个公共大类。先统一 ProductFolder 和 owner/borrow 路径语义，再消除已知 ID 的重复导航，最后迁移两页。这样可以获得主要收益，同时最大限度保持成熟上传业务和现有 Qt 页面行为稳定。
