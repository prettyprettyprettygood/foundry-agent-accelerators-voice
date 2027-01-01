# Options

Every choice about a deployment is an azd environment value. Set it before `azd up`, or change it later and run `azd up`
again:

```bash
azd env set CALLER_ACCESS public
azd up
```

An update restarts the API. That ends the calls that are open in a browser at that moment, and a [phone call that goes
through the API](telephony.md) starts over. Phone calls that Foundry answers go on.

Bicep and Terraform read the same names. `tests/test_repo.py` fails when an option is missing here or has another
default.

## People

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `CALLER_ACCESS` | `authenticated` | `authenticated`, `public`, `off` | Who can call from the web page. `authenticated`: anyone who can sign in to your tenant. `public`: anyone with the address, so strangers can use minutes that you pay for ([what to add first](security.md#a-caller-page-for-the-public)). `off`: nobody, for a line that only takes phone calls. The pages for staff [always need a role](security.md#callers-and-staff). |
| `DEMO_MODE` | `true` | `true`, `false` | `true` loads the sample customers, shows callers their numbers and codes, adds the button **Behind the call**, and lets testers work as one of the [test users](security.md#test-users). Set it to `false` for anything real. The sample customers are then removed at the next start. What's left is the customers that your admins [added](operations.md#the-customers-page), or the ones in [the system you connect](customization.md#connect-your-own-system). |
| `EXISTING_ENTRA_CLIENT_ID` | none | client ID | Uses an app registration that you manage. Otherwise the deployment creates one. [What yours needs](security.md#your-own-app-registration). |
| `SERVICE_MANAGEMENT_REFERENCE` | none | ID from your service catalog | For tenants that require this value on every new app registration. |

## The assistant

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `VOICE_MODEL` | `gpt-realtime-2.1` | a managed speech-to-speech model, such as `gpt-realtime-2.1-mini` | The model that listens and answers. In `southcentralus`, `westcentralus`, `westus` and `westus3` the default is `gpt-realtime-2.1-datazone`, because those regions offer no other one. The choice affects [cost](cost.md#what-you-can-change) and [where speech is processed](privacy.md#where-speech-is-processed). |
| `VOICE_AGENT_NAME` | none | up to 63 letters, digits and hyphens | The agent's name in Foundry. Empty means the scenario's own name, such as `adventure-works-voice`. With a name of your own, [another scenario](customization.md#when-the-number-belongs-to-another-agent) updates the same agent and keeps its phone number. That only works with one scenario, because several need an agent each. |
| `MAX_AI_MINUTES` | `20` | 1 to 55 | How long a caller can talk to the assistant before a person is asked to take over. On phone calls that Foundry answers it does nothing, but Foundry ends any session after 60 minutes. |
| `MAX_LIVE_CALLS` | `20` | 1 to 200 | How many calls can go through the API at once, from the web page and [from Twilio](telephony.md#twilio-through-the-api). The next caller is told that all lines are busy. Phone calls that Foundry answers don't count, because their sound doesn't pass through the API. Every call, of any kind, uses a connection from your [Foundry resource's quota](operations.md#capacity). |

## Phone line

These are for a number that Foundry answers. If [Twilio sends the calls to the
API](telephony.md#twilio-through-the-api), leave them empty, except for `TELEPHONY_IDENTIFIER` if callers should see the
number on their page, or associates when [we call them](forwarding.md). [telephony.md](telephony.md#choose-a-line)
compares the two ways.

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `TELEPHONY_PROVIDER` | none | `twilio`, `acs` | Who carries the calls. `acs` means Teams Phone through Azure Communication Services. With a value, azd connects the number to Foundry. |
| `TELEPHONY_IDENTIFIER` | none | `+14255550100`, or `28:orgid:<object ID>` for Teams Phone | The number, or the Teams resource account, that the assistant answers. Callers see a number on their page, and associates see it when [we call them](forwarding.md). If the API answers it, set only this one. |
| `TELEPHONY_CONNECTION` | none | connection name | The connection in your Foundry project that holds the provider's credentials. The Foundry portal creates it when you add the number. For Twilio, [azd can do it too](telephony.md#if-the-portal-doesnt-offer-twilio). |
| `TRANSFER_TO` | none | `+14255550123`. With Teams Phone also the object ID of a user or resource account | Where the assistant [transfers callers who need a person](telephony.md#transfer-callers-to-a-person). Without it, it arranges a callback. |

## Phones for associates

With these, associates can take callers on a phone, such as the app Linphone, and callers can go to the queue of your
contact center. Without them, associates talk to callers at the desk only. That's for all calls that go through the API.
[associate-phones.md](associate-phones.md) has the steps.

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `SIP_ACCOUNT` | none | `callcenter@sip.example.com` | The call center's own account at your SIP service. The others need it. |
| `SIP_PASSWORD` | none | set it with `azd env set-secret SIP_PASSWORD` | The password of that account. azd keeps it in a key vault, and the API gets it as a secret. Leave it empty if your phone system knows the call center by its IP address. |
| `SIP_DOMAINS` | none | `sip.example.com,example.org` | Where the phones of associates may be. Empty means only at the domain of `SIP_ACCOUNT`. An associate can't enter an address anywhere else. This doesn't apply to `SIP_RING_ADDRESS`. |
| `SIP_EXTENSION_DIGITS` | `0` | `0`, `4`, `5`, `6` | How many digits the extensions of your desk phones have. Only needed if a phone's name is its extension. With `4`, an associate can enter `4021@pbx.example.com`. With `0`, no name can be a number. |
| `SIP_RING_ADDRESS` | none | `desk@sip.example.com` | A phone that rings for every caller who needs a person, such as a contact center's queue. Whoever answers gets the caller. |
| `SIP_RING_SECONDS` | `20` | 5 to 60 | How long a phone rings, also when we call [a phone number](forwarding.md#whose-phone-rings). Stay below the time after which voicemail answers: on a SIP phone, [the caller gets the voicemail](associate-phones.md#good-to-know). |
| `SIP_RING_CLOSES_TICKETS` | `false` | `true`, `false` | What happens to a ticket that was answered at `SIP_RING_ADDRESS`. With `false`, it waits at the desk after the call until somebody closes it, because music and voicemail answer too. If there's no number to call back, it closes by itself. With `true`, it's done as soon as one of the two hangs up. That's only right for [a contact center that keeps its own record of every caller](associate-phones.md#a-contact-centers-queue). |

## Call forwarding

With these, the app calls your associates on their own phones, mobile or landline, when a caller needs a person. Set the
first three together. Whom it calls is a list on the admin page. [forwarding.md](forwarding.md) has the steps.

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `TWILIO_ACCOUNT_SID` | none | `AC` and 32 more characters | The Twilio account that makes these calls and pays for them. |
| `TWILIO_API_KEY_SID` | none | `SK` and 32 more characters | An API key of that account. It only has to start and end calls, so [create a restricted one](forwarding.md#set-it-up). |
| `TWILIO_API_KEY_SECRET` | none | set it with `azd env set-secret TWILIO_API_KEY_SECRET` | The secret of that key. azd keeps it in a key vault, and the API gets it as a secret. |
| `TWILIO_NUMBER` | none | `+14255550100` | The number that associates see when we call. Empty means the one in `TELEPHONY_IDENTIFIER`. It has to belong to the account. |

## Data

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `RETENTION_DAYS` | `30` | 1 to 365 | Days to keep a call with its audit trail, requests and ticket. Who changed a setting or a customer, and how test runs went, is kept as long. When callers ask, the assistant tells them the number in passage CAL-1.2 of the scenario's `knowledge/calls.md`, so change it there too. |
| `TRANSCRIPT_RETENTION_DAYS` | `0` | 0 to 365 | Days that the app keeps what was said, for supervisors to read. It only knows that from calls that go through the API. `0` means that the app keeps nothing. Foundry's traces contain the words anyway, [for 90 days](privacy.md#traces). A transcript is deleted with its call, so a deployment uses `RETENTION_DAYS` if this is more. The app on your machine doesn't start then. |
| `REMEMBER_CALLERS` | `true` | `true`, `false` | Once callers have proved who they are, the assistant hears what they called about before, and associates see it at the desk. `false` means that calls aren't listed by customer, and nobody is told about earlier ones. [What it shows, and to whom](privacy.md#earlier-calls). |
| `STORAGE_SKU` | `Standard_LRS` | `Standard_LRS`, `Standard_ZRS` | Copies of your data in one datacenter, or in three availability zones. Set it before the first `azd up`. An existing account needs a [conversion](https://learn.microsoft.com/azure/storage/common/redundancy-migration#perform-a-conversion), which Azure does separately. |

## Scores for real calls

A model in Foundry can read your calls and say how each caller felt, and whether they got what they called for. The
[admin page](operations.md#the-admin-page) shows it. [What it does, what it costs and how to turn it
off](evaluation.md#score-real-calls).

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `SCORE_CALLS` | `false` | `true`, `false` | `true` deploys the model below, and has Foundry score the new calls every hour. The model reads what callers said. The web page tells them so. On the phone, [it's up to you](privacy.md#what-callers-are-told). |
| `SCORING_MODEL` | `gpt-5.4-mini` | one of the [models that Learn lists for this](https://learn.microsoft.com/azure/foundry/concepts/evaluation-evaluators/quality-rubric-evaluators#choose-a-judge-model) | The model that gives the scores. The assistant doesn't use it. Azure has none of them in `westcentralus`, so calls can't be scored there. |
| `SCORING_MODEL_VERSION` | `2026-03-17` | the model's version | Belongs to the model, so change both together. |
| `SCORING_MODEL_SKU` | `GlobalStandard` | `GlobalStandard`, `DataZoneStandard`, `Standard` | [Where the model may read calls](privacy.md#where-speech-is-processed): in any Azure region, in the data zone of yours, or only in yours. The default model isn't available as `Standard` anywhere, nor as `DataZoneStandard` in `canadacentral`, `canadaeast` and `uksouth`. For `Standard`, `gpt-5.1` in version `2025-11-13` is a choice in eight of the regions, such as `eastus2` and `swedencentral`. |
| `SCORING_MODEL_CAPACITY` | `50` | thousands of tokens per minute | How much of your quota the model gets. The default is enough for 100 calls an hour. Foundry scores up to 100 for each voice agent, so several busy scenarios need more. |

## Azure

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `EXISTING_RESOURCE_GROUP` | none | group name | Deploys into a group that you already have, without managing the group itself. Set it before the first `azd up`. [Details](deployment.md#use-an-existing-resource-group). |
| `ENABLE_PRIVATE_NETWORKING` | `false` | `true`, `false` | `true` closes the storage account to the internet and puts the API in a virtual network, from which alone it can be reached. The pages stay public. Set it before the first `azd up`, because Azure can't change it later. [What it covers, and what it doesn't](security.md#private-networking). |
| `RESOURCE_TAGS` | none | `Owner=me,CostCenter=123` | Extra tags for every resource, and for the resource group if the deployment creates it. |
| `ALERT_EMAIL` | none | email address | Who gets an email when one of the [six alerts](operations.md#alerts) fires. Without an address, alerts only show in Azure Monitor. |

azd asks for the subscription and the region (`AZURE_LOCATION`) the first time you run it. The region of an environment
can't be changed later. [Which regions work](deployment.md#regions).

azd also sets `AZURE_ENV_NAME`, `AZURE_PRINCIPAL_ID`, `AZURE_PRINCIPAL_TYPE`, `SERVICE_API_IMAGE_NAME` and
`SERVICE_API_RESOURCE_EXISTS`. Leave those alone. In a pipeline, `AZURE_CLIENT_ID` is the pipeline's identity, and the
deployment [lets its test calls in](security.md#programs-that-call-the-api).

## Choices that aren't environment values

| Choice | How | Where it's stored |
|---|---|---|
| One scenario or several | `python scripts/select_scenario.py insurance-claims card-services`, then `azd deploy`. [What they share, and what happens to earlier ones](customization.md#run-another-scenario-or-several) | `scenarios/ACTIVE` |
| Bicep or Terraform | `python scripts/select_iac.py terraform`, before the first `azd up` | `azure.yaml` |
| Voice, greeting, persona, rules, policy | edit the scenario pack | `scenarios/<name>/`, see [customization.md](customization.md) |

## What supervisors change while it runs

These don't need a deployment. The supervisor page saves them for the scenario it belongs to, every change is in the
audit trail, and none can go beyond what the scenario pack allows.

| Control | Effect |
|---|---|
| **Ava answers calls** | Off: new callers go straight to people. Calls in progress carry on. |
| **Ava makes changes** | Off: every request goes to people, in calls that are already going too. |
| A mode for each action | The assistant either carries out the action itself, or prepares it for an associate to approve. |
| A limit for each amount | From 0 up to the maximum in the pack, such as refunds of up to $300 by default and $500 at most. |

"Ava" is the name in the retail scenario; the page shows the name from your pack.

## On your machine

`python src/api/app.py` reads its settings from the shell, not from azd. Without any, it runs the simulator. It keeps
everything in memory and needs no sign-in.

| Variable | Default | What it does |
|---|---|---|
| `SCENARIO` | what `scenarios/ACTIVE` says | Runs another scenario without changing the file. To run several, put commas between them. |
| `PORT` | `8000` | The port to listen on. |
| `HOST` | `127.0.0.1` | The address to listen on. Keep it: there's no sign-in on your machine, so anybody who can reach another address could use every page. |
| `VOICE_BACKEND` | `simulator` | Who answers: the scripted simulator, or the voice agent in Foundry (`foundry`, the default once `FOUNDRY_PROJECT_ENDPOINT` is set). |
| `APPLICATIONINSIGHTS_RESOURCE_ID` | none | Shows the [traces of a deployed call center](operations.md#traces-on-your-machine) on the admin page of your machine. |
| `AZURE_AI_PROJECT_ID` | none | The resource ID of a Foundry project. The admin page then leaves out the calls of other projects that write to the same Application Insights. |

`DEMO_MODE`, `CALLER_ACCESS`, `RETENTION_DAYS` and the other settings above that belong to the API work here too.

A deployed voice agent calls the tools of the deployed API, so it can't serve calls from your machine. To try a change
with the real model, deploy it to [a second environment](deployment.md#more-than-one-environment).
