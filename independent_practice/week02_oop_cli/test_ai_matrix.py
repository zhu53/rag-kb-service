"""W2-D1 AI 用例矩阵：按题面硬契约 + 推荐自定契约（A/A/A，空输入抛 ValueError）逐条判。"""

import pytest

from repo import NoteStore


# ── 实例隔离 & id ────────────────────────────────────────────────
def test_instances_isolated():
    """契约·__init__：两个实例互不影响。"""
    a, b = NoteStore(), NoteStore()
    a.add("A", "x")
    assert a.list_all() != [] and b.list_all() == []


def test_id_starts_at_one_and_increments():
    """契约·add：id 从 1 递增且同实例内不重复。"""
    s = NoteStore()
    ids = [s.add(f"t{i}", "c")["id"] for i in range(3)]
    assert ids == [1, 2, 3]


def test_id_not_reused_after_delete():
    """自定契约 A：删除后 id 不复用。"""
    s = NoteStore()
    s.add("a", "1")
    s.add("b", "2")
    s.delete(1)
    assert s.add("c", "3")["id"] == 3


# ── 副本（硬契约）─────────────────────────────────────────────────
def test_add_returns_copy():
    """契约·add 返回副本：改返回 dict 不能改到内部。"""
    s = NoteStore()
    got = s.add("Cat", "a pet")
    got["title"] = "HACK"
    got["id"] = 999
    assert s.list_all() == [{"id": 1, "title": "Cat", "content": "a pet"}]


def test_list_all_returns_copy_clear():
    """契约·list_all 返回副本：clear() 不能清空内部。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.list_all().clear()
    assert len(s.list_all()) == 1


def test_search_returns_copy():
    """契约·search 返回副本：改命中项不能改到内部。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    hits = s.search("cat")
    hits[0]["content"] = "HACK"
    assert s.list_all()[0]["content"] == "a pet"


def test_delete_returns_copy():
    """契约·delete 返回被删那条副本：改它不影响内部剩余笔记。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.add("Dog", "a pet")
    removed = s.delete(1)
    removed["title"] = "HACK"
    assert s.list_all() == [{"id": 2, "title": "Dog", "content": "a pet"}]


# ── 输入校验 ─────────────────────────────────────────────────────
def test_blank_content_raises_without_consuming_id():
    """自定输入校验：content 空/纯空白抛 ValueError 且不消耗 id。"""
    s = NoteStore()
    with pytest.raises(ValueError):
        s.add("title", "   ")
    assert s.list_all() == []
    assert s.add("title", "ok")["id"] == 1


def test_empty_title_raises():
    """自定输入校验：title 空串抛 ValueError。"""
    s = NoteStore()
    with pytest.raises(ValueError):
        s.add("", "ok")


def test_add_does_not_mutate_args():
    """契约·不变式：不修改入参。"""
    s = NoteStore()
    title, content = "Cat", "a pet"
    s.add(title, content)
    assert (title, content) == ("Cat", "a pet")


# ── search（自定契约 A：title+content、不区分大小写、空关键词 []）──
def test_search_matches_title_case_insensitive():
    """自定契约 A：title 命中，不区分大小写。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.add("Dog", "another")
    assert [n["id"] for n in s.search("CAT")] == [1]


def test_search_matches_content():
    """自定契约 A：content 命中。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.add("Dog", "another")
    assert [n["id"] for n in s.search("PET")] == [1]


def test_search_empty_keyword_returns_empty():
    """契约·空关键词返回 []，不是「全部命中」。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    assert s.search("") == []
    assert s.search("  ") == []


def test_search_no_hit_and_order():
    """契约·无命中返回 []；命中按添加顺序。"""
    s = NoteStore()
    s.add("Cat", "x")
    s.add("Cat too", "y")
    s.add("Dog", "z")
    assert s.search("cat") == [
        {"id": 1, "title": "Cat", "content": "x"},
        {"id": 2, "title": "Cat too", "content": "y"},
    ]
    assert s.search("bird") == []


# ── delete（自定契约 A：不存在抛 KeyError）────────────────────────
def test_delete_existing_returns_removed():
    """契约·delete 删掉指定 id 并返回被删那条。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.add("Dog", "a pet")
    assert s.delete(1) == {"id": 1, "title": "Cat", "content": "a pet"}
    assert s.list_all() == [{"id": 2, "title": "Dog", "content": "a pet"}]


def test_delete_unknown_raises_key_error():
    """自定契约 A：不存在的 id 抛 KeyError。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    with pytest.raises(KeyError):
        s.delete(99)
    assert len(s.list_all()) == 1


def test_delete_twice_raises_key_error():
    """自定契约 A：同一 id 删第二次抛 KeyError。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    s.delete(1)
    with pytest.raises(KeyError):
        s.delete(1)
