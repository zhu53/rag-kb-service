from typing import Any

def retrieve(documents:list[str], keyword:str, top_k:int) -> list[dict[str, Any]]:
    if keyword == "" or top_k <= 0:
        return []
    results: list[dict[str, Any]] = []
    for document in documents:
        num = document.count(keyword)
        if num > 0:
            results.append({"content": document, "score": num})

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
