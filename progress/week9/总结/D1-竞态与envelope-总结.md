# W9-D1 总结 · 竞态 rowcount 化 + envelope 统一（2026-11-30）

> 本日资产：两笔陈债闭环——债③竞态 rowcount 化 + 债⑦ envelope 统一（方案甲）；新增 3 条 repo update 测试 + 8 条 envelope 测试，迁移 19 条裸字段断言。
> 环境：Python 3.11 / pytest / mypy strict / ruff；MySQL 8.4 @3307（RETURNING 语法实测）。
> 门禁：131 passed / 4 skipped / 分支覆盖 **97.31%** / 故意破坏 3 处（rowcount 1 + envelope 2）全红→恢复复绿 / ruff+mypy 全绿。
> 第四档：本日为清债日，未另埋坑；用 **3 处故意破坏**代替第四档的「找坑」训练，判据同为「删掉它测试会不会红」。

---

## 一、知识地图（按面试出场率降序）

| # | 知识点 | 出场率 | 掌握要求（可验证动作） | 本日证据 |
|---|---|---|---|---|
| 1 | 并发竞态与 `rowcount` 判据 | ★★★★★ | 能画出两种竞态时间轴，并说清 rowcount 防「行没了」不防「值被覆盖」 | 故意破坏：注释 rowcount→测试1、3红 |
| 2 | 事务边界 = 业务规则边界 | ★★★★★ | 能说清 flush 与 commit 的分工、为什么 repo 不许 commit | D7 第14站 + 债③ re-select 全程 |
| 3 | identity map 与快照机制 | ★★★★☆ | 能解释 `populate_existing`/`expire_on_commit`，能复述「机制对≠命中面对」 | expire_on_commit=True 全绿实测翻案 |
| 4 | 异常处理器网：注册父类 vs 子类 | ★★★★☆ | 能说清 404/405 为何绕不过 fastapi 的 handler、三种响应形状 | 故意破坏：删 handler→404/405两红 |
| 5 | envelope 契约 + 中间件洋葱模型 | ★★★★☆ | 能说出四条件包壳、注册顺序、四类豁免 | 故意破坏：删 add_middleware→chat红 |
| 6 | 方言差异：SQLite vs MySQL | ★★★☆☆ | 能说清「测试方言能跑≠生产方言能跑」并给具体语法例子 | 真库@3307 `ERROR 1064` |
| 7 | 幂等护栏（防双层壳） | ★★★☆☆ | 能说出双层壳的症状 `data.data.code` 与护栏条件 | `test_no_double_envelope` 绿 |
| 8 | 测试契约与假绿 | ★★★☆☆ | 能识别 `body.get("data", body)` 兜底掩盖形状变化 | 19红→全绿 + 假绿两处 |

---

## 二、逐个知识点讲透

### 1. 并发竞态与 `rowcount` 判据

**一句话定义**：两个请求同时改同一行时，用数据库返回的「实际影响行数」判断这次修改是否命中，而不是用「没报错」当成功。

**为什么存在**：ORM 的 `setattr + flush` 是「先读对象→内存改→flush 时按主键 UPDATE」三步。并发下有两种死法：
- **形态一（炸得响）**：A 读→B 删→A 写，UPDATE 匹配 0 行，SQLAlchemy 抛 `StaleDataError: expected to update 1 row(s); 0 were matched.`
- **形态二（哑巴亏）**：A、B 都读 doc_count=5→各自算 6→都写 6，A 的增量被静默抹掉，**零症状、无日志、库看着是好的**。

没有 rowcount 检查，形态一在 ORM 下靠 StaleDataError 侥幸兜住，但显式 Core UPDATE 连这个都没有——0 行也返回成功。

**怎么用**（改后的 `kb_repo.py:72-95` 核心形状）：
```python
stmt = (
    update(KnowledgeBase)
    .where(KnowledgeBase.id == kb_id)
    .values(**payload, updated_at=datetime.now(UTC))
    .execution_options(synchronize_session=False)
)
result = cast("CursorResult[Any]", self.session.execute(stmt))
if result.rowcount == 0:                       # 判据来自数据库返回值
    raise NotFoundError(f"kb {kb_id} not found")
self.session.flush()
row = self.session.scalars(
    select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    .execution_options(populate_existing=True)  # 绕过 identity map
).one()
return row.to_row()
```

**底层机制**：`rowcount` 是 DBAPI 驱动返回的「上一条 DML 实际影响行数」，由数据库引擎在行锁下给出——它是**数据库端的一次原子判定**，不是 Python 端的推测。显式 UPDATE 把「检查行在不在」和「改这行」合并成一条语句，TOCTOU（check-then-use 之间被别人插刀）窗口因此消失。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 保留 `session.get + return None` 在前 | rowcount 检查成死代码，「改已删行」被 get 挡住，故意破坏失效 | 显式 UPDATE 路径删掉 get，让语句自己判 |
| 2 | 以为 rowcount 能防丢失更新 | 形态二照样发生，计数 5→6 而非 7 | 基于当前值的修改用 SQL 表达式 `col = col + 1` 或乐观锁版本列 |
| 3 | `Result` 注解取 `.rowcount` | mypy 报错（Result 无此属性） | `cast(CursorResult[Any], result).rowcount` |
| 4 | 用「没抛异常」当成功 | 0 行匹配也静默返回 | 只看 rowcount 返回值 |

**面试问法**：真题「并发下两个请求同时更新一条记录，你会怎么保证不丢更新？」
30 秒版：**分两类——「行没了」用 `rowcount==0` 判，把 check 和 use 合成数据库端一次原子操作；「值被覆盖」不能靠 rowcount，要把增量推到 SQL 表达式 `col=col+1` 或用乐观锁版本列。前者防删除竞态，后者防更新竞态，别混。**

**追问链**：
- → *「rowcount 是怎么拿到的，为什么它可靠？」* 它是 DBAPI 驱动返回的上一条 DML 影响行数，由数据库引擎在行锁下统计，是数据库端的返回值，不是 Python 端的推测。
- → *「如果数据库换成 MongoDB 这种没有 rowcount 的呢？」* 那就靠驱动返回的 matched_count/modified_count，或用乐观锁（CAS：带版本号条件更新，比较影响行数）——思想不变：**判据来自存储端的返回值，不来自「没报错」**。
- → *「你们项目里哪处用了这个判据，哪处用的是另一种？」* `kb_repo.update` 用 rowcount 防「行没了」；`incr_doc_count` 用 `SET doc_count=doc_count+1` 防「值被覆盖」，两条路径对应两种竞态，正好互补。

### 2. 事务边界 = 业务规则边界

**一句话定义**：commit 应该画在「知道什么算一次完整业务」的那一层，通常是 service，而不是 router 或 repo。

**为什么存在**：一篇文档完整落库 = INSERT doc + UPDATE 计数 + N 条 chunk，这个「什么算成功」的清单只有 service 知道。router 只知道「收请求→调函数→回状态码」，repo 只看得到自己那张表。谁划边界，谁就得知道全局——**规则在哪层，边界在哪层**。

**怎么用**：全线唯一 commit 在 `doc_service.py:52`；`get_db`（`core/db.py`）故意不兜底 commit，只 `except: rollback` + `finally: close`。反例佐证：`admin.py` 的封禁是一条 UPDATE、无组合规则，commit 就留在路由里，没抽 service。

**底层机制**：flush 把内存变更发成 SQL（拿到主键），但仍在同一事务内、未对其他连接可见；commit 才让事务生效。若中间任何一步抛异常，冒泡到 `get_db` 的 `except` → `rollback()` → 事务内所有已发 SQL 作废，客户端拿到 500，库里什么都没留下。原子性不是 try/except 拼出来的，是「全程一个事务 + commit 只在一处 + 异常统一 rollback」三个决定互相咬合后**免费得到**的。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | `get_db` 兜底 commit | 半成品必然落库：计数+1 了、chunks 写一半 | get_db 只 rollback + close |
| 2 | repo 里 commit | 后续步骤失败回不去 | repo 只 flush，不划边界 |
| 3 | 为「分层规范」硬抽 service | admin 那种单 UPDATE 抽出转发空壳 | 抽不抽跟着规则走，不跟仪式走 |

**面试问法**：真题「你的事务边界画在哪一层，为什么？」
30 秒版：**画在 service，因为「什么算一次完整业务」只有 service 知道。router 不知道要写几张表，repo 看不到全局。判断标准就一条：这条链有没有组合规则——有就抽 service 并把 commit 放那，没有就像 admin 那样留在路由。**

**追问链**：
- → *「flush 和 commit 的区别？」* flush 发 SQL 但事务未提交，数据对本连接可见、对其他连接不可见，能拿回自增主键；commit 让事务对其他连接可见且不可回滚。
- → *「如果解析切块改成异步队列（跨事务），会怎样？」* 三步的顺序语义会从「被事务兜住」变成「真的会爆」——先标 ready 后切块、切块失败，就留下「声称可检索但没有 chunk」的文档。ready 是对外合同，单事务里兜住，拆事务那天必须重排。
- → *「为什么 admin 不抽 service？」* 一条 UPDATE 没有组合规则，抽出来只是转发空壳；等它长出「不能封自己」「写审计日志」时，才是抽 service 的时刻。

### 3. identity map 与快照机制

**一句话定义**：SQLAlchemy 的 session 是一级缓存（identity map），同一主键的对象只装一次；`to_row()` 把 ORM 对象拍平成不随库变化的 dict 快照。

**为什么存在**：显式 UPDATE 后想返回「库里那行」，但 `get_or_403` 早已把旧对象装进 identity map——直接 `session.get` 会返回缓存旧值，根本不发 SELECT。同时 ORM 的 `onupdate` 只在 flush 产生的 UPDATE 里生效，显式 Core UPDATE 不会自动更新 `updated_at`。

**怎么用**（两个修法）：
```python
# A：强制刷新 identity map（一次真 SELECT，语义最明确）
row = self.session.scalars(
    select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    .execution_options(populate_existing=True)
).one()
# B：标记过期，下次访问属性时自动重查
self.session.expire_all()
obj = self.session.get(KnowledgeBase, kb_id)
```
`values()` 里显式带 `updated_at=datetime.now(UTC)`，让库和 Python 用同一个值。

**底层机制**：`expire_on_commit=True` 时 commit 会把所有对象属性标记为过期，下次访问触发重查；`False` 时保留内存值。本项目选 False，且全链路用 `to_row()` 快照——快照是 `to_row()` 那一刻的拷贝，与 ORM 活对象从此分家，谁也不通知谁。所以 `doc_service.py:53` 必须手工 `{**row, "status": "ready", "chunk_count": n}` 盖一遍，否则响应说 pending、库里 ready。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 显式 UPDATE 不写 `updated_at` | 库里根本没更新，值还是旧的 | `values()` 里显式带上 |
| 2 | re-select 不加 `populate_existing` | 拿到 identity map 里的旧对象 | 加 `execution_options(populate_existing=True)` |
| 3 | 直接 `model_validate(row)` 返回 | 响应体是中间态 pending | 手工盖成逻辑终态 |
| 4 | 推理「改 expire_on_commit 会多查询」就下结论 | 机制对但命中面错 | 实测：本项目全绿（快照模式让开关成空开关） |

**面试问法**：真题「commit 之后 ORM 对象的属性还能用吗？」
30 秒版：**取决于 `expire_on_commit`——True 时 commit 把属性标记为过期，下次访问重查数据库；False 时保留内存值。但我们项目全程用 `to_row()` 快照，快照在转换那刻就固定了，不随 commit 变化，所以这个开关在我们这是空开关——我实测过，改成 True 全量测试照样绿。**

**追问链**：
- → *「那 commit 之后访问对象会怎样？」* True 时属性过期触发 SELECT；False 时若 session 已 close，访问未加载属性会 `DetachedInstanceError`。
- → *「为什么你敢说这个开关是空开关？」* 实测：改 `db.py:9` 为 True → 全量 116 passed / 4 skipped / exit 0，还原后 git diff 为空——因为所有 ORM 属性访问都在 commit 前，commit 后只剩 close。
- → *「机制对为什么还不够？」* 机制（commit→过期→重查）是对的，但「会不会发生」取决于代码模式。**配置危险性 = 机制 × 谁踩在上面**。这是今天最重要的读数。

### 4. 异常处理器网：注册父类 vs 子类

**一句话定义**：`@app.exception_handler` 注册的是一张「平时不出现、异常时跳出来翻译成统一响应」的网；注册哪一级异常类型决定能接住哪些异常。

**为什么存在**：404/405 是 **Starlette 路由器**直接抛的 `starlette.exceptions.HTTPException`，而 `fastapi.HTTPException` 是它的子类。注册子类接不住父类抛出的 404/405——这两个此前绕过所有外壳，成了「三种响应形状」里的第二种。

**怎么用**（`main.py:85-95`）：
```python
from starlette.exceptions import HTTPException as StarletteHTTPException

@app.exception_handler(StarletteHTTPException)
async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=ApiResponse(
            code=exc.status_code * 100,
            message=str(exc.detail),
            data=None,
        ).model_dump(),
    )
```

**底层机制**：`main.py` 一共四个网眼——`AppError`（业务异常家族 401/403/404/409）、`RequestValidationError`（422）、`IntegrityError`（409，唯一约束）、`StarletteHTTPException`（404/405 新加）。接不住的漏给最外层 `ServerErrorMiddleware` 变纯文本 500。**三种响应形状 = 四个网眼 + 一个漏底**。位置在 Starlette 栈的 `ExceptionMiddleware` 层——用户中间件往里一层、路由外面一层。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 注册 `fastapi.HTTPException` | 404/405 漏网，仍是 `{"detail":"Not Found"}` | 注册 `starlette.exceptions.HTTPException` 父类 |
| 2 | 以为 handler 改状态码 | 以为 422 是 handler 给的 | 422 是框架默认，handler 翻译的是**形状** |
| 3 | 认为 handler 在时间轴某一站 | 层序图画成第 2 站 | 它是罩在外面的网，不是站 |

**面试问法**：真题「FastAPI 里怎么做统一错误响应？404 为什么没走进你的 handler？」
30 秒版：**用 `@app.exception_handler` 按异常类型注册。404/405 没进来是因为它们是 Starlette 路由器抛的父类 `HTTPException`，我注册的是 FastAPI 子类——换成注册 starlette 父类就两个都接住了。另外 422 是框架默认码，handler 只是把响应体翻译成统一外壳。**

**追问链**：
- → *「为什么注册父类不会误伤？」* FastAPI 的 HTTPException 是子类，注册父类两者一起接，正是我们要的；且 code 由 `status_code*100` 统一算，形状一致。
- → *「500 为什么不一起接管？」* 方案甲的显式决策——最外层 500 由 ServerErrorMiddleware 兜底并写日志，接管它等于把兜底日志搬走，线上排障瞎眼。保留纯文本 500 是有意为之。
- → *「那前端怎么知道 500 是纯文本？」* 前端 `api()` 只解 JSON 外壳，500 走异常分支——两类形状前端分开处理，这是 envelope 契约的一部分。

### 5. envelope 契约 + 中间件洋葱模型

**一句话定义**：所有 `/api/v1` 的成功响应统一成 `{code, message, data}` 外壳，由「进时不动、回程包壳」的中间件实现。

**为什么存在**：此前成功响应有裸字段、ApiResponse 外壳两种形状，前端 `unwrap()` 兜着，登录还直接读裸 `access_token`——形状不统一导致每加一个接口都可能漏解壳。统一契约后前端一处解壳，形状确定。

**怎么用**（`core/envelope.py` 四条件全满足才包）：
```python
path_ok = request.url.path.startswith("/api/v1")
status_ok = response.status_code < 400
ctype_ok = ctype.startswith("application/json")
# 幂等：body 里 code 和 message 都在 → 原样放行
if not (path_ok and status_ok and ctype_ok):
    return response
...
wrapped = {"code": 0, "message": "ok", "data": body}
```
`main.py:43-44` 注册顺序：`TraceMiddleware` 先、`EnvelopeMiddleware` 后。

**底层机制**：Starlette 中间件是洋葱模型——**后注册的在最外层**。Envelope 后注册 → 在 Trace 外层；请求进来 Envelope 先看见（直接 `call_next` 放行），响应回程 Trace 先写 X-Trace-Id、Envelope 后包壳。四条件各自对应一类豁免契约：health（监控要裸字段）、openapi（Swagger 要原始 schema）、SSE（`text/event-stream` 不是 JSON）、204（无 body）。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 骨架写了没 `add_middleware` | 代码在文件里但不跑，测试红 | 判据是「删掉它测试会不会红」 |
| 2 | `startswith("api/v1")` 少斜杠 | 真实路径 `/api/v1/chat` 永不匹配 | `startswith("/api/v1")` |
| 3 | 包 3xx | 规格是包 2xx | `< 400`（本项目暂无 3xx，埋着的雷） |
| 4 | 包 health/openapi/SSE | 监控/Swagger/流式协议全坏 | 四条件豁免 |

**面试问法**：真题「怎么给所有接口统一加响应外壳，又不影响健康检查和 SSE？」
30 秒版：**写一个 BaseHTTPMiddleware，四个条件全满足才包——路径以 `/api/v1` 开头、状态码 < 400、content-type 是 JSON、且 body 还不是外壳（幂等）。health、openapi、SSE、204 各自有形状契约，天然豁免。中间件进出各跑一次，进时放行、回程包壳。**

**追问链**：
- → *「中间件和异常处理器谁先谁后？」* 从外到内：ServerError → 用户中间件（Trace/Envelope）→ ExceptionMiddleware（handler）→ 路由。handler 产出的外壳响应往回走还会穿过 Envelope，靠幂等护栏不套两层。
- → *「为什么幂等护栏必须有？」* 否则 handler 已经包好的 404 响应再被包一层，前端拿到 `data.data.code`，全站解析崩。
- → *「500 会进 Envelope 吗？」* 不会——500 是纯文本且 status≥400，两个条件都不满足，原样放行。

### 6. 方言差异：SQLite vs MySQL

**一句话定义**：同一个 ORM 写法在不同数据库方言下可能语法不兼容——测试用的 SQLite 能跑，不代表生产的 MySQL 能跑。

**为什么存在**：教材原本提示「MySQL 8.4 支持 `UPDATE ... RETURNING` 吗？先实测」——结果实测打脸：MySQL 8.4 **不支持**，SQLite 3.35+ 支持。若照着 SQLite 测试通过就写进生产，上线即 `ERROR 1064`。

**怎么用**（实测命令，PowerShell）：
```powershell
$env:MYSQL_PWD = "kb_dev_pwd"
& "F:\WorkBuddy\2026-10-20-08-44-29\tools\mysql-8.4.0\bin\mysql.exe" -h 127.0.0.1 -P 3307 -u kb kb_dev -e "UPDATE knowledge_bases SET description='probe' WHERE id='00000000-0000-0000-0000-000000000000' RETURNING id;"
# → ERROR 1064: syntax to use near 'RETURNING id'
```
对不存在的 id 打探针，匹配 0 行、零副作用。

**底层机制**：方言差异来自各数据库对 SQL 标准的支持进度不同。`RETURNING` 是 PostgreSQL/SQLite 的语法，MySQL 8.x 的 `UPDATE` 不支持（INSERT 也不支持，靠 `LAST_INSERT_ID()`）。SQLAlchemy 的 ORM `flush` 能拿到主键是因为它用驱动的特殊机制（`inserted_primary_key`），不是靠 RETURNING。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 看文档/记忆下结论 | 写了生产跑不了的语法 | 用生产方言真库打探针 |
| 2 | 测试方言能跑就当能上线 | SQLite 绿、MySQL 炸 | 方言差异必实测 |

**面试问法**：真题「你怎么保证代码在不同数据库都能跑？」
30 秒版：**不靠记忆靠探针——我项目里就踩过：`UPDATE ... RETURNING` 在 SQLite 3.35+ 能跑，但 MySQL 8.4 直接 `ERROR 1064`。测试方言通过不等于生产方言能用，涉及方言差异的语法我用真库打探针确认。**

**追问链**：
- → *「ORM 怎么拿自增主键，不靠 RETURNING 吗？」* SQLAlchemy 用 DBAPI 的 `lastrowid`/`inserted_primary_key`，屏蔽了方言差异——所以 ORM 层能跨库，手写 Core SQL 才要自己小心。
- → *「你们测试用 SQLite 生产用 MySQL，风险怎么控？」* 方言敏感的语法（RETURNING、JSON 函数、分页 LIMIT 语法）用真库探针 + 关键集成测试走 `KB_TEST_MYSQL=1` 开关。
- → *「local green 不等于对，还有什么类似例子？」* `TestClient(create_app())` 自造 app 绕过 conftest 的 dependency_overrides，本地 .env 指真库就绿、CI 空库就 no such table——绿的来源可能是不该碰的依赖。

### 7. 幂等护栏（防双层壳）

**一句话定义**：包壳前检查 body 里 `code` 和 `message` 是否都在，已在就原样放行，保证壳只包一层。

**为什么存在**：handler 生成的 404/405 响应已经是 ApiResponse 外壳，回程会再穿过 EnvelopeMiddleware；kb create 等成功路径也可能手工包过。没有护栏就会包成 `data.data.code` 双层壳，前端解析全崩。

**怎么用**：`if isinstance(body, dict) and "code" in body and "message" in body: return 原响应`。`test_no_double_envelope` 守这条。

**底层机制**：幂等（idempotent）——同一个操作执行多次和执行一次结果相同。这里靠「检查特征键」判断响应是否已包壳，是一个基于内容特征的幂等实现。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 只检查 `code` 一个键 | 业务 body 恰好有 code 字段被误判 | code + message 两个键都在才算 |
| 2 | 不检查幂等 | 双层壳 data.data.code | 两个键都在则原样放行 |

**面试问法**：真题「统一包壳怎么避免重复包装？」
30 秒版：**做幂等——包之前检查 body 里 code 和 message 两个特征键是否都在，在就说明已经是外壳，原样放行。只查一个键不够，业务数据里可能有同名字段。**

**追问链**：
- → *「为什么两个键不是三个？」* code+message 是 ApiResponse 的最小特征对，data 可以是 null 也可能业务数据就叫 data，不适合当判据。
- → *「handler 的响应和中间件的包壳会打架吗？」* 不会——handler 包好的响应回程穿过 Envelope，被幂等护栏识别并放行。这正是「两个新增件在一条回程路上靠护栏不打架」。
- → *「这算什么设计模式？」* 幂等是横切关注点的自我保护；类似思想在消息队列的 exactly-once、REST 的 PUT 方法里都出现。

### 8. 测试契约与假绿

**一句话定义**：测试断言必须与实际响应契约同步；「测试绿」不等于「契约对」，兜底代码可能掩盖形状变化。

**为什么存在**：envelope 统一后，19 条测试的裸字段断言（`["total"]`、`["sources"]`、`["access_token"]`）全红——这批红是**契约变更的正确反馈**，不是 bug。迁移归我（pytest 样板分工）。同时发现 `test_kb_updated_at.py:42`、`test_kb_patch_null.py:24,48` 用 `body.get("data", body)` 兜两种形状，envelope 后照样绿——**假绿**。

**怎么用**：所有裸字段断言改成读 `["data"]` 后再取字段；新增 8 条 envelope 测试（3 验收 + 5 护栏）；每处修复配一次故意破坏验证。

**底层机制**：`.get("data", body)` 在响应是裸 dict 时返回 body 本身、是外壳时返回 data——两种形状都能取到字段，所以测试对形状变化**不敏感**。这种「防御性兼容」在生产代码里是优点，在测试里是缺陷：测试本该锁定契约形状，兜底等于放弃了这道检查。

**易错点**：

| # | 坑 | 症状 | 正解 |
|---|---|---|---|
| 1 | 测试里写 `.get("data", body)` 兜底 | 形状变了测试照样绿 | 测试断言锁定单一形状 |
| 2 | 改完不跑故意破坏 | 修了个寂寞，测试红可能来自别处 | 每处修复配一次变异验证 |
| 3 | 迁移只改红的那几条 | 其他文件的潜在裸读漏掉 | grep 全量 `.json()` 盘点 |

**面试问法**：真题「你怎么保证测试真的能挡住回归？」
30 秒版：**靠故意破坏——每加一个判据就手动删掉它，看对应测试会不会红。今天我删 rowcount 检查测试红了、删中间件注册 chat 包壳测试红了、删 handler 404/405 测试红了，三处都验证过敏感性。另外测试里绝不能写 `body.get("data", body)` 这种兜底，它会掩盖契约变化造成假绿。**

**追问链**：
- → *「假绿怎么发现？」* 全量 grep `.json()` 读点，对照契约逐条看有没有兜底或形状假设；envelope 变更后专门排查这类「两种形状都能过」的断言。
- → *「为什么故意破坏这么重要？」* 判据必须来自数据——测试绿本身不能证明判据有效，得证明「删掉判据测试会红」。这是变异测试的手动版。
- → *「覆盖率 97% 还用查这些吗？」* 覆盖率只说明代码被执行，不说明断言锁定了正确行为——今天 97.31% 覆盖下照样藏着假绿和死代码（rowcount 检查曾是不可达的）。

---

## 三、30 秒答案集（10–15 条，合上文档能背）

1. **rowcount 防什么**：防「行没了」（TOCTOU），判据来自数据库返回值，不来自「没报错」。
2. **丢失更新怎么防**：基于当前值的修改推到 SQL 表达式 `col=col+1` 或乐观锁版本列，Python 内存只管新增数据。
3. **flush vs commit**：flush 发 SQL、拿主键、事务未提交；commit 让数据对其他连接可见且不可回滚。
4. **commit 在哪层**：service——事务边界 = 业务规则边界，规则在哪层边界在哪层。
5. **identity map**：session 一级缓存，同主键对象只装一次；re-select 要 `populate_existing=True` 才能拿到新值。
6. **expire_on_commit=False 的真相**：本项目全链路用 `to_row()` 快照，这个开关是空开关——实测改 True 全绿（机制对≠命中面对）。
7. **快照 vs 活对象**：`to_row()` 拍平那一刻的字段拷贝，不随 ORM 对象变化；`doc_service.py:53` 必须手工盖终态。
8. **显式 UPDATE 的坑**：绕过 `onupdate`，`updated_at` 要在 `values()` 里显式带。
9. **MySQL 支持 UPDATE RETURNING 吗**：8.4 不支持（实测 ERROR 1064），SQLite 3.35+ 支持——方言差异必实测。
10. **404 为什么绕过 handler**：它是 Starlette 路由器抛的父类 HTTPException，注册 fastapi 子类接不住，要注册 starlette 父类。
11. **422 是谁给的**：框架默认给的；handler 翻译的是响应体形状（统一外壳），不是状态码。
12. **envelope 四条件**：`/api/v1` 前缀 + status<400 + JSON content-type + 非已有外壳（幂等）。
13. **豁免项**：health / openapi / SSE / 204——各有自己的形状契约。
14. **中间件注册顺序**：Trace 先、Envelope 后；后注册的在最外层，进时放行、回程包壳。
15. **幂等护栏**：`code`+`message` 都在则原样放行，防双层壳 `data.data.code`。

---

## 四、白板手写靶（3 个，只放代码/表格）

**靶 1：显式 UPDATE + rowcount + re-select 完整形状**（最容易错：`values()` 漏 `updated_at`、re-select 漏 `populate_existing`）
```python
stmt = (
    update(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    .values(**payload, updated_at=datetime.now(UTC))
    .execution_options(synchronize_session=False)
)
result = cast("CursorResult[Any]", self.session.execute(stmt))
if result.rowcount == 0:
    raise NotFoundError(f"kb {kb_id} not found")
self.session.flush()
row = self.session.scalars(
    select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    .execution_options(populate_existing=True)
).one()
return row.to_row()
```

**靶 2：StarletteHTTPException handler**（最容易错：`from fastapi import HTTPException`——必须是 starlette 父类）
```python
@app.exception_handler(StarletteHTTPException)
async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=ApiResponse(
            code=exc.status_code * 100, message=str(exc.detail), data=None,
        ).model_dump(),
    )
```

**靶 3：两种竞态时间轴**（最容易错：形态二「零症状」被漏掉，只答炸响的那种）

| 形态 | 时间轴 | 结果 |
|---|---|---|
| 一（炸响） | A读→B删→A写（UPDATE 0 行） | `StaleDataError` |
| 二（静默） | A读5/B读5→A写6→B写6 | 计数 5→6，A 的增量被抹掉 |

---

## 五、踩坑实录（当天真踩的）

| 坑 | 现象 | 教训 |
|---|---|---|
| `update` 开头留 `session.get + return None` | 「改已删行」测试红，但病因是 get 挡住、rowcount 成死代码；红两次才定位 | 测试红的位置 ≠ 病因位置；判据要能走到 |
| 中间件骨架填对但没 `add_middleware` | chat 包壳测试红，代码在文件里却没注册到 app | 判据是「删掉它测试会不会红」，不是「代码在不在」 |
| `startswith("api/v1")` 少开头的 `/` | 真实路径 `/api/v1/chat` 永不匹配 | 先看真实数据的第一个字符 |
| 填 `"message"` 时 IDE 自动导入 `from email import message` | ruff F401 + 逻辑无用 import | IDE 自动导入要当场核对 |
| `body_iterator` 静态类型 `str\|bytes\|memoryview` | mypy 报类型错 | cast 成 StreamingResponse + 归一成 bytes |

---

## 六、可以讲成故事的三段

**第一段：rowcount 检查的「死代码」。**
背景：债③要把 `kb_repo.update` 改成显式 UPDATE + rowcount 判 404。我以为写完就对了，测试却红在「改已删行」——实际是 update 开头的 `session.get + return None` 把请求挡住了，rowcount 检查根本走不到。修掉 get 后测试才真正去测 rowcount。**反转：测试红的位置不是病因的位置**。教训：判据必须先能走到，再谈它对不对。

**第二段：中间件「装了等于没装」。**
背景：债⑦要加 EnvelopeMiddleware 包壳。我照骨架填完五个空，chat 包壳测试还是红。我以为是包壳逻辑写错——实际是**忘了 `add_middleware` 注册**，代码在文件里但从没挂到 app 上；顺带 `startswith("api/v1")` 还少了开头的斜杠。**反转：代码写对 ≠ 代码在跑**。教训：判断一个组件有没有生效，做一次故意破坏——删掉它测试会不会红。

**第三段：`expire_on_commit` 的「机制对但命中面错」。**
背景：教材问「改成 True 会怎样」，我推理「commit 后属性过期→出参校验要重新 SELECT」，机制完全对。我实测了——改 `db.py:9` → 全量 116 passed / 4 skipped / **全绿**。**反转：机制对，但本项目一行都不会出问题**，因为全链路用 `to_row()` 快照，commit 后只剩 close。教训：**配置危险性 = 机制 × 谁踩在上面**；推理给出机制，实测才给出命中面。

---

## 七、能力画像与下日衔接

**强项 2 条（带证据）**：
- 走读日 16 步时间轴闭卷主干 9 块全对，且能自己把「依赖树 + `_check`/`get_current_user`」串进去——W8-D6 出过红的依赖解析顺序，这次是真清了。
- 显式 UPDATE 三个坑（onupdate 绕过 / identity map / RETURNING 方言差异）全部口头答出，两个亲手实测（ERROR 1064 探针 + 死代码定位）——机制层面已经能自己推导。

**待补 2 条（哪一句说不准）**：
- 「EnvelopeMiddleware 和 handler 在回程路上怎么不打架」——今天巡检没主动说出「幂等护栏」，补这句：handler 包好的 404 响应回程穿过 Envelope，靠 `code`+`message` 双键识别放行，不套 `data.data.code`。
- 「HTTPException handler 的位置」——答「在中间层的下一层」方向对，但精确说法是 Starlette 栈的 `ExceptionMiddleware` 层（用户中间件往里一层、路由外一层）；面试要用这个层级语言。

**下日预告（D2 asyncio，预告坑不预告内容）**：
- `gather` 的坑：写成 `[await coro() for ...]` 是串行，`gather(*[coro() ...])` 才并发——同样几行代码耗时差一个数量级，实验里会撞。
- 「协程不是函数」：直接调用 `async def` 得到 coroutine 对象、啥也没执行，必须 `await` 或交给事件循环——第一次写实验十有八九踩。
- 超时控制：`wait_for` 超时后协程被取消，`CancelledError` 要不要吞掉是判断题，别习惯性 try/except 全吞。
