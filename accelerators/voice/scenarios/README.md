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

The file `ACTIVE` names the scenario that runs. This changes it:

```bash
python scripts/select_scenario.py insurance-claims
```

Restart the app afterwards. In Azure it takes [another command](../docs/customization.md#switch-to-another-scenario),
and you have to think of the phone number if there is one.

To change one of these scenarios, see [customization.md](../docs/customization.md). To write your own, follow
[adapt-to-your-scenario.md](../docs/adapt-to-your-scenario.md), which has a small example from the first file to the
last test.

## What's in a folder

| File | What it's for |
|---|---|
| `pack.json` | Names, records, actions, limits, queues and the voice. [All its keys](#packjson) are below. |
| `instructions.md` | Tells the model how to talk, what callers want and which tool to use for it. It has the headings `# Personality`, `# What callers want` and `# Good to know`. |
| `knowledge/*.md` | The policy, in [numbered passages](../docs/customization.md#change-the-policy). The assistant answers questions from it, and associates see the passages behind a request. |
| `rules.py` | The same policy as code. `evaluate` [decides](../docs/customization.md#change-a-rule-or-a-limit), `read_back` words what the caller agrees to, `apply` says what changes, and `summarize` turns a record into a sentence. |
| `records.json` | Sample customers and their records, until you [connect your own system](../docs/customization.md#connect-your-own-system). `"@-3"` is a date three days ago, so the samples never get old. |
| `demo.json` | The customers and sentences that the caller page suggests. The simulator also finds here which words mean what, and a voice agent in Foundry doesn't need that. |
| `calls.json` | [Test calls](../docs/evaluation.md#add-a-test-call) for the evaluations. |

The API checks these files when it starts, all but `calls.json`, and stops with a list of what's wrong. `python
scripts/select_scenario.py --check` does the same for every scenario without starting anything, and includes the test
calls. It finds typos, dates that aren't dates and names that don't match. Whether the rules say what the policy says is
up to [your tests](../docs/customization.md#add-an-action).

## pack.json

Keys in *italics* are optional.

| Key | What it says |
|---|---|
| `id` | The name of the folder |
| `title`, `industry`, `summary` | What kind of call center it is. Callers see the title and the summary before the call. |
| `company`, `assistant` | Who answers. The greeting has to name both. |
| `timeZone` | Where the company is, such as `America/New_York`. That decides which day is "today". |
| `agentName` | The voice agent's name in Foundry, unless you set [`VOICE_AGENT_NAME`](../docs/options.md#the-assistant) |
| `greeting` | The first thing callers hear. It has to say "virtual assistant". |
| `account` | How callers say who they are. `label` and `example` are what the pages and the model see, and `hint` goes into the question. `pattern` is a regular expression for the number without dashes. |
| `records` | The kinds of records, such as orders. Each has a `label`, a `plural` and `fields`, the fields that the model gets, with a name for each. Whatever isn't listed, such as `desk_note`, stays with associates. |
| `actions` | [What can be changed](#actions) |
| *`limits`* | Numbers that supervisors can change during operation, up to `max`. Each has a `label`, a `value` to start with and a *`unit`*, such as `USD` or `days`. `rules.py` reads them from `context.limits`. |
| `queues`, `defaultQueue` | The teams that callers can be passed on to. Each has a `label` and `slaMinutes`, the time in which somebody should pick up. |
| *`reasons`* | [Why a caller needs a person](#reasons), in addition to the ones that every scenario has |
| `voice` | `name` is one of the [voices in Azure](https://learn.microsoft.com/azure/ai-services/speech-service/language-support?tabs=tts), `language` looks like `en-US`, and `phrases` lists words that speech recognition should expect, such as product names. |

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
`"today"`. *`required`* is `false` if the assistant can go on without an answer. *`note`* is `true` for text that is
only information for associates, such as a description of the problem. Callers hear every other detail [before they
agree](../docs/customization.md#add-an-action). If two actions have a parameter with the same name, it has to mean the
same in both.

In free text, numbers with six digits or more are [replaced with dots](../docs/privacy.md#what-is-kept), because callers
say codes and card numbers out loud. If you need such a number, such as a phone number or a meter reading, give it a
parameter of its own with a *`pattern`*. Then it stays as it is.

### Reasons

Every scenario can pass a caller on because they asked for a person (`caller_request`), policy leaves the decision to
one (`policy_review`), they couldn't be verified (`verification_failed`), they complain (`complaint`), somebody is in
danger (`urgent`), or the assistant can't go on (`technical_problem`). `supervisor` is for a supervisor who steps in.

Add your own, or give one of these another text. A reason has a `label` and a `priority` (1 is picked up first). Give it
a *`queue`* if one team takes all of these calls. Otherwise the last decision picks the team, or `defaultQueue` does.
*`say`* is what the caller hears first, before they're told that somebody is on the way.
