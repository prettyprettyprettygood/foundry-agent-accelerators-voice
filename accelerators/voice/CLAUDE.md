# CLAUDE.md

Read [AGENTS.md](AGENTS.md) and follow it. It says where things are, what has to stay true, and what to run after which
change. The skills in `.claude/skills/` cover the longer tasks.

- A change for one business belongs in `scenarios/<pack>/`, and never in `src/`.
- The assistant proposes, and the API decides. What must never happen is a rule in code with a test.
- Before you finish, run `ruff check .`, `python -m pytest -q` and `python evals/run_evals.py`. None of them needs
  Azure.
- Don't deploy, take anything down or run live evaluations unless you were asked to.
