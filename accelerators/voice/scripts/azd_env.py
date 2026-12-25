"""What azd knows: the settings of the active environment, and who is signed in. For the hooks and the evals."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NoToken(Exception):
    """azd couldn't get one, and why."""


def values(root: Path = ROOT) -> dict[str, str]:
    """This process's environment, plus what azd knows. Variables that are already set win."""
    name, azd = os.environ.get("AZURE_ENV_NAME") or _default(root), shutil.which("azd")
    if not (name and azd):  # asked without a name, azd would create an environment
        return dict(os.environ)
    asked = subprocess.run([azd, "env", "get-values", "--environment", name, "--output", "json"], cwd=root,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if asked.returncode:
        print(f"azd couldn't read the environment {name}: {(asked.stdout or asked.stderr).strip()}", file=sys.stderr)
        return dict(os.environ)
    return {**json.loads(asked.stdout), **os.environ}


def token(scope: str, tenant: str = "") -> str:
    """An access token for the person, or the workflow, that is signed in to azd."""
    azd = shutil.which("azd")
    if not azd:
        raise NoToken("azd isn't installed.")
    asked = subprocess.run([azd, "auth", "token", "--scope", scope, "--output", "json", "--no-prompt",
                            *(["--tenant-id", tenant] if tenant else [])],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if asked.returncode:
        raise NoToken(f"azd has no token for {scope}. {(asked.stderr or asked.stdout).strip()[-400:]}")
    return json.loads(asked.stdout)["token"]


def _default(root: Path) -> str | None:
    try:
        return json.loads((root / ".azure" / "config.json").read_text(encoding="utf-8")).get("defaultEnvironment")
    except (OSError, ValueError):
        return None
