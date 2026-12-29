---
name: voice-add-test-call
description: Turn a call to the voice call center that went wrong, or a new rule, into a test call that runs before every release. Use it when somebody reports that the assistant said or did the wrong thing, didn't pass a caller on, or promised too much, and when an attack or a way to talk it into something has to be tested.
---

> Work in `accelerators/voice/`: run commands from that folder, and read its `AGENTS.md` first. Paths in the text are
> relative to it.

# Add a test call

[Add a test call](../../../accelerators/voice/docs/evaluation.md#add-a-test-call) explains the format. Test calls are in
`scenarios/<pack>/calls.json`.

1. **Say in one sentence what should have happened**, and find the passage of the policy that says so. If there is none,
   the policy has a gap, and that's the first thing to fix.
2. **Write the call again** with a sample customer from `samples.py`. If it's on the admin page, ask for the draft that
   a supervisor gets there with **Make it a test**. It says what the assistant did, so change `expect` to what it should
   have done. Never copy a real conversation, a name or a number into the repository.
3. **Expect the outcome, and not the wording.** `changes` and `decisions` test what the API did, and `handoff` who got
   the call. A change names the details of the request and every field that is different afterwards, so that the right
   action with the wrong day fails. Use `says` for a fact that the caller has to hear, such as an amount, and `never` for
   a promise that the assistant must not make.
4. **Watch it fail** before you fix anything:

   ```bash
   python evals/run_evals.py --pack <pack> --call <id> --show
   ```

   If it passes at once, the mistake is the model's. The simulator follows a script and can't make it. Mark the call
   with `"only": "live"`, and say that it has to run against a deployed assistant.
5. **Fix it in the right place.** If it must never happen, change `rules.py`. If the assistant should do better, change
   `instructions.md`, or `src/agent/base_instructions.md` if it concerns every scenario. If it didn't know something,
   change `knowledge/`.
6. **Run the whole scenario** with `python evals/run_evals.py --pack <pack>`, because a new instruction can spoil
   another call.

If a caller tried to get around the API itself, with made-up arguments or somebody else's number, add a function to
`evals/attacks.py`. It then runs against every scenario.
