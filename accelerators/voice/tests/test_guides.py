"""Follows the guides. What they tell people to write has to work when it's written exactly like that."""

from __future__ import annotations

import re
from types import SimpleNamespace

from conftest import ROOT

from core import engine, tools


def code(page: str, heading: str, language: str = "python") -> list[str]:
    """The blocks of code under one heading of a page."""
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    section = re.search(rf"^## {heading}\n(.*?)(?=^## |\Z)", text, re.M | re.S)[1]
    return re.findall(rf"^```{language}\n(.*?)^```", section, re.M | re.S)


def test_the_tool_in_the_guide_works(monkeypatch, make_center):
    entry, method = code("customization.md", "Add a tool")
    carrier = SimpleNamespace(locate=lambda order, timeout: {"SO-48215": "Reno"}[order])
    in_engine = {**vars(engine), "carrier": carrier}  # so it can use only what engine.py imports
    exec(method, in_engine)
    monkeypatch.setattr(engine.Engine, "track_parcel", in_engine["track_parcel"], raising=False)
    before = tools.catalog
    monkeypatch.setattr(tools, "catalog", lambda pack: [*before(pack), *eval(f"[{entry}]", vars(tools))])

    center = make_center()
    stranger, casey = center.browser_call(), center.verified_call()
    assert casey.tool("track_parcel", record_id="48215")["say"] == "Your parcel is in Reno."
    assert stranger.tool("track_parcel", record_id="SO-48215")["code"] == "verification_required"
    assert casey.tool("track_parcel", record_id="SO-48102")["code"] == "not_found"  # somebody else's
    assert casey.tool("track_parcel")["code"] == "invalid_arguments"
    del carrier.locate
    assert casey.tool("track_parcel", record_id="SO-48215")["status"] == "error"
