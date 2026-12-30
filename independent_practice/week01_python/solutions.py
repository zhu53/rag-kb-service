import re
from collections import deque
from typing import Any

def retrieve(documents:list[str], keyword:str, top_k:int) -> list[dict[str, Any]]:
    if keyword == "" or top_k <= 0:
        return []
    results: list[dict[str, Any]] = []
    for document in documents:
        num = document.count(keyword)
        if num > 0:
            results.append({"content": document, "score": num}                                                                                                                                                                                                                                                                                                                                                                                                                                                                            )

    results = sorted(results, key=lambda x: x["score"], reverse=True)
    return results[:top_k]

def count_keywords(text:str, keywords:list[str]) -> dict[str, int]:
    results: dict[str, int] = {}
    keywords = list(dict.fromkeys(keywords))
    for keyword in keywords:
        num = text.count(keyword)
        if keyword != "":
            results[keyword] = results.get(keyword, 0) + num

    return results

def split_text(text:str, chunk_size:int, overlap:int) -> list[str]:
    if chunk_size <= 0 or overlap < 0:
        raise ValueError("chunk_size and overlap must be positive")
    if overlap >= chunk_size:
        raise ValueError("overlap must be less than chunk_size")
    results: list[str] = []
    step: int = chunk_size-overlap
    for i in range(0, len(text), step):
        chunk = text[i:i+chunk_size].strip()
        if chunk:
            results.append(chunk)
        if i+chunk_size >= len(text):
            break
    return results

def top_words(text: str, n: int) -> list[tuple[str, int]]:
    if not isinstance(text, str) or n <= 0:
        return []

    words = text.lower().split()
    if not words:
        return []

    counts: dict[str, int] = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1

    items = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return items[:n]

class JobQueue:
    def __init__(self) -> None:
        self._jobs: deque[str] = deque()
        self._pending: deque[str] = deque()

    def enqueue(self, job: str) -> None:
        self._jobs.append(job)

    def dequeue(self) -> str:
        if not self._jobs:
            raise IndexError("No jobs queued")
        job = self._jobs.popleft()
        self._pending.append(job)
        return job

    def ack(self, job: str) -> None:
        if job not in self._pending:
            raise KeyError("Job not found")
        self._pending.remove(job)

    def pending(self) -> list[str]:
        return list(self._pending)

def normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
