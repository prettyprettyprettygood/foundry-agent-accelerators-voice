# The API on Azure Container Apps: the pages, live calls and the assistant's tools. Mirrors infra/bicep/modules/app.bicep.
locals {
  app_name = length(local.name) <= 25 ? "ca-${local.name}-api" : "ca-${local.token}-api" # 32 characters at most
}

resource "azurerm_user_assigned_identity" "api" {
  name                = "id-${local.name}-api"
  location            = var.location
  resource_group_name = local.resource_group.name
  isolation_scope     = "Regional"
  tags                = local.tags
}

resource "azurerm_container_registry" "acr" {
  name                = substr("cr${replace(local.name, "-", "")}${local.token}", 0, 50)
  location            = var.location
  resource_group_name = local.resource_group.name
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}

locals {
  api_grants = {
    acr   = { scope = azurerm_container_registry.acr.id, role = local.role.acr_pull }
    table = { scope = azurerm_storage_account.st.id, role = local.role.table_contributor }
    # The API talks to the project's voice agents. This role can't read, change or create any.
    agent   = { scope = azapi_resource.project.id, role = local.role.agent_consumer }
    metrics = { scope = azurerm_application_insights.appi.id, role = local.role.metrics_publisher }
    # The admin page takes its numbers from the traces that Foundry keeps of every call.
    traces = { scope = azurerm_application_insights.appi.id, role = local.role.log_reader }
    # Phone callers hear a few sentences that aren't the assistant's, such as the notice at the start. Azure Speech says them.
    speech = { scope = azapi_resource.account.id, role = local.role.speech_user }
  }
}

resource "azurerm_role_assignment" "api" {
  for_each           = local.api_grants
  scope              = each.value.scope
  role_definition_id = "${local.role_def}/${each.value.role}"
  principal_id       = azurerm_user_assigned_identity.api.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_container_app_environment" "env" {
  name                = "cae-${local.name}-${local.token}"
  location            = var.location
  resource_group_name = local.resource_group.name
  # Logs flow through the diagnostic setting below, so no workspace shared key is handed to the platform.
  logs_destination         = "azure-monitor"
  infrastructure_subnet_id = var.enable_private_networking ? azurerm_subnet.api[0].id : null
  tags                     = local.tags
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
}

resource "azurerm_monitor_diagnostic_setting" "env_logs" {
  name                           = "to-log-analytics"
  target_resource_id             = azurerm_container_app_environment.env.id
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.law.id
  log_analytics_destination_type = "Dedicated" # ContainerAppConsoleLogs / ContainerAppSystemLogs tables
  enabled_log {
    category_group = "allLogs"
  }
  lifecycle {
    ignore_changes = [log_analytics_destination_type] # Azure doesn't echo it back for this resource type
  }
}

# azd env set-secret keeps a secret in a key vault and leaves akvs://<subscription>/<vault>/<secret> in its place. azd
# replaces that for Bicep, but not for Terraform. The secret is then in Terraform's state, as a sensitive value.
locals {
  given = {
    SIP_PASSWORD          = var.sip_password
    TWILIO_API_KEY_SECRET = var.twilio_api_key_secret
  }
  references = { for name in keys(local.given) : name => nonsensitive(try(regex("^akvs://([^/]+)/([^/]+)/([^/]+)$", local.given[name]), null)) }
  in_a_vault = { for name, place in local.references : name => place if place != null }
  secrets    = { for name in keys(local.given) : name => try(data.azurerm_key_vault_secret.given[name].value, local.given[name]) }
  # The platform refuses an empty one.
  secret_names = { for name in keys(local.given) : name => lower(replace(name, "_", "-")) if nonsensitive(local.secrets[name] != "") }
}

data "azapi_resource_list" "vaults" {
  for_each               = local.in_a_vault
  type                   = "Microsoft.KeyVault/vaults@2023-07-01"
  parent_id              = "/subscriptions/${each.value[0]}"
  response_export_values = { id = "value[?name=='${each.value[1]}'] | [0].id" }
}

data "azurerm_key_vault_secret" "given" {
  for_each     = local.in_a_vault
  name         = each.value[2]
  key_vault_id = data.azapi_resource_list.vaults[each.key].output.id
}

locals {
  settings = {
    AUTH_MODE                       = "container-apps"
    AZURE_CLIENT_ID                 = azurerm_user_assigned_identity.api.client_id
    AZURE_TENANT_ID                 = data.azurerm_client_config.current.tenant_id
    MCP_AUDIENCE                    = "${local.client_id},api://${local.client_id}"
    MCP_CALLER_OBJECT_IDS           = azapi_resource.project.identity[0].principal_id
    FOUNDRY_PROJECT_ENDPOINT        = local.project_endpoint
    VOICE_AGENT_NAME                = var.voice_agent_name
    STORAGE_TABLE_ENDPOINT          = azurerm_storage_account.st.primary_table_endpoint
    CALLER_ACCESS                   = var.caller_access
    DEMO_MODE                       = tostring(var.demo_mode)
    RETENTION_DAYS                  = tostring(var.retention_days)
    TRANSCRIPT_RETENTION_DAYS       = tostring(min(var.transcript_retention_days, var.retention_days))
    REMEMBER_CALLERS                = tostring(var.remember_callers)
    SCORE_CALLS                     = tostring(var.score_calls)
    MAX_LIVE_CALLS                  = tostring(var.max_live_calls)
    MAX_AI_MINUTES                  = tostring(var.max_ai_minutes)
    TELEPHONY_PROVIDER              = var.telephony_provider
    TELEPHONY_IDENTIFIER            = var.telephony_identifier
    TRANSFER_TO                     = var.transfer_to
    SIP_ACCOUNT                     = var.sip_account
    SIP_DOMAINS                     = var.sip_domains
    SIP_EXTENSION_DIGITS            = tostring(var.sip_extension_digits)
    SIP_RING_ADDRESS                = var.sip_ring_address
    SIP_RING_SECONDS                = tostring(var.sip_ring_seconds)
    SIP_RING_CLOSES_TICKETS         = tostring(var.sip_ring_closes_tickets)
    TWILIO_ACCOUNT_SID              = var.twilio_account_sid
    TWILIO_API_KEY_SID              = var.twilio_api_key_sid
    TWILIO_NUMBER                   = var.twilio_number
    APPLICATIONINSIGHTS_RESOURCE_ID = azurerm_application_insights.appi.id
    AZURE_AI_PROJECT_ID             = azapi_resource.project.id
    OTEL_SERVICE_NAME               = "call-center-api"
  }
}

resource "azurerm_container_app" "api" {
  name                         = local.app_name
  container_app_environment_id = azurerm_container_app_environment.env.id
  resource_group_name          = local.resource_group.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = merge(local.tags, { "azd-service-name" = "api" })

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.api.id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.api.id
  }

  # Not a secret: the name tells the platform to sign in with this identity instead of a client secret.
  secret {
    name  = "override-use-mi-fic-assertion-client-id"
    value = azurerm_user_assigned_identity.api.client_id
  }
  dynamic "secret" {
    for_each = local.secret_names
    content {
      name  = secret.value
      value = local.secrets[secret.key]
    }
  }

  ingress {
    external_enabled           = true
    target_port                = 8080
    transport                  = "auto"
    allow_insecure_connections = false
    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  template {
    # One replica: live calls and the pages that follow them share the memory of one process
    # (docs/production-readiness.md explains what to change before adding more).
    min_replicas = 1
    max_replicas = 1
    container {
      name = "api"
      # Until azd has deployed the API, a sample that answers on the same port and health address.
      image  = "mcr.microsoft.com/dotnet/samples:aspnetapp"
      cpu    = 1 # sized for 20 live calls, see scripts/perf/README.md
      memory = "2Gi"

      liveness_probe {
        transport               = "HTTP"
        path                    = "/healthz"
        port                    = 8080
        interval_seconds        = 30
        failure_count_threshold = 5
        initial_delay           = 10
      }

      dynamic "env" {
        for_each = { for name, value in local.settings : name => value if value != "" } # empty means the default
        content {
          name  = env.key
          value = env.value
        }
      }
      env { # on its own: the provider treats it as sensitive, which would hide every setting in a plan
        name  = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        value = azurerm_application_insights.appi.connection_string
      }
      dynamic "env" {
        for_each = local.secret_names
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
  }

  # azd deploys new versions, so changing a setting must leave the version alone.
  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }
  depends_on = [azurerm_role_assignment.api, azurerm_private_endpoint.table]
}

# The platform signs people in and tells the API who they are. The API decides what each of them may do, on every
# request. The excluded paths have their own check (/mcp, /phone) or say nothing worth protecting (/healthz, /readyz).
resource "azapi_resource" "sign_in" {
  type      = "Microsoft.App/containerApps/authConfigs@2025-07-01"
  name      = "current"
  parent_id = azurerm_container_app.api.id
  body = {
    properties = {
      platform         = { enabled = true }
      globalValidation = { unauthenticatedClientAction = "AllowAnonymous", excludedPaths = ["/mcp", "/mcp/*", "/phone/*", "/healthz", "/readyz"] }
      identityProviders = {
        azureActiveDirectory = {
          enabled = true
          registration = {
            clientId                = local.client_id
            clientSecretSettingName = "override-use-mi-fic-assertion-client-id"
            openIdIssuer            = local.issuer
          }
          validation = {
            allowedAudiences = ["api://${local.client_id}"]
            # Test calls bring a token that azd or the pipeline got. Azure refuses a pipeline's with an empty 403 if it
            # isn't on this list. What the token's owner may do is still up to the API.
            defaultAuthorizationPolicy = { allowedApplications = compact([local.client_id, local.azure_cli, var.pipeline_client_id]) }
          }
        }
      }
      # Roles are read at sign-in, so somebody who loses one keeps it until the sign-in runs out.
      login = {
        tokenStore       = { enabled = false }
        cookieExpiration = { convention = "FixedTime", timeToExpiration = "08:00:00" }
      }
    }
  }
}
