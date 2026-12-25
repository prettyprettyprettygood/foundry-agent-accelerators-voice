# Options

Every choice about a deployment is an azd environment value. Set it before `azd up`, or change it later and run `azd up`
again:

```bash
azd env set CALLER_ACCESS public
azd up
```

An update restarts the API, which ends the calls that are open in a browser at that moment. Phone calls go on.

Bicep and Terraform read the same names. `tests/test_repo.py` fails when an option is missing here or has another
default.

## People

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `CALLER_ACCESS` | `authenticated` | `authenticated`, `public`, `off` | Who can call from the web page. `authenticated`: anyone who can sign in to your tenant. `public`: anyone with the address, so strangers can use minutes that you pay for ([what to add first](security.md#a-caller-page-for-the-public)). `off`: nobody, for a line that only takes phone calls. |
| `DEMO_MODE` | `true` | `true`, `false` | `true` loads the scenario's sample customers, shows callers their numbers and codes, and adds the "Behind the call" panel. Set it to `false` for anything real. The sample customers are then removed at the next start, and callers are looked up in [the system you connect](customization.md#connect-your-own-system). |
| `EXISTING_ENTRA_CLIENT_ID` | none | client ID | Uses an app registration that you manage. Otherwise the deployment creates one. [What yours needs](security.md#your-own-app-registration). |
| `SERVICE_MANAGEMENT_REFERENCE` | none | ID from your service catalog | For tenants that require this value on every new app registration. |

## The assistant

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `VOICE_MODEL` | `gpt-realtime-2.1` | a managed speech-to-speech model, such as `gpt-realtime-2.1-mini` | The model that listens and answers. In `southcentralus`, `westcentralus`, `westus` and `westus3` the default is `gpt-realtime-2.1-datazone`, because those regions offer no other one. The choice affects [cost](cost.md#what-you-can-change) and [where speech is processed](privacy.md#where-speech-is-processed). |
| `VOICE_AGENT_NAME` | none | up to 63 letters, digits and hyphens | The agent's name in Foundry. Empty means the scenario's own name, such as `adventure-works-voice`. With a name of your own, a [change of scenario](customization.md#switch-to-another-scenario) updates the same agent and keeps its phone number. |
| `MAX_AI_MINUTES` | `20` | 1 to 55 | How long a caller in the browser can talk to the assistant before a person is asked to take over. Foundry ends any session after 60 minutes. |
| `MAX_LIVE_CALLS` | `20` | 1 to 200 | How many callers can be on the web page at once. The next one is told that all lines are busy. Phone calls don't count, because their audio doesn't pass through the API. Every call, phone or browser, uses a connection from your [Foundry resource's quota](operations.md#capacity). |

## Phone line

Leave these empty for browser calls only. [telephony.md](telephony.md) has the steps for both providers.

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `TELEPHONY_PROVIDER` | none | `twilio`, `acs` | Who carries the calls. `acs` means Teams Phone through Azure Communication Services. |
| `TELEPHONY_IDENTIFIER` | none | `+14255550100`, or `28:orgid:<object ID>` for Teams Phone | The number, or the Teams resource account, that the assistant answers. |
| `TELEPHONY_CONNECTION` | none | connection name | The connection in your Foundry project that holds the provider's credentials. The Foundry portal creates it when you add the number. |
| `TRANSFER_TO` | none | `+14255550123`, or the object ID of a Teams user or resource account | Teams Phone only: where the assistant transfers callers who need a person. Without it, and always with Twilio, the assistant arranges a callback. |

## Data

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `RETENTION_DAYS` | `30` | 1 to 365 | Days to keep a call with its audit trail, requests and ticket. When callers ask, the assistant tells them the number in passage CAL-1.2 of the scenario's `knowledge/calls.md`, so change it there too. |
| `TRANSCRIPT_RETENTION_DAYS` | `0` | 0 to 365 | Days to keep what was said in browser calls. `0` means it's never stored. A transcript is deleted with its call, so this can't be more than `RETENTION_DAYS`. The API doesn't start if it is. |
| `STORAGE_SKU` | `Standard_LRS` | `Standard_LRS`, `Standard_ZRS` | Copies of your data in one datacenter, or in three availability zones. Set it before the first `azd up`. An existing account needs a [conversion](https://learn.microsoft.com/azure/storage/common/redundancy-migration#perform-a-conversion), which Azure does separately. |

## Azure

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `EXISTING_RESOURCE_GROUP` | none | group name | Deploys into a group that you already have, without managing the group itself. Set it before the first `azd up`. [Details](deployment.md#use-an-existing-resource-group). |
| `RESOURCE_TAGS` | none | `Owner=me,CostCenter=123` | Extra tags for every resource, and for the resource group if the deployment creates it. |
| `ALERT_EMAIL` | none | email address | Who gets an email when one of the [six alerts](operations.md#alerts) fires. Without an address, alerts only show in Azure Monitor. |

azd asks for the subscription and the region (`AZURE_LOCATION`) the first time you run it. The region of an environment
can't be changed later. [Which regions work](deployment.md#regions).

azd also sets `AZURE_ENV_NAME`, `AZURE_PRINCIPAL_ID`, `AZURE_PRINCIPAL_TYPE`, `SERVICE_API_IMAGE_NAME` and
`SERVICE_API_RESOURCE_EXISTS`. Leave those alone.

## Choices that aren't environment values

| Choice | How | Where it's stored |
|---|---|---|
| Scenario | `python scripts/select_scenario.py insurance-claims`, then `azd deploy`. [What happens to the first one](customization.md#switch-to-another-scenario) | `scenarios/ACTIVE` |
| Bicep or Terraform | `python scripts/select_iac.py terraform`, before the first `azd up` | `azure.yaml` |
| Voice, greeting, persona, rules, policy | edit the scenario pack | `scenarios/<name>/`, see [customization.md](customization.md) |

## What supervisors change while it runs

These don't need a deployment. The supervisor page saves them for the active scenario, every change is in the audit
trail, and none can go beyond what the scenario pack allows.

| Control | Effect |
|---|---|
| **Ava answers calls** | Off: new callers go straight to people. Calls in progress carry on. |
| **Ava makes changes** | Off: every request goes to people, in calls that are already going too. |
| A mode for each action | The assistant either carries out the action itself, or prepares it for an associate to approve. |
| A limit for each amount | From 0 up to the maximum in the pack, such as refunds of up to $300 by default and $500 at most. |

"Ava" is the name in the retail scenario; the page shows the name from your pack.

## On your machine

`python src/api/app.py` reads its settings from the shell, not from azd. Without any, it runs the simulator, keeps
everything in memory and needs no sign-in.

| Variable | Default | What it does |
|---|---|---|
| `SCENARIO` | what `scenarios/ACTIVE` says | Runs another scenario without changing the file. |
| `PORT` | `8000` | The port to listen on. |
| `HOST` | `127.0.0.1` | The address to listen on. Keep it: there's no sign-in on your machine, so anybody who can reach another address could use every page. |
| `VOICE_BACKEND` | `simulator` | Who answers: the scripted simulator, or the voice agent in Foundry (`foundry`, the default once `FOUNDRY_PROJECT_ENDPOINT` is set). |
| `STORAGE_TABLE_ENDPOINT` | none | Keeps everything in this storage account, using your Azure sign-in, instead of in memory. |

`DEMO_MODE`, `CALLER_ACCESS`, `RETENTION_DAYS` and the other settings above that belong to the API work here too.

A deployed voice agent calls the tools of the deployed API, so it can't serve calls from your machine. To try a change
with the real model, deploy it to [a second environment](deployment.md#more-than-one-environment).
