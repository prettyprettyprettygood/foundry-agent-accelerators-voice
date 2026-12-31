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
from .models import DAY, Customer, Record, form, is_written, kind_of
from .pack import AUTONOMOUS, CHECKS, MODES, Pack, fits
from .speech import identifier
from .tools import catalog

# The keys there have to be, and the ones there can be
PACK = ({"id", "title", "industry", "summary", "company", "timeZone", "assistant", "agentName", "greeting", "account",
         "records", "actions", "queues", "defaultQueue", "voice"}, {"limits", "phoneNotice", "reasons"})
SECTIONS = {
    "records": ({"label", "plural", "fields"}, set()),
    "limits": ({"label", "value", "max"}, {"unit"}),
    "queues": ({"label", "slaMinutes"}, set()),
    "reasons": ({"label", "priority"}, {"queue", "say"}),
    "actions": ({"label", "description", "done", "kinds"}, {"mode", "phone", "params"}),
}
PARAMETER = ({"type", "description", "ask"},
             {*CHECKS, "earliest", "latest", "explain", "required", "note", "from"} - {"type"})
ACCOUNT = ({"label", "hint", "example", "pattern"}, {"person"})
VOICE = ({"name", "language", "phrases"}, {"otherLanguages", "pronounce"})
DEMO = ({"callers", "suggestions", "intents"}, set())
CALLER = ({"account", "about", "try"}, set())
LEADS_TO = {"action", "lookup", "policy", "handoff", "tool"}
# With several scenarios, the id is the first part of the address, where the app has names of its own
OUR_PATHS = {"admin", "api", "assistant", "customers", "desk", "healthz", "mcp", "phone", "readyz", "staff", "start",
             "static", "supervisor", "ws"}
INTENT = ({"id", "match"}, {*LEADS_TO, "details"})

_LIFECYCLE = ("status", "effective", "expires", "supersedes")
_time_zones = cache(available_timezones)  # finding them means opening hundreds of files


def problems_with(pack: Pack) -> list[str]:
    """Each check counts on the ones before it, so it stops at the first that finds something."""
    checks = (_missing_and_unknown_keys, _names, _actions, _voice, _functions, _shapes, _policy, _samples, _demo)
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
    yield from wrong_keys("demo.json", pack.demo, *DEMO)
    for kind, called, keys in (("caller", "account", CALLER), ("intent", "id", INTENT)):
        for number, entry in enumerate(pack.demo.get(f"{kind}s", []), 1):
            yield from wrong_keys(f"demo.json: {kind} {entry.get(called, number)}", entry, *keys)


def _names(pack: Pack) -> Iterator[str]:
    meta = pack.meta
    if meta["id"] != pack.root.name:
        yield f"pack.json: id {meta['id']!r} must match the folder name {pack.root.name!r}"
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["id"]) or meta["id"] in OUR_PATHS:
        yield (f"pack.json: id {meta['id']!r} becomes part of an address. It can only have lowercase letters, digits "
               f"and single hyphens, and these are taken: {', '.join(sorted(OUR_PATHS))}")
    if "ai assistant" not in meta["greeting"].lower():
        yield "pack.json: the greeting must tell callers they are talking to an AI assistant"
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
            if "pattern" in spec and "explain" not in spec:
                yield (f"pack.json: action {name} parameter {param} has a pattern, so it needs explain: what the "
                       "caller hears when it doesn't fit, such as \"A phone number has ten digits.\"")
            shape = {key: spec.get(key) for key in (*CHECKS, "earliest", "latest", "explain", "note")}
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
    others = voice.get("otherLanguages", {})
    languages = [locale.partition("-")[0] for locale in (voice["language"], *others)]
    if len({*languages}) < len(languages) or not all(
            re.fullmatch(r"[a-z]{2}-[A-Z]{2}", locale) and name.strip() for locale, name in others.items()):
        yield ('pack.json: voice.otherLanguages lists further languages, each once and with its name, like '
               '{"es-US": "Spanish"}')
    if len(voice["phrases"]) > 200 or any("," in p or not 0 < len(p.strip()) <= 50 for p in voice["phrases"]):
        yield "pack.json: voice.phrases can have 200 phrases of up to 50 characters, without commas"
    names = voice.get("pronounce", {})
    if len(names) > 200 or any(not 0 < len(text.strip()) <= 50 for pair in names.items() for text in pair):
        yield "pack.json: voice.pronounce can have 200 names, each with how to say it, of up to 50 characters"


def _functions(pack: Pack) -> Iterator[str]:
    for name in ("evaluate", "read_back", "apply", "summarize"):
        if not callable(getattr(pack.rules, name, None)):
            yield f"rules.py: {name}() is missing"
    if not callable(pack.build):
        yield "samples.py: build() is missing"


def _shapes(pack: Pack) -> Iterator[str]:
    """models.py and pack.json have to mean the same. What isn't in `fields` never reaches the assistant."""
    customer, shapes = (getattr(pack.models, name, None) for name in ("CUSTOMER", "RECORDS"))
    if not _made_from(Customer, customer):
        yield "models.py: CUSTOMER has to be the class for your customers, made from Customer in core/models.py"
    if not isinstance(shapes, (tuple, list)) or not all(_made_from(Record, shape) for shape in shapes):
        yield "models.py: RECORDS has to be the classes for your records, made from Record in core/models.py"
        return
    if unfinished := [shape.__name__ for shape in shapes
                      if not isinstance(kind_of(shape), str) or not re.search(r"\d", getattr(shape, "example", ""))]:
        yield (f"models.py: {unfinished[0]} needs its kind, such as `kind: Literal[\"order\"] = \"order\"`, and as its "
               "example a number like SO-48215")
        return
    sections, classes = pack.meta["records"], pack.kinds
    yield from (f"models.py: RECORDS has no class with the kind {name}, which is in pack.json"
                for name in sorted(sections.keys() - classes.keys()))
    yield from (f"pack.json: records needs {name}, because models.py has a class for it"
                for name in sorted(classes.keys() - sections.keys()))
    for name in sorted(sections.keys() & classes.keys()):
        known = classes[name].model_fields
        for field in sorted(sections[name]["fields"].keys() - known.keys()):
            meant = get_close_matches(field, known, 1)
            yield (f"pack.json: records.{name}.fields has {field}, but {classes[name].__name__} in models.py doesn't"
                   + (f". Is it meant to be {meant[0]}?" if meant else ""))
    for action, about in pack.actions.items():
        params = about.get("params", {})
        for param, source in ((param, params[param]["from"]) for param in params if "from" in params[param]):
            for kind in sorted(classes.keys() & {*about["kinds"]}):
                lists = {field["name"]: field["fields"] for field in form(classes[kind]) if field["input"] == "rows"}
                if "name" not in (field["name"] for field in lists.get(source, ())):
                    yield (f"pack.json: action {action} takes {param} from {source}, so {classes[kind].__name__} in "
                           f"models.py needs a list {source}, and its entries need a name")


def _made_from(base: type, shape: Any) -> bool:
    return isinstance(shape, type) and issubclass(shape, base)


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
            if key in meta and not is_written(meta[key], DAY):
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
    """The classes check everything about one record. This is about how they go together."""
    samples = pack.samples()
    everything = [thing for sample in samples for thing in (sample.customer, *sample.records)]
    known = Counter(identifier(thing.id) for thing in everything)
    yield from (f"samples.py: {number} is there {known[identifier(number)]} times"
                for number in sorted({thing.id for thing in everything}) if known[identifier(number)] > 1)
    classes = (pack.models.CUSTOMER, *pack.models.RECORDS)
    yield from (f"samples.py: {thing.id} is a {type(thing).__name__}, which isn't in CUSTOMER or RECORDS of models.py"
                for thing in everything if type(thing) not in classes)
    for customer, code in ((sample.customer, sample.code) for sample in samples):
        if pack.account_number(customer.id) != identifier(customer.id):
            yield f"samples.py: customer {customer.id} doesn't match account.pattern in pack.json"
        if identifier(customer.id) == identifier(pack.meta["account"]["example"]):
            yield (f"pack.json: account.example is customer {customer.id} in samples.py. The assistant may say the "
                   "example to any caller, so take a number that nobody has")
        if code is not None and not re.fullmatch(r"\d{6}", code):
            yield f"samples.py: customer {customer.id} needs a code of six digits, or none"


def _demo(pack: Pack) -> Iterator[str]:
    """The simulator would just not understand the caller, and that looks like a mistake in the rules."""
    accounts = {sample.customer.id for sample in pack.samples() if sample.code}
    yield from (f"demo.json: caller {caller['account']} isn't in samples.py, or has no code there"
                for caller in pack.demo["callers"] if caller["account"] not in accounts)
    there_is = {"action": {name: action.get("params", {}) for name, action in pack.actions.items()},
                "handoff": dict.fromkeys(pack.reasons, {}),
                "tool": {tool["name"]: tool["input_schema"]["properties"] for tool in catalog(pack)}}
    for intent in pack.demo["intents"]:
        yield from (f"demo.json: intent {intent['id']} {problem}"
                    for problem in _intent(intent, there_is, pack.today()))


def _intent(intent: dict, there_is: dict[str, dict[str, dict]], today: date) -> Iterator[str]:
    leads_to = LEADS_TO & intent.keys()
    if len(leads_to) != 1 and leads_to != {"lookup", "tool"}:
        yield f"needs one of {', '.join(sorted(LEADS_TO))}, and only one"
    choices = {name: values for name, values in intent.get("details", {}).items() if values != "said"}
    for kind in there_is.keys() & leads_to:
        params = there_is[kind].get(intent[kind])
        if params is None:
            yield f"has an unknown {kind}, {intent[kind]!r}"
            continue
        yield from (f"has details for {name}, but {intent[kind]} has no such parameter"
                    for name in intent.get("details", {}) if name not in params)
        yield from (f"has {value!r} for {name}, which can't be" for name, values in choices.items() if name in params
                    for value in values if not fits(params[name], value, today))
    for pattern in (intent["match"], *(pattern for values in choices.values() for pattern in values.values())):
        try:
            re.compile(pattern)
        except re.error as error:
            yield f"has a broken pattern, {pattern!r}: {error}"
