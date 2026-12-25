"""Shared by the azd hooks. Standard library only, so they run before anything is installed."""

from __future__ import annotations

import json
import sys
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from azd_env import NoToken, token  # noqa: E402
from azd_env import values as env  # noqa: E402

__all__ = ["ARM", "ROOT", "NoToken", "call", "env", "fetch", "log", "stop", "token"]

ARM = "https://management.azure.com"


def log(message: str) -> None:
    print(f"[hook] {message}", flush=True)


def stop(message: str) -> NoReturn:
    sys.exit(f"[hook] {message}")


def call(url: str, headers: Mapping[str, str] | None = None, method: str = "GET") -> tuple[Mapping[str, str], bytes]:
    request = urllib.request.Request(url, headers=dict(headers or {}), method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.headers, response.read()


def fetch(url: str, headers: Mapping[str, str] | None = None) -> Any:
    return json.loads(call(url, headers)[1])
