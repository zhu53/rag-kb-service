"""TODO(W8) 销账：统计接口时间窗过滤的验收测试（方案甲）。

覆盖：无过滤总数 / created_after 生效 / created_before 生效 / 排除他人 / 闭区间含边界。

变异验证（改坏 repo 的 where，本文件必须红）：
- `created_at >= created_after` 改成 `<=`  -> test_count_created_after_filters 红
- `created_at <= created_before` 改成 `>`  -> test_count_created_before_filters 红
- 任意一个 where 整条删掉                   -> 对应用例红
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from kb_service.repositories.models import KnowledgeBase

TEST_UID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_UID = UUID("22222222-2222-4222-8222-222222222222")


def _add_kb(db: Session, owner_id: UUID, name: str, when: datetime) -> None:
    db.add(
        KnowledgeBase(
            owner_id=owner_id,
            name=name,
            description=None,
            doc_count=0,
            created_at=when,
            updated_at=when,
        )
    )


def test_count_no_filter(client: TestClient) -> None:
    for i in range(3):
        client.post("/api/v1/kbs", json={"name": f"kb-{i}"})
    assert client.get("/api/v1/kbs/stats/count").json()["data"] == {"count": 3}


def test_count_created_after_filters(client: TestClient, db: Session) -> None:
    """cutoff 两侧各放数据：>= 应只数到右侧那 1 条。

    变异验证：>= 改成 <= 后会数到左侧 2 条 -> 本用例红。
    （坑 2-2 的教训：旧版左侧只有 1 条，>= 和 <= 都数到 1 条，变异不红。）
    """
    now = datetime.now(UTC)
    for name, when in [
        ("old-1", now - timedelta(days=10)),
        ("old-2", now - timedelta(days=8)),
        ("new", now),
    ]:
        _add_kb(db, TEST_UID, name, when)
    db.commit()
    cutoff = (now - timedelta(days=5)).isoformat()
    resp = client.get("/api/v1/kbs/stats/count", params={"created_after": cutoff})
    assert resp.json()["data"] == {"count": 1}


def test_count_created_before_filters(client: TestClient, db: Session) -> None:
    """created_before 生效：只数到 cutoff 之前（含当刻）的 2 条。

    这条是坑 2-1 的守门人：API 层漏传 created_before 时返回全量 3 -> 本用例红。
    变异验证：<= 改成 > 后只剩右侧 1 条 -> 本用例红。
    """
    now = datetime.now(UTC)
    for name, when in [
        ("old-1", now - timedelta(days=10)),
        ("old-2", now - timedelta(days=8)),
        ("new", now),
    ]:
        _add_kb(db, TEST_UID, name, when)
    db.commit()
    cutoff = (now - timedelta(days=5)).isoformat()
    resp = client.get("/api/v1/kbs/stats/count", params={"created_before": cutoff})
    assert resp.json()["data"] == {"count": 2}


def test_count_created_after_excludes_other_users(client: TestClient, db: Session) -> None:
    now = datetime.now(UTC)
    _add_kb(db, OTHER_UID, "other", now)
    db.commit()
    cutoff = (now - timedelta(days=1)).isoformat()
    mine = client.get("/api/v1/kbs/stats/count", params={"created_after": cutoff})
    assert mine.json()["data"] == {"count": 0}


def test_count_boundary_inclusive(client: TestClient, db: Session) -> None:
    """闭区间语义：created_at 恰好等于边界的那条必须被数到。

    开区间和闭区间的差别只在边界这一个点上，所以必须有一条"正好卡在边界上"的数据
    ——没有这条数据，>= 写成 > 没人发现。
    变异验证：>= 改成 > 后边界这条数不到 -> 本用例红。
    时间取整秒，避免 DATETIME 截断微秒带来的精度噪声。
    """
    edge = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    _add_kb(db, TEST_UID, "on-edge", edge)
    db.commit()
    resp = client.get("/api/v1/kbs/stats/count", params={"created_after": edge.isoformat()})
    assert resp.json()["data"] == {"count": 1}
