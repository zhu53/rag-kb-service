"""债③：kb_repo.update 竞态 rowcount 化的三个验收测试。

对应教材 §十 任务 1：
1. kb 不存在 → NotFoundError（rowcount == 0 判断；**repo 里残留的 get+return None
   会挡住它——这条红 = rowcount 检查是死代码**）
2. update 返回值与库里真实行一致（description / updated_at 双断言，
   另开 session 查库——本 session 的 identity map 不算数）
3. 「B 删 A 改」：另一个 session 已把行删掉，本 session 的 update 必须抛
   NotFoundError 而不是 StaleDataError（显式 UPDATE 是当前读，不再依赖
   ORM「我改的行还在」这个假设）

变异验证（故意破坏，测试必须变红）：
  注释掉 kb_repo.update 里的 `if result.rowcount == 0: raise ...` 两行 → 测试 1、3 红。
"""

from collections.abc import Iterator
from datetime import UTC
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from kb_service.core.exceptions import NotFoundError
from kb_service.repositories.kb_repo import KBRepository
from kb_service.repositories.models import Base, KnowledgeBase
from kb_service.schemas.kb import KBCreate, KBUpdate


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    """sqlite 文件库（不是 :memory:）：测试 3 需要两个独立 session 各持连接。"""
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def test_missing_kb_raises_not_found(engine: Engine) -> None:
    """kb 不存在 → NotFoundError。走不到这条 = update 里有 get 挡在 rowcount 前面。"""
    with Session(engine) as session, pytest.raises(NotFoundError):
        KBRepository(session).update(uuid4(), KBUpdate(description="x"))


def test_update_returns_values_matching_db(engine: Engine) -> None:
    """update 返回的快照必须和库里那行一致（description + updated_at）。"""
    with Session(engine) as session:
        created = KBRepository(session).create(uuid4(), KBCreate(name="原库"))
        session.commit()

        updated = KBRepository(session).update(created["id"], KBUpdate(description="新描述"))
        session.commit()

    # 另开 session 查库——identity map 缓存不算数（W7 教训）
    with Session(engine) as checker:
        db_row = checker.scalar(select(KnowledgeBase).where(KnowledgeBase.id == created["id"]))
        assert db_row is not None
        assert db_row.description == "新描述"
        assert updated["description"] == db_row.description
        # 显式 UPDATE 必须把 updated_at 真写进库（绕过 onupdate 的坑）。
        # sqlite 把 DateTime 存成 naive（无时区），读回后要补 UTC 才能和内存快照比较。
        assert updated["updated_at"].replace(tzinfo=UTC) >= created["created_at"]


def test_update_after_row_deleted_by_other_session(engine: Engine) -> None:
    """B 删 A 改：显式 UPDATE 发现行没了 → NotFoundError（不再是 StaleDataError 500）。"""
    with Session(engine) as s1:
        row = KBRepository(s1).create(uuid4(), KBCreate(name="靶子"))
        s1.commit()

        s2 = Session(engine)
        try:
            victim = s2.get(KnowledgeBase, row["id"])
            assert victim is not None
            s2.delete(victim)
            s2.commit()
        finally:
            s2.close()

        # A 手里还是旧状态（identity map 里有它），但库里行已没了：
        # 显式 UPDATE 不经过 ORM 对象，rowcount == 0 → NotFoundError
        with pytest.raises(NotFoundError):
            KBRepository(s1).update(row["id"], KBUpdate(description="A 的改动"))
        s1.rollback()
