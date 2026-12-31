# Resource group, monitoring, Foundry and storage. Mirrors infra/bicep/main.bicep and its monitoring, foundry, storage
# and connection modules.
locals {
  token = substr(lower(sha1("${data.azurerm_subscription.current.id}|${var.environment_name}|${var.location}")), 0, 6)
  name  = join("-", regexall("[a-z0-9]+", lower(var.environment_name))) # only what every resource type accepts
  tags = merge(
    { "azd-env-name" = var.environment_name, solution = "foundry-voice-call-center-accelerator" },
    { for kv in split(",", var.resource_tags) : trimspace(split("=", kv)[0]) => trimspace(join("=", slice(split("=", kv), 1, length(split("=", kv))))) if strcontains(kv, "=") }
  )
  account_name     = "ai-${local.name}-${local.token}"
  project_name     = "proj-${local.name}"
  project_endpoint = "https://${local.account_name}.services.ai.azure.com/api/projects/${local.project_name}"
  resource_group = var.existing_resource_group == "" ? {
    id   = azurerm_resource_group.rg[0].id
    name = azurerm_resource_group.rg[0].name
    } : {
    id   = data.azurerm_resource_group.existing[0].id
    name = data.azurerm_resource_group.existing[0].name
  }
  role_def = "/subscriptions/${data.azurerm_subscription.current.subscription_id}/providers/Microsoft.Authorization/roleDefinitions"
  role = {
    acr_pull          = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
    table_contributor = "0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3"
    agent_consumer    = "eed3b665-ab3a-47b6-8f48-c9382fb1dad6"
    foundry_user      = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
    metrics_publisher = "3913510d-42f4-4e42-8a64-420c390055eb"
    log_reader        = "73c42c96-874c-492b-b04d-ab87d138a893"
    speech_user       = "f2dc8367-1007-4938-bd23-fe263f013447"
    reader            = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
  }
}

resource "azurerm_resource_group" "rg" {
  count    = var.existing_resource_group == "" ? 1 : 0
  name     = "rg-${var.environment_name}"
  location = var.location
  tags     = local.tags
}

data "azurerm_resource_group" "existing" {
  count = var.existing_resource_group == "" ? 0 : 1
  name  = var.existing_resource_group
}

# ---------------------------------------------------------------- monitoring
resource "azurerm_log_analytics_workspace" "law" {
  name                = "log-${local.name}-${local.token}"
  location            = var.location
  resource_group_name = local.resource_group.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  # Entra-only: no workspace shared keys (Container Apps logs arrive through a diagnostic setting, app.tf).
  local_authentication_enabled = false
  # A role on Application Insights is enough to read what's in there. Without this, it would take one on the workspace,
  # and the API and the Foundry project don't have that.
  allow_resource_only_permissions = true
  tags                            = local.tags
}

resource "azurerm_application_insights" "appi" {
  name                = "appi-${local.name}-${local.token}"
  location            = var.location
  resource_group_name = local.resource_group.name
  workspace_id        = azurerm_log_analytics_workspace.law.id
  application_type    = "web"
  # Entra-only ingestion; the Foundry project and the API publish with Monitoring Metrics Publisher.
  local_authentication_enabled = false
  tags                         = local.tags
}

# Same workbook as Bicep (infra/shared/workbook.json).
resource "azurerm_application_insights_workbook" "ops" {
  name                = uuidv5("url", azurerm_application_insights.appi.id)
  location            = var.location
  resource_group_name = local.resource_group.name
  display_name        = "Call center operations (${local.name})"
  source_id           = lower(azurerm_application_insights.appi.id)
  category            = "workbook"
  data_json           = file("${path.module}/../shared/workbook.json")
  tags                = local.tags
}

# ---------------------------------------------------------------- Foundry (azapi: newest resource shapes)
# The voice agent needs no model deployment. Foundry runs its model and bills it by use (src/agent/voice-agent.yaml).
resource "azapi_resource" "account" {
  type                      = "Microsoft.CognitiveServices/accounts@2026-09-01"
  name                      = local.account_name
  parent_id                 = local.resource_group.id
  location                  = var.location
  tags                      = local.tags
  schema_validation_enabled = false
  identity {
    type = "SystemAssigned"
  }
  body = {
    kind = "AIServices"
    sku  = { name = "S0" }
    properties = {
      customSubDomainName    = local.account_name
      allowProjectManagement = true
      disableLocalAuth       = true
      publicNetworkAccess    = "Enabled" # phone lines don't work with network-isolated projects
    }
  }
  depends_on = [azapi_resource_action.purge]
}

# A deleted account keeps its name for 48 hours, which would block the next deployment of the same environment. This runs
# after the account is deleted and removes it for good. It needs rights on the subscription, so only when this deployment
# also created the resource group. By hand: az cognitiveservices account purge.
resource "azapi_resource_action" "purge" {
  count       = var.existing_resource_group == "" ? 1 : 0
  type        = "Microsoft.CognitiveServices/locations/resourceGroups/deletedAccounts@2025-09-01"
  resource_id = "${data.azurerm_subscription.current.id}/providers/Microsoft.CognitiveServices/locations/${var.location}/resourceGroups/${local.resource_group.name}/deletedAccounts/${local.account_name}"
  method      = "DELETE"
  when        = "destroy"
}

resource "azapi_resource" "project" {
  type                      = "Microsoft.CognitiveServices/accounts/projects@2026-09-01"
  name                      = local.project_name
  parent_id                 = azapi_resource.account.id
  location                  = var.location
  tags                      = local.tags
  schema_validation_enabled = false
  identity {
    type = "SystemAssigned"
  }
  body = {
    properties = { displayName = "Call center (${local.name})", description = "The voice agent that answers calls" }
  }
}

# Foundry sends a trace of every call here (Foundry portal > the agent > Traces), signed in as the project.
# https://learn.microsoft.com/azure/foundry/observability/how-to/trace-ingestion-entra-authentication
resource "azapi_resource" "appinsights_connection" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2026-09-01"
  name                      = "appinsights"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  body = {
    properties = {
      category      = "AppInsights"
      target        = azurerm_application_insights.appi.id
      authType      = "ProjectManagedIdentity"
      isSharedToAll = false # the service stores false for identity-auth connections
      metadata = {
        ApiType                             = "Azure"
        ResourceId                          = azurerm_application_insights.appi.id
        ApplicationInsightsConnectionString = azurerm_application_insights.appi.connection_string
      }
    }
  }
}

# How the voice agent reaches the assistant's tools. Foundry signs in as the project's managed identity, and the API
# accepts tool requests from that identity only.
resource "azapi_resource" "tools_connection" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2026-09-01"
  name                      = "call-center"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  body = {
    properties = {
      category      = "RemoteTool"
      target        = "https://${azurerm_container_app.api.ingress[0].fqdn}/mcp"
      authType      = "ProjectManagedIdentity"
      audience      = local.client_id # not api://…, which a registration that you bring doesn't have to have
      isSharedToAll = false
    }
  }
}

resource "azurerm_role_assignment" "project_telemetry" {
  scope              = azurerm_application_insights.appi.id
  role_definition_id = "${local.role_def}/${local.role.metrics_publisher}"
  principal_id       = azapi_resource.project.identity[0].principal_id
  principal_type     = "ServicePrincipal"
}

# The deployer creates the voice agent and its phone line.
resource "azurerm_role_assignment" "deployer" {
  count              = var.principal_id == "" ? 0 : 1
  scope              = azapi_resource.account.id
  role_definition_id = "${local.role_def}/${local.role.foundry_user}"
  principal_id       = var.principal_id
  principal_type     = var.principal_type == "" ? null : var.principal_type
}

# Only with SCORE_CALLS: the model that scores calls, and the roles that let Foundry read their traces and use it.
# scripts/hooks/score_calls.py sets up the rest.
# https://learn.microsoft.com/azure/foundry/observability/how-to/evaluation-permissions
resource "azapi_resource" "judge" {
  count                     = var.score_calls ? 1 : 0
  type                      = "Microsoft.CognitiveServices/accounts/deployments@2026-09-01"
  name                      = var.scoring_model
  parent_id                 = azapi_resource.account.id
  schema_validation_enabled = false
  body = {
    sku        = { name = var.scoring_model_sku, capacity = var.scoring_model_capacity }
    properties = { model = { format = "OpenAI", name = var.scoring_model, version = var.scoring_model_version } }
  }
  depends_on = [azapi_resource.project]
}

resource "azurerm_role_assignment" "judge" {
  for_each = var.score_calls ? {
    use_model   = { scope = azapi_resource.account.id, role = local.role.foundry_user }
    read_traces = { scope = azurerm_application_insights.appi.id, role = local.role.reader }
  } : {}
  scope              = each.value.scope
  role_definition_id = "${local.role_def}/${each.value.role}"
  principal_id       = azapi_resource.project.identity[0].principal_id
  principal_type     = "ServicePrincipal"
}

# ---------------------------------------------------------------- calls, tickets, settings and the audit trail
# The API creates its table. Entra-only: shared keys disabled.
resource "azurerm_storage_account" "st" {
  name                            = "st${substr(replace(local.name, "-", ""), 0, 16)}${local.token}"
  location                        = var.location
  resource_group_name             = local.resource_group.name
  account_kind                    = "StorageV2"
  account_tier                    = "Standard"
  account_replication_type        = trimprefix(var.storage_sku, "Standard_")
  shared_access_key_enabled       = false
  allow_nested_items_to_be_public = false
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  default_to_oauth_authentication = true
  public_network_access           = var.enable_private_networking ? "Disabled" : "Enabled"
  tags                            = local.tags
  dynamic "network_rules" {
    for_each = var.enable_private_networking ? [1] : []
    content {
      default_action = "Deny"
      bypass         = ["None"]
    }
  }
}
