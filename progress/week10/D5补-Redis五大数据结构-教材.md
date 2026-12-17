# W10-D5补 教材 · Redis 五大数据结构（从 L 级升 A：面试必考）

> **为什么补**：D1 §七只挂了一张 L 级速览表（一行一个场景，没命令、没底层、不进自测）。12-17 对 D5 闭卷复盘时被点出：**"这周的 Redis 有哪五种结构你都没说，但面试还是会考"** → 本篇把五种结构（string / hash / list / set / zset）升为 **A 必学**，补齐"值长什么样 / 命令 / 底层 / 场景 / 反场景 / 追问"。
> 命令语义用 **fakeredis 2.41.0 实测**（`scratch/_redis5_probe.py`，不进 git，输出见各节）；底层编码按 Redis 7.x 口径写，**本机无真实 Redis 进程，`OBJECT ENCODING` 未实测**，只记名字与原则，不背阈值数字。
> **配套可视化**：同目录 `D5补-Redis五大数据结构-可视化.html`——点「下一步」逐条执行命令看结构变化，hash / set 可切"小数据 ↔ 大数据"编码，zset 有跳表查找动画，总览页有选型小测。
> 沿用零基础版规格：场景先行、分级标注、反场景、30 秒版 + 追问链分档（【必答】/【认脸】）、闭卷自测题目前置 + 折叠答案。

## 本篇分级总表

| 节 | 标题 | 级别 | 说明 |
|---|---|---|---|
| §零 | 主线：五种结构 = 五种"读数据的方式" | — | 一句话记住选型轴 |
| §一 | 场景先行：五个需求逼出五种结构 | **A 必学** | 用错结构会怎样 |
| §二 | 五种结构总表 | **A 必学** | 形状 / 有序 / 重复 / 场景 |
| §三 | 逐个讲透：string / hash / list / set / zset | **A 必学** | 值形状图 + 逐条命令变化表 + 底层图 + 反场景；配 `可视化.html` |
| §四 | 选型：拿到题怎么选 | **A 必学** | 三步决策 |
| §五 | 底层编码（小数据紧凑 → 大数据换结构） | **B 会用** | 名字 + 原则，不背阈值 |
| §六 | 易错点表 | **A 必学** | 考前扫读 |
| §七 | 命令速查 | **B 会用** | 五种结构各 4–6 条 |
| §八 | 面试问法（30 秒版 + 追问链） | **A 必学** | 分档标注 |
| §九 | 闭卷自测（题目前置 + 折叠答案） | **A 必学** | 10 题 |
| §十 | 今日纸笔靶 | **A 必学** | 三行 |

---

## §零 主线：五种结构 = 五种"读数据的方式"（—）

前四天（D1–D4）你其实只用了两个结构：**string** 存整页 JSON（`cache.set(key, json, ttl=...)`）、**zset** 做滑动窗口限流三命令（D4 教材 §五）。今天补齐五张面孔。

```
string ── 一个值，怎么存怎么取           （缓存 / 计数 / 锁）
hash   ── 一堆 field→value，按字段读写     （对象）
list   ── 有顺序、可重复的队列             （最新 N 个 / 队列）
set    ── 不重复的无序集合                 （去重 / 交并差）
zset   ── member + score，按分数排序       （排行榜 / 延迟队列 / 限流）
```

**一句话分界线**：结构选型不是背"五种类型"，是回答**"这份数据我打算怎么读"**——整块读 → string；按字段读 → hash；按顺序读 → list；求集合关系 → set；按分数/时间范围读 → zset。

---

## §一 场景先行：五个需求逼出五种结构（A）

**谁、在干什么、疼在哪**：下个月要给 kb-service 补五个产品需求，你顺手全用 string 存 JSON 也能"做出来"，但每个都在别处还债：

| 需求 | 用 string 硬做会怎样 | 该用的结构 |
|---|---|---|
| 知识库列表整页缓存 | 正好合适 | **string**（本周已在用） |
| 用户资料卡：只改昵称，不想整对象取出来改完写回 | 整读整写 + 覆盖并发更新易丢字段 | **hash** |
| "最近浏览的 10 个知识库" | 每次取出来 `json.loads` 再切片 | **list**（LPUSH + LTRIM） |
| 文档标签去重 + "同时打了两个标签的知识库" | 取出来当 Python set 算——数据在客户端，并发下还对不上 | **set**（SADD + SINTER） |
| 热门知识库排行 + 登录限流 | 要么客户端排序，要么维护一个"有序的 JSON 数组" | **zset**（score 排序） |

**疼在哪**：结构选错，不是"做不出来"，是**把内存里的查询变成了全量搬运**——该按字段改的整对象读写、该排好序的拉回客户端排、该去重的自己写判断。面试问"Redis 有哪些数据类型、什么场景用"考的正是这张映射。

**反场景**：不是"结构越多越好"。每多存一份冗余结构（比如 hash 存资料 + zset 存排行）就多一处一致性要维护（D3 的教训：缓存和库之间本来就要删一遍，两份结构之间还要删一遍）。**能用一种结构解决就别拆两种。**

---

## §二 五种结构总表（A）

| 结构 | 值长什么样 | 有序？ | 可重复？ | 一句话场景 | 本周/项目落点 |
|---|---|---|---|---|---|
| **string** | 单个值（字符串 / 数字 / 二进制） | — | — | 缓存整块、计数器、分布式锁 | `knowledge_bases.py:69` 存整页 JSON；`SET NX` = 锁（D4） |
| **hash** | `field → value` 的映射 | 无 | field 不重复 | 对象字段局部读写（用户资料、购物车） | 未落；"用户资料卡"可落 |
| **list** | 按插入位置排的列表 | 按插入（头/尾） | 可重复 | 最新 N 个、简单队列、栈 | 未落；"最近浏览"可落 |
| **set** | 无序集合 | 无 | **不重复** | 去重、标签、共同关注、抽奖 | 未落；"文档标签"可落 |
| **zset** | `member → score` 映射，按 score 排序 | **按 score 升序** | member **不重复** | 排行榜、延迟队列、滑动窗口限流 | D4 限流三命令（ZADD/ZCARD/ZREMRANGEBYSCORE） |

> 记忆锚：**set 是"没有分数的 zset"，zset 是"每个成员带一个分数的 set"**；**hash 是"没有排序的字段表"，zset 是"有排序 + 有分数的字段表"**。

---

## §三 逐个讲透（A）

> **配套可视化**：同目录 `D5补-Redis五大数据结构-可视化.html`（在面板里直接预览，或浏览器打开）——每个结构可以点「下一步」逐条执行命令，看值在图上的结构怎么变；hash / set 有「小数据 ↔ 大数据」编码切换，zset 有跳表查找动画；总览页有选型小测。下面每节是它的文字版 + 机制补充。

每个结构都按同一个顺序讲透：**① 值长什么样（图）→ ② 逐条命令看结构变化（表 + 实测）→ ③ 底层怎么存（图）→ ④ 一次操作为什么可靠 → ⑤ 反场景与落点**。

### 3.1 string：一个值，怎么存怎么取

**① 值长什么样**——一把 key 指向一整块字符串，Redis 不看里面是什么：

```
  key            value（整块，对 Redis 不透明）
┌──────────┐   ┌─────────────────────────┐
│  kb:1    │──▶│ {"id":1,"name":"demo"}  │  TTL 60s
└──────────┘   └─────────────────────────┘
```

**② 逐条命令看结构变化**（fakeredis 2.41.0 实测；redis-py 默认返回 `bytes`）：

| 步 | 命令 | 键空间怎么变 | 返回 |
|---|---|---|---|
| 1 | `SET kb:1 '{"id":1,"name":"demo"}' EX 60` | 空 → 出现 `kb:1 = {...}`，挂 60s TTL | `OK` |
| 2 | `GET kb:1` | 不变（整块读出） | `b'{"id":1,"name":"demo"}'` |
| 3 | `SET lock:1 v1 NX EX 10` | `lock:1` 不存在 → 写入 v1 | `True` |
| 4 | `SET lock:1 v2 NX EX 10` | 键已存在 → **拒绝**，v2 没写进去，仍是 v1 | `None` |
| 5 | `INCR counter` | 不存在按 0 → `counter = 1` | `1` |
| 6 | `INCR counter` | `counter = 2` | `2` |

**③ 底层怎么存**——SDS（简单动态字符串）：

```
SDS：一个 string 值的真实内存布局（示意）
┌──────────┬──────────┬──────────────────────────────┐
│ len = 24 │ alloc=32 │ buf: {"id":1,"name":"demo"}\0 │
└──────────┴──────────┴──────────────────────────────┘
  O(1) 取长度   还留着余量      能存 \0（二进制安全）
```

- 为什么不用 C 的 `char*`：`strlen` 要扫到 `\0` 是 O(n)；内容里出现 `\0` 就被截断；每次拼接都可能越界重分配。SDS 头部记 `len`/`alloc`，三件事一次解决：**取长度 O(1)、二进制安全、追加前先看容量防溢出**。
- 三种编码：`int`（能当整数）/ `embstr`（短串，一次分配）/ `raw`（长串，分开分配）。编码由 Redis 自动选，`OBJECT ENCODING key` 可看（本机无真实 Redis，名字按 7.x 口径记，不背阈值）。

**④ 为什么 `INCR` 可靠**：Redis 执行命令是单线程的，"读出 → 加一 → 写回"在一条命令里做完，中间插不进别的命令；你在 Python 里 `GET` 再 `+1` 再 `SET` 是三条命令，并发下会丢计数。

**⑤ 反场景**：① 只想改 JSON 里的一个字段 → 仍要整取、反序列化、改、整写回（→ hash）；② 想对内容做范围查询/排序 → string 内部对 Redis 不透明（→ list / set / zset）。

**项目落点**：`knowledge_bases.py:69` `cache.set(key, result.model_dump_json(), ttl=60 + random.randint(0, 300))`——string 存 JSON + TTL 抖动；`core/cache.py` 的 `RedisCache.get/set` 就是对 `GET/SET` 的封装。

### 3.2 hash：对象字段的局部读写

**① 值长什么样**——一把 key 下面是一张 `field → value` 表，读写以 field 为单位：

```
 user:1
┌────────┬───────┐
│ field  │ value │
├────────┼───────┤
│ name   │ 张三  │
│ age    │ 24    │
│ city   │ 重庆  │
└────────┴───────┘
  一个 key，不是三个 key；没有下标、没有分数
```

**② 逐条命令看结构变化**：

| 步 | 命令 | 表怎么变 | 返回 |
|---|---|---|---|
| 1 | `HSET user:1 name 张三 age 22 city 重庆` | 空 → 新增 3 行 | `3`（新增 3 个 field） |
| 2 | `HSET user:1 age 23` | `age: 22 → 23`；name、city 不动 | `0`（返回**新增个数**，更新不算新增） |
| 3 | `HGET user:1 age` | 只读 age | `b'23'` |
| 4 | `HINCRBY user:1 age 1` | `age: 23 → 24` | `24` |
| 5 | `HGETALL user:1` | 读出全部 field | `{name: 张三, age: 24, city: 重庆}` |

**③ 为什么"只改一个字段"非它不可**——看两个人在并发下改同一条记录：

```
string 存整块 JSON（整读整写）            hash 存 field（局部写）
─────────────────────────────           ─────────────────────────────
A: 读出 {age:22, city:重庆}              A: HSET user:1 age 23
B: 读出 {age:22, city:重庆}              B: HSET user:1 city 成都
A: 改 age=23，整块写回                   两条命令各改各的 field，原子执行
B: 改 city=成都，整块写回
   → 把 A 的 age 盖回 22
最终 age=22（A 的修改丢了）              最终 age=23、city=成都（互不覆盖）
```

**④ 底层怎么存**——两种编码，按数据量自动切：

```
小数据 · listpack（一块连续内存）          超过阈值 · hashtable（按 field 哈希落桶）
┌──────┬──────┬─────┬────┬──────┬──────┐   bucket 0 → name=张三
│ name │ 张三 │ age │ 24 │ city │ 重庆 │   bucket 2 → age=24
└──────┴──────┴─────┴────┴──────┴──────┘   bucket 3 → city=重庆
 没指针、省内存；逐项扫，几个 field 很快    按 field 直接定位 O(1)；桶数组+指针更费内存
```

**⑤ 反场景**：① 要按 value 排序/范围查 → hash 按 field 哈希，不是排序结构（→ zset）；② **TTL 只能设在整把 key 上**，管不到单个 field（"会话中某个字段 5 分钟后过期"就要拆 key，或换 zset 用 score 记到期时间；Redis 7.4 起才有字段级过期 `HEXPIRE`，认脸即可）；③ 只读整块对象、从不局部改 → string 存 JSON 更省一次哈希结构。

**项目落点**：本周未落（D3 的 `delete_prefix` 删的是整页列表 key，与 hash 无关）。可落点：以后做"用户资料缓存"。

### 3.3 list：有序、可重复的列表 / 队列

**① 值长什么样**——一条线，左右两端都能进出，每个格子有下标：

```
  左 L（LPUSH / LPOP）                                右 R（RPUSH / RPOP）
   ┌─────┬─────┬─────┬─────┐
   │  z  │  a  │  b  │  c  │
   └─────┴─────┴─────┴─────┘
 idx  0     1     2     3   （-1 指最后一个 = c）
```

**② 逐条命令看结构变化**：

| 步 | 命令 | 线怎么变 | 返回 |
|---|---|---|---|
| 1 | `RPUSH docs:recent a b c` | 从右端依次进 → `[a, b, c]` | `3` |
| 2 | `LPUSH docs:recent z` | 从左端进 → `[z, a, b, c]` | `4` |
| 3 | `LRANGE docs:recent 0 -1` | 0 = 左端、-1 = 右端，两端都含 | `[z, a, b, c]` |
| 4 | `LPOP docs:recent` | 左端弹出 z → `[a, b, c]` | `z` |
| 5 | `LINDEX docs:recent 1` | 从左数 0→a、1→b（沿链走） | `b` |
| 6 | `LPUSH docs:recent x` | 左端进 x → `[x, a, b, c]` | `4` |
| 7 | `LTRIM docs:recent 0 2` | 只留 0..2 → `[x, a, b]` | `OK`（redis-py 返回 `True`） |

**同一个 list，换个进出方向就是另一种用法**：

```
栈     （同一端进出）  LPUSH x … LPOP   → 后进先出
队列   （两端）        LPUSH x … RPOP   → 先进先出
最近 N 个              LPUSH x + LTRIM 0 N-1 → 只留最新 N 个（旧的从尾巴裁掉）
```

**③ 底层怎么存**——quicklist（双向链表，每个节点里装一个 listpack）：

```
  head                                              tail
   │                                                  │
   ▼                                                  ▼
┌───────────┐   ⇄   ┌───────────┐   ⇄   ┌───────────┐
│ [z][a][b] │       │  [c][d]   │       │    [e]    │
│  listpack │       │  listpack │       │  listpack │
└───────────┘       └───────────┘       └───────────┘
  头尾进出 = 改两端指针 O(1)；按下标取 = 顺链数到第几个节点 O(n)
```

**④ 反场景**：① 想去重 → list 可重复（→ set / zset）；② 按 value 查找或排序 → 只能全扫 O(n)；③ **当消息队列用不可靠**：`LPOP/RPOP` 出队就没了——消费者拿到后崩溃，消息丢了；没有 ack、没有消费组、不能重复消费（→ Stream 或 W11 的 MQ）。

**项目落点**：本周未落；"最近浏览"可落（`LPUSH` + `LTRIM 0 9`）。

### 3.4 set：不重复的无序集合

**① 值长什么样**——一个只有成员、没有下标、没有分数、没有重复的袋子：

```
 tags:1  ──▶  ╭───────────────╮
              │  {a}    {b}   │   写入 a b a → 还是只有 a、b 两个
              ╰───────────────╯   没有顺序、没有下标、没有分数
```

**② 逐条命令看结构变化**：

| 步 | 命令 | 袋子怎么变 | 返回 |
|---|---|---|---|
| 1 | `SADD tags:1 a b a` | 进 a、b；第二个 a 撞重复被忽略 | `2`（**真正新增的个数**） |
| 2 | `SCARD tags:1` | 数成员 | `2` |
| 3 | `SISMEMBER tags:1 c` | 查 c 在不在 | `0`（不在） |
| 4 | `SADD tags:1 a` | a 已存在，不变 | `0` |
| 5 | `SADD tags:2 b c` | 第二个袋子 `{b, c}` | `2` |
| 6 | `SINTER tags:1 tags:2` | 两边都有的 | `[b]` |

**集合运算在 Redis 端一次算完，只传结果回来**：

```
tags:1 = {a, b}      tags:2 = {b, c}

SINTER  tags:1 tags:2 = {a,b} ∩ {b,c} = {b}     交集：同时打了两个标签的
SUNION  tags:1 tags:2 = {a,b} ∪ {b,c} = {a,b,c} 并集
SDIFF   tags:1 tags:2 = {a,b} − {b,c} = {a}     差集：只有 tags:1 有的
```

**③ 底层怎么存**——两种编码（小集合另有一套 listpack，认脸）：

```
全整数的小集合 · intset                  超过阈值 / 含字符串 · hashtable
┌────┬────┬────┬────┐                   bucket … → a
│  3 │  7 │ 11 │ 20 │  ← 有序整数数组      bucket … → b
└────┴────┴────┴────┘                   bucket … → c
 二分查找 O(log n)，紧凑省内存              O(1) 判断在不在，占内存多
```

**④ 反场景**：① 想要顺序/取最近 N 个 → set 无序（→ list）；② 要按分数排 → 没有分数（→ zset）；③ 海量元素判断"在不在"（如亿级 URL 去重）→ set 占内存，用布隆过滤器（认脸）。

**项目落点**：本周未落；"文档标签去重 / 标签交集"可落。

### 3.5 zset：member + score，按分数排序

**① 值长什么样**——每个 member 挂一个分数，整体按 `(score, member)` 排好队：

```
 hot
 ┌───────────┬───────────┬───────────┐
 │  b  → 1.0 │  c  → 1.0 │  a  → 5.0 │   ← score 小的在前
 └───────────┴───────────┴───────────┘
  同分按 member 字典序升序：b 在 c 前
  降序（ZREVRANGE）时反过来：a, c, b（同分字典序降序）
```

**② 逐条命令看结构变化**（这几行全是面试坑，逐行看）：

| 步 | 命令 | 队列怎么变 | 返回 |
|---|---|---|---|
| 1 | `ZADD hot 1 a` | 新增 a(1) | `1` |
| 2 | `ZADD hot 5 a` | **更新** a 的 score：1 → 5 | `0`（没有新增，a 仍只有一条） |
| 3 | `ZADD hot 1 b 1 c` | 插入 b(1)、c(1)；同分 b 在 c 前 | `2` |
| 4 | `ZCARD hot` | 数 member | `3` |
| 5 | `ZSCORE hot a` | 查 a 的分数 | `5.0` |
| 6 | `ZRANGE hot 0 -1` | 按 score 升序 | `[b, c, a]` |
| 7 | `ZREVRANGE hot 0 1 WITHSCORES` | 降序取前 2；同分 c 在 b 前 | `[(a, 5.0), (c, 1.0)]` |
| 8 | `ZRANGEBYSCORE hot 1 1` | 取 score ∈ [1,1] | `[b, c]` |

> 两个实测出来的坑：**同 member 再 ZADD 是更新 score 不是新增**（限流 member 不能只用时间戳，D4 已踩）；**降序时同分按 member 字典序降序**（`ZREVRANGE hot 0 1` 第 2 名是 c 不是 b）。

D4 限流三命令（同款实测，`now=100` 为例）：

```
ZADD rl:login:1.2.3.4 req1=now-61 req2=now-30 req3=now-10
ZREMRANGEBYSCORE rl:login:1.2.3.4 -inf (now-60) → 1    （清掉窗口外的 1 条旧记录）
ZCARD rl:login:1.2.3.4                          → 2    （窗口内还剩 2 条）
```

**③ 底层怎么存**——`skiplist`（排序 + 范围）+ `hashtable`（按 member 查 score）两件套：

```
跳表：在有序链表上再抽几层"快车道"（结构示意：b(1) c(1) a(5) d(9)）

 L3   head ──────────────────────────▶ a·5 ─▶ ∅
 L2   head ─────────▶ b·1 ───────────▶ a·5 ─▶ ∅
 L1   head ─▶ b·1 ─▶ c·1 ───────────▶ a·5 ─▶ d·9 ─▶ ∅
```

在它里面找"score ≤ 4 的最后一个节点"（4 不在表里，最终落到前驱 c）：

```
L3  head：下一个 a·5 > 4     → 不走，降一层
L2  head：下一个 b·1 ≤ 4     → 走到 b；再看 a·5 > 4 → 不走，降一层
L1  b   ：下一个 c·1 ≤ 4     → 走到 c；再看 a·5 > 4 → 没有更低层了，停
结果：c。只走了两条"快车道"边 + 两条底层边；纯链表要从头一个个数过来
```

- **为什么是跳表不是红黑树**：范围查询（`ZRANGEBYSCORE`）先定位起点再顺底层链扫，天然合适；改指针不用旋转，实现简单；层数随机、内存可调。平衡树做范围查询也能做，只是"定位起点 + 顺链扫"没这么直白。
- **哈希表管什么**：`hashtable` 里存 `member → score`，`ZSCORE hot a` 直接 O(1) 拿到 5.0，不用去跳表里找。
- 小的 zset 用 `listpack` 紧凑存（认脸）；大了才换成两件套。

**④ 反场景**：① 只需要去重、不需要排序 → set 更省内存（zset 每个 member 都存 score + 跳表索引）；② 只按时间取最新 N 个且不需要去重/范围分数 → list 就够。

**项目落点**：D4 教材/闭卷的 ZSET 限流三命令就是它；项目当前 `core/ratelimit.py` 是**内存 deque 版**（单进程），多实例迁移时对应 Redis ZSET 版（D4 认脸级）。本周 `core/cache.py` 未用 zset。

---

## §四 选型：拿到题怎么选（A）

```
① 要存的只是"一个值"（整页 JSON / 数字 / 锁）？ ── 是 → string
② 要存"对象的多个字段"、且经常只改其中一两个？ ── 是 → hash
③ 要不要"去重"？
    不要 → 要不要"按顺序 / 队列 / 取最近 N 个"？ ── 是 → list
    要   → 要不要"按分数排序 / 按分数范围取"？   ── 是 → zset
                                                └ 否 → set
```

**每选一个顺带说一句"反着选会怎样"**——面试官问"为什么不用 X"时就是得分点：
- 排行榜用 set → 没分数没法排；用 list → 能排但不能按分数范围取，且同分难处理；
- 去重用 list → 重复元素全在，`SISMEMBER` 的 O(1) 判断也没了；
- 对象字段用 string → 改一个字段要整读整写，并发下覆盖别人的修改；
- 队列用 zset → 能做（score=时间戳），但没"头尾 O(1)"简单，还多占跳表内存。

---

## §五 底层编码：小数据紧凑，大数据换结构（B · 面试会问，名字 + 原则）

**统一原则**：元素少、值小时，用**紧凑连续内存**（`listpack` / `intset`）存——没有指针、省内存，虽然单次操作是 O(n)，但 n 只有几十个，快得过哈希表。元素变多/变大超过**配置阈值**，自动换成**查询结构**（`hashtable` / `skiplist + hashtable` / `quicklist`）——占内存多了，但查得快。**阈值可配置、数字不背**（如 `hash-max-listpack-entries` 这类名字认脸即可），真实 Redis 用 `OBJECT ENCODING key` 能看当前编码。

| 结构 | 小数据编码 | 大数据编码 | 一句话 |
|---|---|---|---|
| string | `int`（整数）/ `embstr`（短串） | `raw`（长串） | 底层都是 SDS：O(1) 长度、二进制安全 |
| hash | `listpack` | `hashtable` | 小对象紧凑存，大了按哈希查 |
| list | `quicklist`（节点内是 `listpack`） | 仍 quicklist | 链表管头尾 O(1)，listpack 管节点内省内存 |
| set | `intset`（全整数）/ `listpack`（小集合） | `hashtable` | 整数集合尤其省内存 |
| zset | `listpack` | `skiplist` + `hashtable` | 跳表管排序/范围，哈希表管 ZSCORE O(1) |

> **诚实标注**：本机没有真实 Redis 进程（6379 连不上），`OBJECT ENCODING` 没实测；上表按 Redis 7.x 文档口径写，面试答"小的用 listpack/intset 紧凑编码，超阈值转 hashtable/skiplist"这条主线 + 名字即可，不要背阈值数字。

---

## §六 易错点表（A）

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 五种结构只背名字 | 被问"什么场景用"答成命令表 | 记"值形状 + 有序？ + 可重复？" |
| 2 | set 和 zset 混 | 说"set 能排序" | zset 才有 score 排序；set 无序 |
| 3 | ZADD 同一 member 两次以为新增两条 | 限流里 member 用时间戳 → 同毫秒被去重（实测 ZCARD 不变） | 同 member 是更新 score；member 加请求 ID/随机串 |
| 4 | 排行榜同分顺序说不清 | 只说"按分数排" | score 相同按 member **字典序升序**（实测 `[b, c]`）；**降序 ZREVRANGE 时同分按字典序降序**（实测前 2 是 a、c，不是 a、b）；要自定义次序把序号拼进 member |
| 5 | 拿 list 当 MQ | 说"Redis 能做消息队列，list 就行" | 无 ack/无消费组，pop 即丢；要可靠用 Stream 或 W11 的 MQ |
| 6 | 以为 hash 能给单个 field 设 TTL | "会话里某个字段 5 分钟过期" | TTL 是整把 key 的；单字段过期拆 key 或换 zset（HEXPIRE 7.4+ 认脸） |
| 7 | string 存 JSON 改一个字段 | 整读整写、并发易覆盖 | 频繁改单字段 → hash |
| 8 | 用 set 做"最近 N 个" | 取出来顺序随机 | 无序；顺序用 list / zset |
| 9 | 用 list 做去重 | 重复元素全在 | 去重用 set / zset |
| 10 | 说 zset 底层是"红黑树 / 二叉树 / B+ 树" | 一追就露 | **skiplist（跳表）+ hashtable** |
| 11 | 以为编码固定不变 | "hash 底层就是哈希表" | 小数据 listpack，超阈值自动转 hashtable；`OBJECT ENCODING` 可看 |
| 12 | 把 string 底层说成"char 数组" | 说不出二进制安全和 O(1) 长度从哪来 | **SDS**：头部记 len/alloc，O(1) 长度、二进制安全、防溢出 |

---

## §七 命令速查（B · redis-cli 写法；本机实测用 fakeredis，脚本 `scratch/_redis5_probe.py`）

```text
# string
SET key value [EX 秒] [NX]     GET key          DEL key
INCR key                       TTL key / EXPIRE key 秒

# hash
HSET key field value [field value ...]     HGET key field
HGETALL key                                HINCRBY key field n
HDEL key field

# list
LPUSH key v [v ...]     RPUSH key v [v ...]     LPOP key / RPOP key
LRANGE key start stop   LLEN key                LTRIM key start stop
BLPOP key timeout       LINDEX key index

# set
SADD key m [m ...]      SREM key m [m ...]      SISMEMBER key m
SCARD key               SMEMBERS key
SINTER key [key ...]    SUNION key [key ...]    SPOP key

# zset
ZADD key score member [score member ...]        ZSCORE key member
ZRANGE key start stop [WITHSCORES]              ZREVRANGE key start stop
ZRANGEBYSCORE key min max [LIMIT offset count]  ZCARD key
ZREMRANGEBYSCORE key min max                    ZINCRBY key increment member
```

> 本机没有 redis-cli / 真实 Redis 服务；本文所有命令语义都用 `kb-service/.venv` 里的 fakeredis 跑过（`./.venv/Scripts/python.exe -u ../scratch/_redis5_probe.py`）。PowerShell 里跑 redis-cli 语法同上，不需要引号改写（key/member 无空格时）。

---

## §八 面试问法（30 秒版 + 追问链分档）（A）

**真题**："Redis 有哪些数据类型？各自什么场景？"

> **30 秒版**："五种。string 存单个值——整页 JSON 缓存、计数器 INCR、分布式锁 SET NX EX；hash 存对象字段、局部读写，比如用户资料；list 有序可重复，做最新 N 个或简单队列；set 无序不重复，做去重、标签、交集；zset 是 member 带 score 按分数有序，做排行榜、延迟队列和滑动窗口限流。我项目里知识库列表缓存用 string 存整页 JSON，登录限流用 zset 的时间戳窗口，三命令是 ZREMRANGEBYSCORE 清旧、ZCARD 计数、ZADD 写入。"

**追问链**：

**【必答】① zset 底层用什么？为什么是跳表不是红黑树？**
> 大 zset 是 **skiplist + hashtable**：跳表管有序和范围查询（有序链表 + 多级索引，期望 O(log n)），哈希表管 member→score 的 O(1) 查询。选跳表：范围查询先定位起点再顺链扫，天然合适；实现比平衡树简单（改指针，不用旋转）；内存也可以调（层数随机）。小 zset 用 listpack 紧凑存。

**【必答】② 五种结构的底层编码是怎样的？**
> 统一原则：小的用紧凑编码（string 是 SDS 的 int/embstr，hash/set/zset 小集合用 listpack，全整数 set 用 intset，list 用 quicklist 节点里的 listpack），超阈值换 hashtable，zset 换 skiplist + hashtable。阈值在配置里可调，由 Redis 自动切。

**【必答】③ 用 list 当消息队列有什么问题？**
> 没有 ack：LPOP 出队后消费者崩了消息就丢；不能多个消费组各自消费；没有"消费失败重试"。所以只适合内部简单任务；要可靠用 Stream（有消费组/ack）或专业 MQ（W11）。

**【必答】④ zset 的 member 唯一对你写的限流有什么实际影响？**
> 同一 member 再 ZADD 是更新 score 不是新增——D4 实测过：member 只用时间戳，同一毫秒两个请求会撞 member 被去重，计数少算、限流偏松。所以 member 要带请求 ID 或随机串。

**【必答】⑤ 排行榜分数相同怎么排？**
> 升序（`ZRANGE`）按 member 的字典序升序（实测同分 `b`、`c` 输出 `[b, c]`）；**降序（`ZREVRANGE`）时反过来**，同分按 member 字典序降序（实测 `ZREVRANGE hot 0 1` 返回 a、c，b 排第 3）。要指定次序就把优先级拼进 member（如 `0001:user_id`），或分数放大后加一个序号位。

**【认脸】🔗 五结构之外还有哪些类型？**
> Bitmap（位图，签到/活跃统计，底层是 string 的位操作）、HyperLogLog（基数统计 UV，省内存有误差）、GEO（附近的人，底层是 zset）、Stream（消息队列，消费组 + ack）。认得、知道一句用途即可。

---

## §九 闭卷自测（题目前置 + 折叠答案）（A）

**题目清单**（先只看题面答，写不出画 `?`，答完再展开）：

1. 五种结构各是什么？分别"有序吗？可重复吗？"
2. string 的底层叫什么？三种编码是什么？为什么取长度是 O(1)？
3. hash 适合什么场景？为什么不能给单个 field 设 TTL？
4. list 当消息队列的三个问题是什么？
5. set 的"去重"和"交集"各用哪个命令？返回新增几个的是哪个命令？
6. zset 底层为什么用跳表？两件套里 hashtable 负责什么？
7. `ZADD hot 1 a` 之后再 `ZADD hot 5 a`，ZCARD 是几？为什么？
8. 同分的 zset member 怎么排序？要自定义次序怎么办？
9. 写 zset 滑动窗口限流的三条命令；member 为什么不能用纯时间戳？
10. 选型：整页缓存 / 单字段更新 / 最近 10 个 / 标签交集 / 排行榜，各用什么结构？

<details>

1. string：单值，无所谓有序重复；hash：field→value，field 不重复、无序；list：按插入位置有序、可重复；set：无序、不重复；zset：按 score 有序、member 不重复。
2. **SDS（简单动态字符串）**；编码 `int` / `embstr` / `raw`。头部记录了 `len`，所以取长度 O(1)，不用像 C 字符串那样扫到 `\0`；也二进制安全。
3. 对象字段的局部读写（改一个字段只 HSET 一下，不用整对象读写）。TTL 只能设在整把 key 上，hash 没有字段级过期（7.4 的 HEXPIRE 属于认脸）；要单字段过期就拆 key 或换 zset 用 score 记到期时间。
4. ① pop 即丢——消费者拿到后崩溃消息就没了，没有 ack；② 不能多消费组各自消费；③ 不支持失败重试/回溯。要可靠用 Stream 或 MQ。
5. 去重：`SADD`（返回新增个数，重复的返回 0）；交集：`SINTER`。
6. 跳表 = 有序链表 + 多级索引，查找/插入/删除期望 O(log n)；范围查询定位起点后顺链扫，天然友好；实现比平衡树简单（改指针不用旋转）。hashtable 负责 member→score 的 O(1) 查询（`ZSCORE`）。
7. **3**？不对——是 **1**。同 member 再次 ZADD 是**更新 score**（实测返回 0，不新增），所以集合里始终只有 a 这一条；score 变成 5。
8. score 相同按 member **字典序升序**（实测 `[b, c]`）；降序 `ZREVRANGE` 时同分按字典序降序（实测 a、c、b）；自定义次序把序号拼进 member 或分数放大加序号位。
9. `ZADD key now member` → `ZREMRANGEBYSCORE key -inf (now-60)` → `ZCARD key`。member 用纯时间戳会撞（同毫秒去重，D4 实测），要带请求 ID/随机串。
10. 整页缓存 → string；单字段更新 → hash；最近 10 个 → list（LPUSH+LTRIM）；标签交集 → set（SINTER）；排行榜 → zset（score）。

</details>

---

## §十 今日纸笔靶（A）

1. **画**：一张五结构对照表（结构 / 值形状 / 有序？/ 可重复？/ 场景各一），合上书画，页脚写一行改动清单（3–5 词，如 `改：补 zset 同分按 member`）。
2. **写三句**（限定词落笔）：① 结构选型是回答"打算怎么读" ② zset = 跳表管排序范围 + 哈希表管 ZSCORE ③ 小数据 listpack/intset，超阈值转 hashtable/skiplist。
3. **手写**：zset 滑动窗口限流三命令（`ZADD` / `ZREMRANGEBYSCORE -inf (now-window)` / `ZCARD`）+ `ZADD hot 1 a` 两次的返回值和 ZCARD。

---

## 附：本篇与周计划的对应

- 周计划原话："Redis 五大数据结构 ✅ D1 讲 string/hash/list/set/zset 场景对照（L 级结构表）"——**12-17 修订：升 A，本篇补全命令/底层/场景/反场景/追问**，D1 §七 那张 L 级表保留作入口。
- 与 D5 实测的关系：D5 的"缓存第一指标=回源次数"是 string 缓存的读数结论；D4 的 ZSET 三命令是 zset 的落点——五种结构补齐后，W10 的"缓存 + 限流"两大战线背后的数据结构就闭环了。
- 下一步：D6 闭卷 + 项目落点核销（W10 行）+ W10 周总结 + tag `w10-done`。
