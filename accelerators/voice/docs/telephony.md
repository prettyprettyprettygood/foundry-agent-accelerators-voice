# Phone calls

The same voice agent that answers in the browser can answer a phone number. Foundry connects the number, so there's no
extra service to run: the phone provider sends the audio to Foundry, and the assistant uses the same tools in our API.

Get a call in the browser to work first. Then add the phone line. To let associates talk on a phone, see [phones for
associates](associate-phones.md). That's independent of this.

## Choose a line

| | Twilio | Teams Phone |
|---|---|---|
| Choose it when | You have, or can buy, a number at Twilio | Your organization has phone numbers in Microsoft Teams |
| Who sets it up | You, with the account's credentials | You, together with a Teams or Microsoft 365 administrator |
| When a caller needs a person | An associate calls back | The call is transferred, or an associate calls back |
| Extra Azure resource | None | Azure Communication Services |

Both work only while the Foundry resource is reachable from the internet, which it is in this deployment. Foundry can
also connect a phone system through
[SIP](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels-sip), which is in preview
and not covered by these settings.

## Twilio

You need a Twilio account with a number that can take voice calls. A trial account isn't enough: Twilio [doesn't let it
stream the sound of a call](https://www.twilio.com/docs/usage/trials/try-out-voice), so callers would only hear a
message about that.

1. In the [Twilio Console](https://1console.twilio.com), open your number under **Communications** > **Phone numbers &
   senders**, and look at its voice settings under **Configuration details**:
   - Write down the voice URL and the status callback. Foundry replaces both.
   - If a SIP trunk or a TwiML app handles its calls, change that to a webhook. Otherwise Twilio [ignores the voice
     URL](https://www.twilio.com/docs/phone-numbers/api/incomingphonenumber-resource), and calls don't reach Foundry.
2. On the Console's home page, copy the **Account SID**, which starts with `AC`, and the **Primary Auth Token**. An API
   key, which starts with `SK`, doesn't work here.
3. In the [Foundry portal](https://ai.azure.com), open your project, then **Build** > **Agents** > your agent >
   **Channels**. If you have several scenarios, take the agent of the first one in `scenarios/ACTIVE`.
4. Under **Phone numbers**, select **Add a number** > **Twilio** > **Create a new Twilio connection**. Name it `twilio`,
   and enter the Account SID and the Primary Auth Token. Foundry stores them in the project. Twilio is only offered
   here, not on the project's page for connections. If you don't see it, [use
   azd](#if-the-portal-doesnt-offer-twilio).
5. Select your number, then **Continue**, **Add selected numbers**, and **Done**.
6. Tell azd about the line and deploy again:

   ```bash
   azd env set TELEPHONY_PROVIDER twilio
   azd env set TELEPHONY_IDENTIFIER "+14255550100"
   azd env set TELEPHONY_CONNECTION twilio
   azd up
   ```

Don't skip the last step. It lets the assistant ask for a code on the phone's keypad, and shows the number on the
caller's page. Until then the assistant answers the phone, but can't verify anybody.

### If the portal doesn't offer Twilio

Create the connection with azd, in place of steps 3 to 5. Run this in bash or zsh, in this accelerator's folder:

```bash
printf 'Account SID: ' && read -r TWILIO_SID &&
printf 'Primary Auth Token: ' && read -rs TWILIO_TOKEN && echo &&
printf 'user = "%s:%s"\n' "$TWILIO_SID" "$TWILIO_TOKEN" |
  curl -sSf -o /dev/null -K - "https://api.twilio.com/2010-04-01/Accounts/$TWILIO_SID.json" &&
azd ai connection create twilio --kind Twilio --auth-type api-key \
  --target "$TWILIO_SID" --key "$TWILIO_TOKEN"; unset TWILIO_TOKEN
```

It asks for the Account SID and the token, and doesn't show the token. The `curl` line lets Twilio check both, because
Foundry stores whatever it gets. If it stops with `error: 401`, one of them is wrong. Otherwise go on with step 6, where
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

### Transfer callers to a person

By default the assistant arranges a callback. With Teams Phone it can transfer the call instead:

```bash
azd env set TRANSFER_TO "+14255550123"
azd up
```

`TRANSFER_TO` is a phone number, or the object ID of a Teams user or resource account, such as the one of a call queue.
A transfer to a phone number only works when the caller's own number is visible. The assistant tries for 20 seconds. If
nobody answers, it arranges a callback.

Whoever picks up should also take the caller's request at the desk. It says what the caller needs, and approvals only
work there. When a transfer works, the caller leaves the assistant and nobody tells the desk. So a request that nobody
takes moves to "To call back" after two minutes, with a note that a colleague may have picked up.

With Twilio, the assistant can't transfer calls itself, because Foundry's transfer tool only works with Teams Phone. An
application can do it through Foundry's [Calls
API](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels), which this accelerator
doesn't use.

## What is different on the phone

| | In the browser | On the phone |
|---|---|---|
| Who can call | People in your tenant, unless you [open the page to everyone](security.md#a-caller-page-for-the-public) | Anyone who has the number |
| Verification code | Typed on the page's keypad, straight to the API | Typed on the phone's keypad. Foundry keeps it from the model and fills it in when it calls our tool |
| The caller's yes | The API checks what the assistant read back and what the caller answered | The assistant reports the yes. The API only refuses one that comes in the first two seconds |
| Changes | As the scenario and the supervisor allow | Actions that the pack marks with `"phone": "assist"` always go to an associate, such as sending an order to another address |
| Getting a person | An associate joins the same call, at the desk or [on a phone](associate-phones.md) | A transfer or a callback |
| Supervisor | Can read along and take over | Sees the steps and decisions. The conversation itself doesn't pass through the API |
| A caller who says nothing | The assistant asks "Are you still there?" after 30 seconds, and hangs up after 30 more | Nobody asks, and nobody hangs up, not even after the goodbye. The line stays open until the caller hangs up, or until the 60 minutes below are over |
| A caller who didn't catch the goodbye | Hears it again | Usually hears it again. In our tests, the assistant [hung up on 11 of 70](design-decisions.md#when-both-have-said-goodbye) |
| When the assistant fails | The caller waits for an associate, who takes over | It's up to Foundry what the caller hears, and [nobody takes over](operations.md#phone-calls-that-fail) |
| Limits | `MAX_LIVE_CALLS`, `MAX_AI_MINUTES`, and 60 new calls a minute | Your [Foundry quota](operations.md#capacity), 60 minutes for each call, and the same 60 new calls a minute, web and phone together |
| An update of the API | Ends the call | The call goes on. A tool that's called in that moment fails, and the assistant tries again |

The API doesn't know the caller's phone number and doesn't use it to identify anyone, since numbers can be faked. The
trace that Foundry sends to Azure Monitor does contain it. See [privacy](privacy.md).

Because the API can't hear the caller's yes, think about which actions a phone caller should get without an associate.
Mark the others with `"phone": "assist"` in the [scenario pack](../scenarios/README.md).

## Tune it for the phone

The settings in `src/agent/voice-agent.yaml` are made for both channels. For a line that only takes phone calls, try
these, one at a time:

- If people in the background interrupt the assistant, change the noise reduction to
  `azure_deep_noise_suppression_headset`.
- If the assistant interrupts callers who are thinking, raise `silenceDurationMs`.
- If it misunderstands names or numbers, add them to `phrases` in the scenario pack.

Leave `idleTimeoutMs` off, even if you'd like the assistant to ask silent callers whether they're still there. Foundry
then gives it a turn after some seconds without a word, but it doesn't say that nobody spoke. In our tests, the
assistant made up what the caller had said: a problem that they didn't have, and a number to call them back. It could
make up a yes in the same way, and on the phone the API can't check that.

Set `CALLER_ACCESS` to `off` if nobody should call from the web page any more.

## Test the line

Call from a phone that you control:

1. Ask a question about a policy, and interrupt the answer.
2. Ask for a change. Say the account number, type the code on the keypad, and say yes. The supervisor page shows each
   step as it happens.
3. Call again and ask for a person. Check that the callback appears at the desk, or that the transfer rings. If you use
   transfers, let one ring until the assistant comes back. It should offer you a callback, and the request at the desk
   should move to "To call back" at once.
4. Type a wrong code three times. The assistant should stop asking and offer an associate.

## When a call doesn't get through

| What happens | Why, and what to do |
|---|---|
| The portal rejects the Twilio account, or shows no numbers | It needs the Account SID and the current Primary Auth Token, not an API key. A number without the Voice capability can't be selected. |
| The phone is busy or nobody answers | The call doesn't reach Foundry. With Twilio, look for errors in its Console, under **Workbench** > **Debugger**, and check that the number's voice URL points to Foundry and that no SIP trunk or TwiML app handles its calls. For Teams Phone, go through [Microsoft's list](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#resolve-common-symptoms). |
| A voice says that something "is not available on trial accounts" | That's Twilio. [Upgrade the account](#twilio). |
| "Already bound" when you add a number | Another agent answers it. [Disconnect it](#disconnect-a-line) there first. |
| "telephony create outcome is unknown" from `azd deploy` | Either another agent answers the number: [disconnect it](#disconnect-a-line) there first. Or Twilio doesn't accept the connection's Account SID and token: [create it again](#if-the-portal-doesnt-offer-twilio), with `--force` at the end of the `azd` command. |
| `azd deploy` stops because the number belongs to another agent | Each scenario has an agent of its own, and the first one in `scenarios/ACTIVE` answers the phone. [How to go on](customization.md#when-the-number-belongs-to-another-agent). |
| The assistant answers, but can't look anything up | Its tools fail. [What to do](operations.md#tools-fail). |
| The assistant can't take the code | `TELEPHONY_PROVIDER` isn't set, so it has no keypad tool. Set the three values and run `azd up`. |
| `azd deploy` says that a binding is different | azd adds missing lines, but never changes one. Disconnect the number, then run `azd deploy` again. |
| `azd deploy` stops because of `TRANSFER_TO` | It needs Teams Phone. Clear it with `azd env set TRANSFER_TO ""`. |

Foundry keeps a record of every call, even when it ended before anyone spoke. The Learn page shows [how to read
it](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels#inspect-call-records-and-conversations).

## Disconnect a line

1. In the Foundry portal, open the agent's **Channels**. Open the number's menu and select **Disconnect number**.
2. Clear the settings, or the next deployment connects it again:

   ```bash
   azd env set TELEPHONY_PROVIDER ""
   azd env set TELEPHONY_IDENTIFIER ""
   azd env set TELEPHONY_CONNECTION ""
   azd env set TRANSFER_TO ""
   azd up
   ```

3. Clean up at the provider. For Twilio, put back the voice URL and status callback that you wrote down. For Teams
   Phone, delete the Event Grid subscription for incoming calls. The number, the resource account, the Communication
   Services resource and the app registration stay until their owner deletes them.
4. The Twilio connection in your Foundry project still holds the account's token. If no other number uses it, delete it
   with `azd ai connection delete twilio`.

Do this before you delete the agent, because Foundry doesn't promise to release the number with it. When you [take the
deployment down](deployment.md#take-it-down), a script offers to do step 1 for you.
