"""W1 周测隐藏矩阵：按周测题面契约逐条判，不改动 weekly_test.py。"""

import pytest

from weekly_test import (
    BankAccount,
    group_by_length,
    merge_counts,
    normalize_spaces,
    second_largest,
)


# ── 题 1 normalize_spaces ──────────────────────────────────────────
def test_ns_empty():
    assert normalize_spaces("") == ""


def test_ns_all_whitespace():
    assert normalize_spaces(" \t\n\r \t") == ""


def test_ns_mixed_whitespace_and_edges():
    assert normalize_spaces(" \t Hello \n\n  world\r\t ") == "Hello world"


def test_ns_no_extra():
    assert normalize_spaces("one") == "one"


def test_ns_keeps_case_and_punct():
    assert normalize_spaces("  Cat,  DOG!  ") == "Cat, DOG!"


# ── 题 2 second_largest ────────────────────────────────────────────
def test_sl_empty():
    assert second_largest([]) is None


def test_sl_single():
    assert second_largest([5]) is None


def test_sl_all_equal():
    assert second_largest([5, 5, 5]) is None


def test_sl_duplicate_max():
    assert second_largest([3, 3, 2, 2, 1]) == 2


def test_sl_negatives():
    assert second_largest([-1, -2, -3, -2]) == -2


def test_sl_mixed_signs():
    assert second_largest([0, -10, 7, 7, 3]) == 3


def test_sl_does_not_mutate_input():
    nums = [3, 1, 3, 2]
    second_largest(nums)
    assert nums == [3, 1, 3, 2]


# ── 题 3 group_by_length ───────────────────────────────────────────
def test_gbl_empty():
    assert group_by_length([]) == {}


def test_gbl_empty_string_is_a_word():
    assert group_by_length(["", "a"]) == {0: [""], 1: ["a"]}


def test_gbl_key_insertion_order():
    got = group_by_length(["cat", "a", "bird", "no", "dog"])
    assert list(got.keys()) == [3, 1, 4, 2]
    assert got == {3: ["cat", "dog"], 1: ["a"], 4: ["bird"], 2: ["no"]}


def test_gbl_keeps_duplicates_and_within_group_order():
    assert group_by_length(["a", "bb", "a", "cc", "d"]) == {
        1: ["a", "a", "d"],
        2: ["bb", "cc"],
    }


def test_gbl_does_not_mutate_input():
    words = ["cat", "a", "bird"]
    group_by_length(words)
    assert words == ["cat", "a", "bird"]


# ── 题 4 merge_counts ──────────────────────────────────────────────
def test_mc_example_and_key_order():
    got = merge_counts({"apple": 2, "pear": 1}, {"pear": 3, "kiwi": 1})
    assert got == {"apple": 2, "pear": 4, "kiwi": 1}
    assert list(got.keys()) == ["apple", "pear", "kiwi"]


def test_mc_both_empty():
    assert merge_counts({}, {}) == {}


def test_mc_one_empty():
    assert merge_counts({"a": 1}, {}) == {"a": 1}
    assert merge_counts({}, {"b": 2}) == {"b": 2}


def test_mc_key_order_when_b_has_earlier_keys():
    got = merge_counts({"x": 1, "y": 2}, {"b": 9, "y": 3, "a": 4})
    assert list(got.keys()) == ["x", "y", "b", "a"]


def test_mc_does_not_mutate_inputs_or_alias():
    a, b = {"apple": 2, "pear": 1}, {"pear": 3, "kiwi": 1}
    got = merge_counts(a, b)
    got["apple"] = 999
    got["new"] = 1
    assert a == {"apple": 2, "pear": 1}
    assert b == {"pear": 3, "kiwi": 1}


# ── 题 5 BankAccount ───────────────────────────────────────────────
def test_ba_owner_attribute():
    acc = BankAccount("Amy", 100)
    assert acc.owner == "Amy"


def test_ba_default_opening():
    acc = BankAccount("Zero")
    assert acc.balance() == 0
    assert isinstance(acc.balance(), int)


def test_ba_negative_opening_raises():
    with pytest.raises(ValueError):
        BankAccount("Bob", -5)


def test_ba_deposit_and_withdraw():
    acc = BankAccount("Amy", 100)
    acc.deposit(50)
    assert acc.balance() == 150
    acc.withdraw(20)
    assert acc.balance() == 130


def test_ba_failed_ops_keep_balance():
    acc = BankAccount("Amy", 100)
    for bad in (lambda: acc.deposit(0), lambda: acc.deposit(-1),
                lambda: acc.withdraw(0), lambda: acc.withdraw(-1),
                lambda: acc.withdraw(101)):
        with pytest.raises(ValueError):
            bad()
        assert acc.balance() == 100


def test_ba_withdraw_exact_balance():
    acc = BankAccount("Amy", 100)
    acc.withdraw(100)
    assert acc.balance() == 0


def test_ba_instances_isolated():
    a, b = BankAccount("A", 100), BankAccount("B", 10)
    a.deposit(50)
    b.withdraw(5)
    assert (a.balance(), b.balance()) == (150, 5)
    assert (a.owner, b.owner) == ("A", "B")
