# D1 教材 · 缓存与手写 LRU：一个键，凭什么能少查一次库

> 位置：W10-D1（2026-12-08）。本周主线第一讲 + W2 手写 LRU 老账销账日。
> 本篇所有实测读数均来自 2026-12-07 在本项目 venv（**Python 3.11.17** + 标准库 `collections.OrderedDict`）跑出的真数据，不是推理。
> 环境（2026-12-07 更正）：本机无 redis-server / Docker、WSL 被安全策略拦，但 **`redis` 已进主依赖、`fakeredis` 进 dev（都进 lock）**。生产走 `settings.redis_url` 连真 Redis；本机/CI 用 fakeredis 起**真 TCP 端口 6390** + redis-py 标准连接跑通（实测 PING/GET/TTL/SETNX/ZSET/五结构全通）。**不是内存模拟，代码走的是真 redis-py 客户端。** 手写 LRU 是"看懂淘汰机制"的对照实现，不是 Redis 的替代品。

## 本篇分级总表

| 节 | 主题 | 级别 |
|---|---|---|
| §零 | 主线时间轴（缓存接在哪） | A |
| §一 | 场景：同一个列表，一天被查 8000 次 | A |
| §二 | 最小可跑：20 行手写 LRU（本日动手核心） | A |
| §三 | 逐层拆：命中 / 未命中 / 容量 / 淘汰 / key | A |
| §四 | 机制：为什么 OrderedDict 是 O(1)，list.pop(0) 不是 | A |
| §五 | 落点：`GET /kbs` 加缓存（含 owner 隔离 + 时间窗） | A |
| §六 | 反场景：什么时候缓存会让你更慢 / 更少人看到真数据 | A |
| §七 | Redis 五结构速览（只记场景，不展开） | L |
| §八 | 易错点表 | A |
| §九 | 命令速查（PowerShell 优先） | B |
| §十 | 面试问法（30 秒版 + 追问链三层） | A |
| §十一 | 动手任务（销 W2 老账 + 缓存纵切片） | A |
| §十一·五 | 业务链条三问 | A |
| §十二 | 闭卷自测（题目清单前置 + 折叠答案） | A |

---

## §零 主线时间轴（A）

```
W7  你学会了"把数据放进库"（flush / commit / 事务边界）
W8  你学会了"每个请求验人 + 每个入口查库"（鉴权链）
W9  你学会了"事件循环被同步代码独占的代价，用 p99 量出来"
W10-D1  你要学会"让请求根本别打到库"——缓存
──────────────────────────────────────────────────────
分界线：W7–W9 的所有优化都在"让 SQL 更快 / 不堵"；
从今天起，优化变成"这条 SQL 能不能不发"。
```

**在线上哪个位置**：今天写的东西活在 `GET /kbs`（`api/v1/knowledge_bases.py:35-43`）这条只读链路的**最前面**——在 `KBService.list()` 之前拦一道：`key 在缓存里就直接返回，不在才查库并回填`。它不在某个新模块里孤零零跑，它是这条 handler 的一个前置判断。

---

## §一 场景：同一个列表，一天被查 8000 次（A）

先看具体的人，不先讲概念：

> **场景**：小李是团队管理员，打开知识库列表页。页面上有 20 个 KB，刷新一次走 `GET /kbs?page=1&size=20`。
> 这个页面他一天刷 40 次，团队 10 个人都在刷 → **一天 400 次**；compressed 加上前端轮询和误触，实际到后端的请求接近 **8000 次/天**。
> 每次这条请求都老老实实跑：`SELECT count(*) FROM knowledge_bases WHERE owner_id=?` + `SELECT ... LIMIT 20 OFFSET 0`。
> **8000 次里，数据库内容变过几次？** 可能 30 次。剩下 7970 次查的是同一份答案。
>
> 攻击者视角更直白：一个恶意脚本每秒打 `GET /kbs` 100 次，你的库就每秒跑 200 条 SELECT——你没被"黑"，只是被人反复问同一个已经答过的问题。**缓存就是把"答过的答案"记下来，下次直接抄。**

**敲前先猜**（写在纸上，别看下面）：给这个接口加缓存后，你觉得第二个请求会省掉什么？是省掉"验人"（查 users）还是省掉"查 KB 列表"？两者能一起省吗？

**反场景（什么时候这个疼不存在）**：如果 `GET /kbs` 每次返回的数据都不同（比如列表按"实时在线人数"排序、每次都变），缓存命中了反而是**错的**——你返回的是旧答案。缓存的前提是"**同一 key 在一段时间内的答案稳定**"。个人项目里数据变化慢，所以缓存收益极大；面试问缓存，问的就是"你凭什么认为这段时间里答案不会变"。

---

## §二 最小可跑：20 行手写 LRU（A，本日动手核心）

先不管 FastAPI，写一个最小的 LRU 缓存类。在 `scratch/` 里手敲（不许复制），跑完再对照下面的拆解。

```python
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.data: OrderedDict[str, object] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> object | None:
        if key not in self.data:
            self.misses += 1
            return None
        self.data.move_to_end(key)   # 命中 → 挪到"最近使用"端
        self.hits += 1
        return self.data[key]

    def put(self, key: str, value: object) -> None:
        if key in self.data:
            self.data.move_to_end(key)
        self.data[key] = value
        if len(self.data) > self.capacity:
            self.data.popitem(last=False)   # 淘汰"最久未用"端
```

**跑之前先猜**：`capacity=3`，依次 `put(a/b/c)` → `get(a)` → `put(d)`，此时 `data` 里剩哪三个键？

**实测读数**（Python 3.11.17，本项目 venv）：
```
初始       ['a', 'b', 'c']
命中 a 后  ['b', 'c', 'a']     ← a 被挪到最右（最近使用）
淘汰后     ['c', 'a', 'd']     ← b 是"最久未用"，被 popitem(last=False) 淘汰
```

逐行解读：
- `move_to_end(key)`：命中一次就把 key 挪到有序字典的**右端**（最近使用端）。左端自然就是"最久没碰过的"。
- `popitem(last=False)`：`last=False` = 从**左端**弹出 = 淘汰最久未用的。容量超了才淘汰。
- `hits/misses`：两个计数器——这是你后面能对着读数说"这次命中还是穿透"的唯一证据。没有计数，缓存就是黑盒。

**术语首现**：LRU = Least Recently Used（最近最少使用），一种**淘汰策略**——缓存满了，该踢谁？LRU 踢"最久没被访问过的"。对照组：FIFO 踢"最早放进去的"（哪怕它刚被访问过）、LFU 踢"访问次数最少的"（累计计数，不是最近）。

---

## §三 逐层拆：命中 / 未命中 / 容量 / 淘汰 / key（A）

### §三.1 命中与未命中（A）
- **命中（hit）**：key 在缓存里 → 直接返回缓存值 → **不发 SQL**。
- **未命中（miss）**：key 不在 → 查库 → 把结果 `put` 回缓存 → 下次就有。

一层一个判断：缓存的收益 = `命中次数 × 一次查库的代价`。所以命中率是核心指标——**但个人项目测不出真实命中率，别编百分比**（见 §十一·五）。

### §三.2 容量与淘汰（A）
缓存不可能无限大——内存是有限的。容量满了必须有淘汰策略。LRU 的假设：**最近用过的，等会儿大概率还会用**（局部性原理）。所以踢最久没碰的。

### §三.3 key 的设计——今天最该带走的一节（A）
key 决定了"哪些请求算同一个问题"。`GET /kbs` 的 key 至少要含：

| 维度 | 为什么要进 key | 不进会怎样 |
|---|---|---|
| `owner_id` | 知识库是用户私有的（`get_or_403`） | A 用户能看到 B 的列表——**串数据，安全事故** |
| `page` / `size` | 分页不同，结果不同 | 第 1 页的缓存被第 2 页命中，返回错页 |
| `created_after` / `created_before` | `/stats/count` 的时间窗（W9-D4 纵切片） | 不同时间窗的计数串数据 |

**一句话记住**：key 必须包含**所有会改变返回值的参数**。少一个，就是一次静默的错数据——和 W9 坑 1（重复鉴权）一样，运行时零症状，只是悄悄错了。

### §三.4 TTL：答案会过期（A）
缓存不能永久留——库里改了，缓存还是旧的。所以每个条目带一个**过期时间**（TTL, Time-To-Live）。`now(UTC)` 在 Python 3.11.17 下实测微秒精度（`microsecond=195828`），足以做秒级 TTL。D2 讲穿透/击穿/雪崩时，TTL 是核心变量。

---

## §四 机制：为什么 OrderedDict 是 O(1)，list.pop(0) 不是（A）

这是面试官爱追问的"你手写的 LRU 凭什么快"：

| 操作 | `OrderedDict`（双链表 + 哈希表） | `list`（数组） |
|---|---|---|
| 命中后挪到队尾 | `move_to_end` = **O(1)**（改几个指针） | `remove` + `append` = **O(n)**（搬移元素） |
| 淘汰队头 | `popitem(last=False)` = **O(1)** | `pop(0)` = **O(n)**（后面所有元素前移） |

**为什么会差**：`list` 在内存里是连续数组，删第一个元素，后面的全要往前挪一格——10 万个元素就要挪 99999 次。`OrderedDict` 内部是双向链表 + 哈希表：链表改指针是 O(1)，哈希表定位 key 是 O(1)，两者一拼就是 O(1) 的 LRU。

**手写 LRU 的正解**：用 `OrderedDict`（本题允许，因为它是标准库数据结构，不是"别人写好的 LRU"）；**不许**用 `functools.lru_cache` 假装手写（那是 W2 的旧账，核销表明确"不是手写 LRU"）。

---

## §五 落点：`GET /kbs` 加缓存（A）

真实链路（改之前先读）：`api/v1/knowledge_bases.py:35-43` 的 `list_kbs` → `KBService.list()` → repo 查库。缓存加在 handler 和 service 之间：

```python
# 伪代码骨架——动手时自己写，别照抄
key = f"kbs:list:{user['id']}:{params.page}:{params.size}"
hit = cache.get(key)
if hit is not None:
    return hit                      # 命中：不发 SQL
result = KBService(...).list(...)   # 未命中：查库
cache.put(key, result)              # 回填
return result
```

**三个必须自己回答的问题**（答不上别写）：
1. `key` 为什么要带 `user['id']`？（提示：W8 的 `get_or_403` 资源归属）
2. 库里新增了一个 KB，缓存里的旧列表要等多久才更新？用什么兜底？（答：TTL 到期前看不到——这是缓存的代价；兜底 = §三.4 的 TTL。让新 KB **立刻**出现的完整方案是 D3 的 Cache Aside，今天只负责把这个现象亲手造出来、钉在纸上）
3. 缓存和"验人"（`Depends(get_current_user)`）谁先谁后？（提示：缓存的是 KB 列表，不是用户对象）

---

## §六 反场景：缓存什么时候帮倒忙（A）

- **数据每请求都变**：命中即返回旧值，缓存变成"返回错误答案的加速器"。
- **写多读少**：每次写都要处理缓存失效，维护成本 > 省下的查询——这时候别缓存。
- **key 设计漏维度**：静默串数据（§三.3），比不缓存更危险——不缓存只是慢，串数据是**安全事故**。
- **缓存本身就慢**：如果"算 key + 读缓存"的代价接近查库（比如缓存是远程 Redis 且网络差），缓存白加。本机内存缓存没有这个问题，但真 Redis 要考虑。

---

## §七 Redis 五结构速览（L，只记场景不展开）

| 结构 | 一句话场景 | 本周用不用 |
|---|---|---|
| string | 缓存单个值（本期 LRU 缓存的就是它） | ✅ 语义对齐 |
| hash | 存对象字段（用户资料） | ❌ 了解 |
| list | 消息队列 / 最新列表 | ❌ 了解 |
| set | 去重 / 共同好友 | ❌ 了解 |
| zset | 排行榜 / 延迟队列 | ❌ 了解 |

**L 级红线**：结构命令、Redis Cluster、RDB/AOF 持久化、Redlock 实现细节——今天一句话交代，不进自测，不占动手时间。

---

## §八 易错点表（A）

| 错误写法 | 后果 | 正解 |
|---|---|---|
| `functools.lru_cache` 当"手写 LRU" | W2 老账没销，核销表写不出 `core/cache.py:行` | 自己写 `OrderedDict` 类 |
| `list.pop(0)` 淘汰 | O(n)，缓存越大越慢 | `OrderedDict.popitem(last=False)` O(1) |
| key 不含 `owner_id` | 串数据（安全事故） | key 含所有影响返回值的参数 |
| 命中后不 `move_to_end` | LRU 退化成 FIFO | 每次 `get` 命中都挪到最近端 |
| 没有 hit/miss 计数 | 说不出缓存有没有生效 | 两个计数器 + 日志 |
| 缓存永久不过期 | 库改了缓存还是旧的 | TTL（D2 展开三大问题） |

---

## §九 命令速查（B，本机 Windows PowerShell）

```powershell
# 跑手写 LRU 的实验脚本（仓库根）
& .\kb-service\.venv\Scripts\python.exe -c "from collections import OrderedDict; d=OrderedDict(a=1,b=2,c=3); d.move_to_end('a'); d.popitem(last=False); print(list(d))"

# 看当前 Python 版本与 now(UTC) 精度
& .\kb-service\.venv\Scripts\python.exe -c "import sys; from datetime import UTC,datetime; print(sys.version.split()[0], datetime.now(UTC).microsecond)"

# 跑门禁（在 kb-service 目录）
cd F:\WorkBuddy\2026-10-20-08-44-29\python-backend-roadmap\kb-service
& .\.venv\Scripts\python.exe scripts\check.py
```

（Git Bash 版把 `& .\...` 换成 `./...`；本机是 Windows，按上面 PowerShell 跑即可。）

---

## §十 面试问法（30 秒版 + 追问链三层）（A）

**问：手写一个 LRU 缓存，讲下思路。**
> 30 秒版：用哈希表 + 双向链表（Python 里直接用 `OrderedDict`）。`get` 命中就 `move_to_end` 到最近端，`put` 超容量就 `popitem(last=False)` 淘汰最久未用的，两个操作都是 O(1)。加 hits/misses 计数观测命中率。

**追问一层**：为什么不用 `list`？（答：O(n) 搬移，见 §四）
**追问二层**：key 怎么设计？漏了某个参数会怎样？（答：含所有影响返回值的参数；漏 owner_id = 串数据）
**追问三层**：库里数据变了，缓存怎么办？（答：今天先埋 TTL + 失效问题，D3 讲 Cache Aside 落地）

---

## §十一 动手任务（A）

> 只给交付物和验收标准，**不给怎么写**。卡住阶梯在下面折叠，一层一层看，卡 10 分钟再往下。

### 交付物
1. `kb-service/src/kb_service/core/cache.py`：手写 `LRUCache` 类（O(1) get/put + 命中计数）
2. `GET /kbs` 加缓存纵切片（key 含 owner + 分页参数，命中不发 SQL）
3. `D1-实测记录.md`：手写 LRU 的淘汰顺序读数 + 缓存前后 SQL 条数对比

### 验收标准（判什么，不给怎么写）
- `LRUCache` 能 grep 到 `move_to_end` 和 `popitem(last=False)`，不是 `lru_cache`、不是 `pop(0)`
- `get` 命中后顺序变化符合实测（§二读数）
- `GET /kbs` 第一次 miss 查库、第二次 hit 不查库（用 W7 探针的 SQL 监听法数条数）
- key 含 `user['id']`；两个不同用户的列表不串
- 门禁 `check.py` 全绿（预期 137 passed / 97.34%）

<details>
<summary>提示阶梯（卡 10 分钟再看下一层）</summary>

**L1**：`OrderedDict` 的 `move_to_end` / `popitem(last=False)` 是现成的，你只负责"命中挪右端、超容淘汰左端"的判断。
**L2**：缓存放哪一层？handler 里判断 + service 查库 + 回填，最容易写；但要考虑"用户 A 的 key 不能命中用户 B"。
**L3**：数 SQL 条数用 `before_cursor_execute` 事件监听（W7 探针同款），第一次 2 条（count+list），第二次 0 条。
</details>

---

## §十一·五 业务链条三问（A）

1. **哪个用户可见行为**：小李刷列表页，第二次起秒开（不发 KB 查询）；但改了 KB 名称后需要看到新值（D3 解决）。
2. **不做会怎样**：每次刷页都跑 2 条 SQL，8000 次/天变 16000 条；库压力大、p99 高——功能没错，只是慢且贵。
3. **可复现指标**：同一 key 连发两次请求，`SELECT ... knowledge_bases` 条数从 2 → 0；hit/miss 计数从 0/1 → 1/1。**命中率百分比待有真实负载再测，个人项目不编。**

---

## §十二 闭卷自测（A，题目清单前置 + 折叠答案）

**题目清单（先写在纸上，别翻答案）**
1. LRU 的英文全称？它淘汰谁？
2. 为什么 `OrderedDict` 是 O(1) 而 `list.pop(0)` 是 O(n)？
3. `get` 命中后为什么要 `move_to_end`？
4. `GET /kbs` 的缓存 key 至少含哪四个维度？
5. key 漏了 `owner_id` 会怎样？这算 bug 还是事故？
6. 缓存的收益公式是什么？命中率能编吗？

<details>
<summary>折叠答案（做完再看）</summary>

1. Least Recently Used，淘汰"最久未使用"的键。
2. OrderedDict 是哈希表+双向链表，定位 O(1)、改指针 O(1)；list 是连续数组，删头元素要搬移 n-1 个。
3. 维持"最近使用"顺序，让左端始终是最久未用的，淘汰才正确；不挪就退化成 FIFO。
4. `owner_id` + `page` + `size` + （对 count 接口）`created_after/before`——所有会改变返回值的参数。
5. A 用户能看到 B 的知识库列表——串数据，是**安全事故**不是普通 bug（静默、无报错）。
6. 收益 = 命中次数 × 单次查库代价；命中率**不能编**，个人项目无真实负载，标"待有真实负载"。
</details>
