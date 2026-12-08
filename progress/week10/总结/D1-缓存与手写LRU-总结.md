# D1 总结 · 缓存与手写 LRU（2026-12-08）

> 本日资产：新增 `CachePort`/`RedisCache`/`LRUCache` 三个实现 + `GET /kbs` 缓存纵切片 + 4 坑埋坑版全闭环；142 passed / 96.80%，W2 手写 LRU 老账销账。
> 环境：Python 3.11.17 / `collections.OrderedDict` / `redis.asyncio` + `fakeredis.TcpFakeServer` 真 TCP 6392；mypy 80 files、ruff 95 files。
> 门禁：`ruff check` / `ruff format` / `mypy` / `pytest 142 passed 4 skipped` / 覆盖率精确 96.80% ≥ 95.0%，全绿。
> 第四档（埋坑版内嵌）：4 坑命中 4（坑1 现场口述 3 档，坑2/3 闭卷背书 3 档，坑4 补答 2 档）——判卷见 `D1-缓存埋坑-判卷.md`。

---

## 一、知识地图（按面试出场率降序）

| # | 知识点 | 出场率 | 掌握要求 | 本日证据 |
|---|---|---|---|---|
| 1 | 缓存 key 必须含所有影响返回值的参数 | ★★★★★ | 能讲清漏 `owner_id` 为什么是"安全事故"而非 bug | 坑1：`knowledge_bases.py:43` 补 `user['id']` |
| 2 | LRU 命中 `move_to_end` / 超容 `popitem(last=False)` | ★★★★★ | 能默写 `LRUCache.get/set` 方法体 | 坑2/3：`cache.py:69`/`:77`，闭卷第1题全对 |
| 3 | 缓存命中省什么、不省什么 | ★★★★☆ | 能说"省查库、不省验人"及理由 | 坑4：实测 `KB SELECT=0`；闭卷第3题补答 |
| 4 | `OrderedDict` O(1) vs `list.pop(0)` O(n) | ★★★★☆ | 能画出哈希表+双向链表解释 O(1) | 教材§四；面试问法 |
| 5 | 端口+适配层（`CachePort` Protocol） | ★★★★☆ | 能说换 Redis 实现时调用点为何不动 | `core/cache.py:18` + `deps.py:get_cache` |
| 6 | TTL 与"答案会过期" | ★★★★☆ | 能说 TTL 到期前看到旧数据是缓存的代价 | 教材§三.4；`RedisCache.set(ex=ttl)` |
| 7 | `redis.asyncio` + fakeredis 真 TCP 测试 | ★★★☆☆ | 能说清为什么不用内存直连、为什么异步 | `test_cache.py` 端口 6392 |
| 8 | 缓存收益公式 / 命中率不能编 | ★★★☆☆ | 能说"命中次数×单次代价"，拒绝编百分比 | 教材§十一·五 |
| 9 | Redis 五结构场景（L 级） | ★★☆☆☆ | 只记场景，不进自测 | 教材§七 |
| 10 | 反场景：缓存帮倒忙 | ★★★☆☆ | 能举"数据每请求都变"为何缓存有害 | 教材§六 |

---

## 二、逐个知识点讲透

### 1. 缓存 key 必须含所有影响返回值的参数

**一句话定义**：key 决定"哪些请求算同一个问题"，必须包含所有会改变返回值的参数。

**为什么存在**：缓存是跨请求共享的字典，key 相同 = 同一份答案。只按 `page/size` 做 key，A、B 两个用户的请求会命中同一条缓存——A 的私有知识库列表被 B 拿到。没有这条约束，缓存就从"加速器"变成"串数据管道"。

**怎么用**：
```python
# 修复后 knowledge_bases.py:43
key = f"kb:list:{user['id']}:{params.page}:{params.size}"
cached = await cache.get(key)
if cached is not None:
    return Page[KBOut].model_validate_json(cached)
```

**底层机制**：`CachePort` 的实现是一个 `dict[str, str]`（LRU 版是 `OrderedDict`），`get(key)` 就是一次哈希查表。key 的构造是拼接字符串——少拼一个 `user['id']`，两个用户的 key 字节完全相同，查表必然命中对方那条。这不是概率问题，是确定性串数据。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | key 漏 `owner_id` | A 看到 B 的私有列表，无任何报错 | 含所有影响返回值的参数 |
| 2 | key 漏 `page/size` | 第1页缓存被第2页命中，返回错页 | 分页参数进 key |
| 3 | 时间窗接口漏 `created_after/before` | 不同时间窗计数串数据 | 时间参数进 key |
| 4 | 把用户对象也缓存进去 | 封禁用户仍能读到旧身份 | 只缓存"答案"，验人每次都做 |

**面试问法**："给你一个 `GET /kbs` 列表接口，你会怎么设计缓存 key？"
> 30 秒版：key 要包含所有会改变返回值的参数——用户 id、page、size，有时间窗还要加 created_after/before。少一个就会静默串数据，漏 owner_id 是安全事故，因为 A 能看到 B 的私有列表，而且没有任何报错。

**追问链**：
→ *"漏了 owner_id 会怎样，是 bug 还是事故？"* 事故——两个用户鉴权都通过、路径相同，B 拿到 A 的私有列表，日志无告警，用户自己都不知道。
→ *"封禁一个用户后，他在缓存命中路径上还能读到数据吗？"* 能读到列表缓存，但**验人每次都做**（`get_current_user` 不在缓存里），封禁立即生效——缓存不改变安全边界。
→ *"项目里你怎么落地的？流量涨十倍怎么办？"* `knowledge_bases.py:43` 的 key 含 `user['id']`；涨十倍时 key 维度不变，但要靠 TTL + D3 的失效策略保证数据新鲜。

### 2. LRU 命中 `move_to_end` / 超容 `popitem(last=False)`

**一句话定义**：LRU 是"最近最少使用"淘汰策略，命中把键挪到最新端，超容从最旧端踢。

**为什么存在**：缓存内存有限，满了必须踢人。LRU 假设"最近用过的等会儿还会用"（局部性原理），所以踢最久没碰的。没有它，要么内存无限涨，要么踢错热数据。

**怎么用**：
```python
# core/cache.py:66-77
async def get(self, key: str) -> str | None:
    if key in self._data:
        self.hits += 1
        self._data.move_to_end(key)   # 坑2：命中必须挪端
        return self._data[key]
    self.misses += 1
    return None

async def set(self, key, value, *, ttl=60) -> None:
    self._data[key] = value
    if len(self._data) > self.capacity:
        self._data.popitem(last=False)  # 坑3：超容淘汰最旧
```

**底层机制**：`OrderedDict` = 哈希表 + 双向链表。`move_to_end` 改几个指针 O(1)，`popitem(last=False)` 弹左端 O(1)。换成 `list`，删第一个元素后面全部前移一位，10 万个元素搬 99999 次，O(n)。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 命中不 `move_to_end` | LRU 退化成 FIFO，热数据先被踢 | 每次 get 命中挪右端 |
| 2 | `popitem(last=True)` | 踢掉刚写的最新数据 | `last=False` 弹左端 |
| 3 | 用 `list.pop(0)` | O(n) 搬移 | `OrderedDict.popitem(last=False)` |
| 4 | 用 `functools.lru_cache` 假装手写 | W2 老账没销 | 自己写 OrderedDict 类 |

**面试问法**："手写个 LRU，讲思路。"
> 30 秒版：哈希表加双向链表，Python 直接 `OrderedDict`。get 命中 `move_to_end` 到最新端，put 超容量 `popitem(last=False)` 淘汰最旧端，两个操作都 O(1)。再加 hits/misses 计数观测命中率。

**追问链**：
→ *"为什么不用 list？"* list 是连续数组，删头元素 O(n) 搬移；OrderedDict 改指针 O(1)。
→ *"命中不挪端会怎样？"* 退化成 FIFO——一个高频键永远停在左端，容量一满先被踢，命中率悄悄掉，零症状。实测 `get(a)` 后顺序应是 `['b','a']` 而非 `['a','b']`。
→ *"项目里 LRU 实现用在哪？流量涨十倍怎么办？"* `core/cache.py` 是对照实现，生产走 Redis；涨十倍时本地 LRU 换 RedisCache，调用点不动（靠 CachePort）。

### 3. 缓存命中省什么、不省什么

**一句话定义**：命中跳过的是查库，不省的是验人和算 key。

**为什么存在**：缓存的收益来自"不发那条业务 SQL"。但安全边界（验人）不能被缓存绕过——否则一个已封禁用户还能读到缓存里的旧数据。这是设计取舍：每次多一次验人的查询，换封禁/撤销即时生效。

**怎么用**：命中分支直接 `return Page[KBOut].model_validate_json(cached)`，不再调 `KBService.list()`；`get_current_user` 依赖照常在缓存判断之前执行。

**底层机制**：FastAPI 依赖解析先跑 `get_current_user`（查 users 表确认身份），进入 handler 后才算 key、读缓存。缓存命中的 `if` 里只有"返回缓存值"，没有查 KB 表的分支——实测第二次 GET 的 `knowledge_bases` SELECT = 0，但 users 表的验人查询仍在。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 命中后仍调 `.list()` | 缓存白加，SQL 一条没省 | 命中直接 return |
| 2 | 把验人也缓存 | 封禁用户读到旧身份 | 验人每次做 |
| 3 | 说"命中省掉验人" | 概念错，安全边界被绕过 | 省查库不省验人 |

**面试问法**："第二次命中缓存，哪些步骤省了，哪些没省？"
> 30 秒版：省掉的是查 KB 列表那条 SQL，算 key 和读缓存还在；验人一步都不能省——封禁和撤销登录必须即时生效，不然被封的账号还能读到缓存数据。这是用"每次多一次验人查询"换"安全边界不被缓存破坏"。

**追问链**：
→ *"验人那条 SQL 能省吗？"* 不能，封禁/撤销必须即时生效。
→ *"封禁后缓存里还有他的列表怎么办？"* 列表缓存还在，但验人先拦住，他请求根本进不到命中分支。
→ *"项目里实测条数是多少？"* 第一次 GET 7.36ms 查库+回填，第二次 3.79ms、`KB SELECT=0`（临时脚本 `before_cursor_execute` 监听）。

### 4. `OrderedDict` O(1) vs `list.pop(0)` O(n)

**一句话定义**：哈希表+双向链表让定位和改序都是 O(1)，连续数组删头元素要搬移是 O(n)。

**为什么存在**：面试官爱追问"你手写的 LRU 凭什么快"——答不出这层就止步二面。

**怎么用**：教材 §四对照表；`move_to_end`/`popitem(last=False)` 都作用在 OrderedDict 上。

**底层机制**：OrderedDict 内部维护双向链表，节点按访问顺序排列，哈希表按 key 定位节点。定位 O(1) + 摘链挂链 O(1) = 命中挪端 O(1)、淘汰队头 O(1)。list 是内存连续数组，删头元素后所有元素前移，n-1 次搬移。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 认为 `move_to_end` 是 O(n) | 白板答错 | O(1) 改指针 |
| 2 | 认为 dict 有序靠排序 | 机制讲不清 | 靠双向链表维护顺序 |

**面试问法**："OrderedDict 为什么能做 LRU？"
> 30 秒版：它内部是哈希表加双向链表，哈希表按 key 定位 O(1)，链表改指针 O(1)。命中把节点挪到队尾、超容弹队头，都是 O(1)，正好是 LRU 要的两个操作。

**追问链**：
→ *"list 为什么不行？"* 连续数组删头要搬移 n-1 个元素，O(n)。
→ *" dict 本身有序吗？"* 3.7+ 的普通 dict 保插入序，但不支持 `move_to_end`/`popitem(last=False)`，做 LRU 还得 OrderedDict。
→ *"项目里为什么用 OrderedDict 而不是第三方库？"* 标准库、无额外依赖、语义正好；`lru_cache` 不许用（W2 老账要手写）。

### 5. 端口+适配层（`CachePort` Protocol）

**一句话定义**：业务层依赖抽象接口，具体实现（本地 LRU / Redis）通过依赖注入装配。

**为什么存在**：本机没 redis-server、CI 没 Redis，测试要用 LRU 替身；生产要连真 Redis。把两者塞进同一处，测试和生产就分不开。端口+适配层让换实现时调用点不动。

**怎么用**：
```python
# core/cache.py:18
class CachePort(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, *, ttl: int = 60) -> None: ...
    async def delete(self, key: str) -> None: ...
# deps.py:get_cache 选实现；conftest 用 dependency_overrides 换 LRU 替身
```

**底层机制**：Protocol 是结构化类型（鸭子类型），`LRUCache` 和 `RedisCache` 都实现了三个方法就自动满足 `CachePort`，无需继承。`Depends(get_cache)` 在运行时返回哪个实例由装配决定，handler 里的 `cache.get/set` 调用完全不感知。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | handler 直接 import redis | 测试必须起真 Redis | 依赖 CachePort |
| 2 | 用 ABC 继承而非 Protocol | 第三方类改不了继承 | Protocol 结构化 |
| 3 | 缓存实现做成全局单例 | 测试间串数据 | 依赖注入 + override |

**面试问法**："测试环境没有 Redis，你怎么测缓存逻辑？"
> 30 秒版：定义 `CachePort` 协议，业务层只依赖它。生产注入 RedisCache，测试用 dependency_overrides 换成 LRU 替身。换实现时 handler 一行不改，这就是端口+适配层。

**追问链**：
→ *"Protocol 和 ABC 区别？"* Protocol 结构化无需继承，ABC 要显式继承；第三方类只能靠 Protocol。
→ *"为什么异步方法？"* 生产接 `redis.asyncio`，同步接口会把事件循环堵住（W9 的坑）。
→ *"项目里落点在哪？"* `CachePort` 在 `cache.py:18`，装配在 `deps.py:get_cache`，测试替换在 conftest。

### 6. TTL 与"答案会过期"

**一句话定义**：TTL（Time-To-Live）给每条缓存设过期时间，避免库改了缓存还是旧的。

**为什么存在**：缓存的前提是"同一 key 一段时间内答案稳定"，但数据会变。TTL 是兜底——最坏情况陈旧 TTL 秒，而不是永久错。

**怎么用**：`RedisCache.set(key, value, ex=ttl)`；`LRUCache` 对照实现不展开 TTL（只演示容量淘汰）。

**底层机制**：Redis 的 `EX` 参数让 key 到秒级自动过期；Python 侧 `datetime.now(UTC)` 在 3.11.17 下微秒精度（`microsecond=195828`），够做秒级 TTL。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 缓存永久不过期 | 库改了永远读到旧值 | 设 TTL |
| 2 | TTL 当成"立刻一致" | 改完立刻刷看不到新值 | 要立刻一致需 D3 主动失效 |

**面试问法**："库里数据改了，缓存怎么办？"
> 30 秒版：最简单是 TTL 兜底，最多陈旧一个 TTL 周期。要"改完立刻可见"就得在写路径主动失效对应 key，那是 Cache Aside 模式，本周 D3 讲。今天先把"TTL 到期前看不到新值"这个现象钉住。

**追问链**：
→ *"TTL 设多长？"* 看业务容忍度——个人项目数据变化慢，60 秒够；金融之类要更短或主动失效。
→ *"TTL 到期瞬间大量请求穿透怎么办？"* 缓存击穿，D2 讲（互斥锁/逻辑过期）。
→ *"项目里 TTL 多少？"* `RedisCache.set` 默认 60 秒，`list_kbs` 回填传 ttl=60。

### 7. `redis.asyncio` + fakeredis 真 TCP 测试

**一句话定义**：生产用异步 Redis 客户端，测试用 fakeredis 起真 TCP 端口走标准协议，不是内存直连。

**为什么存在**：本机没 redis-server/Docker，但"用内存 mock"测不到客户端协议层的问题。fakeredis 的 `TcpFakeServer` 起真端口，redis-py 走标准连接，能测到 PING/TTL/SETNX 全链路。异步是因为 W9 踩过同步阻塞事件循环的坑。

**怎么用**：`test_cache.py` 的 `fake_redis_server` fixture 起 6392 端口，`Redis(host, port, decode_responses=True)` 连接。

**底层机制**：`TcpFakeServer` 实现了 Redis 协议的服务端，redis-py 用 RESP 协议通信，和真 Redis 的交互路径一致。`decode_responses=True` 让 get 返回 `str` 而非 `bytes`；`RedisCache.get` 仍显式处理 `bytes | str | None`（mypy strict 要求）。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 用同步 Redis 客户端 | 阻塞事件循环（W9 坑） | `redis.asyncio` |
| 2 | get 返回 bytes 没解码 | mypy 报 `bytes\|str\|None` | 显式 isinstance 判断 |
| 3 | 内存直连 mock | 测不到协议层 | TcpFakeServer 真 TCP |

**面试问法**："没 Redis 环境怎么测 Redis 缓存？"
> 30 秒版：用 fakeredis 起一个真 TCP 端口，redis-py 走标准协议连它，能测到协议层而不是内存 mock。生产用 `redis.asyncio` 异步客户端，避免阻塞事件循环。

**追问链**：
→ *"为什么不用内存 mock？"* 测不到 RESP 协议、TTL 传递这些真实交互。
→ *"异步客户端为什么重要？"* W9 实测同步调用把 p99 拉到 11000ms，异步是底线。
→ *"项目里端口多少？"* 测试用 6392（另一个 6390/6391 是前期探活）。

### 8. 缓存收益公式 / 命中率不能编

**一句话定义**：收益 = 命中次数 × 单次查库代价；命中率个人项目测不出，不许编百分比。

**为什么存在**：教材硬规矩——个人项目没有真实负载，任何"命中率 95%"都是编的。能测的是可复现指标：同一 key 两次请求，SQL 条数 2→0。

**怎么用**：`业务链条三问` 第③问标"待有真实负载"，实测只写 SQL 条数和 hit/miss 计数。

**底层机制**：收益来自"不发那条 SQL"，而 SQL 代价依赖数据量、索引、并发——没有压测就只有"条数"这个确定性指标，没有"百分比"这个统计量。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 编命中率百分比 | 面试一问细节就穿帮 | 标"待有真实负载" |
| 2 | 只看功能绿就说缓存生效 | 缓存白加也绿 | 数 SQL 条数 |

**面试问法**："你这个缓存收益多大？"
> 30 秒版：我能确定的是同一 key 第二次请求 KB 表查询从 2 条降到 0 条。命中率百分比没有真实负载测不出来，我不编——这是指标纪律。

**追问链**：
→ *"为什么不测个命中率？"* 个人项目请求量太小，测出来没统计意义。
→ *"那怎么证明缓存有效？"* SQL 监听条数 2→0 + hit/miss 计数 0/1→1/1。
→ *"真实系统怎么测？"* 上生产看监控，或压测工具造负载。

### 9. Redis 五结构场景（L 级）

**一句话定义**：string 缓存值、hash 存对象字段、list 做队列、set 去重、zset 排行榜/延迟队列。

**为什么存在**：了解 Redis 不止 string，面试会问"什么场景用什么结构"。L 级只记场景不展开命令。

**怎么用**：本期只用 string（缓存 JSON 字符串），其余了解。

**底层机制**：五种结构对应不同底层编码（SDS/ziplist/skiplist 等），L 级不展开。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 把 zset 当普通 set 用 | 丢排序能力 | zset 带 score |

**面试问法**："Redis 有哪几种结构，各什么场景？"
> 30 秒版：string 缓存值、hash 存对象字段、list 做消息队列、set 去重和共同好友、zset 排行榜和延迟队列。本期我只用了 string。

**追问链**：
→ *"zset 为什么能做延迟队列？"* score 存时间戳，按 score 范围取到期的。
→ *"本期为什么只用 string？"* 缓存的是序列化后的 JSON 列表，用 string 够了。
→ *"项目里用到其他结构吗？"* 没有，L 级了解，不进自测。

### 10. 反场景：缓存帮倒忙

**一句话定义**：数据每请求都变、写多读少、key 漏维度、缓存本身慢时，缓存反而有害。

**为什么存在**：缓存不是银弹。面试爱问"什么时候不该用缓存"，答不出说明只会套模板。

**怎么用**：教材 §六四条反场景。

**底层机制**：缓存收益 = 命中×代价，当答案不稳定（命中即错）或维护成本 > 收益（写多读少）时，公式取负。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 实时数据也缓存 | 返回旧答案 | 判断"答案是否稳定" |
| 2 | 写多读少也缓存 | 失效维护成本爆炸 | 别缓存 |

**面试问法**："什么时候不该用缓存？"
> 30 秒版：数据每次都变（缓存命中就是返回错误答案）、写多读少（失效成本大于收益）、key 设计漏维度（串数据比不缓存更危险）、缓存本身比查库还慢。核心判断是"同一 key 一段时间内答案稳不稳定"。

**追问链**：
→ *"key 漏维度算不算反场景？"* 算，而且是安全事故级——不缓存只是慢，串数据是静默错数据。
→ *"远程 Redis 网络差呢？"* 算 key + 读缓存的代价接近查库，缓存白加。
→ *"项目里有没有反场景？"* `GET /kbs` 数据变化慢、读多写少，正是缓存的好场景。

---

## 三、30 秒答案集（合上文档能背出来）

1. LRU = Least Recently Used，淘汰最久未使用的键。
2. LRU 两个操作：get 命中 `move_to_end`、超容 `popitem(last=False)`，都 O(1)。
3. OrderedDict = 哈希表+双向链表，定位 O(1)、改指针 O(1)；list 删头 O(n) 搬移。
4. 缓存 key 含所有影响返回值的参数：owner_id/page/size/时间窗。
5. 漏 owner_id = A 看到 B 的私有列表，是安全事故不是 bug——静默、无报错。
6. 命中省查库、不省验人；验人是安全边界，封禁要即时生效。
7. 缓存收益 = 命中次数 × 单次查库代价；命中率个人项目测不出，不编。
8. TTL 是兜底：最多陈旧一个 TTL 周期；要立刻可见需 D3 主动失效。
9. 端口+适配层：`CachePort` 协议 + 依赖注入，换 Redis 实现调用点不动。
10. 没 Redis 环境用 fakeredis `TcpFakeServer` 起真 TCP，redis-py 走标准协议。
11. 异步 Redis 客户端是底线，同步会阻塞事件循环（W9 p99 11000ms）。
12. `functools.lru_cache` 不算手写 LRU，W2 老账要用 OrderedDict 自己写。
13. 反场景：数据每请求都变、写多读少、key 漏维度、缓存本身慢——别缓存。
14. `list_kbs` 实测：第一次 GET 查库+回填，第二次 `KB SELECT=0`。
15. 命中不挪端 → LRU 退化成 FIFO，热数据先被踢，零症状。

---

## 四、白板手写靶（只放代码，不放解释）

**靶 1：LRUCache 的 get / set**
```python
async def get(self, key: str) -> str | None:
    if key in self._data:
        self.hits += 1
        self._data.move_to_end(key)
        return self._data[key]
    self.misses += 1
    return None

async def set(self, key, value, *, ttl=60) -> None:
    self._data[key] = value
    if len(self._data) > self.capacity:
        self._data.popitem(last=False)
```
要点：命中必须 `move_to_end`；超容必须 `popitem(last=False)`，两个都别漏。

**靶 2：`GET /kbs` 缓存纵切片**
```python
key = f"kb:list:{user['id']}:{params.page}:{params.size}"
cached = await cache.get(key)
if cached is not None:
    return Page[KBOut].model_validate_json(cached)
result = KBService(KBRepository(session), session=session).list(user["id"], params.page, params.size)
await cache.set(key, result.model_dump_json(), ttl=60)
return result
```
要点：key 含 `user['id']`；命中直接 return 不再查库。

**靶 3：`CachePort` 协议**
```python
class CachePort(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, *, ttl: int = 60) -> None: ...
    async def delete(self, key: str) -> None: ...
```
要点：三个 async 方法；Protocol 结构化类型，实现无需继承。

---

## 五、踩坑实录（只写当天真踩的）

| 坑 | 现象 | 教训 |
|---|---|---|
| 坑3 修复漏缩进空格 | `popitem(last=False)` 打了 11 个空格（应 12），Python 合法但 `ruff format` 报 FAIL、门禁红 | Python 合法 ≠ 格式合规；门禁最后一步 `ruff format --check` 会抓 |
| probe2 骨架判定方向写反（用户抓的） | `order == ["b","a"]` 在全修好时报 ATTACKED；`_judge(n, attacked)` 传 True 才是坑在 | 写探针先确认 `attacked` 语义；用 `!=` 匹配"实际≠期望" |
| probe2 加 `set c` 引入耦合（用户版） | 坑2修好坑3没修时误报 ATTACKED | 一个探针只测一个坑，参数里多一步操作就引入耦合 |
| 坑4 临时脚本 importlib 加载报错 | `@dataclass` 解析时 `sys.modules.get(...)` 返回 None → AttributeError | importlib 动态加载模块必须先 `sys.modules[name]=m` 再 exec_module |
| 门禁"绿≠对"再次应验 | 4 坑全在测试盲区，142 passed 全绿时坑还埋着 | 功能测试绿不代表缓存语义对，要靠探针+SQL监听 |

---

## 六、可以讲成故事的三段

**故事 1：8000 次查询，7970 次是同一个答案**
背景：小李一天刷列表 8000 次，数据库只变 30 次。我以为是"把 SQL 写快一点"。实际是——这 7970 次问的是同一个已经答过的问题，缓存把答案记下来直接抄就行。教训：优化分两种，一种是"让 SQL 更快"，一种是"这条 SQL 能不能不发"——W10 的分界线就在这。

**故事 2：坑1——用户没写测试，反而抓到了最危险的事故**
背景：埋坑版里 key 漏了 owner_id，功能测试全绿。我以为是"缓存白加的小性能坑"。实际是——A 用户能看到 B 的私有知识库列表，两个用户鉴权都通过、路径相同、零症状、日志无告警，是**安全事故**。用户现场口述时还区分了"FastAPI 依赖缓存 per-request 自动隔离" vs "业务缓存跨请求手工隔离"——这层区分比我给的判卷答案还深。教训：缓存的 key 漏一个维度，不是 bug 是事故，因为静默错数据比报错更可怕。

**故事 3：探针2 的一波三折——用户抓了我两次错**
背景：我给的 probe2 骨架写 `order == ["b","a"]`，判定方向反了，全修好反而报 ATTACKED。我以为是"改个等号就行"。实际是——用户改成 `!= ['a','c']` 方向对了，但加了 `set c`，让探针2 同时受坑3 影响，坑2修好坑3没修时误报。我实测四种开关组合，才定稿"单一职责版"（不加 set c + `!= ["b","a"]`）。教训：一个探针只测一个坑；`_judge` 的 attacked 语义（True=坑在）必须写对，否则整个验收反向。

---

## 七、能力画像与下日衔接

**强项（带证据）**：
1. 闭卷三答预判了全部四个坑——题1 LRU 顺序全对（坑2/3）、题2 key 含 owner_id 且指出"事故级"（坑1）、题3 命中链路答对（坑4）。这是真懂的最强证据。
2. 坑1 现场口述完整：层（api）+ 症状（A 看见 B 数据）+ 定性（安全事故）+ 零症状原因 + 机制 + 区分 FastAPI 作用域依赖 vs 业务缓存 + 测试盲区——判档 3 真懂，接近 4。

**待补（具体到哪句说不准）**：
1. 闭卷第3题当场写"没太理解意思"，补答才说对"省查库不省验人"——这个设计取舍要能一次说清，别等补答。
2. 坑2/3/4 没走现场口述（直接报"修好了"），第四档的白板肌肉只练了坑1——面试现场没探针没 AI，得能当场说层、说症状、点行。

**下日预告（预告坑，不预告内容）**：
1. D2 讲缓存穿透/击穿/雪崩——会撞"TTL 到期瞬间大量请求同时穿透"，逻辑过期 + 互斥锁写反就死锁。
2. 会撞 Cache Aside 的"先删缓存还是先更新库"——顺序反了就是脏数据回写，零症状。
3. 会撞 mypy strict 下 `redis.asyncio` 返回值类型——`get` 返回 `bytes | str | None`，漏一个分支就红（今天已经踩过一次）。
