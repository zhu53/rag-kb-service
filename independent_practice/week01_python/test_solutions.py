import pytest
from solutions import retrieve, count_keywords, split_text, top_words, JobQueue
from solutions import normalize_spaces


def test_retrieve_example():
    documents = ["a cat", "cat cat", "a cat"]
    got = retrieve(documents, "cat", 2)
    expected = [{"content": "cat cat", "score": 2}, {"content": "a cat", "score": 1}]
    assert got == expected


def test_retrieve_empty_documents():
    assert retrieve([], "cat", 2) == []


def test_retrieve_empty_keyword():
    assert retrieve(["a cat", "cat cat"], "", 2) == []


def test_retrieve_top_k_zero():
    assert retrieve(["a cat", "cat cat"], "cat", 0) == []


def test_retrieve_top_k_negative():
    assert retrieve(["a cat", "cat cat"], "cat", -1) == []


def test_retrieve_top_k_larger_than_hits():
    documents = ["a cat", "cat cat", "a cat"]
    got = retrieve(documents, "cat", 10)
    assert got == [
        {"content": "cat cat", "score": 2},
        {"content": "a cat", "score": 1},
        {"content": "a cat", "score": 1},
    ]


def test_retrieve_ties_keep_input_order():
    got = retrieve(["cat", "cat cat", "a cat"], "cat", 3)
    assert got == [
        {"content": "cat cat", "score": 2},
        {"content": "cat", "score": 1},
        {"content": "a cat", "score": 1},
    ]


def test_retrieve_zero_score_excluded():
    got = retrieve(["cat", "no match"], "cat", 5)
    assert got == [{"content": "cat", "score": 1}]


def test_retrieve_does_not_mutate_documents():
    documents = ["a cat", "cat cat", "a cat"]
    before = list(documents)
    retrieve(documents, "cat", 2)
    assert documents == before


def test_retrieve_is_case_sensitive():
    assert retrieve(["CAT"], "cat", 5) == []

def test_count_keywords_example():
    got = count_keywords("cat dog cat", ["cat", "bird"])
    assert got == {"cat": 2, "bird": 0}


def test_count_keywords_empty_text():
    assert count_keywords("", ["cat", "bird"]) == {"cat": 0, "bird": 0}


def test_count_keywords_empty_keywords():
    assert count_keywords("cat dog", []) == {}


def test_count_keywords_duplicate_keywords():
    assert count_keywords("cat dog cat", ["cat", "cat"]) == {"cat": 2}


def test_count_keywords_empty_keyword_ignored():
    assert count_keywords("cat dog", ["cat", ""]) == {"cat": 1}


def test_count_keywords_case_sensitive():
    assert count_keywords("CAT cat", ["cat"]) == {"cat": 1}


def test_count_keywords_non_overlapping():
    assert count_keywords("aaaa", ["aa"]) == {"aa": 2}


def test_count_keywords_does_not_mutate_keywords():
    keywords = ["cat", "bird"]
    before = list(keywords)
    count_keywords("cat dog cat", keywords)
    assert keywords == before

def test_split_text_example():
    assert split_text("abcdefg", 3, 1) == ["abc", "cde", "efg"]

def test_split_text_empty_text():
    assert split_text("ab    cd", 2, 0) == ["ab", "cd"]

def test_top_words_example():
    assert top_words("the cat and the dog the bird", 2) == [("the", 3), ("cat", 1)]

def test_top_words_empty_text():
    assert top_words("", 2) == []

def test_top_words_n_empty_text():
    assert top_words("the cat and the dog the", 0) == []

def test_job_queue_example():
    q = JobQueue()
    q.enqueue("job-1")
    q.enqueue("job-2")
    q.enqueue("job-3")

    q.dequeue()  # "job-1"
    q.pending()  # ["job-1"]
    assert q.pending() == ["job-1"]
    q.dequeue()  # "job-2"
    q.ack("job-1")
    q.pending()  # ["job-2"]
    q.ack("job-2")
    q.pending()  # []
    q.dequeue()  # "job-3"
    with pytest.raises(IndexError):
        q.dequeue()

def test_normalize_spaces_example():
    got = normalize_spaces("  Hello    world\t\nfrom   Python")
    expected = "Hello world from Python"
    assert got == expected

def test_normalize_spaces_empty_text():
    assert normalize_spaces(" \t\n ") == ""

def test_normalize_spaces_no_spaces():
    assert normalize_spaces("one") == "one"
