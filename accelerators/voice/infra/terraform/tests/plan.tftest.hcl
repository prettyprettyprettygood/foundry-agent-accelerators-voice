# What Terraform would create, checked without Azure: terraform init -backend=false && terraform test
# The providers are mocked, so nothing is signed in to and nothing is created.

mock_provider "azuread" {
  mock_data "azuread_client_config" {
    defaults = { object_id = "11111111-1111-1111-1111-111111111111" }
  }
  mock_data "azuread_service_principal" {
    defaults = {
      client_id = "00000003-0000-0000-c000-000000000000"
      oauth2_permission_scope_ids = {
        openid  = "aaaaaaaa-0000-0000-0000-000000000001"
        profile = "aaaaaaaa-0000-0000-0000-000000000002"
        email   = "aaaaaaaa-0000-0000-0000-000000000003"
      }
    }
  }
  mock_resource "azuread_application" {
    defaults = { id = "/applications/44444444-4444-4444-4444-444444444444", client_id = "55555555-5555-5555-5555-555555555555" }
  }
  mock_resource "azuread_service_principal" {
    defaults = { object_id = "66666666-6666-6666-6666-666666666666" }
  }
}

mock_provider "azapi" {
  mock_resource "azapi_resource" {
    defaults = {
      id       = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/a/projects/p"
      identity = { principal_id = "77777777-7777-7777-7777-777777777777", tenant_id = "00000000-0000-0000-0000-000000000002" }
    }
  }
  mock_data "azapi_resource_list" {
    defaults = { output = { id = "/subscriptions/00000000-0000-0000-0000-000000000003/resourceGroups/shared/providers/Microsoft.KeyVault/vaults/kv-team" } }
  }
}

mock_provider "azurerm" {
  mock_data "azurerm_client_config" {
    defaults = { tenant_id = "00000000-0000-0000-0000-000000000002" }
  }
  mock_data "azurerm_subscription" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001", subscription_id = "00000000-0000-0000-0000-000000000001" }
  }
  mock_data "azurerm_resource_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/shared-rg" }
  }
  mock_data "azurerm_key_vault_secret" {
    defaults = { value = "from the vault" }
  }
  mock_resource "azurerm_resource_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg-callcenter" }
  }
  mock_resource "azurerm_log_analytics_workspace" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/log" }
  }
  mock_resource "azurerm_application_insights" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Insights/components/appi" }
  }
  mock_resource "azurerm_container_app_environment" {
    defaults = {
      id             = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.App/managedEnvironments/cae"
      default_domain = "kind-sky-1234.eastus2.azurecontainerapps.io"
    }
  }
  mock_resource "azurerm_container_app" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.App/containerApps/ca" }
  }
  mock_resource "azurerm_user_assigned_identity" {
    defaults = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id"
      client_id    = "88888888-8888-8888-8888-888888888888"
      principal_id = "99999999-9999-9999-9999-999999999999"
    }
  }
  mock_resource "azurerm_container_registry" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.ContainerRegistry/registries/cr", login_server = "cr.azurecr.io" }
  }
  mock_resource "azurerm_storage_account" {
    defaults = {
      id                     = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/st"
      primary_table_endpoint = "https://st.table.core.windows.net/"
    }
  }
  mock_resource "azurerm_virtual_network" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Network/virtualNetworks/vnet" }
  }
  mock_resource "azurerm_subnet" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Network/virtualNetworks/vnet/subnets/snet" }
  }
  mock_resource "azurerm_private_dns_zone" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Network/privateDnsZones/zone" }
  }
  mock_resource "azurerm_monitor_action_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/rg/providers/Microsoft.Insights/actionGroups/ag" }
  }
}

run "a_new_environment" {
  command = apply
  variables {
    environment_name = "callcenter"
    location         = "eastus2"
    principal_id     = "11111111-1111-1111-1111-111111111111"
  }

  assert {
    condition     = azurerm_container_app.api.name == "ca-callcenter-api" && length(azurerm_resource_group.rg) == 1
    error_message = "A new environment gets its own resource group and readable names."
  }
  assert {
    condition     = local.settings.AUTH_MODE == "container-apps" && local.settings.MCP_CALLER_OBJECT_IDS == "77777777-7777-7777-7777-777777777777"
    error_message = "People sign in, and only the Foundry project's identity may call the tools."
  }
  assert {
    condition     = local.settings.MCP_AUDIENCE == "55555555-5555-5555-5555-555555555555,api://55555555-5555-5555-5555-555555555555"
    error_message = "Tokens must be meant for our own app registration."
  }
  assert {
    condition     = contains(split(",", local.settings.MCP_AUDIENCE), azapi_resource.tools_connection.body.properties.audience)
    error_message = "Foundry asks for the kind of token that the API accepts."
  }
  assert {
    condition     = azapi_resource.sign_in.body.properties.identityProviders.azureActiveDirectory.validation.defaultAuthorizationPolicy.allowedApplications == tolist(["55555555-5555-5555-5555-555555555555", local.azure_cli])
    error_message = "People sign in through our own registration, and test calls through azd."
  }
  assert {
    condition     = { for role in azuread_application.api[0].app_role : role.value => role.id } == local.app_role_ids && toset(keys(azuread_app_role_assignment.deployer)) == toset(["Supervisor", "Admin", "Tester"])
    error_message = "Whoever deploys can open every page."
  }
  assert {
    condition     = one(azuread_app_role_assignment.voice_agent).principal_object_id == local.settings.MCP_CALLER_OBJECT_IDS && [for role in azuread_application.api[0].app_role : role.id if !contains(role.allowed_member_types, "User")] == [one(azuread_app_role_assignment.voice_agent).app_role_id]
    error_message = "The Foundry project has a role on the registration, and it's one that people can't get."
  }
  assert {
    condition     = azurerm_container_app.api.template[0].min_replicas == 1 && azurerm_container_app.api.template[0].max_replicas == 1
    error_message = "Live calls share the memory of one replica."
  }
  assert {
    condition     = local.settings.APPLICATIONINSIGHTS_RESOURCE_ID == azurerm_application_insights.appi.id && endswith(azurerm_role_assignment.api["traces"].role_definition_id, local.role.log_reader)
    error_message = "The admin page can read the traces."
  }
  assert {
    condition     = length(azapi_resource.judge) == 0 && length(azurerm_role_assignment.judge) == 0 && output.SCORING_MODEL_DEPLOYMENT == ""
    error_message = "Nobody pays for scores that they didn't ask for."
  }
  assert {
    condition     = alltrue([for alert in azurerm_monitor_scheduled_query_rules_alert_v2.alerts : alert.auto_mitigation_enabled])
    error_message = "An alert sends one email when it starts and one when it's over."
  }
  assert {
    condition     = length(azurerm_virtual_network.vnet) == 0 && azurerm_storage_account.st.public_network_access == "Enabled" && azurerm_container_app_environment.env.infrastructure_subnet_id == null
    error_message = "Nobody gets a network that they didn't ask for."
  }
  assert {
    condition     = nonsensitive([for secret in azurerm_container_app.api.secret : secret.name]) == ["override-use-mi-fic-assertion-client-id"] && length(setintersection(azurerm_container_app.api.template[0].container[0].env[*].name, ["SIP_PASSWORD", "TWILIO_API_KEY_SECRET"])) == 0
    error_message = "Without phones there are no secrets, and Azure refuses an empty one."
  }
}

run "a_shared_resource_group_and_difficult_values" {
  command   = apply
  state_key = "shared"
  variables {
    environment_name          = "_My.Company--Call_Center-(Production)-W."
    location                  = "westus3"
    existing_resource_group   = "shared-rg"
    existing_entra_client_id  = "22222222-2222-2222-2222-222222222222"
    pipeline_client_id        = "33333333-3333-3333-3333-333333333333"
    resource_tags             = "Owner=me, CostCenter=12=3"
    demo_mode                 = false
    retention_days            = 10
    transcript_retention_days = 90
  }

  assert {
    condition     = can(regex("^ca(-[a-z0-9]+)+$", azurerm_container_app.api.name)) && length(azurerm_container_app.api.name) <= 32
    error_message = "Container Apps doesn't accept this name: ${azurerm_container_app.api.name}"
  }
  assert {
    condition     = can(regex("^[a-z0-9]{3,24}$", azurerm_storage_account.st.name)) && endswith(azurerm_storage_account.st.name, local.token)
    error_message = "Storage doesn't accept this name, or it isn't unique: ${azurerm_storage_account.st.name}"
  }
  assert {
    condition     = length(azurerm_resource_group.rg) == 0 && length(azapi_resource_action.purge) == 0 && length(azuread_application.api) == 0
    error_message = "A shared resource group and your own app registration aren't ours to create or delete."
  }
  assert {
    condition     = azapi_resource.sign_in.body.properties.identityProviders.azureActiveDirectory.validation.defaultAuthorizationPolicy.allowedApplications == tolist([var.existing_entra_client_id, local.azure_cli, var.pipeline_client_id])
    error_message = "Azure refuses the pipeline's test calls if the pipeline isn't on this list."
  }
  assert {
    condition     = azurerm_container_app.api.tags.CostCenter == "12=3" && azurerm_container_app.api.tags["azd-service-name"] == "api"
    error_message = "Extra tags are added, whatever their values contain."
  }
  assert {
    condition     = local.settings.TRANSCRIPT_RETENTION_DAYS == "10" && local.settings.DEMO_MODE == "false"
    error_message = "A transcript never outlives its call."
  }
}

run "calls_get_scores" {
  command   = apply
  state_key = "scores"
  variables {
    environment_name       = "callcenter"
    location               = "eastus2"
    score_calls            = true
    scoring_model_sku      = "DataZoneStandard"
    scoring_model_capacity = 80
  }

  assert {
    condition     = output.SCORING_MODEL_DEPLOYMENT == var.scoring_model && azapi_resource.judge[0].body.sku == { name = "DataZoneStandard", capacity = 80 }
    error_message = "scripts/hooks/score_calls.py needs a model, with the quota and in the zone that were asked for."
  }
  assert {
    condition = { for name, grant in azurerm_role_assignment.judge : name => [grant.scope, grant.principal_id, basename(grant.role_definition_id)] } == {
      use_model   = [azapi_resource.account.id, "77777777-7777-7777-7777-777777777777", local.role.foundry_user]
      read_traces = [azurerm_application_insights.appi.id, "77777777-7777-7777-7777-777777777777", local.role.reader]
    }
    error_message = "Foundry scores calls as the project, which needs the model and the traces, and nothing else."
  }
  assert {
    condition     = local.settings.SCORE_CALLS == "true"
    error_message = "The caller's page has to say that a model reads the calls."
  }
}

run "a_network_of_its_own" {
  command   = apply
  state_key = "network"
  variables {
    environment_name          = "callcenter"
    location                  = "eastus2"
    enable_private_networking = true
  }

  assert {
    condition     = azurerm_storage_account.st.public_network_access == "Disabled" && azurerm_storage_account.st.network_rules[0].default_action == "Deny" && azurerm_storage_account.st.network_rules[0].bypass == toset(["None"])
    error_message = "Nothing outside the network reaches the storage account, not even another Azure service."
  }
  assert {
    condition     = azurerm_private_endpoint.table[0].private_service_connection[0].private_connection_resource_id == azurerm_storage_account.st.id && azurerm_private_endpoint.table[0].private_dns_zone_group[0].private_dns_zone_ids == tolist([azurerm_private_dns_zone.table[0].id])
    error_message = "The API needs a way to its tables, and has to find it under the usual address."
  }
  assert {
    condition     = azurerm_container_app_environment.env.infrastructure_subnet_id == azurerm_subnet.api[0].id && azurerm_container_app.api.ingress[0].external_enabled
    error_message = "The API runs in the network, and callers and Foundry still reach it."
  }
  assert {
    condition     = azurerm_subnet.api[0].address_prefixes == tolist(["10.50.0.0/26"]) && azurerm_subnet.private_endpoints[0].address_prefixes == tolist(["10.50.0.64/27"])
    error_message = "The subnets mustn't overlap."
  }
}

run "phones_for_associates" {
  command   = apply
  state_key = "phones"
  variables {
    environment_name      = "callcenter"
    location              = "eastus2"
    sip_account           = "callcenter@sip.example.com"
    sip_password          = "akvs://00000000-0000-0000-0000-000000000003/kv-team/sip-password"
    sip_ring_seconds      = 15
    twilio_account_sid    = "AC00000000000000000000000000000000"
    twilio_api_key_sid    = "SK00000000000000000000000000000000"
    twilio_api_key_secret = "as it is"
  }

  assert {
    condition     = data.azapi_resource_list.vaults["SIP_PASSWORD"].parent_id == "/subscriptions/00000000-0000-0000-0000-000000000003" && data.azurerm_key_vault_secret.given["SIP_PASSWORD"].name == "sip-password" && endswith(data.azurerm_key_vault_secret.given["SIP_PASSWORD"].key_vault_id, "/vaults/kv-team")
    error_message = "azd leaves a reference, and the vault can be in another subscription."
  }
  assert {
    condition     = { for name, value in nonsensitive({ for secret in azurerm_container_app.api.secret : secret.name => secret.value }) : name => value if !startswith(name, "override-") } == { sip-password = "from the vault", twilio-api-key-secret = "as it is" }
    error_message = "The API gets each secret, not the reference to it. A pipeline has them as they are."
  }
  assert {
    condition     = { for env in azurerm_container_app.api.template[0].container[0].env : env.name => env.secret_name if env.secret_name != null && env.secret_name != "" } == { SIP_PASSWORD = "sip-password", TWILIO_API_KEY_SECRET = "twilio-api-key-secret" } && local.settings.SIP_RING_SECONDS == "15"
    error_message = "The API reads them from the secrets."
  }
}

run "a_password_as_it_is" {
  command = plan
  variables {
    environment_name = "callcenter"
    location         = "eastus2"
    sip_account      = "callcenter@sip.example.com"
    sip_password     = "from a pipeline"
  }

  assert {
    condition     = nonsensitive(local.secrets["SIP_PASSWORD"]) == "from a pipeline" && length(data.azurerm_key_vault_secret.given) == 0
    error_message = "A pipeline gets the password from its own secrets, so there's no vault to ask."
  }
}

run "a_region_without_voice_agents" {
  command = plan
  variables {
    environment_name = "callcenter"
    location         = "polandcentral"
  }
  expect_failures = [var.location]
}
