"""Before a deployment: the assistant's final definition, now that the API and its connection exist.

A phone number stays with the agent it's connected to. If a change of scenario brings a new agent, azd would replace the
API first and then fail to connect the number. Callers would reach the old assistant with the tools of the new scenario,
so this looks for the number before anything changes. With several scenarios, the first one answers the phone.
"""

from __future__ import annotations

from collections.abc import Mapping

import voice_agent
from _common import FOUNDRY, NoToken, env, log, phone_lines, sign_in, stop, voice_agents


def keep_the_number(values: Mapping[str, str]) -> None:
    first, *others = voice_agent.active_scenarios()
    line, new = voice_agent.phone_line(values), voice_agent.agent_name(first, values)
    if not line:
        return
    try:
        holder = who_has(line["identifier"], new, values)
    except (NoToken, OSError, ValueError, KeyError) as why:  # azd still notices, only later
        log(f"couldn't check which agent has {line['identifier']}: {why}")
        return
    if holder:
        keep = (f"put the scenario of {holder} first in scenarios/ACTIVE, because that one answers the phone." if others
                else "keep the agent and change what it does:\n"
                     f"  azd env set VOICE_AGENT_NAME {holder}\n  azd up")
        stop(f"{line['identifier']} belongs to the agent {holder}, and azd can't give it to {new}. Nothing was "
             f"deployed.\nTo keep the number, {keep}\n"
             "Or disconnect the number first: docs/telephony.md#disconnect-a-line")


def who_has(identifier: str, new: str, values: Mapping[str, str]) -> str | None:
    """The other agent in this project that answers a phone line."""
    project, bearer = values["AZURE_AI_PROJECT_ENDPOINT"].rstrip("/"), sign_in(FOUNDRY, values)
    for agent in voice_agents(project, bearer):
        for line in phone_lines(project, agent, bearer) if agent != new else ():
            account = f"28:orgid:{line.get('resource_account_object_id')}"
            if identifier.lower() in (line.get("phone_number"), account.lower()):
                return agent
    return None


if __name__ == "__main__":
    found = env()
    voice_agent.write(found)
    keep_the_number(found)
