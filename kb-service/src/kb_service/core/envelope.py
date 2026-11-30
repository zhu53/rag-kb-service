from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import cast

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse


class EnvelopeMiddleware(BaseHTTPMiddleware):
    """成功路径统一包壳（债⑦方案甲）。

    四个条件全满足才包，缺一放行：/api/v1 前缀、状态 < 400、
    content-type 是 JSON、且 body 不是已有外壳（幂等，防双层）。
    """

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response: Response = await call_next(request)

        path_ok = request.url.path.startswith("/api/v1")
        status_ok = response.status_code < 400
        ctype = response.headers.get("content-type", "")
        ctype_ok = ctype.startswith("application/json")
        if not (path_ok and status_ok and ctype_ok):
            return response

        # 走到这里 content-type 是 JSON、状态 < 400，框架给的一定是 StreamingResponse
        # （BaseHTTPMiddleware 的 call_next 把响应统一包成它），cast 只为过 mypy 的静态检查。
        streaming = cast(StreamingResponse, response)
        body_bytes = b""
        async for chunk in streaming.body_iterator:
            # body_iterator 的静态类型是 str | bytes | memoryview；JSON 响应实际给 bytes，
            # 这里显式归一，避免 mypy 的 bytes + str 报错（也防未来真收到 str 时炸）。
            if isinstance(chunk, str):
                body_bytes += chunk.encode("utf-8")
            elif isinstance(chunk, memoryview):
                body_bytes += chunk.tobytes()
            else:
                body_bytes += chunk

        try:
            body = json.loads(body_bytes)
        except json.JSONDecodeError:
            return Response(
                content=body_bytes,
                status_code=response.status_code,
                media_type=ctype,
            )

        # 幂等护栏：已是外壳（code + message 都在）就原样放行，不许包两层
        if isinstance(body, dict) and "code" in body and "message" in body:
            return Response(
                content=body_bytes,
                status_code=response.status_code,
                media_type=ctype,
            )

        wrapped = {"code": 0, "message": "ok", "data": body}
        return Response(
            content=json.dumps(wrapped, ensure_ascii=False).encode(),
            status_code=response.status_code,
            media_type="application/json",
        )
