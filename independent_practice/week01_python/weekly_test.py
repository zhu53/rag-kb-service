import re, pytest
from collections import defaultdict
from typing import List

def normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()

def second_largest(nums: List[int]) -> int | None:
    distinct = set(nums)
    if len(distinct) <= 1:
        return None
    return sorted(distinct, reverse=True)[1]

def group_by_length(words: list[str]) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {}
    for word in words:
        result.setdefault(len(word), []).append(word)
    return result

def merge_counts(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    result = defaultdict(int)
    for key, value in a.items():
        result[key] = value
    for key, value in b.items():
        result[key] += value
    return result

class BankAccount:
    def __init__(self, owner: str, opening: int = 0) -> None:
        if opening < 0:
            raise ValueError("opening must be positive")
        self._opening = opening
        self.owner = owner

    def deposit(self, amount: int) -> None:
        if amount <=0:
            raise ValueError("amount must be positive")
        self._opening += amount

    def withdraw(self, amount: int) -> None:
        if amount <=0:
            raise ValueError("amount must be positive")
        if amount > self._opening:
            raise ValueError("amount exceeds opening")
        self._opening -= amount

    def balance(self) -> int:
        return self._opening

def test_function():
    assert normalize_spaces("  Hello    world\t\nfrom   Python") == "Hello world from Python"
    assert normalize_spaces(" \t\n ") == ""
    assert normalize_spaces("one") == "one"

    assert second_largest([3, 1, 3, 2]) == 2
    assert second_largest([5, 5]) == None
    assert second_largest([]) == None
    assert second_largest([-1, -2]) == -2

    assert (group_by_length(["cat", "a", "bird", "no", "dog", "cat"]) ==
            {3: ["cat", "dog", "cat"], 1: ["a"], 4: ["bird"], 2: ["no"]})
    assert group_by_length(["", "a"]) == {0: [""], 1: ["a"]}
    assert group_by_length([]) == {}

    assert merge_counts({"apple": 2, "pear": 1}, {"pear": 3, "kiwi": 1}) == {"apple": 2, "pear": 4, "kiwi": 1}
    assert merge_counts({}, {}) == {}

    acc = BankAccount("john", 100)
    acc.deposit(10)
    assert acc.balance() == 110
    acc.withdraw(20)
    assert acc.balance() == 90
    with pytest.raises(ValueError):
        acc.deposit(-1)
    with pytest.raises(ValueError):
        acc.withdraw(1000)
    with pytest.raises(ValueError):
        BankAccount("bob", -100)
    assert BankAccount("Zero").balance() == 0
