from __future__ import annotations

from collections import deque
from typing import Protocol


class RateLimiterPort(Protocol):
    """限流器的最小契约：问一次"这个 key 现在能不能放行"。

    limit / window 每次调用都传，而不是构造时定死——同一个限流器实例要服务
    多档策略（登录 5/60s、注册 3/60s……），不该为每档策略造一个实例。
    """

    async def allow(self, key: str, *, now: float, limit: int, window: float) -> bool:
        """放行返回 True；超限返回 False。

        now 必须由调用方传进来，不在实现里取系统时间——否则测试只能靠 sleep
        才能验证窗口边界。
        """
        ...

    async def count(self, key: str, *, now: float, window: float) -> int:
        """当前窗口内已记录的条数。只用于观测和测试，不参与放行判断。"""
        ...


class SlidingWindowLimiter:
    """内存版滑动窗口：每个 key 一个 deque，存时间戳。

    单进程语义——多实例部署时每个进程各数各的（跟 asyncio.Lock 同款问题），
    要换成 Redis ZSET 版（见 D4 教材 §五）。
    """

    def __init__(self) -> None:
        self._windows: dict[str, deque[float]] = {}

    async def allow(self, key: str, *, now: float, limit: int, window: float) -> bool:
        q = self._windows.setdefault(key, deque())
        # 1) 清旧：把已经滑出窗口的记录弹掉
        while q and now - q[0] >= window:
            q.popleft()
        # 2) 计数 + 3) 放行并记录
        allowed = len(q) < limit
        if allowed:
            q.append(now)
        return allowed

    async def count(self, key: str, *, now: float, window: float) -> int:
        q = self._windows.get(key)
        if q is None:
            return 0
        return sum(1 for ts in q if now - ts < window)
