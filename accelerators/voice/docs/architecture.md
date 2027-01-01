# Architecture

A voice agent in Microsoft Foundry talks to the caller. The API in this repository decides what may happen, does it, and
connects people to the call. The agent reaches the API only through nine tools, so what the API checks holds whatever
the model says.

This page shows what runs where, how calls move through it, what is stored, and what happens when something fails. The
[call walkthrough](call-walkthrough.md) follows a single call through the code, and [design
decisions](design-decisions.md) gives the reasons.

## The parts

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/architecture-dark.svg">
  <img alt="Callers use a browser and connect to the call relay in the API, which connects to the voice agent in the Foundry project. The agent calls the API's MCP tools. Associates and supervisors use the desk. Relay, desk and tools all go through the engine, which decides every change and writes to Table Storage. Entra ID signs people in, and Azure Monitor gets metrics and traces. Phone calls from Twilio go through the call relay too, or a phone line connects straight to the voice agent." src="diagrams/architecture-light.svg" width="100%">
</picture>

| Part | Runs in | Code | What it does |
|---|---|---|---|
| Voice agent | A Foundry project | `src/agent/`, and `instructions.md` in the scenario | Listens, speaks, stops when it's interrupted, and calls tools. Foundry runs the realtime model, so there is no model deployment to manage. |
| Tools | The API | `mcp.py`, `tools.py` | The agent's only way in, over the Model Context Protocol (MCP). Accepts the identity of your Foundry project and nobody else. |
| Engine | The API | `engine.py`, with `identity.py`, `actions.py`, `consent.py` and `handoff.py` | Checks who is calling, decides about every change, and makes it. |
| Scenario | The API | `scenarios/<name>/` | The company's policy as text and as code, its limits, and the kinds of changes. |
| Call relay | The API | `relay.py`, `conversation.py` | Carries a call to the agent and back, and lets an associate join it. |
| Phone calls, if you [give Twilio an address](telephony.md#twilio-through-the-api) | The API | `twilio.py`, `phone_line.py`, `phone_address.py`, `announcer.py` | Answers Twilio, and brings the calls to the relay as if they came from the web page. |
| Desk | The API | `desk.py`, `switchboard.py`, and the pages in `static/` | The queue, what associates and supervisors may do, and the live view. |
| Phones, if you [connect them](associate-phones.md) | The API, in a second process | `phones.py`, `sip.py`, `rates.py` | Rings the phone of an associate or a contact center, and carries the sound between it and the caller. |
| Call forwarding, if you [turn it on](forwarding.md) | The API | `forwarding.py`, `dialer.py`, `phone_numbers.py`, `twiml.py` | Calls associates on their own phones through Twilio, one after the other, and connects the one who presses 1 with the caller. |
| Customers page | The API | `customers.py`, `models.py` | Lets an admin [look after the customers and their records](operations.md#the-customers-page). |
| Admin page | The API | `report.py`, with `traces.py` and `samples.py` | [Counts all calls](#how-calls-get-onto-the-admin-page): how many were resolved, how callers felt, how long things took, and what they cost. |
| Assistant page | The API | `profile.py` | Shows [what the assistant can do right now](operations.md#the-assistant-page). |
| Data | Azure Table Storage | `store.py`, `records.py`, `calls.py` | Customers, records, calls, requests and the audit trail. |
| Sign-in | Microsoft Entra ID, with Container Apps in front of the API | `auth.py`, `routes.py`, and `team.py` for the [test users](security.md#test-users) | Says who a person is. The API looks at their role for every request. |
| Monitoring | Log Analytics and Application Insights | `telemetry.py`, `infra/shared/` | Metrics, traces, a workbook and six alerts. |
| Scores, if you [turn them on](evaluation.md#score-real-calls) | The Foundry project | `scripts/hooks/score_calls.py` | Every hour, a second model reads the new calls. It says how the callers felt and whether they got what they called for. |

The API is one Python process in one container. Only calls to SIP phones have a process of their own, because the code
for SIP is native: if it fails, those calls end, and all others go on. File names without a folder are in
[`src/api/core/`](../src/api/core), except `routes.py`, which is next to it. No connection to Azure needs a key or a
password. [Security](security.md#how-each-connection-signs-in) lists how each one signs in instead.

## A call in the browser

The page opens a WebSocket to the API, and the API opens one to the voice agent. The sound goes through the API in both
directions. That's a detour, and there are four reasons for it:

- **The code stays away from the model.** The caller types it on a keypad on the page, which sends it to the API. The
  agent only gets to know whether it was right.
- **The API knows what was said.** It accepts a yes only if the agent said the sentence word for word, the caller heard
  all of it, and then agreed before anything else was said. The model can't claim a yes that nobody gave.
- **An associate can join**, at the desk, [on their own phone](forwarding.md) or [on a SIP phone](associate-phones.md).
  The API closes the connection to the agent and connects the two people. The caller stays in the same call.
- **Browsers need no access to Foundry.** The API signs in to it with its own identity.

Sound is 24 kHz PCM, and the API doesn't save it. The agent's voice arrives faster than it plays, so the page gets about
three seconds in advance and reports how much it has played. That's how the API knows what the caller has really heard,
also on a slow connection. When the caller interrupts, the page stops playing at once and the API tells the agent how
far it got. Otherwise the model would think that it had said the rest.

The page also gets the captions, the sentence that the caller has to agree to, and news about the line, such as "Kim
Akers joined the call". Callers can type instead of talking, at any point. The page then says which line was the last
one on the screen when they began to type, so a typed "yes" can't count for a question that came after that.

A phone that changes from Wi-Fi to mobile data loses its connection, but not the call. The page connects again, and each
side sends what the other one hasn't got yet. So whatever the caller typed arrives once, and the agent's voice goes on
where it stopped. If the caller may have said something that nobody heard, and is quiet now, the agent says "Sorry, I
lost you for a moment." and asks its question again. The API waits 30 seconds for the page, and then the call is over.
[What a page does to come back](customization.md#when-the-connection-breaks).

## A call on the phone

A phone call can come through the API or go straight to Foundry. For a number at Twilio, [you
choose](telephony.md#choose-a-line).

### Through the API

When somebody calls, Twilio asks the API what to do, and then opens a WebSocket to it for the sound. For the relay,
that's a call like one from the web page, with everything that the section above says about it: the API knows what was
said, and an associate can join. This is what's different:

- **The sound** comes in telephone quality, at 8 kHz, and the API converts it in both directions. That's why a phone
  call needs [more of the processor](../scripts/perf/README.md) than one from the web page.
- **What the caller has heard** is what Twilio reports. The API sends a mark after each piece of sound, and Twilio sends
  it back once it has played it. When the caller interrupts, the API tells Twilio to throw the rest away.
- **The code** comes as key presses, separate from the sound. The API takes them itself, and the agent doesn't hear
  them.
- **What callers read on the web page** has to be spoken: the notice at the start, "Please stay on the line", or that a
  code was wrong. Azure Speech does that, with a sentence that the API gives it.
- **A yes in another language** is what the agent reports. The API can only check English, and there's no button on the
  phone. So it takes the agent's word for it, unless it heard a no.
- **A lost connection** isn't the end. Twilio asks the API what comes next, and the API has it connect again. If the API
  has been restarted in the meantime, it doesn't know the call any more. It says so, and a new call begins.

### Through Foundry

Twilio or Teams Phone connects the caller to the voice agent, and the API isn't part of that connection. It hears about
the call when the agent uses `begin_call`, before any other tool. From then on, all calls use the same tools, the same
rules and the same records. The differences come from the fact that the API can't hear such a call:

- The agent reports that the caller said yes, and the API has to believe it. So a scenario can say which changes always
  need an associate on the phone.
- The caller types the code on the phone's keypad. Foundry keeps it from the model and fills it in when it calls the
  tool.
- An associate can't join the call. The agent can transfer it if you [say where
  to](telephony.md#transfer-callers-to-a-person). It reports a transfer that failed, but nobody reports one that worked.
  So whoever picks up also takes the request at the desk. Without a transfer, the caller is called back.
- Foundry doesn't tell the API when a phone call ends. The API closes it two minutes after the agent said that it was
  done, unless the call goes on, or after 30 minutes without a tool call.

[Phone calls](telephony.md#what-is-different-on-the-phone) has the full comparison.

## From the assistant to an associate

A call goes to a person when the caller asks for one, when policy leaves the decision to people and the caller wants to
be connected, or when the assistant is switched off, breaks, or runs out of time. A supervisor can also take over at any
moment, if the call goes through the API. Each call has at most one open request, called a ticket:

```mermaid
stateDiagram-v2
    [*] --> Waiting: the caller is on the line
    [*] --> Callback: nobody can join this call
    Waiting --> Callback: the caller hangs up or<br>wants to be called back,<br>nobody is free, or<br>a transfer is over
    Waiting --> Resolved: the same, but there's<br>no number to call
    Waiting --> Active: an associate takes it
    Callback --> Active: an associate takes it
    Active --> Waiting: put back, or the<br>associate's page is gone
    Active --> Resolved: finished
    Resolved --> [*]
```

The number to call is the one that a caller on the phone has left with the assistant, or else the one they're calling
from, if the call came through the API and shows it. For everybody else it's the one on a verified caller's account.
If an associate puts a request back after the caller has hung up, it becomes a callback even without a
number, because somebody has already started on it and a colleague has to finish it.

The desk shows who is calling and whether they were verified, the reason, the change that is ready to approve with the
policy passages behind it, their records, and [what else they called about](privacy.md#earlier-calls). Records, policy
and decisions come from the API's own data. The model wrote the short summary and filled in the details of each request,
and the desk says so.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/desk-dark.png">
  <img alt="The associate desk while Kim talks to Morgan. On the left is the queue. In the middle are Morgan's name and account, a tag that says how the caller was verified, the reason for the call, the assistant's summary, a note about the customer, and the conversation so far. On the right is a return that waits for Kim's approval, because the refund of $640 is above the limit of $300. It names the two policy passages behind that. Below it are Morgan's orders, and a call from two days ago that Ava resolved." src="media/desk-light.png" width="100%">
</picture>

While a caller waits on the line, the assistant keeps talking to them and can still help. Once an associate takes the
call, the assistant is out of it and doesn't come back, even if the associate has to leave.

With [call forwarding](forwarding.md), the associates' phones ring in the meantime, one after the other. Such a phone is
a second call at Twilio, and its sound comes to the API over a connection of its own. The API says what the call is
about, waits for the 1, and passes the sound on between the two calls.

## What is stored

Everything is in one table, `voicecalls`, as JSON documents:

| What | Partition | Kept |
|---|---|---|
| Calls: when, who, a phone caller's number, what was decided, timings, and how a supervisor scored them | `call:<date>` | For `RETENTION_DAYS`, 30 by default |
| Which calls were whose, so that the next one can [take them up](privacy.md#earlier-calls) | `earlier:<scenario>:<account>` | As long as the calls |
| When a customer was deleted or put back, so that nobody hears about calls from before | `forgotten:<scenario>` | For `RETENTION_DAYS` |
| The key that the agent uses for a call, only as a hash | `reference:<scenario>` | Until the call is over and nothing is left to do for it |
| What was proposed, how the caller agreed, and the reference number | `proposal:<call>` | As long as the call |
| The audit trail | `audit:<call>` | As long as the call |
| What was said, in calls that go through the API | `transcript:<call>` | Not here, unless you set `TRANSCRIPT_RETENTION_DAYS` |
| Open requests for a person | `ticket:<scenario>` | Until they are resolved. Then the call keeps a short version. |
| Customers, and their codes as hashes | `account:<scenario>` | Until you delete them |
| A customer's records, with a list of the changes already made | `record:<scenario>:<account>` | Until you delete them |
| Wrong codes for each account | `attempts:<scenario>` | One day |
| Limits and switches that supervisors set | `settings` | Until they change |
| The password in the [address for Twilio](telephony.md#twilio-through-the-api), only as a hash, and when it was last called | `phone:<scenario>` | Until an admin replaces or removes the address |
| [The phones that we call](forwarding.md): name, number, queues, and how the last call went | `phone:<scenario>` | Until an admin removes them |
| Who changed limits and switches, customers, the address for Twilio, or the phones that we call | `audit:settings:<scenario>`, `audit:customers:<scenario>`, `audit:phone:<scenario>` | For `RETENTION_DAYS` |
| Who ran the test calls, and how they went | `audit:tests:<scenario>` | For `RETENTION_DAYS` |

A change and the note that it was made are written together or not at all, and only if nobody else has changed the
customer's records in the meantime. That's why a second "yes", a retry after a timeout, or two calls at once can't
cancel an order twice.

Customers and records are where [your own system](customization.md#connect-your-own-system) goes. The rest stays here.
The API sends timings and the names of tools to Application Insights, but nothing that was said. Foundry writes traces
of its own there, and those do contain what was said. [Privacy](privacy.md#traces) covers both.

## How calls get onto the admin page

Foundry writes a trace for each conversation with a voice agent, from the browser and from the phone. The API keeps no
statistics of its own. When a supervisor opens the page, it asks Application Insights for one row per trace, puts its
own call records next to them, and counts. It remembers the result for a minute, so ten open pages don't mean ten times
as many queries.

A trace and a record are the same call if one of these is true:

1. Both have the same conversation ID. The API only knows it for calls that go through it.
2. The assistant's tools were given this call's reference. The API has only a hash of it, so the query makes hashes too.
3. The API made the record while the assistant was using `begin_call`. This is for phone calls that Foundry answers,
   when [the words are protected](privacy.md#traces) and the API can't see what the tools were given. If two calls begin
   at the same moment, it can't tell which trace is whose. Both are on the page, but without costs, errors and scores,
   and a note says so.

A call can also have only one of the two. If Foundry answers the phone and somebody hangs up during the greeting,
there's a trace and no record. If the assistant is switched off and a call goes straight to an associate, there's a
record and no trace.

If the agent uses `begin_call` again and doesn't pass the reference that it has, the API can't tell whose call that is,
so a call that Foundry answered gets a second record. In our tests, it sometimes did that after the goodbye, until it
got [a tool for that moment](design-decisions.md#when-both-have-said-goodbye). The admin page still shows one call,
because the trace has both references. The supervisor's page doesn't read traces, so it lists the second record too, as
a call without a result.

A trace isn't always complete. The entry for the whole conversation has the cost and the tokens, but it sometimes comes
without them and now and then doesn't come at all. The query then adds up the answers. Where the API counted more turns
or interruptions than the trace has, the page shows the API's number. Answers that never came or broke off are only in
the API's record. Which version of the agent took the call is only in the trace, because the voice session doesn't say.

The queries are in `traces.py`. All the counting is Python code in `report.py`, so its tests run without Azure.

## From the scenario to the running app

The active scenario ends up in two places, and `azd deploy` updates both:

1. A [script](../scripts/hooks/voice_agent.py) combines the scenario's instructions, greeting and voice with
   `src/agent/`, which is the same for all scenarios. azd creates the voice agent in Foundry from the result.
2. The container image gets the API and the folder of the active scenario, without the others.

When the API starts, it checks the scenario and stops with a list of what's wrong. In `DEMO_MODE` it also loads the
sample customers.

With [several scenarios](customization.md#run-another-scenario-or-several), each is a call center of its own: it has its
own engine, voice agent, pages and tools, at `/<scenario>` and `/mcp/<scenario>`. They're all in the same process and
share the sign-in, the table and the limit on calls at the same time. azd creates the agent of the first one, and
[`postdeploy.py`](../scripts/hooks/postdeploy.py) makes the others like it, with their own instructions, voice and
greeting.

On your machine, a [simulator](../src/api/core/links/simulator.py) takes the place of the voice agent. It sends the same
kinds of events as Foundry and calls the same tools, so only the model and the speech are missing.

## When something fails

| What fails | What the caller notices | What happens |
|---|---|---|
| The voice agent, in a call that goes through the API | "We lost our assistant. Please stay on the line while we get an associate." The page shows it and reads it out, because the assistant's voice is gone. On the phone, Azure Speech says it. | The call stays open and goes to the queue. If the agent is still connected but silent, the API asks it once more before that, so it takes about ten seconds. If the agent comes without its tools, the API first opens up to two more connections. |
| A tool | A short wait | The agent tries once more, then gets a person. A change can't happen twice. |
| The safety filter stops something, in a call that goes through the API | The assistant says that it didn't get that, and asks for other words | The API removes [what was stopped](security.md#content-safety) from the conversation. The second time, the assistant gets a person. |
| Table Storage | New calls don't start, and the assistant can't look anything up or change anything. Callers who need a person stay on the line. | Whatever was interrupted gets finished once storage is back, by the next try or a few minutes later by the API itself, and nothing counts twice. The API logs errors. More than five in half an hour set off an alert. `/readyz` shows whether storage answers. |
| The API, during an update | Web calls end. Phone calls that go through the API start over, after "We had a problem on our side, and have to start again." Where Foundry answers the phone, a tool can fail for a moment. | Calls are closed properly. Callers who were waiting for a person get a callback, if there's a number to call. |
| The associate's page | "Kim Akers had to leave the call. Another associate will be with you soon." | After 15 seconds without the page, the call goes back to the queue. |
| Nobody picks up for 10 minutes | Once a minute, that they should stay on the line. Then "Nobody is free right now. We'll call you back at the number on your account." Without a number, it ends with "Please try again later." | The request becomes a callback, or is closed if there's no number to call. If that happens to more than two callers in half an hour, there's an alert. |
| The connection to the web page | "The connection was lost. We're trying to get you back." The page shows it after two seconds, and reads it out. | The page connects again and [the call goes on](#a-call-in-the-browser). After 30 seconds without the page, the call is over. Without a yes, nothing has changed. Callers who were waiting for a person get a callback, if there's a number to call. |

[Operations](operations.md#alerts) says what to do about each alert.

## Why there is one replica

Who is on the line, what was said, and which desks are open is in the memory of the process. That keeps the design
small, and one replica has room for [about 50 web calls or 25 phone calls at a time](../scripts/perf/README.md). The
price is that an update ends the web calls of that moment, and phone calls that go through the API start over. Calls
that Foundry answers carry on, because their state is in storage.

[More than one replica](production-readiness.md#more-than-one-replica) explains what has to change if you need a second
one.
