---
name: voice-connect-your-own-system
description: Replace the sample customers and records of the voice call center with the company's own system, such as an order system, a CRM, a claims system or a database. Use it when somebody asks how to integrate, connect or go live with real customer data.
---

> Work in `accelerators/voice/`: run commands from that folder, and read its `AGENTS.md` first. Paths in the text are
> relative to it.

# Connect your own system

Customers and records come from one class, `Records` in `src/api/core/records.py`. You write another one with the same
methods. [Connect your own system](../../../accelerators/voice/docs/customization.md#connect-your-own-system) says what
each has to guarantee.

1. **Find out how the system works**, and ask for what you can't look up:
   - How does it check who somebody is? The assistant needs a number, and a code that the caller types.
   - Can it change a record only if nobody else changed it in the meantime, with a version, an ETag or a transaction?
   - Can it recognize a change that arrives twice, with an idempotency key? If not, where can you store the key?
   - How does the API sign in? Best with its managed identity. If the system takes only a secret, ask how to go on. It
     would be the only one here, and needs a safe place such as Azure Key Vault.
   - Is there a test system with made-up customers? Never develop against real ones.
2. **Write the class** in a new file next to `records.py`, and pass it to `Engine` in `create_app`, in `src/api/app.py`.
   The rest of `src/` stays as it is.
3. **Take the most care with `apply`.** It reads, calls `change(record, records)`, saves the result, and does all that
   once for each `key`. If `change` raises an exception, nothing may be saved.
4. **Run the contract.** Point the `records` fixture in `tests/test_records.py` at your class, and run that file with
   pytest. Don't change what the tests expect. They make sure that nothing is changed twice, that customers see only
   what is theirs, and that nobody can find out who is a customer.
5. **Match the scenario.** The fields in `pack.json`, and what `rules.py` reads, have to be what your system delivers.
   Then run `python scripts/select_scenario.py --check` and all tests.
6. **Before it's deployed**, `DEMO_MODE` has to be `false`, and the API's identity needs access to the system.

Point out what the person you work for has to decide: how callers [prove who they
are](../../../accelerators/voice/docs/production-readiness.md#what-to-replace-and-what-to-keep), and everything else on
the [go-live checklist](../../../accelerators/voice/docs/production-readiness.md#go-live-checklist).
