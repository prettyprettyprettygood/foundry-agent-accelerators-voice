"""Shared by the azd hooks. Standard library only, so they run before anything is installed."""

from __future__ import annotations

import json
import sys
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn
from urllib.error import HTTPError
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from azd_env import NoToken, token  # noqa: E402
from azd_env import values as env  # noqa: E402
from select_iac import active as infrastructure  # noqa: E402

__all__ = ["ARM", "FOUNDRY", "ROOT", "NoToken", "agent_url", "call", "env", "fetch", "infrastructure", "log",
           "phone_lines", "sign_in", "stop", "voice_agents"]

ARM, FOUNDRY = "https://management.azure.com", "https://ai.azure.com"


def log(message: str) -> None:
    print(f"[hook] {message}", flush=True)


def stop(message: str) -> NoReturn:
    sys.exit(f"[hook] {message}")


def call(url: str, headers: Mapping[str, str] | None = None, method: str = "GET",
         body: Any = None) -> tuple[Mapping[str, str], bytes]:
    """Sends a request, with the body as JSON. If it's refused, the error also says why."""
    more = {} if body is None else {"Content-Type": "application/json"}
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                                     {**(headers or {}), **more}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.headers, response.read()
    except HTTPError as error:
        why = _reason(error.read())
        if error.msg and why.startswith(error.msg):  # Foundry says it in the status line as well, up to 100 characters
            error.msg = why
        elif why not in error.msg:
            error.msg += f" ({why})"
        raise


def _reason(answer: bytes) -> str:
    try:
        return str(json.loads(answer)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return ""


def fetch(url: str, headers: Mapping[str, str] | None = None) -> Any:
    return json.loads(call(url, headers)[1])


def sign_in(service: str, values: Mapping[str, str]) -> dict[str, str]:
    """The header that signs a request to ARM or FOUNDRY, as whoever is signed in to azd."""
    return {"Authorization": f"Bearer {token(f'{service}/.default', values.get('AZURE_TENANT_ID', ''))}"}


def agent_url(project: str, agent: str) -> str:
    return f"{project}/agents/{quote(agent, safe='')}"


def voice_agents(project: str, bearer: Mapping[str, str]) -> list[str]:
    return [agent["name"] for agent in fetch(f"{project}/agents?api-version=v1&limit=100&kind=voice", bearer)["data"]]


def phone_lines(project: str, agent: str, bearer: Mapping[str, str]) -> list[dict[str, Any]]:
    return fetch(f"{agent_url(project, agent)}/telephony/bindings?api-version=v1&limit=100", bearer)["data"]
