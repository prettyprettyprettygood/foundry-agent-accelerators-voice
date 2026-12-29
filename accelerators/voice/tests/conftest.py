"""What the tests share: people who work here, and a call center in a box."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from azure.data.tables import TableServiceClient

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "api"), str(ROOT / "evals")]

from callbox import PACKS, Caller, Center, Clock, open_center  # noqa: E402

from core.people import User  # noqa: E402
from core.store import MemoryStore, TableStore  # noqa: E402

__all__ = ["ALLAN", "KIM", "LEE", "PACKS", "ROOT", "SAM", "Caller", "Center", "Clock"]

KIM = User("kim", "Kim Akers", frozenset({"Associate"}))
LEE = User("lee", "Lee Gu", frozenset({"Associate"}))
SAM = User("sam", "Sam Centrell", frozenset({"Supervisor"}))
ALLAN = User("allan", "Allan Deyoung", frozenset({"Admin"}))

START = "docker run --rm -p 127.0.0.1:10002:10002 mcr.microsoft.com/azure-storage/azurite"


@pytest.fixture
def make_center():
    return open_center


@pytest.fixture
def center() -> Center:
    return open_center()


@pytest.fixture
def table():
    """Opens the same table each time it's called, as a restarted API would."""
    try:
        socket.create_connection(("127.0.0.1", 10002), timeout=1).close()
    except OSError:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"The table store needs Azurite: {START}")
    name = f"test{uuid4().hex}"
    with TableServiceClient.from_connection_string("UseDevelopmentStorage=true") as emulator:
        yield lambda: TableStore(emulator.url, emulator.credential, name)
        emulator.delete_table(name)


@pytest.fixture(params=["memory", "table"])
def store(request):
    return MemoryStore() if request.param == "memory" else request.getfixturevalue("table")()


@pytest.fixture
async def browser(request):
    """For the tests of the pages: Chromium, or the engine that a test asks for."""
    from browsing import FLAGS
    from playwright.async_api import Error, async_playwright

    engine = getattr(request, "param", "chromium")
    async with async_playwright() as playwright:
        try:
            started = await getattr(playwright, engine).launch(args=FLAGS if engine == "chromium" else [])
        except Error as error:
            if "Executable doesn't exist" in str(error) and not os.environ.get("CI"):
                pytest.skip(f"Run `playwright install {engine}` to test the pages.")
            raise
        yield started
        await started.close()
