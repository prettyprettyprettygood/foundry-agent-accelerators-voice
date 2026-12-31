# Customization

How to change what's here: what the assistant says, what it may do, and where the data comes from. Settings that don't
need an edit are in [options.md](options.md). For a call center about something else, start with
[adapt-to-your-scenario.md](adapt-to-your-scenario.md).

## Where things are

`<pack>` is the folder of your scenario, such as `scenarios/retail-orders`.

| To change | Edit | Good to know |
|---|---|---|
| Name, greeting, voice, time zone | `<pack>/pack.json` | The greeting has to say "AI assistant". `phrases` lists words that speech recognition tends to get wrong, and `pronounce` says how names sound that the voice gets wrong. |
| Personality, and what the assistant knows about your business | `<pack>/instructions.md` | It has three headings, and all three have to stay. |
| How every assistant works, whatever the scenario | `src/agent/base_instructions.md` | The order of work, the tone, the guardrails, and what callers hear before a tool runs. |
| When it answers, and how it treats noise | `src/agent/voice-agent.yaml` | Each setting has a comment. [What to try for phone calls](telephony.md#tune-it-for-the-phone). |
| What it may do | `<pack>/rules.py`, and `limits` in `pack.json` | [Rules and limits](#change-a-rule-or-a-limit) |
| What it knows about your policy | `<pack>/knowledge/*.md` | [Policy](#change-the-policy) |
| What it can do | the pack, or `src/api/core/` | [An action](#add-an-action) changes a record. [A tool](#add-a-tool) does something else. [Some tools](#foundrys-own-tools) come with Foundry. |
| The model | `VOICE_MODEL` | [Models](#use-another-model) |
| Customers and their records | Nothing: use the [customers page](operations.md#the-customers-page) | `<pack>/samples.py` makes up the sample customers. [Your own system](#connect-your-own-system) can take the place of both. |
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
Values with a name, such as `total`, are only stored with the decision, for reports of your own.

End `say` with a question when the caller can choose something else, such as another day. Otherwise the assistant offers
an associate.

Some things shouldn't wait until an associate has time. When the bank can't mail a new card without one, the assistant
first offers to lock the card that was lost:

<!-- from scenarios/card-services/rules.py -->
```python
lock = "lock_card" if details["reason"] in ("lost", "stolen") else None
moved = account.get("address_changed")
if moved and _days_since(moved, context) <= NEW_ADDRESS_DAYS:
    return human(f"The address changed {counted(_days_since(moved, context), 'day')} ago.", "CRD-1.4",
                 queue="fraud", meanwhile=lock,
                 say="Your address changed recently, so an associate has to check it before we send a card.")
```

`meanwhile` names an action for the same record that needs no `details`. The assistant asks for a yes as usual, and
offers the associate afterwards. An `allow` can have it too, for when a setting or a supervisor leaves the decision to a
person.

The limit is in `pack.json`:

<!-- from scenarios/retail-orders/pack.json -->
```json
"cancel_amount": { "label": "Largest order the assistant can cancel", "value": 500, "max": 1000, "unit": "USD" }
```

It starts at `value`. Supervisors can change it while calls are going on, up to `max`.

Two settings of an action make a person approve it every time: `"mode": "assist"` for all calls, and `"phone": "assist"`
for phone calls only. Supervisors can hold the assistant back further, but they can't lift these.

### What rules can use

`rules.py` has four functions. `evaluate` decides, `read_back` returns the sentence that the caller agrees to, and
`apply` says what changes. `summarize` describes a record in one sentence, and gets only the `record` and the `context`.

| Name | What it is |
|---|---|
| `action`, `record`, `account` | What the caller wants, for which of their records, and the customer |
| `details` | What the assistant asked for, under the names from `params`. All of it fits. What the caller didn't have to say may be missing. |
| `context.today`, `context.now` | The day and the time where your company is |
| `context.limits` | The limits, the way supervisors have set them |
| `context.records` | Everything the customer has, for example to see whether there's a claim already |
| `reference` | Only for `apply`: the number that the caller hears afterwards. If you create a record, make its `id` from it. |

Don't use anything else, such as the computer's clock or another system. The API asks the rules once more right before a
change, and the answer should be a different one only if something in this table is.

`apply` returns a `Change`: the fields of the record that are different, and in `create` the new records. The retail
scenario leaves the order as it is and adds a return:

<!-- from scenarios/retail-orders/rules.py -->
```python
return Change({}, create=({
    "id": f"RMA-{reference}", "kind": "return", "date": context.today.isoformat(), "order": record["id"],
    "status": "waiting for the parcel", "item": item["name"], "refund": item["price"], "reason": details["reason"],
    "payment": record["payment"]},))
```

Voices read `2026-06-18` and `SO-48215` badly. `core.speech` has functions for that. On June 15, 2026:

| You write | Callers hear |
|---|---|
| `money(86.4)` | $86.40 |
| `spoken_date("2026-06-18", context.today)` | Thursday, June 18 |
| `spoken_date("2026-06-29", context.today)` | June 29 |
| `spoken_date("2026-06-16", context.today)` | tomorrow |
| `on_date("2026-06-18", context.today)` | on Thursday, June 18 |
| `on_date("2026-06-16", context.today)` | tomorrow |
| `spoken_time("15:30")` | 3:30 PM |
| `spell("SO-48215")` | S O, 4 8 2 1 5 |
| `counted(2, "day")` | 2 days |
| `listed(["a helmet", "gloves", "a light"])` | a helmet, gloves and a light |

The weekday is only there for days less than a week away, because "Monday" would otherwise be taken for the next one.
`which("the blue one", ["red jacket", "blue jacket"])` goes the other way: it finds the name that the caller means, here
1 for the second one, or `None` if that isn't clear.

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

Search compares words and runs inside the API, which is quick and enough for a few dozen pages. The assistant asks in
the words that a policy would use, and once more in other words if the passages don't answer the question. It still
finds more when you write passages with the words that callers use: "extension" and "more time to pay", if that's what
they ask for. The heading and the file's `title` count, too. Associates and supervisors see what it searched for and
which sections it found: look for "Looked up the policy" in a call.

For more pages, let `search` in `src/api/core/knowledge.py` ask your own index, such as Azure AI Search. Keep `section`
and `passages` as they are, because the rules and the checks need them.

## Add an action

An action changes a record after the caller has agreed. "Cancel an order" shows the parts. If the policy doesn't say yet
when it's allowed, [write that section](#change-the-policy) first, because every decision names one.

Actions change records, and nothing about the customer. If callers should be able to change their phone number, for
example, make it a record of its own kind, such as `contact`. The sample customers keep their old number for callbacks,
though. In [your own system](#connect-your-own-system), both can come from the same place.

**1. Describe it** in `pack.json`. The model reads `description` to know when to use it. Callers hear `done` afterwards.
It's the same for everybody, so say in the read-back what isn't, such as a fee. If the assistant has to ask for
something first, add `params`, as `start_return` does. [All keys](../scenarios/README.md#packjson).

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

In English calls that go through the API, it makes sure that the assistant said all of it, word for word except for
little words such as "the". Right before the change it asks for the sentence again. If the amount is a different one by
then, for example, nothing happens, and the caller hears the new sentence first. So leave out what changes by itself,
such as the time. Stay below 50 words, because people have to remember it. `apply` returns what changes:

<!-- from scenarios/retail-orders/rules.py -->
```python
if action == "cancel_order":
    return Change({"status": "cancelled", "refund": record["total"]})
```

**3. Mention it** in `instructions.md`, with one line on when it's the right thing to do. For the simulator, add the
words that callers would say to [`intents`](../scenarios/README.md#demojson) in `demo.json`. Give one of the customers
there a sentence to `try`, and add it with what happens to the table in the scenario's `README.md`.

**4. Test it.** Add a row for each possible decision to `RULES` in `tests/test_packs.py`: action, record, details,
decision, section, and what is different about the record.

<!-- from tests/test_packs.py -->
```python
("cancel_order", "SO-48215", {}, ALLOW, "ORD-2.1", {}),
("cancel_order", "SO-48215", {}, HUMAN, "ORD-2.1", {"total": 500.01}),
```

The tables below it are for limits, for what callers have to hear, and for numbers that are in the policy as well. [The
guide](adapt-to-your-scenario.md#write-the-scenario) has an example of each, and a test tells you what's missing. Then
add a [test call](evaluation.md#add-a-test-call), and run:

```bash
python scripts/select_scenario.py --check
pytest tests/test_packs.py tests/test_dialogue.py
python evals/run_evals.py --pack retail-orders
```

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
    self.calls.log(call["id"], "ai", "parcel_tracked", order=order["id"])
    return {"status": "ok", "say": f"Your parcel is in {city}.", "next": "Ask if there's anything else."}
```

`carrier` stands for your own code. What matters in the rest:

- `verified` refuses until the caller has proved who they are. Use it first in every tool that says something about an
  account, and look only at `call["account"]`. For public information, such as opening hours, use
  `self.calls.resolve(call_ref)` instead. It gives you the call, whoever is calling.
- `log` writes a line into the audit trail. Associates and supervisors read it as "Parcel tracked".
- `say` is for the caller. `next` tells the model what to do then. A `Refusal` has both as well.
- Set a short timeout, because the caller is waiting. If your code raises an exception, the assistant says that it has
  trouble, tries once more, and then gets an associate.
- What another system returns reaches the model. Pass on the value you need, not a whole answer with text that strangers
  can write.

**3. Allow it** by adding the name to `allowed_tools` in `src/agent/tools.json`. The assistants of all scenarios get it.
Mention it in `instructions.md` as well, with one line on when to use it.

**4. Try it.** The simulator needs to know which words lead to the tool. This line goes into `intents` in the scenario's
`demo.json`, above the ones that would match first:

```json
{ "id": "parcel", "match": "\\bwhich city\\b", "lookup": true, "tool": "track_parcel" }
```

With [`lookup`](../scenarios/README.md#demojson), it asks for the account and finds the order before it uses the tool.
Leave that out for a tool that isn't about a record. The simulator reads out `say`.

**5. Test it.** `make_center().verified_call().tool("track_parcel", record_id="48215")` returns what the assistant gets,
and `tests/test_tools.py` has examples to start from. Then run the tests. The second file makes sure that you didn't
forget step 3:

```bash
pytest tests/test_tools.py tests/test_agent_definition.py
```

Every tool is sent to the model on every turn, so a long list makes it slower and less certain. Anything that changes a
record should be an action, because only actions are checked, read back and confirmed.

### Foundry's own tools

Foundry has eight [system tools](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-system-tools) that
do something with the call itself. They need no code, only an entry in `src/agent/tools.json`:

| Tool | Who has it here | What for |
|---|---|---|
| `end_conversation` | Every assistant | Hangs up after the goodbye. Our own tool `wait_after_goodbye` says when it's time, for [these reasons](design-decisions.md#when-both-have-said-goodbye). |
| `digit_recognition` | Every assistant | Gets the digits of a spoken number from the transcript, because the model alone sometimes gets one wrong. |
| `language_detection` | Every assistant with `otherLanguages` in its pack | Changes to [another language](#other-languages) and back. |
| `collect_dtmf` | The one with the number that Foundry answers | Gets the code from the phone's keypad. On phone calls that go through the API, the API does that itself. |
| `transfer` | The same one, if `TRANSFER_TO` is set | [Transfers the caller](telephony.md#transfer-callers-to-a-person). On phone calls that go through the API, an associate joins the call instead. |
| `send_sms` | Nobody | Sends a text message. The model would choose the text and the number, so callers could talk it into sending messages to anyone in your name. If you want to confirm something in writing, send it from the `apply` of an [action](#add-an-action), with fixed words, to the number on the account. For numbers in the US, you also have to [register with Twilio](https://www.twilio.com/docs/messaging/compliance/a2p-10dlc) first. |
| `collect_sms` | Nobody | Waits for a text message from the caller. That's good for something that's hard to say, such as an email address or a long serial number, and none of the four scenarios needs it. The number's messages have to go to Foundry for that. |
| `send_dtmf` | Nobody | Presses keys in somebody else's phone menu. This assistant never calls anyone. |

The last five only work on phone calls that Foundry answers. To give one of them to your assistant, add an entry to the
set `phone`, with `"type": "system"`, the name, and a description that says when to use it. The set `always` is for
all calls. Then add a line about it to `src/agent/base_instructions.md`, and run `azd deploy`.

## Use another model

```bash
azd env set VOICE_MODEL gpt-realtime-2.1-mini
azd deploy
```

Then [compare it](evaluation.md#compare-runs) with the model you had. The mini model costs less than half as much for a
call ([numbers](cost.md#what-a-call-costs)), and it may miss an instruction more often. `southcentralus`,
`westcentralus`, `westus` and `westus3` don't offer it, and Microsoft may process its speech in any region of the world.
The older `gpt-realtime-mini` isn't good enough: in five of six tries it said "One moment", and then looked nothing up.

`VOICE_MODEL` takes the speech-to-speech models that Foundry manages. They hear the caller directly, so there are fewer
steps before the answer. [Microsoft recommends
them](https://learn.microsoft.com/azure/foundry/agents/concepts/voice-agent-best-practice) for conversations.

**A text model** makes sense if you need a voice, a language or a model that the others don't offer. Foundry then turns
speech into text before the model, and text into speech after it. Two more steps take time, but you can check each one
on its own when something goes wrong: what was heard, what the model wrote, and what was said. In this project:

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

Return only what fits into JSON. Write a day as `2026-06-30` and a time as `2026-06-30T15:30`, in the time zone of your
company. Many database drivers have types of their own for amounts and dates, so convert those.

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
            db.execute("UPDATE records SET data = ? WHERE number = ?",
                       (_data({**records[record_id], **result.update}), _number(record_id)))
            for record in result.create:  # the database gives it a number, because the one from the rules may be taken
                db.execute("INSERT INTO records (kind, customer, data) VALUES (?, ?, ?)",
                           (record["kind"], account_id, _data(record)))
            db.execute("INSERT INTO changes VALUES (?, ?, ?)", (key, by, at))
```

With an API instead of a database, send the version that you read along with the change, start again if it's no longer
the current one, and pass `key` as the idempotency key. Then a timeout does no harm either, because the assistant tries
again with the same `key`.

What `change` returns comes from `apply` in your pack's `rules.py`. It knows the action and its details, so add whatever
your system has to be told. Give new records a number of your own, as the example does. The one from the rules may
belong to another customer's record. Callers only hear the reference of their request.

Your system can still say no, for example because somebody else was faster. Raise a `Refusal` before anything is saved.
The caller hears the second text, and the last one tells the model what to do:

```python
raise Refusal("taken", "Somebody just took that time. Which other one works for you?",
              "Ask for another time, and call propose_action again.")
```

The other methods may return something a few seconds old, because `apply` looks again. Keep them fast. Before the
assistant can read a request back, the API calls `find`, `account` and `all`, and the caller waits.

Then:

1. Test the guarantees in the table. Add a `System` to `SYSTEMS` in `tests/test_records.py`. It says how to connect to a
   test system, which two customers and records are there, and what the tests may change. Then run
   `pytest tests/test_records.py`.
2. Use your class in `main`, in `src/api/app.py`. Your system has the customers of one business, so only one scenario
   can run in that deployment. In demo mode the call center keeps its sample customers, which the [live
   evaluations](evaluation.md) need:

   ```python
   app = create_app(config, records=None if config.demo else OurSystem(os.environ["SHOP_DATABASE"]))
   ```

3. Call it on your machine, as one of the customers in your test system:

   ```bash
   SHOP_DATABASE=shop.db DEMO_MODE=false python src/api/app.py
   ```

4. Give the API's identity access to your system. It's the principal in `azd env get-value API_IDENTITY_PRINCIPAL_ID`,
   and `_credential(config)` in `src/api/app.py` signs in with it. Packages go into `src/api/requirements.txt`.
   Settings, such as `SHOP_DATABASE`, go into `env` in `infra/bicep/modules/app.bicep`, or into `settings` in
   `infra/terraform/app.tf`.
5. Set `DEMO_MODE` to `false` and deploy. From then on your customers can call, and nobody gets in with a sample
   customer's code. The customers page then only says that the customers are in your own system, because that's where
   people change them.

To send customers a new code for each call, do it where `src/api/core/identity.py` asks for one: in `_open_keypad` for
calls that go through the API, and before `code_needed` for phone calls that Foundry answers. If you don't know the
number, ask just the same and send nothing.

Calls, tickets, the audit trail, the count of failed attempts and the list of a customer's [earlier
calls](privacy.md#earlier-calls) stay in the call center's own table. The call center doesn't notice when your system
deletes a customer. So don't give their number to somebody else within `RETENTION_DAYS`. If you do, the assistant tells
the new customer what the old one called about, and a callback for the old one shows the new one's data at the desk.

A pack's `models.py` and `samples.py` are still used by the evaluations and in demo mode.

## Write your own page for callers

You can replace our page with your own, for example in the design of your website. The API only talks to pages that it
serves itself, so put yours into `src/api/static/` too.

A call begins when the page opens a WebSocket to `/ws/call`, and it's over when either side closes that with the code
1000. If the connection [just breaks](#when-the-connection-breaks), the page can come back. Sound goes both ways as
binary messages: PCM16, 24 kHz, mono, and from the page at most 9,600 bytes in each. Everything else is JSON with a
`type`. This is what the page sends:

| `type` | With | When |
|---|---|---|
| `sound` | `on`: whether the page plays the assistant's voice. `hears` and `talks`: whether it has a speaker and a microphone | First, and again when something about it changes |
| `played` | `samples`: how much of the sound it got on this call is done, whether it was played or thrown away after `flush` | A few times a second while it plays. **Without it, the API never takes a spoken yes,** because the caller may not have heard the question yet. |
| `text` | `text`, up to 500 characters. `seen`: the `id` of the assistant's last `caption` that was complete (`final`, and not `cut`) when the caller began to type | The caller typed something. **Without `seen`, the API never takes a typed yes,** because the question may not have been on the screen yet. |
| `code` | `code` | The caller typed the six digits on the keypad. Don't send them as `text`, which the assistant reads. |
| `keypad_cancel` | | The caller closed the keypad |
| `confirm`, `decline` | `proposal_id` | The caller pressed the button for yes or no |
| `person` | | The caller wants to talk to a person |
| `hang_up` | | The caller wants to end the call |
| `again` | `id`, `key`, `got` | Only [after the connection broke](#when-the-connection-breaks) |

And this is what it gets:

| `type` | With | What to do with it |
|---|---|---|
| `call` | `id`, `key`, `started_at` | Keep the first two, in case [the connection breaks](#when-the-connection-breaks). Whoever has the key can take over the call, so don't save it. |
| `status` | `stage` (`connecting`, `assistant`, `waiting`, `associate`), `associate`, `on_the_line`, `assistant` | Show who the caller is talking to |
| `working` | `on` | Show that an answer is on its way |
| `caption` | `id`, `speaker`, `text`, `final`, `cut`, and the associate's `name` | Add this line, or replace the one with the same `id`. If it's `final` without a `text`, remove it. |
| `flush` | | Stop playing at once, and throw away what's left |
| `keypad` | `open`, and maybe `account`, `error`, `attempts_left` | Show or hide the keypad |
| `proposal` | `proposal`, with `id`, `read_back` and `status` | While the status is `awaiting_confirmation`, show the sentence with a button for yes and one for no. Let half a second go by before the yes works, because the caller may be about to click on something else there. |
| `notice` | `text`, `aloud` | Show it. With `aloud`, nobody on the line can say it, so read it out if the caller has sound. |
| `behind` | `event` | Only in `DEMO_MODE`: what the assistant and the API do behind the call |
| `ended` | `text`, `call_back`, `aloud`, `over` | Say goodbye with this text. `aloud` means the same as with a `notice`. `over` is false if the call broke off, so the caller may want to call again. |
| `alive` | | Nothing. It comes after three seconds without any other message. If you hear nothing at all for eight seconds, the connection is dead, even if the browser hasn't noticed. |
| `back` | `got`, `count` | Go on with the call, [as described below](#when-the-connection-breaks) |

The API hangs up on a page that sends more than 40 messages in ten seconds. Sound and `played` don't count.

### When the connection breaks

A phone that changes from Wi-Fi to mobile data loses its connection. The API waits 30 seconds for the page to come
back. [`line.js`](../src/api/static/line.js) does that for our page, and yours can import it. If you write your own:

1. From the beginning of the call, keep the JSON messages that you send, except `played`. Count the messages that you
   get, sound included, but without `alive` and `back`.
2. After a break, open a WebSocket to `/ws/call/again`. Your first message is `again`, with the `id` and the `key` of
   the call and your count as `got`. Send nothing else yet, and no sound either. If the message takes longer than five
   seconds to arrive, the API closes the connection with the code 4000. Then open another.
3. The API answers with `back`. Its `got` is how many of your messages it has: send all that came after those, and your
   last `played`. Its `count` is your count from now on. It's higher than yours if an associate said something while you
   were gone, because the API doesn't repeat what people say.
4. The messages that you've missed follow, and the call goes on. If it's over, you get `ended` in place of `back`.

When the caller leaves your page, close the WebSocket with the code 1000. Otherwise it looks like a broken connection,
and the API keeps the line open for 30 seconds.

## Run another scenario, or several

```bash
python scripts/select_scenario.py                                   # lists them
python scripts/select_scenario.py insurance-claims                  # only this one
python scripts/select_scenario.py insurance-claims card-services    # these two, side by side
python scripts/select_scenario.py --all
azd deploy
```

Each scenario has a voice agent of its own in your Foundry project, with the name that's in its pack. If you run more
than one, each has its own pages too: `/insurance-claims/` for callers, `/insurance-claims/desk` for associates, and so
on. Callers choose at `/` whom to call. Staff find [all their pages](../README.md#the-pages) at `/staff`.

| The scenarios share | Each has its own |
|---|---|
| The address, the sign-in, and the people with their roles | Customers, records, calls, requests and audit trail |
| The number of lines, `MAX_LIVE_CALLS` | Desk, queues, supervisor page, and admin page |
| The container, and the table in storage | Limits and switches that supervisors set |
| The settings in [options](options.md) | Voice agent, voice, policy and rules, and the [address for Twilio](telephony.md#twilio-through-the-api) |

A role counts everywhere: an associate can take calls of every scenario. If different people should work for different
scenarios, use [an environment for each](deployment.md#more-than-one-environment). That also keeps an update of one from
ending the calls of the others.

If Twilio sends its calls to the API, every scenario can have a phone number of its own. The address that you put in at
Twilio has the scenario's name in it. So if another scenario should answer a number, create an address on its admin page
and put that in. When a scenario doesn't run any more, callers at its number only hear that an application error has
occurred.

A number that Foundry answers belongs to the first scenario in the list. The others then only take calls from the web
page and through the API.

When you take a scenario away, its agent stays in Foundry, without calls, until you delete it. Its customers and open
requests stay in the table, and they're back when you choose the scenario again. Its calls are deleted when their time
is up, like all others.

### When the number belongs to another agent

This is about a number that Foundry answers. azd can't give it to another agent. So if the first scenario in the list
has a new agent, the deployment stops before it changes anything. With several scenarios, put the one with the number
first. With a single one, there are two ways to go on:

- Keep the agent and its number, and only change what it does:

  ```bash
  azd env set VOICE_AGENT_NAME adventure-works-voice
  azd up
  ```

  The admin page finds calls by the agent's name. So for up to 30 days it also counts the calls of the old scenario,
  without the caller, and those that went to a person stay "Still open".

- [Disconnect the number](telephony.md#disconnect-a-line), run `azd deploy`, and connect it to the new agent the way you
  did the first time.

## Other languages

The assistants speak English, and go on in Spanish when the caller does. `pack.json` says so, under `voice`:

```json
"otherLanguages": { "es-US": "Spanish" }
```

The assistant translates what the API gives it to say. Everything else stays English, and that has limits:

| | On a call in another language |
|---|---|
| The caller's yes | The API can only check English. On the web page, callers have to press **Yes, go ahead**, and the assistant tells them so. On the phone, the API takes the assistant's word, unless it heard a no. |
| What the API says itself | It's in English: the pages, the notice before a phone call, and what callers hear while they wait for an associate. |
| Your people | If the call goes through the API, they see its language on the supervisor page and at the desk. The request for an associate says it too. |

To add a language, put it there with its [code and its
name](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live-language-support), and run `azd deploy`.
Then have somebody who speaks it go through every action. If your associates don't speak it, think about what happens
when one of these callers needs a person. To have English only, remove `otherLanguages`.

### A call center in another language

If most of your callers speak another language, translate everything. The API words part of what callers hear, and
compares their answer with it, so another voice isn't enough. This is what it takes:

| Part | Where |
|---|---|
| Voice and speech recognition | `voice` in `pack.json`: a [voice](https://learn.microsoft.com/azure/ai-services/speech-service/high-definition-voices) and a [language](https://learn.microsoft.com/azure/ai-services/speech-service/voice-live-language-support) |
| Noticing that the caller has finished | `src/agent/voice-agent.yaml`: change `azure_semantic_vad` to `azure_semantic_vad_multilingual` |
| The assistant | The line "Speak English" in `src/agent/base_instructions.md`, and `texts` in `voice-agent.yaml` |
| What the scenario says | `greeting`, `phoneNotice`, `say`, `ask` and `done` in `pack.json`; `say`, `read_back` and `summarize` in `rules.py`; the policy in `knowledge/` |
| What the API says | Each `say` in `src/api/core/`, the notices in `relay.py`, and the sentences at the top of `switchboard.py` and `twilio.py` |
| Numbers, amounts and dates | `src/api/core/speech.py` |
| Search in the policy | `src/api/core/knowledge.py`: it only knows the letters a to z, and English word endings and filler words |
| **Yes and no** | `src/api/core/replies.py`: the words that count as yes, no and doubt, and what an answer may contain besides a yes. `readback.py` next to it knows which words may stand before and after a read-back, and how the assistant may ask again |
| The pages | `src/api/static/` |
| Tests | `calls.json` and `demo.json` in the pack, and the patterns in `evals/calls.py` |

Take the most time for `replies.py`, with somebody who speaks the language. It decides whether a caller agreed to a
change. Translate `tests/test_replies.py` first.

The files in `src/` are the same for every scenario of a deployment. So if you need two call centers in two languages,
give each its own pack and its own environment, with its own address or phone number.
