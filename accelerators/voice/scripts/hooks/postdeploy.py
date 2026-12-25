"""After a deployment: waits until the new version is the one that answers, then says where everything is.

A deployment succeeds as soon as Container Apps has accepted it. If the new version can't start, the old one keeps
answering, so without this check a broken deployment would look like a good one.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

import voice_agent
from _common import NoToken, env, log, stop, token

ARM = "https://management.azure.com"
STARTING, ANSWERING = 300, 600  # seconds. New role assignments can take minutes to work.


def wait_until_started(values: Mapping[str, str]) -> None:
    app, group = values["API_CONTAINER_APP_NAME"], values["AZURE_RESOURCE_GROUP"]
    url = (f"{ARM}/subscriptions/{values['AZURE_SUBSCRIPTION_ID']}/resourceGroups/{group}"
           f"/providers/Microsoft.App/containerApps/{app}?api-version=2024-03-01")
    try:
        bearer = {"Authorization": f"Bearer {token(f'{ARM}/.default', values.get('AZURE_TENANT_ID', ''))}"}
    except NoToken as why:
        log(f"can't check that the new version started. {why}")
        return

    def started() -> str:
        found = fetch(url, bearer)["properties"]
        newest, ready = found.get("latestRevisionName"), found.get("latestReadyRevisionName")
        return "" if newest == ready else f"{newest} hasn't started. Until it does, {ready or 'nothing'} answers"

    if problem := wait(started, STARTING):
        stop(f"The new version isn't running: {problem}. Its log says why:\n"
             f"  az containerapp logs show --name {app} --resource-group {group} --type system")


def wait_until_answering(url: str, scenario: str) -> None:
    def answering() -> str:
        found = fetch(f"{url}/readyz")
        return "" if found.get("scenario") == scenario else f"it still answers for {found.get('scenario')}"

    if problem := wait(answering, ANSWERING):
        stop(f"{url} isn't ready: {problem}.")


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


def fetch(url: str, headers: Mapping[str, str] | None = None) -> Any:
    with urllib.request.urlopen(urllib.request.Request(url, headers=dict(headers or {})), timeout=30) as response:
        return json.load(response)


def next_steps(values: Mapping[str, str], url: str, scenario: str) -> str:
    line = voice_agent.phone_line(values)
    phone = {None: "none yet: docs/telephony.md", voice_agent.TWILIO: line and line["identifier"],
             voice_agent.TEAMS_PHONE: "Teams Phone needs one more step the first time: docs/telephony.md"}
    return f"""
The call center is running: {scenario}

  Call it         {url}/
  Associate desk  {url}/desk
  Supervisor      {url}/supervisor
  Phone number    {phone[line and line["provider"]]}

Check it with a few real calls: python evals/run_evals.py --live --tier smoke
"""


def main() -> None:
    values = env()
    url, scenario = values.get("API_URL", "").rstrip("/"), voice_agent.active_scenario()
    if not url:
        stop("API_URL isn't set. Run azd provision.")
    wait_until_started(values)
    wait_until_answering(url, scenario)
    print(next_steps(values, url, scenario), flush=True)


if __name__ == "__main__":
    main()
