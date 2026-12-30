"""Policy retrieval over the pack's markdown: one passage per `## <SECTION-ID> Title`, in-force documents only.

A small BM25 index needs no Azure service, adds no network hop to a live call and is identical in tests, evals and
production. For a larger corpus, keep `search()` and `section()` and call your own index inside them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

PUBLISHED, INACTIVE = "published", {"draft", "superseded", "retired", "withdrawn"}
SECTION_ID = re.compile(r"[A-Z]{2,6}-\d+(?:\.\d+)?")
_WORD = re.compile(r"[a-z0-9]{2,}")
_STOP = frozenset("""a again an and any are as at be been but by can did do does for from get got had has have how i if
in into is it its just may me my no not of on or our please so than that the their them then there they this to too up
us was we what when where which who why will with would you your""".split())


def _stem(word: str) -> str:
    """What the forms of a word have in common: cancel, cancelled and cancelling, or change, changes and changing."""
    for suffix in ("ations", "ation", "ings", "ing", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    if len(word) > 3 and word[-1] == word[-2]:
        word = word[:-1]
    return word[:-1] if len(word) > 3 and word[-1] in "ey" else word


def tokens(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower().replace("'", "")) if w not in _STOP]


def front_matter(text: str) -> tuple[dict, str]:
    """Split flat `key: value` front matter (with `[a, b]` lists) from a markdown body."""
    match = re.match(r"---\n(.*?)\n---\n?(.*)", text.replace("\r\n", "\n"), re.S)
    if not match:
        return {}, text
    meta: dict = {}
    for key, raw in re.findall(r"^(\w+):\s*(.+?)\s*$", match.group(1), re.M):
        value = raw.strip("'\"")
        is_list = value.startswith("[") and value.endswith("]")
        meta[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()] if is_list else value
    return meta, match.group(2)


def in_force(folder: Path, as_of: date) -> list[dict]:
    """Every passage in force on `as_of`. Front matter controls the lifecycle, and every field is optional.

    status      draft | superseded | retired | withdrawn: excluded. Anything else is a mistake, except published
    effective   excluded before this ISO date, so a new version can ship ahead of time
    expires     excluded from this ISO date
    supersedes  document or section ids this document replaces while it is in force
    """
    today, documents = as_of.isoformat(), []
    for path in sorted(folder.glob("*.md")):
        meta, body = front_matter(path.read_text(encoding="utf-8-sig"))
        effective, expires = str(meta.get("effective", "")), str(meta.get("expires", ""))
        if str(meta.get("status", "")).lower() in INACTIVE:
            continue
        if (effective and effective > today) or (expires and expires <= today):
            continue
        documents.append((path, meta, body))
    replaced: set[str] = set()
    for _, meta, _ in documents:
        listed = meta.get("supersedes", [])
        replaced.update(listed if isinstance(listed, list) else [listed])
    passages = []
    for path, meta, body in documents:
        document = str(meta.get("id", path.stem))
        if document in replaced:
            continue
        for chunk in re.split(r"(?m)^## ", body)[1:]:
            heading, _, content = chunk.partition("\n")
            match = SECTION_ID.match(heading)
            if not match or match.group() in replaced:
                continue
            passages.append({
                "section": match.group(), "title": heading[match.end():].strip(),
                "text": " ".join(content.split()), "document": document, "topic": str(meta.get("title", "")),
                "source": path.name,
                "version": str(meta.get("version", "")), "effective": str(meta.get("effective", "")),
                "owner": str(meta.get("owner", "")),
            })
    return passages


class Knowledge:
    def __init__(self, folder: Path, today: Callable[[], date]):
        self._folder, self._today = folder, today
        self._built: date | None = None
        self._passages: list[dict] = []
        self._tokens: list[list[str]] = []

    def passages(self) -> list[dict]:
        today = self._today()
        if self._built != today:
            passages = in_force(self._folder, today)
            self._tokens = [tokens(f"{p['topic']} {p['title']} {p['title']} {p['text']}") for p in passages]
            self._passages, self._built = passages, today
        return self._passages

    def section(self, section_id: str) -> dict | None:
        return next((p for p in self.passages() if p["section"] == section_id), None)

    def search(self, query: str, top: int = 3) -> list[dict]:
        passages = self.passages()
        terms = set(tokens(query))
        if not passages or not terms:
            return []
        average = sum(map(len, self._tokens)) / len(self._tokens)
        frequency = {t: sum(t in doc for doc in self._tokens) for t in terms}
        scored = []
        for passage, doc in zip(passages, self._tokens, strict=True):
            score = 0.0
            for term in terms:
                count = doc.count(term)
                if count:
                    idf = math.log(1 + (len(passages) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                    score += idf * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * len(doc) / average))
            if score > 0:
                scored.append((score, passage))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["section"]))
        return [dict(passage, score=round(score, 3)) for score, passage in scored[:top]]
