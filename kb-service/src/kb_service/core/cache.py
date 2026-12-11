"""W10-D1 缓存端口与两种实现。

业务层只依赖 ``CachePort``，不直接 import redis-py：
- 生产：``RedisCache`` 包 ``redis.asyncio.Redis``，连接 ``settings.redis_url``。
- 对照/测试：``LRUCache`` 用标准库 ``OrderedDict`` 手写，用来回答"淘汰到底在淘汰什么"。

可逆性：换缓存实现时只改装配层，``GET /kbs`` 的调用点不动。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Protocol

from redis.asyncio import Redis


class CachePort(Protocol):
    """缓存的最小契约：字符串读写 + 删除；TTL 单位为秒。"""

    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, *, ttl: int = 60) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def delete_prefix(self, prefix: str) -> None: ...


class RedisCache:
    """redis-py 异步适配器。

    这里故意不写 ``from_url``：连接地址由 API 边界注入，适配器只认识客户端。
    这样测试可以把 fakeredis 的真 TCP 客户端喂进来，生产喂真 Redis 客户端。
    """

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def get(self, key: str) -> str | None:
        value = await self._client.get(key)
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return value

    async def set(self, key: str, value: str, *, ttl: int = 60) -> None:
        await self._client.set(key, value, ex=ttl)

    async def delete(self, key: str) -> None:
        await self._client.delete(key)

    async def delete_prefix(self, prefix: str) -> None:
        # KEYS 一次性扫全库、阻塞主线程；scan_iter 游标增量扫，生产可用。
        # match 是 glob 风格：prefix + "*" = 以 prefix 开头的所有 key。
        async for key in self._client.scan_iter(match=f"{prefix}*"):
            await self._client.delete(key)


class LRUCache:
    """手写 LRU 对照实现（W2 老账销账点）。

    左端最久未使用，右端最新。命中要挪到右端；超容量淘汰左端。
    TTL 不在这个对照实现里展开——它只回答"容量淘汰"，Redis 实现负责 TTL。
    """

    def __init__(self, capacity: int = 128) -> None:
        if capacity <= 0:
            raise ValueError("capacity 必须为正数")
        self.capacity = capacity
        self._data: OrderedDict[str, str] = OrderedDict()
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> str | None:
        if key in self._data:
            self.hits += 1
            self._data.move_to_end(key)
            return self._data[key]
        self.misses += 1
        return None

    async def set(self, key: str, value: str, *, ttl: int = 60) -> None:
        self._data[key] = value
        if len(self._data) > self.capacity:
            self._data.popitem(last=False)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def delete_prefix(self, prefix: str) -> None:
        # 直接 for key in self._data 里 pop 会 RuntimeError（迭代中改字典）
        # 先拍快照再删。
        for key in list(self._data):
            if key.startswith(prefix):
                self._data.pop(key, None)
