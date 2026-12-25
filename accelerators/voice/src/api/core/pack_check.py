"""Looks for mistakes in a scenario pack, so that they turn up when it's loaded and not in the middle of a call.

It reads the files and doesn't try the rules. tests/test_packs.py does that, with every sample record.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from datetime import date
from difflib import get_close_matches
from functools import cache
from typing import Any
from zoneinfo import available_timezones

from .knowledge import INACTIVE, PUBLISHED, SECTION_ID, front_matter, in_force
from .pack import AUTONOMOUS, CHECKS, MODES, Pack
from .speech import identifier

# The keys there have to be, and the ones there can be
PACK = ({"id", "title", "industry", "summary", "company", "timeZone", "assistant", "agentName", "greeting", "account",
         "records", "actions", "queues", "defaultQueue", "voice"}, {"limits", "reasons"})
SECTIONS = {
    "records": ({"label", "plural", "fields"}, set()),
    "limits": ({"label", "value", "max"}, {"unit"}),
    "queues": ({"label", "slaMinutes"}, set()),
    "reasons": ({"label", "priority"}, {"queue", "say"}),
    "actions": ({"label", "description", "done", "kinds"}, {"mode", "phone", "params"}),
}
PARAMETER = ({"type", "description", "ask"}, {*CHECKS, "earliest", "latest", "required", "note"} - {"type"})
ACCOUNT = ({"label", "hint", "example", "pattern"}, set())
VOICE = ({"name", "language", "phrases"}, set())

_LIFECYCLE = ("status", "effective", "expires", "supersedes")
_NOT_A_DAY = re.compile(r"@(?!-?\d+$).*|\d{1,4}[/.]\d{1,2}[/.]\d{1,4}")  # 06/30/2026, 30.6.2026 or @14d
_time_zones = cache(available_timezones)  # finding them means opening hundreds of files


def problems_with(pack: Pack) -> list[str]:
    """Each check counts on the ones before it, so it stops at the first that finds something."""
    checks = (_missing_and_unknown_keys, _names, _actions, _voice, _files, _policy, _samples)
    return next(filter(None, (list(check(pack)) for check in checks)), [])


def wrong_keys(where: str, entry: dict, needed: set[str], optional: set[str]) -> Iterator[str]:
    yield from (f"{where} needs {key}" for key in sorted(needed - entry.keys()))
    for key in sorted(entry.keys() - needed - optional):
        meant = get_close_matches(key, needed | optional, 1)
        yield f"{where} has an unknown key {key}" + (f". Is it meant to be {meant[0]}?" if meant else "")


def _missing_and_unknown_keys(pack: Pack) -> Iterator[str]:
    meta = pack.meta
    filled = {key: value for key, value in meta.items() if value or key not in PACK[0]}
    yield from wrong_keys("pack.json", filled, *PACK)
    for part, keys in (("account", ACCOUNT), ("voice", VOICE)):
        if meta.get(part):
            yield from wrong_keys(f"pack.json: {part}", meta[part], *keys)
    for section, keys in SECTIONS.items():
        for name, entry in meta.get(section, {}).items():
            yield from wrong_keys(f"pack.json: {section}.{name}", entry, *keys)
            for param, spec in entry.get("params", {}).items() if section == "actions" else ():
                yield from wrong_keys(f"pack.json: {section}.{name}.params.{param}", spec, *PARAMETER)


def _names(pack: Pack) -> Iterator[str]:
    meta = pack.meta
    if meta["id"] != pack.root.name:
        yield f"pack.json: id {meta['id']!r} must match the folder name {pack.root.name!r}"
    if "virtual assistant" not in meta["greeting"].lower():
        yield "pack.json: the greeting must tell callers they are talking to a virtual assistant"
    if meta["timeZone"] not in _time_zones():
        yield "pack.json: timeZone must be a name like America/New_York"
    if meta["defaultQueue"] not in pack.queues:
        yield "pack.json: defaultQueue must be one of queues"
    for name, reason in pack.reasons.items():
        if reason.get("queue") and reason["queue"] not in pack.queues:
            yield f"pack.json: reason {name} routes to unknown queue {reason['queue']!r}"
    for name, spec in meta.get("limits", {}).items():
        if spec["value"] > spec["max"]:
            yield f"pack.json: limit {name} starts above its max"
    if pack.account_number(meta["account"]["example"]) is None:
        yield "pack.json: account.example doesn't match account.pattern (leave out dashes in the pattern)"


def _actions(pack: Pack) -> Iterator[str]:
    shared: dict[str, dict] = {}
    for name, action in pack.actions.items():
        for setting in ("mode", "phone"):
            if action.get(setting, AUTONOMOUS) not in MODES:
                yield f"pack.json: action {name} has an invalid {setting}"
        for kind in action["kinds"]:
            if kind not in pack.meta["records"]:
                yield f"pack.json: action {name} applies to unknown record kind {kind!r}"
        params = action.get("params", {})
        for param, spec in params.items():
            limits = [spec[k] for k in ("earliest", "latest") if k in spec]
            if spec.get("format", "date") != "date" or limits and (limits != ["today"] or "format" not in spec):
                yield (f"pack.json: action {name} parameter {param} can only have the format date, and a date can only "
                       "have today as its earliest or latest")
            shape = {key: spec.get(key) for key in (*CHECKS, "earliest", "latest", "note")}
            if shared.setdefault(param, shape) != shape:
                yield f"pack.json: parameter {param} means different things in different actions; rename one"
        always_there = {"record", *(param for param, spec in params.items() if spec.get("required", True))}
        try:
            action["done"].format(**dict.fromkeys(always_there, ""))
        except (KeyError, ValueError, IndexError, AttributeError):
            yield (f"pack.json: action {name}: in done, only these can be in braces: "
                   f"{', '.join(f'{{{param}}}' for param in sorted(always_there))}")


def _voice(pack: Pack) -> Iterator[str]:
    """The limits of the strictest transcription model, so a pack works with any of them."""
    voice = pack.meta["voice"]
    if not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", voice["language"]):
        yield "pack.json: voice.language must look like en-US"
    if len(voice["phrases"]) > 200 or any("," in p or not 0 < len(p.strip()) <= 50 for p in voice["phrases"]):
        yield "pack.json: voice.phrases can have 200 phrases of up to 50 characters, without commas"


def _files(pack: Pack) -> Iterator[str]:
    for name in ("evaluate", "read_back", "apply", "summarize"):
        if not callable(getattr(pack.rules, name, None)):
            yield f"rules.py: {name}() is missing"
    for intent in pack.demo.get("intents", []):
        if intent.get("action", next(iter(pack.actions))) not in pack.actions:
            yield f"demo.json: intent {intent['id']} uses unknown action {intent['action']!r}"
        if intent.get("handoff", "urgent") not in pack.reasons:
            yield f"demo.json: intent {intent['id']} uses unknown reason {intent['handoff']!r}"


def _policy(pack: Pack) -> Iterator[str]:
    """A passage that nobody can find, or that counts from the wrong day on, wouldn't show anywhere else."""
    folder, days = pack.root / "knowledge", {pack.today()}
    for file in sorted(folder.glob("*.md")):
        where, (meta, body) = f"knowledge/{file.name}", front_matter(file.read_text(encoding="utf-8-sig"))
        if not meta and re.search(rf"^({'|'.join(_LIFECYCLE)}):", body, re.M):
            yield f"{where}: the block at the top has to begin with --- in the first line, and end with ---"
        for key in meta.keys() - {*_LIFECYCLE}:
            if meant := get_close_matches(key, _LIFECYCLE, 1, 0.8):
                yield f"{where}: {key} means nothing. Is it meant to be {meant[0]}?"
        if meta.get("status", PUBLISHED).lower() not in (PUBLISHED, *INACTIVE):
            yield f"{where}: status can be {', '.join((PUBLISHED, *sorted(INACTIVE)))}, but not {meta['status']}"
        for key in ("effective", "expires"):
            if key in meta and not _is_day(meta[key]):
                yield f"{where}: {key} has to look like 2026-06-30, not like {meta[key]}"
            elif key in meta:
                days.add(max(date.fromisoformat(meta[key]), pack.today()))
        for level, heading in re.findall(r"^(##+)\s+(.+)$", body, re.M):
            if (level == "##") != bool(SECTION_ID.match(heading)):
                yield (f"{where}: nobody can find the passage {heading!r}. Its heading has to look like "
                       "\"## ORD-2.1 Cancelling an order\"")
    if not pack.knowledge.passages():
        yield "knowledge/: no in-force `## <SECTION-ID> Title` passage was found"
    twice = set()
    for day in sorted(days):  # a new version may be waiting for its day
        passages = in_force(folder, day)
        for section, times in Counter(p["section"] for p in passages).items():
            if times > 1 and section not in twice:
                twice.add(section)
                files = " and ".join(sorted({p["source"] for p in passages if p["section"] == section}))
                yield (f"knowledge/: {section} is there twice on {day}, in {files}. If one of them is the new "
                       "version, it needs `supersedes` with the id of the old one")


def _samples(pack: Pack) -> Iterator[str]:
    accounts, records = pack.seed()
    everything = (*accounts, *records)
    if unnamed := [entry for entry in everything if not entry.get("id")]:
        yield f"records.json: {unnamed[0]} needs an id"
        return
    known = Counter(identifier(entry["id"]) for entry in everything)
    yield from (f"records.json: {number} is there {known[identifier(number)]} times"
                for number in sorted({entry["id"] for entry in everything}) if known[identifier(number)] > 1)
    for entry in everything:
        for text in filter(_NOT_A_DAY.fullmatch, _texts(entry)):
            yield f"records.json: {entry['id']}: {text!r} isn't a date here. Write 2026-06-30, or @14 for in 14 days"
    for account in accounts:
        if not account.get("name"):
            yield f"records.json: account {account['id']} needs a name"
        if pack.account_number(account["id"]) != identifier(account["id"]):
            yield f"records.json: account {account['id']} doesn't match account.pattern"
        if not re.fullmatch(r"\d{6}", str(account.get("code", ""))):
            yield f"records.json: account {account['id']} needs a six-digit demo code"
    for record in records:
        if record.get("account") not in {a["id"] for a in accounts}:
            yield f"records.json: record {record['id']} belongs to an unknown account"
        if record.get("kind") not in pack.meta["records"]:
            yield f"records.json: record {record['id']} has unknown kind {record.get('kind')!r}"


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    for inner in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _texts(inner)


def _is_day(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False
