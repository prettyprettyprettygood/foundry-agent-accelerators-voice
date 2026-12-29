"""Before azd down: takes the assistants out of the Foundry project, and protects a resource group that you brought.

azd deletes the project, but an assistant that's still in it can survive that. It then gets in the way of the next
deployment under the same name, and can hold on to its phone number. Afterwards it's too late to delete it.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from urllib.error import HTTPError
from urllib.parse import quote

import voice_agent
from _common import (
    ARM,
    FOUNDRY,
    NoToken,
    agent_url,
    call,
    env,
    fetch,
    infrastructure,
    log,
    phone_lines,
    sign_in,
    stop,
    voice_agents,
)


def main() -> None:
    values = env()
    voice_agent.write(values, allow_missing=True)  # azd reads the definition even to delete it
    bicep = infrastructure() == "bicep"  # Terraform deletes whatever it created, wherever that is
    group, app = values.get("EXISTING_RESOURCE_GROUP"), values.get("ENTRA_CLIENT_ID")
    try:
        take_out_assistants(values)
    except (NoToken, OSError, ValueError, KeyError) as why:  # never a reason to stop azd down
        log(f"couldn't look for assistants in Foundry: {why}")
    if bicep and app and not values.get("EXISTING_ENTRA_CLIENT_ID"):
        log(f"azd down keeps the app registration {app}, because it lives in Microsoft Entra ID and not in Azure.\n"
            "       The next deployment of this environment uses it again. If there won't be one, delete it: "
            f"az ad app delete --id {app}")
    if group and (foundry := values.get("AZURE_AI_ACCOUNT_NAME")):
        log(f"once the Foundry resource is deleted, its name stays blocked for 48 hours. --purge can't free it in a "
            "group that\n       you brought. This does, with rights on the subscription: az cognitiveservices account "
            f"purge \\\n         --name {foundry} --resource-group {group} --location {values.get('AZURE_LOCATION')}")
    if bicep and group:
        # After a deployment that failed, azd takes every group in it for its own and deletes it, with all that's in it.
        # After one that worked, it finds nothing to delete. So it can only do harm.
        stop(f"azd down stops here to protect {group}, because the group isn't its own. No Azure resource was "
             f"deleted.\n       Delete those with the tag azd-env-name={values.get('AZURE_ENV_NAME')} there yourself.\n"
             "       To deploy this environment again after that, run azd provision --no-state and then azd deploy.")


def take_out_assistants(values: Mapping[str, str]) -> None:
    project = own_project(values)
    if not project:
        return
    bearer = sign_in(FOUNDRY, values)
    names = voice_agents(project, bearer)
    if not names:
        return
    if not agreed(values["AZURE_ENV_NAME"], ", ".join(names)):
        log("they stay in Foundry. If the next deployment under this name fails, see docs/troubleshooting.md.")
        return
    for name in names:
        try:
            delete(project, name, bearer)
            log(f"deleted {name}")
        except (OSError, ValueError, KeyError) as why:
            log(f"couldn't delete {name}: {why}")


def own_project(values: Mapping[str, str]) -> str:
    """Where this environment's project answers. Its tag has to say that it's ours, because we delete things in it."""
    project = values.get("AZURE_AI_PROJECT_ID", "")
    names = re.search(r"/accounts/([\w-]+)/projects/([\w-]+)$", project)
    if not names:
        return ""  # nothing was deployed
    try:
        found = fetch(f"{ARM}{project}?api-version=2026-09-01", sign_in(ARM, values))
    except HTTPError as error:
        if error.code == 404:
            return ""  # already deleted
        raise
    if (found.get("tags") or {}).get("azd-env-name") != values.get("AZURE_ENV_NAME"):
        return ""
    return f"https://{names[1]}.services.ai.azure.com/api/projects/{names[2]}"


def agreed(environment: str, names: str) -> bool:
    if os.environ.get("AZD_CONFIRM_FOUNDRY_CLEANUP") == environment:  # for scripts, as in the event-driven accelerator
        return True
    if not sys.stdin.isatty():
        return False
    print(f"\nVoice agents in this environment: {names}\n"
          "They can outlive the Foundry project, and then get in the way of the next deployment.\n"
          "Deleting them now also disconnects their phone numbers. Nothing else is deleted yet.")
    try:
        return input("Delete them? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def delete(project: str, name: str, bearer: Mapping[str, str]) -> None:
    agent = agent_url(project, name)
    for line in phone_lines(project, name, bearer):
        binding = f"{agent}/telephony/bindings/{quote(line['id'], safe='')}?api-version=v1"
        version = call(binding, bearer)[0]["ETag"]
        call(binding, {**bearer, "If-Match": version}, "DELETE")
        log(f"disconnected {line.get('phone_number') or 'the phone line'}. "
            "What's left to do at the provider: docs/telephony.md#disconnect-a-line")
    call(f"{agent}?api-version=v1&force=true", bearer, "DELETE")


if __name__ == "__main__":
    main()
