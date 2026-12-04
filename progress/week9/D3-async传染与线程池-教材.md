# W9-D3 教材 · async 传染与 run_in_threadpool（本周核心）

> 本篇分级总表：§一–§五 **A 必学**（分派机制、假 async 代价、run_in_threadpool、Session 线程边界）；§六–§八 **B 会用**（三种修法选择、传染判断、BackgroundTasks 分派）；§九 **L 了解**（源码级判定、uvloop、anyio portal，一句话交代不进自测）。
> 本篇所有耗时数字 = 2026-12-02 在你项目的 Python 3.11 + FastAPI + httpx ASGITransport 实测，探针跑完即删；读数细节见§四、§五。

---

## §零 主线：今天的东西站在时间轴哪一格

```
中间件 → 依赖验人 → schema → 路由【← 你在这里】→ service → repo → commit → 响应后任务
```

今天只动**路由到 service 这一格的分派方式**：FastAPI 在路由这一格看你 `async def` 还是 `def`，决定把你丢进**事件循环**还是**线程池**。后面整条链（service 里的同步 SQLAlchemy、同步切块）是被这个决定**带着走**的——你选了循环，它们就全在循环里堵着。

**一句话分界线**：D2 学的是"协程自己怎么让出"，D3 学的是"**框架替你决定让不让得出**"——你写 `async def`，FastAPI 信了你，把它直接放事件循环；你写 `def`，它替你丢线程池。**async 不是装饰，是分派承诺。**

---

## §一 场景先行：一个上传请求卡死所有人（A）

用户 A 上传一篇 50 页 PDF，切块要 10 秒。同一时刻用户 B 在刷知识库列表、用户 C 在调 `/health` 看服务活着没——**三个人一起卡 10 秒**。

疼在哪：
- 你的 handler 写的是 `async def`，FastAPI 把它放上**单线程**事件循环（D2 铁证：5 个并发协程 1 个线程 ID）
- handler 里调用同步切块 → 同步代码**不会**主动让出 → 事件循环被独占 10 秒
- 事件循环一停，**整个进程**所有请求一起停——不是"这个用户慢"，是"服务死了 10 秒"

攻击者视角：不需要流量洪峰，一个慢请求就能让服务不可用——这是**单请求拒绝服务**，比 DDoS 便宜得多。

**反场景**（什么时候这套担心不成立）：如果 handler 全是 `def`，FastAPI 丢线程池，10 秒的切块占的是线程池里一个 worker，其他请求由别的 worker 接着——用户 A 慢，B/C 不受影响。**同一份同步代码，只改 `async def` → `def` 就从"全站卡死"变成"局部慢"**。这不是玄学，是分派差异，今天实测给你看。

---

## §二 最小可跑：先亲眼看到"卡死"（A）

把下面这个最小 app 存成 `_d3_lab.py`（临时脚本，跑完删）。它有两个端点：一个"假 async"慢请求，一个秒回的 `/health`。**先猜**：慢请求跑的时候，`/health` 要等多久？

```python
from __future__ import annotations

import asyncio
import threading
import time

import httpx
from fastapi import FastAPI

app = FastAPI()

@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}

@app.get("/slow")
async def slow() -> dict[str, str]:
    time.sleep(0.6)          # 同步阻塞——没有让出点
    return {"done": "slow"}

async def main() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        # 关键：两个请求都 create_task 登记进事件循环，缺一就测不到堵
        slow_task = asyncio.create_task(c.get("http://test/slow"))
        health_task = asyncio.create_task(c.get("http://test/health"))
        start = time.perf_counter()
        health_resp = await health_task                               # 等 health 这个 Task 返回
        print(f"health 等待 {(time.perf_counter()-start)*1000:.1f} ms, status={health_resp.status_code}")
        await slow_task

asyncio.run(main())
```

实测读数：**health 等待约 604 ms**（本机 603.9 / 608.5 两次，随机器波动）——慢请求睡 600ms，health 就堵 600ms。

> ⚠️ **两个测量陷阱（都会给出假绿，我两个都踩过）**，D5 压测有同类问题：
>
> **陷阱一：`await` 裸协程**。把 `health_task` 那行写成 `await c.get("http://test/health")`（直接 await，不 create_task）——实测读数 **4.8～23.2 ms**，看似"没堵"。原因：直接 await 的裸协程在**当前 Task 里内联跑完**，事件循环根本没机会切去跑已经排队的 slow_task；等 health 返回后 slow 才真的开始睡。**判据**：只有 `await` 一个 **Task**（`create_task` 的返回值）才把控制权真正交回事件循环，`await` 裸协程只是"在当前协程里继续往下执行"。
>
> **陷阱二：`await asyncio.sleep(0.02)` 想"让它先跑"**。读数变成 **1.5 ms** 假绿——那个 `sleep` 自己就被慢请求堵住了，等它返回时慢请求早跑完。**正确测法只有一种：两个请求都 `create_task`，再 `await` 那个 health Task，量墙上时间。**

---

## §三 概念逐层：FastAPI 凭什么决定丢哪（A）

### 3.1 两种 handler，两种命运

| 你写的 | FastAPI 怎么分派 | 慢代码跑在哪 | 后果 |
|---|---|---|---|
| `async def` | **直接 await 在事件循环上** | 主线程/事件循环 | 里面任何同步阻塞 → 全站请求陪堵 |
| `def` | **丢线程池**（anyio worker thread） | 线程池 | 一个 worker 慢，其他 worker 照常服务 |

机制（源码级，L 级了解即可）：FastAPI 在注册路由时用 `inspect.iscoroutinefunction(func)` 判断，打一个标记；运行期 `run_endpoint_function` 看到标记就 `await`，没标记就 `await run_in_threadpool(...)`。**分派在注册时定死，运行期不看你函数体里到底有没有 await。**

### 3.2 "async 传染"是什么

你把一个 handler 从 `def` 改成 `async def`，它直接跑在循环上了。它调用的每一层——service、repo、第三方客户端——如果都是同步阻塞，就全被拽进循环里堵着。为了不堵，你被迫把下面的函数也改成 `async def` 并加 `await`；但 `await` 只能接 awaitable，于是**下面一层的下面一层也得改**……这就是 async 传染：**一改就得一路改到底，否则中间任何一个同步环节都会让整条 async 链白改。**

传染的真相：**问题不在"async 会传染"，在"你只传了一半"**——一半 async 一半同步的链最危险：你的代码看着是现代 async，实际一个同步环节就把整个循环堵死，零症状，只有压测能发现。

### 3.3 三种修法（判据在§六展开）

| 修法 | 怎么做 | 适合 |
|---|---|---|
| ① 改回 `def` | handler 声明同步，FastAPI 自动丢线程池 | 整条链都是同步代码（你的项目现状） |
| ② `run_in_threadpool` | 保留 async handler，把阻塞段显式丢线程池 | handler 里有真 await（SSE、流式）但夹着同步段 |
| ③ 全链路 async | service/repo/DB driver 全换 async 版 | 真正高并发 IO 密集型，成本最高 |

---

## §四 实测：五种写法，health 等多久（A）

同一份最小 app，五种慢请求写法，量 health 等待时间（SLEEP=0.6s）。**测法统一用 §二 修正版：请求都 `create_task`，`await` health 那个 Task，量墙上时间**——别用"直接 await 裸协程"的写法，那是 §二 陷阱一，读数会假绿：

| 写法 | health 等待 | 慢代码跑在哪 | 判读 |
|---|---|---|---|
| `async def` + `time.sleep(0.6)` | **603.9 ms** | 主线程 | ❌ 假 async，全站堵 |
| `await` 一个空壳 async（内部 `time.sleep`） | **603.8 ms** | 主线程 | ❌ **await 了也没用**——被 await 的函数里没有让出点 |
| `async def` + `await asyncio.sleep(0.6)` | **2.7 ms** | 主线程 | ✅ 真让出，循环照转 |
| `def` + `time.sleep(0.6)` | **20.1 ms** | **线程池**（tid≠主线程） | ✅ FastAPI 自动分派 |
| `async def` + `await run_in_threadpool(time.sleep, 0.6)` | **3.1 ms** | `time.sleep` 在线程池 | ✅ 手动把阻塞段隔离 |

**四句话钉住**（面试直接念）：
1. `async def` 不等于异步——它只是"我 promise 会让出"的声明；函数体里没有真 await，promise 就是空头支票。
2. `await` 另一个 async 函数也救不了——**只要整条 await 链上没有真正的让出点**（`asyncio.sleep` / 异步 IO），循环就被独占。
3. `def` handler 不会被放循环——FastAPI 丢线程池，你的同步代码在 worker 里堵，别的请求换 worker 走。
4. `run_in_threadpool` 把**阻塞的那一小段**丢线程池，handler 本身仍在循环上——所以你能在阻塞结束后立刻 `await` 异步操作。

---

## §五 Session 跨线程：线程池不是免死金牌（A）

"既然 `def` 会自动丢线程池，那我把所有 handler 改成 `def` 就安全了？"——**不。**线程池带来并发，也带来线程安全问题。实测同一个 SQLAlchemy `Session` 在两个线程里并发用：

| 连接配置 | 结果 |
|---|---|
| 默认（`check_same_thread=True`） | **3 个错**：`InvalidRequestError: concurrent operations are not permitted`、`no such table`、`close()` 时 `ProgrammingError`（连接创建在 A 线程、回到主线程 rollback 炸） |
| `check_same_thread=False` + `StaticPool`（你 conftest 的写法） | **全程 0 错**（前提是连接在主线程预热——你的脚本 `engine.begin()` 建表就是预热，真实 conftest 的 engine/Session 也是 fixture 在主线程建的） |

> ⚠️ **一个被实测纠正的细节（2026-12-04，你抓出来的）**：教材第一版写"退出销毁连接池时爆跨线程 `ProgrammingError`"，实测证明**那只在"连接由子线程首次创建"时发生**。warm/cold 对照：主线程 `engine.begin()` 预热过连接 → 子线程借用同一连接 → 连 `close` 带退出都干净；子线程首次建连 → 当场 `InvalidRequestError`/跨线程错。**判据是连接的归属线程，不是 `check_same_thread` 这一个开关**。

**这就是 D1「机制对≠命中面对」的孪生版**：测试环境用 `check_same_thread=False` + 主线程预热，把跨线程问题**静默化**了——`TestClient` 的测试永远绿。危险在于这种绿**依赖一整套隐性前提**（预热线程、池类型、驱动开关），换掉其中任何一个，问题就从"静默"变成"当场炸"或"清理时才炸"，而且报错点跟病因隔了十万八千里。**线程安全的绿，要先问是谁在哪个线程建的这条连接。**

**正确姿势**：一个线程/任务一个 Session，**绝不共享**。

```python
from starlette.concurrency import run_in_threadpool

def _sync_work(data: dict) -> None:
    with SessionLocal() as session:      # 线程内新建，不传外面的 session 进来
        ...

@app.post("/x")
async def x(data: dict) -> None:
    await run_in_threadpool(_sync_work, data)   # 只把数据传进去，不传 Session
```

> 你的项目现在**没有**真的把 Session 跨线程传——`get_db` 建在依赖层、请求内单线程使用（D2 巡检刚默写过）。这条是 D4 落线程池时的护栏：**要并发，就每个 worker 自己开 Session**。

---

## §六 三种修法怎么选（B）

判据一句话：**"这个 handler 里，有没有真正需要异步的操作？"**

- **有**（SSE 流式、要 `await` 外部 async 客户端）：留 `async def`，把同步阻塞段用 `run_in_threadpool` 隔离——`chat` 就是这类（§八）。
- **没有**（整条链全是同步仓库调用）：直接 `def`——`documents.py` 四个 handler 全是这类（§八）。
- **全链路高并发 IO**：才值得全 async 化——把 SQLAlchemy 换 async driver、httpx 换 AsyncClient，一路到底。成本最高，不做半吊子。

**反场景（什么时候别乱改）**：
- CPU 密集（切块、向量计算）：线程池也救不了——GIL 下多个线程抢一个 CPU 核，用**进程池**（D4）。
- 有事务边界的同步链：改成 `def` 丢线程池没问题——事务是**连接级**的，Session 留在那一个 worker 里从头用到尾，不跨线程就安全。
- 将来接真 LLM：优先选 **async 客户端**（`llm_client.chat()` 已经是 async），不要同步 SDK 塞进线程池假装异步——线程池大小有限，长连接会占满 worker。

---

## §七 BackgroundTasks 凭什么没堵循环（B）

D7 你学过：`run_index` 在响应发出后跑。今天补上分派机制——实测同步后台任务跑在**线程池**（tid 与主线程不同），所以同步 `run_index` 不会堵事件循环。**不是运气，是 Starlette 对 background 同步函数也走 `run_in_threadpool`。**

一个测试工具的坑（实测）：用 `TestClient` 测 background，`POST /bg` 响应耗时 **406.9 ms**（任务睡 400ms）——看似"响应被拖了"。这是 **TestClient 的测试专用行为**：它的 anyio portal 在退出时会等后台任务跑完。真实 uvicorn 下响应早早发出——**测试读数不等于生产行为**（D5 压测用真服务器验证）。

---

## §八 你的项目现状诊断（B）

| 文件 | 写法 | 诊断 |
|---|---|---|
| `documents.py:23,36,48,62` | 四个 `async def` handler + 同步 SQLAlchemy | **假 async 活体**：D3 实测模型里的"603.9ms 那一行"；今天只量化不迁移 |
| `chat.py:17` → `rag_service.py:68` | `async def` + `await svc.answer()`，但 `answer` 内部全是同步检索 | **await 空壳**：实测模型"603.8ms 那一行"——await 了但没有让出点 |
| `llm_client.py:38` | async + `httpx.AsyncClient` | **真 async**（W14 接真 LLM 时的正解） |
| `run_index` / `BackgroundTasks` | 同步函数 | ✅ 线程池跑，不堵循环（§七） |

**本周不迁移**——按核销规矩，D3 只量化、写进实测记录；真改造（同步 handler 改 `def` 或线程池化）在 D5 压测对照时做，D4 讲清边界。

---

## §九 命令速查 + L 级一句话（L）

```powershell
# 跑临时实验脚本（kb-service 目录下）
& .\.venv\Scripts\python.exe _d3_lab.py

# 看当前 handler 是不是 async def
Select-String -Path src\kb_service\api\v1\*.py -Pattern "async def|def "

# 门禁
& .\.venv\Scripts\python.exe scripts\check.py
```

L 级一句话（了解即可，不进自测）：uvloop 是更快的事件循环替代（生产可选）、anyio portal 是 TestClient 同步包装异步的机制（§七那个坑的来源）、FastAPI 源码里 `inspect.iscoroutinefunction` 在注册路由时判分派（§3.1）。

---

## §十 面试问法（30 秒版 + 追问链三层）

**真题 1：async def 一定比 def 快吗？**
30 秒版：**不一定，甚至可能更慢——`async def` 直接跑在单线程事件循环上，里面任何同步阻塞都会堵死所有请求；`def` 反而被 FastAPI 丢线程池，慢代码只占一个 worker。我实测过：同样 `time.sleep(0.6)`，async 版让 health 等 604ms，def 版只等 20ms。async 不是快，是把"让出"的责任揽到你身上。**

**真题 2：什么是 async 传染？怎么解决？**
30 秒版：**你把 handler 改成 async 后，它调用的每层都得 async，否则中间一个同步环节就让整条链白改——因为 await 链上没有真正的让出点。三种解法：整条链同步就把 handler 改回 def；有真异步操作就用 run_in_threadpool 隔离同步段；高并发 IO 才全链路 async 化。判据是"这个 handler 里有没有真需要 async 的操作"。**

**追问链**：
- → *机制层*：FastAPI 怎么判断用哪种分派？注册时 `inspect.iscoroutinefunction` 打标记，运行期决定 await 还是丢线程池——**看声明不看函数体**。
- → *边界/故障层*：用了线程池就安全了吗？不——Session 不是线程安全的，实测默认配置下跨线程并发直接 `InvalidRequestError`，`check_same_thread=False` 会把它静默化到进程退出时才炸。**每线程一个 Session**。
- → *场景落地层*：你们项目呢？我四个文档 handler 都是假 async，实测模型下 health 会等 604ms——D5 我会用真压测量出 p99，对比改成 def 之后差多少，把"能演示"的证据补上。

---

## §十一 动手任务（只给交付物 + 验收标准）

**任务 1（15min）：复现假 async**
- 交付：`_d3_lab.py`，五个端点（async-sleep / fake-await / real-await / def-sleep / pool-sleep），并发量 health 等待时间
- 验收：读数表五行齐全，能口头解释为什么 `fake-await` 和 `async-sleep` 都是 ~600ms
- **跑之前先猜**：五种写法各等多久？写进注释

**任务 2（15min）：Session 跨线程探针**
- 交付：同一 Session 两线程并发的两种配置读数（`check_same_thread=True` 与 `False+StaticPool`）
- 验收：能说出"默认炸得响、测试配置静默化、清理时才爆"三段
- 提示阶梯（卡 10 分钟再看）：两个线程用 `threading.Barrier(2)` 同时起跑；错误收进 list 里最后打印，别让异常打断脚本

**任务 3（10min）：项目现状定位**
- 交付：在 `documents.py` / `rag_service.py` / `llm_client.py` 里各找一行，标注"假 async / await 空壳 / 真 async"
- 验收：能对 §八 的表格逐行复述

**收尾**：读数写进 `progress/week9/D3-实测记录.md`，删临时脚本，`git status -s` 确认干净。

---

## §十一·五 业务链条三问

1. **哪个用户可见行为**：50 页文档上传时，其他用户的 `/health` 卡 10 秒（假 async）vs 不受影响（线程池）。
2. **不做会怎样**：单请求就能拖垮全站；压测 p99 在极低并发下就爆；线上偶发"服务卡住"但日志无错（零症状）。
3. **可复现指标**：health 等待时间（实测 603.9ms vs 20.1ms）、并发 N 请求下 p99（D5 补）；**不编百分比**——真实负载数据等 D5 压测。

---

## §十二 闭卷自测（题目清单前置，答案折叠）

1. `async def` handler 里跑 `time.sleep`，为什么全站都卡？
2. `await` 了一个 async 函数，为什么有可能还是堵？
3. FastAPI 对 `def` handler 做了什么？
4. `run_in_threadpool` 应该传什么进去、不该传什么？
5. Session 跨线程在默认 sqlite 配置和 `check_same_thread=False` 下分别什么症状？

<details><summary>折叠答案（先闭卷写，再展开对）</summary>

1. async handler 直接跑在单线程事件循环上，同步 `time.sleep` 不让出，循环被独占——所有请求陪堵，实测 health 等 604ms。
2. 被 await 的函数内部没有真让出点（全是同步代码），整条 await 链没有 `asyncio.sleep`/异步 IO，循环照样被独占——实测 603.8ms。
3. 注册时 `inspect.iscoroutinefunction` 判为同步，运行期丢线程池（anyio worker thread），慢代码占一个 worker，其他请求换 worker 走——实测 health 等 20ms。
4. 传**函数 + 数据**（`await run_in_threadpool(_sync_work, data)`），在函数内部新建 Session；**不传**外部 Session 进去——Session 不是线程安全的。
5. 默认：直接 `InvalidRequestError`（并发操作不允许）+ 跨线程 `ProgrammingError`；`False+StaticPool`：读取时 0 错（静默），进程退出销毁连接池时爆一串跨线程 `ProgrammingError`——测试环境把问题藏到了最后。

</details>
