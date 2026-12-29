"""Follows the guides. What they tell people to write has to work when it's written exactly like that."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from textwrap import indent
from types import SimpleNamespace

import pytest
from conftest import PACKS, ROOT
from own_system import with_test_data
from pydantic import TypeAdapter
from running import eventually, running
from test_dialogue import Chat

from app import create_app
from config import Config, ConfigError
from core import engine, models, pack, pack_check, speech, tools
from core.decisions import HUMAN, Context, human
from core.errors import Refusal
from core.line import MAX_AUDIO, MESSAGES
from core.records import Records
from core.relay import MAX_TYPED, Patience

ADAPT = "adapt-to-your-scenario.md"


def code(page: str, heading: str, language: str = "python") -> list[str]:
    """The blocks of code under one heading of a page."""
    parts, section, found = re.split(r"^```", (ROOT / "docs" / page).read_text(encoding="utf-8"), flags=re.M), "", []
    for prose, block in zip(parts[::2], parts[1::2], strict=False):
        section = re.findall(r"^## (.+)$", f"## {section}\n{prose}", re.M)[-1]
        if section == heading and block.startswith(f"{language}\n"):
            found.append(block.split("\n", 1)[1])
    return found


def section(page: str, heading: str) -> str:
    after = (ROOT / "docs" / page).read_text(encoding="utf-8").split(f"\n## {heading}\n")[1]
    return after.split("\n## ")[0]


def test_the_functions_for_rules_return_what_the_page_says():
    page = section("customization.md", "Change a rule or a limit")
    monday = {"context": Context(now=datetime(2026, 6, 15, 8), limits={}), **vars(speech)}
    table = re.findall(r"^\| `(\w+\(.+\))` \| (.+) \|$", page, re.M)
    assert len(table) > 5 and [(call, eval(call, monday)) for call, _ in table] == table
    call, = re.findall(r"`(which\(.+?\))`", page)
    assert eval(call, monday) == 1
    assert all(hasattr(monday["context"], name) for name in re.findall(r"`context\.(\w+)`", page))


async def test_the_tool_in_the_guide_works(monkeypatch, make_center):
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
    assert "parcel_tracked" in casey.audit()

    intent, = code("customization.md", "Add a tool", "json")
    chat = Chat("retail-orders", "AW-10427", json.loads(intent))
    assert "Your parcel is in Reno." in await chat.verified("Which city is my helmet in?")
    monkeypatch.setattr(pack_check, "catalog", tools.catalog)
    assert not pack_check.problems_with(chat.center.engine.pack)
    del carrier.locate
    assert casey.tool("track_parcel", record_id="SO-48215")["status"] == "error"


async def test_your_own_system_works_for_a_whole_call(tmp_path, monkeypatch):
    shop = pack.load("retail-orders")
    ours = with_test_data(tmp_path / "shop.db", *shop.seed())
    line, = re.findall(r"app = create_app\(.+\)", (ROOT / "docs" / "customization.md").read_text(encoding="utf-8"))
    monkeypatch.setenv("SHOP_DATABASE", "shop.db")
    for demo in (True, False):
        names = {"create_app": create_app, "config": Config(demo=demo), "os": os, "OurSystem": {"shop.db": ours}.get}
        exec(line, names)
        assert isinstance(names["app"].state.centers[""].engine.records, Records) == demo
    with pytest.raises(ConfigError, match="DEMO_MODE"):
        create_app(Config(demo=True), records=ours)

    async with running(records=ours, demo=False) as app:
        casey = await app.call()
        await casey.hears()
        await casey.says("Cancel my helmet order")
        await casey.verify()
        assert "reference" in await casey.says("Yes, please.")
    assert ours.find("AW-10427", "48215")["status"] == "cancelled"

    taken, = (block for block in code("customization.md", "Connect your own system") if block.startswith("raise"))
    with pytest.raises(Refusal) as refusal:
        exec(taken, {"Refusal": Refusal})
    assert refusal.value.say.endswith("?")  # or the assistant would offer an associate


def test_the_messages_of_a_page_are_all_explained():
    page = section("customization.md", "Write your own page for callers")
    _, theirs, ours = page.split("\n| `type` |")
    source = {name: (ROOT / "src/api/core" / f"{name}.py").read_text(encoding="utf-8")
              for name in ("relay", "conversation", "playback", "captions", "line")}
    understood = set(re.findall(r'case \{"type": "(\w+)"', source["relay"])) | {"again"}  # that one opens a connection
    sent = {kind for text in source.values()
            for kind in re.findall(r'(?:(?:line|reader)\.send|_packed)\("(\w+)"', text)}

    def explained(table: str) -> set[str]:
        return {name for row in re.findall(r"^\| (`.+?`) \|", table, re.M) for name in re.findall(r"`(\w+)`", row)}
    assert explained(theirs) == understood and "played" in understood
    assert explained(ours) == sent and {"flush", "alive", "back"} <= sent
    for limit in (f"{MAX_AUDIO:,} bytes", f"{MAX_TYPED} characters", f"more than {MESSAGES} messages",
                  f"waits {Patience.away:.0f} seconds"):
        assert limit in page


def test_the_scenario_in_the_guide_works(tmp_path):
    here = tmp_path / "accelerators" / "voice"
    shutil.copytree(ROOT, here, ignore=shutil.ignore_patterns(".*", "__pycache__", "results", "node_modules", "venv"))

    page = (ROOT / "docs" / ADAPT).read_text(encoding="utf-8")
    for path, text in re.findall(r"^`(scenarios/city-power/\S+)`.*?^```\w+\n(.*?)^```", page, re.M | re.S):
        (here / path).parent.mkdir(parents=True, exist_ok=True)
        (here / path).write_text(text, encoding="utf-8")
    overview, row = here / "scenarios" / "README.md", code(ADAPT, "Write the scenario", "markdown")[-1]
    table, rest = overview.read_text(encoding="utf-8").split("|\n\n", 1)
    overview.write_text(f"{table}|\n{row}\n{rest}", encoding="utf-8")
    packs = here / "tests" / "test_packs.py"
    tables = packs.read_text(encoding="utf-8")
    cases = [block for block in code(ADAPT, "Write the scenario") if block.startswith('"city-power"')]
    for name, rows in zip(("RULES", "LIMITS", "HEARD", "NUMBERS"), cases, strict=True):
        assert f"\n{name} = {{\n" in tables
        tables = tables.replace(f"\n{name} = {{\n", f"\n{name} = {{\n{rows}")
    packs.write_text(tables, encoding="utf-8")

    checks, demo = code(ADAPT, "Check it", "bash")
    said = {command: follow(command, here) for command in [*lines(checks), lines(demo)[0]]}
    assert re.search(r"scenarios are fine: .*city-power", said["python scripts/select_scenario.py --check"])
    conversation = same_reference(code(ADAPT, "Check it", "text")[0]).split("\n")
    printed = same_reference(said["python evals/run_evals.py --pack city-power --show"]).split("\n")
    assert {line for line in conversation if line} <= {line.strip() for line in printed}

    rules = here / "scenarios" / "city-power" / "rules.py"
    rules.write_text(rules.read_text(encoding="utf-8").replace("MOST_DAYS = 14", "MOST_DAYS = 100"), encoding="utf-8")
    with pytest.raises(AssertionError, match="refuse PAY-1.1"):
        follow("pytest -k city-power", here)


def test_the_time_of_an_appointment_works_as_the_guide_says():
    page = section(ADAPT, "Calls about appointments")
    (kind,), (sample,) = re.findall(r"`at: (\w+)`", page), re.findall(r"`at=(f.+?)`", page)
    at = eval(sample, {"day": models.Days(date(2026, 6, 18))})
    assert at == TypeAdapter(getattr(models, kind)).validate_python(at) == "2026-06-22T15:30"  # the 21st is a Sunday

    rule, = code(ADAPT, "Calls about appointments")
    parameter, = code(ADAPT, "Calls about appointments", "json")
    names = {"datetime": datetime, "timedelta": timedelta, "human": human}
    exec(f"def evaluate(record, context):\n{indent(rule, '    ')}", names)
    monday = datetime(2026, 6, 15, 12, 0)
    decisions = [names["evaluate"]({"at": at}, Context(monday, {})) for at in ("2026-06-16T11:59", "2026-06-16T12:00")]
    assert [decision and decision.outcome for decision in decisions] == [HUMAN, None]

    spec = json.loads(f"{{{parameter}}}")["time"]
    assert not list(pack_check.wrong_keys("time", spec, *pack_check.PARAMETER))
    values = {"15:30": True, "00:05": True, "25:00": False, "3:30 PM": False, "15:30 or 16:00": False}
    assert {value: pack.fits(spec, value, monday.date()) for value in values} == values


def lines(block: str) -> list[str]:
    return [line.split("#")[0].strip() for line in block.splitlines() if line]


def same_reference(text: str) -> str:
    return re.sub(r"(?<=reference is )[\d ,]+", "1", text)


def follow(command: str, folder: Path) -> str:
    program, *rest = command.split()
    start = {"python": [], "pytest": ["-m", "pytest"], "ruff": ["-m", "ruff"]}[program]
    done = subprocess.run([sys.executable, *start, *rest], cwd=folder, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


async def test_the_walkthrough_tells_what_happens():
    page = " ".join((ROOT / "docs" / "call-walkthrough.md").read_text(encoding="utf-8").split())
    async with running() as app:
        casey = await app.call()
        call = (await casey.until("call"))["id"]
        await casey.hears()
        await casey.says("Cancel my helmet order")
        said = [*(await casey.verify()).partition("You're verified."), await casey.says("Yes, please.")]
        await casey.says("No, that's all. Thanks, bye.")
        await eventually(lambda: app.engine.calls.get(call)["status"] == "ended")
        trail = app.engine.calls.audit(call)
    assert f'"{said[0]}{said[1]}"' in page
    assert f'"{said[2].strip()}"' in page
    assert f'"{said[3].split(" The ")[0]} …"' in page
    assert re.findall(r"\| `(\w+)` \| (\w+) \|", page) == [(entry["event"], entry["actor"]) for entry in trail]


@pytest.mark.parametrize("name", PACKS)
def test_the_page_of_a_scenario_has_its_limits(name):
    page = (ROOT / "scenarios" / name / "README.md").read_text(encoding="utf-8")
    for limit in pack.load(name).meta["limits"].values():
        for value in (limit["value"], limit["max"]):
            assert (f"${value:,}" if limit["unit"] == "USD" else f"{value} {limit['unit']}") in page, limit["label"]


def test_every_key_of_a_scenario_is_explained():
    page = (ROOT / "scenarios" / "README.md").read_text(encoding="utf-8")
    parts = (pack_check.PACK, pack_check.ACCOUNT, pack_check.VOICE, pack_check.PARAMETER, *pack_check.SECTIONS.values(),
             pack_check.DEMO, pack_check.CALLER, pack_check.INTENT)
    assert not [key for needed, _ in parts for key in needed if f"`{key}`" not in page]
    assert not [key for _, optional in parts for key in optional if f"*`{key}`*" not in page]
    assert not [reason for reason in pack.BASE_REASONS if f"`{reason}`" not in page]
