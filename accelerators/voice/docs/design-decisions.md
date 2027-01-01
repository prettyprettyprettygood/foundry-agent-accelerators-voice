# Design decisions

This page lists what the accelerator decided, and when you should decide differently. The first two sections are about
your calls. Read those even if you keep everything else.

## Which calls to start with

Start with one kind of call, and pick it together with the people who take these calls today. Look at the last fifty of
each kind. A good first one has most of these:

| What to look for | Why |
|---|---|
| Many callers want the same thing | You soon have enough calls to judge the result. |
| The written policy gives the answer in most of them | Whatever it leaves open goes to a person. If that happens in every second call, callers only wait longer. |
| A mistake can be put right | An order can be placed again, and an account can be locked again. Money that was paid out is hard to get back. |
| You know how these calls go today | Without today's waiting time, length and repeat calls, nobody can say later whether it got better. |
| Somebody is there to take over | The assistant offers a person whenever it can't go on. Without one, there are only callbacks. |

Of the four scenarios, unlocking an account in the [IT service desk](../scenarios/it-service-desk/README.md) and
cancelling an order that isn't packed in [retail](../scenarios/retail-orders/README.md) are good first ones. Complaints,
contract cancellations, fraud and callers in distress aren't. Leave those to people.

## Give it more to do, one step at a time

| Step | How | Go on when |
|---|---|---|
| **1. People approve every change.** The assistant answers, looks things up and prepares. | On the supervisor page, turn off **Ava makes changes**. | Associates approve nearly everything the way it was prepared. |
| **2. It makes small changes itself**, in web calls. | Turn that back on, with low limits. | Nobody had to undo a change, and callers don't call again about the same thing. |
| **3. It may do more.** | Raise the limits, one action at a time. | The same is true for the larger amounts. |
| **4. It takes phone calls.** | [Connect a line](telephony.md), and have an associate approve what's risky. | |

If your customers only call by phone, start there, with step 1. The first three steps don't need a deployment, and a
supervisor can go back one at any moment. What the scenario always keeps for people, and the highest limits, are in its
[`pack.json`](../scenarios/README.md#packjson).

An associate who doesn't agree with a prepared change discards it and makes the right one. "Proposed changes" in the
[workbook](operations.md#where-to-look) shows how often that happens: these are the ones that an associate declined.

## The conversation

| Decision | Here | When to choose differently |
|---|---|---|
| **1. Who leads the conversation** | A Foundry voice agent. Its model, voice, greeting, turn-taking and tools are in [one definition](../src/agent/voice-agent.yaml), and Foundry runs it. | If your code has to lead every turn, for example because the order of the questions is prescribed. Foundry can keep the speech and [get each answer from your code](https://learn.microsoft.com/azure/foundry/how-to/voice-first-with-hosted-agent). The checks in the API stay the same. |
| **2. The model** | `gpt-realtime-2.1`. It hears the caller directly, which leaves fewer steps before the answer than a text model between speech recognition and a voice. We haven't compared the two. | A smaller model if your test calls still pass with it. A text model if you need a language or a voice that this one doesn't have, or if you want to check each step on its own when something goes wrong. See [Use another model](customization.md#use-another-model). |
| **3. One set of instructions** | The whole call uses the same instructions and nine tools, because these calls are short. | If your calls split into separate paths, or the instructions grow until the model mixes up the steps, [split the call into stages](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-subagents) (in preview). Every change of stage adds a wait. A task that takes long can go to a separate text agent, while the voice agent keeps talking. Neither replaces the checks in the API. |
| **4. How sound travels in web calls** | Through the API, for [four reasons](architecture.md#a-call-in-the-browser). | [WebRTC](https://learn.microsoft.com/azure/foundry/agents/how-to/connect-voice-agent-webrtc) copes better with bad connections. The sound then goes straight to Foundry. The API doesn't hear the caller's yes any more, and an associate can't join the call, so treat these calls like phone calls that Foundry answers. |
| **5. The phone line** | With Twilio, [the sound goes through the API](#how-phone-calls-get-here), so that supervisors can read along and associates can join, as on the web page. With Teams Phone, Foundry answers. | Let Foundry answer a Twilio number too if you have more calls at once than one replica can carry, or if you don't want to run anything in between. That's [what Microsoft recommends for call centers](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live-telephony). If your numbers are with somebody else, [send the calls to Twilio over SIP](telephony.md#calls-from-another-phone-system), or carry the sound with Azure Communication Services, as [another accelerator](https://github.com/Azure-Samples/call-center-voice-agent-accelerator) does. |

### How long callers wait

The target is 1.5 seconds for a typical answer and 3 seconds for 95 of 100. That's the **reply time**: from the moment
the assistant notices that the caller has finished to the first sound of its answer. [Live test
runs](evaluation.md#what-is-measured) fail if they miss it, the [admin page](operations.md#the-admin-page) shows it for
every call, and [an alert](operations.md#answers-are-slow) watches it.

| What happens | How long it took in our test deployment | What it depends on |
|---|---|---|
| The assistant listens to some silence, to be sure that the caller has finished. This isn't part of the reply time. | 0.6 seconds | `silenceDurationMs` in [`voice-agent.yaml`](../src/agent/voice-agent.yaml). With less, it interrupts people who think while they speak. |
| The model starts to answer, and the voice to speak. | Typically 1.2 to 1.3 seconds when callers type, and 1.2 to 1.4 when they speak. 95 of 100 answers came within 1.9 to 2.6 seconds. | The model, and how far away it is |
| A tool looks something up or makes a change. | Typically 0.05 to 0.2 seconds, and 95 of 100 times under 0.9 | The API and its storage, or [your own system](customization.md#connect-your-own-system) |

A tool comes on top, and so does the answer that the model gives afterwards. Before a tool that takes a moment, the
assistant says "Let me check.", so the caller hears something within the reply time and then waits once more.

The slow answers are mostly those where the model uses a tool before it says a word. That's about every second answer:
before some tools, such as a handoff, it's supposed to say nothing, and before others it sometimes forgets its "Let me
check." These answers typically took 1.6 seconds, and 95 of 100 came within 2.8. All others typically took 0.9 seconds,
and 95 of 100 came within 1.8.

A spoken account number is such a case. The assistant first gets the digits from the transcript, with
`digit_recognition`, because a wrong digit would cost the caller a lot more time. An answer that starts with this check
typically took 1.7 seconds, and 9 of 10 came within 3, because the model often thinks for a second before it. It left
the check out for 54 of the 288 account numbers in our spoken test calls, and had heard all 54 right.

How much the model thinks is a setting, `reasoning.effort`. We leave it at its default, `low`, which [OpenAI recommends
for customer support](https://developers.openai.com/api/docs/guides/voice-prompting#set-reasoning-effort). We compared
it with `minimal` in more than 25 short calls each. The first answer came 0.2 to 0.8 seconds sooner, but the one after a
spoken account number 0.2 to 0.8 seconds later. Telling the model to check the number without thinking first didn't get
rid of the slow answers either.

### How phone calls get here

Twilio [streams the sound of a call](https://www.twilio.com/docs/voice/media-streams) to the API over a WebSocket. From
there on, it's the same as a call from the web page. We looked at four other ways:

- **Foundry answers the number.** That's the shortest way, and you can [still choose
  it](telephony.md#twilio-through-foundry). But the API only gets the tool calls. Foundry's own API lists the calls that
  are going on, and can end or transfer them. It doesn't let anybody follow or join one.
- **The phone system calls Foundry [over
  SIP](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels-sip)**, in preview. The
  same is true there.
- **A Twilio conference**, with the caller, the assistant and the associate in it. The API would need the credentials of
  your Twilio account, and the live text a transcription that costs extra.
- **The API answers SIP calls itself.** Their sound comes over UDP, and Container Apps [only takes HTTP and
  TCP](https://learn.microsoft.com/azure/container-apps/ingress-overview#protocol-types) from outside.

The API needs no secret from Twilio for this. The [address that you give
Twilio](telephony.md#twilio-through-the-api) contains a password, and the API only keeps its hash.

### When the caller interrupts

The assistant stops talking at once, but a tool that is already running goes on to its end. If it stopped halfway,
something could be half done, such as an order that is cancelled without an entry in the audit trail. The assistant gets
the result as usual and says what came of it in its next answer. A change can't start by accident this way, because it
needs the caller's yes first.

If you add a tool that only looks something up and takes many seconds, stopping it may be better. The API doesn't do
that today.

### When both have said goodbye

On calls that go through the API, the API hangs up: two seconds after the caller has answered the assistant's goodbye,
or after four seconds of silence. The model doesn't get to say anything to that. When hanging up was its own job, it did
so in only about half of our test calls. In the others, it said goodbye again, talked about hanging up, or asked for an
associate, and some callers who were done got one.

Everything else keeps the call open: a word that isn't part of a goodbye, a typed line, the code, or the button for a
person. The same goes for "Sure, thanks" when the assistant has just asked whether they want an associate. Whoever says
"Sorry, what did you say?" hears the goodbye again first.

When Foundry answers the phone, only the model can hang up, with Foundry's `end_conversation`. Three things went wrong
with that in our tests:

- When we told it to hang up in the same answer as its goodbye, it left out the goodbye in 22 of 24 calls.
- It often hung up too early. The caller's "bye" stops that, the model thinks that it's done, and the line stays open.
- It only gets another turn when the caller speaks or a tool has answered. So whoever said nothing more had to hang up
  themselves.

So now it calls a tool of ours right after its goodbye, `wait_after_goodbye`. The API turns that down until the call is
wrapped up. Then it takes its time: the answer comes eight seconds after the wrap-up, or five if the caller has already
said bye. Callers whom somebody will call back hear that first, so they get two seconds more. That answer gives the
model the turn in which it hangs up.

We tried this in 372 calls over Foundry's line, with recorded callers. The assistant left out its goodbye in one of
them. In another, it only said it after the wait, and then forgot to hang up. 266 callers were done, and for 262 of them
the line closed by itself: about four seconds after the goodbye if they had said "bye" too, and about seven if they said
nothing. The other 106 had one more question. All but one got an answer, but for five of them the line closed right
after it.

Two things can still go wrong there. When the caller says something at the very moment the line closes, Foundry keeps it
open, sometimes until they hang up. And when they interrupt an answer to say that this is all, the model sometimes gives
that answer again before its goodbye. Then the goodbye can be cut short, or the model forgets the tool, and the line
stays open.

## Who decides

| Decision | Here | When to choose differently |
|---|---|---|
| **6. Where the rules are** | In code, in the API. They decide when a change is proposed, and again right before it. | If your own system already knows what is allowed, let it say so in a field of the record, and have the rule read that field. Never move a rule into the instructions. |
| **7. Who words the question** | The API. The assistant reads its sentence out word for word, and that's what the caller agrees to. | Keep this one. If the model finds its own words, nobody knows later what the caller said yes to. |
| **8. Proof that the caller agreed** | In calls that go through it, the API checks that the whole sentence was read out and that the answer was a clear yes, in English. When Foundry answers the phone, or a phone caller speaks another language, it has to believe the assistant. Risky changes wait for an associate in every phone call. | If a change needs better proof, have the caller confirm it a second way, such as with a link in a text message or in your app. |
| **9. Proof of who is calling** | An account number and a six-digit code. It's typed, so that the model doesn't get it. | People who are signed in on your website don't need a code. Pass on who they are when the call starts. Don't rely on the caller's number, which can be faked, or on the voice, which can be copied. |
| **10. Who takes over** | An associate joins the call, at the desk or [on their phone](forwarding.md). When Foundry answers the phone, nobody can join, but it can [transfer the caller](telephony.md#transfer-callers-to-a-person). In all other cases, somebody calls back. The assistant leaves the call when an associate joins. It doesn't introduce the caller or suggest answers: the desk shows the request, and what was said if the call goes through the API. | If your associates already work with contact center software, create its tasks in [`handoff.py`](../src/api/core/handoff.py) in place of the tickets here. Some of it has an assistant for associates, too. |
| **11. How a phone gets the caller** | [The phone rings](associate-phones.md) while the assistant stays with the caller, and whoever picks up has the ticket. Nobody waits on hold, and a busy phone changes nothing. On [an ordinary phone number](forwarding.md) they also have to press 1, because a mailbox picks up too. | If your contact center has to own every call from the first second, let it answer the phone and pass callers on to the assistant's number. |
| **12. Who can make an exception** | Associates decide what policy leaves to people. Against policy, only a supervisor can decide, and has to write down why. | If you have more levels, such as a second person for large amounts, add them in [`desk.py`](../src/api/core/desk.py). |

## Data and releases

| Decision | Here | When to choose differently |
|---|---|---|
| **13. Policy** | A few files in the scenario, searched inside the API. Each rule names its section, and allows nothing when that section isn't in force. | For hundreds of pages, [ask your own index](customization.md#change-the-policy), such as Azure AI Search. Keep the sections that rules refer to in the scenario. |
| **14. What is kept** | The audit trail, for 30 days, with short parts of what was said, such as the answer to a read-back. The app keeps no recording and no transcript. Foundry's traces do contain what was said, for 90 days. | If that's too long, or too many people can read it, [change it](privacy.md#traces). Transcripts next to the decisions help you find out why calls go wrong. [Tell callers first](privacy.md#transcripts-and-recordings). |
| **15. What the next call knows** | What a verified customer [called about before](privacy.md#earlier-calls), from the calls that are kept anyway. Nobody has a profile, and once a call is deleted, no other call knows about it. | If the assistant should know lasting preferences, keep them in the customer's record in your own system, where people can see and correct them. Foundry's [memory](https://learn.microsoft.com/azure/foundry/agents/concepts/what-is-memory) (in preview) has a model pick out what is worth keeping. With one scope for each person, a store has room for 100 of them, which suits a few regular users better than a call center. |
| **16. Where live calls are kept** | In the memory of one replica. Everything that has to survive is in storage. | When you need [more than one replica](production-readiness.md#more-than-one-replica). |
| **17. Several scenarios in one deployment** | They share the address, the sign-in, the roles and the lines. Each has its own agent, customers, limits and desk, at its own path. With Twilio, each can have its own number. A number that Foundry answers belongs to the first one. | If different people look after them, or one mustn't slow down the other, deploy a [second environment](deployment.md#more-than-one-environment): a role counts in all scenarios of a deployment. Passing a caller from one scenario to another isn't built. |
| **18. What is released together** | Instructions, rules and pages, from one folder. So the assistant never promises what the API doesn't know. | You can try out wording in the Foundry portal, in a test environment. Copy what works into the scenario, because the next deployment replaces the agent. |
| **19. Where the numbers come from** | From the traces that Foundry writes anyway. The admin page counts them when somebody opens it, for up to 30 days, and keeps no copy. | To compare months, or several call centers, build a report on the same data, for example with [Power BI](https://learn.microsoft.com/azure/azure-monitor/logs/log-powerbi). |
| **20. How callers felt** | Nobody asks them. If you turn it on, a model [reads the calls](evaluation.md#score-real-calls) and gives each a score, which a supervisor can overrule. | What callers say themselves counts for more. Ask some of them afterwards, for example with a question by text message, and compare. |

## Further reading

- [Best practices for voice
  agents](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-best-practice), from latency and
  turn-taking to handing over to a person
- [Voice agents compared with your own app on Voice
  Live](https://learn.microsoft.com/azure/foundry/agents/how-to/migrate-from-voice-live#compare-the-two-approaches)
- [Writing instructions for voice
  agents](https://learn.microsoft.com/azure/foundry/agents/how-to/optimize-voice-agent-instructions)
