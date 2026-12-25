# Privacy

A call center handles names, addresses, orders, health details and voices. This page says what the accelerator keeps,
where, for how long and who can see it. The sample customers are made up, so you can try everything without real data.

By default no audio and no transcript is kept. What stays is a record of each call: when it was, who called, what they
asked for, what was decided, and who agreed.

## What is kept

| What | Where | How long | Who can see it |
|---|---|---|---|
| Customers and their records | Table Storage, or [your own system](customization.md#connect-your-own-system) | Until you delete them | Associates, for every caller who needs a person. The assistant and the caller, after verification |
| Each call: time, account, how the caller was verified, the assistant's one-sentence summary, response times | Table Storage | `RETENTION_DAYS`, 30 by default | Supervisors. Associates see it on tickets |
| The audit trail of the call: every lookup, decision, change and person. It includes the first 200 characters of questions about policy, and up to 400 characters each of what the assistant read back and what the caller answered | Table Storage | Same as the call | Supervisors. Associates see it on tickets |
| Requests for a person, with the notes of associates, and the number that a caller leaves for a callback | Table Storage | Same as the call | Associates and supervisors |
| Transcripts | Nowhere by default. With `TRANSCRIPT_RETENTION_DAYS`, in Table Storage, for calls from the browser | That many days | Supervisors |
| Audio | Nowhere | | |
| Changes to the supervisor's settings, with names | Table Storage | `RETENTION_DAYS` | Supervisors |
| How often a wrong code was entered for an account | Table Storage | One day | Nobody, on the pages |
| Log messages of the API: call IDs, errors and technical details. No names, no conversations, no codes | Log Analytics and Application Insights | 30 days in the first, 90 days in the second | People with access to the workspace or to Application Insights |
| Traces and numbers from the API and from Foundry | Application Insights | 90 days | People with access to Application Insights or the workspace |

The API deletes what is past its date once an hour, for as long as it runs. If you shorten a period, that also applies
to what is already there. Codes are stored only as salted hashes, and the call reference that the assistant uses only as
a hash.

Callers sometimes say a code or a card number out loud. The voice agent hears it, and may repeat it in a summary or in
the details of a request. So before the API saves or shows any of that, it replaces numbers with six digits or more with
dots, unless they are in the caller's records, like the number of an order. That works for the usual ways to say or
write a number, also in words or with a pause in the middle. It's a filter, not a guarantee. Two things stay as they
are: what associates type, and a phone number that a caller leaves for a callback.

Everyone with data access to the storage account in Azure can read all of it, whatever their role in the app.

### Traces

Foundry writes a trace for every call. **For phone calls, it contains the caller's number and the number they dialed.**
Microsoft says that transcripts and audio aren't part of traces by default, but also that messages and tool arguments
can be in spans that Foundry writes itself. On the phone, one of these arguments is the code that the caller typed. The
model doesn't get it, but Microsoft doesn't say whether a trace does. So make a test call, look at its trace, and decide
who may see that.
Microsoft describes how to [keep such content in a separate, protected
table](https://learn.microsoft.com/azure/foundry/observability/how-to/traces-sensitive-content), a feature that is in
preview.

The API's traces contain the addresses of its own pages, with the IDs of calls and tickets, how long each request took,
and the name and version of the browser. Application Insights looks up the country and city for an IP address, and [then
drops the address](https://learn.microsoft.com/azure/azure-monitor/app/ip-collection). Requests to storage aren't
traced, because their addresses contain account numbers.

Application Insights keeps its tables for 90 days, even though the workspace is set to 30. You can shorten that for each
table. This is the one with the voice agent's steps:

```bash
az monitor log-analytics workspace table update --resource-group <group> --workspace-name <workspace> \
  --name AppDependencies --retention-time 30 --total-retention-time 30
```

Do the same for `AppGenAIContent`, which gets the messages and tool arguments if there are any, and for `AppRequests`,
`AppTraces`, `AppEvents` and `AppExceptions`.

### What Microsoft keeps

The voice agent's definition says `store: false`, so Foundry doesn't keep conversations. Microsoft doesn't use them to
train models. To detect abuse, the service may review samples; [Data, privacy, and security for Foundry
models](https://learn.microsoft.com/azure/foundry/responsible-ai/openai/data-privacy) explains how that works and who
can ask to be excluded.

Twilio or your phone company keeps its own records of phone calls. Their settings apply, not the ones here.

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

## What callers are told

Before a call starts, the web page says that the assistant is virtual, that an associate can join, that a supervisor can
read along, and either "The call isn't recorded." or "We keep a written transcript." The greeting says "virtual
assistant" again.

**On the phone, callers only hear the greeting.** If you have to tell them more, for example that a transcript is kept
or where to find the privacy notice, put it into `greeting` in the scenario's `pack.json`, or let your phone system say
it before it connects the call.

## Transcripts and recordings

To keep a transcript of browser calls, for example to improve the assistant:

```bash
azd env set TRANSCRIPT_RETENTION_DAYS 14
azd up
```

The caller page then says so by itself. The assistant doesn't: when somebody asks what you keep, it answers with CAL-1.2
from `knowledge/calls.md` in the scenario, so mention the transcript there too.

Transcripts can't be kept longer than the calls. Supervisors read them in a call's details. Digits that a caller types
on the keypad never appear in them. Everything that a caller says to the assistant does, but long numbers are dots there
too. Once an associate is on the line, only what the two of them type is written down, with the associate's name.

Phone calls don't pass through the API, so it has no transcript of them. Foundry can keep the audio and the transcript
of all calls if you set `store: true` in `src/agent/voice-agent.yaml`. It then keeps them for 60 days, and the details
of a browser call show the ID to find it with. Before you do that, change what callers are told. Many countries and
states only allow recordings that everybody on the call knows about, or has agreed to.

## Find or delete a customer's data

There is no page for it. All calls of an account are in the table `voicecalls` of the storage account, under
`call:<date>`. The column `data` of each call has its account number, as `account` in the JSON. The table can't be
filtered by it, so go through all calls.

- **To delete a customer**, delete the account and the records in your system. The calls disappear after
  `RETENTION_DAYS`. If you need it sooner, delete the entries of each call. `purge` in `src/api/core/calls.py` shows
  which ones belong to a call.
- **To answer a request for access**, collect the same entries. The supervisor page shows a call as people can read it.
  For a call that's older than a week, [open it by its ID](operations.md#find-one-call).
- **For traces**, Azure Monitor has [its own ways to find and delete personal
  data](https://learn.microsoft.com/azure/azure-monitor/logs/personal-data-mgmt).

If you expect such requests often, build this into the system that has your customer records.

## Before real callers

- [ ] You know the legal basis for each kind of data in the table above, and your records of processing include it.
- [ ] Callers get your privacy notice, on the web page and on the phone.
- [ ] The retention periods fit your rules, including the ones for traces.
- [ ] Speech is processed where you're allowed to process it.
- [ ] You know who has access to the storage account, Application Insights and the workspace.
- [ ] Your contract with the phone provider covers calls that an AI answers.
- [ ] Someone answers requests from customers about their data, and knows where it is.
