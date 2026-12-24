# Retail scenario

`retail.json` holds synthetic orders, policy passages keyed by citation ID, and an allowlist of
handoff reasons. Change fixture values here; update the evaluation cases if behavior changes.
The runnable UI, sim parser and evals use `NS-` order IDs and the three included fixtures.

When adapting this pack, keep the model's tools read-only. Enforce lookup authorization and
return policy in the system of record; never treat a spoken order number as identity proof.
If you introduce a write, define its caller authorization, idempotency key, and review rule before
exposing it to the agent. Keep queues free of free-form model output and personal information.
