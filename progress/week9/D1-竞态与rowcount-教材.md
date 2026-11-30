# D1 教材 · 竞态与 rowcount：当两个请求同时改一行（清债日：债③⑦）

> 位置：W9-D1，全天清债不开新内容。债③（竞态 rowcount 化）+ 债⑦（envelope 统一）。
> 本篇所有"实测读数"均来自 2026-11-29 在本项目 venv（Python 3.11 + SQLAlchemy 2.0 + sqlite）跑出的真数据，不是推理。

## 本篇分级总表

| 节 | 主题 | 级别 |
|---|---|---|
| §零 | 主线时间轴 | A |
| §一 | 场景：两个请求同时改一行，会发生什么 | A |
| §二 | 竞态的两种形态（实测：StaleDataError / 丢失更新） | A |
| §三 | 机制：ORM 为什么会炸、为什么会哑 | A |
| §四 | 修法：显式 UPDATE + rowcount（债③的完整原理） | A |
| §五 | 反场景：什么时候不需要 rowcount 化 | A |
| §六 | 债⑦ envelope 决策清单 | B |
| §七 | 易错点表 | A |
| §八 | 命令速查 | B |
| §九 | 面试问法（30 秒版 + 追问链三层） | A |
| §十 | 动手任务（债③⑦验收标准） | A |
| §十一 | 业务链条三问 | A |
| §十二 | 闭卷自测 | A |

---

## §零 主线时间轴（A）

```
W7 你学会了"把数据放进 MySQL"（flush / commit / 事务边界）
W8 你学会了"每个请求验人 + 每个入口查库"（鉴权链）
W9-D1 你要学会最后一块拼图："**两个请求同时到，谁说了算**"
─────────────────────────────────────────────────────
分界线：W7/W8 的所有结论都假设"一次只有一个请求在改数据"。
从今天起，你的代码要在脑子里同时跑两遍——并发思维从这里开始。
```

在线上位置：这一节的知识活在**每一个 UPDATE 语句的 WHERE 后面**。它不在某个文件里，它是所有 repo 方法的一条隐形契约：**我写的这条 UPDATE，在别人同时也在写的时候，行为是什么？**

---

## §一 场景：两个请求同时改一行（A）

先看具体的人，不是概念：

> **场景**：小 A 和小 B 是同一个团队的两个管理员。14:00:00.000，小 A 打开 KB「机器学习入门」的编辑页；14:00:00.050，小 B 也打开了它——两人看到的描述都是旧版。
> 14:00:05，小 A 把描述改成「深度学习专题」点保存；14:00:06，小 B 把描述改成「 NLP 专题」点保存。
> **14:00:06.001 之后，数据库里的描述是什么？**
>
> 答案是「NLP 专题」——小 B 看到的旧版、写的改动，**把小 A 的新版整个盖掉了**。小 A 的保存成功了（200），但从这一刻起他的改动**在库里不存在**。没有报错、没有日志、页面显示正常。这就是**丢失更新（lost update）**：两个人基于同一份旧值各写各的，后写的把先写的静默抹掉。
>
> 如果你是攻击者视角，这更糟：这叫**TOCTOU（Time-Of-Check To Time-Of-Use，检查时与使用时不一致）**。`get_or_403` 检查了"这库是你的"，检查完到 UPDATE 落库之间隔了几十毫秒——如果另一个请求在这几十毫秒里把这个库**删了**，你的 UPDATE 打在一行不存在的数据上。会发生什么？两种可能，§二 实测给你看。

**反场景（什么时候这个疼不存在）**：如果小 A 和小 B 改的是**不同的行**（各自的 KB），上面所有分析都不存在——不同行没有写冲突。竞态疼的永远是"**两个人碰同一行**"。个人项目里两个人碰同一行的概率低，所以单机 demo 从来不炸；**面试官问并发，问的就是"用户多了之后你的代码哪一行先塌"**。

---

## §二 竞态的两种形态（A，实测）

竞态只有两种结局，我用 20 行脚本在本项目环境实测过（sqlite，SQLAlchemy 2.0，两个独立 Session）：

**形态一：炸得响——`StaleDataError`（B 删 A 改）**

```python
a = s1.get(Item, item_id)      # A 读到这行存在
b = s2.get(Item, item_id)      # B 也读到它
s2.delete(b); s2.commit()      # B 把它删了
a.name = "renamed"
s1.flush()                     # A 现在才写
```

> **实测读数**：`StaleDataError: UPDATE statement on table 'items' expected to update 1 row(s); 0 were matched.`

ORM 的 UPDATE 以主键为 WHERE，预期改 1 行，数据库回报"0 行被改"。ORM 发现"我以为存在的行没了"，**主动抛异常拒绝装傻**。

**形态二：哑巴亏——丢失更新（A 改 B 改）**

```python
a.name = "A-writes"
b.name = "B-writes"
s2.flush(); s2.commit()        # B 先提交
s1.flush(); s1.commit()        # A 后提交
```

> **实测读数**：`final name = A-writes`——B 的改动被 A **静默覆盖**，全程零异常。

**两种形态的危险度排名和直觉相反**：形态一炸出来你当天就修；形态二**不炸**，它把 bug 留给三个月后的数据对账。**响的故障是礼物，哑的故障是债。** 债③要修的主要是形态一（API 500→正确语义），但顺手要防形态二（这就是 W8 已落的 `incr_doc_count` 用 SQL 表达式的原因——同一场战争早就打赢过一次）。

---

## §三 机制：ORM 为什么会炸、为什么会哑（A）

要理解两个行为，先看 ORM 的 flush 到底干了什么。

**ORM 的 UPDATE 语句长什么样**：`s1.flush()` 时，SQLAlchemy 把 `setattr` 的变更翻译成：

```sql
UPDATE items SET name='renamed' WHERE items.id = 'xxx'
```

注意 WHERE——**只有主键，没有版本、没有旧值比对**。ORM 的假设是：**"我 flush 的时候，这行应该还在"**（因为它 get 的时候在）。

**形态一为什么会炸**：flush 发出 UPDATE 后，ORM 会检查驱动返回的**匹配行数**（matched rowcount）。预期 1，实际 0——假设破产。SQLAlchemy 在 `supports_sane_rowcount` 的驱动上（sqlite、MySQL 驱动都支持）主动抛 `StaleDataError`。**炸是 ORM 的诚实：它不肯假装成功。**

**形态二为什么哑**：A、B 两条 UPDATE 都成功匹配了 1 行——**行一直都在**，只是值被换了两遍。ORM 的"匹配行数"检查抓不到"值被别人先改了"这种事，因为它**根本不知道你读到的旧值是什么**。匹配行数只能证明"行存在"，不能证明"行没被别人动过"。

这就是为什么这两个问题要**两种不同的药**：

| 形态 | 病 | 药 |
|---|---|---|
| B 删 A 改（0 行匹配） | ORM 假设破产 → StaleDataError → 500 | 债③：显式 UPDATE + 自己查 rowcount，0 行 → 404 |
| A 改 B 改（静默覆盖） | 无版本比对 → 丢失更新 | SQL 表达式（计数类，已落）/ 乐观锁版本号（本项目暂无场景） |

---

## §四 修法：显式 UPDATE + rowcount（A，债③的完整原理）

**核心思想一句话：把"ORM 替我假设行还在"换成"数据库亲自告诉我改了几行"。**

目标代码的形状（`kb_repo.update` 改造方向，不是让你照抄）：

```python
stmt = (
    update(KnowledgeBase)
    .where(KnowledgeBase.id == kb_id)
    .values(**payload)
    .execution_options(synchronize_session=False)
)
result = self.session.execute(stmt)
if result.rowcount == 0:
    raise NotFoundError(f"kb {kb_id} not found")
```

逐块拆解为什么每一处都是必要的：

1. **`update(...).where(...)` 显式语句**——不再 get 对象、不再 setattr。SQL 在**执行那一刻**由数据库决定命中几行，这个决策发生在服务端、原子完成。对比 ORM 的三段式（get→内存改→flush 写），显式 UPDATE 把"检查"和"使用"合并成一个原子操作——**这就是 TOCTOU 的解法**：不给"检查完到使用前"留窗口。
2. **`rowcount == 0 → 404`**——`rowcount` 是"数据库说我真改了几行"（**判据来自返回值，不来自"没报错"**，2026-11-19 你亲手抓过 pytest-cov 假绿的同一个道理）。0 行 = 行不存在（或 id 错），业务语义是 404，不是 500。
3. **`synchronize_session=False`**——告诉 ORM："这次 UPDATE 别费劲同步内存里的对象"。不写它，SQLAlchemy 可能试图把 session 里缓存的对象同步成新值（默认策略 `"auto"` 会额外评估），既慢又可能引发意外的过期同步。显式 UPDATE 路径里内存对象本来就不该再信，关掉同步是表态。
4. **commit 仍在 service**——repo 只发 SQL + 读 rowcount，事务边界不动（W7 的规则在这里原封不动）。

**和 `incr_doc_count` 的血缘**：`kb_repo.py:94-104` 早就用了这套形状（显式 UPDATE + rowcount==0 → NotFoundError + SQL 表达式防丢失更新）。债③本质上是**把 count 那次已经打赢的战役，在 update 上再打一遍**。这也是为什么我说本周是"并发思维"的开周：你项目里已经有一处正确答案，这次是把它变成普遍模式。

---

## §五 反场景：什么时候不需要 rowcount 化（A）

技术上"显式 UPDATE + rowcount"更稳，但它不是免费午餐，三种情况可以不修：

1. **改的行不可能被别人删**：比如"用户改自己的 profile"，行随用户存在，删除走同一套鉴权，竞态窗口没有攻击面。修不修都行。
2. **丢失更新无后果**：两个管理员改描述，后者覆盖前者——业务上"最后写入获胜"本来就是可接受语义。**真正不能接受的覆盖是有计数语义的**（doc_count、库存、余额）——那类必须 SQL 表达式，没得商量。
3. **原型期、单用户**：能跑就行，别过度设计。但**面试项目不属于此类**——你的项目要经得起"并发下哪行先塌"的追问。

**本项目为什么 update 值得修**：它有 API 500 的真实症状（形态一实测可复现），修复有测试可判——**有判据的债才值得修，判不出来对错的修复是装修**。

---

## §六 债⑦ envelope 决策清单（B）

债⑦的难点不是代码，是**动手前的范围决策**。三步定案：

1. **列出全部形状**（2026-11-26 TestClient 实测过）：① `AppError`/422/409 → `ApiResponse` 外壳 ✅；② 404/405 → `{"detail":"Not Found"}`；③ 未捕获 → 纯文本 `Internal Server Error`；④ 成功路径 → 有的裸数据有的带壳。
2. **定统一范围**（二选一，写进实测记录）：
   - **方案甲（推荐）**：只收编 ②（给 `HTTPException` 注册 handler 翻成外壳）+ 成功路径统一过 `response_model` 包壳；③ 保留纯文本——接管最外层会失去 `ServerErrorMiddleware` 的兜底日志，得不偿失（取舍见 `week8/总结/巡检W6-中间件异常顺序-判卷.md` 靶 3）。
   - **方案乙**：连同 ③ 一起接管。前端 `res.json()` 永远不炸，代价是 500 时要看日志才能知道发生了什么。
3. **实现约束**：用统一机制（注册 handler / 响应模型），**禁止在 12 个 handler 里手工包**——那是复制粘贴，下一周就会有人漏一处。

**验收锚点**（来自作战单）：统一后前端 `unwrap()` 退化为恒等或删除；所有 API 测试过；演示页面一键跑通。

---

## §七 易错点表（A）

| 易错点 | 错误做法 | 正确做法 | 后果 |
|---|---|---|---|
| rowcount 判空写反 | `if result.rowcount:` 抛 404 | `if result.rowcount == 0:` 抛 404 | 改成功反而 404 |
| 漏 `synchronize_session=False` | 裸 `session.execute(update(...))` | 显式关同步 | 多余的内存同步开销，偶发意外过期 |
| rowcount 当成"改了几行"就信 | 拿 rowcount 做业务计数 | 它只回答"命中几行"，计数语义用 `SELECT COUNT` 或 SQL 表达式 | 静默错账 |
| 修完不故意破坏 | 跑绿就交 | 删掉 rowcount 检查 → "改已删行"测试必须红 | 修了个寂寞 |
| 把 commit 挪进 repo | `update()` 里顺手 `self.session.commit()` | commit 留在 service | 事务边界被 repo 劫持，组合操作没法整体回滚 |
| envelope 手工包 | 每个 handler 里 `ApiResponse(...)` 重复 | 注册 handler / 统一响应模型 | 12 处复制，漏一处形状又分裂 |
| 接管 500 以为赚了 | 全部异常翻成外壳 | 保留 ServerErrorMiddleware 纯文本 + 日志 | 丢兜底日志，线上排查瞎眼 |

---

## §八 命令速查（B）

```powershell
# Windows PowerShell（本机 PyCharm 终端）

# 门禁（唯一入口，不分步跑 mypy）
& .\.venv\Scripts\python.exe scripts\check.py

# 变异验证：临时注释 rowcount 检查后，只跑相关测试
& .\.venv\Scripts\python.exe -m pytest tests/test_kb_api.py -q --no-cov

# 找项目里所有还在用 setattr 改行的位置（债③波及面盘点）
Select-String -Path kb-service\src\kb_service\repositories\*.py -Pattern "setattr"

# 找三种响应形状的注册点（债⑦动面盘点）
Select-String -Path kb-service\src\kb_service\main.py -Pattern "exception_handler"
```

```bash
# Git Bash / Linux（CI 侧）
uv run python scripts/check.py
grep -rn "setattr" kb-service/src/kb_service/repositories/
```

---

## §九 面试问法（A）

**30 秒版**：
> "我的项目里所有 update 都走显式 UPDATE 语句加 rowcount 检查——因为 ORM 的 setattr 加 flush 是'读内存状态再写'，和数据库的真实状态之间有竞态窗口：行被并发删掉时会抛 StaleDataError 变 500，行被并发改掉时会静默丢失更新。显式 UPDATE 把检查和使用合并成数据库端的一次原子操作，rowcount 等于零就返回 404，判据来自数据库的返回值，不来自'没报错'。"

**追问链三层**：

- **一层（机制）**：StaleDataError 是谁抛的？——ORM flush 后检查驱动返回的匹配行数，预期 1 实际 0 时抛。它证明"ORM 的内存假设和库不一致"。
- **二层（边界/故障）**：rowcount 检查能防丢失更新吗？——**不能**。它只能发现"行没了"，发现不了"值被别人先改了"。防丢失更新靠 SQL 表达式（计数类）或乐观锁版本号（通用）。两者别混为一谈——这是最常见的追问陷阱。
- **三层（场景落地）**：什么场景必须上乐观锁？——"最后写入获胜"可接受时不加（改描述）；有计数/余额语义、或编辑冲突业务上不可接受时（工单系统两人同时改状态机）必须加，MySQL 里加 `version` 列，UPDATE 带 `WHERE version = 旧值`，rowcount 为零说明被人抢先，返回 409 让用户刷新重试。我项目现在只有计数类场景，用了 SQL 表达式这条最便宜的方案——**按场景选最便宜的够用药，不背最贵的方案**。

---

## §十 动手任务（A）

交付物清单 + 验收标准（判什么不给怎么写；卡 10 分钟 → 提示一层 → 还卡 → 翋教材对应节）：

### 任务 1：债③ rowcount 化（45min）

- [ ] `kb_repo.update` 改为显式 UPDATE + rowcount 检查（0 → `NotFoundError`）
- [ ] update 相关测试全绿；PATCH 回显的 `updated_at` 与库一致（债④ 顺带验证）
- [ ] 口头回答三个坑：① 显式 Core UPDATE **绕过 onupdate**——`updated_at` 必须在 `values()` 里显式带上，否则库里也不更新；② re-select 会被 **identity map** 挡住（`get_or_403` 已把旧对象装进缓存），必须 `populate_existing=True` 或先 `expire`；③ `UPDATE ... RETURNING` 在 MySQL 上**不存在**——实测（2026-11-30，MySQL 8.4.0 @3307）：报 `ERROR 1064`；SQLite 3.35+ 支持，但**测试方言能跑 ≠ 生产方言能跑**
- [ ] **故意破坏**：删掉 rowcount 检查 → 新增"改已删行"的测试必须红
- [ ] 口头回答：这为什么能消灭 StaleDataError？（§四 第 1 条那句话）

<details><summary>提示一层（卡 10 分钟再看）</summary>

模板就在你自己项目里：`kb_repo.py:94-104` 的 `incr_doc_count`——同形状抄语义，别抄成 `doc_count + delta`。`payload` 来自 `data.model_dump(exclude_unset=True)`（债② 的成果，别弄丢）。

</details>

### 任务 2：债⑦ envelope 统一（60min）

- [ ] 先在实测记录里写范围决策（§六 方案甲/乙二选一 + 理由）
- [ ] ② 类（HTTPException 404/405）统一翻成 `ApiResponse` 外壳
- [ ] 成功路径统一包壳（统一机制，不许逐 handler 手工包）
- [ ] 前端 `unwrap()` 退化或删除；演示页一键跑通
- [ ] **故意破坏**：删掉新注册的 handler → 对应测试必须红

<details><summary>提示一层（卡 10 分钟再看）</summary>

注册点在 `main.py`（已有两个 handler 的写法可对照：`AppError` 和 `RequestValidationError`）；`HTTPException` 从 `fastapi` 导入，注意 Starlette 默认 404 是 `HTTPException` 的子类路径。别动 `ServerErrorMiddleware` 那层（方案甲）。

</details>

### 交付物

1. 两笔 diff（都经故意破坏验证）；
2. `progress/week9/D1-实测记录.md`：每笔记"改了什么文件:行号 + 变异验证读数"；
3. 门禁全绿（`check.py`）。

**判据一句话**：每笔修复删掉，哪个测试会红？答不出 = 修了个寂寞。

---

## §十一 业务链条三问（A）

1. **哪个用户可见行为**：两个管理员并发操作同一个 KB——A 保存后 B 删除，A 的下一次保存**不再 500**，收到 404"知识库不存在"；两个管理员并发保存描述，**结果可预期**（最后写入获胜，而不是随 flush 时序随机）；前端拿到的**所有响应同一种外壳**，`unwrap()` 从"兜三种形状"变成恒等函数。
2. **不做会怎样**：并发删+改 → 500 随机出现（用户看到"服务器坏了"，重试还坏）；并发改 → 改动静默消失（用户"明明保存成功了"，内容却回退，客服查无此 bug）；前端对三种错误形状各写一套解析，漏一种就白屏。
3. **可复现指标**：形态一 StaleDataError 与形态二丢失更新均已实测复现（§二 读数）；修复判据 = "改已删行"测试红/绿切换 + 双 session 并发探针；**压测级的并发指标（QPS/p99）本项目暂无真实负载，标注"待 W9-D5 locust 场景补"——不许编百分比**。

---

## §十二 闭卷自测（A）

先答后翻。判据："AI 写错了我能看出来吗。"

**Q1**：ORM 的 `setattr + flush` 和显式 `update().where()`，在"行被并发删除"这个场景下行为分别是什么？

<details><summary>答案</summary>

ORM：flush 发 `UPDATE ... WHERE pk=x`，匹配 0 行，ORM 检查 rowcount 发现假设破产 → 抛 `StaleDataError` → API 500。
显式 UPDATE：不经过内存对象，SQL 执行那一刻由数据库判定命中行数；`rowcount == 0` → 自己抛 `NotFoundError` → 404。
区别的本质：前者"检查在先、使用在后"（TOCTOU 窗口），后者"检查和使用合并为数据库端原子操作"。

</details>

**Q2**：rowcount 检查能不能防止"A 改 B 改"的丢失更新？为什么？

<details><summary>答案</summary>

不能。rowcount 只回答"命中几行"，两条 UPDATE 各自命中 1 行（行一直都在），检查全过，但值被覆盖。防丢失更新两条路：计数语义用 SQL 表达式 `col = col + delta`（已在 `incr_doc_count` 落地）；通用场景用乐观锁 version 列。rowcount 防的是"行没了"，不是"值变了"。

</details>

**Q3**：`synchronize_session=False` 是干什么的？不写会怎样？

<details><summary>答案</summary>

告诉 ORM 这条显式 UPDATE 不要回头同步 session 里缓存的内存对象。不写则按默认策略评估并同步缓存对象——多余开销，且在 ORM 缓存和真实行之间制造新的不一致机会。显式 UPDATE 路径的原则：内存对象本来就不该再信。

</details>

**Q4**：债⑦ 为什么推荐保留 500 的纯文本响应，不全部翻成外壳？

<details><summary>答案</summary>

接管最外层等于把 `ServerErrorMiddleware` 的兜底职责搬走：500 时客户端拿到的外壳看不出服务端发生了什么，排障全靠日志。保留纯文本 500 + 日志是"对用户静默、对排障诚实"的取舍（详见 W6 中间件巡检判卷靶 3）。

</details>

**Q5**：`incr_doc_count` 为什么用 `doc_count = doc_count + 1` 而不 `obj.doc_count += 1`？和今天的债③是什么关系？

<details><summary>答案</summary>

`+=` 是"读→算→写"三步，两个并发请求都读到 5 都写 6，丢失更新；SQL 表达式在数据库内一次完成，行锁下排队执行。和债③同一场战争：债③防"行没了"（rowcount），这条防"值被覆盖"（表达式）——**同一行数据的两个并发面，两种药**。

</details>
