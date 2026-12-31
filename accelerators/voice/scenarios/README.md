# Scenarios

Everything that belongs to one kind of call is in one folder here: the company, the assistant, what callers can have
changed, the policy, and the rules that enforce it. The API, the pages and the Azure resources are the same for all of
them.

| Folder | Callers want to | Who answers |
|---|---|---|
| [`retail-orders`](retail-orders/README.md) | Find an order, cancel it, send it somewhere else, return something | Ava, at Adventure Works |
| [`insurance-claims`](insurance-claims/README.md) | Report damage to a car, book an inspection, get a rental car | Emma, at Contoso Insurance |
| [`it-service-desk`](it-service-desk/README.md) | Get back into an account, get software, report a problem | Andrew, at Fabrikam |
| [`card-services`](card-services/README.md) | Lock or replace a card, dispute a charge, get out of a late fee | Brian, at Woodgrove Bank |

Each page says who decides what, and what to say as which sample customer. Companies, customers and policies are made
up. The policies show how rules work, so don't take them as advice for your industry.

The file `ACTIVE` names the ones that run, one on each line. If Foundry answers your phone number, the first one gets
those calls. This changes the file:

```bash
python scripts/select_scenario.py insurance-claims card-services    # or --all
```

Restart the app afterwards. In Azure it takes [another
command](../docs/customization.md#run-another-scenario-or-several), and you have to think of the phone number if Foundry
answers one.

`team.py` has the [test users](../docs/security.md#test-users) of the demo, from an associate to an admin. They're the
same for all scenarios.

To change one of these scenarios, see [customization.md](../docs/customization.md). To write your own, follow
[adapt-to-your-scenario.md](../docs/adapt-to-your-scenario.md), which has a small example from the first file to the
last test.

## What's in a folder

| File | What it's for |
|---|---|
| `pack.json` | Names, records, actions, limits, queues and the voice. [All its keys](#packjson) are below. |
| `models.py` | [What customers and their records consist of](#modelspy). The API checks everything that it stores against these classes, and the customers page gets its forms from them. |
| `instructions.md` | Tells the model how to talk, what callers want and which tool to use for it. It has the headings `# Personality`, `# What callers want` and `# Good to know`. |
| `knowledge/*.md` | The policy, in [numbered passages](../docs/customization.md#change-the-policy). The assistant answers questions from it, and associates see the passages behind a request. |
| `rules.py` | The same policy as code. `evaluate` [decides](../docs/customization.md#change-a-rule-or-a-limit), `read_back` words what the caller agrees to, `apply` says what changes, and `summarize` turns a record into a sentence. |
| `samples.py` | [Made-up customers](#samplespy) and their records for the demo |
| `demo.json` | What the caller page suggests, and [what the simulator understands](#demojson). A voice agent in Foundry doesn't need it. |
| `calls.json` | [Test calls](../docs/evaluation.md#add-a-test-call) for the evaluations. |

The API checks these files when it starts, all but `calls.json`, and stops with a list of what's wrong. `python
scripts/select_scenario.py --check` does the same for every scenario without starting anything, and includes the test
calls. It finds typos, dates that aren't dates and names that don't match. Whether the rules say what the policy says is
up to [your tests](../docs/customization.md#add-an-action).

Customers and their records aren't files. They're in the call center's own table, where calls change them and admins
look after them on the customers page, until you [connect your own
system](../docs/customization.md#connect-your-own-system).

## pack.json

Keys in *italics* are optional.

| Key | What it says |
|---|---|
| `id` | The name of the folder |
| `title`, `industry`, `summary` | What kind of call center it is. Callers see the title and the summary before the call. |
| `company`, `assistant` | Who answers. The greeting has to name both. |
| `timeZone` | Where the company is, such as `America/New_York`. That decides which day is "today", and what time it is for the rules. |
| `agentName` | The voice agent's name in Foundry, unless you set [`VOICE_AGENT_NAME`](../docs/options.md#the-assistant) |
| `greeting` | The first thing callers hear. It has to say "AI assistant". |
| `account` | How callers say who they are. `label` and `example` are what the pages and the model see, and `hint` goes into the question. The `example` has to be a number that nobody has, because the assistant may say it to any caller. `pattern` is a regular expression for the number without dashes. *`person`* is what the customers page calls somebody, such as `employee`, if they aren't customers. |
| `records` | The kinds of records, such as orders. Each has a `label`, a `plural` and `fields`, the fields that the model gets, with a name for each. Whatever isn't listed, such as `desk_note`, stays with associates. |
| `actions` | [What can be changed](#actions) |
| *`limits`* | Numbers that supervisors can change during operation, up to `max`. Each has a `label`, a `value` to start with and a *`unit`*, such as `USD` or `days`. `rules.py` reads them from `context.limits`. |
| `queues`, `defaultQueue` | The teams that callers can be passed on to. Each has a `label` and `slaMinutes`, the time in which somebody should pick up. |
| *`reasons`* | [Why a caller needs a person](#reasons), in addition to the ones that every scenario has |
| `voice` | `name` is one of the [voices in Azure](https://learn.microsoft.com/azure/ai-services/speech-service/language-support?tabs=tts), `language` looks like `en-US`, and `phrases` lists words that speech recognition should expect, such as product names. *`otherLanguages`* are the ones that callers can change to during the call, with a name for each: `{"es-US": "Spanish"}`. *`pronounce`* is for names that the voice says wrong, with how they sound: `{"Kiruna": "kee roo nah"}`. Upper and lower case count. "Kiruna's" is covered, but a plural needs an entry of its own. |
| *`phoneNotice`* | What callers hear before anything else when [your app carries the phone call](../docs/telephony.md). By default it says that the call may be monitored and kept. |

### Actions

| Key | What it says |
|---|---|
| `label` | What the pages call it |
| `description` | Tells the model when to use it |
| `kinds` | The kinds of records it changes |
| `done` | What callers hear afterwards. `{record}` stands for the number of the record, and the name of a required parameter for its value, such as `{day}`. |
| *`mode`*, *`phone`* | With `"assist"`, an associate approves it every time, on all calls or only on the phone |
| *`params`* | What the assistant has to find out first |

Each parameter has a `type` (`string` or `integer`), a `description` for the model, and `ask`, the question to the
caller when it's missing or doesn't fit. What fits is up to *`enum`*, *`pattern`*, *`maxLength`*, *`minimum`* and
*`maximum`*. For a day, use the type `string` with *`format`* `"date"`. *`earliest`* and *`latest`* can then be
`"today"`. If something doesn't fit, callers first hear why. For most of these keys that sentence is built in, such as
"It can't be in the past." For a *`pattern`* you have to write it, in *`explain`*: "A phone number has ten digits."

The assistant may ask callers to choose from an *`enum`*. If your categories mean nothing to them, tell it in
`description` how to find the right one: "Work it out from what the caller says. Hail or a fallen branch is weather."

*`from`* names a list in the record, such as the `items` of an order. If there's only one, the API takes its `name`,
and nobody gets asked which one they mean.

*`required`* is `false` if the assistant can go on without an answer. *`note`* is `true` for text that is only
information for associates, such as a description of the problem. Callers hear every other detail [before they
agree](../docs/customization.md#add-an-action). If two actions have a parameter with the same name, it has to mean the
same in both.

In free text, numbers with six digits or more are [replaced with dots](../docs/privacy.md#what-is-kept), because callers
say codes and card numbers out loud. If you need such a number, such as a phone number or a meter reading, give it a
parameter of its own with a *`pattern`*. Then it stays as it is.

The assistant doesn't always spell a name in free text the way you do. In one test call it wrote "DataWorkbench" for the
data workbench, and the caller heard that it's not in the catalog. If a rule depends on such a name, list the choices in
*`enum`*, or allow for other spellings in `rules.py`.

### Reasons

Every scenario can pass a caller on because they asked for a person (`caller_request`), policy leaves the decision to
one (`policy_review`), they couldn't be verified (`verification_failed`), they complain (`complaint`), somebody is in
danger (`urgent`), or the assistant can't go on (`technical_problem`). `supervisor` is for a supervisor who steps in.

Add your own, or give one of these another text. A reason has a `label` and a `priority` (1 is picked up first). Give it
a *`queue`* if one team takes all of these calls. Otherwise the last decision picks the team, or `defaultQueue` does.
*`say`* is what the caller hears first, before they're told that somebody is on the way.

## models.py

One class for customers and one for each kind of record. At the end, `CUSTOMER, RECORDS = Customer, (Bill,)` says which
ones they are. These fields are always there:

| Field | What it says |
|---|---|
| `id` | The number that callers say. A customer's has to look like the `example` in `pack.json`. If an admin leaves it empty, the API makes one up that looks like that. |
| `name` | The customer's name |
| `phone` | Where associates can call the customer back. It can be left out. |
| `kind` | Which of the kinds in `pack.json` a record is |
| `date` | When a record is from. If a customer has many, the assistant sees only the newest, and any other when the caller says its number. |
| `desk_note` | A note about a customer or a record that only associates see. It can be left out. |

`example` in a record's class is a number like it has, such as `BL-6021`. Every other field is for your rules. Give it
one of these types from `core.models`:

| Type | What fits |
|---|---|
| `Text`, `Note` | Up to 200 or 1,000 characters |
| `Number` | Letters and digits, such as `VH-5512`, for the number of something else |
| `Phone` | A phone number |
| `Day`, `Moment` | `2026-06-30` or `2026-06-30T15:30`. Your rules get them as text in exactly this form, so they can compare them. |
| `Money` | An amount in dollars, from zero to a million |
| `YesNo` | `yes` or `no`, for something that a caller answers |
| `Literal["open", "paid"]` | One of these |
| `int`, `float`, `bool` | Numbers, or whether something applies |
| `list[Item]`, `dict[Text, Text]` | Several of one type or of a `Shape` with fields of its own, or names with a text for each |

A field can be left out if it ends with `| None = None`. If two fields depend on each other, add a validator: "A
delivered order needs the day it was delivered." Whoever makes that mistake reads the sentence. There's an example of
that, of a list and of names with a text in [`retail-orders/models.py`](retail-orders/models.py).

If you add a field, records that are already in the table don't have it, so rules should read it with `record.get(…)`.

## samples.py

`build` returns the customers that everybody can call as in the demo. Each `Sample` has a `customer`, their `records`
and the six digits in `code` that prove who they are. The API stores only a hash of them. `day(-3)` is the day three
days ago, and `day.working(5)` is in five days, or on the Monday after that if it's a weekend.

- The API puts them into its table when it starts with [`DEMO_MODE`](../docs/options.md), next to the customers that
  admins added.
- Their dates move along every day, until a call or an admin changes a record. That one stays as it is.
- **Put the sample data back**, on the customers page and on the supervisor's page, undoes all of these changes.
  Customers that admins added stay.
- Without `DEMO_MODE` the API deletes them. Otherwise people could get in with a code from a public repository.

## demo.json

| Key | What it says |
|---|---|
| `callers` | The customers that the caller page offers: their `account`, something `about` them, and what they can `try` to say |
| `suggestions` | Sentences that work for every caller |
| `intents` | What a sentence means. Only the simulator needs them, because it has no language model. |

The simulator goes through the intents from top to bottom and takes the first one that fits, so put special ones above
general ones. An intent has an `id`, a pattern in `match` and one of the five keys after it:

| Key | What it says |
|---|---|
| `match` | A regular expression for words that have to be in the sentence. It doesn't matter if they're upper or lower case. |
| *`action`* | Propose this action from `pack.json`. |
| *`lookup`* | `true`: say how things are with the caller's record. |
| *`policy`* | `true`: read out the passage of the policy that fits best. |
| *`handoff`* | Get a person at once, for this [reason](#reasons), without asking who is calling. |
| *`tool`* | Use a tool that [you added](../docs/customization.md#add-a-tool). With `"lookup": true` next to it, the simulator finds the caller's record first and passes its number on as `record_id`. |
| *`details`* | For an *`action`* or a *`tool`*: the words for each value of a parameter, such as `"details": {"reason": {"lost": "\\blost\\b"}}`. With `"details": {"problem": "said"}`, the value is all that the caller says. |

The days, whole numbers and free text of an action work without *`details`*. For a phone number, add one entry for each
number that somebody can say in the demo. A tool gets only what's in *`details`*. The simulator doesn't ask for what is
missing, so it has to be in the same sentence.

The simulator finds the caller's record by its number, or by words that are in the sentence and in what `summarize`
says about the record. If it can't tell two records apart, it asks. A day helps only if nothing else does: in "move my
check-up to Friday", it's not the day of the check-up.
