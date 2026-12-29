"""Having Foundry score the calls, against a stand-in for the parts of Foundry that do it."""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError

import pytest
from conftest import ROOT

sys.path[:0] = [str(ROOT / "scripts" / "hooks")]

import _common  # noqa: E402
import postdeploy  # noqa: E402
import score_calls  # noqa: E402
import voice_agent  # noqa: E402

from core import traces  # noqa: E402

VERSIONS, EVALUATIONS = "evaluators/caller_sentiment/versions?api-version=v1", "openai/v1/evals"
RULES, OURS = "evaluationrules?api-version=v1", "evaluationrules/score-calls-adventure-works-voice"
SCORED = {"status": "completed", "result_counts": {"total": 12, "passed": 1, "failed": 2, "errored": 1, "skipped": 8}}
NO_ACCESS = ("Evaluation validation failed: The project managed identity does not have read access to the project's "
             "Application Insights. Grant the project managed identity a reader role on the resource.")


class Foundry:
    """Like the real one, it answers with more than it was given, takes a while to change a rule, and refuses another
    change until it's done."""

    def __init__(self):
        self.versions, self.evaluations, self.runs, self.changes = [], [], [], []
        self.rules, self.busy = {}, Counter()  # by the rule's path
        self.fails, self.refuses, self.refuses_rules = "", "", ""
        self.outspoken = False  # says why in the status line as well, up to 100 characters
        self.no_access = 0  # refuses this many rules, because the role that lets it read the traces is too new
        self.judge = "deployment_name"  # what a rubric calls the model that it needs
        self.progress = [{"status": "in_progress"}, SCORED]
        self.marks = []  # per call: (status, passed) of every score
        self.now = 1_800_000_000.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def answer(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        request = f"{method} {path}"
        if self.refuses:
            return 403, {"error": {"message": self.refuses}}
        if method != "GET":
            self.changes.append(request.split("?")[0])
        if path == RULES:
            return 200, {"value": [*self.rules.values(), {"id": "somebody-elses"}]}
        if path.startswith("evaluationrules/"):
            return self.schedule(method, path.split("?")[0], body)
        if request == f"GET {VERSIONS}&limit=100" and self.versions:
            return 200, {"value": self.versions[::-1]}
        if request == f"POST {VERSIONS}":
            if body["name"] in [dimension["id"] for dimension in body["definition"]["dimensions"]]:
                return 400, {"error": {"message": "A dimension conflicts with the evaluator name (primary metric)."}}
            takes = {"type": "object", "properties": {self.judge: {"type": "string"}}}
            self.versions.append({**body, "version": str(len(self.versions) + 1), "created_by": "someone",
                                  "definition": {**body["definition"], "init_parameters": takes}})
            return 201, self.versions[-1]
        if request == f"GET {EVALUATIONS}?limit=100&order=desc":
            return 200, {"data": self.evaluations[::-1], "has_more": False}
        if request == f"POST {EVALUATIONS}":
            self.evaluations.append({**body, "id": f"eval_{len(self.evaluations) + 1}", "object": "eval"})
            return 201, self.evaluations[-1]
        if request == f"POST {EVALUATIONS}/eval_1/runs":
            self.runs.append(body)
            return 201, {"id": "evalrun_1", "status": "queued", "report_url": "https://ai.example/report"}
        if request == f"GET {EVALUATIONS}/eval_1/runs/evalrun_1":
            return 200, {"id": "evalrun_1", **(self.progress.pop(0) if self.progress[1:] else self.progress[0])}
        if request == f"GET {EVALUATIONS}/eval_1/runs/evalrun_1/output_items?limit=100":
            return 200, {"data": [{"results": [{"status": status, "passed": passed} for status, passed in marks]}
                                  for marks in self.marks]}
        return 404, {"error": {"message": "There is no such thing."}}

    @property
    def rule(self) -> dict[str, Any]:
        (rule,) = self.rules.values()
        return rule

    def schedule(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        rule = self.rules.get(path)
        if self.busy[path]:
            self.busy[path] -= 1
            return (200, {**rule, "provisioningStatus": "Updating"}) if method == "GET" else (409, {})
        if method == "PUT" and self.refuses_rules:
            return 403, {"error": {"message": self.refuses_rules}}
        if method == "PUT" and self.no_access:
            self.no_access -= 1
            return 400, {"error": {"code": "UserError", "message": NO_ACCESS}}
        if method == "PUT":
            self.rules[path], self.busy[path] = {**body, "id": path.split("/")[1], "systemData": {}}, 2
            return 201, {**self.rules[path], "provisioningStatus": "Creating"}
        if not rule:
            return 400, {"error": {"code": "UserError", "message": f"Evaluation rule '{path}' not found"}}
        if method == "DELETE":
            del self.rules[path]
            return 204, None
        if self.fails:
            return 200, {**rule, "provisioningStatus": "Failed", "error": {"code": "x", "message": self.fails}}
        return 200, {**rule, "provisioningStatus": "Succeeded"}


@pytest.fixture
def foundry(monkeypatch) -> Iterator[Foundry]:
    kept = Foundry()

    class Answers(BaseHTTPRequestHandler):
        def answer(self) -> None:
            sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            assert self.headers["Authorization"] == f"Bearer for {_common.FOUNDRY}/.default"
            assert not sent or self.headers["Content-Type"] == "application/json"
            status, body = kept.answer(self.command, self.path.removeprefix("/api/projects/proj/"),
                                       json.loads(sent or "null"))
            self.send_response(status, body["error"]["message"][:100] if kept.outspoken and "error" in body else None)
            self.end_headers()
            self.wfile.write(b"" if body is None else json.dumps(body).encode())

        do_GET = do_POST = do_PUT = do_DELETE = answer

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    kept.values = {"AZURE_AI_PROJECT_ENDPOINT": f"http://127.0.0.1:{server.server_port}/api/projects/proj",
                   "SCORE_CALLS": "true", "SCORING_MODEL_DEPLOYMENT": "judge"}
    monkeypatch.setattr(_common, "token", lambda scope, tenant: f"for {scope}")
    monkeypatch.setattr(score_calls, "time", SimpleNamespace(monotonic=lambda: kept.now, time=lambda: kept.now,
                                                             sleep=kept.sleep))
    Thread(target=server.serve_forever, daemon=True).start()
    yield kept
    server.shutdown()
    server.server_close()


def test_foundry_scores_whole_calls_every_hour(foundry, capsys):
    score_calls.set_up(foundry.values, ["ava"])
    (rubric,), (evaluation,), action = foundry.versions, foundry.evaluations, foundry.rule["action"]
    assert action["source"]["agent_name"] == "ava" and action["evalId"] == evaluation["id"]
    assert action["evaluation_level"] == "conversation" and rubric["supported_evaluation_levels"] == ["conversation"]
    assert foundry.rule["enabled"] and foundry.rule["schedule"]["schedule"] == {"type": "Hourly"}
    # the admin page finds a score by its name
    assert {traces.MEASURES.get(one["name"]) for one in evaluation["testing_criteria"]} == {traces.SENTIMENT,
                                                                                            traces.COMPLETED}
    assert "every hour" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["model", "deployment_name"])
def test_a_rubric_gets_its_model_under_the_name_that_it_asks_for(foundry, name):
    foundry.judge = name
    score_calls.set_up(foundry.values, ["ava"])
    assert foundry.evaluations[0]["testing_criteria"][0]["initialization_parameters"] == {name: "judge"}


def test_the_next_deployment_changes_nothing(foundry, capsys):
    first = score_calls.set_up(foundry.values, ["ava"])
    foundry.changes.clear()
    capsys.readouterr()
    assert score_calls.set_up(foundry.values, ["ava"]) == first
    assert foundry.changes == [] and capsys.readouterr().out == ""


def test_a_change_replaces_no_more_than_it_has_to(foundry, monkeypatch):
    def changes(*agents: str, **values: str) -> list[str]:
        foundry.changes.clear()
        score_calls.set_up({**foundry.values, **values}, agents)
        return [change.split("/")[0] for change in foundry.changes]

    changes("ava")
    assert changes("ava", "emma") == ["PUT evaluationrules"]
    assert [rule["action"]["source"]["agent_name"] for rule in foundry.rules.values()] == ["ava", "emma"]
    assert changes("emma") == ["DELETE evaluationrules"], "nobody calls Ava anymore"
    assert changes("emma", SCORING_MODEL_DEPLOYMENT="another") == ["POST openai", "PUT evaluationrules"]
    rubric = json.loads(json.dumps(score_calls.SENTIMENT))
    rubric["definition"]["dimensions"][0]["description"] += "\nSarcasm isn't praise."
    monkeypatch.setattr(score_calls, "SENTIMENT", rubric)
    assert changes("emma") == ["POST evaluators", "POST openai", "PUT evaluationrules"]
    assert foundry.evaluations[-1]["testing_criteria"][0]["evaluator_version"] == "2"


def test_turning_it_off_keeps_the_scores(foundry, capsys):
    score_calls.set_up(foundry.values, ["ava"])
    off = {**foundry.values, "SCORE_CALLS": "false"}
    assert score_calls.set_up(off, ["ava"]) == ""
    assert not foundry.rules and foundry.evaluations
    assert "no longer scores" in capsys.readouterr().out
    foundry.changes.clear()
    score_calls.set_up(off, ["ava"])
    assert foundry.changes == [] and capsys.readouterr().out == ""


def test_scoring_starts_again_after_foundry_stopped_it(foundry, capsys):
    score_calls.set_up(foundry.values, ["ava"])
    foundry.rule.update(enabled=False, error={"code": "x", "message": "Too many runs failed."})
    score_calls.set_up(foundry.values, ["ava"])
    assert foundry.rule["enabled"] and "Too many runs failed." in capsys.readouterr().out


def test_a_schedule_that_failed_is_not_taken_for_a_good_one(foundry):
    foundry.fails = "The project can't read the traces."
    for _ in range(2):  # the second time, the rule is there and looks right
        with pytest.raises(ValueError, match="can't read the traces"):
            score_calls.set_up(foundry.values, ["ava"])
    foundry.fails = ""
    assert score_calls.set_up(foundry.values, ["ava"]) == "eval_1"


def test_a_new_environment_gets_time_until_foundry_may_read_its_traces(foundry, capsys):
    foundry.no_access, began = 8, foundry.now
    assert score_calls.set_up(foundry.values, ["ava"]) == "eval_1"
    assert foundry.rule["enabled"] and foundry.now - began >= 120
    assert capsys.readouterr().out.count("waiting") == 1


def test_a_deployment_does_not_wait_for_a_role_that_is_missing(foundry):
    foundry.refuses_rules, began = "You need the role Foundry User.", foundry.now
    with pytest.raises(HTTPError, match="Foundry User"):
        score_calls.set_up(foundry.values, ["ava"])
    assert foundry.now == began


@pytest.mark.parametrize(("change", "says"), [
    ({"values": {"SCORING_MODEL_DEPLOYMENT": ""}}, "there's no model to do it yet. Run azd provision"),
    ({"no_access": 1000, "outspoken": True}, NO_ACCESS),
    ({"refuses": "You need the role Foundry User."}, "HTTP Error 403: Forbidden (You need the role Foundry User.)"),
    ({"refuses": "You need the role Foundry User.", "outspoken": True}, "403: You need the role Foundry User."),
    ({"refuses": "No.", "values": {"SCORE_CALLS": "false"}}, "couldn't check that Foundry has stopped scoring calls"),
    ({"busy": Counter({OURS: 1000})}, "still busy"),
])
def test_a_deployment_succeeds_without_scores(foundry, capsys, change, says):
    values = {**foundry.values, **change.get("values", {})}
    if "busy" in change:
        score_calls.set_up(values, ["adventure-works-voice"])
    vars(foundry).update(change | {"values": values})
    postdeploy.score_the_calls(values, ["retail-orders"])
    said = capsys.readouterr().out
    assert says in said and "To try again: python scripts/hooks/score_calls.py" in said
    assert said.count(change.get("refuses", says)[:60]) == 1


def command(monkeypatch, foundry: Foundry, *options: str) -> None:
    monkeypatch.setattr(sys, "argv", ["score_calls.py", *options])
    monkeypatch.setattr(score_calls, "env", lambda: foundry.values)
    score_calls.main()


def test_calls_from_before_can_be_scored_too(foundry, monkeypatch, capsys):
    """Foundry's own count says one error, because it counts a call with an error and a bad mark as failed."""
    good, bad, error = ("completed", True), ("completed", False), ("error", None)
    foundry.marks = [[good, good], [good, bad], [good, error], [bad, error], *[[("skipped", None)] * 2] * 8]
    command(monkeypatch, foundry, "--days", "7")
    (run,) = foundry.runs
    source, week = run["data_source"]["trace_source"], 7 * 24 * 60 * 60
    assert run["evaluation_level"] == "conversation" and source["agent_name"] == "adventure-works-voice"
    assert source["start_time"] <= foundry.now - week <= foundry.now <= source["end_time"]
    said = capsys.readouterr().out
    assert "done: 2 of 12 calls got all their scores, 8 were left out" in said and "and 2 had an error" in said


@pytest.mark.parametrize(("ends", "says"), [
    ({"status": "completed", "result_counts": {"total": 0}}, "found no calls"),
    ({"status": "completed", "result_counts": {"total": 26, "skipped": 26}}, "the caller spoke, and nobody did"),
    ({"status": "canceled", "result_counts": {"total": 26, "skipped": 26}}, "the status canceled, and no reason"),
    ({"status": "failed", "error": {"message": "The judge has no quota left."}}, "no quota left"),
    ({"status": "in_progress"}, "still at it"),
])
def test_a_run_without_scores_says_why(foundry, monkeypatch, capsys, ends, says):
    foundry.progress = [ends]
    with pytest.raises(SystemExit) as stopped:
        command(monkeypatch, foundry, "--days", "1")
    assert says in capsys.readouterr().out + str(stopped.value)


def test_one_assistant_without_calls_does_not_hide_the_scores_of_another(foundry, monkeypatch, capsys):
    monkeypatch.setattr(voice_agent, "active_scenarios", lambda: ["card-services", "retail-orders"])
    foundry.progress = [{"status": "completed", "result_counts": {"total": 0}}, SCORED]
    command(monkeypatch, foundry, "--days", "7")
    said = capsys.readouterr().out
    assert "woodgrove-cards-voice: nothing was scored: Foundry found no calls" in said
    assert "adventure-works-voice: done: 4 of 12 calls" in said


def test_the_command_says_how_to_turn_scoring_on(foundry, monkeypatch, capsys):
    foundry.values["SCORE_CALLS"] = "false"
    command(monkeypatch, foundry)
    assert "azd env set SCORE_CALLS true" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="SCORE_CALLS isn't true"):
        command(monkeypatch, foundry, "--days", "7")
