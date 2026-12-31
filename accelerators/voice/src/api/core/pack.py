"""Loads a scenario pack: everything that ties the accelerator to one business, in one folder.

    pack.json        company, time zone, greeting, identifiers, records, actions, queues, limits, voice
    instructions.md  persona and call flow (shared guardrails live in src/agent/base_instructions.md)
    models.py        what customers and their records consist of
    rules.py         what the API allows: evaluate, read_back, apply, summarize
    samples.py       made-up customers and records
    knowledge/*.md   policy the assistant may quote
    demo.json        sample callers and the simulator's intents
    calls.json       test calls; only evals/ reads them
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from zoneinfo import ZoneInfo

import jsonschema
from pydantic import ValidationError

from .decisions import Context, Decision
from .knowledge import Knowledge
from .models import Days, Record, Sample, document, kind_of, problems
from .speech import identifier, spoken_date

AUTONOMOUS, ASSIST = "autonomous", "assist"
MODES = (AUTONOMOUS, ASSIST)

# Every pack can hand off for these reasons; pack.json adds its own or overrides one. `say` comes first, before the
# caller hears that someone is on the way.
BASE_REASONS: dict[str, dict[str, Any]] = {
    "caller_request": {"label": "Caller asked for a person", "priority": 2},
    "policy_review": {"label": "Needs an associate's decision", "priority": 2},
    "verification_failed": {"label": "Identity not confirmed", "priority": 2,
                            "say": "I couldn't confirm your details."},
    "complaint": {"label": "Complaint", "priority": 2, "say": "I'm sorry about that."},
    "urgent": {"label": "Safety or urgent need", "priority": 1,
               "say": "If anyone is in danger, please hang up and call your emergency number first."},
    "technical_problem": {"label": "Assistant could not continue", "priority": 1,
                          "say": "I'm sorry, something isn't working on my side."},
    "supervisor": {"label": "Supervisor stepped in", "priority": 1, "internal": True},
}
CHECKS = ("type", "enum", "format", "pattern", "maxLength", "minimum", "maximum")
_FORMATS = jsonschema.Draft202012Validator.FORMAT_CHECKER


class PackError(ValueError):
    pass


@dataclass(frozen=True)
class Pack:
    root: Path
    meta: dict
    instructions: str
    models: ModuleType
    rules: ModuleType
    build: Callable[[Days], list[Sample]]
    knowledge: Knowledge
    demo: dict
    now: Callable[[], datetime]  # where the company is, because that's the day and the time callers mean

    def today(self) -> date:
        return self.now().date()

    @property
    def id(self) -> str:
        return self.meta["id"]

    @property
    def actions(self) -> dict[str, dict]:
        return self.meta["actions"]

    @property
    def queues(self) -> dict[str, dict]:
        return self.meta["queues"]

    @property
    def reasons(self) -> dict[str, dict]:
        return {**BASE_REASONS, **self.meta.get("reasons", {})}

    @property
    def default_queue(self) -> str:
        return self.meta["defaultQueue"]

    def label(self, section: str, name: str) -> str:
        """What the desk calls it. A request can outlive the name it was made under, when a deployment changes it."""
        known = self.reasons if section == "reasons" else self.meta[section]
        return known[name]["label"] if name in known else name.replace("_", " ")

    @property
    def kinds(self) -> dict[str, type[Record]]:
        """The class for each kind of record."""
        return {kind_of(shape): shape for shape in self.models.RECORDS}

    def limits(self) -> dict[str, float]:
        return {name: spec["value"] for name, spec in self.meta.get("limits", {}).items()}

    def modes(self) -> dict[str, str]:
        return {name: spec.get("mode", AUTONOMOUS) for name, spec in self.actions.items()}

    def locale(self, language: str) -> str | None:
        """`es-US` for `es`, if the assistant speaks that here, and else the code itself. None for its main language."""
        voice = self.meta["voice"]
        if language == voice["language"].partition("-")[0]:
            return None
        return next((name for name in voice.get("otherLanguages", {}) if name.startswith(f"{language}-")), language)

    def language(self, locale: str | None) -> str | None:
        """`Spanish` for `es-US`. None if the call is in the main language."""
        return locale and self.meta["voice"].get("otherLanguages", {}).get(locale, "the caller's language")

    def made_up(self, number: str) -> bool:
        """An assistant that hasn't asked for the account number yet sometimes sends AW-00000 or "unknown"."""
        return not re.search("[1-9]", number) and bool(re.search("[1-9]", self.meta["account"]["example"]))

    def account_number(self, spoken: str) -> str | None:
        """Canonical form of a spoken account number, or None when it can't be one. The letters may be left out."""
        number, example = identifier(spoken), identifier(self.meta["account"]["example"])
        if number.isdigit():
            number = re.match(r"[A-Z]*", example).group() + number
        return number if re.fullmatch(self.meta["account"]["pattern"], number) else None

    def evaluate(self, action: str, record: dict, details: dict, account: dict, context: Context) -> Decision:
        """What the rules say. They don't get the notes, because a caller has no chance to correct those."""
        notes = self.notes(action, details)
        heard = {name: value for name, value in details.items() if name not in notes}
        return self.rules.evaluate(action, record, heard, account, context)

    def notes(self, action: str, details: dict) -> dict:
        """The details that aren't read back. Like in `label`, the action may be one that no longer exists."""
        params = self.actions.get(action, {}).get("params", {})
        return {name: value for name, value in details.items() if params.get(name, {}).get("note")}

    def applies(self, action: str, record: dict) -> bool:
        return record["kind"] in self.actions[action]["kinds"]

    def facts(self, record: dict) -> dict[str, Any]:
        """Only the fields the pack allow-lists for this record kind; internal notes never reach the model."""
        fields = self.meta["records"][record["kind"]]["fields"]
        return {label: record[key] for key, label in fields.items() if record.get(key) not in (None, "")}

    def free_text(self, action: str) -> set[str]:
        """The details that can say anything. What has an `enum`, a `format` or a `pattern` is checked instead."""
        return {name for name, spec in self.actions[action].get("params", {}).items()
                if spec["type"] == "string" and not {"enum", "format", "pattern"} & set(spec)}

    def misplaced(self, action: str, details: dict) -> list[str]:
        """Details that this action doesn't have. The model sees one list of them for all actions."""
        return sorted(set(details) - set(self.actions[action].get("params", {})))

    def fill_in(self, action: str, record: dict, details: dict) -> dict:
        """What nobody has to say comes from the record, such as the item when an order has only one."""
        for name, spec in self.actions[action].get("params", {}).items():
            entries = record.get(spec.get("from")) or []
            if len(entries) == 1 and details.get(name) in (None, ""):
                details = {**details, name: entries[0]["name"]}
        return details

    def check_details(self, action: str, details: dict) -> str | None:
        """Validate an action's details. Returns the question to ask the caller, or None when they are complete.

        A value that can't be comes back with the reason. Otherwise the caller would hear the same question forever.
        """
        params = self.actions[action].get("params", {})
        if misplaced := self.misplaced(action, details):
            return f"{', '.join(misplaced)} doesn't apply to {action}. Leave it out."
        for name, spec in params.items():
            if name not in details or details[name] in (None, ""):
                if spec.get("required", True):
                    return spec["ask"]
                continue
            if not fits(spec, details[name], self.today()):
                return f"{bounds(spec)} {spec['ask']}".strip()
        return None

    def spoken_details(self, action: str, details: dict) -> dict[str, str]:
        """An action's details as they are said out loud."""
        params = self.actions[action].get("params", {})
        return {name: spoken_date(value, self.today()) if params[name].get("format") == "date"
                else str(value).replace("_", " ") for name, value in details.items()}

    def samples(self) -> list[Sample]:
        """The made-up customers, with the dates that they have today."""
        with _explained(self.root / "samples.py"):
            return list(self.build(Days(self.today())))

    def seed(self) -> tuple[list[dict], list[dict]]:
        """The same as documents: customers with their codes, and records that say whose they are."""
        made_up = self.samples()
        return ([document(sample.customer) | ({"code": sample.code} if sample.code else {}) for sample in made_up],
                [document(record) | {"account": sample.customer.id} for sample in made_up for record in sample.records])


def fits(spec: dict, value: Any, today: date) -> bool:
    schema = {k: v for k, v in spec.items() if k in CHECKS}
    if not jsonschema.Draft202012Validator(schema, format_checker=_FORMATS).is_valid(value):
        return False
    return not (spec.get("latest") and value > today.isoformat() or spec.get("earliest") and value < today.isoformat())


def bounds(spec: dict) -> str:
    """What a detail can be, in words for the assistant to say, and for the model to read in the tool's description."""
    if "explain" in spec:
        return spec["explain"]
    if "minimum" in spec and "maximum" in spec:
        return f"It can be from {spec['minimum']} to {spec['maximum']}."
    if "minimum" in spec:
        return f"It can't be less than {spec['minimum']}."
    if "maximum" in spec:
        return f"It can't be more than {spec['maximum']}."
    if "earliest" in spec:
        return "It can't be in the past."
    if "latest" in spec:
        return "It can't be in the future."
    return f"It can have up to {spec['maxLength']} characters." if "maxLength" in spec else ""


def read(file: Path) -> Any:
    try:
        text = file.read_text(encoding="utf-8")
        return json.loads(text) if file.suffix == ".json" else text
    except FileNotFoundError:
        raise PackError(f"{file.parent.name}/{file.name} is missing") from None
    except json.JSONDecodeError as error:
        raise PackError(f"{file.parent.name}/{file.name} isn't valid JSON: {error}") from None


def _python(folder: Path) -> dict[str, ModuleType]:
    """The pack's Python files as one package, so that each can import from the others."""
    package = ModuleType(f"pack_{folder.name.replace('-', '_')}")
    package.__path__ = [str(folder)]
    for name in [name for name in sys.modules if name.partition(".")[0] == package.__name__]:
        del sys.modules[name]  # the files can have changed since then
    sys.modules[package.__name__], parts = package, {}
    for name in ("models", "rules", "samples"):
        parts[name] = run(folder / f"{name}.py", f"{package.__name__}.{name}")
    return parts


def run(file: Path, name: str) -> ModuleType:
    read(file)
    spec = importlib.util.spec_from_file_location(name, file)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    with _explained(file):
        spec.loader.exec_module(module)
    return module


@contextmanager
def _explained(file: Path) -> Iterator[None]:
    """Says in which line of a pack's file something went wrong."""
    try:
        yield
    except Exception as error:
        lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == str(file)]
        line = lines[-1] if lines else getattr(error, "lineno", "?")
        what = type(error).__name__, str(error)
        if isinstance(error, ValidationError):
            what = error.title, " ".join(problems(error))
        raise PackError(f"{file.parent.name}/{file.name} stops in line {line}: {': '.join(what)}") from error


def scenarios_root() -> Path:
    configured = os.getenv("SCENARIOS_DIR")
    if configured:
        return Path(configured)
    here = Path(__file__).resolve()
    return next(p / "scenarios" for p in here.parents if (p / "scenarios").is_dir())


def active() -> list[str]:
    """The scenarios that run, usually one. Several have spaces, commas or new lines between them."""
    names = os.getenv("SCENARIO") or (scenarios_root() / "ACTIVE").read_text(encoding="utf-8")
    return list(dict.fromkeys(re.split(r"[\s,]+", names.strip())))


def load(name: str, *, root: Path | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Pack:
    from .pack_check import problems_with  # late, because the checks need the class above

    root = root or scenarios_root()
    folder = root / name
    if not (folder / "pack.json").is_file():
        known = ", ".join(sorted(p.parent.name for p in root.glob("*/pack.json")))
        raise PackError(f"No scenario pack at {folder}. Available: {known}")
    meta = read(folder / "pack.json")

    def now() -> datetime:
        return clock().astimezone(ZoneInfo(meta["timeZone"])).replace(tzinfo=None, microsecond=0)

    instructions, code = read(folder / "instructions.md"), _python(folder)
    pack = Pack(root=folder, meta=meta, instructions=instructions, models=code["models"], rules=code["rules"],
                build=getattr(code["samples"], "build", None), demo=read(folder / "demo.json"), now=now,
                knowledge=Knowledge(folder / "knowledge", lambda: now().date()))
    problems = problems_with(pack)
    if problems:
        raise PackError(f"Scenario pack {folder.name} is invalid:\n- " + "\n- ".join(problems))
    return pack
