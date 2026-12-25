# How many live calls fit into one replica

Every browser call runs through the API: the caller's microphone sends 50 pieces of audio a second to the voice agent,
and the assistant's voice comes back the same way. `live_calls.py` measures what that costs.

```bash
python scripts/perf/live_calls.py                          # 5, 10, 20 and 40 calls for 20 seconds each
python scripts/perf/live_calls.py --calls 20 --seconds 60
```

It needs no Azure account and nothing leaves your machine. The real API, with the official SDK and TLS, runs in a process
of its own between callers whose microphone is always on and a stand-in voice agent that never stops talking.

## Result

We ran the API's container image on an Apple M5 Pro twice: with one processor core, and limited to a quarter of a core,
which stands in for a much slower processor. "Delay" is how late the assistant's voice arrives because it goes through
the API.

| Live calls | The API may use | It used | Delay, typical | Delay, 99 in 100 | Longest delay |
| ---: | --- | ---: | ---: | ---: | ---: |
| 5 | one core | 5 % of a core | 0.8 ms | 5 ms | 22 ms |
| 20 | one core | 14 % | 0.8 ms | 3 ms | 40 ms |
| 40 | one core | 26 % | 0.7 ms | 4 ms | 25 ms |
| 100 | one core | 44 % | 0.5 ms | 8 ms | 30 ms |
| 5 | a quarter | 5 % | 0.6 ms | 2 ms | 3 ms |
| 20 | a quarter | 14 % | 0.7 ms | 7 ms | 91 ms |
| 40 | a quarter | 24 %, so all of it | 0.6 ms | **72 ms** | 101 ms |

Memory isn't the limit: the API needed about 90 MB without calls and 200 MB with 200.

## What follows from it

- **The container gets 1 vCPU and 2 GiB, and `MAX_LIVE_CALLS` is 20.** Even if a cloud vCPU is four times slower than a
  core of this machine, 20 calls use a bit more than half of it. That leaves room for tool calls and the associate desk.
  We haven't measured a cloud vCPU, so check the CPU metric in your region before you rely on it.
- **To take more calls**, raise `MAX_LIVE_CALLS` and watch the container app's CPU while they run. Stay below about
  60 %. After that, give the container more CPU (`infra/bicep/modules/app.bicep` or `infra/terraform/app.tf`).
- **Phone calls don't count.** Their audio goes straight to Foundry. The API only answers their tool calls.
- Foundry has its own limit on connections per resource, shared by all calls. Check it before you raise ours:
  [Production readiness](../../docs/production-readiness.md).

This measures our part only. How fast the assistant answers depends on the model and the region: the supervisor page
shows it for real calls, as "Time to answer".
