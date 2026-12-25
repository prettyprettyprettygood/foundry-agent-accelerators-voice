"""Shared by the azd hooks. Standard library only, so they run before anything is installed."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from azd_env import NoToken, token  # noqa: E402
from azd_env import values as env  # noqa: E402

__all__ = ["ROOT", "NoToken", "env", "log", "stop", "token"]


def log(message: str) -> None:
    print(f"[hook] {message}", flush=True)


def stop(message: str) -> NoReturn:
    sys.exit(f"[hook] {message}")
