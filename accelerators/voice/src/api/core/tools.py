"""The assistant's tools: what the model sees, and one way to call them for MCP, the simulator and the evals.

Descriptions say when to use a tool in the caller's own terms. The list is short on purpose: every tool is sent to the
model on every turn, and a wrong call is a pause the caller hears.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import jsonschema

from .calls import is_ours
from .engine import OUTCOMES, Engine
from .errors import Refusal
from .pack import Pack, bounds
from .speech import listed, mask_numbers, translated

log = logging.getLogger("voice.tools")

_REFERENCE = {"type": "string", "description": "The reference for this call."}
_HIDDEN = ("call_ref", "code")  # never published, logged or shown
_FORMATS = jsonschema.Draft202012Validator.FORMAT_CHECKER


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = (), *,
          read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description, "read_only": read_only,
            "input_schema": {"type": "object", "properties": {"call_ref": _REFERENCE, **properties},
                             "required": ["call_ref", *required], "additionalProperties": False}}


def _details(pack: Pack) -> dict[str, Any]:
    """One flat object for every action's parameters. The engine asks for whatever an action still needs."""
    merged: dict[str, dict] = {}
    for action, spec in pack.actions.items():
        for param, rule in spec.get("params", {}).items():
            shape = {k: v for k, v in rule.items() if k in ("type", "enum", "format", "maxLength")}
            known = merged.setdefault(param, {**shape, "description": bounds(rule)})
            known["description"] = f"{known['description']} For {action}: {rule['description']}".strip()
    return {"type": "object", "properties": merged, "additionalProperties": False,
            "description": "Only what this action needs, and only what the caller has told you. Leave out the rest, "
                           "and you get the question to ask."}


def catalog(pack: Pack) -> list[dict[str, Any]]:
    account = pack.meta["account"]
    reasons = [name for name, spec in pack.reasons.items() if not spec.get("internal")]
    records = listed([kind["plural"] for kind in pack.meta["records"].values()])
    return [
        _tool("begin_call", "Get the reference for a call that has none yet. Use once, before your first tool.",
              {"call_ref": {"type": "string", "description": "The reference you already have for the call, or none."}}),
        _tool("verify_caller", "Confirm who is calling. Use before you discuss their account. "
              f"Ask for {account['hint']}.",
              {"account_number": {"type": "string", "description": f"{account['label']}, like {account['example']}, as "
                                  "the caller gave it. If they haven't yet, ask for it first."},
               "code": {"type": "string", "description": "Phone calls only: the secret reference from collect_dtmf. "
                                                         "Never a code the caller said out loud."}},
              ("account_number",)),
        _tool("search_policy", "Look up company policy. Use for general questions about rules, fees, coverage or "
              "timing. What this caller has or can do is in lookup_records and propose_action.",
              {"question": {"type": "string", "description": "What the caller wants to know, in the words that a "
                            "policy would use. Keep it short, and don't add topics: they hide the right section."}},
              ("question",), read_only=True),
        _tool("lookup_records", f"Read the verified caller's {records}. Use before answering anything about them.",
              {"record_id": {"type": "string", "description": "The number the caller gave, if they named one of these. "
                                                              "Leave out to list the most recent."}},
              read_only=True),
        _tool("propose_action", "Check whether you can do what the caller wants, and get the exact words to read back. "
              "It decides, so use it even if you expect a no. Nothing changes yet. Actions: "
              + " ".join(f"{name}: {spec['description']}" for name, spec in pack.actions.items()),
              {"action": {"type": "string", "enum": list(pack.actions)},
               "record_id": {"type": "string", "description": "The number to act on, from lookup_records."},
               "details": _details(pack)}, ("action", "record_id")),
        _tool("confirm_action", "Complete a proposed action. Use only after you said the read-back word for word and "
              "the caller clearly said yes.",
              {"proposal_id": {"type": "string", "description": "From propose_action."}}, ("proposal_id",)),
        _tool("request_handoff", "Bring in a person. Use when the caller asks for one, is upset (go by their words, "
              "never by their voice) or in danger, can't be verified, or needs something you can't do.",
              {"reason": {"type": "string", "enum": reasons},
               "summary": {"type": "string", "description": "One or two sentences on what the caller needs."},
               "call_back": {"type": "boolean", "description": "True if the caller said that they'd rather be called "
                                                               "back than wait for a person."},
               "callback_number": {"type": "string", "description": "The number to call them back at, if they gave you "
                                                                    "one."},
               "transfer_failed": {"type": "boolean", "description": "Phone calls only: true if you used the transfer "
                                                                     "tool and the caller is still with you."}},
              ("reason", "summary")),
        _tool("wrap_up", "Record how the call went, and get the goodbye to say. Use once, when the caller needs "
              "nothing else. It doesn't hang up.",
              {"outcome": {"type": "string", "enum": list(OUTCOMES)},
               "summary": {"type": "string", "description": "One sentence, without personal details."},
               "caller_said_bye": {"type": "boolean", "description": "Whether the caller has already said goodbye, "
                                   "such as \"bye\". It's false if they only said that they need nothing else."}},
              ("outcome", "summary")),
        _tool("wait_after_goodbye", "Wait a few seconds, in case the caller says something more, and find out whether "
              "you can close the line. Use it when wrap_up tells you to, after you've said your goodbye out loud, and "
              "again when the caller answers that with a bye or a thank-you. The line stays open meanwhile.", {}),
    ]


class Toolbox:
    def __init__(self, engine: Engine):
        self._engine = engine
        self.tools = catalog(engine.pack)
        self._checks = {t["name"]: jsonschema.Draft202012Validator(t["input_schema"], format_checker=_FORMATS)
                        for t in self.tools}

    def call(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        """Run one tool. Being turned down is a normal result that the assistant can talk about, never an exception."""
        started = time.perf_counter()
        given = {k: v for k, v in (arguments or {}).items() if v is not None}
        try:
            self._check(name, given)
            result = getattr(self._engine, name)(**given)
            json.dumps(result)  # a date or a Decimal from your own system would end the call on its way to the model
        except Refusal as refusal:
            result = refusal.result()
        except Exception:
            log.exception("tool %s failed", name)
            result = {"status": "error", "say": "I'm having trouble with that right now.",
                      "next": "Try once more. If it fails again, call request_handoff with reason technical_problem."}
        milliseconds = round((time.perf_counter() - started) * 1000, 1)
        call = self._call(given.get("call_ref") or result.get("call_ref"))
        self._report(name, given, result, call, milliseconds)
        return self._translated(call, result)

    def _call(self, reference: str | None) -> dict | None:
        """The caller already has an answer. Nothing that fails in here may take it away again."""
        try:
            return self._engine.calls.by_reference(reference)
        except Exception:
            log.exception("a tool's call can't be looked up")
            return None

    def _translated(self, call: dict | None, result: dict[str, Any]) -> dict[str, Any]:
        """On calls that Foundry carries, only the assistant knows which language it speaks."""
        pack = self._engine.pack
        if call is None or not is_ours(call):
            return translated(result) if pack.meta["voice"].get("otherLanguages") else result
        language = pack.language(call.get("language"))
        return translated(result, language) if language else result

    def _check(self, name: str, arguments: dict[str, Any]) -> None:
        """What the model got wrong, it can put right by itself. What only the caller can change is a question."""
        if name not in self._checks:
            raise Refusal("unknown_tool", "Let me try that another way.", "Use one of the tools you were given.")
        problem = next(iter(self._checks[name].iter_errors(arguments)), None)
        if problem:
            where = ".".join(map(str, problem.path)) or name
            why = mask_numbers(problem.message)[-200:]
            raise Refusal("invalid_arguments", "One moment.", f"Fix {where} and call it again: {why}")

    def _report(self, name: str, arguments: dict[str, Any], result: dict[str, Any], call: dict | None,
                milliseconds: float) -> None:
        calls = self._engine.calls
        try:
            if call and result["status"] in ("refused", "error"):
                calls.log(call["id"], "system", f"tool_{result['status']}", tool=name, code=result.get("code"))
        except Exception:
            log.exception("tool %s: its result isn't in the audit trail", name)
        calls.publish({"type": "tool", "call_id": call["id"] if call else None, "tool": name,
                       "status": result["status"], "milliseconds": milliseconds,
                       "arguments": self._masked(call, {k: v for k, v in arguments.items() if k not in _HIDDEN}),
                       "result": {k: v for k, v in result.items() if k not in _HIDDEN}})

    def _masked(self, call: dict | None, given: Any) -> Any:
        if isinstance(given, dict):
            return {name: self._masked(call, value) for name, value in given.items()}
        shown = self._engine.actions.masked(call, str(given))
        return given if shown == str(given) else shown
