# Who may sign in, and who may call the assistant's tools: one app registration without a secret. The container app's
# managed identity vouches for it instead. Mirrors infra/bicep/modules/registration.bicep. To bring your own
# registration, see docs/security.md.
locals {
  create_registration = var.existing_entra_client_id == ""
  client_id           = local.create_registration ? azuread_application.api[0].client_id : var.existing_entra_client_id
  issuer              = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
  redirect_uri        = "https://${local.app_name}.${azurerm_container_app_environment.env.default_domain}/.auth/login/aad/callback"
  azure_cli           = "04b07795-8ddb-461a-bbee-02f9e1bf7b46" # azd signs in with the same client
  app_role_ids        = { for role, _ in local.app_roles : role => uuidv5("url", "call-center-${local.name}-${local.token}/${role}") }
  scope_id            = uuidv5("url", "call-center-${local.name}-${local.token}/access_as_user")
  app_roles = {
    Associate  = "Takes calls from the queue and completes requests that need a person."
    Supervisor = "Sees every call, approves exceptions and decides what the assistant may do on its own."
    Admin      = "Looks after the customers and their records, and sees how the calls go."
    Tester     = "Tries out the pages as one of the test users. Only does something in demo mode."
    VoiceAgent = "Uses the assistant's tools during a call. For the Foundry project, not for people."
  }
}

data "azuread_client_config" "current" {}

data "azuread_service_principal" "graph" {
  count     = local.create_registration ? 1 : 0
  client_id = "00000003-0000-0000-c000-000000000000"
}

resource "azuread_application" "api" {
  count                        = local.create_registration ? 1 : 0
  display_name                 = "Call center (${local.name})"
  sign_in_audience             = "AzureADMyOrg"
  owners                       = [data.azuread_client_config.current.object_id]
  service_management_reference = var.service_management_reference == "" ? null : var.service_management_reference

  web {
    redirect_uris = [local.redirect_uri]
    implicit_grant {
      id_token_issuance_enabled = true
    }
  }

  # Only what signing in needs. An administrator can agree to it for everyone.
  required_resource_access {
    resource_app_id = data.azuread_service_principal.graph[0].client_id
    dynamic "resource_access" {
      for_each = ["openid", "profile", "email"]
      content {
        id   = data.azuread_service_principal.graph[0].oauth2_permission_scope_ids[resource_access.value]
        type = "Scope"
      }
    }
  }

  dynamic "app_role" {
    for_each = local.app_roles
    content {
      id                   = local.app_role_ids[app_role.key]
      value                = app_role.key
      display_name         = app_role.key
      description          = app_role.value
      allowed_member_types = app_role.key == "VoiceAgent" ? ["Application"] : ["User", "Application"]
      enabled              = true
    }
  }

  api {
    requested_access_token_version = 2
    oauth2_permission_scope {
      id                         = local.scope_id
      value                      = "access_as_user"
      type                       = "User"
      enabled                    = true
      admin_consent_display_name = "Use the call center"
      admin_consent_description  = "Lets an app use the call center as the person who signed in."
      user_consent_display_name  = "Use the call center"
      user_consent_description   = "Lets an app use the call center as you."
    }
  }

  lifecycle {
    ignore_changes = [
      identifier_uris, # set below, because the address contains the ID that this resource creates
      owners,          # whoever deployed first, not whoever deployed last
    ]
  }
}

resource "azuread_application_identifier_uri" "api" {
  count          = local.create_registration ? 1 : 0
  application_id = azuread_application.api[0].id
  identifier_uri = "api://${azuread_application.api[0].client_id}"
}

# Live evaluations sign in with azd (evals/run_evals.py).
resource "azuread_application_pre_authorized" "azd" {
  count                = local.create_registration ? 1 : 0
  application_id       = azuread_application.api[0].id
  authorized_client_id = local.azure_cli
  permission_ids       = [local.scope_id]
}

resource "azuread_application_federated_identity_credential" "container_app" {
  count          = local.create_registration ? 1 : 0
  application_id = azuread_application.api[0].id
  display_name   = "container-app"
  description    = "The container app proves who it is with its managed identity."
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = local.issuer
  subject        = azurerm_user_assigned_identity.api.principal_id
}

resource "azuread_service_principal" "api" {
  count     = local.create_registration ? 1 : 0
  client_id = azuread_application.api[0].client_id
  owners    = [data.azuread_client_config.current.object_id]
  feature_tags {
    enterprise = true # lists it under Enterprise applications, where people get roles
  }
  lifecycle {
    ignore_changes = [owners]
  }
}

# Entra can refuse a token for this registration to an identity without a role here, whatever the setting "Assignment
# required" says. Then the assistant would have no tools.
resource "azuread_app_role_assignment" "voice_agent" {
  count               = local.create_registration ? 1 : 0
  app_role_id         = local.app_role_ids["VoiceAgent"]
  principal_object_id = azapi_resource.project.identity[0].principal_id
  resource_object_id  = azuread_service_principal.api[0].object_id
}

# Whoever deploys can open every page.
resource "azuread_app_role_assignment" "deployer" {
  for_each            = toset(local.create_registration && var.principal_id != "" ? ["Supervisor", "Admin", "Tester"] : [])
  app_role_id         = local.app_role_ids[each.key]
  principal_object_id = var.principal_id
  resource_object_id  = azuread_service_principal.api[0].object_id
}
