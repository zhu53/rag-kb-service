"""你自己写的边界用例：从契约表逐行转成 assert（保留原有那条）。"""

import pytest

from repo import NoteStore


def test_note_store():
    note = NoteStore()
    note.add("A", "first")
    assert note.list_all() == [{"id": 1, "title": "A", "content": "first"}]


def test_list_all_returns_copy():
    """契约·返回副本：外部改返回值 / append / clear 都不能影响内部。"""
    s = NoteStore()
    s.add("Cat", "a pet")
    got = s.list_all()
    got[0]["title"] = "HACK"
    got.append({"id": 99, "title": "X", "content": "Y"})
    assert s.list_all() == [{"id": 1, "title": "Cat", "content": "a pet"}]


def test_blank_title_raises_without_consuming_id():
    """契约·非法输入抛 ValueError 且不消耗 id（下一条仍是 id=1）。"""
    s = NoteStore()
    with pytest.raises(ValueError):
        s.add("   ", "some content")
    assert s.list_all() == []
    assert s.add("OK", "content")["id"] == 1
