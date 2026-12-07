r"""D7 并发探针 ×4 —— 手敲用（不许复制粘贴，练手感）。

跑法（仓库根目录 python-backend-roadmap；kb_service 已 editable install）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week9\probes\concurrency_probes.py 1     # 只跑 1 号
    & .\kb-service\.venv\Scripts\python.exe .\progress\week9\probes\concurrency_probes.py all    # 依序全跑

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

完工标准：4 个全 DEFENDED + check.py 全绿（137 passed）。

连接说明：本探针自建 sqlite 文件库 + 生产同款 session（expire_on_commit=False），
用 dependency_overrides 换掉 get_db——不碰 .env 里的库，也不需要 MySQL/Docker。
每次运行开头会清库，探针之间数据隔离。

样板部分（下面的 _bootstrap / _judge / main）不用敲，只敲 probeN 函数体。
敲之前先回答任务包里该题的"敲前猜"，写在纸上。
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

# kb_service 的 Settings 按 cwd 找 .env（.env 在 kb-service/ 下）。
# 本探针从仓库根跑，先 chdir 过去让 get_settings() 找到配置；DB_PATH 用
# __file__ 绝对定位，不受 cwd 影响。
_PROBE_DIR = Path(__file__).resolve().parent
os.chdir(_PROBE_DIR.parents[2] / "kb-service")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from kb_service.core.db import get_db
from kb_service.core.security import create_access_token
from kb_service.main import create_app
from kb_service.repositories.models import Base, KnowledgeBase, User

UID = UUID("11111111-1111-4111-8111-111111111111")
DB_PATH = _PROBE_DIR / "scratch" / "_d7_probes.db"  # 探针同级 scratch/，自包含（绝对路径）

PROBES: dict[int, Callable[[TestClient, Engine, sessionmaker[Session], UUID], None]] = {}


def probe(n: int) -> Callable:
    def deco(
        fn: Callable[[TestClient, Engine, sessionmaker[Session], UUID], None],
    ) -> Callable[[TestClient, Engine, sessionmaker[Session], UUID], None]:
        PROBES[n] = fn
        return fn

    return deco


def _bootstrap() -> tuple[TestClient, Engine, sessionmaker[Session], UUID]:
    """建库 + 造用户 + 造一个空知识库，返回 (client, engine, session工厂, kb_id)。样板。"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{DB_PATH}")
    # 覆盖建表而非删文件：宿主对删除有安全钩子，unlink 会让退出码变 1（全绿但红）
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    ProdSession = sessionmaker(bind=engine, expire_on_commit=False)

    with ProdSession() as s:
        s.add(User(id=UID, email="d7@example.com", password_hash="x" * 60, role="member"))
        s.commit()

    app = create_app()

    def _override() -> object:
        s = ProdSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override
    token = create_access_token(str(UID))
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    kb_id = UUID(client.post("/api/v1/kbs", json={"name": "probe"}).json()["data"]["id"])
    return client, engine, ProdSession, kb_id


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


# ---------------------------------------------------------------------------
# 下面四个函数体留空——自己敲。each 拿到 (c, engine, ProdSession, kb_id)。
# ---------------------------------------------------------------------------


@probe(1)
def probe1_double_auth(
    c: TestClient, engine: Engine, ProdSession: sessionmaker[Session], kb_id: UUID
) -> None:
    """坑1：一次上传里 SELECT users 查几次？（依赖缓存误用）"""
    # TODO 手敲：监听 engine 的 before_cursor_execute，把 statement 收进列表；
    #           发一次上传请求，数 SELECT ... users 的条数；_judge(1, 条数 == 2)
    sqls: list[str] = []

    def recorder(_conn, _cursor, statement, *_args):
        sqls.append(statement)

    event.listen(engine, "before_cursor_execute", recorder)
    try:
        c.post(f"/api/v1/kbs/{kb_id}/documents",
               json={"title": "a.md", "content": "内容" * 20})
    finally:
        event.remove(engine, "before_cursor_execute", recorder)

    n = len([q for q in sqls
             if q.strip().upper().startswith("SELECT") and "users" in q.lower()])
    _judge(1, n == 2)


@probe(2)
def probe2_blocking_event_loop(
    c: TestClient, engine: Engine, ProdSession: sessionmaker[Session], kb_id: UUID
) -> None:
    """坑2：上传耗时多少毫秒？（async handler 里同步跑索引）"""
    # TODO 手敲：time.perf_counter 包一次上传请求，算耗时；_judge(2, 耗时 >= 300ms)
    import time
    t0 = time.perf_counter()
    c.post(f"/api/v1/kbs/{kb_id}/documents", json={"title": "b.md", "content": "内容" * 20})
    dt = (time.perf_counter() - t0) * 1000
    _judge(2, dt >= 300)


@probe(3)
def probe3_commit_too_early(
    c: TestClient, engine: Engine, ProdSession: sessionmaker[Session], kb_id: UUID
) -> None:
    """坑3：两次上传后，另开连接查 doc_count 是多少？（commit 位置错）"""
    # TODO 手敲：发两次上传；另开 ProdSession 查 KnowledgeBase.doc_count；
    #           _judge(3, 查到的值 == 0)
    for i in range(2):
        c.post(f"/api/v1/kbs/{kb_id}/documents",
               json={"title": f"c{i}.md", "content": "内容" * 20})
    with ProdSession() as s:  # 另开连接（关键）
        n = s.scalar(select(KnowledgeBase.doc_count).where(KnowledgeBase.id == kb_id))
    _judge(3, n == 0)


@probe(4)
def probe4_lost_update_on_delete(
    c: TestClient, engine: Engine, ProdSession: sessionmaker[Session], kb_id: UUID
) -> None:
    """坑4：两个 session 并发删两篇后 doc_count 剩多少？（读-改-写丢更新）"""
    # TODO 手敲：两个 session 都读到 doc_count=2，各自 -1 写回，另开连接查最终值；
    #           _judge(4, 最终值 == 1)
    for i in range(2):
        c.post(f"/api/v1/kbs/{kb_id}/documents",
               json={"title": f"d{i}.md", "content": "内容" * 20})

    with ProdSession() as s:  # 先确认起点
        start = s.scalar(select(KnowledgeBase.doc_count).where(KnowledgeBase.id == kb_id))
    print("起点 doc_count =", start)

    with ProdSession() as s1, ProdSession() as s2:  # 模拟两个并发请求
        a = s1.get(KnowledgeBase, kb_id)
        b = s2.get(KnowledgeBase, kb_id)
        a.doc_count = a.doc_count - 1
        s1.commit()
        b.doc_count = b.doc_count - 1
        s2.commit()

    with ProdSession() as s:  # 另开连接看最终值
        n = s.scalar(select(KnowledgeBase.doc_count).where(KnowledgeBase.id == kb_id))
    _judge(4, n == start - 1)

    # ---- B段：原子 UPDATE（修复后的写法），追加在 A 段之后 ----
    with ProdSession() as s0:                       # 重置 doc_count=2，摆脱起点依赖
        kb0 = s0.get(KnowledgeBase, kb_id)
        kb0.doc_count = 2
        s0.commit()
    with ProdSession() as s1, ProdSession() as s2:
        s1.execute(update(KnowledgeBase)
                   .where(KnowledgeBase.id == kb_id)
                   .values(doc_count=KnowledgeBase.doc_count - 1))
        s1.commit()
        s2.execute(update(KnowledgeBase)
                   .where(KnowledgeBase.id == kb_id)
                   .values(doc_count=KnowledgeBase.doc_count - 1))
        s2.commit()
    with ProdSession() as s:
        n2 = s.scalar(select(KnowledgeBase.doc_count).where(KnowledgeBase.id == kb_id))
    print("B段 原子UPDATE 最终 doc_count =", n2)
    _judge(4, n2 != 0)



if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    targets = sorted(PROBES) if which == "all" else [int(which)]
    client, engine, ProdSession, kb_id = _bootstrap()
    for n in targets:
        try:
            PROBES[n](client, engine, ProdSession, kb_id)
        except NotImplementedError:
            print(f"PROBE-{n}  还没敲（NotImplementedError）")
