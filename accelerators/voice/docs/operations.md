# Operations

How to see whether calls are going well, what to do when an alert fires, and how to change the call center while people
are calling it. The commands use the names that azd saved:

```bash
app=$(azd env get-value API_CONTAINER_APP_NAME)
group=$(azd env get-value AZURE_RESOURCE_GROUP)
```

The addresses of the pages are for a deployment with one scenario. With [several
scenarios](customization.md#run-another-scenario-or-several), each has its own pages under its name, such as
`/card-services/supervisor`, and its own calls, tickets, limits and customers. Staff find all of them at `/staff`.

## Where to look

| Question | Where |
|---|---|
| Is it up? | `/readyz` on the address of the call center. It says `ready` when the API runs and can read its storage, and lists the scenarios. `/healthz` only says that the process is alive. |
| Who is on the line now, and what happened in a call? | The supervisor page, `/supervisor`. |
| Do calls go well? | The [admin page](#the-admin-page), `/admin`. It has every call of the last 30 days, the resolution rate, how callers felt, times and cost. |
| What can the assistant do right now, and what needs a person? | The [assistant page](#the-assistant-page), `/assistant`. |
| Is something slow or failing? | The workbook **Call center operations**: open Application Insights in the Azure portal, then **Workbooks**. |
| What did the model do, and how long did each step take? | Select a call on the admin page. The agent's traces in the Foundry portal have the same steps, and its **Monitor** tab, in preview, has charts for latency, tokens and connections. |
| What did the API log? | `az containerapp logs show --name $app --resource-group $group --tail 100`. Older lines are in Log Analytics, in the table `ContainerAppConsoleLogs`. |

### The admin page

`/admin` counts the calls of the last 24 hours, 7 days or 30 days, from the phone and from the web page. It needs the
role **Supervisor** or **Admin**. It has the resolution rate, how many calls the assistant resolved alone, how callers
felt, how long they waited for an answer, what the calls cost, and a list with every call. Select one to see it turn by
turn. After a change to the agent, a table compares its last three versions. Next to it is how the last three runs of
the test calls went, and a warning if callers have reached a version that nobody has tested.

The button **Phones** at the top leads to the end of the page. **Phone line** has the [address for
Twilio](telephony.md#twilio-through-the-api), and **Call forwarding** the [phones that ring](forwarding.md) when a
caller needs a person. Only admins can change them, but supervisors can turn a phone on and off.

| On the page | Where it comes from |
|---|---|
| The calls, the time that each step took, errors, cost | [The traces that Foundry writes](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-observability) for every conversation with a voice agent. The API reads them from Application Insights and keeps no copy. |
| Who called, why a person was needed, and what that person did | The API's own call records. |
| Sentiment, and whether the task was completed | A model in Foundry that reads the calls. It's off until you [turn it on](evaluation.md#score-real-calls). A supervisor's own answers count instead. |
| Test calls | `evals/run_evals.py --live` sends [its results](evaluation.md#live) at the end of a run, from your computer or from the pipeline. |

Once a call is over, a supervisor can do two more things with it:

- **Check the scores** asks them whether the assistant did what the caller wanted, and how the caller took it. That's
  how you find out [how far to trust the model](evaluation.md#score-real-calls) on all the other calls.
- **Make it a test** turns what happened into [a test call](evaluation.md#make-a-test-from-a-real-call), so that a
  mistake doesn't come back.

The page explains each number under "What these numbers mean". These are easy to get wrong:

- **Resolution rate**: the calls where the caller got what they needed, from the assistant or from an associate, out of
  all calls that are over. A call that waits for an associate counts once somebody has closed its ticket. A caller who
  hung up early counts as not resolved.
- **Cost**: Foundry's estimate for what the voice agent used. The phone line and the hosting aren't in it. In our test
  it was 5% lower than [the list prices](cost.md#what-a-call-costs).
- **Sentiment**: only calls in which the caller spoke have one. Foundry doesn't score a call that was typed.
- **Calls with errors**: a tool that failed counts if the last try in that call failed too. The table with the steps
  counts every failed try.
- **Interruptions**: the page shows what the API counted if that's more than the traces have. Foundry doesn't write down
  every one.
- **Failed answers**: the assistant said nothing when it was its turn, or it broke off. The API asks again after one to
  five seconds, so callers mostly notice a longer wait. When Foundry answers the phone, the API isn't on the line, so
  nobody counts them there.
- **Versions**: only a change to the agent makes a new one, such as other instructions, another voice or another model.
  A change to the API or to a policy doesn't, although callers may notice it more.
- Each answer is in the traces about half a minute after it's over, so a call's cost can still grow for a moment. Until
  the first one is there, the page only shows what the API knows about the call.
- Now and then Foundry doesn't write the last entry of a trace, the one for the whole conversation. Cost and length are
  then added up from the answers.
- Some calls have a trace but no caller. They ended before the assistant used a tool, or somebody tried the agent in the
  Foundry portal.
- With more than 10,000 calls, it counts the newest 10,000 and says so.

While you look at the page, it counts again every two minutes. The supervisor page is the one for calls that are going
on right now.

In `DEMO_MODE` the switch "Sample calls" adds a month of made-up calls, so that you can see the page before anyone has
called. They say nothing about how good the assistant is.

### The customers page

`/customers` has the customers and what belongs to them, such as orders. It needs the role **Admin**. Here you can:

- find somebody by name, number or phone number,
- add a customer with records. They get a number and a code for the phone. The page shows the code once. After that
  nobody can look it up, only replace it,
- change or delete a customer or a record,
- give somebody a new code. The old one stops working right away, and if the account was locked, it opens again.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/customers-dark.png">
  <img alt="The customers page. On the left are a search field and three sample customers, with buttons to add a customer and to put the sample data back. On the right is Casey Jensen with an account number, a phone number and two addresses. Below are Casey's three orders. Each one shows what Ava would say about it, its details, and buttons to edit or delete it." src="media/customers-light.png" width="100%">
</picture>

The assistant knows about a change the next time it looks something up, also in a call that's going on. Nothing gets
saved that doesn't fit the classes in the scenario's `models.py`, and the page says which field is wrong. If two people
change the same record, the second one is told to look at it again, so nobody overwrites the other.

When you delete a customer who's on the line or waits for a callback, that caller isn't verified anymore. So nobody sees
the data of whoever gets the same number later, or changes something for them by mistake. The ticket stays open, and its
history says what happened.

If you see an error because storage is away, wait a minute and look whether your change is there. If it isn't, repeat
it. A new customer with the tag "No code" was added only in part, and nobody can call as them. Delete them, then add
them again. Without that tag, everything is there except that you haven't seen the code, so give them a new one.

Each change is in the audit trail, with who made it and which fields it was in, but not what was in them. The page shows
the last 20. They're deleted after `RETENTION_DAYS`.

In demo mode, you can change the sample customers but not delete them, and they keep their codes, because everyone who
tries the demo calls as one of them. **Put the sample data back** undoes all changes to them, also the ones from calls,
and [what they called about](privacy.md#earlier-calls) is forgotten. Customers that you added stay.

If you have [connected your own system](customization.md#connect-your-own-system), the customers are there, and this
page only says so.

#### Import customers

A script can do what the page does, with the same checks and the same audit trail. This adds a customer with an order to
the retail scenario, as you:

```bash
url=$(azd env get-value API_URL)
token=$(azd auth token --scope "api://$(azd env get-value ENTRA_CLIENT_ID)/.default" --output json | jq -r .token)
curl "$url/api/customers" -H "authorization: Bearer $token" -H "x-voice-page: 1" -H "content-type: application/json" -d '{
  "customer": {"name": "Jordan Miller", "phone": "+1 425 555 0142", "addresses": {"home": "12 Pine Street, Seattle"}},
  "records": [{"kind": "order", "date": "2026-12-28", "status": "processing", "total": 89.5, "arrives": "2027-01-05",
               "items": [{"name": "Rain jacket", "price": 89.5}], "ship_to": "home", "payment": "Visa ending 4242"}]
}'
```

The answer has the customer's new number and code. To choose them yourself, send `id` in the customer and `code` next to
it. A customer can come with up to 99 records, and a request can have up to 32 KB. With several scenarios, the address
is `$url/<scenario>/api/customers`.

If a request fails or its answer gets lost, look for the customer on the page before you send it again. If you always
send an `id` and a `code`, you don't have to: the same customer can't be added twice, and the answer 409 means that they
are there. If it says "but without a code", they were added only in part. Then delete them, and send the request again.

A job that runs without you needs [an identity of its own](security.md#programs-that-call-the-api) with the role
**Admin**. The other requests are in `src/api/routes.py`, under "customers and their records".

If another system stays in charge of the customers, don't copy them here every night. [Connect
it](customization.md#connect-your-own-system), so that the assistant and the rules always see what's true now.

### The assistant page

`/assistant` shows on one page what the assistant can do, in the order of a call: how callers reach it, how they prove
who they are, what it answers, looks up and changes, and when a person takes over. It needs the role **Supervisor** or
**Admin**. The page is for people who have to know this without reading the scenario's files, such as new colleagues or
somebody from compliance.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/assistant-dark.png">
  <img alt="The assistant page, with four columns in the order of a call. A call comes in: Ava's greeting, and that people can call from the browser, but no phone number is connected. Who's calling: the account number, the code, and what callers get without one. What Ava does: the policy it answers from, the records it looks up, three kinds of changes that it makes on its own, and two limits. A person takes over: three queues with the time in which an associate should be there, and how often each reason came up." src="media/assistant-light.png" width="100%">
</picture>

Everything on it is what the API goes by at that moment. If a supervisor has just lowered a limit or turned something
off, the page shows it. Next to each step are numbers from the last 7 days, such as how many callers were verified and
who made the changes, the assistant or people.

You can't change anything here. Supervisors have [their own page](#switch-the-assistant-off-or-hold-it-back) for the
switches and limits. The rest is in [the scenario's files](customization.md), where a change is reviewed and tested
before callers get it.

### Traces on your machine

The admin page on your machine can show the traces of a call center in Azure. Sign in with `az login`, as somebody who
may read its Application Insights. The role **Log Analytics Reader** is enough.

```bash
export APPLICATIONINSIGHTS_RESOURCE_ID=$(azd env get-value AZURE_APPLICATION_INSIGHTS_RESOURCE_ID)
python src/api/app.py
```

Then open <http://localhost:8000/admin>. The app only reads. It can't see the call records of the deployed API, so it
doesn't know what associates did, and calls that went to one stay "Still open".

It also works with a voice agent that has nothing to do with this accelerator. Put the agent's name into
`VOICE_AGENT_NAME` and use the resource ID of the Application Insights that its project is connected to. You get times,
cost and errors, and scores if its conversations have any. Only our assistant notes how a call ended, so the calls of
another agent all count as "Caller left". If several projects write to the same Application Insights and have agents of
the same name, set `AZURE_AI_PROJECT_ID` to the resource ID of the project you mean.

### Find one call

Every call has an ID such as `261224-7KQ2MD`, which begins with the date. Search for it on the [admin
page](#the-admin-page), which also finds an account, a conversation ID or a trace ID. Select the call to see each turn
and how long it took. **What happened** has each step: who was verified, what was proposed, who agreed, and why
something went to a person. The API writes the same ID into its log when a call fails.

The admin page goes back 30 days at most, and the list on the supervisor page a week or 200 calls. If you keep calls for
longer and have the ID of an older one, open `/api/supervisor/calls/<call ID>` on the address of the call center while
you're signed in as a supervisor. It has the same details, as JSON. With several scenarios, that's
`/<scenario>/api/supervisor/calls/<call ID>`.

To see everything that the model did, select **Open in Azure** in the call. It runs a query for this trace in
Application Insights, so you need the role **Log Analytics Reader** there. You can also run one yourself under **Logs**,
with the **Trace ID** from the page:

```kusto
union dependencies, requests
| where operation_Id == "<trace ID>"
| project timestamp, name, duration, success, resultCode
| order by timestamp asc
```

If [Foundry answers your phone](telephony.md#choose-a-line), the API doesn't know the conversation ID of those calls.
The admin page finds their traces by the reference that the assistant sends with each tool call. Foundry also [keeps a
record of each of
them](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#inspect-call-records-and-conversations).

## Switch the assistant off, or hold it back

A supervisor does this on the supervisor page, under **Controls** and **Limits**. Nothing has to be deployed, and every
change is in the audit trail. With several scenarios, it only counts for the one whose page it is.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/supervisor-dark.png">
  <img alt="The supervisor page. At the top is a call that's going on, with buttons to read along and to take it over. Below are eight tiles with numbers from the last 24 hours, why callers needed a person, and the last calls. On the right are the controls: two switches for answering calls and for making changes, a choice for each kind of change, and two limits." src="media/supervisor-light.png" width="100%">
</picture>

| To | Do this | What happens |
|---|---|---|
| Stop all changes by the assistant | Turn off "Ava makes changes" | From that moment every request waits for an associate, also in calls that are going on |
| Stop one kind of change | Set it to "With approval" | The same, for this kind only |
| Allow only smaller amounts | Lower the limit | Anything above it waits for an associate |
| Stop the assistant from talking to callers | Turn off "Ava answers calls" | New calls go to associates at once. Where Foundry answers the phone, it still does, but the assistant hands the call over at once. Calls that are going on carry on |

Two more switches need a command. This one closes the caller page, and people can still call by phone. The API restarts
for it. That ends the web calls that are going on, and phone calls through the API start over:

```bash
azd env set CALLER_ACCESS off
azd provision
```

And this one cuts the API off from the internet, desk included. That ends every call that goes through it:

```bash
az containerapp ingress disable --name $app --resource-group $group
az containerapp ingress enable --name $app --resource-group $group --type external --target-port 8080   # open again
```

Send your phone number somewhere else at your phone provider first. Otherwise, people who call a number that leads to
the API only hear an error message from Twilio. A number that Foundry answers still gets the assistant, but without its
tools, so it can only say that our systems are down.

## Alerts

The deployment creates six alerts. With `ALERT_EMAIL` set, you get one email when an alert fires and one when it's over.
Without it, they only show in the Azure portal, under **Monitor** and **Alerts**. To check that the email arrives, open
the action group in the portal and select **Test**.

| Alert | Fires when | Severity |
|---|---|---|
| [`api-silent`](#the-api-is-silent) | the API hasn't sent a measurement for 15 minutes | 1 |
| [`assistant-lost`](#callers-lose-the-assistant) | more than 2 calls in 15 minutes went to a person because of a technical problem, or more than 2 failed in Foundry's traces | 1 |
| [`tools-failing`](#tools-fail) | more than 2 tool calls in 30 minutes ended in an error | 2 |
| [`nobody-free`](#nobody-picks-up) | more than 2 callers in 30 minutes waited in vain for a person | 2 |
| [`slow-answers`](#answers-are-slow) | in one hour, more than 2 answers took over 3 seconds, and they were more than one in 20. The same goes for each of the assistant's tools, except `wait_after_goodbye`, which waits on purpose | 3 |
| [`api-errors`](#the-api-logs-errors) | more than 5 errors in the API's log in 30 minutes | 3 |

The numbers suit a small call center. Change them in `infra/shared/alerts.json`, which both Bicep and Terraform use, and
run `azd provision`.

Several of the causes below are a missing role or a changed setting. `azd provision --no-state` puts them all back to
what the templates say.

### The API is silent

The caller page, the desk, and phone calls through the API are probably down. Where Foundry answers the phone, the
assistant still does, but it can't look anything up. After the very first `azd provision` this alert is normal, and it
ends once `azd deploy` has put the API in place.

1. Open `/readyz`. If it says `ready`, callers are fine and only the measurements are missing. Check that the identity
   `id-<name>-api` still has the role **Monitoring Metrics Publisher** on Application Insights.
2. If it doesn't, read the log of the platform and the log of the API:

   ```bash
   az containerapp logs show --name $app --resource-group $group --type system --tail 50
   az containerapp logs show --name $app --resource-group $group --type console --tail 100
   ```

   "The call center can't start." is followed by the setting to correct. An error from storage means that the account is
   gone, can't be reached, or no longer lets the API in: its identity needs **Storage Table Data Contributor**.
3. If it began with a release, [go back](#go-back).
4. If you find nothing, restart it. `az containerapp revision list --name $app --resource-group $group --output table`
   shows the name of the revision:

   ```bash
   az containerapp revision restart --name $app --resource-group $group --revision <revision>
   ```

### Callers lose the assistant

These callers are still on the line and wait for an associate. They hear "We lost our assistant. Please stay on the line
while we get an associate.", and on the web page they can read it too. It's different [where Foundry answers the
phone](#phone-calls-that-fail).

1. Tell the associates that more calls are coming.
2. If it goes on, turn off "Ava answers calls". New calls then go straight to people, and callers don't have to lose the
   assistant first.
3. Find the reason. It's in the summary of the ticket at the desk, and in the log after "lost the voice agent:".

| Reason in the log | What to check |
|---|---|
| `The voice agent refused the session: HTTP 401` or `HTTP 403` | The API's identity needs the role **Foundry Agent Consumer** on the project. After the first deployment it can take a few minutes until that works. |
| `… HTTP 404` | Foundry doesn't know this agent. Run `azd deploy`. If you use `VOICE_AGENT_NAME`, run `azd up` so that the API and the agent get the same name. |
| `… HTTP 429` | Too many new connections in a minute. See [Capacity](#capacity). |
| `The voice agent didn't answer in time.`, `The session never started.` | Foundry is slow or down. Look at Azure Service Health for your region. |
| `The voice agent couldn't load its tools.` | The API has tried up to three sessions, and none had them. Foundry got no token for them, can't reach `/mcp`, or the API turns it away. See [Tools fail](#tools-fail). |
| `The voice agent couldn't answer twice in a row.` | The API asked twice, and no answer came, or an empty one. If Foundry said why, it's in the lines above that begin with "the voice agent reported". If it didn't, Foundry is slow or down: look at Azure Service Health for your region. |
| `The voice agent stopped in the middle of an answer.` | Nothing came for 15 seconds, though the connection was still there. One is no reason to worry. For many, look at Azure Service Health. |
| `The voice agent didn't notice that the caller had stopped talking.` | It took two minutes for one sentence of the caller. Often that's a loud room or a television. |
| `The realtime connection was closed abnormally (code … 1006).`, `The voice agent connection was lost while sending.`, `The session ended without a goodbye.` | The connection to Foundry broke. In our test deployment that happened once in more than 4,000 sessions, and Foundry's trace didn't show it: there, the session went on for minutes. One is no reason to worry. For many, look at the trace of [one of the calls](#find-one-call). |

A ticket that says "The call reached the assistant's time limit." counts here too. If your calls really take that long,
raise `MAX_AI_MINUTES`.

#### Phone calls that fail

When Foundry answers the phone, callers talk to it without the API in between. If the assistant fails them, nobody takes
over, and the API has no log of it. That's why the alert also counts the conversations that Foundry's traces mark as
failed, and the ones that Foundry ended because nothing had come from the caller for minutes (`idle_timeout`). Three
things to know about that:

- Microsoft doesn't describe these marks. We know them from web calls. Our few calls with a real phone didn't fail.
- A conversation is in the traces only when it's over, under the time at which it began. That's why the alert looks two
  hours back for the ones that ended in the last 15 minutes.
- A call that never got as far as the assistant has no trace. Foundry [keeps a record of each phone
  call](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#inspect-call-records-and-conversations)
  and can list the ones with the status `failed`. Look at that list now and then, and set up an alert at your phone
  provider.

### Tools fail

The assistant says "I'm having trouble with that right now.", tries once more, and then gets a person. A change that
failed is safe to try again, because the API never makes the same one twice.

1. See which tools fail and how often: "The assistant's tools" in the workbook.
2. Look for `tool <name> failed` in the API's log. The lines after it show where it broke. In a new deployment it's
   usually storage. Once you have [connected your own system](customization.md#connect-your-own-system), it's usually
   that one.
3. If only changes fail, turn off "Ava makes changes" until it's fixed. Callers can still ask questions, and associates
   see what was requested.

When the assistant has no tools at all, callers go to a person before it has said a word. The log then says `refused a
tool request:` and why:

| Reason in the log | What to check |
|---|---|
| `This identity may not call the tools.` | The API accepts only the project's own identity. If the project was created again, it has a new one: run `azd provision --no-state`. |
| `The token isn't valid here: …` | The token is meant for another app registration. If you use `EXISTING_ENTRA_CLIENT_ID`, check the [settings of that registration](security.md#your-own-app-registration), then run `azd provision`. |
| `The signing keys can't be reached right now.` | The API can't reach `login.microsoftonline.com`. |

If the log says `the voice agent has none of our tools: tool_credential_unresolved` instead, Foundry got no token for
the tools from Microsoft Entra ID. The usual reason is that the project's identity doesn't have the role `VoiceAgent` in
the app registration. `azd provision --no-state` gives it that role. If you use a [registration of your
own](security.md#your-own-app-registration), you have to do it by hand. It can take some ten minutes until Foundry asks
for a new token. If the role is there, check that the app registration in `ENTRA_CLIENT_ID` still exists and that it has
an enterprise application in your tenant.

If there's neither, the requests don't arrive. Check the ingress of the container app, and any proxy or firewall in
front of it.

### Nobody picks up

These callers waited ten minutes on the line. They were told that somebody will call them back, or to try again
later if there's no number to call.

1. Somebody has to open `/desk` and take calls. "Ring for new calls" makes the page ring. The app can also [call your
   associates](forwarding.md) on their own phones. If it does that already, the list on the admin page says how the last
   call to each of them went.
2. Call back the people in the group "To call back".
3. Look at "Why callers needed a person" on the supervisor page. If it's a technical problem, start with [Callers lose
   the assistant](#callers-lose-the-assistant). If most calls need an approval, the limits may be too low for the work
   that people have to do.

Outside your working hours, callers can still ask for a person, and then they wait. If you have fixed hours, let the
assistant say so: write them into the scenario's instructions. The phones that we call ring at night too, until somebody
turns them off on the admin page.

### Answers are slow

The alert reads two times from Foundry's traces, for web and phone calls alike:

- How long each tool takes. The caller has to wait for it, except for `wait_after_goodbye`, which waits on purpose
  before the assistant hangs up. So that one shows no times in the workbook or on the admin page.
- How long it takes from the moment the assistant notices that the caller has finished to the first sound of the answer.
  "Let me check." is already a sound, so a slow tool doesn't show up in this one. Typed lines don't count. The answers
  to a spoken account number are missing, because Foundry writes no time for an answer that starts with
  `digit_recognition`. In our test deployment they typically took 1.7 seconds, and 9 of 10 came within 3.

It counts the slow ones, because an average can look fine while one caller in ten waits for five seconds. "Reply time"
in the workbook shows when it began.

1. Look at "The assistant's tools" in the workbook. Storage in another region makes them slow, and so does a slow system
   behind `records.py`.
2. If the tools are quick, look at "How long each step takes" on the [admin page](#the-admin-page). It shows separately
   how long the model, the voice and the transcript take. The agent's **Monitor** tab in Foundry has charts of them over
   time.
3. If it's the model, try `gpt-realtime-2.1-mini` in a second environment and [compare the
   runs](evaluation.md#compare-runs). Four regions don't have it, and Microsoft may process its speech anywhere in the
   world: see [`VOICE_MODEL`](options.md). A region closer to your callers may help too.
4. Less thinking, with `reasoning.effort`, [didn't make our calls faster](design-decisions.md#how-long-callers-wait). If
   you want to try it in the agent's definition, note that it's a preview field. Foundry then refuses every connection
   without the header `Foundry-Features: VoiceAgents=V1Preview`, and [`foundry.py`](../src/api/core/links/foundry.py)
   doesn't send that. If Foundry answers your phone, make a call there too, because it opens those connections itself.

Voice agents have a setting for this, `interim_response`: after a while without an answer, the service says something
like "One moment, please." We tried it and took it out. While it's on, the answer after a quick tool waits until that
time is up, so every such answer came later. Instead, the instructions tell the model to say a few words before it looks
something up.

### The API logs errors

Group them first. This query is for Log Analytics:

```kusto
ContainerAppConsoleLogs
| where Log has_cs " ERROR "
| extend error = tostring(split(Log, " ERROR ")[1])
| summarize times = count(), last_seen = max(TimeGenerated) by error
| order by times desc
```

| Message | Meaning |
|---|---|
| `POST /api/… failed, error id by3qgbez` | Somebody saw "Something went wrong on our side" with this ID. The traceback follows. |
| `tool … failed` | See [Tools fail](#tools-fail). |
| `delete_old failed and will be tried again in a minute` | Old calls aren't deleted while this goes on. If it lasts, you keep data longer than you promised. |
| `close_quiet_calls failed …`, `mend_tickets failed …` | These two finish what an earlier error interrupted. Until they work, a call can count as open although it's over, and a ticket can stay in the queue although it's done. |
| `call …: can't ask for a person, trying again in 3.0 s` | Storage doesn't answer in the middle of a call. The caller stays on the line until it does. Other lines that end in "trying again" mean the same. |
| `call … failed` | Something broke on our side and ended the call. If there's a number to call, the desk has a callback for it. If not, the caller was asked to try again later. |
| `call …: _ask_for_person failed`, `call …: _confirm failed` | Something that the caller pressed ended in an error. They read "That didn't work. Please try again.", and the call goes on. |
| `call … couldn't be closed properly` | The call still counts as open. The API closes it a few minutes later. |
| `ignored an event that wasn't in the expected shape` | Foundry sends something new. Update `azure-ai-projects` and run the [live calls](evaluation.md#live). |

### The assistant reads the same thing out again

No alert tells you about this one. Callers say yes, and hear the whole request again instead of "That's done."

In every English call that goes through it, the API compares what the assistant read out with what the caller answered.
If it can't tell that the caller agreed to exactly this, it changes nothing and has the assistant ask again. Once in a
while that's right: people do answer too early. The workbook shows how often it happens and why, under "Answers to a
read-back that didn't count as a yes". For a single call, [**What happened**](#find-one-call) on the supervisor page has
the reason and the words in question.

| Reason in the workbook | What happened | What to do if it happens often |
|---|---|---|
| not read back word for word | The model used its own words, or the caller or a noise interrupted it | See what the assistant said instead. If the model changes the sentence, make step 5 of the goal in `src/agent/base_instructions.md` stricter or try another model, and run the [live calls](evaluation.md#live) before and after. If the sentence just stops, see "The assistant stops in the middle of a sentence" in [Troubleshooting](troubleshooting.md#calls-from-the-web-page). |
| answered before the end | The caller said yes while the assistant was still reading, or began to type it before the whole sentence was on their screen | Shorten that read-back in the scenario's `rules.py`. |
| something else was said in between | The assistant answered a question or added something after the request, or the caller had said no first | Read a few of these calls. The assistant may be asking two things at once. |
| there was more than a yes in it | "Yes, but keep the socks", or a yes with a question or another request | This is how it should be: the assistant deals with that first. If your callers agree in words that the API doesn't know, add them to `src/api/core/replies.py`, with a case in `tests/test_replies.py`. |
| not a clear yes | "I guess so", or nobody could make out the answer | These callers only hear "Just to be sure, should I go ahead?". |
| in another language, where only the button counts | On the web page, somebody said yes in a language that the API can't check | Nothing. The assistant asks these callers to press "Yes, go ahead". |

The button on the caller's screen works whatever the assistant said, because the page shows the whole request next to
it.

## Release a change

| You changed | Run |
|---|---|
| Code, pages, a scenario, which scenarios run, or `VOICE_MODEL` | `azd deploy` |
| Another setting, or the infrastructure | `azd provision` |
| `VOICE_AGENT_NAME`, or a phone number that Foundry answers. The API and the assistant both need to know them | `azd up` |
| The address for Twilio, on the admin page | nothing: it counts at once |

Deploy the API and the agent together, as `azd deploy` does. Both come from the same scenario, and if you deploy only
one of them, the assistant may follow instructions that the API doesn't know.

1. Run `pytest` and `python evals/run_evals.py` first. They need no Azure.
2. Wait until nobody is under "On the line now" on the supervisor page. A new version of the API ends the web calls that
   are going on, and phone calls through the API start over. Callers who were waiting for a person get a callback if
   there's a number to call.
3. Deploy.
4. Make the short set of live calls: `python evals/run_evals.py --live --tier smoke`. They use the real model. In demo
   mode they put the sample data back. [With real customers](evaluation.md#with-real-customers) it's only a question.
5. If the agent has changed, look at "The last versions of the agent" on the admin page after a day or two. A lower
   resolution rate or a longer reply time in the new column can be chance if it has only a few calls. If it stays,
   [go back](#go-back).

Phone calls that Foundry answers go on while the API is replaced, because everything they need is in storage. Microsoft
doesn't say what a new version of the agent means for calls that are going on, so choose a quiet moment for those too.

Callbacks can stay open for days. If a release renames a queue or an action, older tickets keep the old name. A request
for an action that is gone can't be approved any more: start it again from the record.

### Try a new voice agent before callers get it

`azd deploy` creates a new version of the voice agent, and callers get it at once. When only the agent changes, for
example its voice, or how long it waits for a caller to finish, you can listen to the new version first:

1. In Foundry, open the agent, then **Details**, and set
   [**Active version**](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-agent) to the version that
   callers have now. In our test deployment, the setting stayed as it was when we deployed the next version.
2. Run `azd deploy voice-agent`.
3. Pick the new version in the playground and talk to it. You hear its voice, its pauses and its answers to questions.
   There's no keypad for the code, so nothing that needs a verified caller works there. Its tools are the real ones: if
   you ask for a person, there's a ticket at your desk.
4. Set **Active version** back to **Always use latest**. Without that, callers never get your next releases.

Whole calls, and everything that changes the API too, such as a new action, rule or policy, need [a second
environment](deployment.md#more-than-one-environment). That's also the way to begin with a few callers, for example with
one phone number: Foundry can't give a version to only some of them.

### Go back

Check out the last commit that worked and deploy it:

```bash
git checkout <commit>
azd deploy
```

Run `azd up` instead if the release changed settings or infrastructure. Calls, tickets and records stay as they are. The
agent gets a new version with the old content.

If only the voice agent is the problem, set **Active version** in Foundry to the last good one. The next caller gets it.

## Capacity

| Limit | Where it comes from | What happens above it |
|---|---|---|
| 20 calls at once, from the web page and by phone through the API together | `MAX_LIVE_CALLS`, up to 200 | New callers read or hear "All our lines are busy right now. Please try again in a minute." |
| 2 web calls for each caller | `CALLS_PER_CALLER` in `src/api/core/switchboard.py` | The third one is turned away |
| 60 new calls a minute, web and phone and all scenarios together | `NEW_CALLS_PER_MINUTE` in `src/api/core/calls.py` | The same message as above |
| 100 new voice connections a minute | [Foundry's quota](https://learn.microsoft.com/azure/ai-services/speech-service/speech-services-quotas-and-limits), shared by all voice agents in the Foundry resource. A session that comes without its tools is replaced, and the new one counts too | Callers lose the assistant at the start of the call |
| 60 minutes for each call | Foundry | The session ends |
| About six minutes in which Foundry gets nothing from the API (we measured 375 seconds, the documentation doesn't mention it) | Foundry | The session ends. The API prevents it with a quarter of a second of silence once a minute, for callers who type and then wait for a person. |

In our [load test](../scripts/perf/README.md) in Azure, 20 web calls used 33 % of the app's one vCPU, and 20 phone calls
47 %. Callers don't notice anything until it's at about 60 %, which is 50 web calls or 25 phone calls. So there's room
to raise `MAX_LIVE_CALLS`, but do it in steps and watch the container app's CPU. More replicas need a change in the code
first: [Production readiness](production-readiness.md) says which.

A caller whom an associate helps [on their own phone](forwarding.md) counts as one call, but takes up a second phone
line. So leave more room if many of your calls end that way.

Foundry doesn't limit the calls at the same time, only the new ones. The **Monitor** tab shows how much of the quota you
use, and **Request quota** next to it asks for more. There's a limit on tokens too, which grows with that quota.

## Data and backup

Customers, their records, calls, tickets, decisions, settings and the audit trail are in one table, `voicecalls`, in the
storage account. Every hour the API deletes calls, and what belongs to them, that are older than `RETENTION_DAYS`.
Customers and their records stay until somebody deletes them.

**There's no backup.** `STORAGE_SKU` can add copies in other data centers, but a copy doesn't help when somebody deletes
the table. Table Storage has [no point-in-time
restore](https://learn.microsoft.com/azure/reliability/reliability-storage-table#backup-and-restore); Microsoft suggests
a scheduled export with Azure Data Factory. If you have to keep the audit trail, export it, and protect the storage
account with a [lock](https://learn.microsoft.com/azure/azure-resource-manager/management/lock-resources). With a lock,
`azd down` fails until you remove it.

If the table is lost, restart the API and it creates an empty one. **Customers that you added are gone, and the switches
and limits are back to what the scenario says**, so a supervisor should check them before anyone calls.

## Routine work

| When | What |
|---|---|
| On a schedule, such as every hour | Have a pipeline ask the assistant [a question](evaluation.md#with-real-customers). Alerts only notice a problem when somebody calls, so without this the first caller of the day finds it. At 4 cents each, one call an hour costs about $30 a month. |
| Every day | Empty the group "To call back" at the desk. If somebody claimed a callback and went home, a supervisor can put it back. On the [admin page](#the-admin-page), set the list of calls to "Not resolved" and read a few. |
| Every week | Look at the workbook. On the admin page, see which way the resolution rate and the sentiment went over the last 30 days, and look at "Why callers needed a person". Check the scores of a few calls, and make [a test](evaluation.md#make-a-test-from-a-real-call) from each one that went wrong. |
| Every month | Check [who has a role](security.md#who-can-do-what), [whose phones ring](forwarding.md) for callers, what the call center [cost](cost.md#measure-your-own-calls), and whether the policy documents are still in force. |
| With each update of a package or the model | Run the offline and the live test calls, and compare them with the last run. The admin page has the last three live ones. |

There are no passwords or keys to rotate, except the ones that belong to phones:

- **Twilio through the API**: there's a password in the address that Twilio calls. "Replace the address" on the admin
  page makes a new one, and new callers don't get through until it's at Twilio.
- **Twilio through Foundry**: Twilio's auth token is stored in the connection of the Foundry project. If you change it
  at Twilio, change it there too.
- **[Associates' phones](associate-phones.md)**: the password of the SIP account is in `SIP_PASSWORD`. After a new one,
  run `azd provision`.
- **[Call forwarding](forwarding.md)**: create a new API key at Twilio, put its two parts into `TWILIO_API_KEY_SID` and
  `TWILIO_API_KEY_SECRET`, and run `azd provision`. Then delete the old key. In between, both work.
