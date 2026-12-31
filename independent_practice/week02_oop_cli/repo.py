from typing import Any


class NoteStore:
    def __init__(self) -> None:
        self._storage: list[dict[str, Any]] = []
        self._count: int = 0

    def add(self, title: str, content: str) -> dict[str, Any]:
        if not title.strip() or not content.strip():
            raise ValueError("Title or content cannot be empty")
        self._count += 1
        Note = {"id": self._count, "title": title, "content": content}
        self._storage.append(Note)
        return dict(Note)

    def list_all(self) -> list[dict[str, Any]]:
        return [dict(n) for n in self._storage]

    def search(self, keyword: str) -> list[dict[str, Any]]:
        kw = keyword.lower()
        if not kw:
            return []
        hits = [
            dict(n) for n in self._storage if kw in (n["title"]+n["content"]).lower()
        ]
        return hits

    def delete(self, note_id: int) -> dict[str, Any]:
        for index, item in enumerate(self._storage):
            if item["id"] == note_id:
                return dict(self._storage.pop(index))
        raise KeyError("Note id not found")
