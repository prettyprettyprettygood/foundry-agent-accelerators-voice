# Call forwarding

When a caller needs a person, the app can call your associates on their own phones, mobile or landline. They need no
app, and nobody has to be at the desk. Whoever presses 1 gets the caller.

The app makes these calls through your Twilio account. It does that for callers on the web page, and for phone calls
that [come through the API](telephony.md#twilio-through-the-api). If Foundry answers the phone, the assistant can
[transfer the call or arrange a callback](telephony.md#transfer-callers-to-a-person) instead. For an app such as
Linphone, for desk phones and for contact centers, see [phones for associates](associate-phones.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/forwarding-dark.png">
  <img alt="The part Call forwarding of the admin page, with three phones in the order in which they ring. Adele Vance's rings for returns and orders, and works: she pressed 1 at the last call. Diego Siciliani's rings for every queue. At the last call it was busy, or he declined. Megan Bowen's is turned off. Each has buttons to test, edit and remove it." src="media/forwarding-light.png" width="382">
</picture>

## What happens

1. The caller asks for a person, or a policy requires one. The assistant says that it's getting somebody, and stays with
   the caller.
2. The first phone on the list rings. It shows your Twilio number.
3. Whoever picks up hears who's waiting: "Adventure Works has a caller waiting. Customer care: Caller asked for a
   person. Press 1 to take the call, or 2 to hear more about it." After a 2, they hear the assistant's summary.
4. They press 1. The assistant leaves, and the two people talk.
5. If nobody presses 1, the next phone rings. A mailbox can't press 1, so no caller ends up in one.
6. After the last phone, the assistant asks the caller whether we should call them back, or whether they'd rather wait.
   Half a minute later, the phones ring once more.

Meanwhile somebody at the desk can still take the call, and then the phone stops ringing. The desk and the supervisor
page show whose phone it is. Supervisors can read along until somebody picks up. From then on they see who has the call,
but not what's said, because no model listens to two people.

## Set it up

You need a Twilio account with a number that can make voice calls. A trial account isn't enough: Twilio [doesn't let it
stream the sound of a call](https://www.twilio.com/docs/usage/trials/try-out-voice).

1. Create an API key that can only start and end calls. In the [Twilio Console](https://1console.twilio.com), open
   **Settings** > **Account settings** > **API keys & auth tokens**, choose the region United States, and select
   **Create API key**. The type is **Restricted**. Under **Permissions**, it needs two: to create calls and to update
   calls. In [Twilio's list](https://www.twilio.com/docs/iam/api-keys/restricted-api-keys) for Voice, they're named
   `/twilio/voice/calls/create` and `/twilio/voice/calls/update`. Twilio shows the key's secret only once.
2. Tell azd about the key, and deploy:

   ```bash
   azd env set TWILIO_ACCOUNT_SID "<the account, AC…>"
   azd env set TWILIO_API_KEY_SID "<the key, SK…>"
   azd env set-secret TWILIO_API_KEY_SECRET
   azd up
   ```

   The third command asks where to keep the secret. Choose to create a new secret in a new key vault, and put the vault
   into the resource group of the app, so that it's deleted with the rest. Then paste the secret. The azd environment
   only gets its address.
3. As an admin, open `/admin#forwarding`. That's the part **Call forwarding** of the admin page. Select **Add a
   number**, and enter the name and the number, with a plus and the country code. Ask the person first, because their
   phone can ring at any hour.
4. Select **Test**, pick up, and press 1. The list then says "Works".
5. Call the assistant from the web page or from another phone, and ask for a person.

Your associates see the number in `TELEPHONY_IDENTIFIER`, because it's the one that callers know. If that isn't set, or
you'd like another one, set `TWILIO_NUMBER` to a number of your Twilio account, such as `+14255550100`. They should save
it as a contact. Many phones silence calls from unknown numbers.

For numbers in other countries, Twilio needs your permission first. In its Console, open **Communications** > **Voice**
> **Settings** > [**Geo permissions**](https://help.twilio.com/articles/55716436867739). Only allow the countries that
you need, so that nobody can run up a bill with calls to others.

This only works in Azure, because Twilio has to reach the app.

## Whose phone rings

- **One after the other, from the top of the list.** **Move up** changes the order. If you have [a phone for
  everybody](associate-phones.md#two-ways-to-use-it), that one rings first.
- **Those for the caller's queue.** A number can be for some queues or for all of them. The queues are in the scenario's
  `pack.json`. With several scenarios, each has its own list. The [assistant page](operations.md#the-assistant-page)
  shows whose phones ring for which queue.
- **For 20 seconds.** `SIP_RING_SECONDS` changes that, for all phones. Twilio can add up to five seconds.
- **At most twice for the same caller.** After that, the caller can wait for the desk. When ten minutes are over, they
  hear that we'll call them back, if there's a number for that.
- **Nobody who's already on a call from us.** A second caller goes to the next phone, and this one gets another chance
  later.
- **Nobody whose phone keeps ringing for nothing.** When a number has rung ten times within an hour and nobody has
  pressed 1, it pauses until that hour is over, and the list says "Paused". So a stranger can't make it ring all night.
  A test call in which somebody presses 1 ends the pause.
- **Not the phone that the caller is using.** So for a test, call from another one.
- **Nobody who's turned off.** The app knows no working hours. The switch next to each name decides, and supervisors can
  use it too.

Callers who type instead of talking aren't connected to a phone, because whoever picks up couldn't read what they write.
They wait for the desk.

## After the call

The ticket has the name of whoever pressed 1. When the two hang up, it closes as "Answered on the phone". If one of the
caller's requests still needs a person's decision, such as a return above the limit, it waits under **To call back**
instead, and says who talked with the caller.

To read the conversation with the assistant, or to approve a request during the call, open the ticket at the desk and
select **I picked up**. From then on it's yours, and you finish it as always.

## Good to know

- **Only admins see the numbers.** Supervisors and associates see the names, and callers learn the name of the person
  who takes their call. The assistant doesn't get the list and can't choose whom we call. So nobody can talk it into
  calling an expensive number.
- **The announcement doesn't say who the caller is**, because a mailbox may record it. The summary after a 2 can have
  details of the conversation, but long numbers are left out.
- **Twilio carries the conversation**, and lists each call with both numbers in its log. [Tell your
  callers](privacy.md#what-callers-are-told) that a call can go through a phone service.
- **A mobile phone that loses its signal** looks to us as if the person had hung up. So the call is over, and the caller
  has to call again. If only the connection between Twilio and the app breaks, the caller stays on the line, and the
  phones ring again.
- **A phone can't pass the caller on.** Keys do nothing once the two people talk.
- **An update of the app ends these calls**, like all calls from the web page. Somebody who called by phone hears that
  we have to start again, and gets the assistant.
- **It costs money at Twilio**: in the US, about 2 cents for each minute on an associate's phone, on top of what the
  caller's line costs. Calls that nobody answers are free, but a mailbox that answers costs a minute. See
  [cost](cost.md#what-a-call-costs).

## What we've tried

So far, a script has played Twilio's part: its API, the associates' phones with their keys, mailboxes, busy lines and
broken connections. With that script, we've tried it in Azure with the real assistant, for callers on the phone and in a
browser. Somebody took the call, or nobody did and the caller chose the callback or went on waiting. The desk was faster
than the phone, or the caller hung up while it rang.

We haven't called a real phone this way yet. So use **Test** for every number, and make a few calls before you rely on
it.

## When a phone doesn't ring

After each call, the list on the admin page says how it went:

| What it says | Why, and what to do |
|---|---|
| "Twilio doesn't accept the app's API key, or the key may not make calls." | One of the three values is wrong, somebody has deleted the key, or it lacks a permission. Compare them with [step 1](#set-it-up), set them again, and run `azd up`. |
| "Your Twilio account may not call this country yet." | Allow it under [Geo permissions](#set-it-up). |
| "Calls have to come from a number of your Twilio account, and TWILIO_NUMBER isn't one." | The number that associates see has to belong to the account in `TWILIO_ACCOUNT_SID`. |
| "The number can't be called. Is it right?" | Usually there's a digit missing or the country code is wrong. |
| "It was busy, or they declined the call." | For Twilio, both are the same. |
| "Nobody picked up." | If the phone didn't ring at all, it was off, without signal, or set to silence unknown callers. |
| "Somebody picked up, or a mailbox, but nobody pressed 1." | Ask them. If it was the mailbox, lower `SIP_RING_SECONDS`, so that the next phone gets its turn sooner. |
| "The app couldn't reach Twilio, or Twilio couldn't reach the app." | [The app's log](operations.md#where-to-look) says which of the two. |
| "Twilio turned the call down with error …" | The link next to it leads to Twilio's explanation. |

And when that doesn't explain it:

| What you see | Why, and what to do |
|---|---|
| The admin page says that the app needs an API key | The three `TWILIO_…` values aren't set, or `azd up` hasn't run since. |
| **Test** works, but the phone doesn't ring for a caller | They typed instead of talking, they called from that phone, or it's turned off, for another queue, or on another call from us. |
| The list says "Paused" | The phone has rung ten times within an hour, and nobody pressed 1. Ask its owner why. Then select **Test** and have them press 1, or wait until the hour is over. |
| They pick up and hear nothing | Twilio didn't get a connection to the app. Its Console says why, under **Workbench** > **Debugger**. |

## Turn it off

To pause it, turn off the phones in the list. To end it, first remove them there, because the list stays in the app's
storage. Then run:

```bash
azd env set TWILIO_ACCOUNT_SID ""
azd env set TWILIO_API_KEY_SID ""
azd env set TWILIO_API_KEY_SECRET ""
azd env set TWILIO_NUMBER ""
azd up
```

Delete the API key at Twilio. If azd created a key vault for the secret, delete it there too.
