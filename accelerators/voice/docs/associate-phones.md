# Phones for associates

Associates can talk to callers on a phone instead of in the browser: with an app such as
[Linphone](https://www.linphone.org), on a desk phone, or through the queue of your contact center. Any phone or phone
system that makes encrypted SIP calls will do. To call people on an ordinary phone number, such as their mobile's, use
[call forwarding](forwarding.md).

The phone rings while the assistant is still with the caller. Whoever picks up gets the ticket, and the two people talk.
If nobody picks up, nothing changes for the caller, and an associate can still take the call at the desk.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/phone-dark.png">
  <img alt="The associate desk while Kim's phone rings. In the header, Use my phone is on. Morgan's ticket has the tag Ringing your phone, and a button stops that. In the middle it says that Ava stays with the caller until Kim picks up. On the right are the return that waits for approval, Morgan's orders, an earlier call and the policy." src="media/phone-light.png" width="100%">
</picture>

This works for every call that goes through the API: from the browser, or [by phone from
Twilio](telephony.md#twilio-through-the-api). If Foundry answers the phone, the API isn't in between. Then there's a
[transfer or a callback](telephony.md#transfer-callers-to-a-person) instead.

## Two ways to use it

| | Somebody's own phone | One phone for everybody |
|---|---|---|
| It rings when | an associate takes a call at the desk | a caller needs a person, even if nobody is at the desk |
| Good for | people who would rather talk on their phone | a contact center's queue, or a small team that shares a phone |
| Who has the ticket | the associate | "Phone line", until somebody selects **I picked up** at the desk |
| When the call is over | the associate finishes the ticket, as always | whoever answered finishes it. Until they do, it waits under **To call back** |
| How to turn it on | **Use my phone** at the desk | `SIP_RING_ADDRESS` |

Both work at the same time. The first one who answers gets the caller, and the other phone stops ringing. If you also
have [numbers to call](forwarding.md#whose-phone-rings), they ring when nobody has answered the phone for everybody.

Music and voicemail answer a phone too, and the desk can't tell how such a call went. That's why a ticket from the phone
for everybody stays open until somebody finishes it. If there's no number to call back, it closes when the call ends: as
"Answered on the phone", or as "Caller left" if the connection broke.

## Try it with Linphone

Linphone is a free app for computers and mobile phones, and it comes with a free phone service. You need two accounts
there, one for the call center and one for your phone. Linphone's [terms](https://www.linphone.org/en/terms-of-use/)
want each account to be used by one person only, and promise no particular quality. So this is a way to try it yourself.
A team needs [its own phone system](#connect-your-phone-system), and can use the app with that.

1. [Create the two accounts](https://subscribe.linphone.org/register/email), for example `kims-call-center` and
   `kim-akers`.
2. [Install Linphone](https://www.linphone.org/en/getting-started/) and sign in as `kim-akers`.
3. Tell azd about the other account, and deploy:

   ```bash
   azd env set SIP_ACCOUNT "kims-call-center@sip.linphone.org"
   azd env set-secret SIP_PASSWORD
   azd up
   ```

   The second command asks for the password and saves it in a key vault. It can create one for you. The azd environment
   only gets the address of the secret.
4. At the desk, select **Use my phone** and enter `kim-akers@sip.linphone.org`.
5. Call as a customer in another tab, and ask for a person.
6. Back at the desk, select **Take this call**. Your phone rings and shows "Adventure Works: Caller asked for a person".
   Until you pick up, the assistant stays with the caller.

During the call, the desk shows the ticket and what the caller types. **Talk here instead** brings the call back to the
browser, and **Move to my phone** does the opposite. If you hang up, the call ends, and the ticket waits for you to
finish it.

To have the phone ring for every caller who needs a person, without anybody at the desk:

```bash
azd env set SIP_RING_ADDRESS "kim-akers@sip.linphone.org"
azd up
```

## Connect your phone system

The call center signs in to your phone system, session border controller or contact center like a phone, with an account
of its own. It only makes calls, so it doesn't register and needs no open port. The other side has to offer this:

| What | Details |
|---|---|
| An address | The domain in `SIP_ACCOUNT`, on port 5061. For another port, add it: `callcenter@sip.example.com:5071`. It has to be reachable from the internet, or from the network that you connect the app to. |
| Open ports | That one for TCP, and for UDP the ones that your system uses for sound. |
| Encrypted signaling | TLS, with a certificate for that domain. If your own authority issued it, add its certificate to the container image, and set `SIP_CA_FILE` to that file in the `Dockerfile`. |
| Encrypted sound | SRTP, with the keys in the SIP messages (SDES). |
| A sign-in | A user name with a password. Or your system knows the call center by its IP address: Azure can change that, so give the app [a fixed one](#a-fixed-ip-address). |
| A codec | Opus, G.722 or G.711. The first two sound better. |
| Symmetric RTP | The system sends the sound back to where ours comes from, because the app is behind Azure's address translation. Some systems call this media latching, or a setting for NAT. |

Then set `SIP_ACCOUNT` and `SIP_PASSWORD` as above. If the associates' phones are at another domain, list it in
`SIP_DOMAINS`.

If the name of a phone is its extension, as in `4021@pbx.example.com`, set `SIP_EXTENSION_DIGITS` to the number of
digits. And don't let the call center's account call anything outside your company, because short numbers can be
expensive too.

### Twilio

This is about SIP phones. Twilio can also bring you [the calls of your customers](telephony.md#twilio-through-the-api),
and [call your associates](forwarding.md) on their mobile phones and landlines.

If you have a Twilio account, one of its [SIP domains](https://www.twilio.com/docs/voice/api/sending-sip) can connect
the call center with your phones. We haven't tried this yet. These steps come from Twilio's documentation:

1. Create a SIP domain, such as `example.sip.twilio.com`, with a list of names and passwords: one for the call center,
   and one for each phone.
2. Turn on [Secure Media](https://www.twilio.com/docs/voice/api/secure-media), because our calls are always encrypted,
   and [SIP registration](https://www.twilio.com/docs/voice/api/sip-registration), so that phones can sign in.
3. Create a [TwiML Bin](https://www.twilio.com/docs/serverless/twiml-bins/getting-started) with this text, and have the
   domain answer calls with it. `{{To}}` is the address that was called, so everybody's own phone rings:

   ```xml
   <Response>
     <Dial answerOnBridge="true">
       <Sip>{{To}};secure=true</Sip>
     </Dial>
   </Response>
   ```

4. Set `SIP_ACCOUNT` to `callcenter@example.sip.twilio.com`.

[`answerOnBridge`](https://www.twilio.com/docs/voice/twiml/dial#answeronbridge) is important. Without it, Twilio answers
before the associate does, and the assistant leaves the caller too early.

Twilio closes the connection for signaling while people still talk, and then it can't tell us that the associate hangs
up. So the call center opens it again as soon as nobody speaks for half a second. For that, it has to put the phone on
hold for a moment.

### A contact center's queue

Set `SIP_RING_ADDRESS` to the address of the queue. Your contact center then decides who gets the caller, by its own
rules and with its own reports. Each call has headers for that:

| Header | Example | What it's good for |
|---|---|---|
| `X-Ticket` | `T-4K7M2P` | Opens the ticket on the screen of whoever picks up: `https://<address>/desk?ticket=T-4K7M2P` |
| `X-Scenario` | `card-services` | Which business it is. With several scenarios, it's a part of the address: `https://<address>/card-services/desk?ticket=…` |
| `X-Queue`, `X-Reason` | `disputes`, `caller_request` | Sends the caller to the right team. The queues are in the scenario's `pack.json`. So are some of the reasons, and the ones that every scenario has are in [`pack.py`](../src/api/core/pack.py). |
| `X-Verified` | `yes` or `no` | Whether the caller has proved who they are |
| `X-Intent` | `start_return` | The last change that the caller asked for |
| `X-Language` | `es-US` | Only there if the call goes on in [another language](customization.md#other-languages) |
| `X-Call-Id` | `261230-4K7M2P` | The call in our records and on the supervisor page |
| `User-to-User` | the ticket's number, as hex | The same as `X-Ticket`, for systems that only pass on the [standard header](https://www.rfc-editor.org/rfc/rfc7433) |

If the call came [from another phone system](telephony.md#calls-from-another-phone-system) that sent headers of its own,
it gets them back. Then `User-to-User` and `X-Route` are what it sent, and `X-Original-Call-Id` is its number for the
call. `X-Intent` and `X-Language` are also what it sent, unless the call itself has shown something else.

The headers don't say who is calling, or what was said. That's on the ticket, which only opens for associates who sign
in.

If nobody answers, the phone rings again after 30 seconds, for as long as the caller waits. It doesn't if somebody
declines the call.

The assistant leaves as soon as something answers, and that can be the queue itself. If yours picks up and plays music,
the caller waits there, and nobody helps them in the meantime. So let the queue ring until a person picks up, if it can
do that.

If your contact center keeps its own record of every caller, also of those who hang up during the music, nobody has to
finish these tickets at the desk. This closes them as soon as one of the two hangs up. If the connection breaks,
somebody still has to call back.

```bash
azd env set SIP_RING_CLOSES_TICKETS true
azd up
```

### A fixed IP address

Azure can change the address that the app's calls come from. With
[`ENABLE_PRIVATE_NETWORKING`](security.md#private-networking), the app is in a network of yours. Put a [NAT
gateway](https://learn.microsoft.com/azure/container-apps/custom-virtual-networks#azure-nat-gateway-integration) on its
subnet, and its calls always come from the gateway's address.

## What we've tried

In December 2026, the call center rang a real Linphone many times, version 5.2 for computers. In between was a SIP
server of ours with [Flexisip](https://github.com/BelledonneCommunications/flexisip), the software behind Linphone's own
service.

| | Tried | Not tried |
|---|---|---|
| Phones | Linphone, with its encryption set to none, SRTP and ZRTP. It only turns our calls down when ZRTP is mandatory | Other apps, desk phones, and a mobile phone whose app is asleep |
| Phone systems | Flexisip, with TLS and a relay for the sound | Linphone's own service, [Twilio](#twilio), other phone systems, and contact centers |
| Calls | Picking up, declining, not answering, hold, and hanging up on either side | |
| The server closes the connection | The call went on, after 0.6 seconds without sound. When somebody hung up in the few seconds before we were connected again, the call center only noticed after 30 seconds | |
| The server restarts | The call was lost, because Linphone only signs in again after a minute. The call center noticed after 35 to 41 seconds | |
| From Azure | Both ways to use it, with callers and associates in real browsers, and a call of seven minutes. The app and the SIP server were in one private network | A whole call over the internet. We checked what it needs: the app reached Linphone's service, a connection there survived six minutes of silence, and packets sent over UDP were answered |

## Good to know

- **Voicemail picks up too.** Then the caller talks to a machine. Set `SIP_RING_SECONDS` to less than the time after
  which your phones go to voicemail.
- **The phone service hears the conversation.** The sound is encrypted on its way, but the service is one end of that.
  Use one that you'd trust with your customers' calls, and [tell them](privacy.md#what-callers-are-told) if it records.
- **It doesn't learn who is calling.** The phone shows your company's name and the reason. The
  [headers](#a-contact-centers-queue) add what kind of request it is, and never a name or a number.
- **Associates can't have it call any number they like.** They enter a name at one of your domains, such as
  `kim@sip.example.com`. A number only works with [`SIP_EXTENSION_DIGITS`](#connect-your-phone-system), and only if it
  has exactly that many digits.
- **The person who takes the call answers for it**, also when they enter the address of a colleague's phone. The audit
  trail has their name, and never the phone's address.
- **A phone can't pass the caller on.** The call center ignores a transfer. Use **Put back** at the desk, and somebody
  else takes the ticket.
- **An update of the app ends these calls**, like all calls from the web page. Somebody who called by phone hears that
  we have to start again, and gets the assistant.
- **A restart of your phone system can end them too**, but nobody waits in silence for long. The call center asks for
  the phone until it answers. After about 30 seconds without sound from it, the associate goes on at the desk, or the
  shared phone rings again.

It costs nothing in Azure, because it runs in the container that's already there. Your phone service may charge for
calls.

## When a phone doesn't ring

| What you see | Why, and what to do |
|---|---|
| There's no **Use my phone** at the desk | `SIP_ACCOUNT` isn't set. |
| "Your phone isn't connected. Open its app and try again." | No phone is signed in with this address. On a mobile phone, the app may be asleep. |
| "No phone is signed in with that address. Check the address, and that the app is open." | Some phone systems say the same about a phone that isn't connected and one that doesn't exist. To correct the address, select **Use my phone** twice. |
| "Nobody answered your phone. If it didn't ring, open its app and try again." | It rang for `SIP_RING_SECONDS`, or as long as the phone system allows. On a mobile phone, the app may be asleep: some phone services only tell us that they've tried to wake it. |
| "Your phone didn't ring. Open its app and try again." | The phone service has our call, but no phone reacted. On a mobile phone, the app may be asleep. |
| "Your phone doesn't accept our encryption. Choose SRTP in its settings." | The phone, or the phone system, wants no encryption or another kind, such as only ZRTP. |
| "The phone service turned our call down. The reason is in the app's log." | Usually the password, or the account may not call this address. Set `SIP_PASSWORD` again and run `azd up`. |
| "We can't reach the phone service right now." | The domain, the port or the certificate is wrong, a firewall drops the connection, or the service is down. [The app's log](operations.md#the-api-is-silent) says more. |
| You pick up and hear nothing, and after 30 seconds the call is gone | The phone system sends the sound to the wrong address. It needs symmetric RTP. |

## Turn it off

```bash
azd env set SIP_ACCOUNT ""
azd env set SIP_PASSWORD ""
azd env set SIP_DOMAINS ""
azd env set SIP_RING_ADDRESS ""
azd env set SIP_RING_CLOSES_TICKETS ""
azd env set SIP_EXTENSION_DIGITS ""
azd up
```

If azd created a key vault for the password, delete the secret there.
