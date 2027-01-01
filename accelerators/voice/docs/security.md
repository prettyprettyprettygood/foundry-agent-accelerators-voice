# Security

The assistant talks to the caller, but it doesn't decide anything. Every record it reads and every change it makes goes
through the API, which checks who is calling and what policy allows. It also hears the call and checks whether the
caller agreed, unless [Foundry answers the phone by itself](telephony.md#choose-a-line). If a caller talks the assistant
into something that the rules don't allow, the API still says no.

This covers what the assistant does. What it says is another matter, so read [what still depends on
trust](#what-still-depends-on-trust) before real callers use it. The [last section](#before-you-use-real-data) lists
what to decide and to add.

## Who can do what

| Who | What they can do | How they prove who they are |
|---|---|---|
| A caller | Ask about policy, and ask for a person | In the browser, by signing in to your tenant, unless you [open the page to everyone](#a-caller-page-for-the-public). On the phone, not at all. |
| A verified caller | Hear about their own account and their [earlier calls](privacy.md#earlier-calls), and agree to changes in the account | With an account number and a six-digit code that they type on a keypad |
| The assistant | Use nine tools, only for calls that are going on | With a Microsoft Entra token of your Foundry project |
| An associate | See the tickets of all callers who need a person, with their records and what else they called about. For a ticket they took: talk to the caller, approve what the assistant prepared, and make changes that policy allows | With a Microsoft Entra account that has the app role **Associate** |
| A supervisor | Everything an associate can. Also: see all calls and [how they went](operations.md#the-admin-page), correct their scores, read along in calls and take them over, make exceptions, put back a ticket that somebody else has, change limits, switch the assistant off, and say [whose phones ring](forwarding.md#whose-phone-rings) right now | With the app role **Supervisor** |
| An admin | Add, change and delete [customers and their records](operations.md#the-customers-page), give customers a new code, keep the [phone line](telephony.md#twilio-through-the-api) and [the numbers that we call](forwarding.md), and see how the calls went and [what the assistant can do](operations.md#the-assistant-page). No calls, no tickets, no limits | With the app role **Admin** |
| A tester | In demo mode, work as one of the [test users](#test-users) | With the app role **Tester** |

The API checks the role on every request. `tests/test_access.py` goes through the list of all routes, so a new route
without a check fails the tests. Somebody can have several roles. With [several
scenarios](customization.md#run-another-scenario-or-several), a role counts for all of them.

### Callers and staff

Both use the same address, but they come in through different doors:

| | Callers | Staff |
|---|---|---|
| Start at | `/`, or `/card-services/` with [several scenarios](customization.md#run-another-scenario-or-several) | `/staff` |
| Need | What [`CALLER_ACCESS`](options.md#people) asks for: a sign-in to your tenant, or nothing | A sign-in to your tenant and a role |
| Get | The page to call from | The pages that their role opens |

The callers' page has no link to a page for staff, and loads none of their code. A role changes nothing there: an
associate who calls is a caller like everybody else. Whoever types the address of the desk without the role gets a page
that says whom to ask, and the API turns down every request behind it.

### Test users

To see what an associate, a supervisor or an admin can do, you'd need an account for each of them. In demo mode you
don't: whoever has the role **Tester** can work as one of four made-up people. They're in
[`scenarios/team.py`](../scenarios/team.py), where you can change them.

They aren't accounts. They have no password, nobody can sign in as one, and Microsoft Entra ID doesn't know them. A
tester signs in as usual and picks one at `/staff`, which adds the name to the address, such as `/desk?as=alex`. You can
send somebody a link like that, and it only works for testers. While they work as Alex, they have Alex's roles and none
of their own. The audit trail names both: "Alex Wilber, tested by Kim Akers".

Without the role, `/staff` has no test users, and `?as=` does nothing. That's on purpose: everyone in your tenant can
sign in, and as a test user they could read the calls of all the others. With `DEMO_MODE` off there are no test users
for anyone.

### How long a role lasts

Container Apps reads the roles when somebody signs in, and a sign-in lasts eight hours. If you take a role away, it
stops working when that person's sign-in ends, so within eight hours. A page that is still open then notices it up to 15
minutes later, or at the end of the call that an associate is on.

For a shorter time, change `timeToExpiration` in `infra/bicep/modules/app.bicep` or in `infra/terraform/app.tf`. There's
no switch that locks out one person immediately.

## How each connection signs in

There's no password, key or client secret in the code, in the API's settings or in the azd environment. Phones can
bring in three:

- If associates talk on a phone, the API signs in to your [phone service](associate-phones.md) with a password, because
  SIP has no better way. The API gets it as a secret of the container app, and azd can keep it in a key vault. With
  Terraform it's also in the state, so [keep that in Azure](deployment.md#bicep-or-terraform).
- The address where [Twilio sends its calls](telephony.md#twilio-through-the-api) contains a password. The API makes it,
  shows it once, and stores only a hash. Twilio can also sign its requests, but to check that, the API would need the
  auth token of your Twilio account, which opens much more than this address.
- To [call associates on their own phones](forwarding.md), the API needs an API key from Twilio. It gets the key's
  secret the same way as the password for the phone service. Create a restricted key that can only start and end calls.
  Whoever has it can still make calls that you pay for, so only [allow the countries](forwarding.md#set-it-up) that you
  need.

| Connection | Signs in as | What it may do |
|---|---|---|
| Browser → API | The person, through [Container Apps sign-in](https://learn.microsoft.com/azure/container-apps/authentication) | What their app role allows |
| Container Apps sign-in → Microsoft Entra ID | The API's managed identity, as a [federated credential](https://learn.microsoft.com/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity) of the app registration | Take the place of a client secret |
| API → voice agent | The API's managed identity | **Foundry Agent Consumer** on the project: talk to agents, but not read, change or create them |
| Voice agent → the API's tools | The managed identity of the Foundry project | Call `/mcp`. The API checks signature, tenant and audience of the token, and accepts no other identity, not even from your own tenant. Its app role **VoiceAgent** is only there so that Microsoft Entra ID [gives it the token](#sign-in) |
| API → Table Storage | The API's managed identity | **Storage Table Data Contributor** |
| API → Container Registry | The API's managed identity | **AcrPull** |
| API and Foundry → Application Insights | Their managed identities | **Monitoring Metrics Publisher**, to write |
| Application Insights → API, for the admin page | The API's managed identity | **Log Analytics Reader**, only on this Application Insights and not on the whole workspace. The role covers [everything in there](privacy.md#traces), also what callers said. The API doesn't ask for that and doesn't show it |
| Application Insights → the model that scores calls, with `SCORE_CALLS` | The managed identity of the Foundry project | **Reader** on Application Insights, and **Foundry User** on the Foundry account, to use the model |
| azd → Foundry | You, or your pipeline | **Foundry User**, to create the voice agent |
| Twilio → API, if the calls [go through the API](telephony.md#choose-a-line) | The password in the address that an admin gave it | Bring a phone call. For the sound of each call, Twilio gets a key that opens one connection, within a minute |
| API → Azure Speech, on those calls | The API's managed identity | **Cognitive Services Speech User** on the Foundry account, to say what callers hear when the assistant isn't there |
| Twilio or Teams Phone → Foundry, if Foundry answers the phone | A connection in your Foundry project | Twilio's auth token is stored there. The API never gets it. |
| API → your phone service, with `SIP_ACCOUNT` | That account, always encrypted | Whatever the phone service allows. The API takes no calls this way. It only calls the address in `SIP_RING_ADDRESS`, and the ones that associates enter, which have to be at a domain that you list. They can't enter a number, unless you allow [extensions](associate-phones.md#connect-your-phone-system). |
| API → Twilio, if it [calls associates](forwarding.md) | The restricted API key, always encrypted | Start calls and end them. The API only calls the numbers that admins have entered |
| Twilio → API, on those calls | A random key that the API makes for each call | Bring the sound of that one call, and say how it ended. Once the call is over, the key opens nothing |

Keys are switched off for Foundry, Storage, Log Analytics and Application Insights, and so is the registry's admin user.
The API's settings do contain the connection string of Application Insights, but without a token it's only an address.

## What stops a wrong or manipulated assistant

| If the assistant tries to | This happens |
|---|---|
| look up an account before the caller is verified | It gets nothing. It doesn't even learn whether the account exists. |
| find out the caller's code | It can't find out a code that is typed. The digits go from the keypad on the page or on the phone straight to the API. If Foundry answers the phone, it keeps the digits secret and fills them in when it calls our tool. If a caller says the code out loud, the assistant does hear it. The API doesn't accept such a code. Only when Foundry answers the phone, it can't tell the difference. |
| guess a code | There are three attempts for a call and five for an account, which is then locked for 30 minutes. An attempt counts before the code is checked, so many at once don't help. |
| read another customer's data | A call belongs to one account. For any other account the answer is that the record can't be found. |
| do something that policy doesn't allow | Rules in code decide, with the current record. They run when the change is proposed, and again when it's made. |
| say that the caller agreed when they didn't | The API compares what was read back with what the caller answered. The sentence has to be read out word for word, apart from small words such as "the", and with nothing after it but the question. Then only a clear yes counts, or the button on the page. If anything else was said in between, the assistant has to read it out again. On some phone calls, the API [has to believe the assistant](#what-still-depends-on-trust). |
| get a detail wrong, such as the reason for a return | The caller hears every detail that a decision depends on, before they agree. |
| make the same change twice | A request is carried out once, however often it's confirmed. |
| rely on an earlier call, such as "you promised me that" | The rules don't know earlier calls. They decide with the current record, and every change needs a new yes. |
| use another call | Every tool needs the call's reference, which is long and random. The API stores only its hash. |
| have us call an expensive number | The app only calls [the numbers in a list](forwarding.md) that admins keep. The assistant can ask for a person, but it doesn't see that list and can't add to it. |
| make somebody's phone ring again and again | Each one rings at most twice for a caller, and it [pauses](forwarding.md#whose-phone-rings) when it has rung ten times within an hour for nothing. |
| carry on after a supervisor switched it off | The switch applies to the very next change, even if it has already been read back. |

`evals/attacks.py` tries 33 such tricks on the requests in the test calls, each one wherever it fits.
[Evaluation](evaluation.md) explains how to add your own. The [walkthrough](call-walkthrough.md) links each rule to its
code and its test.

## What still depends on trust

**What the assistant says.** Nobody checks a sentence before the caller hears it, and speech can't be taken back. That
includes whatever the assistant adds to a sentence that the API wrote, such as a promise that isn't true. The
instructions tell the assistant to say only what a tool returned, and the [live evaluations](evaluation.md) measure how
well the model follows them. If it says something wrong anyway, the audit trail shows what was really decided and done.

**What the caller says about the facts.** Only they know why they return something, or whether somebody was hurt. The
rules decide by the answer that the assistant passes on. The caller hears it in the read-back, so a misunderstanding
comes out before anything changes, but nobody checks whether it's true. If a false answer would be expensive, let an
associate decide.

**A yes on some phone calls.** If Foundry answers the phone, the API can't hear the call, so it has to believe the
assistant when it reports a yes. The same goes for a phone call in [another language](customization.md#other-languages),
because the API only understands an English yes and there's no button to press. That's why the scenarios send risky
requests from the phone to an associate. You decide which ones: [what is different on the
phone](telephony.md#what-is-different-on-the-phone).

**An associate's word.** An associate can verify a caller without a code, for example with questions. They have to write
down how, and the audit trail keeps it, but nobody checks it.

**Administrators in Azure.** Anyone with data access to the storage account can read and change everything in it,
including the audit trail. Keep that list short. If you have to prove that nobody touched the trail, copy it to
[immutable storage](https://learn.microsoft.com/azure/storage/blobs/immutable-storage-overview).

## Content safety

Foundry applies its [default safety
policy](https://learn.microsoft.com/azure/foundry/guardrails/default-safety-policies) to the model. It blocks hate,
violence, sexual content and self-harm from medium severity, detects attempts to break the model's rules in what the
caller says, and looks for protected material in the answers. The accelerator doesn't change it. In our tests it let
callers through who need help: people who said that somebody was attacking them, that they wanted to kill themselves or
that a dog had bitten them were told to call their emergency number, and got a person.

When a filter stops something, there's no answer. In calls that go through the API, it then deletes what the caller said
from the conversation in Foundry. If it only asked for another answer, the assistant would reply to the words that were
just stopped. The assistant says that it didn't get that, that callers should call their emergency number if anyone is
in danger, and that they can say it in other words. The second time, it brings in a person. If Foundry
answers the phone, the API isn't in between: the caller hears nothing until they say something else.

Microsoft
[warns](https://learn.microsoft.com/azure/foundry/responsible-ai/openai/transparency-note#gpt-realtime-2-limitations)
that the default model, `gpt-realtime-2.1`, is less likely to refuse role-play, coaching and advice where they aren't
appropriate. It recommends testing that with your own calls, filtering content, starting with few callers and watching
closely. The instructions tell the assistant to stay with its work, and each scenario has a live test call that tries to
get it off track. Add the requests that would be worst for you.

You may want a stricter or looser policy. A claims line hears about injuries, for example.

**No guardrail checks what the assistant reads in your records.** An attack can hide there too, for example in a note
that an outsider wrote. Foundry can look for attacks in what some tools return, but [not in what comes from an MCP
server](https://learn.microsoft.com/azure/foundry/guardrails/intervention-points), and our tools are one. If outsiders
can write into your records, leave their text out: `fields` in `pack.json` and `summarize` in `rules.py` decide what the
assistant reads. Or let the API check it first, for example with [Prompt
Shields](https://learn.microsoft.com/azure/ai-services/content-safety/concepts/jailbreak-detection). If an attack does
get through, the rules still decide what may change.

[Guardrails for agents](https://learn.microsoft.com/azure/foundry/guardrails/how-to-create-guardrails) are in preview.
To use one:

1. Create it in the Foundry portal. You need the **Foundry Account Owner** role.
2. Add it to `definitionOverlay` in `src/agent/voice-agent.yaml`, with its full resource ID:

   ```yaml
   definitionOverlay:
     rai_config:
       rai_policy_name: /subscriptions/<subscription ID>/resourceGroups/<group>/providers/Microsoft.CognitiveServices/accounts/<Foundry resource>/raiPolicies/<guardrail>
   ```

3. Run `azd deploy`.

Don't assign it in the portal only. Each deployment creates a new version of the agent from this file, and the new
version would come without it.

A guardrail can check an answer before the caller hears it, which takes time, or while it's already being spoken.
[Microsoft's page about both ways](https://learn.microsoft.com/azure/foundry/openai/concepts/content-streaming) helps
you choose.

Then test it in several calls. Say and type things that it should stop, and get the assistant to say something that it
should stop. We tried two guardrails on a voice agent in December 2026, and neither stopped everything that the same
guardrail stopped for a text agent. So don't count on a guardrail for what must never happen. What may change is decided
by the rules in the API, whatever is said.

## Sign-in

The deployment creates one app registration, **Call center (contoso-calls)**, with the name of your environment.
Everyone in your tenant can sign in and make calls. [The other pages need a role](deployment.md#let-colleagues-in).

To let only a pilot group call, or to ask staff for multifactor authentication, use a [Conditional
Access](https://learn.microsoft.com/entra/identity/conditional-access/overview) policy for this application, which needs
Microsoft Entra ID P1. It applies to people and leaves the assistant's tools alone.

With the setting **Assignment required** on the enterprise application, nobody gets in without a role, and that also
goes for programs. In some tenants, Microsoft Entra ID refuses programs without a role even when the setting is off. So
the deployment gives your Foundry project a role of its own, `VoiceAgent`. Without that, the assistant might have no
tools.

Whoever deploys gets the roles **Supervisor**, **Admin** and **Tester**. If developers shouldn't have them, delete the
resource `deployer` in `infra/bicep/modules/registration.bicep` or in `infra/terraform/registration.tf`, and remove the
roles that they already have.

### Programs that call the API

A program signs in with a token instead of a page, as the [live evaluations](evaluation.md#live) do. Azure only takes
tokens from the applications on a list: `allowedApplications` in `infra/bicep/modules/app.bicep` and
`infra/terraform/app.tf`. On it are the registration itself, the client that azd and the Azure CLI share, and your
pipeline, if you [deploy from one](deployment.md#deploy-from-a-pipeline). Azure takes the pipeline's ID from
`AZURE_CLIENT_ID` each time somebody deploys, so set it on every computer that deploys to the same environment. Every
other application gets a 403 without any text, and the API never sees its request.

To let another one in, add its client ID to the list. That makes it a caller, unless Microsoft Entra ID [asks programs
for a role](#sign-in). For everything else it needs a role anyway, like a person. A program that [imports
customers](operations.md#import-customers), for example, needs **Admin**.

### Your own app registration

Use your own if you can't register applications, or if your organization manages them centrally.

1. Create a registration for accounts in your organization only, with these settings:

   | Page in the Microsoft Entra admin center | Setting | Why |
   |---|---|---|
   | **Expose an API** | Application ID URI `api://<client ID>` | The [live evaluations](evaluation.md) ask for a token for this address. |
   | **Expose an API** | A scope `access_as_user`, and the client application `04b07795-8ddb-461a-bbee-02f9e1bf7b46` authorized for it | The client is azd and the Azure CLI. It lets the live evaluations sign in as you. |
   | **App roles** | `Associate`, `Supervisor`, `Admin` and `Tester`, for users, groups and applications | They open [the pages for staff](#who-can-do-what). |
   | **App roles** | `VoiceAgent`, only for applications | It lets the assistant's tools [get a token](#sign-in). It opens no page. |
   | **Authentication** | **ID tokens** switched on | Container Apps signs people in with them. |
   | **Manifest** | `requestedAccessTokenVersion` set to `2` | Container Apps checks this version. |

2. Give it to azd and deploy:

   ```bash
   azd env set EXISTING_ENTRA_CLIENT_ID <client ID>
   azd up
   ```

3. Two settings need values that only exist now. Add them to the registration:

   | Page | Setting | Value |
   |---|---|---|
   | **Authentication** | Redirect URI for the platform **Web** | `azd env get-value SIGN_IN_REDIRECT_URI` |
   | **Certificates & secrets** > **Federated credentials** | Issuer `https://login.microsoftonline.com/<tenant ID>/v2.0`, audience `api://AzureADTokenExchange`, and this subject | `azd env get-value API_IDENTITY_PRINCIPAL_ID` |

4. Give the role `VoiceAgent` to the managed identity of your Foundry project. `azd env get-value
   AZURE_AI_PROJECT_PRINCIPAL_ID` prints its object ID. The admin center has no page for that, so use [one of these
   commands](https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/how-to-assign-app-role-managed-identity).
5. [Give people their roles](deployment.md#let-colleagues-in), starting with yourself.

The registration needs an enterprise application (a service principal) in your tenant. The admin center creates it by
itself, the command line doesn't. `infra/bicep/modules/registration.bicep` has all settings, in case you want to
compare.

### A caller page for the public

```bash
azd env set CALLER_ACCESS public
azd env set DEMO_MODE false
azd up
```

Now anyone who has the address can call without signing in. Leave `DEMO_MODE` on only for a public demo: it shows
everybody the sample customers and their codes.

You pay for what strangers say. The API allows two calls at a time from one address, 60 new calls per minute in total,
and `MAX_LIVE_CALLS` at the same time, each for up to `MAX_AI_MINUTES`. With the default values, that can be 20 calls at
once, day and night. A stranger can also ask for a person and fill the queue of your associates. And whoever knows an
account number can lock that account for 30 minutes with five wrong codes. During that time, its owner gets an associate
instead of the assistant.

So add these first:

- something that keeps bots out, such as a check before the call starts, or [Azure Front
  Door](https://learn.microsoft.com/azure/web-application-firewall/afds/waf-front-door-policy-configure-bot-protection)
  with bot protection and rate limits. [What changes behind a proxy](production-readiness.md#behind-a-proxy),
- a [budget with an alert](https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets),
- lower values for `MAX_LIVE_CALLS` and `MAX_AI_MINUTES`, until you know what you need,
- the privacy notice that your callers have to see.

If your customers already have an account on your website, let them sign in instead. Container Apps works with any
[OpenID Connect provider](https://learn.microsoft.com/azure/container-apps/authentication#identity-providers). Then read
its claims in `src/api/core/auth.py`, which only knows Microsoft Entra ID.

## Network

Every resource has a public address and accepts only the identities above, over HTTPS. If that isn't enough for your
data, [close the storage account](#private-networking).

Other websites can't use the sign-in of somebody who is visiting them. From a browser, the API accepts changes and live
connections only if they come from its own pages, which also may not be embedded elsewhere and only load their own
scripts. Requests are limited in
size, live connections in how many messages they may send, and an unexpected error gives the caller an ID instead of
details.

A caller's page that loses its connection can come back to its call. For that, it gets a random key when the call
begins. The key is only in the memory of the page and of the API, in no address, log or record, and is worth nothing
once the call is over.

### Private networking

Customers, calls, tickets and the audit trail are in Table Storage. You can close it to the internet:

```bash
azd env set ENABLE_PRIVATE_NETWORKING true
azd up
```

The API then runs in a virtual network of its own, and only that network can reach the storage account, through a
[private endpoint](https://learn.microsoft.com/azure/storage/common/storage-private-endpoints). Decide before the first
`azd up`: Azure [can't move the API into a network later](https://learn.microsoft.com/azure/container-apps/networking),
so for an environment that already runs, the deployment stops and says so.

These still have a public address, and still accept only the identities above:

| Resource | Why it stays public |
|---|---|
| The API, with the pages and the tools | Callers and associates come from the internet, and so do the voice agent's tool calls and phone calls from Twilio. If you want the tools to be private, start with [Microsoft's options for tools behind a virtual network](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/toolbox-network-isolation). |
| Foundry | [Twilio and Teams Phone](https://learn.microsoft.com/azure/foundry/agents/how-to/voice-agent-telephony-channels) don't work in a project whose resource can't be reached from the internet. |
| Application Insights and its workspace | The admin page, the scores and the alerts read them, and so do people in the Azure portal. They have the [traces, with what was said](privacy.md#traces). To close them too, add an [Azure Monitor private link scope](https://learn.microsoft.com/azure/azure-monitor/fundamentals/private-link-security). |
| Container Registry | It only has the API's image. Private access needs the Premium plan. |

What's different for you:

- From your computer, neither the Azure portal nor Storage Explorer can open the tables. Use the [customers
  page](operations.md#the-customers-page) and the API, or a computer in the network.
- The network has the range `10.50.0.0/24`. If you want to connect it with others and that range is taken, change it in
  `infra/bicep/modules/network.bicep` or `infra/terraform/network.tf` before the first `azd up`.
- Azure keeps the load balancer and the addresses of the environment in a second resource group, whose name starts with
  `ME_`. Leave it alone. It goes away together with the environment.
- It costs [about $33 a month more](cost.md#what-runs-all-the-time).
- In a [resource group that you brought](deployment.md#use-an-existing-resource-group), only one environment can have
  it, because the DNS zone for the private endpoint has a fixed name.

## Data

[Privacy](privacy.md) lists what is stored, where, for how long, and who can see it. The sample customers are made up.

## On your machine

`python src/api/app.py` has no sign-in, so everybody who reaches it can use every page. By default only your own
computer can. Don't set `HOST` to another address in a network that you share. In Container Apps, the API refuses to
start without sign-in.

## Before you use real data

| Threat | What's there | What you decide |
|---|---|---|
| Somebody pretends to be a customer | Account number and code, few attempts, and the same answer whatever was wrong | Whether a six-digit code is enough for what callers can do, how customers get and change it, and what happens to those who don't have one |
| A caller manipulates the assistant | Rules and limits in code, and a check of the caller's yes | Which attacks fit your business. Add them to the test calls and [run them against the real model](evaluation.md) after every change |
| "I never agreed to that" | The audit trail says how the caller agreed. If the API heard the call, it also has the sentence that was read back and the answer itself | How long to keep it, and whether it has to be unchangeable |
| Personal data turns up where it shouldn't | No codes and no conversations in the API's logs, and by default no transcripts in its storage | Who can open [Foundry's traces](privacy.md#traces), which contain what was said, in which region, and for how long |
| Bots, a rush of calls, or an outage | Limits, people who take over, callbacks and six alerts | Your Foundry quota, your opening hours, and how many associates are there |
| Somebody has more rights than they need | A role for each job, and a narrow role for each identity | Who gives out roles, and how you notice when somebody changes jobs |

- [ ] `DEMO_MODE` is `false`, so the sample customers and the test users are gone.
- [ ] Customers are [added by your admins](operations.md#the-customers-page), or come from [your own
      system](customization.md#connect-your-own-system).
- [ ] Groups have the roles, not single people, and staff need multifactor authentication.
- [ ] Only the people who need it have access to the storage account, the Foundry project and the logs.
- [ ] The guardrail fits your callers. Text that outsiders can write into your records is left out, or checked in the
      API, before the assistant reads it.
- [ ] The live evaluations pass, with your own attacks added, and you repeat them after every change to the model, the
      instructions or the policy.
- [ ] Both switches on the supervisor page have been tried, and [alerts](operations.md#alerts) reach somebody.
- [ ] A budget alert is set.
- [ ] Microsoft Defender for Cloud and Azure Policy are set up the way your organization wants them.
- [ ] You've done an impact assessment. The [transparency FAQ](transparency-faq.md) is a start.

[Production readiness](production-readiness.md) has everything that isn't about security. Microsoft's [guidance on
indirect prompt injection](https://learn.microsoft.com/security/zero-trust/sfi/defend-indirect-prompt-injection)
explains the attacks that hide in documents.

Report vulnerabilities as described in [SECURITY.md](../../../SECURITY.md).
