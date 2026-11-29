"""债① 验收：唯一约束撞车必须 409，不是 500（W8-D1 清债槽）。

打真路径：`POST /api/v1/kbs` 同 owner 同名建两次，第二次撞 `uq_kb_owner_name`
→ repo 层抛 IntegrityError → main.py 的 exception_handler 翻译成 409。

测试环境是 conftest override 的 sqlite（话术 "UNIQUE constraint failed: ..."）；
MySQL 上话术是 "Duplicate entry ... for key ..."——handler 两种都认，本测试只
覆盖 sqlite 路径，方言兼容性由探针读数（D1-实测记录）佐证。

注意别自己 TestClient(create_app())——2026-11-19 CI #43 的教训，
见 test_dev_token.py 文件头。
"""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError

from kb_service.schemas.kb import KBCreate, KBOut
from kb_service.services.kb_service import KBService


def test_duplicate_kb_name_returns_409(client: TestClient) -> None:
    payload = {"name": "dup-conflict-kb"}

    r1 = client.post("/api/v1/kbs", json=payload)
    assert r1.status_code == 201, f"第一次创建就应该成功：{r1.text[:300]}"

    r2 = client.post("/api/v1/kbs", json=payload)
    assert r2.status_code == 409, (
        f"第二次同名必须 409（不是 {r2.status_code}）——约束冲突被当成服务器故障了：{r2.text[:300]}"
    )
    body = r2.json()
    assert body["code"] == 40900
    assert "冲突" in body["message"] or "存在" in body["message"]


def test_non_unique_integrity_error_still_raises(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """范围控制：非唯一约束的 IntegrityError 不被误译成 409。

    项目里没有外键可撞，用 monkeypatch 让 service.create 直接抛一个
    "foreign key" 语义的 IntegrityError。handler 应该不认识它 → 重新抛出
    → TestClient(raise_server_exceptions=True) 下直接传到测试端。
    """

    def bomb(self: KBService, owner_id: UUID, data: KBCreate) -> KBOut:
        raise IntegrityError("stmt", {}, Exception("foreign key constraint failed"))

    monkeypatch.setattr(KBService, "create", bomb)
    with pytest.raises(IntegrityError):
        client.post("/api/v1/kbs", json={"name": "fk-bomb"})


def test_unique_constraints_exist_in_schema(db_engine: Engine) -> None:
    """债⑤·B 靶（W8-D6）：唯一约束是行为测试看不见的屏障，用结构断言直接钉 schema。

    行为测试（上面的 409 用例）只验证"约束存在时的行为"；把约束从 models.py 删掉后，
    重名能建成功、409 测试会红——但前提是有人写了行为测试。结构断言补的是另一层：
    **不管行为测没测到，schema 里这三个屏障必须存在**。

    - uq_kb_owner_name (owner_id, name)：同 owner 重名 409 的源头（债①）
    - uq_user_email：一个邮箱一个账号
    - token_hash（refresh_tokens）：票查找唯一命中、hash 碰撞不串票的屏障
    """
    insp = inspect(db_engine)

    kb = {c["name"]: set(c["column_names"]) for c in insp.get_unique_constraints("knowledge_bases")}
    assert kb.get("uq_kb_owner_name") == {"owner_id", "name"}, (
        f"knowledge_bases 缺 uq_kb_owner_name（实际唯一约束：{kb}）——"
        "重名 KB 将能建成功，409 翻译逻辑再对也没东西可翻译（债⑤·B 靶）"
    )

    users = {c["name"]: set(c["column_names"]) for c in insp.get_unique_constraints("users")}
    assert users.get("uq_user_email") == {"email"}, (
        f"users 缺 uq_user_email（实际：{users}）——同一邮箱可注册多个账号"
    )

    rt_columns = {tuple(c["column_names"]) for c in insp.get_unique_constraints("refresh_tokens")}
    assert ("token_hash",) in rt_columns, (
        f"refresh_tokens.token_hash 不是唯一的（实际：{rt_columns}）——"
        "get_by_hash 可能命中多行，票的查找语义就散了"
    )
