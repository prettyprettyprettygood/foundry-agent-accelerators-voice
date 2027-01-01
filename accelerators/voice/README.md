# Microsoft Foundry Voice Call Center Accelerator

**Resolve routine calls. Give people the exceptions.** A voice agent answers the call, finds out what the caller needs
and proposes a change. Your API checks who is calling and what policy allows, and writes the sentence that the caller
has to agree to. When a call needs a person, an associate gets it with everything prepared.

[See it run](#see-it-run) · [Quickstart](#quickstart) · [Adapt it](#adapt-it-to-your-scenario) ·
[Production path](docs/production-readiness.md)

## Why this matters

Many calls are about something small that a written policy has already decided: cancel an order that isn't packed yet,
lock a lost card, unlock an account. Callers still wait in a queue for that, and associates have less time for the calls
where somebody has to think.

An assistant can take these calls right away and at any hour, as long as it can't do more than policy allows. That's
what this accelerator is about. The model leads the conversation, but every change goes through the rules in your API.

Start with [one kind of call](docs/design-decisions.md#which-calls-to-start-with), and let associates approve every
change. Compare that with how it goes today: **Do callers get help sooner? Do fewer of them call again? How often does
an associate have to correct what the assistant prepared?** If the answers are good, let the assistant make routine
changes on its own, up to a limit. Supervisors can lower that limit, or take the changes away from it again, while calls
are going on.

## See it run

Casey wants to cancel an order. Policy allows it, so Ava, the assistant, reads back what will happen and waits for a
yes. The second request is for boots that are past the return window, and Ava can't do that one. The panel on the right
is for demos: callers don't have it in production.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/call-dark.gif">
  <img alt="The caller's page in six steps. Casey asks Ava to cancel the helmet order, gives the account number and types a code on a keypad. Ava reads back the order and the refund of $89, Casey agrees, and a reference number appears. Casey then asks to return hiking boots, and Ava explains that they are outside the 30-day return window and offers an associate. From the second step on, a panel next to the call lists each tool call and each policy decision." src="docs/media/call-light.gif" width="100%">
</picture>

Morgan's return costs more than Ava may approve. Kim, an associate, joins the same call and decides.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/handoff-dark.gif">
  <img alt="The hand-off in five steps. Ava tells Morgan that an associate has to approve a refund of $640. At the associate desk, Kim sees who is calling, why, the prepared return and the policy passages behind it. Kim takes the call, talks to Morgan and approves the return. Morgan sees the reference number, and the audit trail names Kim." src="docs/media/handoff-light.gif" width="100%">
</picture>

Supervisors see how it's going: every call, how many were resolved, how callers felt, how long they waited for an answer
and what the calls cost. The numbers come from [the traces that Foundry writes](docs/operations.md#the-admin-page) for
every conversation. How callers felt is judged by a second model, which you
[turn on](docs/evaluation.md#score-real-calls) for about half a cent a call.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/admin-dark.png">
  <img alt="The admin page. Eight tiles show the number of calls, the resolution rate, how many calls Ava resolved alone, completed tasks, positive sentiment, the reply time, the cost of a call and the calls with errors. Below them are three charts with calls, resolution rate and sentiment for each day, a list of every call with a search field and filters, and the reasons why callers needed a person." src="docs/media/admin-light.png" width="100%">
</picture>

These were recorded with the simulator that you can [run on your machine](#run-it-locally). It types scripted answers
and doesn't use an AI model. The rules, the desk and the audit trail are the real ones. The calls on the admin page are
made up, so its numbers say nothing about how good Ava is.

## How it works

<a href="docs/architecture.md">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/hero-dark.svg">
    <img alt="How it works: a caller asks for something in the browser or on the phone, a Foundry voice agent proposes a change, the API enforces policy in code, the caller agrees to the exact words, and people step in when policy or the caller asks for it." src="docs/diagrams/hero-light.svg" width="100%">
  </picture>
</a>

1. **The agent talks and proposes.** It's a Foundry voice agent, which listens, speaks and stops when it's interrupted.
   It reaches your data through nine tools and nothing else. With them it can look up records and policy, propose a
   change, and get a person. Once callers have proved who they are, it also knows [what they called about
   before](docs/privacy.md#earlier-calls).
2. **The API decides.** It checks the caller's identity, the rules and the limits, and it words the sentence that the
   caller has to agree to, with every detail that counts. Right before the change it checks the rules again. The model
   can't skip any of that, whatever a caller talks it into. The API also listens to the call and makes sure that the
   caller really agreed. It only has to believe the assistant about that on the phone: when [Foundry answers by
   itself](docs/telephony.md#choose-a-line), or when the caller speaks [another
   language](docs/customization.md#other-languages).
3. **People own the exceptions.** The desk shows an associate who is calling, why, and what is ready to approve. They
   join the call at the desk or [on their own phone](docs/forwarding.md), whether the caller is in the browser or on the
   phone. If Foundry answers the phone by itself, callers are transferred or called back instead.

[Architecture](docs/architecture.md) shows what runs where, and what happens when something fails. The [call
walkthrough](docs/call-walkthrough.md) follows one call through the code and links every rule to its test. [Design
decisions](docs/design-decisions.md) compares the options, in case yours should be different.

## Quickstart

All companies, customers and orders in here are made up, and no money moves. Read [Production
readiness](docs/production-readiness.md) before real customers call.

Clone the repository and run every command from `accelerators/voice`.

### Run it locally

You need Python 3.11 or later, and nothing in Azure.

```bash
python3 -m venv .venv          # on Windows: python -m venv .venv
source .venv/bin/activate      # on Windows: .venv\Scripts\activate
pip install -r src/api/requirements.txt
python src/api/app.py
```

Open <http://localhost:8000>, pick Casey Jensen, start the call and choose "Cancel my helmet order". Then call as Morgan
Lee and choose "I want to send back the touring wheelset". That one ends at the associate desk, so open
<http://localhost:8000/desk> in a second window and take the call.

You type instead of talking, because a simulator with scripted answers takes the place of the AI model. There is no
sign-in, and everything is gone when you stop the app.

### The pages

Callers and staff come in through different doors. Callers open <http://localhost:8000>, and nothing there leads any
further. Staff open <http://localhost:8000/staff>, which has the pages that their role opens. In a demo it also has four
test users, so that you can see what each role is for:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/start-dark.png">
  <img alt="The start page for staff. On the left you choose who you are: yourself, Alex Wilber the associate, Miriam Graham the supervisor, Irvin Sayers the admin, or Patti Fernandez without a role. On the right are four call centers with five pages each. Miriam can open all but the customers page, which has a lock, because it's for admins." src="docs/media/start-light.png" width="100%">
</picture>

| Page | Open it as | What to try |
|---|---|---|
| Associate desk, `/desk` | Alex Wilber, Associate | Take a call that Ava passed on, and approve what Ava prepared |
| Supervisor page, `/supervisor` | Miriam Graham, Supervisor | Read along in a call, lower a limit, or switch Ava off |
| Admin page, `/admin` | Miriam Graham, or Irvin Sayers, Admin | See how many calls were resolved, how long they took and what they cost. It starts with a month of made-up ones |
| Customers page, `/customers` | Irvin Sayers | Add a customer with a code and an order, then call as that customer |
| Assistant page, `/assistant` | Miriam Graham, or Irvin Sayers | See everything that Ava can answer, look up and change, and when a person takes over |
| Any of these | Patti Fernandez, who has no role | See what somebody gets who isn't allowed in |

A test user can't sign in. In Azure you sign in as yourself, and [whoever has the role
Tester](docs/security.md#test-users) can then work as one of them. The audit trail names both.

The picture shows all four scenarios at one address. You start with retail alone, and can [add the
others](docs/customization.md#run-another-scenario-or-several).

### Deploy it to Azure

You need a subscription where you can create resources and assign roles, the right to register an application in
Microsoft Entra ID, [azd](https://learn.microsoft.com/azure/developer/azure-developer-cli/install-azd) 1.37.0 or later,
and Python. You don't need Docker. [Before you start](docs/deployment.md#before-you-start) has the details.

```bash
azd auth login
azd env new contoso-calls
azd up
```

azd prints two addresses, one for callers and one for staff. Open the first, sign in and talk to Ava. [Check that it
works](docs/deployment.md#check-that-it-works) has a first round to try, and shows how to let colleagues in. To connect
a phone number, see [telephony](docs/telephony.md). [Take it down](docs/deployment.md#take-it-down) shows how to remove
it all again.

We deployed it to Azure in December 2026, and all 75 test calls passed there, typed and by voice. [What has been
tested](docs/deployment.md#what-has-been-tested) also says what nobody has tried yet, such as Terraform.

**What it costs.** At list prices in East US 2, the deployment costs about **$37 a month when nobody calls**, mostly for
the API, which has to run all the time. Each **minute of a call costs about $0.07**, or less than half of that with the
smaller model. A day of trying it out, with ten calls of three minutes, comes to about $4. Phone companies charge extra.
See [Cost](docs/cost.md) for how this was measured and calculated.

## Adapt it to your scenario

Everything about one kind of call is in one folder in [`scenarios/`](scenarios/README.md): the company, the assistant,
the policy, the rules that enforce it, sample customers and test calls. Four are included: **retail orders**, **car
insurance claims**, an **IT service desk** and **card services**. Choose one or several, and restart the app:

```bash
python scripts/select_scenario.py insurance-claims
python scripts/select_scenario.py --all
```

With several, each has its own address, assistant, customers and desk. In Azure, [`azd
deploy`](docs/customization.md#run-another-scenario-or-several) does the rest.

To write your own, follow the [guide](docs/adapt-to-your-scenario.md), which builds a small scenario from the first file
to the last test. Or ask your coding assistant for a new scenario: the repository has a skill for that,
**voice-new-scenario**.

Customers and their records are in Azure Table Storage, behind an API that checks every value and every role, and writes
down who changed what. Admins look after them on the customers page. If you have an order system or a CRM, [connect
it](docs/customization.md#connect-your-own-system) instead. That takes one class, and the assistant, the rules and the
desk stay the same.

Each scenario comes with test calls that try to get around its rules, too. They run without Azure in less than a minute,
or [against the real voice agent](docs/evaluation.md) before you release a change.

## Documentation

| I want to... | Start here |
|---|---|
| Decide if this fits my calls | [Is this a fit?](docs/adapt-to-your-scenario.md#is-this-a-fit) and [design decisions](docs/design-decisions.md) |
| Understand what runs where | [Architecture](docs/architecture.md) and the [call walkthrough](docs/call-walkthrough.md) |
| Deploy or change settings | [Deployment](docs/deployment.md), [options](docs/options.md) and [troubleshooting](docs/troubleshooting.md) |
| Answer a phone number | [Telephony](docs/telephony.md) |
| Call associates on their mobile phones and landlines | [Call forwarding](docs/forwarding.md) |
| Hand callers to Linphone, desk phones or a contact center | [Phones for associates](docs/associate-phones.md) |
| See how calls go | [The admin page](docs/operations.md#the-admin-page) and [scores for real calls](docs/evaluation.md#score-real-calls) |
| Add customers, or connect my own system | [The customers page](docs/operations.md#the-customers-page) and [connect your own system](docs/customization.md#connect-your-own-system) |
| Change what the assistant may do | [Scenarios](scenarios/README.md), [customization](docs/customization.md) and [evaluation](docs/evaluation.md) |
| Prepare for real customers | [Production readiness](docs/production-readiness.md), [security](docs/security.md), [privacy](docs/privacy.md), [operations](docs/operations.md) and [cost](docs/cost.md) |

## Contributing and support

See [how to contribute](docs/contributing.md), and [how to report a vulnerability](../../SECURITY.md). This sample is
provided as-is under the [MIT License](../../LICENSE) and is not an officially supported Microsoft product.

## Responsible AI

See the [transparency FAQ](docs/transparency-faq.md) for intended uses, limits, and how it was evaluated.
