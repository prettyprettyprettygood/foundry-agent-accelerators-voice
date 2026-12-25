"""What a supervisor can change while calls are running, but never beyond what the pack allows.

    ai_calls     off: new calls go straight to people. Calls already in progress finish with the assistant.
    ai_actions   off: the assistant stops changing records immediately and hands requests to people.
    modes        per action: autonomous, or assist (the assistant prepares it and an associate approves it). What the
                 pack sets to assist stays that way
    limits       per amount, up to the maximum the pack sets
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .errors import DeskError
from .pack import ASSIST, MODES, Pack
from .store import Store, update

SWITCHES = ("ai_calls", "ai_actions")


class Settings:
    def __init__(self, pack: Pack, store: Store, now: Callable[[], str]):
        self._pack, self._store, self._now = pack, store, now

    def current(self) -> dict[str, Any]:
        """What was saved, held to what the pack allows today. It may have become stricter since."""
        saved = self._store.get("settings", self._pack.id) or {}
        modes, limits = saved.get("modes", {}), saved.get("limits", {})
        return {"ai_calls": saved.get("ai_calls", True), "ai_actions": saved.get("ai_actions", True),
                "modes": {action: mode if mode == ASSIST else modes.get(action, mode)
                          for action, mode in self._pack.modes().items()},
                "limits": {name: min(limits.get(name, spec["value"]), spec["max"])
                           for name, spec in self._pack.meta.get("limits", {}).items()},
                "updated_at": saved.get("updated_at"), "updated_by": saved.get("updated_by")}

    def change(self, by: str, change: dict[str, Any]) -> dict[str, Any]:
        self._check(change)

        def apply(saved: dict[str, Any]) -> None:
            for key, value in change.items():
                saved[key] = {**saved.get(key, {}), **value} if isinstance(value, dict) else value
            saved.update(updated_at=self._now(), updated_by=by)
        self._store.insert("settings", self._pack.id, {})
        update(self._store, "settings", self._pack.id, apply)
        return self.current()

    def _check(self, change: dict[str, Any]) -> None:
        allowed = {*SWITCHES, "modes", "limits"}
        if not change or set(change) - allowed:
            raise DeskError(422, f"You can change: {', '.join(sorted(allowed))}.")
        for switch in SWITCHES:
            if not isinstance(change.get(switch, True), bool):
                raise DeskError(422, f"{switch} must be true or false.")
        for action, mode in change.get("modes", {}).items():
            if action not in self._pack.actions or mode not in MODES:
                raise DeskError(422, f"{action} can be: {', '.join(MODES)}.")
            if mode != ASSIST and self._pack.modes()[action] == ASSIST:
                raise DeskError(422, f"{self._pack.actions[action]['label']} always needs an associate's approval.")
        for name, value in change.get("limits", {}).items():
            spec = self._pack.meta.get("limits", {}).get(name)
            if spec is None:
                raise DeskError(422, f"There is no limit called {name}.")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= spec["max"]:
                raise DeskError(422, f"{spec['label']} must be between 0 and {spec['max']}.")
