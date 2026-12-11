r"""D3 探针 ×3 —— 缓存一致性（写路径）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\consistency_probes.py 1
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\consistency_probes.py all

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

连接说明：自建 sqlite 内存库 + 独立 LRU 缓存 + dependency_overrides，
不碰 .env 里的库。每次运行开头重建，探针之间数据隔离。

三个探针：
    1 顺序   —— 用 DeleteGateCache 把写请求卡在"删完缓存、还没改库"，
                让读请求插队回填；看最终读到的列表里有没有新库
    2 覆盖面 —— 预热多个 page×size 的 list key，写操作后看还残留几个
    3 遗漏   —— 删库后列表里那个库还在不在

样板（_bootstrap/_judge/main）不用敲。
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
from sqlalchemy import create_engine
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
    app: object  # 探针要临时替换 get_cache 覆盖，用同一个 app 对象


class DeleteGateCache(LRUCache):
    """顺序探针专用：把写路径的 delete 卡住，制造"缓存已删、库还没改"的窗口。

    为什么要 gate：生产 create_kb/update_kb 里 ``await cache.delete(key)`` 之后
    紧跟同步的 service 调用，中间没有 await 点，真实单请求下读请求插不进来。
    真 Redis 的 delete 是网络 I/O（有 await），窗口真实存在——这个 gate 就是在
    模拟那个 I/O 让出，把窗口放大到可测。
    """

    def __init__(self) -> None:
        super().__init__(capacity=2048)
        self.entered = asyncio.Event()  # delete 已执行（缓存真删了）
        self.release = asyncio.Event()  # 放行，让写请求继续往下改库

    async def delete(self, key: str) -> None:
        await super().delete(key)  # 先真删，缓存此刻已经空
        self.entered.set()
        await self.release.wait()  # 卡在这里：库还没改

    async def delete_prefix(self, prefix: str) -> None:
        await super().delete_prefix(prefix)
        self.entered.set()
        await self.release.wait()


PROBES: dict[int, Callable[[Ctx], Awaitable[None]]] = {}


def probe(n: int) -> Callable[[Callable[[Ctx], Awaitable[None]]], Callable[[Ctx], Awaitable[None]]]:
    def deco(fn: Callable[[Ctx], Awaitable[None]]) -> Callable[[Ctx], Awaitable[None]]:
        PROBES[n] = fn
        return fn

    return deco


def _bootstrap() -> Ctx:
    """建库 + 造用户 + 装配独立缓存 + 同步/异步两个客户端。样板。"""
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


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


def _names(body: object) -> list[str]:
    """从响应里取库名列表。响应被全局中间件包成 {"code","message","data"}。"""
    assert isinstance(body, dict)
    return [item["name"] for item in body["data"]["items"]]


# ---------------------------------------------------------------------------
# 三个探针
# ---------------------------------------------------------------------------


@probe(1)
async def probe1_delete_order(ctx: Ctx) -> None:
    """顺序：写请求卡在"删完缓存、还没改库"，读请求插队回填，看最终列表。"""
    gated = DeleteGateCache()
    gated.release.set()  # 默认放行，只有探针要卡的那一次才关闸

    async def _gated() -> LRUCache:
        return gated

    ctx.app.dependency_overrides[get_cache] = _gated

    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "旧库"})
    ctx.client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a)  # 预热

    gated.entered.clear()
    gated.release.clear()
    writer = asyncio.create_task(
        ctx.async_client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "新库"})
    )
    await gated.entered.wait()  # 写请求已删缓存、还没改库

    # 读请求插队：此刻缓存空、库里只有"旧库" → 回源拿到旧值并回填
    await ctx.async_client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a)

    gated.release.set()  # 放行，写请求继续改库
    await writer

    body = (await ctx.async_client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a)).json()
    names = _names(body)
    print("写后读到的列表 =", names, "| 期望含 '新库'")
    # ?1 最终读不到"新库" = 插队回填的旧值留在缓存里 = 顺序错了（先删后改）
    _judge(1, "新库" not in names)


@probe(2)
async def probe2_key_coverage(ctx: Ctx) -> None:
    """覆盖面：预热多个 page×size 的 list key，写操作后看还残留几个。"""
    for i in range(25):
        ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": f"库{i}"})

    for page in (1, 2, 3):
        for size in (10, 20):
            ctx.client.get(f"/api/v1/kbs?page={page}&size={size}", headers=ctx.auth_a)

    before = [k for k in ctx.cache._data if k.startswith(f"kb:list:{UID_A}:")]
    print("写操作前已缓存的 list key 数 =", len(before))

    ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "触发写"})

    left = [k for k in ctx.cache._data if k.startswith(f"kb:list:{UID_A}:")]
    print("写后仍残留的 list key =", len(left))
    # ?2 还有残留 = 写路径没把该用户所有 list key 清掉 = 覆盖面坑在
    _judge(2, bool(left))


@probe(3)
async def probe3_delete_kb(ctx: Ctx) -> None:
    """遗漏：删库后列表里那个库还在不在。"""
    r = ctx.client.post("/api/v1/kbs", headers=ctx.auth_a, json={"name": "待删库"})
    kb_id = r.json()["data"]["id"]
    ctx.client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a)  # 预热

    ctx.client.delete(f"/api/v1/kbs/{kb_id}", headers=ctx.auth_a)

    names = _names(ctx.client.get("/api/v1/kbs?page=1&size=10", headers=ctx.auth_a).json())
    print("删库后列表 =", names, "| 期望不含 '待删库'")
    # ?3 列表里还有 = 这个写操作没删缓存 = 遗漏坑在
    _judge(3, "待删库" in names)


def main() -> None:
    targets = list(range(1, 4)) if len(sys.argv) == 1 or sys.argv[1] == "all" else [int(sys.argv[1])]
    for n in targets:
        # 每个探针独立 bootstrap：探针会临时替换 get_cache 覆盖，共用 ctx 会串
        ctx = _bootstrap()
        try:
            asyncio.run(PROBES[n](ctx))
        except NotImplementedError:
            print(f"PROBE-{n}  还没敲（NotImplementedError）")


if __name__ == "__main__":
    main()
