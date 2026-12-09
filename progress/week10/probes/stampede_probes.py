r"""D2 探针 ×3 —— 手敲用（不许复制粘贴，练手感）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\stampede_probes.py 1
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\stampede_probes.py all

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

连接说明：自建 sqlite 内存库 + 独立 LRU 缓存 + dependency_overrides，
不碰 .env 里的库。每次运行开头重建，探针之间数据隔离。

三个探针：
    1 穿透  —— 空结果连查 5 次，看缓存里有没有留下空结果（有=做了空值缓存）
    2 击穿  —— 预热后清缓存造 100 并发 miss，数真实回源次数（应 1）
    3 雪崩  —— spy 拦截 cache.set 拿到真实 TTL，看取值种数（抖没抖开）

样板（_bootstrap/_count_selects/_judge/main）不用敲，只敲 probeN 函数体。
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

from httpx import ASGITransport, AsyncClient
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from kb_service.api.deps import get_cache
from kb_service.core.cache import LRUCache
from kb_service.core.db import get_db
from kb_service.core.security import create_access_token
from kb_service.main import create_app
from kb_service.repositories.models import Base, User

UID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
AUTH_A = {"Authorization": f"Bearer {create_access_token(str(UID_A))}"}


@dataclass
class Ctx:
    client: TestClient
    async_client: AsyncClient
    cache: LRUCache
    auth_a: dict[str, str]
    engine: Engine
    app: object  # probe3 要临时替换 get_cache 覆盖，用同一个 app 对象


class GatedCache(LRUCache):
    """击穿探针专用：让前 n 次 get 卡在 barrier，制造"全部通过外层检查"的窗口。

    为什么要 gate：生产 list_kbs 的 .list() 是同步查库、无 await，LRU 的 get/set
    也没有 await 点，真实 HTTP 并发下绝大多数请求在外层检查就命中了，进锁的只有
    1-2 个，二次检查的差异观测不到。真实 Redis 的 get/set 是网络 I/O（有 await），
    窗口真实存在——这个 gate 就是在模拟那个 I/O 让出，把窗口放大到可测。
    """

    def __init__(self, n: int) -> None:
        super().__init__(capacity=2048)
        self.need = n
        self.arrived = 0
        self.left = 0
        self.gate_in = asyncio.Event()   # 齐了才一起读缓存
        self.gate_out = asyncio.Event()  # 都读到 miss 才一起返回，确保都冲进锁

    async def get(self, key: str) -> str | None:
        if self.arrived < self.need:
            self.arrived += 1
            if self.arrived == self.need:
                self.gate_in.set()
            await self.gate_in.wait()
            value = await super().get(key)  # 此刻缓存空，N 个协程全 miss
            self.left += 1
            if self.left == self.need:
                self.gate_out.set()
            await self.gate_out.wait()
            return value
        return await super().get(key)


PROBES: dict[int, Callable[[Ctx], Awaitable[None]]] = {}


def probe(n: int) -> Callable[[Callable[[Ctx], Awaitable[None]]], Callable[[Ctx], Awaitable[None]]]:
    def deco(fn: Callable[[Ctx], Awaitable[None]]) -> Callable[[Ctx], Awaitable[None]]:
        PROBES[n] = fn
        return fn

    return deco


def _bootstrap() -> Ctx:
    """建库 + 造用户 + 装配独立缓存 + 同步/异步两个客户端。样板，不用敲。"""
    # 内存库 + StaticPool：并发请求共享同一个连接，避免文件库的锁竞争
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    ProdSession = sessionmaker(bind=engine, expire_on_commit=False)

    with ProdSession() as s:
        s.add(User(id=UID_A, email="a@probe.com", password_hash="x" * 60, role="member"))
        s.commit()

    cache = LRUCache(capacity=1024)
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
    async_client = AsyncClient(transport=ASGITransport(app=app), base_url="http://probe")
    return Ctx(
        client=client, async_client=async_client, cache=cache, auth_a=AUTH_A, engine=engine, app=app
    )


def _count_selects(engine: Engine, fn: Callable[[], object]) -> int:
    """统计一段请求里打到 knowledge_bases 表的 SELECT 条数。样板。"""
    sqls: list[str] = []

    def recorder(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        sqls.append(statement)

    event.listen(engine, "before_cursor_execute", recorder)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", recorder)
    return sum(
        1
        for q in sqls
        if q.lstrip().upper().startswith("SELECT") and "knowledge_bases" in q.lower()
    )


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


# ---------------------------------------------------------------------------
# 下面三个函数体留空——自己敲。each 拿到 ctx。
# ---------------------------------------------------------------------------


@probe(1)
async def probe1_null_cache(ctx: Ctx) -> None:
    """穿透：新用户没有任何 KB，同一空 key 连查 5 次，看缓存留没留下空结果。"""
    n = _count_selects(
        ctx.engine,
        lambda: [ctx.client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a) for _ in range(5)],
    )
    hit = await ctx.cache.get(f"kb:list:{UID_A}:1:10")
    print("空 key 连查 5 次 → KB SELECT =", n, "| 缓存里有空结果 =", hit is not None)
    # ?1 缓存里没有空结果 = 空结果没回填 = 穿透坑还在
    # 注意：不能用 n>1 判——修好后是"第一次查库(2条)+后4次命中"，n 仍 >1 会误报
    _judge(1, hit is None)


@probe(2)
async def probe2_stampede_lock(ctx: Ctx) -> None:
    """击穿：用 GatedCache 造 N 个协程全部通过外层检查，数锁内真实回源。"""
    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "热点库"})
    N = 20
    gated = GatedCache(n=N)

    async def _gated() -> LRUCache:
        return gated

    ctx.app.dependency_overrides[get_cache] = _gated

    sqls: list[str] = []

    def recorder(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        sqls.append(statement)

    event.listen(ctx.engine, "before_cursor_execute", recorder)
    try:
        # gate 让 N 个协程都停在"外层检查刚过、还没写回"的位置，齐了一起放进锁
        await asyncio.gather(
            *[
                ctx.async_client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a)
                for _ in range(N)
            ]
        )
    finally:
        event.remove(ctx.engine, "before_cursor_execute", recorder)

    n = sum(
        1
        for q in sqls
        if q.lstrip().upper().startswith("SELECT") and "knowledge_bases" in q.lower()
    )
    refill = n // 2  # 1 次 list() 查库 = 2 条 SELECT（count + items）
    print(f"{N} 并发全过外层检查 → 回源次数 =", refill, "| 期望 1")
    _judge(2, refill > 1)  # ?2 回源 >1 次 = 锁内没二次检查 = 坑在


@probe(3)
async def probe3_ttl_jitter(ctx: Ctx) -> None:
    """雪崩：spy 拦截 list_kbs 真写进 cache 的 ttl，看取值种数（抖没抖开）。"""
    from collections import Counter

    class SpyCache(LRUCache):
        def __init__(self) -> None:
            super().__init__(capacity=2048)
            self.ttls: list[int] = []

        async def set(self, key: str, value: str, *, ttl: int = 60) -> None:
            self.ttls.append(ttl)
            await super().set(key, value, ttl=ttl)

    spy = SpyCache()

    async def _spy() -> LRUCache:
        return spy

    ctx.app.dependency_overrides[get_cache] = _spy
    for i in range(30):
        ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": f"库{i}"})
    for page in range(1, 31):
        await ctx.async_client.get(f"/api/v1/kbs?page={page}&size=1", headers=ctx.auth_a)

    c: Counter[int] = Counter(spy.ttls)
    print("TTL 取值种数 =", len(c), "| 样本数 =", len(spy.ttls))
    _judge(3, len(c) <= 4)  # ?3 ≤4种 = 抖动范围只有 0-3s = 坑在


def main() -> None:
    targets = list(range(1, 4)) if len(sys.argv) == 1 or sys.argv[1] == "all" else [int(sys.argv[1])]
    ctx = _bootstrap()
    for n in targets:
        try:
            asyncio.run(PROBES[n](ctx))
        except NotImplementedError:
            print(f"PROBE-{n}  还没敲（NotImplementedError）")


if __name__ == "__main__":
    main()
