from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from kb_service.core.ratelimit import SlidingWindowLimiter


@pytest.fixture
def limiter() -> SlidingWindowLimiter:
    return SlidingWindowLimiter()


# ---------- 单元：SlidingWindowLimiter ----------


async def test_allows_up_to_limit_then_rejects(limiter: SlidingWindowLimiter) -> None:
    results = [await limiter.allow("k", now=float(t), limit=5, window=60.0) for t in range(5)]
    assert results == [True] * 5
    assert await limiter.allow("k", now=5.0, limit=5, window=60.0) is False


async def test_rejects_just_before_window_end(limiter: SlidingWindowLimiter) -> None:
    assert await limiter.allow("k", now=0.0, limit=1, window=60.0) is True
    assert await limiter.allow("k", now=59.9, limit=1, window=60.0) is False


async def test_allows_after_record_slides_out(limiter: SlidingWindowLimiter) -> None:
    assert await limiter.allow("k", now=0.0, limit=1, window=60.0) is True
    assert await limiter.allow("k", now=61.0, limit=1, window=60.0) is True


async def test_keys_are_isolated(limiter: SlidingWindowLimiter) -> None:
    for t in range(5):
        assert await limiter.allow("a", now=float(t), limit=5, window=60.0) is True
    assert await limiter.allow("b", now=5.0, limit=5, window=60.0) is True


async def test_count_only_counts_window(limiter: SlidingWindowLimiter) -> None:
    for t in (0.0, 1.0, 2.0):
        await limiter.allow("k", now=t, limit=5, window=60.0)
    assert await limiter.count("k", now=2.0, window=60.0) == 3


async def test_count_unknown_key_is_zero(limiter: SlidingWindowLimiter) -> None:
    assert await limiter.count("nope", now=0.0, window=60.0) == 0


# ---------- 集成：登录接口挂限流 ----------
# 限流器隔离由 conftest 的 autouse db fixture 提供（每测试一份新实例）。


def _login(client: TestClient) -> int:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong-password"},
    )
    return int(resp.status_code)


def test_login_under_limit_not_429(client: TestClient) -> None:
    codes = [_login(client) for _ in range(3)]
    assert all(code != 429 for code in codes)


def test_login_returns_429_after_limit(client: TestClient) -> None:
    codes = [_login(client) for _ in range(6)]
    assert all(code != 429 for code in codes[:5])
    assert codes[5] == 429
