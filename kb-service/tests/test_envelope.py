"""债⑦（方案甲）envelope 统一的验收测试。

范围（教材 §六 方案甲）：
- 收编 ②：HTTPException(404/405) 翻成 ApiResponse 外壳；
- 成功路径统一包壳：/api/v1/* 下所有 2xx JSON 统一外壳（统一机制，不许逐 handler 手工包）；
- 保留 ③：未捕获异常仍是纯文本 500（不动 ServerErrorMiddleware）；
- 豁免项：/health（给监控系统看的，反场景）、/openapi.json（Swagger 依赖裸 schema）、
  SSE 流（text/event-stream 有自己的协议形状）、204（无体）、已是外壳的响应（幂等）。
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_unknown_route_404_uses_shell(client: TestClient) -> None:
    """②类收编：不存在的路径返回 404 + 统一外壳（此前是 {"detail":"Not Found"}）。"""
    r = client.get("/api/v1/no-such-thing")
    assert r.status_code == 404, r.text
    body = r.json()
    assert body["code"] == 40400
    assert isinstance(body["message"], str)
    assert body["message"]
    assert "data" in body


def test_method_not_allowed_405_uses_shell(client: TestClient) -> None:
    """②类收编：路径存在但方法不对，405 也走外壳（此前是 {"detail":"Method Not Allowed"}）。"""
    r = client.patch("/api/v1/kbs")  # /api/v1/kbs 只定义了 GET/POST
    assert r.status_code == 405, r.text
    body = r.json()
    assert body["code"] == 40500


def test_chat_nonstream_wrapped(client: TestClient) -> None:
    """成功路径包壳：/chat 非流式此前返回裸 ChatResponse，统一后进外壳。"""
    kb_id = client.post("/api/v1/kbs", json={"name": "kb"}).json()["data"]["id"]
    client.post(
        f"/api/v1/kbs/{kb_id}/documents",
        json={"title": "a.md", "content": "重庆邮电大学人工智能专业复试经验"},
    )
    r = client.post(
        "/api/v1/chat",
        json={"kb_id": kb_id, "question": "复试经验", "stream": False},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert len(body["data"]["sources"]) >= 1


def test_no_double_envelope(client: TestClient) -> None:
    """幂等护栏：handler 已手工包壳的响应（kb create）不许出现两层壳。"""
    r = client.post("/api/v1/kbs", json={"name": "kb", "description": "d"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["code"] == 0
    # 双层壳的样子：data 里又嵌了一层 {code, message, data}
    assert "code" not in body["data"]
    assert body["data"]["name"] == "kb"


def test_204_has_no_envelope(client: TestClient) -> None:
    """204 无响应体，中间件不许给它硬造一个壳。"""
    kb_id = client.post("/api/v1/kbs", json={"name": "kb"}).json()["data"]["id"]
    r = client.delete(f"/api/v1/kbs/{kb_id}")
    assert r.status_code == 204
    assert r.content == b""


def test_health_stays_bare(client: TestClient) -> None:
    """反场景：/health 给监控系统看，保持裸 JSON（包壳会让 Prometheus/探活脚本解析失败）。"""
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_openapi_schema_not_wrapped(client: TestClient) -> None:
    """豁免：/openapi.json 是 Swagger 的输入，包壳直接坏掉文档页。"""
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "openapi" in r.json()


def test_chat_stream_sse_not_wrapped(client: TestClient) -> None:
    """豁免：SSE 流有自己的协议形状（data: ...），不许当 JSON 包壳。"""
    kb_id = client.post("/api/v1/kbs", json={"name": "kb"}).json()["data"]["id"]
    client.post(
        f"/api/v1/kbs/{kb_id}/documents",
        json={"title": "a.md", "content": "后端工程能力需要持续练习"},
    )
    with client.stream(
        "POST",
        "/api/v1/chat",
        json={"kb_id": kb_id, "question": "后端", "stream": True},
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(resp.iter_text())
    assert "data: " in body
    assert "[DONE]" in body
