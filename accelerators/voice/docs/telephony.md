# Phone calls

The assistant that answers in the browser can answer a phone number too. The calls can take two ways:

- **Through the API.** Twilio sends the call to this app, and the app treats it like a call from the web page.
  Supervisors can read along, and when a caller needs a person, an associate joins the call.
- **Through Foundry.** Twilio or Teams Phone sends the call straight to Foundry, and this app only gets the assistant's
  tool calls. So nobody can read along or join, and a caller who needs a person is transferred or called back.

Get a call in the browser to work first. Then add the phone line.

This page is about the number that callers dial. To reach your associates by phone, see [call
forwarding](forwarding.md), for their own mobile phones and landlines, or [phones for
associates](associate-phones.md), for Linphone, desk phones and contact centers. Both work for callers on the web page
too.

## Choose a line

| | Twilio through the API | Twilio through Foundry | Teams Phone |
|---|---|---|---|
| Choose it when | Supervisors and associates should be part of the calls | There are more calls at once than [one app can carry](production-readiness.md#more-than-one-replica), and a transfer or a callback is enough | Your organization has phone numbers in Microsoft Teams |
| Who sets it up | An admin of this call center who can also change the number at Twilio | You, with the credentials of the Twilio account | You, together with a Teams or Microsoft 365 administrator |
| When a caller needs a person | An associate joins the call, at the desk or [on their own phone](forwarding.md) | The call is transferred, or an associate calls back | The call is transferred, or an associate calls back |
| With several scenarios | Each can have its own number | The first one in `scenarios/ACTIVE` answers | The first one in `scenarios/ACTIVE` answers |
| Extra Azure resource | None | None | Azure Communication Services |

If you have a number at Twilio and aren't sure, start with the first way. One setting at Twilio decides where the calls
go, so you can change your mind later.

The ways through Foundry only work while the Foundry resource is reachable from the internet, which it is in this
deployment. Foundry can also connect a phone system through
[SIP](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels-sip), which is in preview
and not covered here.

## Twilio

You need a Twilio account with a number that can take voice calls. A trial account isn't enough: Twilio [doesn't let it
stream the sound of a call](https://www.twilio.com/docs/usage/trials/try-out-voice), so callers would only hear a
message about that.

First look at what the number does today. In the [Twilio Console](https://1console.twilio.com), open it under
**Communications** > **Phone numbers & senders**, and go to its voice settings under **Configuration details**:

- Write down the voice URL and the status callback. You need them to go back.
- If a SIP trunk or a TwiML app handles its calls, change that to a webhook. Otherwise Twilio [ignores the voice
  URL](https://www.twilio.com/docs/phone-numbers/api/incomingphonenumber-resource), and the assistant gets no calls.

### Twilio through the API

1. As an admin, open `/admin#phone`. That's the part **Phone line** of the admin page. Select **Create the address** and
   copy it. There's a password in it, so nobody can look it up later.
2. At Twilio, in the number's voice settings, find **A call comes in**. Choose **Webhook**, paste the address, choose
   **HTTP POST**, and save.
3. Call the number. The supervisor page shows the call with the tag **By phone**, and the admin page says when the last
   one came in.

It needs no settings in azd, no connection in Foundry, and no Twilio credentials. Only two calls of [our
tests](deployment.md#what-has-been-tested) came from a real phone. The others came from a script in the place of Twilio,
so make a few test calls before you give out the number.

- **Several numbers or scenarios.** Several numbers can have the same address. With several scenarios, each has an admin
  page and an address of its own.
- **If Foundry has the number today,** you don't have to disconnect it there. To go back, put the old voice URL in
  again.
- **If the address gets lost, or somebody else has seen it,** select **Replace the address**. Calls that are going on
  continue. New callers don't get through until the new address is at Twilio.
- **What callers hear first** is "This call may be monitored, and what's said may be kept." You can change that sentence
  with `phoneNotice` in the [scenario pack](../scenarios/README.md).
- **To show the number on the caller's page,** set `TELEPHONY_IDENTIFIER` to it, such as `+14255550100`, and run
  `azd up`. Leave `TELEPHONY_PROVIDER` empty, because with that, azd connects the number to Foundry. With several
  scenarios, only the page of the first one in `scenarios/ACTIVE` shows it.

### Twilio through Foundry

1. On the home page of the Twilio Console, copy the **Account SID**, which starts with `AC`, and the **Primary Auth
   Token**. An API key, which starts with `SK`, doesn't work here.
2. In the [Foundry portal](https://ai.azure.com), open your project, then **Build** > **Agents** > your agent >
   **Channels**. If you have several scenarios, take the agent of the first one in `scenarios/ACTIVE`.
3. Under **Phone numbers**, select **Add a number** > **Twilio** > **Create a new Twilio connection**. Name it `twilio`,
   and enter the Account SID and the Primary Auth Token. Foundry stores them in the project. Twilio is only offered
   here, not on the project's page for connections. If you don't see it, [use
   azd](#if-the-portal-doesnt-offer-twilio).
4. Select your number, then **Continue**, **Add selected numbers**, and **Done**. Foundry replaces the number's voice
   URL and status callback.
5. Tell azd about the line and deploy again:

   ```bash
   azd env set TELEPHONY_PROVIDER twilio
   azd env set TELEPHONY_IDENTIFIER "+14255550100"
   azd env set TELEPHONY_CONNECTION twilio
   azd up
   ```

Don't skip the last step. It gives the assistant the tool that reads the phone's keypad, and shows the number on the
caller's page. Until then the assistant answers the phone, but can't verify anybody.

### If the portal doesn't offer Twilio

Create the connection with azd, in place of steps 2 to 4. Run this in bash or zsh, in this accelerator's folder:

```bash
printf 'Account SID: ' && read -r TWILIO_SID &&
printf 'Primary Auth Token: ' && read -rs TWILIO_TOKEN && echo &&
printf 'user = "%s:%s"\n' "$TWILIO_SID" "$TWILIO_TOKEN" |
  curl -sSf -o /dev/null -K - "https://api.twilio.com/2010-04-01/Accounts/$TWILIO_SID.json" &&
azd ai connection create twilio --kind Twilio --auth-type api-key \
  --target "$TWILIO_SID" --key "$TWILIO_TOKEN"; unset TWILIO_TOKEN
```

It asks for the Account SID and the token, and doesn't show the token. The `curl` line lets Twilio check both, because
Foundry stores whatever it gets. If it stops with `error: 401`, one of them is wrong. Otherwise go on with step 5, where
`azd up` connects the number.

## Teams Phone

A Teams or Microsoft 365 administrator prepares the Teams side with the [Teams Phone extensibility
quickstart](https://learn.microsoft.com/azure/communication-services/quickstarts/tpe/teams-phone-extensibility-quickstart).
Afterwards you should have:

- an Azure Communication Services resource in the same tenant as your Foundry project,
- a Teams resource account with a phone number, linked to that resource,
- the object ID of the resource account.

Then connect it:

1. In the [Foundry portal](https://ai.azure.com), open your project, then **Build** > **Agents** > your agent >
   **Channels**.
2. Under **Phone numbers**, select **Add a number** > **Microsoft Teams**.
3. Under **Secure incoming-call delivery**, choose **Automatic configuration (Recommended)**. Foundry then sets up the
   application and the Event Grid subscription that announce each call. If your tenant doesn't allow that, choose
   **Manual configuration** and follow [Microsoft's
   steps](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels). Never turn off
   authentication to get past an error.
4. Select the Communication Services resource and enter the object ID of the resource account.
5. Look up the name of the connection that Foundry created in the project. Then tell azd about the line and deploy
   again:

   ```bash
   azd env set TELEPHONY_PROVIDER acs
   azd env set TELEPHONY_IDENTIFIER "28:orgid:<object ID of the resource account>"
   azd env set TELEPHONY_CONNECTION <name of the connection>
   azd up
   ```

## Transfer callers to a person

Through the API, an associate joins the call, at the desk or [on their own phone](forwarding.md), and this setting does
nothing. Through Foundry, the assistant arranges a callback unless you say where it can transfer callers:

```bash
azd env set TRANSFER_TO "+14255550123"
azd up
```

It has to be a phone number. With Teams Phone it can also be the object ID of a Teams user or resource account, such as
the one of a call queue. A transfer to a phone number only works if the caller's own number is visible. The assistant
tries for 20 seconds. If nobody answers, it arranges a callback.

Foundry can transfer Twilio calls to a SIP address too, but that's in preview. We tried to add one: from then on,
Foundry refused every connection to the assistant that doesn't ask for preview features, even from the web page. So this
accelerator doesn't offer it. If your contact center takes calls over SIP, send the calls through the API, and [it rings
there](associate-phones.md#a-contact-centers-queue).

Whoever picks up should also take the caller's request at the desk. It says what the caller needs, and approvals only
work there. When a transfer works, the caller leaves the assistant and nobody tells the desk. So a request that nobody
takes moves to "To call back" after two minutes, with a note that a colleague may have picked up.

An application can end or transfer these calls too, with Foundry's [Calls
API](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#manage-a-live-call). This
accelerator doesn't use it, because it offers no way to follow a call or to join it.

## What is different on the phone

| | In the browser | By phone, through the API | By phone, through Foundry |
|---|---|---|---|
| Who can call | People in your tenant, unless you [open the page to everyone](security.md#a-caller-page-for-the-public) | Anyone who has the number | Anyone who has the number |
| Verification code | Typed on the page's keypad, straight to the API | Typed on the phone's keypad, straight to the API | Typed on the phone's keypad. Foundry keeps it from the model and fills it in when it calls our tool |
| The caller's yes | The API checks what the assistant read back and what the caller answered, in English. In another language, only the button on the page counts | The same, in English. In another language, the assistant reports the yes | The assistant reports the yes. The API only refuses one that comes in the first two seconds |
| Changes | As the scenario and the supervisor allow | Actions that the pack marks with `"phone": "assist"` always go to an associate, such as sending an order to another address | The same as through the API |
| Getting a person | An associate joins the call: at the desk, [on their own phone](forwarding.md), or [on a SIP phone](associate-phones.md) such as Linphone | The same as in the browser | A transfer or a callback |
| Supervisor | Can read along and take over | The same as in the browser | Sees the steps and decisions. The conversation itself doesn't pass through the API |
| A caller who says nothing | The assistant asks "Are you still there?" after 30 seconds, and the call ends after 30 more | The same as in the browser | Nobody asks. The line stays open until the caller hangs up, or until the 60 minutes below are over |
| When the assistant fails | The caller waits for an associate, who takes over | The same as in the browser | It's up to Foundry what the caller hears, and [nobody takes over](operations.md#phone-calls-that-fail) |
| Limits | `MAX_LIVE_CALLS`, `MAX_AI_MINUTES`, and 60 new calls a minute | The same as in the browser. Both kinds count together | Your [Foundry quota](operations.md#capacity), 60 minutes for each call, and 60 new calls a minute, together with the other two kinds |
| An update of the API | Ends the call | The caller hears that we have to start again, and the assistant greets them once more | The call goes on. A tool that's called in that moment fails, and the assistant tries again |

Nobody is identified by their phone number, because numbers can be faked. Through the API, associates and supervisors
see the number, so that they can call back. Through Foundry, the API doesn't know it, but the trace that Foundry sends
to Azure Monitor contains it. See [privacy](privacy.md).

On a line through Foundry, the API can't hear the caller's yes. So think about which actions a phone caller should get
without an associate. Mark the others with `"phone": "assist"` in the [scenario pack](../scenarios/README.md).

### When the call is over

The assistant says goodbye, and then the line closes by itself:

| What the caller does | Through the API | Through Foundry |
|---|---|---|
| Says bye, too | The line closes two seconds later | The line closes four to five seconds after the goodbye |
| Says nothing more | It closes after four seconds | It closes after about seven seconds |
| Asks for something else | It stays open, and the assistant helps them | The same |
| Didn't catch the goodbye ("Sorry, what did you say?") | They hear it again first | The same |

Through Foundry, the line sometimes stays open until the caller hangs up, for example when they say something at the
very moment it closes. Only the model can hang up there, and [it takes a tool of ours to get the moment
right](design-decisions.md#when-both-have-said-goodbye).

## Calls from another phone system

Your own phone system can send calls to a [SIP domain](https://www.twilio.com/docs/voice/api/sending-sip) at Twilio, and
the address from the admin page also works there, at **A call comes in**. If your system already knows something about a
call, it can send that along in SIP headers:

| Header | What happens with it |
|---|---|
| `X-Queue` | A caller who needs a person goes to this queue, if the scenario has one with that name |
| `X-Intent`, `X-Route`, `X-Language` | The associate and the supervisor see them |
| `User-to-User`, `X-Original-Call-Id`, `X-Call-Id` | The same. They're meant for your own number for the call, so that the two can be matched later |

When [an associate's phone](associate-phones.md#a-contact-centers-queue) rings for this caller, it gets these headers
too.

The API ignores all other headers, and values with more than 300 characters or with special characters. It never takes a
header as proof of who is calling. The assistant doesn't see them. Don't put anything about the caller into them,
because phone services and phones keep lists of their calls.

## Tune it for the phone

The settings in `src/agent/voice-agent.yaml` are made for both channels. For a line that only takes phone calls, try
these, one at a time:

- If people in the background interrupt the assistant, change the noise reduction to
  `azure_deep_noise_suppression_headset`.
- If the assistant interrupts callers who are thinking, raise `silenceDurationMs`.
- If it misunderstands names or numbers, add them to `phrases` in the scenario pack.

Leave `idleTimeoutMs` off. Through the API, the app asks silent callers whether they're still there. Through Foundry,
nobody does, and this setting looks like the solution: the assistant gets a turn after some seconds without a word. But
Foundry doesn't say that nobody spoke. In our tests, the assistant made up what the caller had said: a problem that they
didn't have, and a number to call them back. It could make up a yes in the same way, and there the API can't check that.

Set `CALLER_ACCESS` to `off` if nobody should call from the web page any more.

## Test the line

Call from a phone that you control:

1. Ask a question about a policy, and interrupt the answer.
2. Ask for a change. Say the account number, type the code on the keypad, and say yes. The supervisor page shows each
   step as it happens, and through the API also what's said.
3. Say "That's all, thank you", and then nothing. After the goodbye, the line should close within ten seconds.
4. Call again and ask for a person. Through the API, take the call at the desk, or on a phone that rings, and talk to
   them. Through Foundry, check that the callback appears at the desk, or that the transfer rings. If you use transfers,
   let one ring until the assistant comes back. It should offer you a callback, and the request at the desk should move
   to "To call back" at once.
5. Type a wrong code three times. The assistant should stop asking and offer an associate.

## When a call doesn't get through

Through the API:

| What happens | Why, and what to do |
|---|---|
| A voice says that an application error has occurred | Twilio got no answer from the app. Its Console shows why, under **Workbench** > **Debugger**. With `401` or `404`, the address isn't right any more: somebody has replaced or removed it, or [its scenario doesn't run now](customization.md#run-another-scenario-or-several). [Create a new one](#twilio-through-the-api). |
| The admin page says that no call has come in yet | The number goes somewhere else. Check **A call comes in** at Twilio, and that no SIP trunk or TwiML app handles its calls. |
| "All our lines are busy right now" | [`MAX_LIVE_CALLS`](options.md) calls are going on, or 60 new ones came in within a minute. |
| Another voice reads the first sentence | Azure Speech didn't answer, so Twilio's own voice took over. If that stays, the app's identity lacks the role **Cognitive Services Speech User** on the Foundry resource. `azd provision --no-state` gives it that role. |

Through Foundry:

| What happens | Why, and what to do |
|---|---|
| The portal rejects the Twilio account, or shows no numbers | It needs the Account SID and the current Primary Auth Token, not an API key. A number without the Voice capability can't be selected. |
| The phone is busy or nobody answers | The call doesn't reach Foundry. With Twilio, look for errors in its Console, under **Workbench** > **Debugger**, and check that the number's voice URL points to Foundry and that no SIP trunk or TwiML app handles its calls. For Teams Phone, go through [Microsoft's list](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#resolve-common-symptoms). |
| "Already bound" when you add a number | Another agent answers it. [Disconnect it](#disconnect-a-line) there first. |
| "telephony create outcome is unknown" from `azd deploy` | Either another agent answers the number: [disconnect it](#disconnect-a-line) there first. Or Twilio doesn't accept the connection's Account SID and token: [create it again](#if-the-portal-doesnt-offer-twilio), with `--force` at the end of the `azd` command. |
| `azd deploy` stops because the number belongs to another agent | Each scenario has an agent of its own, and the first one in `scenarios/ACTIVE` answers the phone. [How to go on](customization.md#when-the-number-belongs-to-another-agent). |
| The assistant can't take the code | `TELEPHONY_PROVIDER` isn't set, so it has no keypad tool. It offers an associate instead. Set the three values and run `azd up`. |
| `azd deploy` says that a binding is different | azd adds missing lines, but never changes one. Disconnect the number, then run `azd deploy` again. |
| `azd deploy` stops because of `TRANSFER_TO` | The value doesn't fit the provider. [What it can be](#transfer-callers-to-a-person). |

Foundry keeps a record of every call that it carries, even when the call ended before anyone spoke. The Learn page shows
[how to read
it](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#inspect-call-records-and-conversations).

Both ways:

| What happens | Why, and what to do |
|---|---|
| A voice says that something "is not available on trial accounts" | That's Twilio. [Upgrade the account](#twilio). |
| The assistant answers, but can't look anything up, or says that our systems are down | Its tools fail. [What to do](operations.md#tools-fail). |

## Disconnect a line

Through the API: first give the number its earlier voice URL at Twilio, because otherwise callers don't get through
anymore. Then select **Remove it** under **Phone line** on the admin page.

Through Foundry:

1. In the Foundry portal, open the agent's **Channels**. Open the number's menu and select **Disconnect number**.
2. Clear the settings, or the next deployment connects it again:

   ```bash
   azd env set TELEPHONY_PROVIDER ""
   azd env set TELEPHONY_IDENTIFIER ""
   azd env set TELEPHONY_CONNECTION ""
   azd env set TRANSFER_TO ""
   azd up
   ```

   If you use [call forwarding](forwarding.md), set `TWILIO_NUMBER` before that. Without `TELEPHONY_IDENTIFIER`, it has
   no number to call from, and the deployment stops.

3. Clean up at the provider. For Twilio, put back the voice URL and status callback that you wrote down. If the number
   goes through the API now, check that its voice URL still has that address. For Teams Phone, delete the Event Grid
   subscription for incoming calls. The number, the resource account, the Communication Services resource and the app
   registration stay until their owner deletes them.
4. The Twilio connection in your Foundry project still holds the account's token. If no other number uses it, delete it
   with `azd ai connection delete twilio`.

Do this before you delete the agent, because Foundry doesn't promise to release the number with it. When you [take the
deployment down](deployment.md#take-it-down), a script offers to do step 1 for you.
