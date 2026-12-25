# Customization

How to change what's here: what the assistant says, what it may do, and where the data comes from. Settings that don't
need an edit are in [options.md](options.md). For a call center about something else, start with
[adapt-to-your-scenario.md](adapt-to-your-scenario.md).

## Where things are

`<pack>` is the folder of your scenario, such as `scenarios/retail-orders`.

| To change | Edit | Good to know |
|---|---|---|
| Name, greeting, voice, time zone | `<pack>/pack.json` | The greeting has to say "virtual assistant". `phrases` lists words that speech recognition tends to get wrong. |
| Personality, and what the assistant knows about your business | `<pack>/instructions.md` | It has three headings, and all three have to stay. |
| How every assistant works, whatever the scenario | `src/agent/base_instructions.md` | The order of work, the tone and the guardrails. |
| When it answers, how it treats noise, and what callers hear during a long pause | `src/agent/voice-agent.yaml` | Each setting has a comment. [What to try for phone calls](telephony.md#tune-it-for-the-phone). |
| What it may do | `<pack>/rules.py`, and `limits` in `pack.json` | [Rules and limits](#change-a-rule-or-a-limit) |
| What it knows about your policy | `<pack>/knowledge/*.md` | [Policy](#change-the-policy) |
| What it can do | the pack, or `src/api/core/` | [An action](#add-an-action) changes a record. [A tool](#add-a-tool) does something else. |
| The model | `VOICE_MODEL` | [Models](#use-another-model) |
| Customers and their records | `src/api/core/records.py` | [Your own system](#connect-your-own-system) |
| Pages, colors, icon | `src/api/static/` | Plain HTML, CSS and JavaScript without a build step. All colors are in `theme.css`, for light and dark. You can also [write your own](#write-your-own-page-for-callers). |

If you work with a coding agent, `.claude/skills/` at the root of the repository has instructions for the longer tasks.
GitHub Copilot and Claude Code find them by themselves when you open the repository.

An instruction is a request to the model, and a rule is enforced. Write down in `instructions.md` how the assistant
should talk. Whatever must never happen belongs in `rules.py`.

## Try a change

```bash
python scripts/select_scenario.py --check              # is every scenario complete?
python evals/run_evals.py --pack retail-orders --show  # do the test calls still end the way they should?
python src/api/app.py                                  # try it yourself, at http://localhost:8000
```

All three work without Azure. They test what the API does, because a script plays the assistant. What the model makes of
new instructions, only a real call can tell: run `azd deploy`, and then the [live evaluations](evaluation.md#live).

`python scripts/hooks/voice_agent.py --show` prints the assistant exactly as azd deploys it, with all its instructions.

## Change a rule or a limit

For each request, `evaluate` in the pack's `rules.py` gives one of three answers:

| Answer | What happens |
|---|---|
| `allow` | The assistant reads the change out. If the caller says yes, the API makes it. |
| `human` | An associate has to approve it. The assistant says so, and offers to get one. |
| `refuse` | Policy says no. The assistant explains it and offers an associate. A supervisor can still make an exception, with a written reason. With `final=True` nobody can, because there's nothing left to do, such as for an order that is already cancelled. |

This is how the retail scenario treats large orders:

<!-- from scenarios/retail-orders/rules.py -->
```python
if order["total"] > limit:
    return human(f"The order total is above {money(limit)}.", "ORD-2.1", queue="orders", total=order["total"],
                 say="For an order of that size, an associate needs to confirm the cancellation.")
return allow("The order hasn't been packed.", "ORD-2.1", total=order["total"])
```

The first text is for the associate and the audit trail, and `say` is for the caller. `ORD-2.1` is the section of the
policy behind the decision. If that section isn't in force, the assistant can't act on it and an associate decides.

End `say` with a question when the caller can choose something else, such as another day. Otherwise the assistant offers
an associate.

The limit is in `pack.json`:

<!-- from scenarios/retail-orders/pack.json -->
```json
"cancel_amount": { "label": "Largest order the assistant can cancel", "value": 500, "max": 1000, "unit": "USD" }
```

It starts at `value`. Supervisors can change it while calls are going on, up to `max`.

Two settings of an action make a person approve it every time: `"mode": "assist"` for all calls, and `"phone": "assist"`
for phone calls only. Supervisors can hold the assistant back further, but they can't lift these.

## Change the policy

The assistant answers questions from the files in `knowledge/`, and rules refer to their sections by number. Each
passage has a heading such as `## ORD-2.1 Cancelling an order`. The block at the top of a file says when it counts:

| Field | Effect |
|---|---|
| `status` | Only a file that is `published` counts. `draft`, `superseded`, `retired` and `withdrawn` ones are ignored. |
| `effective`, `expires` | The file counts from the first day, and no longer on the second. Write a day as `2026-06-30`. |
| `supersedes` | IDs of files or sections that this one replaces as soon as it's in force |

So you can deploy next month's policy today. Keep the section numbers, or change them in `rules.py` too. A typo here
could put a policy out of force without anybody noticing, so the API doesn't start with a status, a date or a field that
it doesn't know.

Search compares words and runs inside the API, which is quick and enough for a few dozen pages. Write passages with the
words that callers use: "extension" and "more time to pay", if that's what they ask for. For more pages, let `search` in
`src/api/core/knowledge.py` ask your own index, such as Azure AI Search. Keep `section` and `passages` as they are,
because the rules and the checks need them.

## Add an action

An action changes a record after the caller has agreed. "Cancel an order" shows the parts.

**1. Describe it** in `pack.json`. The model reads `description` to know when to use it. Callers hear `done` afterwards.
If the assistant has to ask for something first, add `params`, as `start_return` does.

<!-- from scenarios/retail-orders/pack.json -->
```json
"cancel_order": {
  "label": "Cancel order",
  "description": "Stop an order that hasn't shipped and refund it.",
  "kinds": ["order"],
  "done": "That's cancelled. The refund is on its way."
}
```

**2. Decide** in `rules.py`. Besides `evaluate`, two functions need to know the action. `read_back` returns the sentence
that the caller agrees to:

<!-- from scenarios/retail-orders/rules.py -->
```python
if action == "cancel_order":
    return (f"I'll cancel order {number}, {_items(record)}, and refund {money(record['total'])} to your "
            f"{record['payment']}. Should I go ahead?")
```

Put in everything they agree to: what, for how much, until when. That includes every detail that the assistant asked
for, because it may have understood one wrong, and only the caller can notice. A test fails if two different requests
sound the same. A detail that's only information for an associate, such as a description of the problem, doesn't have to
be read out. Give it `"note": true` in `pack.json`, and `evaluate` doesn't get to see it, so nothing is decided by it.

In calls from the web page, the API makes sure that the assistant said all of it, word for word except for little words
such as "the". Right before the change it asks for the sentence again. If the amount is a different one by then, for
example, nothing happens, and the caller hears the new sentence first. So leave out what changes by itself, such as the
time. Stay below 50 words, because people have to remember it. `apply` returns what changes:

<!-- from scenarios/retail-orders/rules.py -->
```python
if action == "cancel_order":
    return Change({"status": "cancelled", "refund": record["total"]})
```

**3. Mention it** in `instructions.md`, with one line on when it's the right thing to do.

**4. Test it.** Add a [test call](evaluation.md#add-a-test-call), and a row for each possible decision to the table in
`tests/test_packs.py`: action, record, details, decision, section, and what is different about the record.

<!-- from tests/test_packs.py -->
```python
("cancel_order", "SO-48215", {}, ALLOW, "ORD-2.1", {}),
("cancel_order", "SO-48215", {}, HUMAN, "ORD-2.1", {"total": 500.01}),
```

To use the action in the simulator, add the words that callers would say to `intents` in `demo.json`.

## Add a tool

A tool lets the assistant look something up in another system. Say callers want to know which city their parcel is in,
and your carrier can tell.

**1. Describe it** in the list that `catalog` returns, in `src/api/core/tools.py`. The model decides by the description,
so say when to use it:

```python
_tool("track_parcel", "Ask the carrier which city an order is in. Use when the caller wants to know more than "
      "lookup_records says.",
      {"record_id": {"type": "string", "description": "The order, from lookup_records."}}, ("record_id",),
      read_only=True),
```

**2. Write it** as a method of `Engine`, in `src/api/core/engine.py`, with the same name:

```python
def track_parcel(self, call_ref: str, record_id: str) -> dict:
    call = self.identity.verified(call_ref)
    order = self.records.find(call["account"], record_id)
    if order is None:
        raise Refusal("not_found", "I can't find that number on your account.", "Ask for it again.")
    city = carrier.locate(order["id"], timeout=3)
    return {"status": "ok", "say": f"Your parcel is in {city}.", "next": "Ask if there's anything else."}
```

**3. Allow it** by adding the name to `allowed_tools` in `src/agent/tools.json`.

`carrier` stands for your own code. What matters in the rest:

- `verified` stops the call until the caller has proved who they are. Use it first in every tool that says something
  about an account, and look only at `call["account"]`.
- `say` is for the caller. `next` tells the model what to do then. A `Refusal` has both as well.
- Set a short timeout, because the caller is waiting. If your code raises an exception, the assistant says that it has
  trouble, tries once more, and then gets an associate.
- What another system returns reaches the model. Pass on the value you need, not a whole answer with text that strangers
  can write.

Every tool is sent to the model on every turn, so a long list makes it slower and less certain. Anything that changes a
record should be an action, because only actions are checked, read back and confirmed. The simulator uses a new tool
only after you add it to `src/api/core/links/dialogue.py`.

## Use another model

```bash
azd env set VOICE_MODEL gpt-realtime-2.1-mini
azd deploy
```

Then [compare it](evaluation.md#compare-runs) with the model you had. The mini model costs about half as much for a call
([numbers](cost.md#what-a-call-costs)), and it may miss an instruction more often. `southcentralus`, `westcentralus`,
`westus` and `westus3` don't offer it, and Microsoft may process its speech in any region of the world.

`VOICE_MODEL` takes the speech-to-speech models that Foundry manages. They hear the caller directly and answer the
soonest. [Microsoft recommends
them](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-best-practice) for conversations.

**A text model** makes sense if you need a voice, a language or a model that the others don't offer. Foundry then turns
speech into text before the model, and text into speech after it. That takes longer. In this project:

1. In `scripts/hooks/voice_agent.py`, take out the check for "realtime" in the function `model`.
2. Remove `digit_recognition` from `src/agent/tools.json`, and from step 3 of the goal in
   `src/agent/base_instructions.md`. It [only works with speech-to-speech
   models](https://github.com/microsoft/voice-agent/blob/main/samples/digit_recognition/README.md).

**A model that you deploy yourself** needs `modelType: self_deployed` in `src/agent/voice-agent.yaml`, and the name of
your deployment in `VOICE_MODEL`. Give a speech-to-speech model a name with `realtime` in it, such as
`contoso-realtime`, because the script from step 1 goes by the name. azd doesn't create the deployment. The [Foundry
documentation](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-voice-agent#choose-a-managed-or-self-deployed-model)
lists what can be used.

## Connect your own system

Customers and records come from one class, `Records` in `src/api/core/records.py`. Write one with the same methods for
your system, in a new file next to it. [`tests/own_system.py`](../tests/own_system.py) does that for a SQL database, so
you can start with a copy.

| Method | What it returns | What it has to guarantee |
|---|---|---|
| `check_code(number, code)` | The customer, or `None` | It takes as long, and says the same, for a wrong code as for a customer that doesn't exist. |
| `account(number)` | The customer: `id`, `name`, and what your rules need. With a `phone`, associates can call back. | The code isn't in it. |
| `all(account_id)` | Every record of this customer, each with `id`, `kind` and its fields | |
| `find(account_id, spoken)` | The record that the caller means, or `None`. People often say only the last digits. `by_number` in `records.py` allows for that. | It looks only at this customer's records. |
| `apply(account_id, record_id, key, by, at, change)` | Not used | It calls `change(record, records)` with what's true at this moment, and saves what that returns. It does so **once for each `key`**, however often it's called. |

The first two have to find a customer by the number that a caller says, which comes without hyphens and spaces
(`AW10427`), and by the `id` that you returned (`AW-10427`).

`apply` is the one to be careful with. `change` checks the rules again and raises an exception if the answer is
different now. Nothing may be saved in that case. It also calls `account`, so that method mustn't wait for a lock that
`apply` holds. In a database, one transaction does it all:

<!-- from tests/own_system.py -->
```python
    def apply(self, account_id: str, record_id: str, key: str, by: str, at: str,
              change: Callable[[dict, tuple[dict, ...]], Change]) -> None:
        with self._open() as db, db:  # one transaction: if anything goes wrong, nothing is saved
            db.execute("BEGIN IMMEDIATE")  # other changes wait from here on, but everybody can still read
            if db.execute("SELECT 1 FROM changes WHERE key = ?", (key,)).fetchone():
                return  # it was saved the first time, and only the answer got lost
            records = {record["id"]: record for record in self._records(db, account_id)}
            if record_id not in records:
                raise Refusal("not_found", "I can't find that on your account any more.",
                              "Call lookup_records to see what's there now.")
            result = change(records[record_id], tuple(records.values()))
            for record in ({**records[record_id], **result.update}, *result.create):
                db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
                           (account_id, record["id"], json.dumps(record)))
            db.execute("INSERT INTO changes VALUES (?, ?, ?)", (key, by, at))
```

With an API instead of a database, send the version that you read along with the change, start again if it's no longer
the current one, and pass `key` as the idempotency key. Then a timeout does no harm either, because the assistant tries
again with the same `key`.

What `change` returns comes from `apply` in your pack's `rules.py`. It knows the action and its details, so add whatever
your system has to be told.

The other methods may return something a few seconds old, because `apply` looks again. Keep them fast. Before the
assistant can read a request back, the API calls `find`, `account` and `all`, and the caller waits.

Then:

1. Add your class to `SYSTEMS` in `tests/test_records.py`, and run `pytest tests/test_records.py`. It tests the
   guarantees in the table.
2. Use it in `main`, in `src/api/app.py`. In demo mode the call center keeps its sample customers, which the [live
   evaluations](evaluation.md) need:

   ```python
   app = create_app(config, records=None if config.demo else OurSystem())
   ```

3. Give the API's identity access to your system. It's the principal in `azd env get-value API_IDENTITY_PRINCIPAL_ID`,
   and `_credential(config)` in `src/api/app.py` signs in with it. Packages go into `src/api/requirements.txt`.
   Settings, such as an address, go into `env` in `infra/bicep/modules/app.bicep`, or into `settings` in
   `infra/terraform/app.tf`.
4. Set `DEMO_MODE` to `false`. From then on your customers can call, and nobody gets in with a sample customer's code.

To send customers a new code for each call, do it where `src/api/core/identity.py` asks for one: in `_open_keypad` for
the web page, and before `code_needed` for the phone. If you don't know the number, ask just the same and send nothing.

Calls, tickets, the audit trail and the count of failed attempts stay in the call center's own table.

## Write your own page for callers

You can replace our page with your own, for example in the design of your website. The API only talks to pages that it
serves itself, so put yours into `src/api/static/` too.

A call begins when the page opens a WebSocket to `/ws/call`, and lasts as long as that connection. Sound goes both ways
as binary messages: PCM16, 24 kHz, mono, and from the page at most 9,600 bytes in each. Everything else is JSON with a
`type`. This is what the page sends:

| `type` | With | When |
|---|---|---|
| `sound` | `on`: whether the page plays the assistant's voice. `hears` and `talks`: whether it has a speaker and a microphone | First, and again when something about it changes |
| `played` | `samples`: how much of the sound it got on this call is done, whether it was played or thrown away after `flush` | A few times a second while it plays. **Without it, the API never takes a spoken yes,** because the caller may not have heard the question yet. |
| `text` | `text`, up to 500 characters | The caller typed something |
| `code` | `code` | The caller typed the six digits on the keypad. Don't send them as `text`, which the assistant reads. |
| `keypad_cancel` | | The caller closed the keypad |
| `confirm`, `decline` | `proposal_id` | The caller pressed the button for yes or no |
| `person` | | The caller wants to talk to a person |
| `hang_up` | | The caller wants to end the call |

And this is what it gets:

| `type` | With | What to do with it |
|---|---|---|
| `call` | `id`, `started_at` | |
| `status` | `stage` (`connecting`, `assistant`, `waiting`, `associate`), `associate`, `on_the_line`, `assistant` | Show who the caller is talking to |
| `working` | `on` | Show that an answer is on its way |
| `caption` | `id`, `speaker`, `text`, `final`, `cut`, and the associate's `name` | Add this line, or replace the one with the same `id`. If it's `final` without a `text`, remove it. |
| `flush` | | Stop playing at once, and throw away what's left |
| `keypad` | `open`, and maybe `account`, `error`, `attempts_left` | Show or hide the keypad |
| `proposal` | `proposal`, with `id`, `read_back` and `status` | While the status is `awaiting_confirmation`, show the sentence with a button for yes and one for no |
| `notice` | `text` | Show it |
| `behind` | `event` | Only in `DEMO_MODE`: what the assistant and the API do behind the call |
| `ended` | `text`, `call_back` | Say goodbye with this text |

The API hangs up on a page that sends more than 40 messages in ten seconds. Sound and `played` don't count.

## Switch to another scenario

```bash
python scripts/select_scenario.py                    # lists them
python scripts/select_scenario.py insurance-claims
azd deploy
```

The assistant has the name that's in the pack, so this creates a second agent in your Foundry project. The first one
stays there, without calls, until you delete it. The desk and the supervisor page show the new scenario only. Calls and
tickets from before are deleted when their time is up.

If the first agent answers a phone number, the deployment stops before it changes anything, because azd can't give the
number to another agent. There are two ways to go on:

- Keep the agent and its number, and only change what it does:

  ```bash
  azd env set VOICE_AGENT_NAME adventure-works-voice
  azd up
  ```

- [Disconnect the number](telephony.md#disconnect-a-line), run `azd deploy`, and connect it to the new agent the way you
  did the first time.

To run two scenarios at the same time, use [two environments](deployment.md#more-than-one-environment).

## Other languages

Everything is in English, and another voice isn't enough to change that. The API words part of what callers hear, and it
compares their answer with it. It takes "Sí, adelante" for an unclear answer, so callers on the web page would have to
press **Yes, go ahead** each time.

This is what to translate for one other language:

| Part | Where |
|---|---|
| Voice and speech recognition | `voice` in `pack.json`: a [voice](https://learn.microsoft.com/azure/ai-services/speech-service/high-definition-voices) and a [language](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live-language-support) |
| Noticing that the caller has finished | `src/agent/voice-agent.yaml`: change `azure_semantic_vad` to `azure_semantic_vad_multilingual` |
| The assistant | The line "Speak English" in `src/agent/base_instructions.md`, and `texts` in `voice-agent.yaml` |
| What the scenario says | `greeting`, `say`, `ask` and `done` in `pack.json`; `say`, `read_back` and `summarize` in `rules.py`; the policy in `knowledge/` |
| What the API says | Each `say` in `src/api/core/`, and the notices in `relay.py` |
| Numbers, amounts and dates | `src/api/core/speech.py` |
| Search in the policy | `src/api/core/knowledge.py`: it only knows the letters a to z, and English word endings and filler words |
| **Yes and no** | `src/api/core/replies.py`: the words that count as yes, no and doubt, and what an answer may contain besides a yes. `readback.py` next to it knows which words may stand before and after a read-back, and how the assistant may ask again |
| The pages | `src/api/static/` |
| Tests | `calls.json` and `demo.json` in the pack, and the patterns in `evals/calls.py` |

Take the most time for `replies.py`, with somebody who speaks the language. It decides whether a caller agreed to a
change. Translate `tests/test_replies.py` first.

A pack has one language. For two, use two packs and two environments, each with its own address or phone number.
