"""The two ways a request can be turned down without anything having gone wrong."""

from __future__ import annotations


class Refusal(Exception):
    """The assistant or the caller can't do this. Phrased so the conversation can recover."""

    def __init__(self, code: str, say: str, next_step: str):
        super().__init__(code)
        self.code, self.say, self.next_step = code, say, next_step

    def result(self) -> dict:
        return {"status": "refused", "code": self.code, "say": self.say, "next": self.next_step}


class DeskError(Exception):
    """An associate or supervisor can't do this. `status` is the HTTP status to return."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message
