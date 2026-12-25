"""The written side of a call, shared by the caller, the associate who joins and a supervisor who watches.

Long numbers are hidden before anyone sees them, because callers sometimes say a code or a card number out loud. What an
associate types stays as it is. It may be a phone number for the caller.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .line import Line
from .speech import mask_numbers

KEEP_LINES = 200

ASSISTANT, CALLER, ASSOCIATE = "assistant", "caller", "associate"


class Captions:
    def __init__(self, keep: Callable[[str, str, str | None], None] | None = None):
        """`keep` stores a finished line. It is only set when the deployment retains transcripts."""
        self._keep = keep
        self._lines: dict[str, dict[str, Any]] = {}
        self._readers: list[Line] = []
        self.references: set[str] = set()

    def join(self, reader: Line) -> list[dict[str, Any]]:
        """Follow the call from here on. Returns what was said before."""
        self._readers.append(reader)
        return list(self._lines.values())

    def leave(self, reader: Line) -> None:
        self._readers = [r for r in self._readers if r is not reader]

    def write(self, line_id: str, speaker: str, text: str, *, final: bool = False, cut: bool = False,
              name: str | None = None) -> None:
        """Add or replace a line. One that turns out to be empty disappears again. `cut` means it was interrupted.
        `name` is the associate's: several can be on a call, one after the other."""
        text = text.strip() if speaker == ASSOCIATE else mask_numbers(text.strip(), self.references)
        line = {"id": line_id, "speaker": speaker, "text": text, "final": final, "cut": cut}
        if name:
            line["name"] = name
        if final and not text:
            self._lines.pop(line_id, None)
        else:
            self._lines[line_id] = line
        while len(self._lines) > KEEP_LINES:
            self._lines.pop(next(iter(self._lines)))
        for reader in self._readers:
            reader.send("caption", **line)
        if final and text and self._keep:
            self._keep(speaker, text, name)

    def interrupted(self, line_id: str) -> None:
        """The whole line was generated, but the caller didn't hear the end of it."""
        line = self._lines.get(line_id)
        if line and not line["cut"]:
            line["cut"] = True
            for reader in self._readers:
                reader.send("caption", **line)
