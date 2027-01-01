# Production readiness

This accelerator shows how an AI voice agent can take calls without having the last word. **It isn't ready for real
customers as deployed:** the customers are made up, the rules are examples, and it runs in one place. Below is what to
replace, what to keep, and what else changes when real people call.

## What to replace, and what to keep

| Area | What's here | Before real callers | Keep |
|---|---|---|---|
| **Customers and records** | Made-up customers in the call center's own table | [Connect your own system](customization.md#connect-your-own-system). If you have none for this, keep the table and [add your customers](operations.md#the-customers-page). | The API decides on current data. The same request, sent twice, changes something once. |
| **Who is calling** | An account number and a six-digit code | The proof that your organization accepts, such as a code by text message, or a sign-in on your website | The secret is typed, so that the model doesn't get it. The API counts attempts, and doesn't say what was wrong. |
| **Rules** | Examples in `scenarios/<scenario>/rules.py` | The rules of your business. Each one has an owner and a [test call](evaluation.md#add-a-test-call). | Rules are code. An instruction to the model is never the only thing that stops a change. |
| **The caller's yes** | In calls that go through it, the API compares the answer with what was read back, in English. When Foundry answers the phone, it has to believe the assistant. | Decide what may be completed [on the phone](telephony.md#what-is-different-on-the-phone). For everything else, a person decides, or the caller confirms in your app. | The API words the question, and checks the answer itself wherever it can hear it. |
| **The assistant** | Instructions and voices for companies that don't exist | Your own words, tried with the accents, names and noise of your callers. A model that [processes speech where you're allowed to](privacy.md#where-speech-is-processed). | A new model, new instructions or new policy go live after the live evaluations have passed in a test environment. Nothing here enforces that. |
| **The desk** | One page for one team: a queue, callbacks and approvals. [Phones can ring](forwarding.md) for a queue. No shifts, no skills, no statistics for each person. | Enough people for the queues. Or your own contact center software: [its queue can take the callers](associate-phones.md#a-contact-centers-queue) that the API carries. To have the tickets there too, start with `src/api/core/handoff.py`, which creates them, and `src/api/core/desk.py`, which has everything that a person can do with them. | One person owns a ticket and approves in their own name. A request that nobody picks up becomes a callback if there's a number to call. |
| **The phone line** | Numbers at Twilio or Teams Phone, without a recording. Where Foundry answers them and the assistant fails, [nobody takes over](operations.md#phone-calls-that-fail). | Opening hours, what to say in an emergency, unwanted calls, an alert for calls that fail, and the notices that your country requires | Callers hear at once that they talk to an assistant, and can always ask for a person. |
| **Calls and audit trail** | One table in one region, [without a backup](operations.md#data-and-backup) | A copy that nobody can change, if you have to prove something later | Each change has the sentence that the API wrote, how the caller agreed, and which rule allowed it. |
| **The API** | One replica. A restart ends the calls from the web page, and phone calls that go through the API start over. | [More than one replica](#more-than-one-replica), when you need it | If the assistant fails in a call that the API carries, the caller gets a person, or a callback if there's a number to call. |
| **Access** | Public addresses, sign-in with Microsoft Entra ID, no keys. The storage account can be [closed to the internet](security.md#private-networking). | Your own address, a proxy that filters, multifactor authentication for staff | A role for each job, a narrow role for each service, and no keys. |
| **Monitoring** | An [admin page](operations.md#the-admin-page) with every call of the last 30 days, a workbook, and six alerts that nobody gets until you set `ALERT_EMAIL` | Somebody who is on call, and limits that fit your number of calls. If a model scores calls, a check of its scores by people | What callers say stays out of the API's logs and metrics. It's in [Foundry's traces](privacy.md#traces), so few people should be able to read those. |
| **Releases** | `azd up` from your computer, or a [pipeline](deployment.md#deploy-from-a-pipeline) | A test environment with live evaluations, and an approval before production | The offline evaluations pass before anything is deployed. The pipeline sees to that. Before `azd up` from your computer, run them yourself. |

## Your own address

Container Apps gives the call center an address like `ca-contoso-calls-api.<something>.eastus2.azurecontainerapps.io`.
For an address of your own:

1. [Add the domain and a
   certificate](https://learn.microsoft.com/azure/container-apps/custom-domains-managed-certificates) to the container
   app. `azd env get-value API_CONTAINER_APP_NAME` prints its name.
2. Add the domain to the templates too. With Bicep, the next `azd provision` would remove it otherwise. In
   `infra/bicep/modules/app.bicep`, `ingress` gets this line:

   ```bicep
   customDomains: [ { name: 'calls.contoso.com', bindingType: 'SniEnabled', certificateId: '<resource ID>' } ]
   ```

   For Terraform, there's the resource `azurerm_container_app_custom_domain`.
3. Let people sign in there: add `https://calls.contoso.com/.auth/login/aad/callback` to the redirect addresses in
   `infra/bicep/modules/registration.bicep` or `infra/terraform/registration.tf`, or to a [registration of your
   own](security.md#your-own-app-registration).

The old address keeps working. The assistant's tools and azd continue to use it.

## Behind a proxy

Azure Front Door, or a proxy of your own, can keep out bots and limit requests. Four things have to be right:

| What | Why | What to do |
|---|---|---|
| The host name | The API accepts live calls and changes only from its own pages, so `Origin` and `Host` must be the same. With another name the page opens, but every call ends at once with "The connection was lost." | Give the container app the address that visitors see, as described above, and let the proxy pass on the original `Host`. |
| Long connections | Calls, the desk and the supervisor page use WebSockets. [Front Door supports them](https://learn.microsoft.com/azure/frontdoor/standard-premium/websocket), but doesn't promise to keep one open. | Nothing. When a connection breaks, the page connects again by itself, and a call [goes on where it was](architecture.md#a-call-in-the-browser). |
| The caller's address | Callers who don't sign in get two calls at a time for each address. Behind a proxy, all of them seem to come from the same one. | Change `_caller` in `src/api/routes.py` so that it reads the address from the proxy's header. Front Door sends it as [`X-Azure-SocketIP`](https://learn.microsoft.com/azure/frontdoor/front-door-http-headers-protocol). |
| The way around it | The container app still answers on its own address. The voice agent needs that for its tools. | To send everybody else through Front Door, refuse requests in `src/api/guards.py` that don't have the [ID of your Front Door](https://learn.microsoft.com/azure/frontdoor/origin-security) in `X-Azure-FDID`. Leave out `/mcp`, which has its own check, and `/healthz` and `/readyz`. Twilio comes the way that its address says, and that's the one in your browser when you create it on the admin page. So open that page through the proxy. |

## More than one replica

One replica has room for about 50 web calls or 25 phone calls at a time, says our [load
test](../scripts/perf/README.md) in Azure. A bigger container doesn't help, because the API is one Python process and
uses one core. Phone calls that Foundry answers hardly need the API, because their sound goes straight to Foundry. The
other reason for a second replica is that a restart interrupts the calls of that moment.

A second replica doesn't work without changes, because these live in the memory of the process:

| What | Where | With two replicas |
|---|---|---|
| The live calls, with their sound and captions | `switchboard.py`, `relay.py`, `twilio.py`, `dialer.py` | An associate on the other replica can't join: the desk says that the caller has left. If a caller's connection breaks, the page or Twilio may come back to the other replica, and then the call is over. The same with an associate [whose phone we called](forwarding.md): if Twilio connects them to the other replica, it doesn't know the call and hangs up |
| What was said, to check the caller's yes | `consent.py`, through `Calls.witness` | The assistant's tool calls can arrive at the other replica, which heard nothing and accepts no yes |
| Events for the pages, such as "open the keypad" and "a new ticket" | `events.py` | Pages miss what happens on the other replica |
| The limits on calls | `switchboard.py`, `calls.py` | Each replica counts for itself |
| Which of these calls are still going on | `housekeeping.py` | One replica closes calls of the other |

Everything else is in storage. So a call center that has Foundry answer all its calls (`CALLER_ACCESS=off`) needs one
change: share the events, for example with Redis or Azure Web PubSub in place of the `Hub` in `events.py`.

If calls go through the API, split the app in two. One runs the pages and the live calls, the other the assistant's
tools, and they share the events and what was said. Each replica of the first app keeps its own calls, so it also has to
send an associate to the replica that has the caller.

## Quotas and distance

Foundry accepts [100 new voice connections a
minute](https://learn.microsoft.com/azure/ai-services/speech-service/speech-services-quotas-and-limits) for each Foundry
resource. Every call needs one, from the web page or the phone, and all voice agents in the resource share them. When a
connection comes without the assistant's tools, the API opens another one, and that counts too. The API stops at 60 new
calls a minute. Ask Foundry for more before you raise that number.

Keep the API and its storage in the same region, as the templates do. Preparing or making a change takes about 20
requests to the table, one after the other, while the caller waits. In our test deployment that took 0.13 and 0.18
seconds, and never more than 0.3. Your own system adds to that.

## Go-live checklist

- [ ] [The first kind of call](design-decisions.md#which-calls-to-start-with) is chosen, and somebody from the business
      owns its rules.
- [ ] `DEMO_MODE` is `false`, which also removes the test users. The customers are real, and callers prove who they are
      in the way your organization requires.
- [ ] The checklists for [security](security.md#before-you-use-real-data) and [privacy](privacy.md#before-real-callers)
      are done.
- [ ] Every rule has a test call. The offline and the live evaluations pass, and people who sound like your callers have
      [tried it out loud](evaluation.md#test-speech-and-noise), also with questions that have nothing to do with your
      company.
- [ ] Associates have practiced at the desk. During opening hours there's somebody for every queue, and somebody calls
      back.
- [ ] You've decided what happens to callers who insult or harass. Nothing tells the assistant to warn them or to hang
      up. In nine test calls it stayed polite, offered a person and kept the call open, so these calls reach your
      associates. Tell them when they may end one.
- [ ] Supervisors have switched the assistant off and on again, and know when to do it.
- [ ] Alerts reach a person who knows [what to do](operations.md#alerts).
- [ ] In a test environment, you've restarted the API during a call, and seen what happens when your own system doesn't
      answer.
- [ ] `MAX_LIVE_CALLS`, the quota in Foundry and the budget fit your busiest hour.
- [ ] You've written down what you compare with: how long callers wait today, how many calls end without a second one,
      and what a call costs.
- [ ] You start small, with one group of callers or one number, and a supervisor reads the calls every day.
