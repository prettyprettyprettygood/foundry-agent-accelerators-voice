"""Before azd down: takes the assistants out of the Foundry project, and says what stays.

azd deletes the project, but an assistant that's still in it can survive that. It then gets in the way of the next
deployment under the same name, and can hold on to its phone number. Afterwards it's too late to delete it.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

import select_iac
import voice_agent
from _common import ARM, NoToken, call, env, fetch, log, token

FOUNDRY = "https://ai.azure.com"


def main() -> None:
    values = env()
    voice_agent.write(values, allow_missing=True)  # azd reads the definition even to delete it
    bicep = select_iac.active() == "bicep"  # Terraform deletes whatever it created, wherever that is
    group, app = values.get("EXISTING_RESOURCE_GROUP"), values.get("ENTRA_CLIENT_ID")
    if bicep and group:
        log(f"azd down only deletes resource groups that it created, so everything stays in {group}.\n"
            f"       Delete the resources with the tag azd-env-name={values.get('AZURE_ENV_NAME')} there yourself.")
    else:
        try:
            take_out_assistants(values)
        except (NoToken, OSError, ValueError, KeyError) as why:  # never a reason to stop azd down
            log(f"couldn't look for assistants in Foundry: {why}")
    if bicep and app and not values.get("EXISTING_ENTRA_CLIENT_ID"):
        log(f"azd down keeps the app registration {app}, because it lives in Microsoft Entra ID and not in Azure.\n"
            "       The next deployment of this environment uses it again. If there won't be one, delete it: "
            f"az ad app delete --id {app}")


def take_out_assistants(values: Mapping[str, str]) -> None:
    project = own_project(values)
    if not project:
        return
    bearer = sign_in(FOUNDRY, values)
    names = [agent["name"] for agent in listed(f"{project}/agents", bearer, "&kind=voice")]
    if not names:
        return
    if not agreed(values["AZURE_ENV_NAME"], " and ".join(names)):
        log("they stay in Foundry. If the next deployment under this name fails, see docs/troubleshooting.md.")
        return
    for name in names:
        try:
            delete(f"{project}/agents/{quote(name, safe='')}", bearer)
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
    print(f"\nazd down can leave {names} behind in Foundry, where it gets in the way of the next deployment.\n"
          "Deleting it now also disconnects its phone number. azd asks about everything else afterwards.")
    try:
        return input(f"Delete {names}? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def delete(agent: str, bearer: Mapping[str, str]) -> None:
    for line in listed(f"{agent}/telephony/bindings", bearer):
        binding = f"{agent}/telephony/bindings/{quote(line['id'], safe='')}?api-version=v1"
        version = call(binding, bearer)[0]["ETag"]
        call(binding, {**bearer, "If-Match": version}, "DELETE")
        log(f"disconnected {line.get('phone_number') or 'the phone line'}. "
            "What's left to do at the provider: docs/telephony.md#disconnect-a-line")
    call(f"{agent}?api-version=v1&force=true", bearer, "DELETE")


def listed(url: str, bearer: Mapping[str, str], only: str = "") -> list[dict[str, Any]]:
    return fetch(f"{url}?api-version=v1&limit=100{only}", bearer)["data"]


def sign_in(service: str, values: Mapping[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(f'{service}/.default', values.get('AZURE_TENANT_ID', ''))}"}


if __name__ == "__main__":
    main()
