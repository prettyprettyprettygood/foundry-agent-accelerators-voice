"""What the tests share: people who work here, and a call center in a box."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "api"), str(ROOT / "evals")]

from callbox import PACKS, Caller, Center, Clock, open_center  # noqa: E402

from core.desk import User  # noqa: E402

__all__ = ["KIM", "LEE", "PACKS", "ROOT", "SAM", "Caller", "Center", "Clock"]

KIM = User("kim", "Kim Akers", frozenset({"Associate"}))
LEE = User("lee", "Lee Gu", frozenset({"Associate"}))
SAM = User("sam", "Sam Centrell", frozenset({"Supervisor"}))


@pytest.fixture
def make_center():
    return open_center


@pytest.fixture
def center() -> Center:
    return open_center()


@pytest.fixture
async def browser():
    """Chromium, for the tests of the pages."""
    from browsing import FLAGS
    from playwright.async_api import Error, async_playwright

    async with async_playwright() as playwright:
        try:
            chromium = await playwright.chromium.launch(args=FLAGS)
        except Error as error:
            if "Executable doesn't exist" in str(error) and not os.environ.get("CI"):
                pytest.skip("Run `playwright install chromium` to test the pages.")
            raise
        yield chromium
        await chromium.close()
