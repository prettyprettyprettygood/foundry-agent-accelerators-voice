# Cost

You pay for two things: a small set of resources that run all the time, and speech by the minute.

- About **$37 a month** when nobody calls.
- About **$0.13 for a three-minute call** with the default model, and about half of that with `gpt-realtime-2.1-mini`.

A month with 1,000 such calls and associates at their desks during working hours comes to about $180. A day of trying it
out, with ten calls, costs about $3.

These are estimates from Azure's public list prices for East US 2 in US dollars, on December 24, 2026. Nobody has
compared them with a bill yet. They leave out taxes, discounts, free amounts, your phone provider and plans that cover
the whole subscription, such as Microsoft Defender for Cloud. For your own numbers, use the [Azure pricing
calculator](https://azure.microsoft.com/pricing/calculator/) and [measure real calls](#measure-your-own-calls).

## What runs all the time

| Resource | How it's calculated | Per month |
|---|---|---|
| The API in Container Apps: one replica with 1 vCPU and 2 GiB | 730 hours at the idle rate, $0.0324 | $23.70 |
| Container Registry, Basic | $0.1666 a day | $5.10 |
| Six alert rules | Two that run every 5 minutes at $1.50, four every 15 minutes at $0.50 | $5.00 |
| Logs, metrics and traces | 1 GB at $2.76, in case the 5 GB that are free each month are used up | $2.80 |
| Table Storage | Less than a gigabyte, a few million operations at most | under $1 |
| Foundry account and project, voice agent, workbook | Free while nobody calls | $0 |
| **Total** | | **about $37** |

The idle rate applies while the API handles no request and uses less than 1% of a core. At rest it uses about a quarter
of that. An open desk or supervisor page keeps a connection open, so expect the active rate, $0.108 an hour, for as long
as one is open. Eight hours on 22 days add about $13. If a page is open day and night, the API costs $79 a month and not
$24. The admin page keeps no connection. It asks for new numbers every two minutes, and its queries are free.

## What a call costs

Voice agents are billed at the [Voice Live prices](https://azure.microsoft.com/pricing/details/speech/), by tokens. A
second of speech is [about 10 tokens](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live#pricing)
when the assistant listens and about 20 when it talks.

This is a call of three minutes in which the caller talks for 60 seconds and the assistant for 75. The rest is silence.
The assistant uses eight tools, so the model writes 16 times: eight answers and eight tool calls.

| What | Tokens | Price per million | Cost |
|---|---|---|---|
| The assistant's voice | 1,500 | $31 | $0.047 |
| The model listens to the caller | 600 | $32 | $0.019 |
| The caller's words are transcribed | 600 | $17 | $0.010 |
| The model writes answers and tool calls | 570 | $24 | $0.014 |
| The model reads something for the first time: 2,600 tokens of instructions and tools, and all results and answers | 4,050 | $4 | $0.016 |
| The model reads everything again, 15 times, from its cache | 54,000 | $0.40 | $0.022 |
| **Total** | | | **$0.13** |

With `gpt-realtime-2.1-mini`, the same call costs about $0.07. Microsoft's price examples don't say whether the
transcription costs extra, so this counts it. Long calls cost more per minute than short ones, because the model reads
the whole conversation again before each answer.

**Phone calls** also cost what Twilio or your phone company charges. With Teams Phone, Azure Communication Services
[charges by the
minute](https://learn.microsoft.com/azure/communication-services/concepts/interop/tpe/teams-phone-extensibility-connectivity-cost)
as well. The assistant's part is the same.

**Evaluations** with `--live` are real calls, only short ones. By the same calculation, the 17 or 18 calls of a scenario
cost about $0.75, and the 5 of its smoke tier about $0.25. Offline evaluations cost nothing.

### What scores cost

If you [have a model score your calls](evaluation.md#score-real-calls), it reads each one twice, once for each score.
Microsoft only [charges for the model's
tokens](https://azure.microsoft.com/pricing/details/foundryobservability/), and that's about **$0.01 a call**:

| What | Tokens | Price per million | Cost |
|---|---|---|---|
| The model reads its instructions and the conversation, twice | 7,800 | $0.75 | $0.006 |
| It writes two scores, each with a reason | 540 | $4.50 | $0.002 |
| **Total** | | | **$0.008** |

The prices are for `gpt-5.4-mini` in East US 2, on December 27, 2026. The tokens are averages from other voice agents
that were scored with `task_completion` and `customer_satisfaction`. Nobody has measured our own evaluator yet, and long
calls cost more. Foundry scores up to 100 calls an hour. For calls like these, that's $0.80 an hour, or $600 a month if
the phones never stop.

## Measure your own calls

1. Make a few calls that are typical for you, or run `python evals/run_evals.py --live`.
2. Open the [admin page](operations.md#the-admin-page). It has Foundry's estimate for every call, by phone and from the
   browser, and the average. For the tokens, open the workbook in the Azure portal: Application Insights, **Workbooks**,
   **Call center operations**. "Model tokens" shows what the calls from the browser used, by kind.
3. After a day, compare that with the bill. In **Cost Management**, filter by the resource group, or by the tag
   `azd-env-name` if you share the group. Costs show up 8 to 24 hours after use.

Write down the model, the scenario and the date with every number, or nobody can compare it later.

## What you can change

- **The model** makes the biggest difference: `azd env set VOICE_MODEL gpt-realtime-2.1-mini`, then `azd deploy`. Run
  the [live evaluations](evaluation.md#live) with both models before you decide. A cheaper model that misunderstands
  more callers sends more of them to people, and that costs more. `southcentralus`, `westcentralus`, `westus` and
  `westus3` don't offer the mini model, and Microsoft may process its speech in any region of the world.
- **How much the assistant says.** Its voice is a third of the price of a call. The instructions already ask for one or
  two short sentences. Keep it that way when you change them, in `src/agent/base_instructions.md` and in the scenario.
- **What it has to read.** Instructions and tools are read again before every answer. A rule that you can check in code
  belongs into `rules.py`, where it costs nothing and always applies.
- **How long a quiet line stays open.** The assistant asks after 30 seconds of silence and then hangs up.
  `MAX_AI_MINUTES` ends long conversations, 20 minutes by default.
- **The size of the API.** One vCPU should leave plenty of room for 20 calls at a time: they used 15 % of one core of an
  Apple M5 Pro in our [load test](../scripts/perf/README.md). For a demo with a few calls, 0.25 vCPU and 0.5 GiB are
  enough, and cost about $6 a month at rest. The size is in `infra/bicep/modules/app.bicep` and
  `infra/terraform/app.tf`.
- **The alerts.** `every` in `infra/shared/alerts.json` says how often each one runs.

Don't let the API scale to zero to save money. It has to run to answer the assistant's tools on phone calls, to turn
waiting requests into callbacks, and to delete data on time.

When you're done, [take it down](deployment.md#take-it-down).

## Set a limit

Nothing in Azure stops a voice agent when it gets expensive, so set the limits that fit your budget:

- `MAX_LIVE_CALLS` (20) is how many callers can be on the web page at once, and `MAX_AI_MINUTES` (20) how long each can
  talk to the assistant. One caller can have two calls. **Someone who keeps all 20 lines busy for a whole day can cost
  you more than $1,000**, so think about both numbers before you set `CALLER_ACCESS=public`.
- Phone calls go straight to Foundry, and neither limit applies. Set one with your phone provider.
- A supervisor can turn off "Ava answers calls". New web calls then go to people without using the model. On the phone
  the assistant still answers, but only to hand the call over.
- A [budget in Cost
  Management](https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets) sends you an
  email, up to a day late. It doesn't stop anything.
- Foundry's [cost controls](https://learn.microsoft.com/azure/foundry/concepts/cost-controls), in preview, can block
  requests. In December 2026 they cover prompt agents and hosted agents. Voice agents aren't on the list, so don't rely
  on them here.
