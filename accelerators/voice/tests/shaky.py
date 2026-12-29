"""A store that fails at the worst moment. A real one can save a write and lose the answer, or not come back for a
while. Every step that needs storage has to survive both, wherever it's interrupted."""

from __future__ import annotations

from collections.abc import Callable

from core.store import MemoryStore, StoreError, _encode

FAILURES = {                 # is the write saved, and does storage stay away?
    "answer lost": (True, False),
    "refused": (False, False),
    "saved, then away": (True, True),
    "away": (False, True),
}


class Shaky(MemoryStore):
    def __init__(self):
        super().__init__()
        self.away = self.failed = False
        self._at, self._how = 0, "refused"
        self._others_at = 0

    def fail(self, how: str, at: int = 1) -> None:
        """Go wrong at this write from now on, and only there."""
        self._how, self._at, self.failed = how, at, False

    def meanwhile(self, others: Callable[[], None], at: int) -> None:
        """Somebody else does something right before this request from now on. Reading counts too."""
        self._others, self._others_at = others, at

    @property
    def others_came(self) -> bool:
        return self._others_at <= 0

    def recover(self) -> None:
        self.away, self._at = False, 0

    def _ask(self) -> None:
        self._others_at -= 1
        if self._others_at == 0:
            self._others()
        if self.away:
            raise StoreError("Table Storage: ServiceRequestError")

    def _save(self, write, *arguments):
        self._ask()
        self._at -= 1
        if self._at != 0:
            return write(*arguments)
        saved, self.away = FAILURES[self._how]
        self.failed = True
        if saved:
            write(*arguments)
        raise StoreError("Table Storage: ServiceResponseError")

    def get(self, pk, rk):
        self._ask()
        return super().get(pk, rk)

    def query(self, pk):
        self._ask()
        return super().query(pk)

    def keys(self, first, end):
        self._ask()
        return super().keys(first, end)

    def put(self, pk, rk, doc):
        self._save(super().put, pk, rk, doc)

    def insert(self, pk, rk, doc):
        try:
            return self._save(super().insert, pk, rk, doc)
        except StoreError:
            saved = self.get(pk, rk)  # like the real one, it looks whether the document is there
            if saved and _encode(saved) == _encode(doc):
                return True
            raise

    def commit(self, pk, changed, created=None, removed=None):
        self._save(super().commit, pk, changed, created, removed)

    def delete(self, pk, rk):
        self._save(super().delete, pk, rk)
