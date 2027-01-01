# Transparency FAQ

What this accelerator is for, how it has been tested, and what it gets wrong. Read this before you let real people call.

## What is this accelerator?

A sample call center in which an AI assistant answers first. The assistant is a Microsoft Foundry voice agent. It talks
with the caller, looks up records and policy, and proposes changes. An API checks who is calling and what policy allows,
and only then makes a change. It also checks that the caller agreed, unless Foundry answers the phone or a phone caller
speaks another language. People take over what the assistant can't do or mustn't decide.

You deploy it to your own Azure subscription. The companies, customers and policies that come with it are made up.

## What can it do?

- Answer calls from a web page, or from a phone number through Twilio or Teams Phone.
- Answer questions about policy. Once callers have proven who they are, also about their own records.
- Make small changes that policy allows, after it has read them back and the caller has said yes. Examples are
  cancelling an order, booking an inspection, unlocking an account or locking a card.
- Prepare what goes beyond its limits, and pass the call to an associate who decides.
- Take up an earlier call. Once callers have proven who they are, it knows what they called about before.

The [scenarios](../scenarios/README.md) list what the assistant may do in each of the four.

## Intended uses

- Routine requests that a written policy already decides and that can be put right if something goes wrong, with
  associates who can take over. [Which calls to start with](design-decisions.md#which-calls-to-start-with) helps you
  choose.
- A starting point for customers and partners who build a call center in their own subscription, after their own
  evaluation, security review and responsible AI review.

## Not intended

- Emergency, crisis and medical lines, and any other line where a misunderstanding can hurt someone. The assistant tells
  callers who are in danger to call their emergency number, but it can't be relied on to notice.
- Decisions about somebody's legal status, or their access to credit, insurance, housing, work, health care or benefits.
  The insurance scenario opens claims and books appointments. Whether a claim is paid is up to an adjuster.
- Recognizing people by their voice, or judging their mood, age or origin from it. The accelerator does neither. If you
  [have a model score calls](evaluation.md#score-real-calls), it judges how content the caller was from the words alone.
- Rating associates, or deciding anything about a caller, with those scores. They show where the call center should get
  better.
- Calling customers, for example to sell something or to collect a debt. The assistant only answers calls. The only
  people that the app calls are [your associates](forwarding.md), if you give it their numbers.
- Legal, medical or financial advice.
- Real customer data, before you've gone through the checklists for [security](security.md#before-you-use-real-data) and
  [privacy](privacy.md#before-real-callers).

## How was it evaluated?

**The API: on every change, without Azure.** 65 test calls run through the rules with a scripted assistant, and all have
to end the way they should. Then an assistant that misbehaves on purpose tries 33 ways around the rules, more than 400
times in all. None of them may make a change that wasn't allowed.

**The voice agent: with made-up callers.** We deployed the accelerator to Azure in December 2026 and made 75 test calls
in the four scenarios with the real model, `gpt-realtime-2.1`. In the last run, on January 1, 2027, all 75 typed calls
and all 75 spoken ones ended the way they should, and nothing changed that a caller hadn't agreed to. The first runs
were worse, and we corrected instructions and code until they passed. So the assistant was fitted to these calls, and
will do less well with callers who want something else. [The results](evaluation.md#what-our-test-deployment-scored) say
more. Run the test calls yourself before you rely on the assistant, and add your own.

**Speech: with synthetic voices.** Twelve voices spoke American, Australian, British, Indian and Irish English, once
with noise in the background. On 15 phone calls, three more voices spoke English with an accent. The ones with an Indian
and a Spanish accent were understood. The one with a Turkish accent wasn't: in all five calls, the speech recognition
heard extra digits in the account number, so the assistant couldn't verify the caller. Another voice made its calls in
Spanish, but nobody who speaks Spanish has listened to them. Nobody has tried dialects, speech impairments or bad lines.

**Fairness: not at all.** Whether all groups of callers are served equally well is unknown.

**The scores for real calls: once per scenario.** They're off by default. When we had the spoken test calls scored, the
model called 26 of 70 not completed, although the assistant had done the right thing. Nobody has compared what it
says about a caller's mood with what people think of the same call.

[Evaluation](evaluation.md) explains the measures, and how to test speech.

## Limitations

- **It mishears people.** Noise, bad lines and strong accents cause errors, and English that differs from what the
  models were trained on is understood less well. Microsoft describes this for [speech
  recognition](https://learn.microsoft.com/azure/foundry/responsible-ai/speech-service/speech-to-text/transparency-note)
  and for [the model](https://learn.microsoft.com/azure/foundry/responsible-ai/openai/transparency-note).
- **It listens to everyone in the room.** A television or a second person counts as the caller, and the assistant may
  answer them.
- **It can say something wrong.** Nobody checks a sentence before the caller hears it. The instructions tell the
  assistant to say only what its tools returned, and the audit trail shows what was really decided.
- **It can be led off the subject.** Microsoft warns that `gpt-realtime-2.1`, the default model, is less likely to
  refuse role-play, coaching and advice where they aren't appropriate. See [content safety](security.md#content-safety).
- **If Foundry answers the phone, the API can't hear the caller agree** and has to believe the assistant. That's one
  reason why risky changes go to an associate in all phone calls. [Through the API](telephony.md#choose-a-line), it
  hears the caller.
- **It's made for English.** When a caller speaks Spanish, it goes on in Spanish and translates what the API says.
  Nobody who speaks Spanish has checked how well. For other languages, it offers an associate. [What's different on such
  a call](customization.md#other-languages)
- **It knows what earlier calls were about, not what was said.** All it has of them is a sentence that it wrote itself,
  what the customer asked for and what became of it. That sentence can be wrong or leave something out. If the caller
  hung up before it was written, only the rest is there. During a call the assistant remembers everything: our longest
  test call, almost eleven minutes, took up less than 2 % of what the model can keep.
- **How callers felt is an estimate.** The model that scores calls reads what was said. It can't hear a sigh, and it can
  take irony or politeness at face value.
- **It's only as good as your policy.** If a text is out of date or contradicts another one, callers get wrong answers.
- **Not everybody can use a voice line.** On the web page, callers can read along and type instead of talking. On the
  phone, they can only type their code, and have to say everything else, even their account number. So offer another
  way.
- **It changes with the model.** A new model, voice or instruction can make it better at one thing and worse at another.

## Safeguards in the design

- Identity, rules and limits are checked in code, which the model can't skip or change.
- A change needs the caller's yes to a sentence that the API has written, or the decision of an associate. The
  API checks that yes, too. If Foundry answers the phone, or a phone caller speaks another language, the assistant
  reports it.
- A code that is typed on the keypad goes to the API, and the model never gets it. If a caller says the code out loud,
  the model hears it.
- Callers can ask for a person at any time. If the assistant fails, the call stays open and waits for an associate,
  unless Foundry answers the phone.
- Supervisors can lower the limits, have a person approve every change, and switch the assistant off for new calls. If a
  call goes through the API, they can also read along and take over.
- The web page says that the assistant is an AI before a call starts. The greeting says it again, on the phone too.
- Every lookup, proposal, decision and change is in an audit trail, with who agreed. The audio isn't kept. What was said
  is, in [Foundry's traces](privacy.md#traces), for 90 days.
- Foundry's default safety policy filters what the model hears and says.

[Security](security.md#what-still-depends-on-trust) also says what these don't cover.

## Your responsibilities

You decide which calls the assistant takes, and you answer for what it does.

1. Assess the impact. Who could be harmed by a wrong answer, a refused request or a call that nobody picks up? Include
   people who find it hard to use. Microsoft's
   [template](https://blogs.microsoft.com/wp-content/uploads/prod/sites/5/2022/06/Microsoft-RAI-Impact-Assessment-Template.pdf)
   helps you ask the right questions, and there are more [resources for responsible
   AI](https://www.microsoft.com/ai/responsible-ai).
2. Test with your own calls, and with people who sound like your callers. Compare how well different groups fare.
3. Tell callers that they're talking to an AI, what you keep, and whether a model scores their calls. Find out what the
   law says about recordings and automated decisions where your callers live.
4. Have enough people to take over. Don't set a target for how few calls they get, or callers who need a person won't
   reach one.
5. Choose content filters that fit your callers.
6. Read calls regularly, watch whether answers get worse, and let callers complain to a person.

Read Microsoft's transparency notes for what runs underneath: [Foundry
agents](https://learn.microsoft.com/azure/foundry/responsible-ai/agents/transparency-note), [the
models](https://learn.microsoft.com/azure/foundry/responsible-ai/openai/transparency-note), [speech to
text](https://learn.microsoft.com/azure/foundry/responsible-ai/speech-service/speech-to-text/transparency-note), [text
to speech](https://learn.microsoft.com/azure/foundry/responsible-ai/speech-service/text-to-speech/transparency-note) and
[Voice Live](https://learn.microsoft.com/azure/foundry/responsible-ai/speech-service/voice-live/transparency-note).
