"""Before azd down. azd reads the assistant's definition even to delete it, and a fresh clone doesn't have one yet."""

from __future__ import annotations

import select_iac
import voice_agent
from _common import env, log


def main() -> None:
    values = env()
    voice_agent.write(values, allow_missing=True)
    app = values.get("ENTRA_CLIENT_ID")
    if app and not values.get("EXISTING_ENTRA_CLIENT_ID") and select_iac.active() == "bicep":
        log(f"azd down keeps the app registration {app}, because it lives in Microsoft Entra ID and not in Azure.\n"
            "       The next deployment of this environment uses it again. If there won't be one, delete it: "
            f"az ad app delete --id {app}")


if __name__ == "__main__":
    main()
