"""What the stand-in says: keyword intents from the pack's demo.json instead of a language model.

It plays the assistant just well enough to exercise everything around it. It calls the same tools in the same order as
the real one, and the engine gives it no more trust.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import date

from ..handoff import ASK_FOR_A_NUMBER, KEEP_TALKING
from ..pack import Pack
from ..replies import NO, YES, classify
from ..speech import MONTHS, WEEKDAYS, digits, heard_date, identifier, numbers, phone_number

UseTool = Callable[..., Awaitable[dict]]

_PERSON = re.compile(r"(?<![\w-])(?<!my )(person|human|agent|associate|representative|operator|manager)\b"
                     r"|\b(speak|talk) (to|with) (some|any)(one|body)\b", re.I)
_CALL_BACK = re.compile(r"\bcall(ing)? (me|us) back\b|\bcall ?back\b", re.I)
_GOODBYE = re.compile(r"\b(good)?bye\b|\bthat'?s (all|it|everything)\b|\bnothing else\b|\ball set\b|\bno,? thank", re.I)
_LEAVING = re.compile(r"\b(good)?bye\b|\b(never ?mind|forget (about )?it)\b", re.I)
_NUMBER = re.compile(r"\b[a-z]{0,4}-?\d{4,}\b", re.I)
_IT = re.compile(r"\b(it|them)\b", re.I)
_DAYS = frozenset((*WEEKDAYS, *MONTHS, "yesterday", "today", "tomorrow"))


def _words(text: str) -> set[str]:
    return {word.rstrip("s") for word in re.findall(r"[a-z]{4,}", text.lower())}


def _in_common(said: str, summary: str) -> str:
    """The caller's words that describe the record: "Return my hiking boots, please" becomes "hiking boots"."""
    known = _words(summary)
    return " ".join(word for word in re.findall(r"[A-Za-z]+", said) if word.lower().rstrip("s") in known)


def _any_words(spec: dict) -> bool:
    return spec["type"] == "string" and not {"enum", "format"} & set(spec)


def _meant(values: dict | str, said: str) -> str | None:
    """`details` in demo.json: a pattern for each value, or "said" for all that the caller said."""
    if values == "said":
        return said
    return next((value for value, pattern in values.items() if re.search(pattern, said, re.I)), None)


def _count(said: str, least: int, most: int) -> int | None:
    """A quantity in the range that makes sense, so an order number isn't taken for a number of days."""
    times = 7 if re.search(r"\bweeks?\b", said, re.I) else 1
    found = [int(n) * times for n in numbers(said)] or ([times] if times > 1 else [])
    return next((n for n in found if least <= n <= most), None)


@dataclass
class Request:
    intent: dict
    said: str
    record: str | None = None
    details: dict = field(default_factory=dict)


class Dialogue:
    def __init__(self, pack: Pack, use_tool: UseTool):
        self._pack, self._tool = pack, use_tool
        self._intents = [(re.compile(i["match"], re.I), i) for i in pack.demo["intents"]]
        self._verified = self._waiting = False
        self._misses = 0
        self._request: Request | None = None
        self._proposal, self._read_back, self._asked, self._today = "", "", "", date.min
        self._it = ""  # the record we last talked about
        self._wanted: list[str] = []  # what they asked for, in their own words
        self._solved: set[bool] = set()  # whether they got what they asked for, over all requests
        self._answer: Callable[[str], Awaitable[str]] | None = None  # who takes the caller's next answer
        self.over = False

    async def hear(self, said: str) -> str:
        """The caller said something. Returns the reply."""
        answer, self._answer = self._answer, None
        if _CALL_BACK.search(said):
            return await self._call_back()
        if _PERSON.search(said):
            return await self._hand_off("caller_request", f"Asked for a person: \"{said}\"")
        if answer in (self._take_account, self._take_record, self._take_detail) and _LEAVING.search(said):
            return await self._goodbye()
        if answer in (self._take_account, self._take_record) and (self._intent(said) or {}).get("handoff"):
            answer = self._start  # "I smell gas" doesn't answer our question, and can't wait until something does
        return await (answer or self._start)(said)

    async def told(self, note: dict) -> str:
        """Something happened on the caller's screen. Notes have the same shape as tool results."""
        event, status, say = note["event"], note["status"], note.get("say", "")
        if event == "keypad" and status == "verified":
            self._verified, self._answer = True, None
            answer = await self._continue() if self._request else "What can I do for you?"
            return f"{say} {self._called_before(note.get('earlier_calls', []))}{answer}"
        if event == "keypad" and note.get("attempts_left"):
            self._answer = self._take_account
        elif event == "keypad" and status == "closed":
            self._answer = self._take_offer
        elif event == "keypad":
            return await self._hand_off("verification_failed", "Couldn't be verified.")
        elif event == "proposal":
            return self._go_on(note)
        elif event == "handoff":
            self._waiting, self.over = True, status == "nobody_free"
            if status == "nobody_yet":
                self._answer = self._take_call_back
        return say

    def _called_before(self, calls: list[dict]) -> str:
        """About the same record. The real assistant also notices when it's about the same thing without a record."""
        same = next((call for call in calls if self._it and self._it in str(call)), None)
        return f"I see that you called about it {same['when']}. " if same else ""

    # ---- understanding ---------------------------------------------------------------------------------------------

    def _intent(self, said: str) -> dict | None:
        return next((intent for pattern, intent in self._intents if pattern.search(said)), None)

    def _detail(self, name: str, said: str, *, asked: bool = False) -> str | int | None:
        """One detail of an action, if the caller said it."""
        spec = self._pack.actions[self._request.intent["action"]]["params"][name]
        if spec.get("format") == "date":
            day = heard_date(said, self._today, past="latest" in spec)
            return day.isoformat() if day else None
        if spec["type"] == "integer":
            sensible = _count(said, spec.get("minimum", 0), spec.get("maximum", 10**6))
            return _count(said, 0, 10**6) if asked and sensible is None else sensible
        value = _meant(self._request.intent.get("details", {}).get(name, {}), said)
        return value and value[-spec.get("maxLength", 200):]

    # ---- one request, from the first sentence to the answer --------------------------------------------------------

    async def _start(self, said: str) -> str:
        intent = self._intent(said)
        if intent is None and not self._verified and any(map(self._pack.account_number, _NUMBER.findall(said))):
            return await self._take_account(said)
        if intent is None:
            return await self._goodbye() if _GOODBYE.search(said) else self._lost()
        self._misses = 0
        self._wanted.append(said)
        if intent.get("policy"):
            return self._anything_else(await self._look_up(said))
        if intent.get("handoff"):
            return await self._hand_off(intent["handoff"], f"The caller said: \"{said}\"")
        if intent.get("tool") and not intent.get("lookup"):
            return await self._use(intent, said)
        number = next((n for n in _NUMBER.findall(said) if identifier(n) != self._pack.account_number(n)), None)
        self._request = Request(intent, said, number)
        return await self._continue()

    async def _look_up(self, question: str) -> str:
        found = await self._tool("search_policy", question=question)
        return found["passages"][0]["text"] if found["status"] == "ok" else found["say"]

    async def _use(self, intent: dict, said: str, **arguments: str) -> str:
        """A tool that somebody added."""
        heard = {name: _meant(values, said) for name, values in intent.get("details", {}).items()}
        result = await self._tool(intent["tool"], **arguments, **{k: v for k, v in heard.items() if v is not None})
        return self._anything_else(result["say"], solved=result["status"] == "ok")

    def _lost(self) -> str:
        if self._waiting:
            return KEEP_TALKING
        self._misses += 1
        if self._misses > 1:
            self._answer = self._take_offer
            return "I'm still not sure I follow. Would you like me to get an associate?"
        return f"I didn't get that. {self._pack.meta['greeting'].partition('. ')[2]}"

    async def _continue(self) -> str:
        if not self._verified:
            self._answer = self._take_account
            return f"I can help with that. First I need to verify you. What's {self._pack.meta['account']['hint']}?"
        request = self._request
        found = await self._tool("lookup_records", **({"record_id": request.record} if request.record else {}))
        if found["status"] != "ok":
            self._answer = self._take_record
            return found["say"]
        self._today, action = date.fromisoformat(found["today"]), request.intent.get("action")
        kinds = self._pack.actions[action]["kinds"] if action else list(self._pack.meta["records"])
        candidates = [r for r in found["records"] if r["kind"] in kinds]
        chosen = self._choose(candidates, request.said)
        if chosen is None and _IT.search(request.said):
            chosen = next((r for r in candidates if r["record_id"] == self._it), None)
        if not action:
            shown = chosen or next(iter(candidates), None)
            self._it = shown["record_id"] if shown else ""
            if shown and request.intent.get("tool"):
                return await self._use(request.intent, request.said, record_id=self._it)
            return self._anything_else(shown["summary"] if shown else "I don't see anything on your account.")
        if chosen is None:
            self._answer = self._take_record
            listed = " ".join(r["summary"] for r in candidates[:3])
            return f"Which one do you mean? {listed}" if listed else "I don't see anything on your account for that."
        request.record = self._it = chosen["record_id"]
        self._take_details(request.said)
        named = _in_common(request.said, chosen["summary"])
        for name, spec in self._pack.actions[action].get("params", {}).items():
            if named and _any_words(spec) and name not in request.intent.get("details", {}):
                request.details.setdefault(name, named[:spec.get("maxLength", 200)])
        return await self._propose()

    def _take_details(self, said: str) -> bool:
        """Note every detail the caller gave. True when that changes what they asked for."""
        details = self._request.details
        heard = {name: self._detail(name, said) for name in self._pack.actions[self._request.intent["action"]]
                 .get("params", {})}
        new = {name: value for name, value in heard.items() if value is not None and value != details.get(name)}
        details.update(new)
        return bool(new)

    @staticmethod
    def _choose(records: list[dict], said: str) -> dict | None:
        """The only candidate, or the one described with words the caller used. A day decides only when nothing else
        does, because it can also be the day that the caller would like instead."""
        if len(records) < 2:
            return records[0] if records else None
        described = [_words(r["summary"]) for r in records]
        shared = [_words(said) & (words - set.intersection(*described)) for words in described]
        scores = [(len(words - _DAYS), len(words)) for words in shared]
        return records[scores.index(max(scores))] if any(max(scores)) and scores.count(max(scores)) == 1 else None

    async def _propose(self) -> str:
        request = self._request
        result = await self._tool("propose_action", action=request.intent["action"], record_id=request.record,
                                  details=request.details)
        if result["status"] == "details_needed":
            params = self._pack.actions[request.intent["action"]]["params"]
            self._asked = next(name for name, spec in params.items() if result["say"].endswith(spec["ask"]))
            self._answer = self._take_detail
        elif result["status"] == "needs_confirmation":
            self._proposal, self._read_back = result["proposal_id"], result["read_back"]
            self._answer = self._take_decision
            return self._read_back
        else:
            return await self._cannot(result)
        return result["say"]

    async def _cannot(self, result: dict) -> str:
        """We can't do it like that. A question asks for something that we can do."""
        if first := result.get("meanwhile"):
            self._request = replace(self._request, intent={**self._request.intent, "action": first}, details={})
            return f"{result['say']} {await self._propose()}"
        if not result["say"].endswith("?"):
            return self._offer(result)
        self._answer = self._take_choice
        return result["say"]

    def _offer(self, result: dict) -> str:
        """We can't do it, but a person may."""
        self._answer = self._take_offer
        needed = "needs_associate" in (result["status"], result.get("code")) or result.get("still_open")
        return f"{result['say']} Would you like me to {'connect you' if needed else 'get an associate'}?"

    def _go_on(self, result: dict) -> str:
        """The request is done, or they said no to it."""
        if result.get("still_open") and not self._waiting:
            return self._offer(result)
        return self._anything_else(result["say"])

    # ---- answers to our own questions ------------------------------------------------------------------------------

    async def _take_account(self, said: str) -> str:
        result = await self._tool("verify_caller", account_number=digits(said) or said)
        if result.get("code") in ("invalid_number", "number_needed"):
            self._answer = self._take_account
        elif result.get("code") == "verification_failed":
            return await self._hand_off("verification_failed", "Couldn't be verified.")
        return result["say"]

    async def _take_record(self, said: str) -> str:
        number = _NUMBER.search(said)
        self._request.record = number.group() if number else None
        self._request.said += f" {said}"
        return await self._continue()

    async def _take_detail(self, said: str) -> str:
        request, spec = self._request, self._pack.actions[self._request.intent["action"]]["params"][self._asked]
        value, other = self._detail(self._asked, said, asked=True), self._intent(said)
        if value is None and other and other["id"] != request.intent["id"]:
            return await self._start(said)
        if value is None and _any_words(spec):
            value = said[:spec.get("maxLength", 200)]
        if value is not None:
            request.details[self._asked] = value
        return await self._propose()

    async def _take_decision(self, said: str) -> str:
        intent = self._intent(said) if classify(said, self._read_back) not in (YES, NO) else None
        if intent and intent.get("policy"):
            self._answer = self._take_decision
            return f"{await self._look_up(said)} {self._read_back}"
        if intent:
            return await self._start(said)
        result = await self._tool("confirm_action", proposal_id=self._proposal)
        code = result.get("code")
        if code in ("not_confirmed", "read_back_first"):
            self._answer = self._take_decision
            return result["say"]
        if code in ("read_back_changed", "proposal_expired"):
            return f"{result['say']} {await self._propose()}"
        if result["status"] == "refused" and code != "proposal_declined":  # something changed since we read it out
            return await self._cannot(result)
        return self._go_on(result)

    async def _take_choice(self, said: str) -> str:
        """We can't do what they asked, but we named what we can do."""
        return await (self._propose() if self._take_details(said) else self._take_offer(said))

    async def _take_offer(self, said: str) -> str:
        answer = classify(said, "connect me, get an associate")
        if answer == YES:
            return await self._hand_off("policy_review" if self._verified else "caller_request",
                                        f"The caller said: \"{self._request.said}\""
                                        if self._request else "The assistant didn't understand the request.")
        return self._anything_else("No problem.", solved=False) if answer == NO else await self._start(said)

    async def _take_call_back(self, said: str) -> str:
        answer = classify(said, "call me back")
        if answer == YES:
            return await self._call_back()
        return KEEP_TALKING if answer == NO else await self._start(said)

    async def _take_number(self, said: str) -> str:
        number = phone_number(digits(said))
        return await (self._call_back(callback_number=number) if number else self._start(said))

    async def _take_anything_else(self, said: str) -> str:
        if self._intent(said) is None:
            answer = classify(said, "there is something else, one more thing")
            if answer == NO:
                return await self._goodbye()
            if answer == YES:
                return "Sure. What else can I do for you?"
        return await self._start(said)

    def _anything_else(self, said: str, solved: bool = True) -> str:
        self._solved.add(solved)
        self._request, self._answer = None, self._take_anything_else
        return f"{said} Is there anything else?"

    # ---- endings ---------------------------------------------------------------------------------------------------

    async def _hand_off(self, reason: str, summary: str) -> str:
        self._waiting = True
        return (await self._request_person(reason=reason, summary=summary))["say"]

    async def _call_back(self, **number: str) -> str:
        """They'd rather hang up than wait for a person."""
        self._waiting = False
        result = await self._request_person(reason="caller_request", summary="They'd like to be called back.",
                                            call_back=True, **number)
        if ASK_FOR_A_NUMBER in result.get("next", ""):
            self._answer = self._take_number
            return f"{result['say']} What's the best number?"
        return self._anything_else(result["say"], solved=False)

    async def _request_person(self, **asked: str | bool) -> dict:
        result = await self._tool("request_handoff", **asked)
        if result.get("code") == "wrapped_up":  # the question is whether they really asked for one
            result = await self._tool("request_handoff", **asked)
        return result

    async def _goodbye(self) -> str:
        solved = self._solved | ({False} if self._request else set())
        outcome = "partly_resolved" if len(solved) > 1 else "not_resolved" if False in solved else "resolved"
        wanted = ", then ".join(f'"{said}"' for said in self._wanted)
        result = await self._tool("wrap_up", outcome=outcome,
                                  summary=f"The caller said: {wanted}" if wanted else "The caller asked for nothing.")
        self.over = True
        return result["say"]
