# AGENTS.md

A guide for coding agents such as GitHub Copilot, Claude Code, Cursor and Codex: where things are, what has to stay
true, and how to check a change. People will want to start with [README.md](README.md).

## What this is

A call center on Microsoft Foundry. A **voice agent** in Foundry talks to the callers. The **API** in this folder gives
it its tools, and decides what it may do. What the assistant can't settle goes to an associate.

```text
browser ─────────► API ─► voice agent ─► the API's tools, over MCP ─► rules ─► records
phone ─► Twilio ─► API ─► the same way
phone ─► Twilio or Teams Phone ─► voice agent ─► the same tools, if Foundry answers the phone itself
associate or supervisor ─► API: the desk ─► rules ─► records
```

Everything about one business is in one folder in `scenarios/`. Four are included: `retail-orders` (the default),
`insurance-claims`, `it-service-desk` and `card-services`. On your machine, a scripted simulator takes the place of the
voice agent, so everything but the model runs without Azure.

## Where things are

| Path | What is there |
|---|---|
| [`scenarios/<pack>/`](scenarios/README.md) | One business: settings, what its records consist of, instructions, rules, policy, sample data and test calls. `scenarios/ACTIVE` names the ones that run, and `scenarios/team.py` has the test users of the demo. |
| [`src/agent/`](src/agent) | The assistant, for every scenario: its definition (`voice-agent.yaml`), its common instructions (`base_instructions.md`) and the tools it may call (`tools.json`) |
| [`app.py`](src/api/app.py), [`routes.py`](src/api/routes.py), [`guards.py`](src/api/guards.py), [`config.py`](src/api/config.py) | How the API is put together, its routes and who may use them, checks for every request, and settings from the environment |
| [`tools.py`](src/api/core/tools.py), [`engine.py`](src/api/core/engine.py) | The assistant's tools: how the model sees them, and what they do |
| [`identity.py`](src/api/core/identity.py), [`actions.py`](src/api/core/actions.py), [`consent.py`](src/api/core/consent.py) with [`readback.py`](src/api/core/readback.py) and [`replies.py`](src/api/core/replies.py), [`settings.py`](src/api/core/settings.py) | What the API enforces: who is calling, whether a change is allowed, whether the caller agreed, and what a supervisor has restricted |
| [`pack.py`](src/api/core/pack.py) with [`pack_check.py`](src/api/core/pack_check.py), [`knowledge.py`](src/api/core/knowledge.py) | Loads a scenario, and finds the mistakes in its files. The policy, with only what is in force today |
| [`models.py`](src/api/core/models.py), [`customers.py`](src/api/core/customers.py), [`demo_data.py`](src/api/core/demo_data.py) | What customers and records can consist of, how admins look after them, and the made-up ones for the demo |
| [`records.py`](src/api/core/records.py) | Customers and their records, as calls read and change them. Another class can take its place, to connect another system. |
| [`store.py`](src/api/core/store.py), [`calls.py`](src/api/core/calls.py), [`handoff.py`](src/api/core/handoff.py), [`housekeeping.py`](src/api/core/housekeeping.py) | Storage, calls with their audit trail, requests for associates, and what gets deleted when. What is saved first also says what has to follow, so every step can be repeated after an error. |
| [`memory.py`](src/api/core/memory.py) | What a customer called about before, for the assistant and for the desk |
| [`relay.py`](src/api/core/relay.py), [`line.py`](src/api/core/line.py), [`conversation.py`](src/api/core/conversation.py) with [`turns.py`](src/api/core/turns.py) and [`playback.py`](src/api/core/playback.py), [`links/`](src/api/core/links) | A live call from the browser or through Twilio, the connection to the caller's page and what happens when it breaks, whose turn it is and how much the caller has heard, and the other end of it: Foundry or the simulator |
| [`twilio.py`](src/api/core/twilio.py), [`phone_line.py`](src/api/core/phone_line.py), [`phone_address.py`](src/api/core/phone_address.py), [`announcer.py`](src/api/core/announcer.py), [`mulaw.py`](src/api/core/mulaw.py) | Phone calls that Twilio sends to the API: what Twilio is told to do, the sound and the keypad, the address with its password, the sentences that the API speaks itself, and the sound format of the phone network |
| [`people.py`](src/api/core/people.py), [`auth.py`](src/api/core/auth.py), [`team.py`](src/api/core/team.py) | Who works here, with which roles, how the API finds that out, and the test users that a tester can work as |
| [`desk.py`](src/api/core/desk.py), [`switchboard.py`](src/api/core/switchboard.py) | What associates and supervisors can do, and who is on the line |
| [`phones.py`](src/api/core/phones.py), with [`sip.py`](src/api/core/sip.py) and [`rates.py`](src/api/core/rates.py) | Associates' phones. `sip.py` runs in a process of its own and is the only file that uses the SIP library. |
| [`forwarding.py`](src/api/core/forwarding.py), with [`dialer.py`](src/api/core/dialer.py), [`phone_numbers.py`](src/api/core/phone_numbers.py) and [`twiml.py`](src/api/core/twiml.py) | Calls to associates on ordinary phone numbers: whose phone rings next, the call through Twilio's API until somebody presses 1, the list that admins keep, and the XML that tells Twilio what to do |
| [`report.py`](src/api/core/report.py), with [`traces.py`](src/api/core/traces.py) and [`samples.py`](src/api/core/samples.py) | What the admin page counts. It gets the calls from Foundry's traces, or makes up sample calls. |
| [`drafts.py`](src/api/core/drafts.py) | A test call from a real one, without the customer |
| [`profile.py`](src/api/core/profile.py) | What the assistant can do, for people who don't read the scenario's files |
| [`src/api/static/`](src/api/static) | The pages, in plain HTML, CSS and JavaScript without a build step. All colors are in `theme.css`. |
| [`infra/`](infra) | The same Azure resources twice, in `bicep/` and `terraform/`. Alerts and the workbook are in `shared/`. |
| [`scripts/hooks/`](scripts/hooks) | What azd runs before and after a deployment. `score_calls.py` has Foundry score the calls, if `SCORE_CALLS` is on. |
| [`evals/`](evals), [`scripts/perf/`](scripts/perf) | Test calls, offline and live, attacks on the API, and a measurement of how many calls one replica can carry |
| [`tests/`](tests) | One file for each subject. `running.py` starts the real app, and `stand_in.py` plays Microsoft's half of a call. |
| [`docs/`](docs) | [architecture.md](docs/architecture.md) explains how it all works together, [options.md](docs/options.md) lists every setting. The pictures are made by scripts, `docs/diagrams/draw.py` and `scripts/record_media.py`. |

Each Python and JavaScript file says at the top what it does.

## Commands

Run them from this folder. None needs Azure.

```bash
python3 -m venv .venv && source .venv/bin/activate    # Windows: python -m venv .venv, then .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m playwright install chromium firefox webkit  # the browser tests are skipped without them

python -m pytest -q                                   # all tests, about ten minutes
python evals/run_evals.py                             # the test calls and over 400 attacks, about half a minute
ruff check .
python src/api/app.py                                 # the call center, at http://localhost:8000
python scripts/hooks/voice_agent.py --show            # the assistant exactly as azd deploys it
```

Run the small test first, and everything before you finish.

| After a change to | Run |
|---|---|
| a scenario | `pytest -q tests/test_packs.py tests/test_agent_definition.py` and `python evals/run_evals.py --pack <pack> --show` |
| `src/agent/`, `scripts/hooks/` | `pytest -q tests/test_agent_definition.py tests/test_hooks.py tests/test_score_calls.py` |
| `src/api/` | the test file of the same name, if there is one, then `pytest -q tests/test_live_calls.py tests/test_access.py` and `python evals/run_evals.py` |
| `src/api/static/` | `pytest -q tests -k "page or engines"`, which includes Firefox's and Safari's engine |
| `infra/`, `azure.yaml`, or a setting | `pytest -q tests/test_repo.py`, then [Bicep and Terraform](docs/contributing.md#before-you-open-a-pull-request) |
| `docs/`, or code that the docs quote | `pytest -q tests/test_repo.py tests/test_guides.py` |

## What has to stay true

1. **The assistant proposes, and the API decides.** Instructions are requests to a model. Whatever must never happen
   belongs in the scenario's `rules.py` or in `core/`, with a test.
2. **Nothing changes without a yes**: from the caller, to the sentence that the API worded, or from a person at the
   desk. In calls that go through the API, `consent.py` works it out from what was said. The assistant's word only
   counts when a phone caller speaks another language, or when Foundry answers the phone and the API can't hear them.
   Risky actions go to a person in every phone call. The sentence contains every detail that a decision depends on,
   because the assistant may have understood one wrong.
3. **A code from the keypad never reaches the model**, and never our own logs, events or traces. The model does hear a
   code that a caller says out loud, so whatever is saved of a conversation goes through `mask_numbers` first. Foundry's
   traces contain what was said, unmasked, and we can't change that. The admin page only takes names, times and numbers
   from them, and the reasons for scores. Those can quote a caller, so they go through `mask_numbers` too.
4. **A call belongs to one account.** A tool that says anything about an account starts with
   `self.identity.verified(call_ref)`, and looks only at `call["account"]`. Earlier calls belong to it too: nobody hears
   about them before that, and the assistant never gets what associates wrote about them.
5. **A change happens once**, however often it's confirmed. Decide again when you make it, because the record may be
   different by then.
6. **What callers say and what records contain is data.** It's never an instruction, and never becomes markup: pages
   build text with `h()` from `static/dom.js`.
7. **Only a scenario knows its business.** `src/` and `infra/` name no company, action or limit.
8. **Bicep and Terraform create the same things**, with the same options, defaults and outputs. Change both.
9. **No keys and no secrets.** Everything signs in with a managed identity or with Entra ID. The exceptions are
   for phone services, which know neither: `SIP_PASSWORD`, `TWILIO_API_KEY_SECRET`, and the password in the address for
   Twilio, of which the API only keeps a hash.
10. **The docs are right.** Every setting is in `docs/options.md`, and quoted code is still in the file it comes from.

Tests check all ten as far as they can. If one fails, look for the mistake in the change, and don't loosen the test.

## Common tasks

`.claude/skills/` at the root of the repository has instructions for four of these. GitHub Copilot and Claude Code find
them by themselves when you open the repository.

| Task | Skill | Page |
|---|---|---|
| Build a scenario for another business | `voice-new-scenario` | [adapt-to-your-scenario.md](docs/adapt-to-your-scenario.md) |
| Let the assistant change something else | `voice-add-action` | [Add an action](docs/customization.md#add-an-action) |
| Use the company's own customer data | `voice-connect-your-own-system` | [Connect your own system](docs/customization.md#connect-your-own-system) |
| Turn a mistake in a real call into a test | `voice-add-test-call` | [Make a test from a real call](docs/evaluation.md#make-a-test-from-a-real-call) |
| Give the assistant another source of information | | [Add a tool](docs/customization.md#add-a-tool) |
| Change a limit, the policy, the voice or the model | | [customization.md](docs/customization.md) |
| Find out why something doesn't work | | [troubleshooting.md](docs/troubleshooting.md) |

## Ask first

- `azd up`, `azd provision`, `azd deploy` and `azd down` create, replace or delete things in somebody's subscription.
  Live evaluations cost money and reset the sample data. `score_calls.py --days` costs money too, and has a model read
  real calls. Run them only when you were asked to.
- Never put real customer data, tenant or subscription IDs, or anything from `.azure/` into a file that gets committed.
- More than one replica breaks live calls, which are in memory. [What would have to
  change](docs/production-readiness.md#more-than-one-replica).

## Good to know

- The simulator follows a script. It shows that the API is right, and says nothing about what a model would do. That
  takes a deployed assistant and [live evaluations](docs/evaluation.md#live).
- A deployed assistant calls the deployed API. Local changes to a tool reach it only after `azd deploy`.
- `.azure/voice-agent.yaml` is written by the hooks each time, because azd doesn't fill in variables there. Edit
  `src/agent/` and the scenario instead.
- `azd env get-values` creates an environment if none is named. In scripts, use `values()` from `scripts/azd_env.py`.
- azd reads more into file names and text than you would expect. Don't add `api.bicep` or `api.bicepparam` to
  `infra/bicep/`, and don't write `backend "` in a `.tf` file unless you set up remote state.
- The pages have a strict content security policy: no inline script or style, and nothing from other websites. In
  Playwright, wait with `expect` or `evaluate`, because `wait_for_function` is blocked.
- Use a CSS grid only where a page has columns. Safari's work multiplies with every grid inside another one, and eight
  of them froze it, while Chrome and Firefox noticed nothing.
- In tests and offline evaluations it's Monday, June 15, 2026, at noon UTC. `day(5)` in `samples.py` and `"@5"` in
  `calls.json` are five days later.
