"""Loads a scenario pack: everything that ties the accelerator to one business, in one folder.

    pack.json        company, time zone, greeting, identifiers, records, actions, queues, limits, voice
    instructions.md  persona and call flow (shared guardrails live in src/agent/base_instructions.md)
    rules.py         what the API allows: evaluate, read_back, apply, summarize
    knowledge/*.md   policy the assistant may quote
    records.json     synthetic callers and records
    demo.json        sample callers and the simulator's intents
    calls.json       test calls; only evals/ reads them
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

import jsonschema

from .knowledge import Knowledge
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
_RULES = ("evaluate", "read_back", "apply", "summarize")
_KEYS = {  # what an entry must have, and what it may have
    "records": ({"label", "plural", "fields"}, set()),
    "limits": ({"label", "value", "max"}, {"unit"}),
    "queues": ({"label", "slaMinutes"}, set()),
    "reasons": ({"label", "priority"}, {"queue", "say"}),
    "actions": ({"label", "description", "done", "kinds"}, {"mode", "phone", "params"}),
}
_VOICE = {"name", "language", "phrases"}
_CHECKS = ("type", "enum", "format", "pattern", "maxLength", "minimum", "maximum")
_FORMATS = jsonschema.Draft202012Validator.FORMAT_CHECKER
_time_zones = cache(available_timezones)  # finding them means opening hundreds of files


class PackError(ValueError):
    pass


@dataclass(frozen=True)
class Pack:
    root: Path
    meta: dict
    instructions: str
    rules: ModuleType
    knowledge: Knowledge
    demo: dict
    today: Callable[[], date]  # where the company is, because that's the day callers mean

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

    def limits(self) -> dict[str, float]:
        return {name: spec["value"] for name, spec in self.meta.get("limits", {}).items()}

    def modes(self) -> dict[str, str]:
        return {name: spec.get("mode", AUTONOMOUS) for name, spec in self.actions.items()}

    def account_number(self, spoken: str) -> str | None:
        """Canonical form of a spoken account number, or None when it can't be one. The letters may be left out."""
        number, example = identifier(spoken), identifier(self.meta["account"]["example"])
        if number.isdigit():
            number = re.match(r"[A-Z]*", example).group() + number
        return number if re.fullmatch(self.meta["account"]["pattern"], number) else None

    def applies(self, action: str, record: dict) -> bool:
        return record["kind"] in self.actions[action]["kinds"]

    def facts(self, record: dict) -> dict[str, Any]:
        """Only the fields the pack allow-lists for this record kind; internal notes never reach the model."""
        fields = self.meta["records"][record["kind"]]["fields"]
        return {label: record[key] for key, label in fields.items() if record.get(key) not in (None, "")}

    def check_details(self, action: str, details: dict) -> str | None:
        """Validate an action's details. Returns the question to ask the caller, or None when they are complete.

        A value that can't be comes back with the reason. Otherwise the caller would hear the same question forever.
        """
        params = self.actions[action].get("params", {})
        unknown = set(details) - set(params)
        if unknown:
            return f"{', '.join(sorted(unknown))} doesn't apply to {action}. Leave it out."
        for name, spec in params.items():
            if name not in details or details[name] in (None, ""):
                if spec.get("required", True):
                    return spec["ask"]
                continue
            if not _fits(spec, details[name], self.today().isoformat()):
                return f"{bounds(spec)} {spec['ask']}".strip()
        return None

    def spoken_details(self, action: str, details: dict) -> dict[str, str]:
        """An action's details as they are said out loud."""
        params = self.actions[action].get("params", {})
        return {name: spoken_date(value, self.today()) if params[name].get("format") == "date"
                else str(value).replace("_", " ") for name, value in details.items()}

    def seed(self) -> tuple[list[dict], list[dict]]:
        """Synthetic accounts and records. Their dates are relative; see records.py."""
        data = json.loads((self.root / "records.json").read_text(encoding="utf-8"))
        return data["accounts"], data["records"]


def _fits(spec: dict, value: Any, today: str) -> bool:
    schema = {k: v for k, v in spec.items() if k in _CHECKS}
    if not jsonschema.Draft202012Validator(schema, format_checker=_FORMATS).is_valid(value):
        return False
    return not (spec.get("latest") and value > today or spec.get("earliest") and value < today)


def bounds(spec: dict) -> str:
    """What a detail can be, in words for the assistant to say, and for the model to read in the tool's description."""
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


def scenarios_root() -> Path:
    configured = os.getenv("SCENARIOS_DIR")
    if configured:
        return Path(configured)
    here = Path(__file__).resolve()
    return next(p / "scenarios" for p in here.parents if (p / "scenarios").is_dir())


def active_name(root: Path) -> str:
    return os.getenv("SCENARIO") or (root / "ACTIVE").read_text(encoding="utf-8").strip()


def load(name: str | None = None, *, root: Path | None = None,
         clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Pack:
    root = root or scenarios_root()
    folder = root / (name or active_name(root))
    if not (folder / "pack.json").is_file():
        known = ", ".join(sorted(p.parent.name for p in root.glob("*/pack.json")))
        raise PackError(f"No scenario pack at {folder}. Available: {known}")
    spec = importlib.util.spec_from_file_location(f"pack_rules_{folder.name.replace('-', '_')}", folder / "rules.py")
    if spec is None or spec.loader is None:
        raise PackError(f"{folder.name}/rules.py can't be loaded")
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    meta = json.loads((folder / "pack.json").read_text(encoding="utf-8"))

    def today() -> date:
        return clock().astimezone(ZoneInfo(meta["timeZone"])).date()

    pack = Pack(root=folder, meta=meta, instructions=(folder / "instructions.md").read_text(encoding="utf-8"),
                rules=rules, knowledge=Knowledge(folder / "knowledge", today),
                demo=json.loads((folder / "demo.json").read_text(encoding="utf-8")), today=today)
    problems = validate(pack)
    if problems:
        raise PackError(f"Scenario pack {folder.name} is invalid:\n- " + "\n- ".join(problems))
    return pack


def validate(pack: Pack) -> list[str]:
    """Everything that would otherwise surface as a confusing failure in the middle of a call."""
    meta, problems = pack.meta, []
    for key in ("id", "title", "industry", "company", "timeZone", "assistant", "agentName", "greeting", "summary",
                "account", "records", "actions", "queues", "defaultQueue", "voice"):
        if not meta.get(key):
            problems.append(f"pack.json: {key} is required")
    if problems:
        return problems
    if meta["id"] != pack.root.name:
        problems.append(f"pack.json: id {meta['id']!r} must match the folder name {pack.root.name!r}")
    if "virtual assistant" not in meta["greeting"].lower():
        problems.append("pack.json: the greeting must tell callers they are talking to a virtual assistant")
    if meta["timeZone"] not in _time_zones():
        problems.append("pack.json: timeZone must be a name like America/New_York")
    if meta["defaultQueue"] not in pack.queues:
        problems.append("pack.json: defaultQueue must be one of queues")
    for section, (needed, optional) in _KEYS.items():
        for name, entry in meta.get(section, {}).items():
            problems += [f"pack.json: {section}.{name} needs {key}" for key in sorted(needed - set(entry))]
            problems += [f"pack.json: {section}.{name} has an unknown key {key}"
                         for key in sorted(set(entry) - needed - optional)]
    if problems:
        return problems
    for name, reason in pack.reasons.items():
        if reason.get("queue") and reason["queue"] not in pack.queues:
            problems.append(f"pack.json: reason {name} routes to unknown queue {reason['queue']!r}")
    problems += [f"pack.json: account needs {key}" for key in ("label", "hint", "example", "pattern")
                 if not meta["account"].get(key)]
    problems += [f"pack.json: limit {name} starts above its max" for name, spec in meta.get("limits", {}).items()
                 if spec["value"] > spec["max"]]
    problems += _validate_actions(meta) + _validate_voice(meta["voice"])
    if problems:
        return problems
    problems += [f"rules.py: {name}() is missing" for name in _RULES if not callable(getattr(pack.rules, name, None))]
    if not pack.knowledge.passages():
        problems.append("knowledge/: no in-force `## <SECTION-ID> Title` passage was found")
    accounts, records = pack.seed()
    known = {a["id"] for a in accounts}
    if pack.account_number(meta["account"]["example"]) is None:
        problems.append("pack.json: account.example doesn't match account.pattern (leave out dashes in the pattern)")
    for account in accounts:
        if pack.account_number(account["id"]) != identifier(account["id"]):
            problems.append(f"records.json: account {account['id']} doesn't match account.pattern")
        if not re.fullmatch(r"\d{6}", str(account.get("code", ""))):
            problems.append(f"records.json: account {account['id']} needs a six-digit demo code")
    for record in records:
        if record.get("account") not in known:
            problems.append(f"records.json: record {record.get('id')} belongs to an unknown account")
        if record.get("kind") not in meta["records"]:
            problems.append(f"records.json: record {record.get('id')} has unknown kind {record.get('kind')!r}")
    for intent in pack.demo.get("intents", []):
        if intent.get("action") and intent["action"] not in pack.actions:
            problems.append(f"demo.json: intent {intent['id']} uses unknown action {intent['action']!r}")
    return problems


def _validate_voice(voice: dict) -> list[str]:
    """The limits of the strictest transcription model, so a pack works with any of them."""
    if set(voice) != _VOICE:
        return [f"pack.json: voice needs {', '.join(sorted(_VOICE))}, and nothing else"]
    problems = []
    if not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", voice["language"]):
        problems.append("pack.json: voice.language must look like en-US")
    if len(voice["phrases"]) > 200 or any("," in p or not 0 < len(p.strip()) <= 50 for p in voice["phrases"]):
        problems.append("pack.json: voice.phrases can have 200 phrases of up to 50 characters, without commas")
    return problems


def _validate_actions(meta: dict) -> list[str]:
    problems, shared = [], {}
    for name, action in meta["actions"].items():
        problems += [f"pack.json: action {name} has an invalid {setting}" for setting in ("mode", "phone")
                     if action.get(setting, AUTONOMOUS) not in MODES]
        problems += [f"pack.json: action {name} applies to unknown record kind {kind!r}"
                     for kind in action["kinds"] if kind not in meta["records"]]
        for param, spec in action.get("params", {}).items():
            if not {"type", "description", "ask"} <= set(spec):
                problems.append(f"pack.json: action {name} parameter {param} needs type, description and ask")
            limits = [spec[k] for k in ("earliest", "latest") if k in spec]
            if spec.get("format", "date") != "date" or limits and (limits != ["today"] or "format" not in spec):
                problems.append(f"pack.json: action {name} parameter {param} can only have the format date, and a date "
                                "can only have today as its earliest or latest")
            shape = {k: spec.get(k) for k in (*_CHECKS, "earliest", "latest")}
            if shared.setdefault(param, shape) != shape:
                problems.append(f"pack.json: parameter {param} means different things in different actions; rename one")
    return problems
