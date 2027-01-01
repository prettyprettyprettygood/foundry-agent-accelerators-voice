# Privacy

A call center handles names, addresses, orders, health details and voices. This page says what the accelerator keeps,
where, for how long and who can see it. The sample customers are made up, so you can try everything without real data.

The app keeps no audio, and by default no transcript. What stays is a record of each call: when it was, who called, what
they asked for, what was decided, and who agreed.

**What was said stays too, in the traces that Foundry writes to your Application Insights**, for 90 days. That's how the
[admin page](operations.md#the-admin-page) gets its numbers. [Traces](#traces) says what's in them and how to limit it.

## What is kept

| What | Where | How long | Who can see it |
|---|---|---|---|
| Customers and their records | Table Storage, or [your own system](customization.md#connect-your-own-system) | Until you delete them | Admins, on the [customers page](operations.md#the-customers-page). Associates, for every caller who needs a person. The assistant and the caller, after verification |
| Each call: time, account, how the caller was verified, the assistant's one-sentence summary, response times. If the call came [by phone through the API](telephony.md#choose-a-line), also the caller's number, and [what your phone system sent along](telephony.md#calls-from-another-phone-system) | Table Storage | `RETENTION_DAYS`, 30 by default | Supervisors. Associates see it on tickets. What it was about also comes up when [the customer calls again](#earlier-calls) |
| Which calls were whose: an account number, and the IDs of the calls | Table Storage | Same as the calls | Nobody, as a list. The call center finds a customer's [earlier calls](#earlier-calls) with it |
| The audit trail of the call: every lookup, decision, change and person. It includes the first 200 characters of questions about policy, and up to 400 characters each of what the assistant read back and what the caller answered | Table Storage | Same as the call | Supervisors. Associates see it on tickets |
| What a supervisor answered when they [checked the scores](evaluation.md#score-real-calls) of a call, with their note | Table Storage | Same as the call | Supervisors. Admins see the answers, but not the note |
| Requests for a person, with the notes of associates, and the number that a caller leaves for a callback | Table Storage | Same as the call | Associates and supervisors |
| Transcripts that the app keeps | Nowhere by default. With `TRANSCRIPT_RETENTION_DAYS`, in Table Storage, for calls that go through the API | That many days | Supervisors |
| Audio | Nowhere | | |
| Changes to the supervisor's settings, with names | Table Storage | `RETENTION_DAYS` | Supervisors |
| The [address for Twilio](telephony.md#twilio-through-the-api): who created or removed it, when, and a hash of its password | Table Storage | The current one until it's replaced or removed, the changes for `RETENTION_DAYS` | Supervisors and admins see who created the current one |
| The [phones of your associates](forwarding.md) that we call: name, number, queues, and how the last call went | Table Storage | Until an admin removes them. Who changed what, without the number, for `RETENTION_DAYS` | Admins. Supervisors see everything except the numbers. Associates see the name while a phone rings |
| Changes that admins make to customers: who, when, which customer and which fields, but not what was in them | Table Storage | `RETENTION_DAYS` | Admins |
| Runs of the [test calls](evaluation.md#live): who started them, how they went, and the names of the test calls that went wrong | Table Storage | `RETENTION_DAYS` | Supervisors and admins |
| How often a wrong code was entered for an account | Table Storage | One day | Nobody, on the pages |
| Log messages of the API: call IDs, errors and technical details. No names, no conversations, no codes | Log Analytics and Application Insights | 30 days in the first, 90 days in the second | People with access to the workspace or to Application Insights |
| Foundry's trace of each call: **what was said**, what the tools were asked and answered, how long each step took, errors and cost | Application Insights | 90 days | People with access to Application Insights or the workspace. Supervisors and admins see the times, errors and costs on the admin page, but not the words |
| Traces and numbers from the API | Application Insights | 90 days | The same people |
| With `SCORE_CALLS`: how content the caller was and whether the task was completed, each with the model's reason, which can quote the caller | Application Insights. Foundry also keeps the results, with the text that the model read | 90 days. In Foundry, until you delete the evaluation | Supervisors and admins, on the admin page. People with access to Application Insights, the workspace or the Foundry project |

The API deletes what is past its date once an hour, for as long as it runs. If you shorten a period, that also applies
to what is already there. Codes are stored only as salted hashes, and the call reference that the assistant uses only as
a hash.

Callers sometimes say a code or a card number out loud. The voice agent hears it, and may repeat it in a summary or in
the details of a request. So before the API saves or shows any of that, it replaces numbers with six digits or more with
dots, unless they are in the caller's records, like the number of an order. That works for the usual ways to say or
write a number, also in words or with a pause in the middle. It's a filter, not a guarantee. Two things stay as they
are: what associates type, and a phone number that a caller leaves for a callback.

Everyone with data access to the storage account in Azure can read all of it, whatever their role in the app.

### Earlier calls

When customers call again, they don't have to start from the beginning. The call center has no profile of them for that.
It looks at the calls that it keeps anyway, and only adds a list of which ones were whose.

| Who | When | What they learn |
|---|---|---|
| The assistant | Once the caller has proved who they are | The last three calls: when they were, the assistant's one-sentence summary, what the customer asked for, what became of it, and whether an associate still has to call back |
| An associate, at the desk | Once the customer is verified | The last five calls, also with the note that a colleague left |

- **Nobody is recognized by their phone number.** Numbers can be faked, so they prove nothing.
- **An earlier call proves nothing either.** The assistant looks everything up again, and the rules decide again. A yes
  from the last call doesn't count.
- **The assistant never gets the notes that associates write** for each other.
- **Several people can share an account.** So the assistant is told to mention an earlier call only if the caller asks
  about the same thing. That's an instruction to a model, and no guarantee.
- **A call that was about two customers is told to neither.** That happens when an associate finds out during the call
  that the caller is somebody else.
- **What is deleted is forgotten.** Calls leave the list after `RETENTION_DAYS`, and the whole list goes when you delete
  the customer. Only the number and the time stay for as long as the calls do, so that whoever gets the number next
  never hears about them. But what the assistant learned about an earlier call is also in Foundry's [trace](#traces) of
  the new one. A summary can stay there for up to 90 days longer than the call that it's about.

In a demo, everybody who calls as Casey shares Casey's calls. **Put the sample data back** on the [customers
page](operations.md#the-customers-page) clears them.

If you don't want any of this:

```bash
azd env set REMEMBER_CALLERS false
azd up
```

From then on, nobody is told about earlier calls, and new ones aren't listed by customer. A supervisor can still look
them up on the [admin page](operations.md#the-admin-page).

### Traces

Foundry writes a trace for every call. It contains the words of the caller and the assistant, and what the tools were
asked and answered, such as a customer's name and orders. There's no audio in it. **If Foundry answers the phone, it
also has the caller's number and the number they dialed.** Through the API, Foundry gets neither.

The agent's setting `store: false` doesn't prevent that, and we found no other setting that does. Microsoft's
documentation says in [one place](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-observability)
that transcripts aren't captured by default, and in
[another](https://learn.microsoft.com/azure/foundry/observability/how-to/traces-sensitive-content) that traces can
contain what was said. So we looked. On December 27, 2026, all 13 conversations of a voice agent that doesn't store them
were in its traces, with the words of both sides.

The filter for long numbers only works for what the API saves. A code or a card number that somebody says out loud is in
the trace. A code that a caller types never gets to Foundry, unless Foundry answers the phone. Then the code is one of
the tool arguments. In the trace of our test call with a real phone, there was only a placeholder in its place.
Microsoft doesn't describe that, so make a call of your own and look at its trace.

You can do four things about it:

- **Let few people in.** Whoever has a role such as Reader on the resource group can read all of it.
- **Keep it for a shorter time.** The command is below. For older calls, the admin page then has no costs, errors or
  scores.
- **Protect the words.** Microsoft can keep them only in [a table of their
  own](https://learn.microsoft.com/azure/foundry/observability/how-to/traces-sensitive-content), `AppGenAIContent`, that
  takes a special role to read. That's in preview, and is meant to become the default. If you protect the table, the
  admin page still works, but it has no reasons for scores, and for phone calls that Foundry answers it goes by [the
  moment when they began](architecture.md#how-calls-get-onto-the-admin-page) to find the trace. If you give the app's
  identity the role, nothing changes on the page. If you score calls, the project's identity needs the role.
- **Write no traces.** Before the first `azd up`, delete `appiConn` from `infra/bicep/modules/foundry.bicep`, or
  `appinsights_connection` from `infra/terraform/main.tf`. The admin page then has only what the app itself knows: no
  costs, no errors and no scores.

The API's traces contain the addresses of its own pages, with the IDs of calls and tickets, how long each request took,
and the name and version of the browser. Application Insights looks up the country and city for an IP address, and [then
drops the address](https://learn.microsoft.com/azure/azure-monitor/app/ip-collection). Requests to storage aren't
traced, because their addresses contain account numbers.

Application Insights keeps its tables for 90 days, even though the workspace is set to 30. You can shorten that for each
table. This is the one with the voice agent's steps and, for now, the words:

```bash
az monitor log-analytics workspace table update --resource-group <group> --workspace-name <workspace> \
  --name AppDependencies --retention-time 30 --total-retention-time 30
```

Do the same for `AppGenAIContent`, which has the words too, and for `AppRequests`, `AppTraces`, `AppEvents` and
`AppExceptions`.

### What Microsoft keeps

The voice agent's definition says `store: false`, so Foundry keeps no conversations outside your Application Insights.
Microsoft doesn't use them to train models. To detect abuse, the service may review samples; [Data, privacy, and
security for Foundry models](https://learn.microsoft.com/azure/foundry/responsible-ai/openai/data-privacy) explains how
that works and who can ask to be excluded.

If you [score calls](evaluation.md#score-real-calls), Foundry keeps each result with the text that the model read.
Microsoft names no period after which they're deleted. They go when you delete the evaluation **Real calls** in the
Foundry portal, and the next `azd up` creates a new one.

Twilio or your phone company keeps its own records of phone calls. Their settings apply, not the ones here. The same is
true for the [phone service of your associates](associate-phones.md), if you connect one. It carries the conversation,
so it could record it. It sees when a call was, how long it took, and why the caller needed a person, but not who
called. With [call forwarding](forwarding.md), Twilio is that service. It also has the numbers of your associates, in
its list of calls.

## Where speech is processed

What the API stores stays in the region that you deployed to. Speech can be processed elsewhere, because that depends on
the model and the voice.

With the default model, `gpt-realtime-2.1`, Microsoft may process a call in any region of the world where the model
runs. If that isn't acceptable, use one of these before the first deployment:

| To keep speech in | Region | Model |
|---|---|---|
| The EU | `swedencentral` | `gpt-realtime-2.1-datazone` |
| The United States | `centralus`, `eastus`, `eastus2`, `northcentralus`, `southcentralus`, `westcentralus`, `westus` or `westus3` | `gpt-realtime-2.1-datazone` |
| One region in India | `southindia` | `gpt-realtime-2.1-regional` |

```bash
azd env set VOICE_MODEL gpt-realtime-2.1-datazone
azd up
```

Model, voice and speech recognition then all stay there, with the voices that the scenarios use. This was checked
against Microsoft's [list of regions](https://learn.microsoft.com/azure/ai-services/speech-service/regions) on December
24, 2026. Check it again before you rely on it, and also when you change the voice: HD voices work in every region, but
in some of them they are produced somewhere else.

With `SCORE_CALLS`, a second model reads the words of the calls, and `VOICE_MODEL` says nothing about that one. By
default it may also run in any region of the world. This keeps it in Microsoft's data zone for your region, which is the
United States, the EU or Asia Pacific:

```bash
azd env set SCORING_MODEL_SKU DataZoneStandard
azd up
```

[The options](options.md#scores-for-real-calls) say which regions don't have that, and how to keep the model in yours.

## What callers are told

Before a call starts, the web page says that the assistant is an AI, that an associate can join, that a supervisor can
read along, that what is said is kept in writing, and that the assistant sees what a caller called about before, once
they've proved who they are. With `SCORE_CALLS`, it adds that an AI model can read the call later. On your machine a
script answers and nothing is kept, so there it says "The call isn't recorded." The greeting says "AI assistant" again.

**On the phone, callers hear much less.** If the call goes through the API, it starts with "This call may be monitored,
and what's said may be kept." You can change that sentence with `phoneNotice` in the scenario's
[`pack.json`](../scenarios/README.md#packjson). If Foundry answers, callers only hear the greeting. So put what you have
to tell them into `greeting`, or let your phone system say it before it connects the call.

Nobody tells callers on the web page that an associate may be on a mobile phone, and that a phone service then carries
the conversation. If you use [call forwarding](forwarding.md) and they have to know that, put it into `greeting` too.

When somebody asks the assistant what you keep, it answers with CAL-1.2 from `knowledge/calls.md` in the scenario. It
says 30 days for the record of the call, which you can see when the customer calls again, and 90 days for the words.
Change it when you change one of these, when you turn on `SCORE_CALLS`, or when you turn off `REMEMBER_CALLERS`.

## Transcripts and recordings

A trace is made for looking into a single call in Azure. If supervisors should read what was said next to what was
decided, have the app keep a transcript of the calls that go through it, from the web page and by phone:

```bash
azd env set TRANSCRIPT_RETENTION_DAYS 14
azd up
```

Transcripts can't be kept longer than the calls. Supervisors read them in a call's details. Digits that a caller types
on the keypad never appear in them. Everything that a caller says to the assistant does, but long numbers are dots there
too. Once an associate is on the line, only what the two of them type is written down, with the associate's name.

The API has no transcript of phone calls that Foundry answers. Foundry can keep the audio and the transcript of all
calls if you set `store: true` in `src/agent/voice-agent.yaml`. It then keeps them for 60 days, and the details of a
call that goes through the API show the ID to find it with. Before you do that, change what callers are told. Many
countries and states only allow recordings that everybody on the call knows about, or has agreed to.

## Find or delete a customer's data

The [admin page](operations.md#the-admin-page) finds the calls of an account from the last 30 days: search for the
account number. No page deletes them, or shows older ones.

All calls of an account are in the table `voicecalls` of the storage account, under `call:<date>`. Their IDs are the
rows of `earlier:<scenario>:<account>`, with the account number as `AW10427`. Calls from a time when `REMEMBER_CALLERS`
was off are missing there. To find those too, go through all calls. The column `data` of each one has the account
number, as `account` in the JSON, but the table can't be filtered by it.

- **To delete a customer**, first write down the IDs of their calls if you want to delete those as well, because the
  list goes with the customer. Then delete them on the [customers page](operations.md#the-customers-page) or in your own
  system. Their records go with them. If they still wait for a callback, finish that ticket at the desk. The calls
  disappear after `RETENTION_DAYS`. If you need it sooner, delete the entries of each call. `purge` in
  `src/api/core/calls.py` shows which ones belong to a call.
- **To answer a request for access**, collect the same entries. The supervisor page shows a call as people can read it.
  For a call that's older than a week, [open it by its ID](operations.md#find-one-call).
- **For traces**, which contain what the customer said, Azure Monitor has [its own ways to find and delete personal
  data](https://learn.microsoft.com/azure/azure-monitor/logs/personal-data-mgmt). The admin page shows the trace ID of
  each call.

If you expect such requests often, build this into the system that has your customer records.

## Before real callers

- [ ] You know the legal basis for each kind of data in the table above, and your records of processing include it.
- [ ] Callers get your privacy notice, on the web page and on the phone, in all the languages that the assistant speaks.
- [ ] The retention periods fit your rules, including the ones for traces, which contain what was said.
- [ ] Speech is processed where you're allowed to process it, and so are the words if a model scores your calls.
- [ ] You know who has access to the storage account, Application Insights and the workspace.
- [ ] Your contract with the phone provider covers calls that an AI answers.
- [ ] If the app [calls your associates](forwarding.md), they've agreed to that, above all on their private phones.
- [ ] Someone answers requests from customers about their data, and knows where it is.
