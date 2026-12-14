from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from functools import lru_cache
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.orm import Session

from kb_service.core.cache import CachePort, RedisCache
from kb_service.core.config import get_settings
from kb_service.core.db import get_db
from kb_service.core.exceptions import ForbiddenError, RateLimitError, UnauthorizedError
from kb_service.core.ratelimit import RateLimiterPort, SlidingWindowLimiter
from kb_service.core.security import decode_access_token
from kb_service.repositories.rows import UserRow
from kb_service.repositories.user_repo import UserRepository

# HTTPBearer 让 OpenAPI 文档自动生成 Authorize 按钮（右上角 🔓），
# 在 /docs 里填 token 后，所有接口会自动带上 Authorization 头。
# scheme_name 会显示在 Authorize 弹窗里。
_bearer_scheme = HTTPBearer(
    scheme_name="Bearer Token",
    description="粘贴登录返回的 access_token（不要自己加 Bearer 前缀）",
    # auto_error=False：头缺失时不由框架抛 403，而是进入函数体由我们抛统一的业务异常
    auto_error=False,
)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: Session = Depends(get_db),
) -> UserRow:
    if credentials is None:
        raise UnauthorizedError("缺少认证信息")
    claims = decode_access_token(credentials.credentials)
    try:
        user_id = UUID(claims.sub)
    except ValueError as exc:
        raise UnauthorizedError("凭证 subject 不是合法用户") from exc

    row = UserRepository(session).get(user_id)
    if row is None:
        raise UnauthorizedError("用户不存在")
    if row["is_banned"]:
        raise UnauthorizedError("账号已被封禁")
    return row


def require_role(*roles: str) -> Callable[..., Awaitable[UserRow]]:
    """依赖工厂：返回一个 FastAPI 依赖函数 (闭包记住要求的角色)。

    返回类型写 `Callable[..., Awaitable[UserRow]]` 而不是 `Callable[[], ...]`：
    内层参数的默认值是 `Depends(...)`，FastAPI 会自己注入，调用方"可以不传"，
    所以参数列表是"任意（此处恰好 0 个）"。
    """

    async def _check(user: UserRow = Depends(get_current_user)) -> UserRow:
        if user["role"] not in roles:
            raise ForbiddenError("权限不足")
        return user

    return _check


# ---------- 缓存依赖（W10-D1） ----------
# 连接池由 redis-py 管理；lru_cache 保证整个进程复用同一个客户端。
# 业务层只拿 CachePort，不知道这里是真 Redis 还是测试替身。
@lru_cache
def _redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


async def get_cache() -> CachePort:
    return RedisCache(_redis_client())


async def close_cache() -> None:
    """应用关闭时释放连接；测试 override 了 get_cache 时没有客户端可关。"""
    if _redis_client.cache_info().currsize == 0:
        return
    await _redis_client().aclose()
    _redis_client.cache_clear()


# ---------- 限流依赖（W10-D4） ----------
# lru_cache 保证整个进程共用一个限流器：窗口状态必须跨请求累计，
# 每请求新建一个实例就等于没限流。
@lru_cache
def _rate_limiter() -> SlidingWindowLimiter:
    return SlidingWindowLimiter()


async def get_rate_limiter() -> RateLimiterPort:
    return _rate_limiter()


def rate_limit(key_prefix: str, limit: int, window: float) -> Callable[..., Awaitable[None]]:
    """依赖工厂：返回一个"超限就抛 RateLimitError(429)"的依赖。

    放依赖层而不是中间件：中间件跑在鉴权之前，登录请求此时还没有 token，
    只能按 IP 限；依赖层能按接口配不同档位，也能配合鉴权拿到用户身份。
    """

    async def _check(
        request: Request, limiter: RateLimiterPort = Depends(get_rate_limiter)
    ) -> None:
        client = request.client.host if request.client else "unknown"
        key = f"{key_prefix}:{client}"
        ok = await limiter.allow(key, now=time.monotonic(), limit=limit, window=window)
        if not ok:
            raise RateLimitError()

    return _check
