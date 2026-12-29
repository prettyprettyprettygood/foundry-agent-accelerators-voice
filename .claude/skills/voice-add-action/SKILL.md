---
name: voice-add-action
description: Let the assistant of the voice call center change something else in a scenario that exists, such as moving an appointment or pausing a subscription. Use it when callers should get something done on the call that takes an associate today, or when an action needs another detail from the caller.
---

> Work in `accelerators/voice/`: run commands from that folder, and read its `AGENTS.md` first. Paths in the text are
> relative to it.

# Add an action

[Add an action](../../../accelerators/voice/docs/customization.md#add-an-action) shows every part on a real one. All of
it happens in `scenarios/<pack>/` and in `tests/test_packs.py`.

1. **Settle the policy.** When may the assistant do it, when does an associate decide, and when is the answer no? Ask if
   you don't know. Write it into `knowledge/` as a numbered passage. If a mistake can't be corrected later, set `"mode":
   "assist"`, and an associate approves it every time.
2. **Describe it** in `pack.json`: `label`, `description`, `kinds`, `done`, and `params` for what the assistant has to
   ask. An amount or a number of days that supervisors should be able to change belongs in `limits`. Actions change only
   records, so something about the customer, such as a phone number, needs a record of its own kind. A detail that's a
   long number needs a `pattern` and `explain`, or it's hidden like a card number that somebody says out loud.
3. **Decide** in `rules.py`, in `evaluate`, `read_back` and `apply`. `read_back` says every detail that the assistant
   asked for, so that the caller can correct it. If one is only information for associates, give it `"note": true`.
   A rule that looks for a name in free text has to allow for other spellings, such as "DataWorkbench" in one word.
   After the change, `evaluate` must no longer allow it, or the caller could have it twice. If the record looks
   different afterwards, `summarize` has to say so.
4. **Test it.** In `tests/test_packs.py`, add a row to `RULES` for each decision, on both sides of every limit. The
   other tables are for a new limit, for what the caller has to hear before agreeing, and for a number that's in the
   policy as well. Add a [test call](../../../accelerators/voice/docs/evaluation.md#add-a-test-call) for each way it can
   end.
5. **Mention it** in `instructions.md`, with one line on when it's the right thing to do, and in the scenario's
   `README.md`, under "Who decides" and "What to say". In `demo.json`, add the words for it to `intents`, and what to
   say to `try`.

```bash
python scripts/select_scenario.py --check
python -m pytest -q tests/test_packs.py tests/test_dialogue.py tests/test_agent_definition.py
python evals/run_evals.py --pack <pack> --show
```

If a rule needs something that the record doesn't have, add it to `models.py` and `samples.py`, and tell the person you
work for: their own system has to deliver it, too. Records that are already in the table don't have it, so read it with
`record.get(…)`.
