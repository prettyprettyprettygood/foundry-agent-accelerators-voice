# Every option is documented in docs/options.md. azd fills these from main.tfvars.json (${AZD_ENV_VALUE}).

variable "environment_name" {
  type        = string
  description = "azd environment name; used in every resource name."
  validation {
    condition     = length(var.environment_name) >= 1 && length(var.environment_name) <= 40
    error_message = "environment_name must be 1-40 characters."
  }
}

variable "location" {
  type        = string
  description = "Region for all resources. These are the regions that offer Foundry voice agents."
  validation {
    condition = contains([
      "australiaeast",
      "canadacentral",
      "canadaeast",
      "centralus",
      "eastus",
      "eastus2",
      "francecentral",
      "japaneast",
      "northcentralus",
      "southcentralus",
      "southeastasia",
      "southindia",
      "swedencentral",
      "uksouth",
      "westcentralus",
      "westus",
      "westus3",
    ], var.location)
    error_message = "Foundry voice agents aren't available in this region (docs/deployment.md lists the regions)."
  }
}

variable "existing_resource_group" {
  type        = string
  default     = ""
  description = "Existing resource group in this subscription to deploy into without managing the group. Empty creates rg-<environment_name>."
}

variable "principal_id" {
  type        = string
  default     = ""
  description = "Object id of the deployer (azd sets AZURE_PRINCIPAL_ID). Creates the voice agent and becomes the first supervisor."
}

variable "principal_type" {
  type        = string
  default     = ""
  description = "What the deployer is. Empty = Azure looks it up."
  validation {
    condition     = contains(["", "User", "ServicePrincipal"], var.principal_type)
    error_message = "principal_type must be empty, User or ServicePrincipal."
  }
}

variable "resource_tags" {
  type        = string
  default     = ""
  description = "Extra tags merged onto every resource as key=value pairs, e.g. Owner=me,CostCenter=123 (azd env RESOURCE_TAGS)."
}

variable "storage_sku" {
  type        = string
  default     = "Standard_LRS"
  description = "Redundancy of the storage account that keeps calls and tickets."
  validation {
    condition     = contains(["Standard_LRS", "Standard_ZRS"], var.storage_sku)
    error_message = "storage_sku must be Standard_LRS or Standard_ZRS."
  }
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Email for operational alerts. Empty = alerts without notifications."
}

variable "api_image_name" {
  type        = string
  default     = ""
  description = "API container image; azd sets SERVICE_API_IMAGE_NAME after the first deploy so re-provisioning keeps it."
}

variable "api_exists" {
  type        = bool
  default     = false
  description = "Whether the container app exists already; azd sets SERVICE_API_RESOURCE_EXISTS before it provisions."
}

variable "existing_entra_client_id" {
  type        = string
  default     = ""
  description = "Client id of an app registration you manage yourself (docs/security.md says what it needs). Empty creates one."
}

variable "service_management_reference" {
  type        = string
  default     = ""
  description = "Service management reference for the app registration, for tenants that require one."
}

variable "voice_agent_name" {
  type        = string
  default     = ""
  description = "Name of the voice agent in Foundry. Empty = the name in the active scenario."
}

variable "caller_access" {
  type        = string
  default     = "authenticated"
  description = "Who may call from the web page: people who sign in, anyone, or nobody (phone line only)."
  validation {
    condition     = contains(["authenticated", "public", "off"], var.caller_access)
    error_message = "caller_access must be authenticated, public or off."
  }
}

variable "demo_mode" {
  type        = bool
  default     = true
  description = "Load the sample accounts and show callers and staff the demo aids. false for real data."
}

variable "retention_days" {
  type        = number
  default     = 30
  description = "Days to keep calls, tickets and the audit trail."
  validation {
    condition     = var.retention_days >= 1 && var.retention_days <= 365
    error_message = "retention_days must be 1-365."
  }
}

variable "transcript_retention_days" {
  type        = number
  default     = 0
  description = "Days to keep transcripts. 0 = never store them. Never longer than retention_days."
  validation {
    condition     = var.transcript_retention_days >= 0 && var.transcript_retention_days <= 365
    error_message = "transcript_retention_days must be 0-365."
  }
}

variable "max_live_calls" {
  type        = number
  default     = 20
  description = "Most calls from the web page at the same time."
  validation {
    condition     = var.max_live_calls >= 1 && var.max_live_calls <= 200
    error_message = "max_live_calls must be 1-200."
  }
}

variable "max_ai_minutes" {
  type        = number
  default     = 20
  description = "Longest time a caller can talk to the assistant before the call goes to a person."
  validation {
    condition     = var.max_ai_minutes >= 1 && var.max_ai_minutes <= 55
    error_message = "max_ai_minutes must be 1-55."
  }
}

variable "telephony_provider" {
  type        = string
  default     = ""
  description = "Phone line: empty = none, acs = Teams Phone, twilio (docs/telephony.md)."
  validation {
    condition     = contains(["", "acs", "twilio"], var.telephony_provider)
    error_message = "telephony_provider must be empty, acs or twilio."
  }
}

variable "telephony_identifier" {
  type        = string
  default     = ""
  description = "The line: +<number> for Twilio, 28:orgid:<object id> of the Teams resource account for Teams Phone."
}

variable "transfer_to" {
  type        = string
  default     = ""
  description = "Teams Phone only: where the assistant transfers callers who need a person, +<number> or a Teams user id."
}
