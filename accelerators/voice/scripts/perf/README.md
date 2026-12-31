# How many live calls fit into one replica

Every call from the web page runs through the API, and so does every phone call that [Twilio brings to the
API](../../docs/telephony.md#twilio-through-the-api). The caller's side sends 50 pieces of sound a second to the voice
agent, and the assistant's voice comes back the same way. `live_calls.py` measures what that costs.

```bash
python scripts/perf/live_calls.py                          # 5, 10, 20 and 40 calls for 20 seconds each
python scripts/perf/live_calls.py --phone                  # the same with phone calls
python scripts/perf/live_calls.py --calls 20 --seconds 60
```

It needs no Azure account and nothing leaves your machine. The real API, with the official SDK and TLS, runs in a
process of its own between callers whose microphone is always on and a stand-in voice agent that never stops talking.
The callers say what they've heard so far, as the page and Twilio do.

## Result

We ran it in Azure Container Apps, in the API's own image and with the 1 vCPU and 2 GiB that a deployment gets. Each
number is the worse one of two runs. "Delay" is how late the assistant's voice arrives because it goes through the API:
typically, for 99 of 100 pieces, and at worst.

| Live calls | Web calls use | Delay | Phone calls use | Delay |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 9 % of the vCPU | 1.2 / 2.9 / 5 ms | 17 % | 1.7 / 6.7 / 14 ms |
| 10 | 17 % | 1.2 / 3.4 / 7 ms | 29 % | 1.8 / 8.0 / 16 ms |
| 20 | 33 % | 1.2 / 3.8 / 10 ms | 47 % | 1.6 / 8.4 / 37 ms |
| 40 | 51 % | 1.2 / 4.3 / 13 ms | 73 % | 2.1 / 17.4 / 42 ms |
| 60 | 62 % | 1.3 / 5.4 / 23 ms | 86 % | 2.2 / 13.1 / 58 ms |
| 80 | 81 % | 1.4 / 6.9 / 58 ms | not measured | |

A phone call costs more because the telephone network has a sound format of its own, and the API converts both
directions. Real calls need less than this: people and the assistant pause, and only one of them talks at a time.

## What follows from it

- **The container gets 1 vCPU and 2 GiB, and `MAX_LIVE_CALLS` is 20.** Even if all of them are phone calls, half of the
  vCPU is left for tool calls, the pages and associates who talk on a phone.
- **To take more calls**, raise `MAX_LIVE_CALLS` and watch the container app's CPU while they run. Stay below about
  60 %. In this test, that's 25 to 30 phone calls or 50 to 60 web calls.
- **More CPU for the container hardly helps.** The API is one Python process, which uses one core at a time. Beyond that
  you need [a second replica](../../docs/production-readiness.md#more-than-one-replica).
- **Phone calls that Foundry answers itself don't count.** Their sound goes straight to Foundry, and the API only
  answers their tool calls.
- Foundry has its own limit on connections per resource, shared by all calls. Check it before you raise ours:
  [Production readiness](../../docs/production-readiness.md#quotas-and-distance).

This measures our part only. How fast the assistant answers depends on the model and the region: the supervisor page
shows it for real calls, as "Reply time".
