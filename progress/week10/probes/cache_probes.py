r"""D1 缓存探针 ×4 —— 手敲用（不许复制粘贴，练手感）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\cache_probes.py 1
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\cache_probes.py all

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

连接说明：自建 sqlite 文件库 + 两个真实用户 + 独立 LRU 缓存，
用 dependency_overrides 换掉 get_db / get_cache——不碰 .env 里的库，
不需要 MySQL / Docker / 真 Redis。每次运行开头覆盖建表，探针之间数据隔离。

样板部分（_bootstrap / _judge / main）不用敲，只敲 probeN 函数体。
四个探针都是 async def：因为 CachePort 的方法是异步的（生产接 redis.asyncio）。
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

_PROBE_DIR = Path(__file__).resolve().parent
os.chdir(_PROBE_DIR.parents[2] / "kb-service")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from kb_service.api.deps import get_cache
from kb_service.core.cache import LRUCache
from kb_service.core.db import get_db
from kb_service.core.security import create_access_token
from kb_service.main import create_app
from kb_service.repositories.models import Base, User

UID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
UID_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
DB_PATH = _PROBE_DIR / "scratch" / "_d1_cache_probes.db"


@dataclass
class Ctx:
    client: TestClient
    cache: LRUCache
    auth_a: dict[str, str]
    auth_b: dict[str, str]
    engine: Engine


PROBES: dict[int, Callable[[Ctx], Awaitable[None]]] = {}


def probe(n: int) -> Callable[[Callable[[Ctx], Awaitable[None]]], Callable[[Ctx], Awaitable[None]]]:
    def deco(fn: Callable[[Ctx], Awaitable[None]]) -> Callable[[Ctx], Awaitable[None]]:
        PROBES[n] = fn
        return fn

    return deco


def _bootstrap() -> Ctx:
    """建库 + 造两个用户 + 装配独立缓存。样板，不用敲。"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{DB_PATH}")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    ProdSession = sessionmaker(bind=engine, expire_on_commit=False)

    with ProdSession() as s:
        s.add_all(
            [
                User(id=UID_A, email="a@probe.com", password_hash="x" * 60, role="member"),
                User(id=UID_B, email="b@probe.com", password_hash="x" * 60, role="member"),
            ]
        )
        s.commit()

    cache = LRUCache(capacity=128)
    app = create_app()

    def _override_db() -> object:
        s = ProdSession()
        try:
            yield s
        finally:
            s.close()

    async def _override_cache() -> LRUCache:
        return cache

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_cache] = _override_cache
    client = TestClient(app)
    return Ctx(
        client=client,
        cache=cache,
        auth_a={"Authorization": f"Bearer {create_access_token(str(UID_A))}"},
        auth_b={"Authorization": f"Bearer {create_access_token(str(UID_B))}"},
        engine=engine,
    )


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


# ---------------------------------------------------------------------------
# 下面四个函数体留空——自己敲。each 拿到 ctx（client/cache/auth_a/auth_b/engine）。
# ---------------------------------------------------------------------------


@probe(1)
async def probe1_key_isolation(ctx: Ctx) -> None:
    """A/B 各建一个不同名 KB，分别 list，检查是否串数据。"""
    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "A的库"})
    ctx.client.post("/api/v1/kbs", headers=ctx.auth_b, json={"name": "B的库"})
    a = ctx.client.get("/api/v1/kbs", headers=ctx.auth_a).json()["data"]
    b = ctx.client.get("/api/v1/kbs", headers=ctx.auth_b).json()["data"]
    names_a = {i["name"] for i in a["items"]}
    names_b = {i["name"] for i in b["items"]}
    print("A看到", names_a, "B看到", names_b)
    _judge(1, "A的库" in names_b)  # ?5 B 看到了 A 的库名就算被攻击


@probe(2)
async def probe2_lru_order(ctx: Ctx) -> None:
    """容量 2：set a/b -> get a，检查 a 是否被挪到右端（最新）。"""
    c = LRUCache(capacity=2)
    await c.set("a", "1")
    await c.set("b", "1")
    await c.get("a")
    order = list(c._data)  # OrderedDict 左端最旧
    print("get(a)后顺序 =", order)
    _judge(2, order != ["b", "a"])  # 坑在 ['a','b'] → ATTACKED；修好 ['b','a'] → DEFENDED


@probe(3)
async def probe3_capacity(ctx: Ctx) -> None:
    """容量 2 连续 set 三把钥匙，检查实际容量是否仍 <= 2。"""
    c = LRUCache(capacity=2)
    for k in ("a", "b", "c"):
        await c.set(k, "1")
    print("实际容量 =", len(c._data), "| keys =", list(c._data))
    _judge(3, len(c._data) > 2)


@probe(4)
async def probe4_sql_saved(ctx: Ctx) -> None:
    """同一用户同一参数连发两次 list，第二次命中后还应不应该查 KB 表？"""
    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "x"})
    sqls: list[str] = []

    def recorder(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        sqls.append(statement)

    event.listen(ctx.engine, "before_cursor_execute", recorder)
    try:
        ctx.client.get("/api/v1/kbs", headers=ctx.auth_a)  # 第一次：未命中，回填
        sqls.clear()  # 关键：只统计第二次
        ctx.client.get("/api/v1/kbs", headers=ctx.auth_a)  # 第二次：应该命中
    finally:
        event.remove(ctx.engine, "before_cursor_execute", recorder)

    n = sum(1 for q in sqls
            if q.lstrip().upper().startswith("SELECT") and "knowledge_bases" in q.lower())
    print("第二次 KB SELECT 条数 =", n, "| 期望 0")
    _judge(4, n == 2)  # ?1 还有 KB 查询就算被攻击


def main() -> None:
    targets = list(range(1, 5)) if len(sys.argv) == 1 or sys.argv[1] == "all" else [int(sys.argv[1])]
    ctx = _bootstrap()
    for n in targets:
        try:
            asyncio.run(PROBES[n](ctx))
        except NotImplementedError:
            print(f"PROBE-{n}  还没敲（NotImplementedError）")


if __name__ == "__main__":
    main()
