"""What Foundry recorded about the calls: the voice agent's own traces, in Application Insights.

Foundry writes one trace for every conversation with a voice agent, in the browser and on the phone. So nothing in this
app has to record anything for the admin page. When Foundry evaluates a trace, the scores are in the same place.

A trace can contain what was said. These queries take names, times and numbers from it, and leave the rest where it is.
The reference that ties a trace to one of our calls comes back as a hash, the same one that `calls.py` stores.
"""

from __future__ import annotations

import base64
import gzip
import json
import logging
import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from string import Template
from typing import Any, Protocol
from urllib.parse import quote

import requests
from azure.core.exceptions import AzureError

from .speech import mask_numbers

log = logging.getLogger("voice.traces")

TRACE_ID = re.compile(r"[0-9a-f]{32}")
MOST = 10_000  # traces in one answer
SENTIMENT, COMPLETED = "caller_sentiment", "task_completion"  # what Foundry's evaluations call the two scores
# Foundry's own evaluator for how content a customer is answers the same question, so its scores count as well.
MEASURES = {SENTIMENT: SENTIMENT, "customer_satisfaction": SENTIMENT, COMPLETED: COMPLETED}
MODEL, VOICE, TRANSCRIPT, TOOL = "model", "voice", "transcript", "tool"  # the steps in a turn

AT_ONCE = 250  # milliseconds after an answer. Nobody has said anything in that time, so the next one belongs to it

_API, _SCOPE = "https://api.loganalytics.io/v1", "https://api.loganalytics.io/.default"
_SECONDS = (5, 60)  # to connect, and to answer


class TracesError(Exception):
    """The traces can't be read. The text says why, in a sentence for the page."""


@dataclass(frozen=True)
class Trace:
    """One conversation with the assistant."""

    id: str
    started_at: str
    seconds: float
    closed: bool = True                   # it isn't while the conversation goes on, or if Foundry lost its end
    turns: int = 0
    interruptions: int = 0
    first_audio_ms: tuple[int, ...] = ()  # from the end of the caller's turn to the first sound of the answer
    tools: int = 0
    failed_tools: tuple[str, ...] = ()
    cost: float | None = None             # in US dollars, as Foundry estimates it
    tokens: int | None = None
    failed: bool = False
    error: str = ""
    ended: str = ""                       # how the connection ended, in Foundry's words
    version: str = ""                     # of the agent
    conversation: str = ""
    keys: tuple[str, ...] = ()            # hashes of the call references that its tools were given
    began: tuple[tuple[str, str], ...] = ()  # from when to when `begin_call` ran, which makes a phone call's record
    outcome: str = ""                     # what the assistant told `wrap_up`
    handoff: str = ""                     # and the reason it gave `request_handoff`


@dataclass(frozen=True)
class Score:
    """What a model made of one conversation, from its text. Or a person, because anybody can rate a call in Foundry."""

    trace: str
    conversation: str
    measure: str
    value: float | None  # sentiment goes from 1 to 5
    passed: bool | None
    at: str = ""
    why: str = ""
    person: bool = False

    @property
    def weight(self) -> tuple[bool, bool, str]:
        """A person knows better than the model, and a newer score replaces an older one. When the model couldn't score
        a call, that says nothing about the call, so it never hides a score."""
        return self.value is not None or self.passed is not None, self.person, self.at


@dataclass(frozen=True)
class Step:
    """How long one kind of work took. For the model and the voice that's until the first of it is there."""

    kind: str
    name: str
    runs: int
    failed: int
    typical_ms: float | None
    slow_ms: float | None  # 95% were faster


@dataclass(frozen=True)
class Span:
    """A piece of one trace: a turn, or a step inside a turn."""

    kind: str  # "turn", or one of the four steps
    name: str
    at_ms: int  # since the conversation began
    took_ms: int
    first_ms: int | None = None  # to the first sound of a turn, or to the first piece of a step
    interrupted: bool = False
    failed: bool = False
    error: str = ""


@dataclass(frozen=True)
class Story:
    """One trace from the beginning to the end. The steps of a turn follow it."""

    trace: Trace
    spans: tuple[Span, ...]
    scores: tuple[Score, ...]


class Traces(Protocol):
    """Where the traces come from. Every method can raise `TracesError`."""

    def calls(self, since: datetime) -> list[Trace]: ...
    def scores(self, since: datetime) -> list[Score]: ...
    def steps(self, since: datetime) -> list[Step]: ...
    def story(self, trace: str, since: datetime) -> Story | None: ...
    def link(self, trace: str) -> str: ...


# Foundry's names. The conversation is the root of a trace, and each answer is an `invoke_agent` under it. Under that is
# what the answer took: the model, the voice, the transcript and the tools. A tool can have its server's name in front,
# with three underscores in between. Projects that share one Application Insights can have agents of the same name.
#
# The root comes when the conversation is over, sometimes without the cost, and now and then not at all. So whatever the
# answers know as well is taken from them if need be.
#
# After "Let me check." or a tool, the next answer begins at once. To a caller that's one turn. Each of its answers says
# how long they had been waiting when it could be heard, so the shortest time is the wait for the first sound.
#
# If a tool fails, the assistant usually tries again. Only when the last try failed too, the call counts as one with an
# error.
#
# What a tool was given and answered, and the reason for a score, have a table of their own: `genAIContent`. Until Azure
# keeps them only there, they're with the tool and the score, too. If the table is protected, it looks empty to anybody
# without the role for it: https://learn.microsoft.com/azure/azure-monitor/app/protect-sensitive-content
#
# Only answers to something spoken count for the wait. Nobody has to notice the end of a typed message, so those answers
# would make the others look faster. An answer that was cut off doesn't say whether it heard any sound. After
# `digit_recognition`, which the traces show as an answer without words or tools, the whole turn has no time.
_BEGIN = Template("""let agent = $agent;
let since = datetime($since);
let ours = materialize(requests
| where timestamp >= since and (name startswith "conversation " or name startswith "invoke_agent ")
| extend d = customDimensions
| where tostring(d["gen_ai.agent.name"]) == agent $ours $only
| project operation_Id, at = timestamp, over = timestamp + duration * 1ms, root = name startswith "conversation ",
    broke = success == false, error = tostring(coalesce(d["microsoft.foundry.voice.error.code"], d["error.type"])),
    ended = tostring(d["microsoft.foundry.voice.session.outcome"]), version = tostring(d["gen_ai.agent.version"]),
    conversation = tostring(d["gen_ai.conversation.id"]),
    cost = todouble(d["microsoft.foundry.voice.estimated_cost.total_amount"]),
    tokens = tolong(coalesce(d["microsoft.foundry.voice.conversation.usage.total_tokens"],
        d["microsoft.foundry.voice.turn.usage.total_tokens"])),
    waited = iff(todouble(d["microsoft.foundry.voice.turn.usage.input_token_details.audio_tokens"]) > 0,
        todouble(d["microsoft.foundry.voice.turn.ttfa_ms"]), real(null)),
    cut = tostring(d["microsoft.foundry.voice.interruption.role"]) == "interrupted");
let ids = ours | summarize began = min(at) by operation_Id | top $most by began desc | project operation_Id;
""")

_CALLS = f"""let turns = ours
| where not(root)
| order by operation_Id asc, at asc
| extend same = prev(operation_Id) == operation_Id
| extend turn = row_cumsum(iff(same and at - prev(over) < {AT_ONCE}ms, 0, 1), not(same))
| summarize waited = min(waited), cut = max(cut) by operation_Id, turn
| summarize turns = count(), interruptions = countif(cut), first_audio = make_list(waited) by operation_Id;
""" + """let tools = dependencies
| where timestamp >= since and name startswith "execute_tool " and operation_Id in (ids)
| join kind=leftouter (genAIContent
    | where timestamp >= since and operation_Id in (ids)
    | summarize given = take_any(toolCallArguments), answer = take_any(toolCallResult) by operation_Id, id
) on operation_Id, id
| extend d = customDimensions
| extend tool = tostring(split(d["gen_ai.tool.name"], "___")[-1]),
    given = coalesce(given, tostring(d["gen_ai.tool.call.arguments"])),
    answer = coalesce(answer, tostring(d["gen_ai.tool.call.result"]))
| extend reference = extract(@"\\bcall_[2-9a-z]{16}\\b", 0, strcat(given, answer))
| order by operation_Id asc, tool asc, timestamp asc
| extend again = next(operation_Id) == operation_Id and next(tool) == tool
| summarize tools = count(), failed_tools = make_set_if(tool, success == false and not(again)),
    keys = make_set_if(hash_sha256(reference), isnotempty(reference)),
    began = make_list_if(strcat(timestamp, "/", timestamp + duration * 1ms), tool == "begin_call"),
    outcome = take_anyif(tostring(parse_json(given).outcome), tool == "wrap_up"),
    handoff = take_anyif(tostring(parse_json(given).reason), tool == "request_handoff") by operation_Id;
ours
| where operation_Id in (ids)
| summarize started_at = min(at), seconds = (max(over) - min(at)) / 1s, closed = countif(root) > 0,
    failed = countif(root and broke) > 0, error = take_anyif(error, root), ended = take_anyif(ended, root),
    version = take_any(version), conversation = take_any(conversation),
    cost = iff(countif(isnotnull(cost)) > 0, coalesce(maxif(cost, root), sumif(cost, not(root))), real(null)),
    tokens = coalesce(maxif(tokens, root), sumif(tokens, not(root))) by operation_Id
| join kind=leftouter turns on operation_Id
| join kind=leftouter tools on operation_Id
| project id = operation_Id, started_at, seconds, closed, turns, interruptions, first_audio, tools, failed_tools, keys,
    began, outcome, handoff, failed, error, ended, version, conversation, cost, tokens
"""

# How long the model and the voice take until something comes, because nobody waits for the rest of it. The tool that
# waits for a last word takes as long as it should, so its time says nothing.
_STEPS = """dependencies
| where timestamp >= since and operation_Id in (ids)
| extend d = customDimensions
| extend kind_ = case(name startswith "execute_tool ", "tool", name startswith "chat ", "model",
    name startswith "text_to_speech", "voice", name startswith "speech_to_text", "transcript", "")
| where isnotempty(kind_)
| extend tool = iff(kind_ == "tool", tostring(split(d["gen_ai.tool.name"], "___")[-1]), "")
| extend took = case(kind_ in ("model", "voice"), todouble(d["gen_ai.response.time_to_first_chunk"]) * 1000.0,
    tool == "wait_after_goodbye", real(null), duration)
| summarize runs = count(), failed = countif(success == false), typical = percentile(took, 50),
    slow = percentile(took, 95) by kind_, tool
"""

# An evaluation names the trace, the conversation or both.
_ITS_SCORES = """let its_conversation = toscalar(ours | summarize take_any(conversation));
"""

_SCORES = Template("""customEvents
| where timestamp >= datetime($since) and name == "gen_ai.evaluation.result"
| extend d = customDimensions
| where tostring(d["gen_ai.agent.name"]) == $agent $only
| extend more = parse_json(tostring(d["internal_properties"]))
| project at = timestamp, trace = operation_Id, conversation = tostring(d["gen_ai.conversation.id"]),
    name = tostring(d["gen_ai.evaluation.name"]), evaluator = tostring(more["gen_ai.evaluator.name"]),
    value = todouble(d["gen_ai.evaluation.score.value"]), label = tostring(d["gen_ai.evaluation.score.label"]),
    low = todouble(more["gen_ai.evaluation.min_value"]), high = todouble(more["gen_ai.evaluation.max_value"]),
    person = tostring(d["microsoft.gen_ai.evaluation.actor.type"]) == "human"$why
| where name in ($measures) or evaluator in ($measures)
| top $most by at desc
""")

_WHY = (', why = tostring(d["gen_ai.evaluation.explanation"]), problem = tostring(d["error.type"]), '
        'content = tostring(d["_MS.GenAIContentId"])')
_REASONS = """| join kind=leftouter (genAIContent
    | where timestamp >= since and isnotempty(evaluationExplanation)
    | project content = genAIContentId, reason = evaluationExplanation
) on content
| project at, trace, conversation, name, evaluator, value, label, low, high, person, problem,
    why = iff(isempty(content), why, reason)
"""

_SPANS = Template("""union requests, dependencies
| where timestamp >= datetime($since) and operation_Id == $trace
| extend d = customDimensions
| project id, parent = operation_ParentId, name, at = timestamp, took = duration, failed = tostring(success) == "False",
    first_audio = todouble(d["microsoft.foundry.voice.turn.ttfa_ms"]),
    first_chunk = todouble(d["gen_ai.response.time_to_first_chunk"]) * 1000.0,
    interrupted = tostring(d["microsoft.foundry.voice.interruption.role"]) == "interrupted",
    tool = tostring(split(d["gen_ai.tool.name"], "___")[-1]),
    error = tostring(coalesce(d["microsoft.foundry.voice.error.code"], d["error.type"]))
| where name startswith "invoke_agent " or name startswith "chat " or name startswith "execute_tool "
    or name startswith "text_to_speech" or name startswith "speech_to_text"
| top 2000 by at asc
""")


class AppInsights:
    """The traces of one voice agent, read with the app's own identity. `project` is the ID of its Foundry project."""

    def __init__(self, resource_id: str, agent: str, credential: Any, project: str = ""):
        self._resource, self._agent, self._credential, self._project = resource_id, agent, credential, project

    def calls(self, since: datetime) -> list[Trace]:
        return [_trace(row) for row in self._ask(self._begin(since) + _CALLS)]

    def steps(self, since: datetime) -> list[Step]:
        return [Step(row["kind_"], row["tool"], row["runs"], row["failed"], row["typical"], row["slow"])
                for row in self._ask(self._begin(since) + _STEPS)]

    def scores(self, since: datetime) -> list[Score]:
        return _scores(self._ask(self._scores(since)))

    def story(self, trace: str, since: datetime) -> Story | None:
        """None if it isn't one of this agent's: other agents can write to the same place."""
        this = f"operation_Id == {_text(trace)}"
        begin = self._begin(since, f"and {this}")
        same = '(isnotempty(its_conversation) and tostring(d["gen_ai.conversation.id"]) == its_conversation)'
        scores = begin + _ITS_SCORES + self._scores(since, f"and ({this} or {same})", _WHY) + _REASONS
        with ThreadPoolExecutor(3) as pool:
            roots, spans, scores = pool.map(self._ask, (
                begin + _CALLS, _SPANS.substitute(since=_moment(since), trace=_text(trace)), scores))
        if not roots:
            return None
        root = _trace(roots[0])
        return Story(root, tuple(_spans(spans, datetime.fromisoformat(root.started_at))), tuple(_scores(scores)))

    def link(self, trace: str) -> str:
        """The whole trace in the Azure portal, for people who may see it there."""
        query = ("union requests, dependencies, exceptions, customEvents\n"
                 f"| where operation_Id == {_text(trace)}\n"
                 "| project timestamp, itemType, name, duration, success, id, operation_ParentId, customDimensions\n"
                 "| order by timestamp asc")
        packed = base64.b64encode(gzip.compress(query.encode(), mtime=0)).decode()
        return ("https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/resourceId/"
                f"{quote(self._resource, safe='')}/source/LogsBlade.AnalyticsShareLinkToQuery/q/"
                f"{quote(packed, safe='')}/timespan/P30D")

    def _begin(self, since: datetime, only: str = "") -> str:
        named = 'tostring(customDimensions["microsoft.foundry.project.id"])'
        ours = f'and {named} in~ ("", {_text(self._project)})' if self._project else ""
        return _BEGIN.substitute(agent=_text(self._agent), since=_moment(since), ours=ours, only=only, most=MOST)

    def _scores(self, since: datetime, only: str = "", why: str = "") -> str:
        return _SCORES.substitute(agent=_text(self._agent), since=_moment(since), only=only, why=why,
                                  measures=", ".join(map(_text, MEASURES)), most=MOST * len(MEASURES))

    def _ask(self, query: str) -> list[dict[str, Any]]:
        try:
            token = self._credential.get_token(_SCOPE).token
        except AzureError as error:
            log.warning("no token for Application Insights (%s)", type(error).__name__)
            raise TracesError("This app can't sign in to Application Insights.") from error
        try:
            answer = requests.post(f"{_API}{self._resource}/query", json={"query": query}, timeout=_SECONDS,
                                   headers={"Authorization": f"Bearer {token}"})
        except requests.RequestException as error:
            log.warning("Application Insights didn't answer (%s)", type(error).__name__)
            raise TracesError("Application Insights didn't answer.") from error
        body = _json(answer)
        if answer.status_code == 403:
            raise TracesError("This app isn't allowed to read Application Insights. It needs the Log Analytics Reader "
                              "role there, and a new role can take a few minutes.")
        if answer.status_code != 200 or "error" in body or not body.get("tables"):  # an answer can be incomplete, too
            log.error("Application Insights answered %s: %s", answer.status_code, str(body.get("error"))[:1000])
            raise TracesError(f"Application Insights couldn't answer (status {answer.status_code}).")
        table = body["tables"][0]
        names = [column["name"] for column in table["columns"]]
        return [dict(zip(names, row, strict=True)) for row in table["rows"]]


def _json(answer: requests.Response) -> dict[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _text(value: str) -> str:
    """A string in the query language. It has the same escapes as JSON."""
    return json.dumps(value)


def _moment(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _utc(at: str) -> str:
    """Their times have more digits than ours, and end in Z."""
    return datetime.fromisoformat(at).astimezone(UTC).isoformat(timespec="milliseconds")


def _list(value: Any) -> list[Any]:
    """Lists arrive as text, and a call without turns or tools has none."""
    found = json.loads(value) if isinstance(value, str) and value else value
    return [item for item in found or [] if item not in (None, "")]


def _trace(row: dict[str, Any]) -> Trace:
    return Trace(
        id=row["id"], started_at=_utc(row["started_at"]), seconds=row["seconds"], closed=bool(row["closed"]),
        turns=row["turns"] or 0, interruptions=row["interruptions"] or 0,
        first_audio_ms=tuple(round(ms) for ms in _list(row["first_audio"])), tools=row["tools"] or 0,
        failed_tools=tuple(sorted(_list(row["failed_tools"]))), cost=row["cost"], tokens=row["tokens"] or None,
        failed=bool(row["failed"]), error=row["error"] or "", ended=row["ended"] or "",
        version=row["version"] or "", conversation=row["conversation"] or "", keys=tuple(_list(row["keys"])),
        began=tuple((_utc(start), _utc(end)) for start, end in (run.split("/") for run in _list(row["began"]))),
        outcome=row["outcome"] or "", handoff=row["handoff"] or "")


def _scores(rows: Iterable[dict[str, Any]]) -> list[Score]:
    """An explanation is about the conversation, so it can repeat a number that a caller said."""
    def score(row: dict[str, Any]) -> Score:
        name = row["name"] if row["name"] in MEASURES else row["evaluator"]
        return Score(trace=row["trace"] or "", conversation=row["conversation"] or "", measure=MEASURES[name],
                     value=row["value"] if name == COMPLETED else _rating(row, name),
                     passed={"pass": True, "fail": False}.get((row["label"] or "").lower()), at=_utc(row["at"]),
                     why=_problem(row.get("problem") or "") or mask_numbers(row.get("why") or ""), person=row["person"])
    return [score(row) for row in rows]


def _problem(said: str) -> str:
    """Why there's no score. Foundry's explanation is "None" then."""
    if re.search(r"content.?(policy|filter)", said, re.IGNORECASE):
        return "The content filter of the model that scores calls blocked this one."
    return f"Foundry couldn't score this call: {mask_numbers(said[:300])}" if said else ""


def _rating(row: dict[str, Any], name: str) -> float | None:
    """From 1 to 5, as Foundry's own evaluator has it. Our rubric's rating arrives as a share, from 0 to 1."""
    value, low, high = row["value"], row["low"], row["high"]
    if value is None:
        return None
    if low is None or high is None or low >= high:  # the score doesn't say what it's out of
        low, high = (0, 1) if name == SENTIMENT and value <= 1 else (1, 5)
    return round(1 + 4 * (value - low) / (high - low), 2)


def _spans(rows: list[dict[str, Any]], started: datetime) -> Iterable[Span]:
    """Turns in their order, each with its steps. A step whose answer is missing goes with the one before it."""
    def since(row: dict[str, Any]) -> int:
        return max(0, round((datetime.fromisoformat(row["at"]) - started) / timedelta(milliseconds=1)))

    turns: list[list[dict[str, Any]]] = []  # each with its answers
    for answer in sorted((row for row in rows if row["name"].startswith("invoke_agent ")), key=since):
        if turns and since(answer) - since(turns[-1][-1]) - turns[-1][-1]["took"] < AT_ONCE:
            turns[-1].append(answer)
        else:
            turns.append([answer])
    steps: list[list[Span]] = [[] for _ in (None, *turns)]  # first those before any turn
    its_turn = {answer["id"]: number for number, answers in enumerate(turns, 1) for answer in answers}
    for row in rows:
        if row["name"].startswith("invoke_agent "):
            continue
        at = since(row)
        before = sum(since(answers[0]) <= at for answers in turns)
        steps[its_turn.get(row["parent"], before)].append(_step(row, at))
    yield from steps[0]
    for answers, its_steps in zip(turns, steps[1:], strict=True):
        at, last = since(answers[0]), answers[-1]
        waits = [round(each["first_audio"]) for each in answers if each["first_audio"] is not None]
        yield Span("turn", "", at, round(since(last) + last["took"] - at), min(waits, default=None),
                   any(each["interrupted"] for each in answers), any(each["failed"] for each in answers),
                   next((each["error"] for each in answers if each["error"]), ""))
        yield from its_steps


def _step(row: dict[str, Any], at: int) -> Span:
    kind = {"chat": MODEL, "text_to_speech": VOICE, "speech_to_text": TRANSCRIPT}.get(row["name"].split()[0], TOOL)
    name = row["tool"] if kind == TOOL else row["name"].partition(" ")[2]
    return Span(kind, name, at, round(row["took"]), _whole(row["first_chunk"]), failed=bool(row["failed"]),
                error=row["error"] or "")


def _whole(milliseconds: float | None) -> int | None:
    return None if milliseconds is None else round(milliseconds)
