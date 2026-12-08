from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Iterator

import pytest
from fakeredis import TcpFakeServer
from redis.asyncio import Redis

from kb_service.core.cache import LRUCache, RedisCache


@pytest.fixture(scope="session")
def fake_redis_server() -> Iterator[TcpFakeServer]:
    """起一个真 TCP 端口，让 redis-py 走标准协议，而不是内存直连。"""
    server = TcpFakeServer(("127.0.0.1", 6392), server_type="redis")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    thread.join(timeout=2)


@pytest.fixture
async def redis_cache(fake_redis_server: TcpFakeServer) -> AsyncIterator[RedisCache]:
    client = Redis(host="127.0.0.1", port=6392, decode_responses=True)
    await client.flushdb()
    try:
        yield RedisCache(client)
    finally:
        await client.aclose()


async def test_lru_basic_get_set_delete() -> None:
    """只守基本读写；淘汰顺序与容量上限是 D1 探针的验收盲区。"""
    cache = LRUCache(capacity=2)
    assert await cache.get("missing") is None

    await cache.set("a", "1")
    assert await cache.get("a") == "1"

    await cache.set("a", "2")
    assert await cache.get("a") == "2"
    assert cache.hits == 2
    assert cache.misses == 1

    await cache.delete("a")
    assert await cache.get("a") is None


async def test_lru_rejects_invalid_capacity() -> None:
    with pytest.raises(ValueError, match="capacity"):
        LRUCache(capacity=0)


async def test_redis_cache_crud(redis_cache: RedisCache) -> None:
    assert await redis_cache.get("missing") is None
    await redis_cache.set("k", "v", ttl=2)
    assert await redis_cache.get("k") == "v"
    await redis_cache.delete("k")
    assert await redis_cache.get("k") is None


async def test_redis_cache_passes_ttl(redis_cache: RedisCache) -> None:
    await redis_cache.set("k", "v", ttl=2)
    # 白盒断言：确认适配器真的把 ttl 传给了 redis-py 的 ex 参数。
    assert await redis_cache._client.ttl("k") == 2
