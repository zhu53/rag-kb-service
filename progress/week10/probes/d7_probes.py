r"""D7 探针 ×4 —— 注入式验收·缓存版（手敲用，不许复制粘贴）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\d7_probes.py 1
    & .\kb-service\.venv\Scripts\python.exe .\kb-service\scripts\check.py

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

连接说明：
    1/2 用自建 sqlite 内存库 + 独立 LRU 缓存 + dependency_overrides，
        和 D1 探针同一套搭法，不碰 .env、不需要 MySQL。
    3   起一个 fakeredis 真 TCP 端口（和 tests/test_cache.py 同款），
        走 RedisCache 适配器——坑就藏在适配器层，LRU 替身看不到它。
    4   一个只挂限流依赖的最小 FastAPI app + 两个不同客户端地址的 ASGI 传输，
        不碰数据库、不碰 .env。

样板部分（Ctx / SpyCache / _redis_cache / _mini_app / _judge / main）不用敲，
只敲 4 个 probeN 函数体；填空骨架在 `progress/week10/D7-动手任务-埋坑版.md`。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

_PROBE_DIR = Path(__file__).resolve().parent
os.chdir(_PROBE_DIR.parents[2] / "kb-service")

from fakeredis import TcpFakeServer
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from kb_service.api.deps import get_cache, get_rate_limiter, rate_limit
from kb_service.core.cache import LRUCache, RedisCache
from kb_service.core.db import get_db
from kb_service.core.exceptions import AppError
from kb_service.core.ratelimit import SlidingWindowLimiter
from kb_service.core.security import create_access_token
from kb_service.main import create_app
from kb_service.repositories.models import Base, User

UID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
UID_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


@dataclass
class Ctx:
    client: TestClient
    cache: LRUCache
    app: object
    cache_override: Callable[[], Awaitable[LRUCache]]
    auth_a: dict[str, str]
    auth_b: dict[str, str]
    engine: Engine


class SpyCache(LRUCache):
    """探针 1 专用：把 list_kbs 每次回填传进来的 ttl 记下来。"""

    def __init__(self) -> None:
        super().__init__(capacity=2048)
        self.ttls: list[int] = []

    async def set(self, key: str, value: str, *, ttl: int = 60) -> None:
        self.ttls.append(ttl)
        await super().set(key, value, ttl=ttl)


@contextlib.asynccontextmanager
async def _redis_cache(port: int = 6393) -> AsyncIterator[RedisCache]:
    """起一个 fakeredis 真 TCP 端口，返回 RedisCache（走真实 redis 协议）。"""
    server = TcpFakeServer(("127.0.0.1", port), server_type="redis")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = Redis(host="127.0.0.1", port=port, decode_responses=True)
    await client.flushdb()
    try:
        yield RedisCache(client)
    finally:
        await client.aclose()
        server.shutdown()
        thread.join(timeout=2)


def _mini_app() -> tuple[FastAPI, SlidingWindowLimiter]:
    """探针 4 专用：只挂一条限流路由的最小 app（5 次/60s）。"""
    limiter = SlidingWindowLimiter()
    app = FastAPI()

    @app.exception_handler(AppError)
    async def _on_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={"message": exc.message})

    @app.get("/limited", dependencies=[Depends(rate_limit("d7:rl", limit=5, window=60))])
    async def _limited() -> dict[str, str]:
        return {"ok": "1"}

    async def _override() -> SlidingWindowLimiter:
        return limiter

    app.dependency_overrides[get_rate_limiter] = _override
    return app, limiter


PROBES: dict[int, Callable[[Ctx], Awaitable[None]]] = {}


def probe(n: int) -> Callable[[Callable[[Ctx], Awaitable[None]]], Callable[[Ctx], Awaitable[None]]]:
    def deco(fn: Callable[[Ctx], Awaitable[None]]) -> Callable[[Ctx], Awaitable[None]]:
        PROBES[n] = fn
        return fn

    return deco


def _bootstrap() -> Ctx:
    """建库 + 造两个用户 + 独立 LRU 缓存。样板，不用敲。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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
    return Ctx(
        client=TestClient(app),
        cache=cache,
        app=app,
        cache_override=_override_cache,
        auth_a={"Authorization": f"Bearer {create_access_token(str(UID_A))}"},
        auth_b={"Authorization": f"Bearer {create_access_token(str(UID_B))}"},
        engine=engine,
    )


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


# ---------------------------------------------------------------------------
# 下面四个函数体留空——自己敲（每个都是 async def，拿 ctx）。
# ---------------------------------------------------------------------------


@probe(1)
async def probe1_ttl_direction(ctx: Ctx) -> None:
    """TTL 抖动方向：让 list_kbs 回填 10 个不同 key，看 SpyCache 记下的 ttl。"""
    spy = SpyCache()

    async def _spy() -> LRUCache:
        return spy

    ctx.app.dependency_overrides[get_cache] = _spy
    try:
        for page in range(1, 11):
            ctx.client.get(f"/api/v1/kbs?page={page}&size=1", headers=ctx.auth_a)
    finally:
        ctx.app.dependency_overrides[get_cache] = ctx.cache_override

    bad = [t for t in spy.ttls if t < 60 or t > 360]
    print(f"ttl 样本 = {spy.ttls} | 越界 {len(bad)} 个（期望全部 ∈ [60,360]）")
    _judge(1, len(bad) > 0)


@probe(2)
async def probe2_prefix_scope(ctx: Ctx) -> None:
    """写路径删缓存的覆盖面：B 预热 list 后 A 建库，B 的 list key 应还在。"""
    ctx.client.get("/api/v1/kbs", headers=ctx.auth_a)  # 预热 A
    ctx.client.get("/api/v1/kbs", headers=ctx.auth_b)  # 预热 B
    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "A新库"})  # A 写一次
    b_prefix = f"kb:list:{UID_B}:"
    b_left = [k for k in ctx.cache._data if k.startswith(b_prefix)]
    print(f"B 的 list 缓存剩余 = {b_left}（期望至少 1 条）")
    _judge(2, len(b_left) == 0)


@probe(3)
async def probe3_delete_prefix_real_redis(ctx: Ctx) -> None:
    """RedisCache.delete_prefix：真 TCP 下删两个同前缀 key，看还剩几个。"""
    keys = ["kb:list:u1:1:20", "kb:list:u1:2:20"]
    async with _redis_cache() as rc:
        for k in keys:
            await rc.set(k, "x")
        await rc.set("other:key", "x")
        await rc.delete_prefix("kb:list:u1:")
        left = [k for k in keys if await rc.get(k) is not None]
        other = await rc.get("other:key")
    print(f"剩余同前缀 key = {left} | other 仍在 = {other is not None}（期望 0 条）")
    _judge(3, len(left) != 0)


@probe(4)
async def probe4_rate_limit_client_dimension(ctx: Ctx) -> None:
    """限流 key 的客户端维度：A 打满 5 次后，B 的第一下应放行。"""
    app, _limiter = _mini_app()
    async with (
        AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.1", 1111)),
                    base_url="http://probe") as ca,
        AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.2", 2222)),
                    base_url="http://probe") as cb,
    ):
        codes_a = [(await ca.get("/limited")).status_code for _ in range(5)]
        code_b = (await cb.get("/limited")).status_code
    print(f"客户端 A 连打 5 次 = {codes_a}；客户端 B 第 1 次 = {code_b}（期望 200）")
    _judge(4, code_b == 429)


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
