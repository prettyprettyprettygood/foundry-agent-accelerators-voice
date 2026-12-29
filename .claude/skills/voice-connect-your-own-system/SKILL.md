---
name: voice-connect-your-own-system
description: Replace the sample customers and records of the voice call center with the company's own system, such as an order system, a CRM, a claims system or a database. Use it when somebody asks how to integrate, connect or go live with real customer data.
---

> Work in `accelerators/voice/`: run commands from that folder, and read its `AGENTS.md` first. Paths in the text are
> relative to it.

# Connect your own system

Customers and records come from one class, `Records` in `src/api/core/records.py`. You write another one with the same
methods. [Connect your own system](../../../accelerators/voice/docs/customization.md#connect-your-own-system) says what
each has to guarantee, and `tests/own_system.py` is a complete example with a SQL database.

1. **Find out how the system works**, and ask for what you can't look up:
   - How does it check who somebody is? The assistant needs a number, and a code that the caller types.
   - Can it change a record only if nobody else changed it in the meantime, with a version, an ETag or a transaction?
   - Can it recognize a change that arrives twice, with an idempotency key? If not, where can you store the key?
   - How does the API sign in? Best with its managed identity. If the system takes only a secret, ask how to go on. It
     would be the only one here, and needs a safe place such as Azure Key Vault.
   - Is there a test system with made-up customers? Never develop against real ones.
2. **Write the class** in a new file next to `records.py`. The rest of `src/` stays as it is, apart from step 5. It
   returns only what fits into JSON, so convert the database's own types for amounts and dates.
3. **Take the most care with `apply`.** It reads, calls `change(record, records)`, saves the result, and does all that
   once for each `key`. If `change` raises an exception, nothing may be saved. `change` also calls `account`, which
   mustn't wait for a lock that `apply` holds. New records get their number from the system, not from the rules. If the
   system refuses, raise a `Refusal` with what the caller should hear.
4. **Run the contract.** Add a `System` to `SYSTEMS` in `tests/test_records.py`, with customers and records of the test
   system, and run that file with pytest. Leave the tests themselves alone. They make sure that nothing is changed
   twice, that customers see only what is theirs, and that nobody can find out who is a customer.
5. **Use it** in `main`, in `src/api/app.py`, with the line from the guide, and make a call on your machine. Only one
   scenario can run with it, so choose that one with `scripts/select_scenario.py`. The sample customers have to stay for
   demo mode, because tests and live evaluations call with them.
6. **Match the scenario.** The fields in `models.py` and `pack.json`, and what `rules.py` reads, have to be what your
   system delivers. Then run `python scripts/select_scenario.py --check` and all tests.
7. **Before it's deployed**, `DEMO_MODE` has to be `false`, and the API's identity needs access to the system. Add
   packages to `src/api/requirements.txt`, and settings such as an address to `infra/bicep/modules/app.bicep` and
   `infra/terraform/app.tf`.

Point out what the person you work for has to decide: how callers [prove who they
are](../../../accelerators/voice/docs/production-readiness.md#what-to-replace-and-what-to-keep), and everything else on
the [go-live checklist](../../../accelerators/voice/docs/production-readiness.md#go-live-checklist).
