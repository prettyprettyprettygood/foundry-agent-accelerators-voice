"""Choose what creates the Azure resources: Bicep (the default) or Terraform. Both create the same ones.

    python scripts/select_iac.py              show which one is active
    python scripts/select_iac.py terraform    switch

A switch changes the infra block in azure.yaml. Switch before the first `azd provision` of an environment, because each
of the two only knows what it created itself. See docs/deployment.md.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from azd_env import values

PROJECT = Path(__file__).resolve().parents[1] / "azure.yaml"
FLAVORS = ("bicep", "terraform")
INFRA = re.compile(r"^  provider: \S+\n  path: infra/(\S+)$", re.MULTILINE)


def active() -> str:
    found = INFRA.findall(PROJECT.read_text(encoding="utf-8"))
    if len(found) != 1 or found[0] not in FLAVORS:
        sys.exit(f"{PROJECT.name} should name infra/bicep or infra/terraform once, right after its provider.")
    return found[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("flavor", nargs="?", choices=FLAVORS)
    chosen, before = parser.parse_args().flavor, active()
    if chosen in (None, before):
        print(f"azd uses {before}.")
        return 0
    text = PROJECT.read_text(encoding="utf-8")
    PROJECT.write_bytes(INFRA.sub(f"  provider: {chosen}\n  path: infra/{chosen}", text).encode())
    print(f"azd now uses {chosen}.")
    known = values()
    if known.get("AZURE_RESOURCE_GROUP"):
        name = known.get("AZURE_ENV_NAME", "you have")
        print(f"Careful: {before} created the environment {name}, and {chosen} knows nothing about it.\n"
              "Switch back to change or delete it, or start another one: azd env new <name>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
