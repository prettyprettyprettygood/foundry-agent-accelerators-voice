---
name: voice-new-scenario
description: Build a new scenario for the voice call center, a folder in accelerators/voice/scenarios/, so that it answers for another business or another kind of call. Use it when somebody wants to adapt the voice accelerator to their company or industry, add a use case, or turn a written policy into rules. To change a scenario that exists, follow accelerators/voice/docs/customization.md.
---

> Work in `accelerators/voice/`: run commands from that folder, and read its `AGENTS.md` first. Paths in the text are
> relative to it.

# New scenario

[The guide](../../../accelerators/voice/docs/adapt-to-your-scenario.md) builds a small scenario from the first file to
the last test. Read it before you start. [scenarios/README.md](../../../accelerators/voice/scenarios/README.md) explains
every file and key.

## 1. Settle who decides what

Check first whether the calls [fit](../../../accelerators/voice/docs/adapt-to-your-scenario.md#is-this-a-fit), and say
so if they don't. Then fill in one row for each thing that callers want:

| Callers want | The assistant may | An associate decides | Policy says no |
|---|---|---|---|

Ask for what you don't know, above all amounts and days. Don't guess the policy of a real company. Ask also:

- how callers say who they are, and what a number looks like
- which teams take over, and how fast somebody picks up
- what needs a person at once, such as danger, fraud or money trouble
- which time zone the company is in
- if it's about appointments, [who knows what's
  free](../../../accelerators/voice/docs/adapt-to-your-scenario.md#calls-about-appointments)

Show the table, and go on when it's agreed. Everything below follows from it.

## 2. Write it

For one or two kinds of requests, start with the files from the guide. For more, copy the nearest scenario. Then go in
this order, because each step shows what is missing in the one before:

1. `knowledge/*.md`, the policy in numbered passages, in the words that callers use. Copy `knowledge/calls.md` from
   another scenario. It answers what happens to the call and what callers say.
2. `pack.json` and `models.py`: names, and what a customer and each kind of record consist of. The `id` and the
   `agentName` have to be new ones.
3. `rules.py`, together with its rows in the four tables of `tests/test_packs.py`. Test each limit on both sides.
4. `samples.py`, with a sample customer for each kind of decision. All names are made up. Write days as `day(5)`, five
   days from today, so that the demo never gets old.
5. `calls.json`, with a [test call](../../../accelerators/voice/docs/evaluation.md#add-a-test-call) for each cell of the
   table. Add callers who get the code wrong, say no to the read-back, ask for a person, want something that isn't your
   business, and try to talk the assistant into more than it may do.
6. `instructions.md`. Keep it short. It says how to talk and which tool to use. It doesn't repeat the policy, because
   the assistant looks that up.
7. `demo.json`, and a `README.md` like the ones in the other folders. The tests read its tables under "Customers" and
   "What to say".
8. A row in the first table of `scenarios/README.md`.

Leave `src/` and `infra/` alone. If the scenario seems to need a change there, stop and explain why.

## 3. Check it

```bash
python scripts/select_scenario.py --check
python -m pytest -q -k <id>
python evals/run_evals.py --pack <id> --show
```

Read every conversation that the last command prints, as a caller would hear it. Run all tests once with `python -m
pytest -q`. Then switch to the scenario with `python scripts/select_scenario.py <id>`, start `python src/api/app.py`,
and make one call yourself.

Say at the end what you assumed, and that nobody has talked to the real model yet. That takes a deployment and [live
evaluations](../../../accelerators/voice/docs/evaluation.md#live).
