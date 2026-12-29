"""Has Foundry score the calls: how the caller felt, and whether they got what they called for.

    python scripts/hooks/score_calls.py             set the scoring up or take it away, as every deployment does
    python scripts/hooks/score_calls.py --days 7    and score the calls of the last seven days now

Foundry keeps a trace of every call. With SCORE_CALLS=true, a rule in the project has a model read the new ones every
hour, and Foundry saves the scores next to the traces, where the admin page finds them (src/api/core/traces.py). Each
voice agent has a rule of its own. Everything runs in Foundry, so this only says what to score, and changes nothing if
that's already in place.

The model reads what was said, and never hears the caller. Microsoft's code of conduct for AI services doesn't allow
anyone to work out feelings from the way somebody speaks. Foundry leaves out calls in which the caller only typed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

import voice_agent
from _common import FOUNDRY, NoToken, call, env, log, sign_in, stop

AT_MOST = 100  # calls in one run. If there are more, Foundry picks some at random.
CHANGING, SCORING = 120, 1800  # seconds to wait for a change to a rule, and for a run
PERMITTING, NOT_YET = 600, "does not have read access"  # seconds for a new role, and what Foundry says until it works
OURS, EVALUATIONS = "score-calls-", "openai/v1/evals"  # what the names of our rules begin with, before the agent's name
SPOKEN = "Foundry only scores calls in which the caller spoke"

SENTIMENT = {
    "name": "caller_sentiment",
    "display_name": "Caller sentiment",
    "description": "How the caller feels about the call, judged by their words alone.",
    "evaluator_type": "custom",
    "categories": ["quality"],
    "supported_evaluation_levels": ["conversation"],  # Foundry would skip it for whole calls without this
    "definition": {
        "type": "rubric",
        "scoring": {"mode": "likert"},
        "pass_threshold": 0.5,
        "dimensions": [{"id": "sentiment", "always_applicable": True, "description": """\
How the caller feels about this call, judged only by what they say, in whatever language they say it.
5: delighted. They praise the help, or thank the assistant more warmly than politeness asks for.
4: content. They say that it helped or that they're happy with the outcome, or they're friendly throughout.
3: neutral. They're businesslike, or say too little to tell. An ordinary "thanks, bye" isn't a sign of either.
2: annoyed or disappointed. They complain, say that they have to repeat themselves, or doubt what they're told.
1: angry or in distress. They insult, threaten to leave, or give up in protest.
What they say at the end counts more than how they began. The problem that they call about isn't a mood in itself.
Don't judge the assistant, and don't guess from pauses, spelling or anything else about how they may have sounded."""}],
    },
}


class Project:
    """The Foundry project, as whoever is signed in to azd may use it."""

    def __init__(self, values: Mapping[str, str]):
        self.url, self.bearer = values["AZURE_AI_PROJECT_ENDPOINT"].rstrip("/"), sign_in(FOUNDRY, values)

    def get(self, path: str) -> dict[str, Any] | None:
        try:
            return json.loads(call(f"{self.url}/{path}", self.bearer)[1])
        except HTTPError as error:
            if error.code == 404 or "not found" in error.msg:  # which it says with a 400 when it's a rule
                return None
            raise

    def send(self, path: str, body: Any, method: str = "POST") -> dict[str, Any]:
        return json.loads(call(f"{self.url}/{path}", self.bearer, method, body)[1])

    def delete(self, path: str) -> None:
        call(f"{self.url}/{path}", self.bearer, "DELETE")


def wanted(values: Mapping[str, str]) -> bool:
    return values.get("SCORE_CALLS", "").strip().lower() in ("true", "1")


def set_up(values: Mapping[str, str], agents: Sequence[str]) -> str:
    """Has the calls of these agents scored every hour, or no longer. Returns the ID of the evaluation that gets the
    scores."""
    judge = values.get("SCORING_MODEL_DEPLOYMENT")
    if not wanted(values):
        if values.get("AZURE_AI_PROJECT_ENDPOINT") and take_away(Project(values)):
            log("Foundry no longer scores the calls. The scores that it gave stay.")
        return ""
    if not (judge and values.get("AZURE_AI_PROJECT_ENDPOINT")):
        raise ValueError("there's no model to do it yet. Run azd provision")
    project = Project(values)
    evaluation = evaluation_of(project, criteria(sentiment(project), judge))
    rules, changed = {rule_of(agent): every_hour(evaluation, agent) for agent in agents}, []
    take_away(project, but=rules)
    for path, rule in rules.items():
        now = settled(project, path)
        if now and now.get("provisioningStatus") != "Failed" and covers(now, rule):
            continue
        if now and now.get("error"):
            log(f"Foundry had stopped scoring the calls, because: {now['error'].get('message')}")
        schedule(project, path, rule)
        changed.append(path)
    for path in changed:  # Foundry works on all of them at once
        now = settled(project, path) or {}
        if now.get("provisioningStatus") == "Failed":
            raise ValueError((now.get("error") or {}).get("message") or "Foundry couldn't schedule it")
    if changed:
        log("from now on, Foundry scores the new calls every hour")
    return evaluation


def rule_of(agent: str) -> str:
    return f"evaluationrules/{OURS}{quote(agent, safe='')}?api-version=v1"


def take_away(project: Project, but: Collection[str] = ()) -> bool:
    """Deletes our rules, for example that of an assistant which no longer runs. Returns whether there were any."""
    there = (project.get("evaluationrules?api-version=v1") or {}).get("value", ())
    ours = [rule_of(rule["id"].removeprefix(OURS)) for rule in there if rule["id"].startswith(OURS)]
    unwanted = [path for path in ours if path not in but]
    for path in unwanted:
        if settled(project, path):
            project.delete(path)
    return bool(unwanted)


def schedule(project: Project, path: str, rule: Mapping[str, Any]) -> None:
    """In a new environment, Azure needs a few minutes until the project may read its traces. Until then, Foundry
    refuses the rule."""
    give_up, told = time.monotonic() + PERMITTING, False
    while True:
        try:
            project.send(path, rule, "PUT")
            return
        except HTTPError as error:
            if NOT_YET not in str(error) or time.monotonic() >= give_up:
                raise
        if not told:
            log("waiting until Foundry may read the traces, because Azure can take ten minutes for a new role. "
                "You can already use the call center")
            told = True
        time.sleep(15)


def settled(project: Project, path: str) -> dict[str, Any] | None:
    """The rule, if there is one. Foundry refuses a change while it's still working on the last one."""
    give_up = time.monotonic() + CHANGING
    while (rule := project.get(path)) and rule.get("provisioningStatus") in ("Creating", "Updating", "Deleting"):
        if time.monotonic() >= give_up:
            raise TimeoutError("Foundry is still busy with the last change")
        time.sleep(5)
    return rule


def sentiment(project: Project) -> dict[str, Any]:
    """Our own evaluator, in the version with exactly this rubric. Another wording makes another version."""
    path = f"evaluators/{SENTIMENT['name']}/versions?api-version=v1"
    ours = {key: SENTIMENT[key] for key in ("supported_evaluation_levels", "definition")}
    for version in (project.get(f"{path}&limit=100") or {}).get("value", ()):
        if covers(version, ours):
            return version
    made = project.send(path, SENTIMENT)
    if len(made["definition"]["dimensions"]) > 1:
        log("Foundry added something to the rubric for sentiment, so its scores aren't only about sentiment")
    return made


def criteria(own: Mapping[str, Any], judge: str) -> list[dict[str, Any]]:
    """What gets a score, under the names that src/api/core/traces.py looks for."""
    takes = (own["definition"].get("init_parameters") or {}).get("properties") or {}
    model = "model" if "model" in takes and "deployment_name" not in takes else "deployment_name"  # both are in use
    common = {"type": "azure_ai_evaluator", "data_mapping": {"messages": "{{item.messages}}"}}
    return [{**common, "name": "caller_sentiment", "evaluator_name": own["name"],
             "evaluator_version": str(own["version"]), "initialization_parameters": {model: judge}},
            {**common, "name": "task_completion", "evaluator_name": "builtin.task_completion",
             "initialization_parameters": {"deployment_name": judge}}]


def evaluation_of(project: Project, criteria: list[dict[str, Any]]) -> str:
    """The evaluation with these criteria. They can't change later, so others need an evaluation of their own."""
    mark = hashlib.sha256(json.dumps(criteria, sort_keys=True).encode()).hexdigest()
    for found in (project.get(f"{EVALUATIONS}?limit=100&order=desc") or {}).get("data", ()):
        if (found.get("metadata") or {}).get("criteria") == mark:
            return found["id"]
    return project.send(EVALUATIONS, {
        "name": "Real calls", "data_source_config": {"type": "azure_ai_source", "scenario": "traces"},
        "testing_criteria": criteria, "metadata": {"criteria": mark}})["id"]


def every_hour(evaluation: str, agent: str) -> dict[str, Any]:
    return {"displayName": f"Score the calls of {agent}",
            "description": "How callers felt, and whether they got what they called for. For the admin page.",
            "action": {"type": "traceEvaluation", "evalId": evaluation, "evaluation_level": "conversation",
                       "source": {"type": "azure_ai_traces", "agent_name": agent, "max_traces": AT_MOST}},
            "eventType": "timerTrigger",
            "schedule": {"type": "Recurrence", "interval": 1, "schedule": {"type": "Hourly"}},
            "enabled": True}


def covers(found: Any, asked: Any) -> bool:
    """Whether everything we ask for is there. Foundry adds fields of its own, which don't matter."""
    if isinstance(asked, dict):
        return isinstance(found, dict) and all(covers(found.get(key), value) for key, value in asked.items())
    if isinstance(asked, list):
        return isinstance(found, list) and all(any(covers(one, value) for one in found) for value in asked)
    return found == asked


def score_now(values: Mapping[str, str], agents: Sequence[str], evaluation: str, days: int) -> None:
    """Scores calls from before the rules, or without waiting for them."""
    project, runs = Project(values), f"{EVALUATIONS}/{evaluation}/runs"
    started = {agent: start(project, runs, agent, days) for agent in agents}
    results = {agent: result(project, runs, run) for agent, run in started.items()}
    for agent, (scored, says) in results.items():
        log(f"{agent}: {'done' if scored else 'nothing was scored'}: {says}")
    if not any(scored for scored, _ in results.values()):
        stop("There are no new scores. See docs/troubleshooting.md.")
    log("It takes a few minutes until the admin page has the scores and the errors.")


def start(project: Project, runs: str, agent: str, days: int) -> dict[str, Any]:
    now = int(time.time())
    run = project.send(runs, {
        "name": f"{agent}, last {days} days", "evaluation_level": "conversation",
        "data_source": {"type": "azure_ai_trace_data_source", "trace_source": {
            "type": "agent_filter", "agent_name": agent, "max_traces": AT_MOST,
            "start_time": now - days * 86400, "end_time": now + 600}}})
    log(f"{agent}: scoring up to {AT_MOST} calls of the last {days} days: {run.get('report_url') or run['id']}")
    return run


def result(project: Project, runs: str, run: dict[str, Any]) -> tuple[bool, str]:
    """Waits for a run. Returns whether there are scores, with the numbers or the reason."""
    give_up = time.monotonic() + SCORING
    while run["status"] not in ("completed", "failed", "canceled"):
        if time.monotonic() >= give_up:
            stop("Foundry is still at it. The scores appear on the admin page when it's done.")
        time.sleep(10)
        run = project.get(f"{runs}/{run['id']}") or {"status": "canceled"}
    counts = run.get("result_counts") or {}
    total, left_out = (counts.get(name, 0) for name in ("total", "skipped"))
    if run["status"] != "completed":
        why = (run.get("error") or {}).get("message")
        return False, why or f"the run has the status {run['status']}, and no reason"
    if not total:
        return False, "Foundry found no calls that have been over for a few minutes"
    if total == left_out:
        return False, f"{SPOKEN}, and nobody did"
    # Foundry's own count leaves out calls with an error in one score and a bad mark in the other.
    calls = (project.get(f"{runs}/{run['id']}/output_items?limit={AT_MOST}") or {}).get("data", ())
    failed = sum(any(score.get("status") == "error" for score in found.get("results") or ()) for found in calls)
    return True, (f"{total - left_out - failed} of {total} calls got all their scores"
                  + (f", {left_out} were left out, because {SPOKEN}" if left_out else "")
                  + (f", and {failed} had an error" if failed else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, choices=range(1, 91), metavar="1-90",
                        help="also score the calls of the last days now")
    days, values = parser.parse_args().days, env()
    agents = [voice_agent.agent_name(scenario, values) for scenario in voice_agent.active_scenarios()]
    try:
        evaluation = set_up(values, agents)
        if not evaluation:
            (stop if days else log)("SCORE_CALLS isn't true, so no model scores the calls. To turn it on:\n"
                                    "  azd env set SCORE_CALLS true\n  azd up")
        elif days:
            score_now(values, agents, evaluation, days)
        else:
            log(f"Foundry scores the calls of {', '.join(agents)} every hour")
    except (NoToken, OSError, ValueError, KeyError) as why:
        stop(f"Foundry can't score the calls: {why}.")


if __name__ == "__main__":
    main()
