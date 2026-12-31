"""After a deployment: waits until the new version is the one that answers, then says where everything is.

A deployment succeeds as soon as Container Apps has accepted it. If the new version can't start, the old one keeps
answering, so without this check a broken deployment would look like a good one. The same goes for sign-in: the API
trusts the ingress to say who someone is, so this also makes sure that nobody else can. azd has deployed the assistant
of the first scenario by then, and this deploys those of the others. Last, it turns the scoring of calls on or off,
because that needs the assistants to be there.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
from collections.abc import Mapping
from typing import Any

import score_calls
import voice_agent
from _common import ARM, FOUNDRY, NoToken, agent_url, call, env, fetch, log, sign_in, stop

STARTING, ANSWERING = 300, 600  # seconds. New role assignments can take minutes to work.


def wait_until_started(values: Mapping[str, str]) -> None:
    app, group = values["API_CONTAINER_APP_NAME"], values["AZURE_RESOURCE_GROUP"]
    url = (f"{ARM}/subscriptions/{values['AZURE_SUBSCRIPTION_ID']}/resourceGroups/{group}"
           f"/providers/Microsoft.App/containerApps/{app}?api-version=2024-03-01")
    try:
        bearer = sign_in(ARM, values)
    except NoToken as why:
        log(f"can't check that the new version started. {why}")
        return

    def started() -> str:
        found = fetch(url, bearer)["properties"]
        newest, ready = found.get("latestRevisionName"), found.get("latestReadyRevisionName")
        return "" if newest == ready else f"{newest} hasn't started. Until it does, {ready or 'nothing'} answers"

    if problem := wait(started, STARTING):
        show = f"  az containerapp logs show --name {app} --resource-group {group} --type"
        stop(f"The new version isn't running: {problem}. The log of the app or of the platform says why:\n"
             f"{show} console\n{show} system")


def wait_until_answering(url: str, scenarios: list[str]) -> None:
    def answering() -> str:
        found = list(fetch(f"{url}/readyz")["scenarios"])
        return "" if found == scenarios else f"it still answers for {', '.join(found)}"

    if problem := wait(answering, ANSWERING):
        stop(f"{url} isn't ready: {problem}.")


def refuse_forged_sign_in(values: Mapping[str, str], url: str) -> None:
    """The ingress removes sign-in headers that a visitor made up, but only while its sign-in settings are in place."""
    claims = [{"typ": "oid", "val": "forged"}, {"typ": "roles", "val": "Supervisor"}]
    forged = base64.b64encode(json.dumps({"claims": claims}).encode()).decode()

    def refused() -> str:
        try:
            fetch(f"{url}/api/desk", {"x-ms-client-principal": forged})
        except urllib.error.HTTPError as error:
            return "" if error.code in (401, 403) else str(error)
        except ValueError:  # not JSON, so a sign-in page
            return ""
        app, group = values["API_CONTAINER_APP_NAME"], values["AZURE_RESOURCE_GROUP"]
        stop(f"Anyone can open the associate desk! {url} believes sign-in headers that visitors make up, so its "
             "sign-in settings are missing. Take it offline now, then put the settings back:\n"
             f"  az containerapp ingress disable --name {app} --resource-group {group}\n"
             "  azd provision --no-state")  # without it, azd skips templates that haven't changed

    if problem := wait(refused, STARTING):
        stop(f"Couldn't check that {url} turns strangers away: {problem}.")


def deploy_the_others(values: Mapping[str, str], scenarios: list[str]) -> None:
    """The assistants of all scenarios but the first. If nothing has changed, Foundry keeps the version it has."""
    first, *others = (voice_agent.agent_name(scenario, values) for scenario in scenarios)
    if not others:
        return
    try:
        project, bearer = values["AZURE_AI_PROJECT_ENDPOINT"].rstrip("/"), sign_in(FOUNDRY, values)
        deployed = fetch(f"{agent_url(project, first)}?api-version=v1", bearer)["versions"]["latest"]["definition"]
        for scenario, name in zip(scenarios[1:], others, strict=True):
            made = call(f"{agent_url(project, name)}/versions?api-version=v1", bearer, "POST",
                        {"definition": voice_agent.like(deployed, scenario, values)})[1]
            log(f"voice agent for {scenario}: {name}, version {json.loads(made)['version']}")
    except (NoToken, OSError, ValueError, KeyError) as why:
        stop(f"The assistants of {', '.join(scenarios[1:])} aren't all deployed: {why}. Run azd deploy again.")


def score_the_calls(values: Mapping[str, str], scenarios: list[str]) -> None:
    """Callers don't need it, so a problem with it doesn't fail the deployment."""
    try:
        score_calls.set_up(values, [voice_agent.agent_name(scenario, values) for scenario in scenarios])
    except (NoToken, OSError, ValueError, KeyError) as why:
        problem = "Foundry can't score the calls" if score_calls.wanted(values) else (
            "couldn't check that Foundry has stopped scoring calls")
        log(f"{problem}: {why}.\n       To try again: python scripts/hooks/score_calls.py")


def wait(check: Any, seconds: float, pause: float = 10) -> str:
    """Repeats a check until it finds no problem. Returns the last problem when the time is up."""
    give_up, told = time.monotonic() + seconds, ""
    while True:
        try:
            problem = check()
        except (OSError, ValueError, KeyError) as error:  # URLError and HTTPError are OSErrors
            problem = str(error) or type(error).__name__
        if not problem or time.monotonic() >= give_up:
            return problem
        if problem != told:
            log(f"waiting: {problem}")
            told = problem
        time.sleep(pause)


def next_steps(values: Mapping[str, str], url: str, scenarios: list[str]) -> str:
    line, number = voice_agent.phone_line(values), values.get("TELEPHONY_IDENTIFIER", "").strip()
    phone = {None: number or "none that azd knows of: docs/telephony.md", voice_agent.TWILIO: number,
             voice_agent.TEAMS_PHONE: "the number of your Teams resource account (docs/telephony.md)"}
    return f"""
The call center is running: {', '.join(scenarios)}

  For callers   {url}
  For staff     {url}/staff
  Phone number  {phone[line and line["provider"]]}

Check it with a few real calls: python evals/run_evals.py --live --tier smoke
"""


def main() -> None:
    values = env()
    url, scenarios = values.get("API_URL", "").rstrip("/"), voice_agent.active_scenarios()
    if not url:
        stop("API_URL isn't set. Run azd provision.")
    wait_until_started(values)
    wait_until_answering(url, scenarios)
    refuse_forged_sign_in(values, url + voice_agent.path(scenarios[0]))
    deploy_the_others(values, scenarios)
    print(next_steps(values, url, scenarios), flush=True)
    score_the_calls(values, scenarios)  # last, because in a new environment it can take a few minutes


if __name__ == "__main__":
    main()
