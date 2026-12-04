# W9-D3 总结 · async 传染与 run_in_threadpool（2026-12-04）

> 本日资产：五写法 health 等待实测表（假 async 604ms vs 真让出 3.1ms，判据钉死）；Session 跨线程对照实验（default 3 错 / staticpool warm 0 错）；项目三文件 async 活体诊断（documents.py / rag_service.py / llm_client.py）；**两处教材 bug 被实测纠正**（§二 假绿示例、§五 staticpool 退出行为）；巡检 W7（Session 时间轴 + get_db）出红 2 处，亮点"能拿到 session"答对。项目代码零改动（真改造留 D5 压测对照）。
> 环境：Python 3.11.17 + FastAPI 0.150.0 + httpx ASGITransport + SQLAlchemy 2.x（sqlite 内存库）；实验脚本 `_d3_lab.py` / `_d3_thread.py` 临时、跑完即删。
> 门禁：实验日项目 src/ 零改动，维持 D1 终态 131 passed / 4 skipped / 97.31%。
> 第四档（任务内嵌）：动手任务第一版 3 错判档 1（及格）→ 修复后判档 3（真懂），读数自己把病因指出来；巡检 3 靶判档 2/2/1。

---

## 一、知识地图（按面试出场率降序）

| # | 知识点 | 出场率 | 掌握要求（可验证动作） | 本日证据 |
|---|---|---|---|---|
| 1 | async 传染：假 async 的判据 | ★★★★★ | 能不看代码说清判据（不看 `async` 关键字，看 body 有没有真 await）并给出对照读数 | fake-await 604.3ms vs real-await 3.1ms |
| 2 | FastAPI 对 def vs async def 的分派 | ★★★★★ | 能画出分派决策图并说清两种修法的差异 | def-sleep 18.7ms（线程池生效） |
| 3 | Session 跨线程：连接归属线程 | ★★★★☆ | 能给出 default 3 错 vs staticpool warm 0 错的读数，并说出判据是"连接归属线程" | 任务 2 实测 + 教材 §五 翻案 |
| 4 | await 裸协程 vs await Task：让出点在哪层 | ★★★★☆ | 能画出分派决策图并解释 604ms vs 3.1ms 的唯一区别 | 实测表 + 纸笔靶判卷 |
| 5 | run_in_threadpool：给 async handler 的逃生门 | ★★★★☆ | 能默写骨架（含 `await`）并说出忘 await 的症状 | 第一版 RuntimeWarning 实锤 |
| 6 | 后台任务 × 请求 session：能拿到 ≠ 能用 | ★★★★☆ | 能说出"能拿到"的前提（close 在后台任务后）+ 别用的两条理由（跨线程/共用事务） | 巡检靶 3 判卷 |
| 7 | Session 出生 ≠ 连接借出（六刻度） | ★★★☆☆ | 能闭卷画时间轴并把 ②③ 分开，② 旁写"此刻 0 条连接被占用" | 巡检靶 1 判卷（红区） |
| 8 | 项目 async 活体诊断 | ★★★☆☆ | 能给出三个文件的 file:line 和各自的假/真定性 | documents.py:23/36/48/62 等 |
| 9 | 判据永远是"跑出来是什么" | ★★★☆☆ | 能讲出两次教材被实测翻案的故事（有反转） | §二 假绿 4.8ms / §五 0 错 |

---

## 二、逐个知识点讲透

### 1. async 传染：假 async 的判据

**一句话定义**：`async def` 是给事件循环的"分派承诺"——承诺 body 里有 await 让出点；body 里全是同步代码时，承诺是假的，协程独占事件循环。

**为什么存在**：项目里全部 handler 都是 `async def`，但里面跑的是同步 SQLAlchemy 和同步切块。FastAPI 信了这个承诺，把它们直接放事件循环上跑——一个上传请求切 10 秒文档，**整个服务所有用户的所有请求一起卡住**。async 不写错就不报错，只在并发下退化成串行（W2 实验 1.5s 铁证），是最典型的零症状故障。

**怎么用**：判断一个 handler 是真是假，只看一条——
```python
# 假（604ms 活体）：async def 里没有真 await
@router.post("")
async def create_document(...):        # async 只是标签
    return DocService(...).create(...) # 同步 SQLAlchemy，独占循环

# 真（3ms 级）：body 有真 await
async def chat(...):
    return await llm_client.chat(...)  # AsyncClient 真让出
```

**底层机制**：`async def` 编译成协程函数，调用返回协程对象，FastAPI 把它交给事件循环逐帧驱动；驱动到 `await` 才可能把控制权交回循环。同步 body 没有任何交出点，循环只能干等协程跑完——**事件循环是单线程的（W2 铁证），等它 = 等所有请求**。分派决策图三问：body 有真 await？有 → 真 async；没有 → 全同步？是 → 604ms 假活体；混合 → 用 run_in_threadpool 包阻塞段。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 看 `async` 关键字判断真假 | "写了 async 所以不卡"——实测 604ms | 看 body 有没有真 await |
| 2 | 内层 `await asyncio.sleep` 当空壳 | 读数 ≈ real-await，假绿（本日第一版踩） | 空壳要用 `time.sleep` |
| 3 |以为 gather 能补救 | gather 静默退化成串行（W2 1.5s） | gather 不检查假 async |
| 4 | 单请求测试测不出 | 本地单请求全绿 | 并发打 health 才见卡顿 |

**面试问法**：真题「你项目里接口全是 async def，真的异步了吗？」
30 秒版：**曾经全是假 async——async def 里跑同步 SQLAlchemy，FastAPI 信了承诺把协程放事件循环上，同步代码独占循环，实测 3 秒阻塞期间 health 从 3ms 卡到 600ms。判据不看关键字，看 body 有没有真让出点。修法是 handler 改 def 丢线程池，或 run_in_threadpool 包阻塞段，压测 p99 见 D5 读数表。**

**追问链**：
- → *「为什么 FastAPI 不自动检测？」* 无法可靠检测——"body 会不会让出"是运行时性质，静态分析判不了；框架只能信签名承诺，这是协议设计的取舍。
- → *「零症状怎么发现？」* 并发探针：阻塞期间同时打 health，读数从 3ms 涨到 600ms 就是实锤；单请求永远测不出。
- → *「你们项目哪里是真 async？」* `llm_client.chat`（AsyncClient + await client.post）是真让出，W14 接真 LLM 时它是正确的底座；documents 四个 handler 是假活体，D5 压测量化后改。

### 2. FastAPI 对 def vs async def 的分派

**一句话定义**：`async def` handler 直接放事件循环跑；`def` handler 被 FastAPI 丢进线程池（AnyIO worker thread）跑——分派由**签名**决定，不关心 body。

**为什么存在**：框架必须兼容两种写法的存量代码。`def` 是同步函数，放事件循环上会堵死所有请求，所以唯一安全的位置就是线程池——这就是"改名 18.7ms"的机制来源：同一个 3 秒阻塞，async def 独占循环（604ms 波及全站），def 进线程池（health 照常 3ms）。

**怎么用**：
```python
@router.post("")          # 全同步 body → 直接改 def，框架替你进线程池
def create_document(...):
    return DocService(...).create(...)

# 或者保持 async、只包阻塞段：
from fastapi.concurrency import run_in_threadpool
result = await run_in_threadpool(DocService(db).create, payload)
```

**底层机制**：FastAPI 在 `run_endpoint_function` 里检查 handler 是否协程函数——是 → `await` 直接驱动；否 → `await run_in_threadpool(func)`。线程池的 worker 各有各的线程，阻塞 3 秒只占一个 worker，事件循环照常转。`run_index`（BackgroundTasks 同步函数）没堵事件循环不是运气，是同一机制——D4 要把这个"为什么"补成机制版回答。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 名字叫 def 声明还是 async（本日踩） | 605ms 假绿，名字骗人 | 删干净 async，用读数验收 |
| 2 | 以为 def handler 慢 | "线程池有开销所以别用" | 线程切换开销 ≈ 微秒级，被 3 秒阻塞淹没 |
| 3 | 以为两种修法等价 | 混合场景选错 | 全同步 → 改 def；局部阻塞 → run_in_threadpool |
| 4 | 修完不看读数 | 改了 = 修了 | 对照表五行读数，一行都不能绿得可疑 |

**面试问法**：真题「FastAPI 里 def 和 async def 的 handler 有什么区别？」
30 秒版：**分派不同：async def 放事件循环直接驱动，body 里同步代码会独占循环卡全站；def 自动丢进 AnyIO 线程池，阻塞只占一个 worker。我实测同一个 3 秒阻塞，async 版 health 卡到 600ms、def 版 health 照常 3ms。所以全同步 handler 应该老实写 def，让框架分派。**

**追问链**：
- → *「线程池多大？会不会耗尽？」* AnyIO 默认容量约 40（`anyio.to_thread.current_default_thread_limiter`），可调；50 并发全打同步 handler 才可能排队——这正是 D5 压测要量化的点。
- → *「两种修法怎么选？」* 判据：阻塞占比。全同步 body 改 def（一行收益最大）；只有局部阻塞且 handler 里有真 await 才用 run_in_threadpool 精准包。
- → *「你们项目怎么改？」* documents.py 四个 handler body 0 await → 直接改 def 是最优解（改动最小收益最大）；rag_service 的 answer 保留 async（将来接 LLM 真让出），`_retrieve` 包 run_in_threadpool。

### 3. Session 跨线程：连接归属线程

**一句话定义**：SQLite 驱动默认要求"连接在哪个线程创建就在哪个线程使用"；跨线程用 Session 的本质是跨线程用连接，报不报错取决于**连接的归属线程**，不是 `check_same_thread` 单个开关。

**为什么存在**：def handler 和后台任务都跑在线程池 worker 里，Session 却是在主线程（依赖解析时）创建的——不搞清归属，就会像 D3 任务 2 那样炸出三种错，或者更糟：依赖一整套隐性前提静默变绿。

**怎么用**（任务 2 实测读数）：

| 配置 | 读数 |
|---|---|
| default（`check_same_thread=True` + 内存库 SingletonThreadPool） | **3 错**：`InvalidRequestError: concurrent operations are not permitted` / 两线程各连各的空库 `no such table` / `close()` 跨线程 `ProgrammingError` |
| `check_same_thread=False` + `StaticPool` + **主线程预热**（warm） | A、B 都读到 seed，**全程 0 错，连跑 3 遍稳定** |
| 同上但子线程首次建连（cold） | 当场 `InvalidRequestError`（连接归属子线程，主线程碰就炸） |

**底层机制**：连接池把"已建好的连接"借给谁，连接的"归属线程"就定在谁那里——warm 是主线程建的，借给子线程 + `check_same_thread=False` 放行检查，全程静默；cold 是子线程建的，归属子线程，主线程 close 就炸。所以**判据是"谁建的连、借给谁用"**，教材第一版预测"退出时爆跨线程错"是错的——用户实测 3 遍全 0，warm/cold 对照探针才把真正的判据挖出来。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 记成"staticpool 退出必炸" | 靠背结论，换环境就错 | 判据：连接归属线程，不是开关名 |
| 2 | 把静默绿当对 | 0 错 = 安全？ | 问这条绿依赖哪些隐性前提（谁建连/池类型/驱动开关） |
| 3 | 单测的 sqlite 配置照搬生产 | 生产 MySQL 行为不同 | 池类型/驱动逐项确认 |
| 4 | 以为 Session 自己线程安全 | 并发炸 | Session 从头到尾没为多线程设计 |

**面试问法**：真题「SQLAlchemy 的 Session 能跨线程用吗？」
30 秒版：**默认不能——SQLite 驱动要求连接归属线程，跨线程用就报 ProgrammingError；Session 本身也没为多线程设计。就算配了 check_same_thread=False + StaticPool 能跑通，也是依赖"连接由哪个线程创建"这套隐性前提，我的探针实测过 warm 0 错、cold 当场炸。所以正解永远是每个线程自己建 Session，不共享。**

**追问链**：
- → *「check_same_thread=False 到底关掉了什么？」* 只关掉 sqlite3 驱动的"同线程检查"，不解决并发安全——两个线程同时用一条连接照样炸，它只是把炸点从"检查"挪到"真并发"。
- → *「生产 MySQL 也这样吗？」* MySQL 驱动 + QueuePool 下连接从池借出，行为不同，但"Session 不跨线程共享"的结论不变——判据从"驱动检查"换成"连接状态一致性"。
- → *「你们项目哪里碰到？」* 测试的 StaticPool + 请求/后台任务分属不同线程——D7 注入式验收的并发坑就埋在这类位置；后台任务一律 `with SessionLocal() as s:` 自建。

### 4. await 裸协程 vs await Task：让出点在哪层

**一句话定义**：`await coro()` 把协程内联进当前调用栈跑，中间不让出；`await task`（create_task 的产物）把协程交给事件循环排队，等待期间循环可以跑别人。

**为什么存在**：604ms vs 3.1ms 这对读数的唯一区别就是让出点在哪一层——不知道这个区别，就会像教材第一版那样写出"看起来并发、实际串行"的测量代码，测出 4.8ms 假绿还以为自己验证了并发。

**怎么用**（教材 §二 修正后的正确测量骨架）：
```python
slow = asyncio.create_task(c.get("/async-sleep"))   # 先派发，拿到 Task
health_task = asyncio.create_task(c.get("/health")) # health 也必须派发
start = time.perf_counter()
await health_task            # 等 health——若 slow 独占循环，这里就要等 3 秒
elapsed = (time.perf_counter() - start) * 1000   # 608.5ms = 卡住了；3ms = 没堵
await slow
```

**底层机制**：`await c.get(...)`（裸协程）把请求协程内联驱动到结束，期间没有任何调度点留给 health；`create_task` 把协程对象登记进循环的就绪队列，两个 Task 交替获得控制权。所以"health 卡不卡"的判据是**派发**（Task 化）而不是**等待**（await）——教材第一版只派发了 slow、health 直接 await，health 就被内联串在后面，假绿 4.8~23.2ms。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 只派发一个、另一个直接 await | 测出假绿（教材 bug 实锤） | 对照组两端都 create_task |
| 2 | 以为 await 就是让出 | "await 了所以并发了" | await 裸协程不让出，await Task 才让出 |
| 3 | 用 time.perf_counter 位置不对 | 计时含建连开销 | start 放在 await 被测任务之前 |
| 4 | 单次读数下结论 | 744.8ms 首跑噪声 | 多跑取形状，比例比绝对值重要 |

**面试问法**：真题「await 一个协程和一个 Task 有什么区别？」
30 秒版：**await 裸协程是内联执行，不让出控制权；create_task 先把协程登记进事件循环再 await，等待期间循环能跑别的。我实测过：health 直接 await 被内联，测出 4.8ms 假绿；两端都 create_task 才量出真卡顿 608ms——并发判据是派发，不是等待。**

**追问链**：
- → *「gather 和 create_task 什么关系？」* gather 内部就是把你传入的协程包成 Task 派发再等——所以 gather 的任务天然 Task 化；直接 await 裸协程列表推导反而串行。
- → *「什么情况下 await 裸协程反而对？」* 单一依赖链（A 的结果是 B 的输入）就该串行——派发不改变依赖关系，只会白增加调度。
- → *「你们项目有这种内联陷阱吗？」* 有隐患形态：`answer` 里 `get_or_403`/`_retrieve` 全是同步调用被 await 空壳包着——将来异步化改造时，"哪个调用派发、哪个内联"就是改造清单的第一列。

### 5. run_in_threadpool：给 async handler 的逃生门

**一句话定义**：把同步阻塞函数丢进 AnyIO 线程池执行的 awaitable 包装——handler 保持 async 的前提下，给阻塞段单独开一个 worker 线程。

**为什么存在**：handler 已经 async（或有真 await 混在里面），改 def 会连真 async 部分一起改掉；此时需要一个"只把阻塞段挪走"的工具——这就是 run_in_threadpool。它是 async 传染的标准局部修法。

**怎么用**：
```python
from fastapi.concurrency import run_in_threadpool

@router.post("")
async def create_document(payload: DocumentCreate, db: Session = Depends(get_db)):
    result = await run_in_threadpool(DocService(db).create, payload)  # await 不能忘
    return ApiResponse.ok(result)
```

**底层机制**：`run_in_threadpool(func, *args)` 把 func + 参数提交给 AnyIO 线程池，返回一个 awaitable；事件循环 await 它时**自己不被占用**（阻塞发生在 worker 线程），worker 跑完把结果送回来。所以 health 照常 3ms。第一版忘写 `await` 时它返回的是一个未被驱动的 coroutine——一行都没执行，`RuntimeWarning: coroutine was never awaited` 是唯一的案发现场。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 忘 await（本日踩） | RuntimeWarning + 结果没算过 | 读数验收：pool-sleep 3.4ms 才对 |
| 2 | 把整个 handler 包进去 | 和改 def 没区别还多一层 | 只包阻塞段，真 await 留在循环上 |
| 3 | 传了带副作用的 lambda | 闭包捕获出 bug | 传函数 + 参数，别传闭包 |
| 4 | 在里面再碰请求的 Session | 跨线程炸（知识点 3） | 阻塞段用同一个 Session 是安全的（worker 内独占），但别跨 worker 共享 |

**面试问法**：真题「async handler 里有同步阻塞调用怎么办？」
30 秒版：**用 run_in_threadpool 把阻塞段丢进线程池，handler 保持 async，事件循环等结果但不被占用。两个坑我实测过：忘 await 它返回 coroutine 直接不执行，RuntimeWarning 是唯一线索；整个 handler 都同步的话不如直接改 def。**

**追问链**：
- → *「和 asyncio.to_thread 什么区别？」* 功能等价；to_thread 是 3.9+ 标准库，run_in_threadpool 是 Starlette 的封装（底层同一 AnyIO 线程池）——项目里用后者保持 FastAPI 生态一致。
- → *「参数怎么传？kwargs 行吗？」* `run_in_threadpool(func, *args, **kwargs)` 都支持；但传的是"在哪个线程执行"，返回值经 await 拿——执行上下文（如 contextvars）要显式传。
- → *「你们项目落点？」* `rag_service._retrieve`（同步检索）将来包它；`documents.py` 全同步 body 反而改 def 更干净——修法跟着阻塞占比走，不是无脑全包。

### 6. 后台任务 × 请求 session：能拿到 ≠ 能用

**一句话定义**：默认 scope 下 get_db 的 close 发生在"响应发出 + 后台任务跑完"之后，所以后台任务**拿得到**请求的 session——但**千万别用**：跨线程 + 共用同一连接同一事务。

**为什么存在**：这是 W7 教材 §六 实测结论（打点顺序：中间件 → 依赖 → handler → 响应 → **后台任务 → close**）。巡检靶 3 出红就在这：我记住了"不建议"，丢了"为什么"——结论背下来了，机制没长在自己身上。

**怎么用**（正确写法只有一种）：
```python
def run_index(doc_id: int) -> None:      # 不接收请求的 session
    with SessionLocal() as s:            # 后台任务自建新 session
        repo = ChunkRepo(s)
        ...

background_tasks.add_task(run_index, doc.id)   # 只传 id，不传 ORM 对象
```

**底层机制**：两条理由，缺一都足够禁用——①**连接归属线程**：同步后台任务被 Starlette 丢进 AnyIO 线程池，请求 session 的连接归属请求线程，跨线程用就撞知识点 3 的三种错；②**事务归属**：它和请求共用同一条连接同一个事务——后台任务 commit，请求没 commit 的跟着落库；后台任务 rollback，请求的事务一起报废。D3 任务 2 的跨线程实测就是①的活体，只是那次手写线程、这次框架替你丢进去。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 把"千万别用"记成"不建议" | 风格建议 vs 硬错误差一档（巡检红区） | 背两条理由，不背结论 |
| 2 | 传 ORM 对象给后台任务 | detached / 属性访问炸 | 只传 id/DTO，任务里自建 session 重查 |
| 3 | 以为单测绿 = 安全 | 测试单线程隐性前提全满足 | 并发/多线程探针才见真面目 |
| 4 | scope="function" 顺手拧 | 序列化和后台任务需要 session 活着 | 知道旋钮在哪，本项目不拧 |

**面试问法**：真题「BackgroundTasks 里能不能用请求的数据库 session？」
30 秒版：**拿得到但千万别用——close 在后台任务之后，session 确实活着；但它跑在线程池 worker 里，跨线程用连接会炸，而且和请求共用同一事务，后台任务一报错整个请求的事务跟着废。正解是只传业务 id，任务里 with SessionLocal() 自建。我们项目的 run_index 就是这么写的。**

**追问链**：
- → *「为什么 close 在后台任务之后？」* FastAPI 默认 scope="request"，yield 依赖的收尾挂在请求级 AsyncExitStack 上，响应发出、后台任务跑完才回生成器收尾段——教材打点实测的顺序就是证据。
- → *「想让 session 早关省连接？」* scope="function" 能提前到 handler 结束时——但本项目序列化（response_model）和后台任务还需要它活着，**知道旋钮但不拧**，这个取舍本身就是面试可讲点。
- → *「怎么保证后台任务拿到的是已 commit 的数据？」* service 层 commit 之后才 add_task（且只传 id）；若 expire_on_commit=True，任务里重查即可，别依赖手上对象——W8-D7 的 expire_on_commit 实测就是这条的验收。

### 7. Session 出生 ≠ 连接借出（六刻度时间轴）

**一句话定义**：`SessionLocal()` 只是造了个空壳工作台——事务没开始、连接没借；连接和事务都在**第一条 SQL**（autobegin）那一刻才发生。

**为什么存在**：六刻度时间轴（进程启动 → Session 出生 → 第一条 SQL 借连接+BEGIN → 写数据 flush 不可见 → commit 可见 → close 归还）是 W7 的主线；巡检把 ②③ 焊成一个刻度，就会误判"1000 并发 = 1000 条连接从请求进来就占着"，排查连接池耗尽时找错时间段。

**怎么用**（画轴自查两问）：
```
① 进程启动   Engine+池建好，0 条连接
② Session 出生  SessionLocal() → 空壳。【此刻池里 0 条连接被占用】← 红区标注
③ 第一条 SQL    借连接 + autobegin BEGIN（事务此刻才开始）
④ add/flush     INSERT 发出，别人看不见
⑤ commit        COMMIT，别人看得见
⑥ close         未提交自动 ROLLBACK，连接回池
```

**底层机制**：Session 惰性获取连接——它的所有 SQL 执行走 autobegin（第一次执行 SQL 时自动 BEGIN 并向池借连接）。② 和 ③ 分离是设计而非实现细节：请求处理中"建 session 但还没用"的窗口里不占任何池资源，池压力取决于"第一条 SQL 到 close"的窗口，不是"请求到 close"。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | ②③ 焊死（巡检红区） | "拿到 session 就开了连接" | ② 旁手写"0 条连接被占用" |
| 2 | 漏刻度① | 不知道 Engine 启动时 0 连接 | 六刻度画全 |
| 3 | 忘⑥的自动回滚 | 以为 close 会保留未提交变更 | close = 未提交的 ROLLBACK + 回池 |
| 4 | "依赖解析、路由选择"顺序反 | 洋葱图小错 | 先选路后 solve_dependencies |

**面试问法**：真题「一个请求从进来到结束，数据库连接什么时候被占用？」
30 秒版：**不是请求进来就占——SessionLocal() 只造空壳，第一条 SQL 才向池借连接并隐式开启事务；close 时未提交的自动回滚、连接回池。所以池压力的窗口是"第一条 SQL 到 close"，不是整个请求周期。**

**追问链**：
- → *「autobegin 是什么？」* Session 的自动事务管理：任何 SQL 执行前若没有活动事务，自动 BEGIN——所以"事务从第一条 SQL 开始"是 autobegin 的直接后果。
- → *「怎么观测这个窗口？」* MySQL `information_schema.innodb_trx` 按 trx_started 排序看长事务（项目的 see_locks.py 就是这么干的）；SQLite 单写者，未关事务直接锁死全库。
- → *「长事务和这个窗口什么关系？」* 窗口越长锁持有越久——这正是 service 层"最后一次 flush 后立刻 commit"的时机判据来源，也是 W7-D4 事务边界教学的落点。

### 8. 项目 async 活体诊断

**一句话定义**：不猜、逐文件定性——项目里同时存在假 async（独占循环）、await 空壳（真调用被同步内脏包着）、真 async（AsyncClient 真让出）三种形态。

**为什么存在**：W9 主线问题"你写的 async 到底异步了什么"必须落到 file:line 才算回答；D5 压测的场景表（基线/假 async 版/线程池版）也从这张诊断表派生——没有诊断就没有对照。

**怎么用**（D3 任务 3 读数）：

| 文件 | 关键行 | 定性 |
|---|---|---|
| `documents.py` | 23/36/48/62 四个 `async def`，body 0 个 await | **假 async**（604ms 活体） |
| `rag_service.py` | 68 `answer` 是 async，但 `get_or_403`/`_retrieve` 全同步 | **await 空壳**（604ms 活体） |
| `llm_client.py` | 38 `async def chat` + 47 `await client.post`（AsyncClient） | **真 async**（W14 底座） |

**底层机制**：三种形态对应三种未来——假 async 直接改 def（分派进线程池）；await 空壳等 W14 真接 LLM 时按"阻塞段包 run_in_threadpool、真 await 留循环"改造；真 async 不动。**本周不迁移**：D3 只量化，改造留 D5 压测对照时做——先有读数再动刀，避免"感觉慢就重构"。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 凭印象说"项目是 async 的" | 说不出行号 | 逐文件 grep body await 数 |
| 2 | 把空壳当真 async | rag_service 误判 | 往下钻一层看被调函数 |
| 3 | 顺手就迁移 | 没读数没法对照 | 本周只量化，D5 动刀 |
| 4 | 改 handler 不看调用链 | services 同步内脏没跟上 | 修法跟阻塞占比走 |

**面试问法**：真题「你的项目里哪些接口是真异步？」
30 秒版：**我逐文件诊断过：documents 四个 handler 是假 async（body 0 await），rag 的 answer 是 await 空壳，llm_client 的 chat 是真 async（AsyncClient）。改造计划按阻塞占比走：假 async 改 def，空壳等接真 LLM 时局部包线程池——不是无脑全改。**

**追问链**：
- → *「怎么系统性找出假 async？」* grep `async def` 后逐个数 body 里的 await，await 数为 0 即假——可以写成脚本进门禁，D5 压测前先跑一遍。
- → *「改 def 会不会影响并发性能？」* 单 worker 线程池默认容量约 40，50 并发同步 handler 会排队——这正是 D5 压测第二场景要量化的数字，改之前先有 p99 基线。
- → *「为什么 llm_client 是真 async？」* 用的是 httpx AsyncClient + `await client.post`——真正的网络 I/O 等待在 await 处让出，W14 接真模型时它不堵循环，这是项目里唯一一处"分派承诺兑现"的代码。

### 9. 判据永远是"跑出来是什么"（两次教材翻案）

**一句话定义**：教材、标准答案、AI 的预测都不会自动正确——判据永远是实测读数；本日连续两次用实测抓出教材 bug。

**为什么存在**：教材第一版预测"staticpool 退出销毁时爆跨线程错"，用户脚本 3 遍全 0 错；教材 §二测量示例只派发 slow、health 直接 await，实测 4.8~23.2ms 假绿。如果照抄教材，两条错误结论会进知识库，还带着"教材写的"光环。

**怎么用**（翻案的两个动作）：
1. 读数异常 → 不解释掉，追：`warm/cold 对照探针` 定位真判据是"连接归属线程"；
2. 测量前先审测量代码本身 → 双 create_task 修正后 608.5ms，假绿的根源是**测量方法错了**，不是现象不存在。

**底层机制**：假绿有两种制造者——现象被前提掩盖（warm 前提满足 → 0 错），和测量方法把现象串行化（health 直接 await → 内联）。共同点是**读数都"看起来正常"**，唯一防线是对读数保持怀疑 + 对照实验（warm vs cold / 双派发 vs 单派发）。这与 D1"机制对 ≠ 命中面对"、W2"gather 不检查假 async"是同一族：**验证必须打在现象的实际发生面上**。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 教材说啥记啥 | 错误结论带光环入库 | 读数异常就追，教材也修 |
| 2 | 测量代码没审 | 4.8ms 假绿 | 先问"我的测量真的在测它吗" |
| 3 | 单次读数定论 | 噪声当现象 | 多跑看形状，比例稳定才算 |
| 4 | 0 错当安全 | 静默绿的隐性前提 | 问"这条绿依赖哪些前提" |

**面试问法**：真题「你怎么验证一个技术结论？」
30 秒版：**实测，且用项目锁定的版本——我这两天连续两次抓出教材错误：一个预测退出会炸，我跑三遍全 0 错，warm/cold 对照找出真判据是连接归属线程；一个测量示例本身有假绿陷阱，4.8ms 测出来我就知道方法错了。结论必须有读数，没有读数的结论我不入库。**

**追问链**：
- → *「AI 给的代码你怎么验收？」* 能跑只是及格线：变异验证（故意破坏看测试红不红）+ 读数对照（假 async 的 604/3.1 这类成对读数）+ 隐性前提三问。
- → *「你的教材也错，那你信什么？」* 信判据链：实测读数 > 对照实验 > 机制推理 > 权威文本——教材排最后，但它是"提出可反驳假设"的来源，不是真理来源。
- → *「这个习惯在工作里怎么落地？」* 所有"上线前预测"写成可观测的验收锚点（SQL 条数、p99、diff 行数），上线后对着锚点核——预测错了就像教材 §五 一样当场修，不留进文档。

---

## 三、30 秒答案集

1. **async def 是分派承诺，不是加速器**——body 里有真 await 承诺才兑现。
2. **判断真假 async 不看关键字，看 body 有没有真 await**。
3. **await 裸协程不让出，await Task 才让出**——并发判据是派发不是等待。
4. **def handler 被 FastAPI 丢线程池跑，async def 放事件循环直接驱动**。
5. **假 async 的代价：3 秒阻塞期间 health 从 3ms 卡到 600ms**——实测数字。
6. **run_in_threadpool 必须 await**——忘了它返回 coroutine，一行不执行，RuntimeWarning 是唯一线索。
7. **后台任务能拿到请求 session，但千万别用**——跨线程 + 共用同一事务。
8. **SessionLocal() 只造空壳，第一条 SQL 才借连接开事务**——②③ 是两个刻度。
9. **staticpool 0 错的判据是连接归属线程**——warm 静默，cold 当场炸，不是开关名说了算。
10. **Session 从头到尾没为多线程设计**——正解永远是每线程自建。
11. **教材也会错，判据永远是跑出来是什么**——本日两次翻案。
12. **静默绿要问隐性前提**：谁建的连、池类型、驱动开关、测量方法。
13. **修法跟阻塞占比走**：全同步改 def，局部阻塞包 run_in_threadpool，真 await 留循环。
14. **项目诊断三行**：documents 假 async / rag await 空壳 / llm_client 真 async。
15. **gather 不检查假 async**——三个都不让出的协程排一队，照样告诉你全部成功（W2，本日的底层）。

---

## 四、白板手写靶

```python
# 靶 1 · 分派决策图（画，不写代码）
# async def + body 有真 await → 事件循环（真 async）
# async def + body 全同步     → 事件循环独占（假 async，604ms）
# def                         → AnyIO 线程池（18.7ms）
# async def + 混合            → run_in_threadpool 包阻塞段
# 要点：分派看签名，真假看 body——两个轴别混。
```

```python
# 靶 2 · run_in_threadpool 骨架
from fastapi.concurrency import run_in_threadpool

async def create_document(payload: DocumentCreate, db: Session = Depends(get_db)):
    result = await run_in_threadpool(DocService(db).create, payload)
    return ApiResponse.ok(result)
# 要点：await 不能忘；只包阻塞段，真 await 留在循环上。
```

```python
# 靶 3 · 双 create_task 测量骨架 + 后台任务自建 session
slow = asyncio.create_task(c.get("/async-sleep"))
health_task = asyncio.create_task(c.get("/health"))
start = time.perf_counter()
await health_task          # 608ms=堵死 / 3ms=没堵
await slow

def run_index(doc_id: int) -> None:
    with SessionLocal() as s:
        ...
# 要点：对照两端都派发；任务只收 id，不收 session 不收 ORM 对象。
```

---

## 五、踩坑实录

| 坑 | 现象 | 教训 |
|---|---|---|
| fake-await 内层写成 `await asyncio.sleep` | 读数 5.8ms ≈ real-await 4.0，空壳变真让出，假实验 | 空壳必须 `time.sleep`；读数相近就是报警 |
| def-sleep 忘删 `async` | 605.6ms 假绿——名字叫 def 身体是协程 | 改名不改变分派，读数验收才算改了 |
| pool-sleep 忘 `await` | `RuntimeWarning: coroutine was never awaited`，一行没执行 | run_in_threadpool 是 awaitable 不是直通车 |
| 照抄教材 §二测量示例 | health 直接 await 被内联，4.8~23.2ms 假绿 | 测量代码本身要先审——方法错，现象测不出 |
| 教材 §五 预测退出爆错 | 实测 3 遍全 0 错——预测带前提（cold），没写明 | 结论必须连隐性前提一起交付 |

---

## 六、可以讲成故事的三段

**段 1 · 604ms 的活体**：面试官问"你的接口异步吗"。我以为写了 `async def` 就是异步——实测同一个 3 秒阻塞，async 版 health 卡到 600ms、def 版照常 3ms，差别只是签名和一个让出点。教训：**asyncio 不是装饰，是分派承诺；承诺没兑现，全站陪葬。**

**段 2 · 教材翻案**：教材说 staticpool 退出时必爆跨线程错，我跑三遍全 0 错——我差点把"0 错"解释成运气好。做了 warm/cold 对照才定位：教材的预测带了一个没写明的前提（子线程冷启动），我的写法是主线程预热。教训：**0 错不等于对，先问这条绿依赖哪些隐性前提。**

**段 3 · 4.8ms 假绿**：我照教材示例测"假 async 卡不卡 health"，测出 4.8ms——现象根本没被测到，因为 health 被直接 await 内联串行了。改成双 create_task 后 608ms，卡顿实锤。教训：**读数异常先怀疑测量方法本身——4.8ms 不是"没卡"，是"我没在测卡"。**

---

## 七、能力画像与下日衔接

**强项（带证据）**：
1. 五写法修复后判档 3——三处病因全是**自己从读数指出来**的（5.8≈4.0 露馅、605 名字骗人、RuntimeWarning 定位），不是提示给的。
2. 连续两天实测抓出教材 bug（D2 假绿陷阱 + D3 staticpool），判据链已长在身上：读数 > 对照 > 推理 > 权威。

**待补（具体到哪一句）**：
1. 巡检红区：②③ 刻度还说不出"此刻池里 0 条连接被占用"这句——Session 出生和连接借出仍焊在一起。
2. 后台任务两条理由（跨线程 / 共用事务）只能背结论，展开讲就漏一半——下次先说理由再说结论。

**下日预告（D4 的坑，不预告内容）**：
1. GIL 一句话版最容易被追问成"Python 多线程完全没用"——反例就是今天：线程池里的 time.sleep 3 秒没堵任何人，IO 等待型任务 GIL 会释放。
2. "run_index 没堵事件循环"会被追问"那为什么上传还是慢"——答案不在中间件，在 `_parse_sync` 跑在请求路径上，CPU 型和 IO 型的边界要拆开答。
3. admin 用户管理区块：**前端隐藏 ≠ 权限**——验收要求用 DevTools 实测一次 403，亲眼确认，别只看按钮消失。
