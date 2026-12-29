# Contributing

Fixes, new scenarios and clearer docs are welcome.

## Setup

You need Python 3.11 or later. Run everything from `accelerators/voice`.

```bash
python3 -m venv .venv                    # on Windows: python -m venv .venv
source .venv/bin/activate                # on Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m playwright install chromium firefox webkit    # the browsers for the tests of the pages
```

Or use the [dev container](../../../.devcontainer/voice/devcontainer.json). It has all of this, and also azd, the Azure
CLI, Bicep, Terraform and Docker.

`python src/api/app.py` starts the call center at <http://localhost:8000>. A script plays the assistant, so you don't
need Azure. Restart it to see a change.

[AGENTS.md](../AGENTS.md) says which file does what, and which rules every change has to respect. It was written for
coding agents, but it's just as useful for people. [Architecture](architecture.md) explains how the parts work together.

## Before you open a pull request

```bash
ruff check .
python -m pytest -q
python evals/run_evals.py
python scripts/select_scenario.py --check
```

This takes about eight minutes. The tests of the storage need
[Azurite](https://learn.microsoft.com/azure/storage/common/storage-use-azurite), Microsoft's emulator, and are skipped
without it. To run them too, start this in another terminal:

```bash
docker run --rm -p 127.0.0.1:10002:10002 mcr.microsoft.com/azure-storage/azurite
```

If you changed the infrastructure, check both versions of it:

```bash
az bicep build --file infra/bicep/main.bicep --stdout > /dev/null
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform init -backend=false
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform test
```

If you changed the pages, look at them in light and in dark, and in a narrow window. The pictures in the docs come from
the real pages, so record them again: `pip install pillow`, then `python scripts/record_media.py`. The diagrams come
from `python docs/diagrams/draw.py`.

CI runs the same checks, and skips no tests.

## Rules

- Test what you fix. If the assistant or a rule did something wrong, that's a [test
  call](evaluation.md#add-a-test-call). For everything else it's a test in `tests/`.
- Change Bicep and Terraform together, and describe new settings in [options.md](options.md).
- Use made-up customers. Never commit secrets, real conversations, `.azure/` or Terraform state.
- If you change how something works, change the page that explains it, too.

Coding agents are welcome, and the same rules apply to them.

## Code of conduct

This project follows the [Microsoft Open Source Code of Conduct](../../../CODE_OF_CONDUCT.md).
