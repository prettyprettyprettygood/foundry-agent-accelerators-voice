# Cost

You pay for two things: a small set of resources that run all the time, and speech by the minute.

- About **$37 a month** when nobody calls.
- About **$0.07 for each minute of a call** with the default model, and less than half of that with
  `gpt-realtime-2.1-mini`.

A month with 1,000 calls of three minutes and associates at their desks during working hours comes to about $260. A day
of trying it out, with ten such calls, costs about $4.

The first number is an estimate. The second one comes from [test calls](#what-a-call-costs) in Azure and matches the
bill. Both use the public list prices for East US 2 in US dollars, from December 2026. They leave out taxes, discounts,
free amounts, your phone provider and plans that cover the whole subscription, such as Microsoft Defender for Cloud. For
your own numbers, use the [Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/) and [measure real
calls](#measure-your-own-calls).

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

[Private networking](security.md#private-networking) adds about $33: $18.25 for a load balancer, $7.30 for two public IP
addresses, $7.30 for the private endpoint and $0.50 for its DNS zone.

Azure [charges the idle rate](https://learn.microsoft.com/azure/container-apps/billing#consumption-plan) while the API
handles no request, uses less than 1% of a core and receives less than 1,000 bytes a second. At rest, it uses about 0.4%
and receives about 250 bytes. The short breaks between calls count too: on an evening with 1,400 test calls, Azure still
charged the idle rate for 43% of the time.

An open desk or supervisor page keeps a connection open, so expect the active rate, $0.108 an hour, for as long as one
is open. Eight hours on 22 days add about $13. If a page is open day and night, the API costs $79 a month and not $24.
The admin page keeps no connection. It asks for new numbers every two minutes, and its queries are free.

## What a call costs

Voice agents are billed at the [Voice Live prices](https://azure.microsoft.com/pricing/details/speech/), by tokens. A
second of speech is [about 10 tokens](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live#pricing)
when the assistant listens and about 20 when it talks.

This is the average of the 17 test calls of the retail scenario, spoken by synthetic voices on December 27, 2026. Such a
call took 63 seconds. The assistant talked for 40 of them, and the model wrote ten times: answers and tool calls.

| What | Tokens | Price per million | Cost |
|---|---|---|---|
| The assistant's voice | 800 | $31 | $0.025 |
| The model listens to the caller | 320 | $32 | $0.010 |
| The model writes answers and tool calls | 430 | $24 | $0.010 |
| The model reads something for the first time: instructions, tools, results and answers | 3,900 | $4 | $0.016 |
| The model reads everything again before each answer, from its cache | 28,500 | $0.40 | $0.011 |
| **Total** | | | **$0.072** |

That's $0.069 a minute. With `gpt-realtime-2.1-mini`, the same call would cost about $0.03. Longer calls may cost more
per minute, because the model has more to read again before each answer. We haven't measured any.

These tokens come from the traces. We added up all 1,400 test calls of that day and compared them with their part of the
bill: at list prices, it was 2% higher. The bill has no line for writing down what callers say, and neither does
Microsoft's [example for this
setup](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live#example-pricing-scenarios).

Foundry's own estimate for these calls, which the [admin page](operations.md#the-admin-page) shows, is 5% lower: $0.069.
It counts what the model writes at $16 per million tokens. For this model, the [price
list](https://azure.microsoft.com/pricing/details/speech/) and the bill have a line of their own, at $24.

**Phone calls** also cost what Twilio or your phone company charges. For a call to a local number in the US, that's
[$0.0129 a minute at Twilio](https://www.twilio.com/en-us/voice/pricing/us): $0.0085 for the call and $0.0044 for the
media stream, whether the call goes to the API or to Foundry. With Teams Phone, Azure Communication Services [charges by
the
minute](https://learn.microsoft.com/azure/communication-services/concepts/interop/tpe/teams-phone-extensibility-connectivity-cost)
as well. The assistant's part is the same as on the web page. The few sentences that the API says itself, such as the
notice at the start, come from Azure Speech. It keeps them after the first time, so they cost next to nothing.

**[Calling an associate](forwarding.md)** on their own phone is a second call at Twilio. To a number in the US, it costs
$0.0184 a minute: $0.0140 for the call and $0.0044 for its media stream. Twilio [rounds each call up to full
minutes](https://help.twilio.com/articles/223179868), and [charges nothing](https://help.twilio.com/articles/223132547)
for one that's busy or that nobody answers. A mailbox that answers costs a minute. While the two people talk, the
assistant costs nothing, because its session is over.

**Evaluations** with `--live` are real calls. The 17 of the retail scenario cost about $1.10, and the 5 of its smoke
tier about $0.30. If several scenarios run in your deployment, each one's calls are made. Offline evaluations cost
nothing.

### What scores cost

If you [have a model score your calls](evaluation.md#score-real-calls), it reads each one twice, once for each score.
Microsoft only [charges for the model's
tokens](https://azure.microsoft.com/pricing/details/foundryobservability/), and that's about **half a cent a call**:

| What | Tokens | Price per million | Cost |
|---|---|---|---|
| The model reads its instructions and the conversation, twice | 5,070 | $0.75 | $0.0038 |
| It writes two scores, each with a reason | 250 | $4.50 | $0.0011 |
| **Total** | | | **$0.0049** |

The prices are for `gpt-5.4-mini` in East US 2, on December 27, 2026. The tokens are the average of 17 test calls of
about a minute, and longer calls cost more. A call that Foundry skips, because the caller typed for example, costs
nothing. Foundry scores up to 100 calls an hour for each voice agent. For calls like these, that's $0.50 an hour, or
$360 a month if the phones never stop.

## Measure your own calls

1. Make a few calls that are typical for you, or run `python evals/run_evals.py --live`.
2. Open the [admin page](operations.md#the-admin-page). It has Foundry's estimate for every call, by phone and from the
   browser, and the average. For the tokens, open the workbook in the Azure portal: Application Insights, **Workbooks**,
   **Call center operations**. "Model tokens" shows what the calls through the API used, by kind.
3. After a day, compare that with the bill. In **Cost Management**, filter by the resource group, or by the tag
   `azd-env-name` if you share the group. Grouped by meter, the lines for calls start with `Voice Live API`. Costs show
   up 8 to 24 hours after use.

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
- **How long a quiet line stays open.** In calls through the API, the assistant asks after 30 seconds of silence and
  hangs up after 30 more. `MAX_AI_MINUTES` ends long conversations, 20 minutes by default. Neither works when [Foundry
  answers the phone](telephony.md#what-is-different-on-the-phone).
- **The size of the API.** One vCPU has room for about 50 web calls or 25 phone calls at a time, says our [load
  test](../scripts/perf/README.md). For a demo with a few calls, 0.25 vCPU and 0.5 GiB should be enough, and cost about
  $6 a month at rest. The size is in `infra/bicep/modules/app.bicep` and `infra/terraform/app.tf`.
- **The alerts.** `every` in `infra/shared/alerts.json` says how often each one runs.

Don't let the API scale to zero to save money. It has to run to answer the phone and the assistant's tools, to turn
waiting requests into callbacks, and to delete data on time.

When you're done, [take it down](deployment.md#take-it-down).

## Set a limit

Nothing in Azure stops a voice agent when it gets expensive, so set the limits that fit your budget:

- `MAX_LIVE_CALLS` (20) is how many calls the API takes at once, from the web page and by phone, and `MAX_AI_MINUTES`
  (20) how long each caller can talk to the assistant. On the web page, one caller can have two calls. **Someone who
  keeps all 20 lines busy for a whole day can cost you $2,000**, so think about both numbers before you set
  `CALLER_ACCESS=public` or publish a phone number.
- When Foundry answers the phone, neither limit applies. Set one with your phone provider.
- With [call forwarding](forwarding.md), everybody who asks for a person makes phones ring, each one at most twice. On a
  caller page that's open to strangers, that can be anyone, at any hour. A phone that has rung ten times within an hour
  for nothing [pauses](forwarding.md#whose-phone-rings). Turn the phones off when nobody should answer them, and only
  [allow the countries](forwarding.md#set-it-up) at Twilio that you need.
- A supervisor can turn off "Ava answers calls". New calls then go to people without using the model. Where Foundry
  answers the phone, the assistant still does, but only to hand the call over.
- A [budget in Cost
  Management](https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets) sends you an
  email, up to a day late. It doesn't stop anything.
- Foundry's [cost controls](https://learn.microsoft.com/azure/foundry/concepts/cost-controls), in preview, can block
  requests. In December 2026 they cover prompt agents and hosted agents. Voice agents aren't on the list, so don't rely
  on them here.
