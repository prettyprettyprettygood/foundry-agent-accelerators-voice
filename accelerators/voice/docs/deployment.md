# Deployment

This guide takes you from a clone to a call center in your Azure subscription, and back to nothing. You can try the
whole app [on your own machine](../README.md#run-it-locally) first, without Azure.

Run every command from `accelerators/voice`, the folder with `azure.yaml`.

## Before you start

| You need | Why |
|---|---|
| An Azure subscription where you're **Owner**, or **Contributor** together with **User Access Administrator** or **Role Based Access Control Administrator** | The deployment creates resources and gives their identities access to each other. |
| The role **Application Developer** in Microsoft Entra ID, or [an app registration that somebody else made](security.md#your-own-app-registration) | People sign in to the call center with an app registration, and the deployment creates it together with its enterprise application. Where every member may register applications, you don't need the role. Some organizations also want to know which service an application belongs to. If yours does, set [`SERVICE_MANAGEMENT_REFERENCE`](options.md#people) first. |
| [Azure Developer CLI](https://learn.microsoft.com/azure/developer/azure-developer-cli/install-azd) (`azd`) 1.37.0 or later | It runs the deployment. The first time, it offers to install the `azure.ai.agents` extension, 1.2.0 or later. If you have an older one, run `azd extension upgrade azure.ai.agents`. |
| Python 3.11 or later | The deployment runs a few Python scripts. They don't need any packages. |

You don't need Docker, because Azure builds the image. With Bicep, `azd up` works without the Azure CLI, but several
commands in these docs use it. The [Terraform flavor](#bicep-or-terraform) needs Terraform and the Azure CLI.

## Regions

azd suggests `eastus2`. These 17 regions offer Foundry voice agents together with the model that the accelerator uses:

| Model | Regions |
|---|---|
| `gpt-realtime-2.1` | `australiaeast`, `canadacentral`, `canadaeast`, `centralus`, `eastus`, `eastus2`, `francecentral`, `japaneast`, `northcentralus`, `southeastasia`, `southindia`, `swedencentral`, `uksouth` |
| `gpt-realtime-2.1-datazone` | `southcentralus`, `westcentralus`, `westus`, `westus3` |

The deployment picks the model that the region has. Your data is stored in the region, but speech can be processed
somewhere else: [where speech is processed](privacy.md#where-speech-is-processed) explains it, including a setup that
stays in the EU.

Microsoft adds regions over time. Compare the lists for [voice
agents](https://learn.microsoft.com/azure/foundry/agents/concepts/limits-quotas-regions#supported-regions) and for
[models](https://learn.microsoft.com/azure/ai-services/speech-service/regions?tabs=voice-live), then add a region to
`infra/bicep/main.bicep`, to `infra/terraform/variables.tf` and to this table. If it has only the `-datazone` model, add
it to `DATA_ZONE_ONLY` in `scripts/hooks/voice_agent.py` too. A test keeps the lists equal.

## Deploy

```bash
azd auth login
azd env new contoso-calls
azd up
```

`contoso-calls` is the name of your environment. It becomes part of the resource names and can have up to 40 characters.
azd asks for a subscription and a region, and then:

1. writes the definition of the assistant from the scenario and your settings,
2. creates the resources in a new resource group, `rg-contoso-calls`,
3. builds the image of the API in Azure Container Registry, with only the scenario that you chose in it,
4. starts the API, and creates the voice agent that calls its tools,
5. waits until the new version answers, checks that the API turns away a made-up sign-in, and prints the address.

To have [several scenarios](customization.md#run-another-scenario-or-several) in one deployment, choose them first, for
example with `python scripts/select_scenario.py --all`. Each gets its own voice agent. That costs nothing extra until
somebody calls.

The first time takes about seven minutes. You can run `azd up` again at any time. Provisioning doesn't change which
version of the API is running, only the deployment step does. Now and then Azure takes a quarter of an hour to update
the Foundry account, even if nothing about it is new. azd waits for that.

Four choices have to be made before the first `azd up`, because another one doesn't change them: the region, [the
resource group](#use-an-existing-resource-group), [Bicep or Terraform](#bicep-or-terraform), and how many copies Azure
Storage keeps (`STORAGE_SKU`). For everything else, see [options](options.md).

## Check that it works

azd printed two addresses, one for callers and one for staff. In the retail scenario, a first round takes about ten
minutes:

1. Open the address for callers and sign in. Under **Call as a sample customer**, pick Casey Jensen.
2. Choose **Start call** and allow the microphone, or choose **Type instead**.
3. Say "Cancel my helmet order". Give the account number that the page shows, and type the code on the keypad.
4. Listen to what Ava reads back, and say yes. Then ask for a person, and stay on the line.
5. Open the address for staff in another tab. Pick **Alex Wilber** and open **Desk**. Choose **Take this call**. You're
   now talking to yourself, as an associate. Finish the call.
6. Back on the start page, pick **Miriam Graham** and open **Supervisor**. It has the call, what was decided and why,
   and the limits.
7. Pick **Irvin Sayers** and open **Customers**. Add somebody with an order, and note the code that you get. Then call
   as that customer.
8. Pick **Patti Fernandez** and open **Desk**. She has no role, so the page says who to ask for one.
9. Five minutes later, open **Admin** as Irvin or Miriam. Your calls are in the list, with the time that each step took
   and what they cost. To see the page with more in it, turn on **Sample calls**.

`azd env get-value API_URL` prints the address for callers again. The one for staff is the same with `/staff` at the
end.

The deployment gave you the roles **Supervisor**, **Admin** and **Tester**, so you can also open every page as yourself.
To check the model as well, let a script make a few calls:

```bash
pip install -r requirements-dev.txt
python evals/run_evals.py --live --tier smoke
```

These calls use the real model, so they cost money. They put the sample data back before each call, which overwrites
what you changed by hand. [Evaluation](evaluation.md) explains the results.

### Let colleagues in

Everyone in your tenant can sign in and make calls. The pages for staff need a role:

| Role | Opens |
|---|---|
| **Associate** | The desk |
| **Supervisor** | The desk, the supervisor page, the admin page and the assistant page |
| **Admin** | The customers page, the admin page and the assistant page |
| **Tester** | In demo mode, all pages as one of the [test users](security.md#test-users). That's the one for colleagues who want to look around. |

1. In the [Microsoft Entra admin center](https://entra.microsoft.com), open **Enterprise applications** and find **Call
   center (contoso-calls)**.
2. Open **Users and groups**, add your colleagues, and give them a role. For a second role, add them again.
3. Ask them to sign out and in again. A role only counts from the next sign-in.

[Assigning a group](https://learn.microsoft.com/entra/identity/enterprise-apps/assign-user-or-group-access-portal) needs
Microsoft Entra ID P1 or P2.

### Connect a phone number

The assistant can also answer a phone number, through Twilio or Teams Phone. The [phone guide](telephony.md) has the
steps.

## What has been tested

In December 2026, we deployed this version to Azure, into four new environments. Those are the test deployment that the
other pages mention: Bicep, East US 2, `gpt-realtime-2.1`, and azd 1.40.1 with version 1.2.0 of its
`azure.ai.agents` extension. One of them now runs all four scenarios at one address. Another one had [private
networking](security.md#private-networking).

`azd up` created the app registration there too. Our tenant wanted a service reference for it, but no role from the
person who ran it. The test calls came from scripts, with a token of that person or of the API's identity. For the
sign-in in a browser, we ran the same container behind the same sign-in settings once more, with a small stand-in for
Microsoft Entra ID that lets made-up people in. One person with a real account has used the pages too.

| Part | Tried in Azure | Not tried in Azure |
|---|---|---|
| Deployment | Four new environments, more than 50 updates, every hook, each scenario alone and all four together, and `azd down` | [Terraform](#bicep-or-terraform), which has only passed its own tests. Newer versions of the azd extension |
| Private networking | A new environment with it. `azd up` took nine minutes, the API reached its storage, and five live test calls passed. From outside, the storage refused a valid token. `azd down` took half an hour | Connecting its network with others |
| Sign-in | The app registration that `azd up` creates, roles, test users, made-up headers, broken tokens, and a program with its own token. In a browser, with the stand-in: signing in and out, links to a page, the end of a session, and changes on every page. In Edge, one person signed in with a real account that has the roles from the deployment | Real accounts without a role, and roles that come from a group |
| Web calls | All 74 test calls, [typed and by voice](evaluation.md#what-our-test-deployment-scored). Broken connections, ten minutes in the queue, and 10 calls at once. In a [load test](../scripts/perf/README.md) with a stand-in for Foundry, the API carried 80 | More than 10 real calls at once |
| Phone calls that Foundry answers | One person called through Twilio from a real phone, typed the code on its keypad, and had a return set up. How a call ends, in some 370 calls with recorded callers and no phone | Teams Phone, and transfers |
| Phone calls through the API | One person made two calls through Twilio from a real phone, typed the code on its keypad, and took over one of them at the desk. Whole calls with recorded callers and a script in the place of Twilio: also a supervisor who reads along, and an update in the middle of a call. In the load test, the API carried 60 at once | Many different phones, phone companies and countries |
| Associates' phones | A real Linphone, [with some conditions](associate-phones.md#what-weve-tried) | Other phones and phone systems, and a call over the internet |
| Call forwarding | Whole calls with the real assistant, from phones and browsers, but [with a script in the place of Twilio](forwarding.md#what-weve-tried) and the associates' phones. A preview of the deployment, with the API key's secret in a key vault | A call to a real phone |
| Speech | Synthetic voices, also with background noise, [with an accent, and in Spanish](transparency-faq.md#how-was-it-evaluated). One real person, for a few minutes | Many different people, bad lines, and anybody who really speaks Spanish |
| Pages | Chromium and Edge on a Mac. Every page, and typed calls from start to end, also in the browser engines of Safari and Firefox | The microphone in Safari and Firefox, and phones |
| Admin page, alerts and workbook | Every query, on the traces of more than 4,000 sessions. Two of the six alerts went off | The other four alerts going off |
| Scores for real calls | The spoken test calls of all four scenarios, every hour and on request | Whether [the scores](evaluation.md#score-real-calls) match what people think |
| Pipeline | Its test calls, made with the pipeline's rights | The workflow in GitHub Actions |
| Dev container | Nothing | A codespace. Built on a Mac, it passes every check in the [contribution guide](contributing.md) |

Expect to fix something in the parts that nobody has tried.

## Use an existing resource group

```bash
azd env set EXISTING_RESOURCE_GROUP rg-shared
```

Set it before the first `azd up` of an environment. If you set it later, the deployment doesn't move anything; it
creates a second set of resources. The group itself is left as it is, and several environments can share it.

With Bicep you still need the permissions on the subscription, because that's where the deployment is recorded. Also,
[`azd down` doesn't delete resources](#take-it-down) in a group that you brought, so you do that yourself.

With Terraform, these [resource
providers](https://learn.microsoft.com/azure/azure-resource-manager/management/resource-providers-and-types) have to be
registered in the subscription already: `Microsoft.App`, `Microsoft.CognitiveServices`, `Microsoft.ContainerRegistry`,
`microsoft.insights`, `Microsoft.ManagedIdentity`, `Microsoft.OperationalInsights`, `Microsoft.Storage`, and for
[private networking](security.md#private-networking) also `Microsoft.Network`.

## Bicep or Terraform

Bicep is the default. To use Terraform, switch before the first `azd up` of an environment:

```bash
python scripts/select_iac.py terraform
az login
azd up
```

You need Terraform 1.11 or later. It takes its sign-in from the Azure CLI, not from azd. azd calls its [support for
Terraform](https://learn.microsoft.com/azure/developer/azure-developer-cli/use-terraform-for-azd) a beta feature.

Terraform also needs access to Microsoft Graph, even if you bring your own app registration: each time it starts, it
asks the Azure CLI for a Graph token. Some organizations don't allow that on every computer. The Azure CLI then opens a
sign-in page in your browser, and `azd up` waits for it without a message. Use Bicep there.

Both flavors create the same resources with the same settings. Don't switch an environment that's already deployed: each
flavor only knows what it created itself. Terraform would stop because resources already exist, and Bicep would create a
second set.

Terraform keeps its state on your computer, in `.azure/<environment>/infra`. To share it with colleagues or a pipeline,
store it in Azure before the first `azd up`:

1. Create a storage account with a blob container for the state.
2. Add an empty `backend "azurerm" {}` block to the `terraform` block in `infra/terraform/providers.tf`.
3. Create `infra/terraform/provider.conf.json`:

   ```json
   {
     "resource_group_name": "${RS_RESOURCE_GROUP}",
     "storage_account_name": "${RS_STORAGE_ACCOUNT}",
     "container_name": "${RS_CONTAINER_NAME}",
     "key": "${AZURE_ENV_NAME}.tfstate"
   }
   ```

4. Set the three values with `azd env set`, for example `azd env set RS_CONTAINER_NAME tfstate`.

If associates [use SIP phones](associate-phones.md) or the app [calls them](forwarding.md), the state has the password
for the phone service or the secret of the Twilio API key in it. Then few people should be able to read that container.

Let one person or the pipeline do all the deployments. Terraform gives the roles **Supervisor**, **Admin**,
**Tester** and **Foundry User** to whoever deploys, and takes them away from whoever deployed before.

## Check your changes before you deploy

```bash
pip install -r requirements-dev.txt
python -m pytest
python evals/run_evals.py
python scripts/select_scenario.py --check
az bicep build --file infra/bicep/main.bicep --stdout > /dev/null
```

None of these needs Azure. The browser tests are skipped until you run `playwright install chromium firefox webkit`, and
the storage tests until [Azurite](https://learn.microsoft.com/azure/storage/common/storage-use-azurite) is running. For
Terraform, run `terraform init -backend=false` and `terraform test` in `infra/terraform`.

`azd provision --preview` shows what Bicep would change, except for the app registration: previews [don't cover
Microsoft Graph resources](https://learn.microsoft.com/graph/templates/bicep/limitations). In a new clone, run `python
scripts/hooks/voice_agent.py` first. It writes the definition of the assistant, which azd wants to read. For a preview,
azd doesn't run it for you.

## Deploy from a pipeline

[`voice-deploy.yml`](../../../.github/workflows/voice-deploy.yml) tests the accelerator, deploys it and lets the
assistant take a few calls. It does nothing until you have set it up in your copy of the repository, once.

Use a private repository. GitHub writes the settings into the log, with the subscription, the address for alerts and the
phone numbers, and everybody can read the logs of a public one. A fork of a public repository can't be made private, so
[duplicate it](https://docs.github.com/repositories/creating-and-managing-repositories/duplicating-a-repository)
instead. If you do deploy from a fork, switch its workflows on first, on the **Actions** page.

With Bicep:

1. Run `azd up` from your computer. Then give the app registration that this created to the pipeline, so that the
   pipeline doesn't need permission to register applications:

   ```bash
   azd env set EXISTING_ENTRA_CLIENT_ID "$(azd env get-value ENTRA_CLIENT_ID)"
   ```

2. Run `azd pipeline config`. You need admin rights on the repository. azd creates an identity for the pipeline, gives
   it **Contributor** and **User Access Administrator** on the subscription, and stores your settings as variables of
   the repository. GitHub signs in with a federated credential, so the only secrets are the ones for phones, if you use
   them: `SIP_PASSWORD` for [SIP phones](associate-phones.md), and `TWILIO_API_KEY_SECRET` for [call
   forwarding](forwarding.md). Answer its questions like this:

   - How to authenticate: **Federated Service Principal (SP + OIDC)**. Step 4 needs an app registration, and the managed
     identity that azd recommends doesn't have one.
   - Whether to add `azure-dev.yml`: no, because `voice-deploy.yml` takes its place.
   - Which subjects to use: the ones that it detects.
   - Whether to commit and push your changes: no, because the next steps have to come first.

3. In the settings of the repository, create an
   [environment](https://docs.github.com/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
   with the name `voice`, and let only the branch `main` deploy to it. If someone should approve each deployment, add
   them as a reviewer here. In a private repository, environments need a paid GitHub plan, and reviewers need GitHub
   Enterprise.
4. In the [Microsoft Entra admin center](https://entra.microsoft.com), open **App registrations** and the one for the
   pipeline. azd printed its name, which starts with `az-dev-`.

   - Let the environment sign in. Under **Certificates & secrets** > **Federated credentials**, open the credential for
     `main` and copy its subject. Then select **Add credential** > **Other issuer**. The issuer is
     `https://token.actions.githubusercontent.com`. For the subject, take the one you copied and replace
     `ref:refs/heads/main` at the end with `environment:voice`.
   - Then delete the credentials that azd created: their names end in `-pull_request`, `-main` and the name of your
     branch. With them, whoever can push a branch could write a workflow that signs in to your subscription without the
     environment, and so without its approval. If you run `azd pipeline config` again, it creates them again.
   - Let the pipeline make test calls. Under **API permissions**, add **Call center (contoso-calls)** > **Application
     permissions** > **Supervisor**, and grant admin consent.
   - Copy its **Application (client) ID** from the **Overview** page, and tell your own environment about it. Otherwise
     the next deployment from your computer takes the pipeline off [the list of applications that may call the
     API](security.md#programs-that-call-the-api), and its test calls fail:

     ```bash
     azd env set AZURE_CLIENT_ID <the pipeline's client ID>
     ```

5. Under **Settings** > **Secrets and variables** > **Actions** > **Variables**, where azd put your settings, add
   `VOICE_DEPLOY_ENABLED` with the value `true`. Then start **Voice deploy** on the **Actions** page.

From then on, a push to `main` that changes the accelerator deploys it. A change to its docs doesn't. To change a
setting, change its variable. Which scenarios run is what `scenarios/ACTIVE` says in the repository.

If another accelerator deploys from the same repository, move the variables of this one to its environment, except for
`VOICE_DEPLOY_ENABLED`. GitHub reads that one before it opens the environment.

With Terraform, some steps are different:

- Store the state [in Azure](#bicep-or-terraform) first. `azd pipeline config` insists on it.
- Start with [your own registration](security.md#your-own-app-registration) before the first `azd up`, and leave out the
  command in step 1. Terraform would delete the registration that it created itself.
- Add a step with `hashicorp/setup-terraform` to the workflow, and `ARM_USE_OIDC: "true"`, `ARM_CLIENT_ID` and
  `ARM_TENANT_ID` to the job's `env`.

## More than one environment

```bash
azd env new contoso-calls-test
azd up
azd env select contoso-calls
```

Each environment has its own resources, app registration, settings and data. A second one is the place to try a change
with the real model. The scenarios that run and the choice between Bicep and Terraform are files in your working copy,
so they apply to whichever environment you deploy next.

To continue on another computer, create an environment with the same name, subscription and region, run `azd env
refresh`, and set your options again. A team can share them with [remote
environments](https://learn.microsoft.com/azure/developer/azure-developer-cli/remote-environments-support).

With Bicep, every `azd up` also updates the app registration, and only its owners may do that. Before a colleague
deploys the same environment, take the registration out of the deployment, or add your colleague as an owner:

```bash
azd env set EXISTING_ENTRA_CLIENT_ID "$(azd env get-value ENTRA_CLIENT_ID)"
```

## Take it down

```bash
azd down --purge
```

This deletes the resource group with everything in it, including calls and audit trails. It takes about half an hour.
Let it finish, because azd releases the name of the Foundry resource last. Without `--purge`, that name stays [blocked
for 48 hours](https://learn.microsoft.com/azure/ai-services/recover-purge-resources), and the next `azd up` under the
same name fails.

First, a script asks whether to delete the voice agents, one for each scenario that you deployed, and disconnect their
phone numbers. Say yes: an agent that outlives its project can block the next deployment under the same name. This
happens right away, before azd asks about the rest. In a script, where nobody can answer, both questions need their
answer in the command:

```bash
AZD_CONFIRM_FOUNDRY_CLEANUP=contoso-calls azd down --purge --force
```

What stays:

| What | When | How to delete it |
|---|---|---|
| The app registration | Bicep | `azd down` prints the command, unless `EXISTING_ENTRA_CLIENT_ID` is set. Then it's `az ad app delete --id <client ID>`. If you keep it, the next deployment of the environment uses it again. |
| The pipeline's identity | You ran `azd pipeline config` | Delete its app registration, which starts with `az-dev-`. Until then it may change everything in the subscription. |
| All Azure resources | Bicep with `EXISTING_RESOURCE_GROUP` | `azd down` only asks about the voice agent, and then stops. After a failed deployment, azd would take your group for its own and delete all of it. Filter the group by the tag `azd-env-name` with the name of your environment, and delete what you find. |
| The name of the Foundry resource, for 48 hours | `EXISTING_RESOURCE_GROUP`, with or without `--purge` | Run the command that `azd down` prints, after the resource is deleted. It needs permissions on the subscription. |
| Settings at the phone provider | Twilio or Teams Phone | [Disconnect a line](telephony.md#disconnect-a-line) |

Terraform deletes everything that it created, in an existing group too.

If you deploy the environment again, azd asks for the region. Choose the same one, or you get other resource names. In a
group that you brought, run `azd provision --no-state` and then `azd deploy` instead of `azd up`, because azd doesn't
notice that the resources are gone.
