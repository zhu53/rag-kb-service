r"""D4 探针 ×4 —— 限流（滑动窗口 + 依赖工厂）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\ratelimit_probes.py 1
    & .\kb-service\.venv\Scripts\python.exe .\progress\week10\probes\ratelimit_probes.py all

读数约定：每个探针最后打印
    PROBE-N  ATTACKED（坑还在） / DEFENDED（修好了）

连接说明：探针 1/2 直接调 SlidingWindowLimiter（时间由参数传，不 sleep）；
探针 3/4 自建一个只挂限流依赖的最小 app + dependency_overrides，不碰真库、不碰 .env。

四个探针：
    1 窗口边界   —— 限 1 次/60s：t=0 打一次，t=60 再打必须放行（窗口左闭右开）
    2 拒绝记账   —— 连续拒绝 10 次后，窗口内记录数应仍等于限额
    3 key 隔离   —— 两个不同 key_prefix 的限流策略不该互相挤占额度
    4 工厂参数   —— 工厂传 limit=2 时，第 3 次就该 429

样板（_judge/_mini_app/main）不用敲。
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

_PROBE_DIR = Path(__file__).resolve().parent
os.chdir(_PROBE_DIR.parents[2] / "kb-service")

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from kb_service.api.deps import get_rate_limiter, rate_limit
from kb_service.core.exceptions import AppError
from kb_service.core.ratelimit import SlidingWindowLimiter

PROBES: dict[int, Callable[[], Awaitable[None]]] = {}


def probe(n: int) -> Callable[[Callable[[], Awaitable[None]]], Callable[[], Awaitable[None]]]:
    def deco(fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        PROBES[n] = fn
        return fn

    return deco


def _judge(n: int, attacked: bool) -> None:
    print(f"PROBE-{n}  " + ("ATTACKED（坑还在）" if attacked else "DEFENDED（修好了）"))


def _mini_app(limiter: SlidingWindowLimiter) -> FastAPI:
    """只挂限流依赖的最小 app：三条路由，三档不同 prefix/limit。

    补一个 AppError 处理器：真 app 的全局处理器会把业务异常翻译成 http_status，
    这里不补的话 RateLimitError 会直接冒到 TestClient 变成异常而不是 429。
    """

    app = FastAPI()

    @app.exception_handler(AppError)
    async def _on_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={"message": exc.message})

    @app.get("/a", dependencies=[Depends(rate_limit("probe:a", limit=5, window=60))])
    async def _a() -> dict[str, str]:
        return {"route": "a"}

    @app.get("/b", dependencies=[Depends(rate_limit("probe:b", limit=5, window=60))])
    async def _b() -> dict[str, str]:
        return {"route": "b"}

    @app.get("/tight", dependencies=[Depends(rate_limit("probe:tight", limit=2, window=60))])
    async def _tight() -> dict[str, str]:
        return {"route": "tight"}

    async def _override() -> SlidingWindowLimiter:
        return limiter

    app.dependency_overrides[get_rate_limiter] = _override
    return app


# ---------------------------------------------------------------------------
# 四个探针
# ---------------------------------------------------------------------------


@probe(1)
async def probe1_window_boundary() -> None:
    """窗口边界：限 1 次/60s，t=0 打一次，t=60 再打必须放行。"""
    limiter = SlidingWindowLimiter()
    first = await limiter.allow("k", now=0.0, limit=1, window=60.0)
    second = await limiter.allow("k", now=60.0, limit=1, window=60.0)
    print(f"t=0 放行={first}；t=60 放行={second} | 期望 t=60 放行（窗口 [now-60, now)）")
    # ?1 t=60 被拒 = 距离正好 60s 的旧记录没被清掉 = 清旧的比较符写错了
    _judge(1, not second)


@probe(2)
async def probe2_rejected_not_recorded() -> None:
    """拒绝记账：5 次放行后连拒 10 次，窗口内记录数应仍是 5。"""
    limiter = SlidingWindowLimiter()
    for _ in range(5):
        await limiter.allow("k", now=100.0, limit=5, window=60.0)
    rejected = [await limiter.allow("k", now=100.0, limit=5, window=60.0) for _ in range(10)]
    left = await limiter.count("k", now=100.0, window=60.0)
    print(f"放行 5 次后连拒 {sum(1 for r in rejected if not r)} 次，窗口内记录数 = {left} | 期望 5")
    # ?2 记录数超过限额 = 被拒的请求也进了 deque = 拒绝会自我放大
    _judge(2, left != 5)


@probe(3)
async def probe3_key_isolation() -> None:
    """key 隔离：打满策略 a 之后，策略 b 应该还有自己的额度。"""
    limiter = SlidingWindowLimiter()
    client = TestClient(_mini_app(limiter))

    codes_a = [client.get("/a").status_code for _ in range(5)]
    code_b = client.get("/b").status_code
    print(f"策略 a 连打 5 次 = {codes_a}；随后策略 b = {code_b} | 期望 b=200")
    # ?3 b 被 429 = 两个策略共用同一个限流 key = key 没带 prefix
    _judge(3, code_b == 429)


@probe(4)
async def probe4_factory_params() -> None:
    """工厂参数：工厂传 limit=2 时，第 3 次就该 429。"""
    limiter = SlidingWindowLimiter()
    client = TestClient(_mini_app(limiter))

    codes = [client.get("/tight").status_code for _ in range(3)]
    print(f"limit=2 的策略连打 3 次 = {codes} | 期望 [200, 200, 429]")
    # ?4 第 3 次还放行 = 工厂传进来的 limit 没被用上（写死了别的值）
    _judge(4, codes[2] != 429)


def main() -> None:
    targets = list(range(1, 5)) if len(sys.argv) == 1 or sys.argv[1] == "all" else [int(sys.argv[1])]
    for n in targets:
        try:
            asyncio.run(PROBES[n]())
        except NotImplementedError:
            print(f"PROBE-{n}  还没敲（NotImplementedError）")


if __name__ == "__main__":
    main()
