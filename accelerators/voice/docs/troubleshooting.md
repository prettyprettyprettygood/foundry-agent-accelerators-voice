# Troubleshooting

Look for the message or the symptom in these tables. Three kinds of problems are described elsewhere: [a phone call that
doesn't get through](telephony.md#when-a-call-doesnt-get-through), an associate's phone that doesn't ring, whether it's
[a SIP phone](associate-phones.md#when-a-phone-doesnt-ring) or [an ordinary
one](forwarding.md#when-a-phone-doesnt-ring), and [an alert](operations.md#alerts) about a call center that worked
before.

## On your machine

| What you see | Why | What to do |
|---|---|---|
| `pip install` finds no matching version | Python is older than 3.11, or your organization's package feed doesn't have the version | Check `python --version`. If your organization has its own feed, set `PIP_INDEX_URL` to its address. New versions often arrive there later. |
| `CERTIFICATE_VERIFY_FAILED` from `pip` or from an azd hook | A proxy in your network replaces certificates with its own | Save your organization's root certificate as a `.pem` file, and set `PIP_CERT` (for `pip`) and `SSL_CERT_FILE` (for the hooks) to its path. Don't turn the check off. |
| "The call center can't start." | A setting is missing, or has a value that doesn't work | The rest of the message names the setting and what it takes. |
| "address already in use" | Another program has port 8000 | `PORT=8001 python src/api/app.py` |
| "This app only answers on localhost." | You used the name or the IP address of your computer. Nobody signs in on your machine, so the app refuses every other name. | Open `http://localhost:8000`. |
| The assistant only writes, and there's no microphone button | That's the simulator. Its answers are scripted, and it can't hear. | Turn on **Read replies aloud** to listen to it. To talk to the real assistant, [deploy it](deployment.md). |
| Your change to a scenario does nothing | The API reads the scenario once, when it starts | Restart it. |

## Deploying

| What you see | Why | What to do |
|---|---|---|
| `AuthorizationFailed`, with `roleAssignments/write` in the message | You may create resources, but not give anyone access to them | Ask for [one of these roles](deployment.md#before-you-start). |
| `Authorization_RequestDenied`, "Insufficient privileges to complete the operation" | You may not register applications in your tenant, or the registration of this environment belongs to the colleague who deployed it first | The first time, ask for [the role](deployment.md#before-you-start), or use a registration that somebody else made. After that, [leave the registration alone](deployment.md#more-than-one-environment), or become one of its owners. |
| "Value for ServiceManagementReference property cannot be set to null", or "ServiceManagementReference field is required" | Your tenant wants to know which service a new app registration belongs to | `azd env set SERVICE_MANAGEMENT_REFERENCE <ID>`, with the ID from your service catalog. |
| With Terraform, `azd up` goes no further than "Terraform has been successfully initialized!" | The Azure CLI is waiting for you to sign in to Microsoft Graph, in a page that it opened in your browser | Sign in there. If your organization doesn't allow it, stop `azd up` and [use Bicep](deployment.md#bicep-or-terraform). |
| `RequestDisallowedByPolicy` | An Azure policy of your organization. The message names it. | If it asks for tags, set `RESOURCE_TAGS`. If it forbids public access to storage, set [`ENABLE_PRIVATE_NETWORKING`](security.md#private-networking) before the first `azd up`. For the resources that stay public even then, you need an exemption. |
| The region is "not part of the allowed value(s)" | Foundry voice agents aren't available there | Choose [one of these regions](deployment.md#regions). |
| `InsufficientQuota` | With `SCORE_CALLS`, the deployment adds a model, and your subscription has too little quota left for it in this region | Set [`SCORING_MODEL_CAPACITY`](options.md#scores-for-real-calls) to a smaller number, or ask for more quota. |
| `DeploymentModelNotSupported`, or a SKU that "is not supported by the model" | Azure doesn't have the model that scores calls in this region, in this version or as this SKU | Choose [another one](options.md#scores-for-real-calls). In `westcentralus` there's none, so set `SCORE_CALLS` to `false`. |
| `FlagMustBeSetForRestore`, or a resource that "has been soft-deleted" | In the last 48 hours, an environment of the same name was deleted without `--purge`, or in [a group that you brought](deployment.md#take-it-down). Foundry keeps the name for that long. | Find it with `az cognitiveservices account list-deleted`. Then `az cognitiveservices account purge --name <name> --resource-group <group> --location <region>`. |
| "Another object with the same value for property uniqueName already exists" | Somebody deleted the app registration by hand. Microsoft Entra ID keeps it for 30 days, and its unique name too. | [Restore it, or delete it for good](https://learn.microsoft.com/entra/identity-platform/howto-restore-app). |
| `404` "The specified blob does not exist", with `rawtext.log` in the address | Azure Container Registry was busy and hadn't started to build the image yet. azd waits about a minute for the build's log, then gives up. | Run `azd deploy` again. Nothing was changed. |
| "The new version isn't running" | The new container didn't start. If there was an older one, it still answers. | Run both commands from the message. If the app's log says "The call center can't start.", the setting to correct comes next. |
| "… isn't ready: HTTP Error 500" | The API runs, but can't read its storage. New permissions can take several minutes to work. | Wait a little, then run `azd hooks run postdeploy`. If that doesn't help, [read the log](operations.md#the-api-is-silent). |
| "Anyone can open the associate desk!" | The sign-in settings of the container app are gone. Without them, the app believes whoever claims to be a supervisor. | Run both commands from the message at once. |
| "Didn't find new changes." although you changed something | azd compares the templates with the last deployment, and your change isn't in there | If you changed the [assistant](options.md#the-assistant) or the scenario, run `azd deploy`. If something was changed or deleted in the portal, `azd provision --no-state` puts it back. |
| `409` "The project workspace identity changed during version creation", or `404` "Project not found" that stays | An agent from a deleted project of the same name is in the way. It happened with another accelerator in this repository, and it isn't known whether voice agents can cause it too. | Start a new environment: `azd env new <name>`. Next time, let `azd down` [delete the voice agent first](deployment.md#take-it-down). |

## Signing in

| What you see | Why | What to do |
|---|---|---|
| "You don't have access to this page" | You have no role, or you got it after you signed in | [Get the role](deployment.md#let-colleagues-in), then sign out and in again. |
| "Need admin approval", `AADSTS65001`, `AADSTS90094` | In your tenant, people can't agree to a new application themselves | An administrator [agrees for everyone](https://learn.microsoft.com/entra/identity/enterprise-apps/grant-admin-consent). The call center only asks for the name and the email address. |
| `AADSTS50011` | The registration doesn't know the address that you came from: it's your own registration, or a new domain | Add `https://<address>/.auth/login/aad/callback` as a redirect URI for the platform **Web**. |
| `AADSTS50105` | **Assignment required** is turned on for the enterprise application | Assign the person or their group. |
| Every call goes straight to an associate, and the API's log says "The voice agent couldn't load its tools" | Microsoft Entra ID gives your Foundry project no token for the API, because the project has no role there. The error is `AADSTS501051`, but only Foundry sees it. | Run `azd provision --no-state`, which gives it the role `VoiceAgent`. With your own registration, [assign it yourself](security.md#your-own-app-registration). It can take some ten minutes until it works. |
| An error page after the password, with your own registration | It lacks something that Container Apps needs | Compare it with [these settings](security.md#your-own-app-registration), the federated credential above all. |
| "The call center answered with error 403." for every change, although the pages open | Container Apps only takes changes from a signed-in browser if the request says which page it comes from, in the header `Referer`. A privacy extension, a setting of the browser or a proxy removes it. | Allow the header for this address, or use a browser without the extension. |
| "You need to sign in again.", or "Your sign-in has ended." at the top of the desk | A sign-in lasts eight hours | Load the page again. During a call, use the link **Sign in again** instead: it opens another tab, and the call goes on. |

## Calls from the web page

| What you see | Why | What to do |
|---|---|---|
| "The browser is blocking the microphone." | You or a policy said no when the browser asked | Allow it next to the page's address. On a Mac, the browser also needs permission under **System Settings** > **Privacy & Security** > **Microphone**. |
| "Another app is using the microphone." | A video call, for example | Close the other program. |
| You hear the assistant, but it doesn't hear you | The browser uses another microphone | Choose the right one in the browser's settings for this page. |
| The assistant stops in the middle of a sentence, and then says it again | It took a noise for the caller, or its own voice from the loudspeaker. In our tests, laughing, humming and voices in the background did that. Coughs, sneezes, a barking dog and a slammed door didn't. | Use a headset. To make it less sensitive for everybody, raise `threshold` in `src/agent/voice-agent.yaml` and run `azd deploy`. |
| It answers something that the caller didn't say | It heard a television, or somebody else in the room. Every voice counts as the caller's. | Use a headset, or type. |
| It asks for the code again, although the caller said it | Codes that are spoken don't count | Type it on the page's keypad, or on the phone's. |
| It asks "Just to be sure, should I go ahead?" | The answer wasn't a clear yes, or had something else in it | Say "yes, go ahead", or press the button. In [another language](customization.md#other-languages), only the button counts. |
| It reads the same sentence out again | The API didn't take the yes. It came before the end, there was something else in it, something else was said in between, or the assistant hadn't read the sentence word for word. **Behind the call** says which. It's only there in demo mode; otherwise a supervisor selects the call and finds the reason under **What happened**. | Listen to the end, or press the button, which always works. If it happens often, the workbook counts [how often and why](operations.md#the-assistant-reads-the-same-thing-out-again). |
| "All our lines are busy right now." | Someone has two calls open already, `MAX_LIVE_CALLS` is reached, or there were 60 new calls in a minute | Close other tabs with a call. For more calls, see [capacity](operations.md#capacity). |
| Every call goes straight to an associate | **Ava answers calls** is turned off, or the assistant can't be reached | Look at **Controls** on the supervisor page. If it's on, [find out why the assistant is lost](operations.md#callers-lose-the-assistant). |
| "The connection was lost. We're trying to get you back." | The caller's network is gone for a moment, for example between Wi-Fi and mobile data | Wait. The call goes on once the page has connected again. |
| The browser's console says that the WebSocket failed with error 500, and the API's log has no error | The API refused the connection, usually because the sign-in has ended. Azure's sign-in turns every refusal of a WebSocket into a 500. | Load the page again. For any other reason, look for `/ws/` in the API's log, which has the real number. |
| The call ends by itself | Nobody said anything for a minute, the caller's connection was gone for 30 seconds, or the API was restarted | The page says which. |

## At the desk

| What you see | Why | What to do |
|---|---|---|
| "You're on a call. Finish it or put it back first." | You can only be on one call at a time | Finish it, or put it back in the queue. You can claim callbacks during a call. |
| "The caller is on the line, but this page isn't." | You have the desk open twice. The call stays in the window that joined it. | Go on in that window, or select **Join the call** to have the call in this one. |
| "The caller's microphone is off. They can hear you, but they'll write." | The caller chose to type, or the browser blocks their microphone. There's a similar note if they can't play sound. | Do what the note says. It changes when their sound or microphone comes on. |
| "The caller isn't on the line any more." | They hung up before you joined | If the ticket is under "To call back", call them. |

## What the assistant says and does

| What you see | Why | What to do |
|---|---|---|
| It doesn't know a policy that you wrote | The deployed assistant still has the old files, the document is marked as a draft, or callers use words that aren't in the passage | Run `azd deploy`. Check `status` at the top of the document. [Add the words that callers use.](customization.md#change-the-policy) |
| It mentions a call that you didn't make | In the demo, somebody else called as the same sample customer, and the assistant knows [what a customer called about before](privacy.md#earlier-calls) | Select **Put the sample data back** on the customers page. If you want no such memory at all, set `REMEMBER_CALLERS` to `false`. |
| It hands over what it could do itself | A supervisor lowered a limit or turned something off, or the scenario leaves this action to people on the phone | The desk shows the reason next to the request. The rules and limits are explained in [customization.md](customization.md). |
| It doesn't follow your new instructions | They're part of the voice agent, and a restart of the API doesn't change that | Run `azd deploy`, and make a new call. |
| It gets a name wrong | Speech recognition doesn't know the word | Add it to `phrases` in `pack.json`, and run `azd deploy`. |
| It says a name wrong | The voice doesn't know how the name is spoken | Add it to `pronounce` in `pack.json` with how it sounds, such as `"Kiruna": "kee roo nah"`, and run `azd deploy`. The page still shows the name the way it's written. The local simulator speaks with your browser's voice, which doesn't use this list. |
| It says that it didn't get that, although the page shows what the caller said | The safety filter stopped it. The API's log has a warning for each time. | If your callers often have to talk about such things, [choose another guardrail](security.md#content-safety). |

## Live evaluations and monitoring

| What you see | Why | What to do |
|---|---|---|
| "… turned us away (403)" | You don't have the role **Supervisor**, or azd's token is older than your role | `azd auth logout`, then `azd auth login`. For a pipeline, see [its permissions](deployment.md#deploy-from-a-pipeline). |
| "Azure turned us away at …" | The token in `EVAL_TOKEN` comes from an application that isn't on the list | [Add it to the list](security.md#programs-that-call-the-api), and run `azd provision`. A pipeline that deploys with `voice-deploy.yml` puts itself on it. If somebody has deployed from a computer since, it's off again until `AZURE_CLIENT_ID` is [set there too](deployment.md#deploy-from-a-pipeline). |
| "No test call matches.", although there are some | `DEMO_MODE` is off, and these need a sample customer or an associate | Run them against [another environment](deployment.md#more-than-one-environment), or write a test call [that needs neither](evaluation.md#with-real-customers). |
| The workbook is empty | Measurements take a few minutes to arrive, or you may not read them | Make a call and wait five minutes. You need the role **Log Analytics Reader**. |
| The admin page has a call, but not its cost and steps | An answer is in the traces about half a minute after it's over, and now and then Azure needs longer | Wait a minute and select **Refresh**. If no call ever has them, the Foundry project isn't connected to Application Insights. `azd provision --no-state` connects it again. |
| "Application Insights didn't answer." or "… couldn't answer" | Usually a short outage in Azure | Wait a minute and select **Refresh**. Meanwhile the page counts what the API itself knows, and says what is missing. If it stays that way, the API's log has the error. |
| "This app isn't allowed to read Application Insights." | The app's identity got its role only just now, or somebody took it away | Wait ten minutes. If the message stays, run `azd provision --no-state`, which gives the role back. |
| "No call has a score yet" | `SCORE_CALLS` is off, nobody has spoken to the assistant yet, or it's too early. Foundry scores once an hour, only calls that have been over for a few minutes, and only those in which the caller spoke. | [Turn it on](evaluation.md#score-real-calls), and make a call with your voice. If it's on and there's nothing after two hours, run `python scripts/hooks/score_calls.py --days 1`. It scores the calls of the last day now, and says what goes wrong. |
| "The content filter of the model that scores calls blocked this one." | Something in the conversation looked like an attack on a model. Usually it's a caller who told the assistant to ignore its instructions. | One call is no reason to worry. If it's every call, look at what your tools tell the assistant to do, because the filter reads that too. One of ours said "Never ask for the code out loud.", and the filter refused 4 of 44 calls with that sentence. |
| "Nothing was scored: …" | Foundry found no calls, or couldn't read or score them. The rest of the message says which. | For missing permissions, wait ten minutes, because new roles need time. For "429" or "rate limit", raise `SCORING_MODEL_CAPACITY`. If [the words are protected](privacy.md#traces), the project's identity needs a role to read them. |

## If nothing here fits

[Operations](operations.md#where-to-look) lists where each kind of problem leaves its traces. If you think that the
accelerator is wrong, [open an issue](https://github.com/microsoft-foundry/foundry-agent-accelerators/issues). Say what
you did, what you saw, and which versions you have (`azd version`, `azd extension list --installed`). Leave out names,
phone numbers, subscription IDs and anything that a caller said.
