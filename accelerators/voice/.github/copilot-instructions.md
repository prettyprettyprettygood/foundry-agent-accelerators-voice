# Copilot instructions

This folder is a call center on Microsoft Foundry: a voice agent, an API with its tools and rules, and a desk for the
people who take over. Read [AGENTS.md](../AGENTS.md) before you change something. It says where things are, what has to
stay true, and what to run after which change.

- A change for one business belongs in `scenarios/<pack>/` ([what's in a folder](../scenarios/README.md)), and never in
  `src/`.
- The assistant proposes, and the API decides. What must never happen is a rule in code with a test, and not only an
  instruction.
- Change `infra/bicep` and `infra/terraform` together, and describe every new setting in `docs/options.md`.
- Sign in with managed identities and Entra ID. Never add a key or a secret.
- Before you finish, run `ruff check .`, `python -m pytest -q` and `python evals/run_evals.py`. None of them needs
  Azure.
- Don't deploy, take anything down or run live evaluations unless you were asked to.

`.claude/skills/` has instructions for longer tasks: a new scenario, a new action, your own customer data, and a test
call.
