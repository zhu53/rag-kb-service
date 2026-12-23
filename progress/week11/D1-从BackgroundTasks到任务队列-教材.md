# D1 教材 · 从 BackgroundTasks 到任务队列：为什么"慢活"必须交给别人干

> 位置：W11-D1（2026-12-22）。本周主线第一讲：消息队列为什么存在 + Celery 最小可跑 + 选型。
> 本篇所有读数来自 2026-12-21 在本项目 venv 实跑（Python 3.11.17 / celery 5.7.0 / kombu 5.7.0 / redis 8.2.0 / fakeredis 2.41.0 / lupa 2.9），不是推理。复现命令：`& .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\w11_demo.py`。
> 本机无 redis-server / Docker：demo 用 **fakeredis 起真 TCP 端口 6399 当 broker**，真 celery worker 子进程消费。生产环境把 broker URL 指向真 Redis 即可，代码一行不改。

## 本篇分级总表

| 节 | 主题 | 级别 |
|---|---|---|
| §零 | 主线时间轴（队列接在哪） | A |
| §一 | 场景：20000 字文档与 BackgroundTasks 的三个真相 | A |
| §二 | 最小可跑：一条 Celery 任务的一生（15 分钟） | A |
| §三 | 逐层拆：消息 / 队列 / 结果 / ACK / 三种"后台"对比 | A |
| §四 | 选型：Celery+Redis vs RabbitMQ vs Kafka | A |
| §五 | 机制：solo、建连、eager、fakeredis 的 pub/sub 限制 | A |
| §六 | 落点：这周要把哪几行换掉（现状 + 目标形状） | A |
| §七 | 反场景：什么时候不该上队列 | A |
| §八 | 易错点表 | A |
| §九 | 命令速查（PowerShell） | B |
| §十 | 面试问法（30 秒版 + 追问链三层） | A |
| §十一 | 动手任务（本日交付物 + 验收标准） | A |
| §十一·五 | 业务链条三问 | A |
| §十二 | 闭卷自测（题目清单前置 + 折叠答案） | A |

---

## §零 主线时间轴（A）

```
W7  你学会了"数据落库，事务边界在 service"
W8  你学会了"每个请求验人（鉴权链）"
W9  你学会了"阻塞不堵事件循环：p99 11000 → 360ms"
W10 你学会了"请求别查库：缓存，回源 18856 → 10"
W11-D1  你要学会"慢活别在请求里做"——任务队列
────────────────────────────────────────────────────────
分界线：W10 之前全在优化"同一个请求里，这步怎么做更快 / 更少"；
从今天起，问题是"这步到底要不要现在做"。
```

**在线上哪个位置**：今天写的东西贴在 `POST /api/v1/kbs/{kb_id}/documents`（`api/v1/documents.py:22-32`）这条写链路的**最后一步**——`create_doc` 把文档写进库、返回 201 之前，原来调用 `background_tasks.add_task(run_index, …)`；现在改成"往队列里扔一条任务"。真正干活的 `run_index` 搬到另一个进程（worker）里跑。

---

## §一 场景：一篇 20000 字的文档，和 BackgroundTasks 的三个真相（A）

现在 `POST /documents` 做了什么：

```python
# api/v1/documents.py:22-32
async def create_doc(kb_id, body, background_tasks, user, session):
    doc = DocService(DocRepository(session), session=session).create(kb_id, user["id"], body)
    background_tasks.add_task(run_index, doc.id, body.content)   # ← 第 26 行
    return doc
```

- `DocContent` 上限 20000 字（`schemas/doc.py:13`）
- 切块参数 `chunk_size=400, overlap=50`（`services/doc_service.py:86`）→ 20000 字 = **57 块**（实测）
- W12 接上 embedding 后，57 块每块一次向量调用（按 100ms 算 ≈ 6s；真实 API 一次批量也要 1–3s）——**那时 `_parse_sync` 就在请求里同步跑**（`doc_service.py:51`，`W11 TODO` 就写在这里）
- 现在做 demo 的 `run_index` 是 `time.sleep(0.3)`（`services/indexing.py:19`）——**先把"慢"演出来**

**三个逃不掉的问题**：

| 问题 | 现在（BackgroundTasks）会发生什么 | 你需要什么 |
|---|---|---|
| 1. 进程重启 / 滚动发布 | 任务在内存里，随进程一起没；文档停在 `pending` 或半截 | 任务要**落盘**（进 broker），另一个进程接着干 |
| 2. 失败了怎么办 | `run_index` 里 `except Exception: logger.exception`（`indexing.py:21-22`）——记一行日志，**不重试、没人知道** | 自动重试 + 超限可查（死信） |
| 3. 用户想看进度 | 没有任何字段推进；文档 `status` 一直是 `pending`→`ready` 一步到头 | 状态机 `pending → processing → ready/failed` + 轮询 |

**BackgroundTasks 到底是什么**（W6 学的）：它是"**响应返回之后，在同一个进程里接着跑**"——不是另一个进程，不是另一台机器，没有持久化，没有重试。它的设计用途是"响应已发出、顺手记个日志"这种**丢了也无所谓**的事。

> 一句话：**异步 ≠ 队列**。`BackgroundTasks` 只是"延后执行"，不是"交给别人执行"。

---

## §二 最小可跑：一条 Celery 任务的一生（A，15 分钟亲手跑）

### 跑之前先猜三个数

1. `add.delay(20, 22)` 返回时，`add` 执行了吗？
2. 没有 worker 时，消息在 Redis 里是什么？
3. worker 跑完，结果存在哪、保留多久？

### 跑

```powershell
cd F:\WorkBuddy\2026-10-20-08-44-29\python-backend-roadmap
& .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\w11_demo.py
```

### 实测输出（2026-12-21，逐行解读）

```
A. task id = cfd8c14a-d36f-40d5-8bbe-c9a854de8fc0
   消息 5 个键：['body', 'content-encoding', 'content-type', 'headers', 'properties']
   headers 里的关键字段：task=w11demo.add id=cfd8c14a-d36f-40d5-8bbe-c9a854de8fc0
   body 解码 = [[20, 22], {}]  （args、kwargs；base64 是因为消息体可以是二进制）
   投递耗时：第一条 129.5 ms（含建连），第二条 0.9 ms（复用连接）
   LLEN demo_q = 2（worker 还没起，消息就在这个 list 里等）

B. worker 消费后：
   celery-task-meta-cfd8c14a-... = {"status": "SUCCESS", "result": 42, "traceback": null, "children": [], "date_done": "2026-12-21T06:18:50.579734+00:00", "task_id": "cfd8c14a-..."}
   它的 TTL = 86399 秒（result backend 默认保留 24h）
   LLEN demo_q = 0（队列被清空 = 消费了）
   worker 日志: received
   worker 日志: succeeded in 0.016s: 42
   worker 日志: received
   worker 日志: succeeded in 0.015s: 2

C. eager 模式 delay 直接同步执行 -> result=3 state=SUCCESS
```

**逐行读**：

| 输出行 | 它说明了什么 |
|---|---|
| `A. task id = …` | `delay()` 返回的是一个 `AsyncResult` 句柄（只带 id），**不是结果**——此刻 `add` 根本没跑 |
| `消息 5 个键` | 一条 Celery 消息就是个 JSON：`headers`（元信息）/ `properties` / `body`（base64 的参数） |
| `headers: task=w11demo.add id=…` | **worker 靠 `task` 名字找到函数**，靠 `id` 回写结果；所以任务函数改名/换模块位置，消费端会找不到 |
| `body 解码 = [[20, 22], {}]` | 两个位置参数 + 一个空 kwargs 字典；base64 是因为消息体允许二进制（pickle 等） |
| `首条 129.5 ms → 第二条 0.9 ms` | 第一次要建 TCP 连接 + 声明队列；**别拿第一次 delay 的耗时当"投递延迟"** |
| `LLEN demo_q = 2` | **没有 worker 也投递成功**——消息就躺在 Redis 的一个 list 里等人来取 |
| `celery-task-meta-<id>` | 结果后端（result backend）的键；`{"status": "SUCCESS", "result": 42}` |
| `TTL = 86399` | 结果默认只保留 24h（86400s），**过了就查不到**——所以"进度"应该查业务表，不是长期靠 result backend |
| `LLEN = 0` | worker 取走并执行完，队列清空 |
| `received / succeeded` | worker 的日志：收到了、执行成功、耗时 0.016s |
| `eager: result=3` | 测试模式：`task_always_eager=True` 时 `delay` 就是**同步函数调用**，不碰 broker |

> 注：你机器上的时间、id、耗时会和上面略有出入（浮点秒数、建连耗时），量级和结构对得上就对了。

---

## §二·五 补：裸机版——先接受"队列就是一个 list"，再看 Celery（A）

如果上面这一坨 Celery 让你觉得抽象，先跑 `probes/mq_bare.py`（**不用 Celery，全篇 100 行**）：

```powershell
& .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\mq_bare.py
```

它只做三件事，把 MQ 的术语一个个变成你能看到的 `LRANGE` 输出：

| 段 | 它干了什么 | 对应 §三 的哪个术语 |
|---|---|---|
| A | `LPUSH mq:jobs job-1` → `LRANGE` 看到它 → 自己 `LPOP` 取走 | broker = Redis、队列 = **一个 list**、消费者 = "从 list 拿一条" |
| B | 起一个子进程 `while True: brpop(Q)`，投 3 条，看它一条条吃掉 | worker = **一个 while 循环**；`delay()` 只是 `lpush` |
| C | 任务搬进 `mq:processing` 再干，干到一半 `kill` worker：任务还在 processing 里；重启后搬回队列 → **同一条任务执行了 2 遍** | ACK = "干完才从 processing 删"；至少一次；**所以任务必须幂等** |

实测输出（2026-12-22，节选）：

```
A. LPUSH mq:jobs job-1 -> LRANGE ['job-1'] -> 我自己 LPOP 取走 -> LLEN = 0
B. [worker] 开始 job-A（第 1 次） ... 完成 job-C   3 条处理完：LLEN = 0，用时 3.9s
C. 已 kill worker（干到一半）
   队列 LRANGE mq:jobs -> []      处理中 LRANGE mq:processing -> ['job-K']
   runs:job-K = 1
   [worker] 恢复：job-K 从 processing 搬回队列
   [worker] 开始 job-K（第 2 次执行） ... 完成 job-K
   重启后 runs:job-K = 2（同一条任务干了 2 遍）
```

> 注：B 段打印"一次投了 3 条，LLEN = 2"是因为 worker 已经在跑，**先叼走了 job-A**——这正是"消费者并发在取"的直观样子。

**看完这张表再回头看 Celery**：它没有发明新东西，只是在"list + while 循环"外面包了四层——① 消息格式（headers/body/base64）② 路由（哪个队列、哪个任务名）③ ACK/重投/重试 ④ 结果后端（`celery-task-meta-<id>`）。所以 §三 的每个术语都能在这 100 行里找到对应物。

---

## §三 逐层拆：从"消息"到"结果"（A）

### 3.1 五个角色（术语首现先解释）

| 术语 | 是什么 | 在这个 demo 里是谁 |
|---|---|---|
| **生产者（producer）** | 往队列里放消息的人 | `add.delay(20, 22)` 那一行（将来是 `create_doc`） |
| **broker** | 存队列的中间人（消息队列的"邮局"） | Redis（本地是 fakeredis 的 6399 端口） |
| **队列（queue）** | broker 里的一个 list，FIFO 排队 | **`demo_q`**（实测 `LLEN demo_q` 2→0） |
| **消费者（consumer）/ worker** | 一直在等、取到就干活的进程 | `celery -A … worker` 子进程 |
| **结果后端（result backend）** | 任务状态与返回值存哪 | 也是 Redis：`celery-task-meta-<task_id>` |

### 3.2 一条消息的一生（时间轴）

```
1. add.delay(20, 22)
     └─ Celery 打包消息 {headers: {task, id}, body: base64([[20,22],{}])}
     └─ 推入 Redis list `demo_q`          ← 实测 LLEN = 2
2. worker（已在跑）
     └─ 从 `demo_q` 取出这条消息           ← 实测 LLEN 2→0
     └─ 按 headers.task 找到函数 → 执行 add(20, 22) → 42
     └─ 写 celery-task-meta-<id> = {"status":"SUCCESS","result":42}（TTL 86400）
     └─ ACK：告诉 broker"这条我处理完了"
3. 生产者/前端 查询
     └─ 轮询 meta key（或更好：轮询业务表 status）
```

### 3.3 三个"不保证"（记住这三句，后面几天都在补它们）

1. **投递成功 ≠ 执行成功**：`delay()` 返回只代表消息进了队列，worker 可能还没起（`LLEN=2` 就是证据）。
2. **执行 ≠ 只执行一次**：网络抖动、worker 崩溃、超时重投，都可能让同一个任务**跑两次**——这就是"至少一次（at-least-once）"语义。**所以任务必须幂等**（D3）。
3. **结果会过期**：`celery-task-meta-<id>` 只活 24h（实测 TTL 86400）。长期进度要放自己的表（`documents.status`）。

### 3.4 ACK：默认"取到就确认"，想"干完再确认"要显式改

Celery 默认在**收到任务后立刻 ACK**（任务从队列消失）；此时 worker 崩了，任务就丢了。改成 `acks_late=True`（干完才 ACK）→ 任务不丢，但可能被重新投递（至少一次）。这就是"**可靠 vs 重复**"的取舍——D4 细讲。

### 3.5 三种"后台"对比（面试常问的一句话）

| | `threading.Thread` | FastAPI `BackgroundTasks` | Celery worker |
|---|---|---|---|
| 在哪跑 | 同一进程里的线程 | **同一进程**，响应后跑 | **另一个进程**（可另一台机器） |
| 任务丢了没 | 进程退就丢 | 进程退就丢 | 消息在 broker，重启不丢 |
| 重试 / 查进度 | 自己写 | 没有 | 有（重试、超限处理、meta） |
| 横向扩 | 线程数有限 | 不能 | 多起 worker 即可 |
| 适用 | 轻量 IO | 响应后顺手干、**丢了无所谓** | 真实业务任务（解析、embedding、发信） |

---

## §四 选型：Celery+Redis vs RabbitMQ vs Kafka（A）

### 一句话定位

- **Celery + Redis**：Python 任务队列的事实标准；Redis 当 broker 够用、部署最省；缺点：任务路由/延迟队列等高级特性不如 RabbitMQ，运维语义（ACK 可靠性）取决于 Redis 持久化配置。
- **RabbitMQ**：专业的消息中间件（AMQP 协议）；routing key / exchange 灵活，ACK、死信队列、延迟队列是原生能力；运维重一些。
- **Kafka**：分布式**日志流**，不是"任务队列"；超高吞吐、分区有序、可回放、多消费组；运维最重。

### 对照表（面试照着说）

| 维度 | Celery + Redis | RabbitMQ | Kafka |
|---|---|---|---|
| 定位 | 任务队列（Python 框架） | 通用消息中间件 | 事件流 / 日志型 MQ |
| 投递模型 | 队列（list）；一个任务一个 worker | exchange → queue 路由 | topic → partition；**可回放** |
| ACK / 重试 | `acks_late` + `autoretry`（框架层） | 原生 ACK / nack / dead-letter | 消费位点 offset 提交 |
| 延迟队列 | 可以（ETA/countdown，靠框架） | 原生（TTL + DLX） | 一般（靠时间戳/外部调度） |
| 吞吐 | 中（够用） | 中高 | 极高（百万级/秒） |
| 运维成本 | 最低（一个 Redis） | 中 | 高（ZK/KRaft、分区规划） |
| 本项目 | ✅ 选它（已有 Redis 依赖、任务量小） | 过度 | 过度 |

**认脸（L 级，一句话即可）**：`arq` / `RQ` / `Dramatiq` 是更轻的 Python 任务队列（依赖少、但生态/功能不如 Celery）；`Celery beat` 是定时任务，`Canvas`（chain/group/chord）是任务编排，`Flower` 是监控面板。

---

## §五 机制：几个必须实测过才敢说的细节（A）

1. **Windows 上 worker 必须 `--pool=solo`**：Celery 默认的 `prefork` 多进程池是 Unix 的 fork 模型，Windows 不支持；`--pool=solo` 是单进程单线程（教学/开发够用）。生产 Linux 上默认 prefork：`concurrency` = CPU 数。
2. **投递耗时**：第一条 **119–130ms** 是建 TCP 连接 + 声明队列；之后 **0.8–1.0ms**（复用连接）。别把第一条当性能数据。
3. **worker 冷启动**：从启动命令到日志出现 `ready.` 约 **2.9s**（实测）。
4. **eager 模式**：`app.conf.task_always_eager = True` → `delay()` 变同步调用，不碰 broker——**单元测试用这个或替身，不要依赖真 broker**（demo 的 C 段）。
5. **`res.get()` 在本地 fakeredis 上不可靠**：实测 fakeredis 的 TCP 端口跨连接 **pub/sub 不送达**（`publish` 返回 1，订阅者收不到）→ 当结果还没写入时，`AsyncResult.get()` 靠 pub/sub 等通知会**超时**；结果已写入时它能直接读到。**生产真 Redis 上正常。** 所以本地/测试里查结果请**轮询 meta key 或业务表**，不要 `res.get()` 干等。
6. **消息里带什么**：demo 的 `body` 是 `[[20, 22], {}]`。如果换成 `run_index(doc_id, content)`，一条消息要背 20000 字正文。**更好的做法是只传 `doc_id`，worker 自己回库读内容**（重试时也不会拿到过期/被改过的旧正文）——D5 会把这个决定落下来。

---

## §六 落点：这周要把哪几行换掉（A）

### 现状（2026-12-21）

| 文件:行 | 现在 | 以后 |
|---|---|---|
| `api/v1/documents.py:26` | `background_tasks.add_task(run_index, doc.id, body.content)` | 换成一件事：**投递任务** |
| `services/indexing.py:15-22` | `run_index(doc_id, content)`：`time.sleep(0.3)`，异常只记日志 | 包成 Celery task（任务体，D2 起加状态推进） |
| `services/doc_service.py:50-51` | `W11 TODO：submit_parse_task.delay(doc_id)` + `_parse_sync(row)` 同步切块 | D5 把 `_parse_sync` 搬进任务 |
| `schemas/doc.py:16-20` | `DocStatus`：pending/processing/ready/failed | D2 状态机推进用 |
| `repositories/doc_repo.py:56-59` | `update_status(doc_id, status, chunk_count)` | 任务里更新状态 |

### 目标形状（D1 只描述，怎么写你自己来）

```
api/v1/documents.py  ──依赖──▶  投递端口 (Protocol)  ──实现──▶  Celery 适配器 ──▶ broker
   (路由层)                      get_task_queue()                 .delay()
                                                                     │
tests/conftest.py  ──override──▶  同步替身（直接调 run_index）        ▼
   （门禁不碰 broker）                                         worker ──▶ run_index
```

- 这是 W10 `CachePort` / `get_cache` 的同一套思路：**业务层只依赖"投递"这个动作，不关心后面是 Celery 还是替身**。
- 关键约束：**路由层不要直接 `import celery`**；测试里 `get_task_queue` override 成同步替身（`conftest.py` 已有 `get_cache`、`get_rate_limiter` 的先例），这样门禁不依赖 6399 端口上的任何服务。

---

## §七 反场景：什么时候不该上队列（A）

1. **要立刻拿到结果才能继续**（如"校验后返回"）——队列帮不了，仍要同步做。
2. **任务丢了无所谓、量极小**（记日志、埋点）——`BackgroundTasks` 就够，别为一行日志养一个 worker。
3. **强一致**：`POST` 返回成功 = 任务**一定**最终执行。队列只保证"消息入队"，不保证马上执行、不保证只执行一次——要在业务层用状态/幂等兜（D2/D3）。
4. **延迟要求 < 100ms 的实时任务**：队列有 worker 取消息的等待与调度开销；实测 worker 空转时任务几乎立刻执行（succeeded 0.016s），但 worker 没起时消息就一直躺着。
5. **团队没人管中间件**：多一个 Redis/RabbitMQ/Kafka 就多一个故障点和监控项；量级小先用轻的。

---

## §八 易错点表（A）

| # | 容易这么说 / 做 | 真相 |
|---|---|---|
| 1 | "`delay()` 完就完成了" | 只代表**入队**；实测 `LLEN=2` 时还没人干活 |
| 2 | "第一次 delay 要 130ms，队列太慢" | 首条含建连；复用连接 0.9ms |
| 3 | "Windows 上直接 `celery worker` 就行" | 必须 `--pool=solo`（没有 fork） |
| 4 | "测试里也直接 `.delay()`" | 测试会连 `settings.redis_url`（本机 6379 没人）→ 红；用 `task_always_eager` 或替身 |
| 5 | "任务函数随便改名" | worker 按 **`headers.task` 名**找任务；改名 = 消费端找不到 |
| 6 | "结果一直在 `celery-task-meta-<id>` 里" | TTL 86400s，过 24h 就没；进度要落业务表 |
| 7 | "队列是至少一次的，重试不会丢" | **至少一次 = 可能重复**；幂等键是必须的（D3） |
| 8 | "`res.get()` 拿结果最省事" | 本地 fakeredis pub/sub 不送达会超时；生产正常，但**轮询业务表**更适合"前端看进度" |
| 9 | "消息里塞整篇正文没关系" | 正文 20000 字进消息：队列变大、重试拿到旧数据；只传 `doc_id` 更稳 |
| 10 | "BackgroundTasks 就是异步队列" | 它仍在同一进程、随进程死、无重试无进度（§三.5 表） |

---

## §九 命令速查（B，Windows PowerShell）

```powershell
# 0) 最小可跑 demo（自带 6399 broker + 真 worker 子进程）
cd F:\WorkBuddy\2026-10-20-08-44-29\python-backend-roadmap
& .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\w11_demo.py

# 1) 本地 broker（D1 动手起 worker 时用；保持这个终端别关）
cd F:\WorkBuddy\2026-10-20-08-44-29\python-backend-roadmap\kb-service
& .\.venv\Scripts\python.exe scripts\dev_broker.py

# 2) 起 worker（模块名按你写的来；Windows 必须 --pool=solo；broker 连本地 6399）
& .\.venv\Scripts\celery.exe -A kb_service.celery_app worker --pool=solo -l INFO --broker=redis://127.0.0.1:6399/0

# 3) 看一眼 6399 里都有什么 key（另开一个终端）
& .\.venv\Scripts\python.exe -c "import redis; r=redis.Redis(port=6399, decode_responses=True); print(sorted(r.keys('*'))); print('LLEN:', r.llen('你的队列名'))"

# 4) 门禁（在 kb-service 目录）
& .\.venv\Scripts\python.exe scripts\check.py
```

---

## §十 面试问法（30 秒版 + 追问链三层）（A）

**30 秒版（为什么要消息队列 / 异步任务）**
> "有些任务耗时且不该堵住请求：文档解析、embedding、发邮件。把任务扔进 broker，接口只负责接单并返回，worker 在另一个进程里消费。好处是响应快、进程重启任务还在、能重试、能扩 worker。代价是任务变成'至少一次'语义，必须做幂等。"

**30 秒版（选型：为什么 Celery+Redis）**
> "任务量不大、项目已有 Redis，Celery 生态成熟，broker 选 Redis 运维最省。要复杂路由/延迟队列/严格 ACK 可靠性选 RabbitMQ；要超高吞吐、可回放事件流选 Kafka。"

**追问链**

- **追问一层（机制）【必答】**
  ① `delay()` 返回时任务是执行了还是入队了？→ 入队（`LLEN` 能看到）。
  ② 消息里有什么？worker 凭什么知道执行哪个函数？→ headers 里的 `task` 名 + `id`，body 是参数。
  ③ 结果存哪、保留多久？→ result backend（`celery-task-meta-<id>`），默认 24h。
  ④ 默认 ACK 时机？→ 收到就 ACK（at-most-once）；`acks_late=True` 干完才 ACK（at-least-once，可能重复）。
- **追问二层（边界 / 故障）【必答】**
  ⑤ worker 崩了任务会丢吗？→ 默认可能丢（已 ACK）；`acks_late` 会重投，代价是至少一次。
  ⑥ 重复投递怎么防？→ 幂等键（Redis `SET NX EX` 按 task 参数，或业务唯一约束）+ 任务内先查状态。
  ⑦ 重试几次还失败怎么办？→ 超 `max_retries` 进死信/标 failed 留原因，可告警可人工重放。
  ⑧ 进度怎么给前端？→ 任务推进业务表 `status`/`chunk_count`，前端轮询 `GET /documents/{id}`；别长期靠 result backend。
- **追问三层（场景落地）【必答】**
  ⑨ 为什么不用 FastAPI `BackgroundTasks`？→ 同进程、随进程死、无重试无状态——只适合丢了无所谓的活。
  ⑩ 什么时候不选 Kafka？→ 没到百万级吞吐、不需要回放/多消费组时，运维成本远大于收益。
  ⑪ 你的项目里怎么验的？→ `w11_demo.py` 实测：投递 0.9ms、`LLEN 2→0`、meta TTL 86400；[D5 数据待填：POST 时延前后对比]。
- **【认脸】** beat（定时任务）、Canvas（chain/group/chord）、Flower（监控）、RabbitMQ 的 exchange/DLX、Kafka 的 partition/offset —— 认得名字、能接一句即可，不进闭卷。

---

## §十一 动手任务（A）

> 只给交付物清单 + 验收标准，**不给怎么写**。提示阶梯在下面折叠，一层一条，**卡 10 分钟再看下一层**。

### 交付物

1. **跑通 demo 并记下 3 个读数**：投递首条/次条耗时、meta 的 TTL、队列 `LLEN` 消费前后。
2. **新增 Celery app 模块 + 任务**：把 `services/indexing.py` 的 `run_index` 包成一个 Celery task（例如 `kb.index_document`）。
3. **换成投递端口**：`api/v1/documents.py:26` 的 `background_tasks.add_task(...)` / `BackgroundTasks` 参数下线，改走"投递端口"（默认 Celery 适配器；测试用同步替身，`tests/conftest.py` 里 override，门禁**不碰** broker）。
4. **端到端手工一次 + 日志摘录**（可写进 `D1-实测记录.md`）：起 `scripts/dev_broker.py` → 起 worker → 用 `TestClient`/uvicorn 触发一次 `POST /documents` → worker 日志出现 `received` / `succeeded`。

### 验收标准（判什么，不给怎么写）

- `grep -n "BackgroundTasks\|background_tasks" kb-service/src` 为空（路由层不再有它）
- `grep -rn "\.delay(" kb-service/src` 能指到**投递适配器**那一处（不是路由层直接 `import celery`）
- 任务注册能 grep 到：`grep -rn "@.*task" kb-service/src`
- 门禁 `check.py` 全绿（预期 **150 passed / 4 skipped / 96.31%** 不降）；**关掉 dev_broker 也全绿**（证明测试不依赖 broker）
- 端到端一次：POST 返回后 `GET /documents/{id}` 的 `status` 仍是 `pending`（任务还没跑完）；worker 日志出现 `run_index` 的开始/完成；不抛异常
- 记下你选的"消息里带什么"（`doc_id` vs `doc_id+content`）以及一句理由

<details>
<summary>提示阶梯（卡 10 分钟再看下一层）</summary>

**L1**：Celery 的入口就是一个 `app = Celery("名字", broker=..., backend=...)` + `@app.task(name="…")` 装饰的函数；`broker`/`backend` 从 `get_settings().redis_url` 读（测试/本地指向 6399 时用环境变量或 `.env` 覆盖）。
**L2**：投递端口照 W10 `CachePort` 抄形态：`Protocol` 里一个方法（参数 = 你想传的东西）；适配器里只做 `任务名.delay(...)`；`api/deps.py` 加一个 `get_task_queue`；`conftest.py` 的 `db` fixture 里加 `app.dependency_overrides[get_task_queue] = 同步替身`。
**L3**：同步替身直接调 `run_index(doc_id, content)`（和原来 BackgroundTasks 的行为一致）；于是 `test_db_integration`/其他测试无需改。路由层拿到的端口对象要能在 `dependency_overrides` 里被替换，所以走 FastAPI 依赖注入，而不是模块级全局变量。
</details>

---

## §十一·五 业务链条三问（A）

1. **哪个用户可见行为**：用户点"上传文档"，接口立刻返回（不再等 0.3s 的索引桩；接上 embedding 后是 6s+ 的差距）；随后 worker 日志出现 `索引开始/完成`，稍后 `GET /documents/{id}` 看到 `status` 在推进。
2. **不做会怎样**：请求线程被慢任务拖住 → 超时/并发下降；进程重启 → 任务静默丢失，文档永远 `pending`；失败无重试、无记录。
3. **可复现指标**：① `delay` 投递耗时（实测 0.9ms，复用连接）；② `LLEN 队列` 消费前后 2→0；③ `celery-task-meta-<id>` 出现 `SUCCESS`（TTL 86400s）；④ 异步化前后 POST 时延对比 → **D5 实测**（现在只有 `run_index` 的 0.3s 桩，比值待真实负载，不编百分比）。

---

## §十二 闭卷自测（A，题目清单前置 + 折叠答案）

**题目清单（先写在纸上，别翻答案）**

1. `add.delay(20, 22)` 返回时，任务执行了吗？为什么？
2. 一条 Celery 消息有哪 5 个键？worker 靠哪个字段找到要执行的函数？
3. 没有起 worker 时消息在哪？怎么用一条命令看到它？
4. worker 执行完，结果存在哪个 key？TTL 多久？这对"进度查询"意味着什么？
5. 默认 ACK 时机是什么？`acks_late=True` 改成了什么语义、代价是什么？
6. 写三条"Celery 不保证"的事。
7. `BackgroundTasks` 和 Celery worker 的三个本质区别。
8. 为什么本机 Windows 起 worker 必须 `--pool=solo`？
9. 为什么选 Celery+Redis 而不是 Kafka？各说一句反场景。
10. 测试里怎么做到"不连 broker 也能测投递"？说出一种做法。

<details>
<summary>折叠答案（做完再看）</summary>

1. 没有。`delay` 只把消息推入队列并返回 `AsyncResult`（句柄带 id）；实测没有 worker 时 `LLEN demo_q = 2`。
2. `body` / `content-encoding` / `content-type` / `headers` / `properties`；worker 按 `headers.task`（任务名）找函数，`headers.id` 回写结果。
3. 在 broker 的队列 list 里躺着（`demo_q`）；`LLEN demo_q` = 2（或 `LRANGE demo_q 0 -1` 看内容）。
4. `celery-task-meta-<task_id>`，TTL 86400 秒（24h）；所以长期进度不能靠 result backend，要写业务表（`documents.status`）。
5. 默认收到任务就 ACK（at-most-once：worker 崩了任务可能丢）；`acks_late=True` 改成"干完才 ACK"（at-least-once：不丢，但可能重复投递 → 必须幂等）。
6. ① 投递成功 ≠ 执行成功；② 执行 ≠ 只执行一次（至少一次）；③ 结果会过期（24h）。
7. 同进程 vs 另一进程；进程死就丢 vs 消息在 broker 不丢；无重试无进度 vs 有重试/结果/可扩 worker。
8. Celery 默认 prefork 多进程池依赖 Unix fork，Windows 没有；`--pool=solo` 单进程单线程可用（实测冷启动约 2.9s）。
9. Celery+Redis 够用且项目已有 Redis、运维最省；Kafka 适合百万级吞吐/分区有序/可回放/多消费组的场景。反场景：任务量小、无回放需求时上 Kafka 是纯运维负担；要立即拿结果/强一致时队列不合适。
10. 用 `task_always_eager=True`（`delay` 变同步调用），或在 FastAPI 依赖里 override 成同步替身（直接调 `run_index`）——W10 `get_cache`/`get_rate_limiter` 的同一套。
</details>
