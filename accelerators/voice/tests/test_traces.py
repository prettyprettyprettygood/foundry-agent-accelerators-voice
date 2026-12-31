"""The voice agent's traces: what the app asks Application Insights, and what it makes of the answer."""

from __future__ import annotations

import base64
import gzip
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
import requests
from azure.core.exceptions import ClientAuthenticationError
from conftest import ROOT

from core import traces
from core.traces import AppInsights, Score, Span, Step, Trace, TracesError

RESOURCE = "/subscriptions/0/resourceGroups/rg/providers/microsoft.insights/components/appi"
PROJECT = "/subscriptions/0/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai/projects/voice"
SINCE = datetime(2026, 6, 1, 7, tzinfo=UTC)
TRACE = "0af7651916cd43dd8448eb211c80319c"
# Lists arrive as text, times have seven digits after the point, and what isn't there is null or empty.
CALL = {"id": TRACE, "started_at": "2026-06-15T12:00:00.1234567Z", "seconds": 61.5, "closed": True, "turns": 3,
        "interruptions": 1, "first_audio": "[812.4,1400.6]", "tools": 2, "failed_tools": '["lookup_records"]',
        "keys": '["ab12"]', "began": '["2026-06-15T12:00:02.1234567Z/2026-06-15T12:00:03.5Z"]',
        "outcome": "resolved", "handoff": "", "failed": False, "error": "", "ended": "completed", "version": "4",
        "conversation": "conv_1", "cost": 0.042, "tokens": 5120}
SCORE = {"at": "2026-06-15T13:05:00Z", "trace": "", "conversation": "conv_1", "name": "caller_sentiment",
         "evaluator": None, "value": 0.75, "label": "pass", "low": 0.0, "high": 1.0, "person": False,
         "why": "Gave 4111 1111 1111 1111, and was pleased."}


@pytest.fixture
def insights(monkeypatch):
    """Application Insights. `rows` has the answer to a query with this text in it, and `asked` every query."""
    asked, rows = [], {}

    def post(url, *, json, headers, timeout):
        assert url == f"https://api.loganalytics.io/v1{RESOURCE}/query" and headers["Authorization"] == "Bearer t"
        asked.append(json["query"])
        found = next((answer for text, answer in rows.items() if text in json["query"]), [])
        return answered(200, {"tables": [{"columns": [{"name": name} for name in (found[0] if found else ())],
                                          "rows": [list(row.values()) for row in found]}]})
    monkeypatch.setattr(traces.requests, "post", post)
    return SimpleNamespace(asked=asked, rows=rows)


def answered(status: int, body: object) -> requests.Response:
    answer = requests.Response()
    answer.status_code, answer._content = status, body if isinstance(body, bytes) else json.dumps(body).encode()
    return answer


def reader(agent: str = "voice-agent", project: str = "") -> AppInsights:
    return AppInsights(RESOURCE, agent, SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="t")), project)


def test_a_call_comes_back_as_names_times_and_numbers(insights):
    empty = dict.fromkeys(CALL) | {"id": "f" * 32, "started_at": "2026-06-15T11:00:00Z", "seconds": 4.0, "tokens": 0,
                                   "closed": True, "failed": True, "error": "server_error"}  # during the greeting
    insights.rows["let turns ="] = [CALL, empty]
    assert reader().calls(SINCE) == [
        Trace(TRACE, "2026-06-15T12:00:00.123+00:00", 61.5, turns=3, interruptions=1, first_audio_ms=(812, 1401),
              tools=2, failed_tools=("lookup_records",), cost=.042, tokens=5120, ended="completed", version="4",
              conversation="conv_1", keys=("ab12",), outcome="resolved",
              began=(("2026-06-15T12:00:02.123+00:00", "2026-06-15T12:00:03.500+00:00"),)),
        Trace("f" * 32, "2026-06-15T11:00:00.000+00:00", 4.0, failed=True, error="server_error")]


def test_the_numbers_for_every_kind_of_step(insights):
    insights.rows["summarize runs"] = [{"kind_": "tool", "tool": "verify_caller", "runs": 9, "failed": 1,
                                        "typical": 80.5, "slow": 210.0}]
    assert reader().steps(SINCE) == [Step("tool", "verify_caller", 9, 1, 80.5, 210.0)]


def test_waiting_for_a_caller_does_not_count_as_slow(center):
    """This tool answers when the caller has said something, or has been silent for some seconds."""
    alerts, workbook = ((ROOT / "infra/shared" / name).read_text() for name in ("alerts.json", "workbook.json"))
    assert "wait_after_goodbye" in {tool["name"] for tool in center.tools.tools}
    assert all("wait_after_goodbye" in query for query in (traces._STEPS, alerts, workbook))


def test_the_scores_of_our_evaluator_and_of_foundrys_own(insights):
    insights.rows["gen_ai.evaluation.result"] = [
        SCORE,
        SCORE | {"name": "Resolved?", "evaluator": "task_completion", "value": 0.0, "label": "fail", "why": None},
        SCORE | {"name": "customer_satisfaction", "value": 4.0, "low": 1.0, "high": 5.0, "label": None},
        SCORE | {"name": "task_completion", "value": 1.0, "low": None, "high": None, "person": True}]
    ours, completed, foundrys, somebodys = reader().scores(SINCE)
    assert (ours.measure, ours.value, ours.passed) == ("caller_sentiment", 4.0, True)
    assert "4111" not in ours.why and "was pleased" in ours.why, "an explanation can repeat what a caller said"
    assert (completed.measure, completed.value, completed.passed) == ("task_completion", 0.0, False)
    assert (foundrys.measure, foundrys.value, foundrys.passed) == ("caller_sentiment", 4.0, None)
    assert (somebodys.measure, somebodys.passed) == ("task_completion", True)
    assert [score.person for score in (ours, completed, foundrys, somebodys)] == [False, False, False, True]


@pytest.mark.parametrize(("name", "value", "rating"), [
    ("caller_sentiment", 0.0, 1), ("caller_sentiment", 1.0, 5), ("caller_sentiment", 2.0, 2),
    ("customer_satisfaction", 1.0, 1), ("customer_satisfaction", None, None),
])
def test_sentiment_goes_from_one_to_five_even_if_a_score_does_not_say_its_scale(insights, name, value, rating):
    insights.rows["gen_ai.evaluation.result"] = [SCORE | {"name": name, "value": value, "low": None, "high": None}]
    assert [score.value for score in reader().scores(SINCE)] == [rating]


@pytest.mark.parametrize(("problem", "why"), [
    ("Rubric evaluator 'caller_sentiment': content-policy refusal. The judge's input or output was blocked by the "
     "model content policy and cannot be scored.", "The content filter of the model that scores calls blocked this"),
    ("(RateLimit) Try 4111 1111 1111 1111 later.", "Foundry couldn't score this call: (RateLimit) Try "),
])
def test_a_call_that_foundry_could_not_score_says_why(insights, problem, why):
    insights.rows["let turns ="] = [CALL]
    insights.rows["gen_ai.evaluation.result"] = [
        SCORE | {"value": None, "label": "", "low": None, "high": None, "why": "None", "problem": problem}]
    score, = reader().story(TRACE, SINCE).scores
    assert (score.value, score.passed) == (None, None)
    assert score.why.startswith(why) and "4111" not in score.why


def span(number, parent, name, at, took=100.0, **more) -> dict:
    return {"id": number, "parent": parent, "name": name, "at": f"2026-06-15T12:00:{at}Z", "took": took,
            "failed": False, "first_audio": None, "first_chunk": None, "interrupted": False, "tool": "", "error": "",
            **more}


def test_one_call_step_by_step(insights):
    insights.rows["let turns ="] = [CALL | {"started_at": "2026-06-15T12:00:00Z"}]
    insights.rows["gen_ai.evaluation.result"] = [SCORE]
    insights.rows["union requests"] = [
        span("s0", "gone", "text_to_speech", "00.5"),  # the greeting itself wasn't recorded
        span("t2", "root", "invoke_agent voice-agent:4", "09.25", 900.0, interrupted=True),
        span("m1", "t1", "chat gpt-realtime", "01", 700.0, first_chunk=310.4),
        span("t1", "root", "invoke_agent voice-agent:4", "01", 2000.4, first_audio=812.4),
        span("x1", "gone", "execute_tool lookup_records", "01.7", tool="lookup_records", failed=True, error="timeout"),
        span("h2", "t2", "speech_to_text whisper", "09.25", 640.0)]
    story = reader().story(TRACE, SINCE)
    assert story.trace.id == TRACE and [score.measure for score in story.scores] == ["caller_sentiment"]
    assert story.spans == (
        Span("voice", "", 500, 100), Span("turn", "", 1000, 2000, 812), Span("model", "gpt-realtime", 1000, 700, 310),
        Span("tool", "lookup_records", 1700, 100, failed=True, error="timeout"),
        Span("turn", "", 9250, 900, interrupted=True), Span("transcript", "whisper", 9250, 640))


def test_let_me_check_and_the_answer_are_one_turn(insights):
    """Foundry writes two answers. The caller waited until they heard the first of them."""
    insights.rows["let turns ="] = [CALL | {"started_at": "2026-06-15T12:00:00Z"}]
    insights.rows["union requests"] = [
        span("a1", "root", "invoke_agent voice-agent:4", "01", 900.0, first_audio=640.0),
        span("v1", "a1", "text_to_speech", "01.4", 500.0, first_chunk=230.0),
        span("x1", "a1", "execute_tool lookup_records", "01.7", tool="lookup_records"),
        span("a2", "root", "invoke_agent voice-agent:4", "01.94", 3060.0, first_audio=1510.0, error="rate_limit"),
        span("m2", "a2", "chat gpt-realtime", "01.94", 3060.0, first_chunk=310.0),
        span("a3", "root", "invoke_agent voice-agent:4", "05.25", 900.0)]  # the caller has said something by then
    assert reader().story(TRACE, SINCE).spans == (
        Span("turn", "", 1000, 4000, 640, error="rate_limit"), Span("voice", "", 1400, 500, 230),
        Span("tool", "lookup_records", 1700, 100), Span("model", "gpt-realtime", 1940, 3060, 310),
        Span("turn", "", 5250, 900))


def test_a_trace_of_another_agent_is_not_there(insights):
    insights.rows["union requests"] = [{"id": "secret"}]  # it's in the same place, but none of it is ours
    assert reader().story(TRACE, SINCE) is None
    assert all(f'operation_Id == "{TRACE}"' in query for query in insights.asked) and len(insights.asked) == 3


def test_another_project_can_have_an_agent_of_the_same_name(insights):
    read = reader(project=PROJECT)
    for ask in (read.calls, read.steps):
        ask(SINCE)
    read.story(TRACE, SINCE)
    ours = f'customDimensions["microsoft.foundry.project.id"]) in~ ("", "{PROJECT}")'  # a trace may not name one
    assert sum(ours in query for query in insights.asked if "let ours" in query) == 4
    reader().calls(SINCE)
    assert "project.id" not in insights.asked[-1], "without the setting, they all count"


def test_a_name_stays_text_in_a_query(insights):
    reader('x" or true; union * //').calls(SINCE)
    assert insights.asked[0].splitlines()[:2] == [r'let agent = "x\" or true; union * //";',
                                                  "let since = datetime(2026-06-01T07:00:00.000Z);"]


def test_nothing_asks_for_what_was_said(insights):
    insights.rows["let turns ="] = [CALL]
    read = reader()
    for ask in (read.calls, read.scores, read.steps):
        ask(SINCE)
    read.story(TRACE, SINCE)
    assert len(insights.asked) == 6
    for query in insights.asked:
        assert "messages" not in query.lower() and "project-away" not in query, "it names every column that it wants"


def test_what_azure_moves_to_its_own_table_is_still_found(insights):
    insights.rows["let turns ="] = [CALL]
    reader().story(TRACE, SINCE)
    calls, scores = (next(query for query in insights.asked if text in query) for text in ("let turns", "let its_"))
    assert "coalesce(given, " in calls and "toolCallArguments" in calls and "toolCallResult" in calls
    assert "iff(isempty(content), why, reason)" in scores, "what's left in the old place is a pointer, not a reason"


@pytest.mark.parametrize(("answer", "says"), [
    (answered(403, {"error": {"code": "InsufficientAccessError"}}), "Log Analytics Reader"),
    (answered(400, {"error": {"code": "BadArgumentError"}}), r"couldn't answer \(status 400\)"),
    (answered(200, {"error": {"code": "PartialError"}, "tables": [{"columns": [], "rows": []}]}), "couldn't answer"),
    (answered(502, b"<html>"), r"status 502"),
    (requests.ConnectionError("no route to host"), "Application Insights didn't answer"),
])
def test_what_went_wrong_is_a_sentence_for_the_page(monkeypatch, answer, says):
    def post(*_, **__):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(traces.requests, "post", post)
    with pytest.raises(TracesError, match=says) as problem:
        reader().calls(SINCE)
    assert "Error" not in str(problem.value) and "route" not in str(problem.value)


def test_without_a_token_there_is_a_sentence_too():
    def refuse(scope):
        raise ClientAuthenticationError("AADSTS700016: tenant ...")
    with pytest.raises(TracesError, match="can't sign in to Application Insights.$"):
        AppInsights(RESOURCE, "voice-agent", SimpleNamespace(get_token=refuse)).calls(SINCE)


def test_the_link_opens_this_trace_in_the_portal():
    link = reader().link(TRACE)
    resource, packed = link.split("/resourceId/")[1].split("/source/LogsBlade.AnalyticsShareLinkToQuery/q/")
    assert unquote(resource) == RESOURCE
    query = gzip.decompress(base64.b64decode(unquote(packed.split("/")[0]))).decode()
    assert f'| where operation_Id == "{TRACE}"' in query


def test_the_list_does_without_explanations(insights):
    insights.rows["gen_ai.evaluation.result"] = [{name: value for name, value in SCORE.items() if name != "why"}]
    at = "2026-06-15T13:05:00.000+00:00"
    assert reader().scores(SINCE) == [Score("", "conv_1", "caller_sentiment", 4.0, True, at)]
    assert "explanation" not in insights.asked[0]
