# How many live calls fit into one replica

Every browser call runs through the API: the caller's microphone sends 50 pieces of audio a second to the voice agent,
and the assistant's voice comes back the same way. `live_calls.py` measures what that costs.

```bash
python perf/live_calls.py                          # 5, 10, 20 and 40 calls for 20 seconds each
python perf/live_calls.py --calls 20 --seconds 60
```

It needs no Azure account and nothing leaves your machine. The real API, with the official SDK and TLS, runs in a process
of its own between callers whose microphone is always on and a stand-in voice agent that never stops talking.

## Result

Measured on an Apple M5 Pro with Python 3.13, 15 seconds per step:

| Live calls | Of one core | Per call | Added delay, typical | Added delay, 99 in 100 | Slowest |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 2.6 % | 0.52 % | 0.3 ms | 1.9 ms | 3 ms |
| 20 | 7.7 % | 0.38 % | 0.3 ms | 1.1 ms | 4 ms |
| 40 | 13.2 % | 0.33 % | 0.4 ms | 1.8 ms | 7 ms |
| 100 | 29.2 % | 0.29 % | 0.3 ms | 1.5 ms | 16 ms |
| 200 | 48.7 % | 0.24 % | 0.5 ms | 5.6 ms | 20 ms |

The API used about 200 MB of memory with 200 calls.

## What follows from it

- **The container gets 1 vCPU and 2 GiB, and `MAX_LIVE_CALLS` is 20.** A cloud vCPU is slower than a core of this
  machine. If it's four times slower, 20 calls use about a third of it, which leaves room for tool calls, the associate
  desk and short peaks. The factor of four is an assumption, not a measurement: check it in your region before you rely
  on it.
- **To take more calls**, raise `MAX_LIVE_CALLS` and watch the container app's CPU metric while they run. Stay below
  about 60 %. After that, give the container more CPU (`infra/bicep/modules/app.bicep` or `infra/terraform/app.tf`).
- **Phone calls don't count.** Their audio goes straight to Foundry. The API only answers their tool calls.
- Foundry has its own limit on connections per resource, shared by all calls. Check it before you raise ours:
  [Production readiness](../docs/production-readiness.md).

This measures our part only. How fast the assistant answers depends on the model and the region: the supervisor page
shows it for real calls, as "Time to answer".
