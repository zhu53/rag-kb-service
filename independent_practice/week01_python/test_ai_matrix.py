"""W1-D2 用例矩阵（AI 补，用户 30min 审这份，不打勾不算过）。

每个用例 docstring 标「打中契约哪条」；你自己的 2–3 条留在 test_solutions.py。
"""

import pytest

from solutions import JobQueue, split_text, top_words


def test_split_text_example():
    """契约·例子：步长 = chunk_size - overlap。"""
    assert split_text("abcdefg", 3, 1) == ["abc", "cde", "efg"]


def test_split_text_empty():
    """契约·空文本 -> []。"""
    assert split_text("", 3, 1) == []


def test_split_text_single_char():
    """契约·短于 chunk_size：1 个字符也要返回 1 块。"""
    assert split_text("a", 3, 1) == ["a"]


def test_split_text_shorter_than_chunk():
    """契约·短于 chunk_size：整段一块。"""
    assert split_text("ab", 5, 0) == ["ab"]


def test_split_text_all_whitespace_chunks_dropped():
    """契约·过滤：所有窗口都是空白 -> []。"""
    assert split_text("   ", 2, 0) == []


def test_split_text_whitespace_only_window_dropped():
    """契约·过滤：纯空白窗口不进结果，其余保留。"""
    assert split_text("ab    cd", 2, 0) == ["ab", "cd"]


def test_split_text_strips_each_chunk():
    """契约·每块要去掉首尾空白。"""
    assert split_text(" abc ", 5, 0) == ["abc"]


def test_split_text_no_overlap_no_duplicate():
    """契约·overlap=0 时相邻块不重不漏。"""
    assert split_text("abcdef", 3, 0) == ["abc", "def"]


def test_split_text_overlap_shared_chars():
    """契约·overlap=2：相邻块共享 2 个字符。"""
    assert split_text("abcdef", 4, 2) == ["abcd", "cdef"]


def test_split_text_stops_at_tail():
    """契约·停止条件：这一块已经盖到文本末尾就停，不再多切尾巴。"""
    assert split_text("abcdefg", 3, 2) == ["abc", "bcd", "cde", "def", "efg"]


def test_split_text_invalid_chunk_size():
    """契约·非法参数：chunk_size <= 0 -> ValueError。"""
    for bad in (0, -1):
        with pytest.raises(ValueError):
            split_text("abcdef", bad, 0)


def test_split_text_invalid_overlap():
    """契约·非法参数：overlap >= chunk_size 或 < 0 -> ValueError。"""
    for bad in (3, 4, -1):
        with pytest.raises(ValueError):
            split_text("abcdef", 3, bad)


# ---- top_words 矩阵（打中契约哪条写在 docstring）----


def test_top_words_example():
    """契约·例子：按次数降序；同频取首次出现靠前的。"""
    assert top_words("the cat and the dog the", 2) == [("the", 3), ("cat", 1)]


def test_top_words_empty():
    """契约·空文本 -> []。"""
    assert top_words("", 3) == []


def test_top_words_whitespace_only():
    """契约·全是空白（含换行/Tab）-> []。"""
    assert top_words("   \n\t  ", 3) == []


def test_top_words_n_not_positive():
    """契约·n <= 0 -> []。"""
    for bad in (0, -1, -5):
        assert top_words("a b c", bad) == []


def test_top_words_n_larger_than_distinct():
    """契约·n 大于不同词的个数 -> 返回全部，且仍是排好序的。"""
    assert top_words("b a c a b", 10) == [("b", 2), ("a", 2), ("c", 1)]


def test_top_words_n_equals_distinct():
    """契约·n 正好等于不同词个数 -> 全部；截断不丢也不多。"""
    assert top_words("x y x", 2) == [("x", 2), ("y", 1)]


def test_top_words_case_insensitive():
    """契约·归一化：统一转小写，The/the/THE 算同一个词。"""
    assert top_words("The the THE dog Dog cat", 5) == [("the", 3), ("dog", 2), ("cat", 1)]


def test_top_words_tie_keeps_first_appearance():
    """契约·同次数按首次出现先后：b 先出现，同分时 b 在 a 前（按字母序反而会错）。"""
    got = top_words("b a c a b", 3)
    assert got == [("b", 2), ("a", 2), ("c", 1)]


def test_top_words_repeated_whitespace_and_newlines():
    """契约·按空白切分：连续空格/换行/Tab 不产生空词、不合并词。"""
    assert top_words("a  b\n\ta   b", 5) == [("a", 2), ("b", 2)]


def test_top_words_leading_trailing_whitespace():
    """契约·首尾空白不影响；n=1 只取第一个。"""
    assert top_words("  cat dog  ", 1) == [("cat", 1)]


def test_top_words_returns_list_of_tuples():
    """契约·返回类型是 list[tuple[str, int]]，不是 dict / list[list]。"""
    got = top_words("a b a", 2)
    assert isinstance(got, list)
    assert all(isinstance(item, tuple) and len(item) == 2 for item in got)
    assert all(isinstance(w, str) and isinstance(c, int) for w, c in got)


def test_top_words_n_zero_with_text_returns_empty_list_type():
    """契约·n<=0 的返回值是空 list（不是 None）。"""
    got = top_words("a b", 0)
    assert got == [] and isinstance(got, list)


# ---- JobQueue 矩阵（打中契约哪条写在 docstring）----


def test_job_queue_new_instance_is_empty():
    """契约·构造：新实例 pending 为空，排队为空（dequeue 抛 IndexError）。"""
    q = JobQueue()
    assert q.pending() == []
    with pytest.raises(IndexError):
        q.dequeue()


def test_job_queue_fifo_order():
    """契约·dequeue 取最早入队的那条（FIFO）。"""
    q = JobQueue()
    for name in ("a", "b", "c"):
        q.enqueue(name)
    assert [q.dequeue(), q.dequeue(), q.dequeue()] == ["a", "b", "c"]


def test_job_queue_dequeue_moves_to_pending_in_order():
    """契约·dequeue 后进 pending，按 dequeue 的先后顺序排。"""
    q = JobQueue()
    for name in ("a", "b", "c"):
        q.enqueue(name)
    q.dequeue()
    q.dequeue()
    assert q.pending() == ["a", "b"]


def test_job_queue_dequeue_empty_after_drained():
    """契约·队列被取空后再 dequeue -> IndexError（不是取走就丢，也不是返回 None）。"""
    q = JobQueue()
    q.enqueue("only")
    assert q.dequeue() == "only"
    with pytest.raises(IndexError):
        q.dequeue()


def test_job_queue_ack_removes_from_pending():
    """契约·ack 把 job 从 pending 删掉；其他 pending 不动。"""
    q = JobQueue()
    q.enqueue("a")
    q.enqueue("b")
    q.dequeue()
    q.dequeue()
    q.ack("a")
    assert q.pending() == ["b"]
    q.ack("b")
    assert q.pending() == []


def test_job_queue_ack_unknown_raises_key_error():
    """契约·ack 一个不在 pending 的名字 -> KeyError（两点：完全没见过 / 还在排队没 dequeue）。"""
    q = JobQueue()
    with pytest.raises(KeyError):
        q.ack("ghost")
    q.enqueue("waiting")
    with pytest.raises(KeyError):
        q.ack("waiting")   # 还在排队，不在 pending


def test_job_queue_ack_twice_raises_key_error():
    """契约·同一条 ack 两次：第二次 pending 里已没有它 -> KeyError。"""
    q = JobQueue()
    q.enqueue("a")
    q.dequeue()
    q.ack("a")
    with pytest.raises(KeyError):
        q.ack("a")


def test_job_queue_duplicate_names_ack_removes_earliest():
    """契约·重名：pending 保留两条；ack 一次只删最早那条，其余还在。"""
    q = JobQueue()
    q.enqueue("a")
    q.enqueue("a")
    q.enqueue("b")
    q.dequeue()
    q.dequeue()
    q.dequeue()
    assert q.pending() == ["a", "a", "b"]
    q.ack("a")
    assert q.pending() == ["a", "b"]
    q.ack("a")
    assert q.pending() == ["b"]


def test_job_queue_duplicate_names_pending_keeps_both():
    """契约·重名：pending 是 list 语义（可重复），不是 set/dict 去重。"""
    q = JobQueue()
    q.enqueue("x")
    q.enqueue("x")
    q.dequeue()
    q.dequeue()
    assert q.pending() == ["x", "x"]


def test_job_queue_pending_returns_copy():
    """契约·pending() 返回副本：改返回的列表、甚至改里面的元素都不影响队列内部。"""
    q = JobQueue()
    q.enqueue("a")
    q.dequeue()
    snapshot = q.pending()
    snapshot.append("injected")
    snapshot.clear()
    assert q.pending() == ["a"]


def test_job_queue_instances_are_isolated():
    """契约·隔离：两个实例互不影响。"""
    q1 = JobQueue()
    q2 = JobQueue()
    q1.enqueue("only-in-q1")
    q1.dequeue()
    assert q1.pending() == ["only-in-q1"]
    assert q2.pending() == []
    with pytest.raises(IndexError):
        q2.dequeue()


def test_job_queue_enqueue_after_drain():
    """契约·取空之后还能继续 enqueue / dequeue / ack，状态机没卡死。"""
    q = JobQueue()
    q.enqueue("a")
    q.dequeue()
    q.ack("a")
    q.enqueue("b")
    assert q.dequeue() == "b"
    assert q.pending() == ["b"]
