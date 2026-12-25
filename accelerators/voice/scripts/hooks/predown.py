"""Before azd down. azd reads the assistant's definition even to delete it, and a fresh clone doesn't have one yet."""

import voice_agent
from _common import env, log

if __name__ == "__main__":
    values = env()
    voice_agent.write(values, allow_missing=True)
    app = values.get("ENTRA_CLIENT_ID")
    if app and not values.get("EXISTING_ENTRA_CLIENT_ID"):
        log(f"azd down keeps the app registration {app}, which lives in Microsoft Entra ID and not in Azure. "
            f"To delete it as well: az ad app delete --id {app}")
