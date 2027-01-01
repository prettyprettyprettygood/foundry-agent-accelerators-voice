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
  description = "Region for all resources. These offer Foundry voice agents together with the model used here."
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
    error_message = "This region has no Foundry voice agents, or not with the model used here. docs/deployment.md lists the others."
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

variable "enable_private_networking" {
  type        = bool
  default     = false
  description = "Put the API in a virtual network, and close Table Storage to everything outside it. Only for a new environment (docs/security.md)."
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Email for operational alerts. Empty = alerts without notifications."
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

variable "pipeline_client_id" {
  type        = string
  default     = ""
  description = "Client id of the pipeline that deploys, if one does, so that its test calls get past sign-in. The workflow sets AZURE_CLIENT_ID."
}

variable "voice_agent_name" {
  type        = string
  default     = ""
  description = "Name of the voice agent in Foundry, if one scenario runs here. Empty = the name in the scenario."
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
  description = "Days to keep the app's own transcripts. 0 = it keeps none. Never longer than retention_days."
  validation {
    condition     = var.transcript_retention_days >= 0 && var.transcript_retention_days <= 365
    error_message = "transcript_retention_days must be 0-365."
  }
}

variable "remember_callers" {
  type        = bool
  default     = true
  description = "Let the assistant and associates see what a customer called about before, once the caller has proved who they are (docs/privacy.md)."
}

variable "max_live_calls" {
  type        = number
  default     = 20
  description = "Most calls that go through the API at the same time, from the web page and by phone."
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
  description = "Phone line that Foundry answers itself: empty = none, acs = Teams Phone, twilio (docs/telephony.md)."
  validation {
    condition     = contains(["", "acs", "twilio"], var.telephony_provider)
    error_message = "telephony_provider must be empty, acs or twilio."
  }
}

variable "telephony_identifier" {
  type        = string
  default     = ""
  description = "The line: +<number> for Twilio, 28:orgid:<object id> of the Teams resource account for Teams Phone. Callers see the number on their page, also if only the API answers it."
}

variable "transfer_to" {
  type        = string
  default     = ""
  description = "Where the assistant transfers callers who need a person, on a line that Foundry answers itself: +<number>, or with Teams Phone the object id of a Teams user or resource account."
}

variable "sip_account" {
  type        = string
  default     = ""
  description = "The call center's own account at a SIP service, name@domain, to ring associates' phones. Empty = no phones (docs/associate-phones.md)."
}

variable "sip_password" {
  type        = string
  default     = ""
  sensitive   = true
  description = "The password of that account. azd env set-secret SIP_PASSWORD keeps it in a key vault."
}

variable "sip_domains" {
  type        = string
  default     = ""
  description = "Domains where associates' phones may be, with commas between them. Empty = only the domain of the account."
}

variable "sip_extension_digits" {
  type        = number
  default     = 0
  description = "How many digits the extensions of desk phones have, if a phone's name can be a number. 0 = it can't."
  validation {
    condition     = contains([0, 4, 5, 6], var.sip_extension_digits)
    error_message = "sip_extension_digits must be 0, 4, 5 or 6."
  }
}

variable "sip_ring_address" {
  type        = string
  default     = ""
  description = "A phone that rings for every caller who needs a person, name@domain, such as the queue of a contact center. Empty = none."
}

variable "sip_ring_seconds" {
  type        = number
  default     = 20
  description = "Seconds that a phone rings before the call center gives up."
  validation {
    condition     = var.sip_ring_seconds >= 5 && var.sip_ring_seconds <= 60
    error_message = "sip_ring_seconds must be 5-60."
  }
}

variable "sip_ring_closes_tickets" {
  type        = bool
  default     = false
  description = "Close a ticket once somebody answered it at that address and one of the two hung up. Only for a contact center that keeps its own record of every caller."
}

variable "twilio_account_sid" {
  type        = string
  default     = ""
  description = "The Twilio account that calls associates on their phone numbers (AC and 32 characters). Empty = nobody is called (docs/forwarding.md)."
}

variable "twilio_api_key_sid" {
  type        = string
  default     = ""
  description = "An API key of that account (SK and 32 characters), restricted to creating and updating calls."
}

variable "twilio_api_key_secret" {
  type        = string
  default     = ""
  sensitive   = true
  description = "The secret of that key. azd env set-secret TWILIO_API_KEY_SECRET keeps it in a key vault."
}

variable "twilio_number" {
  type        = string
  default     = ""
  description = "The Twilio number that associates see when their phone rings: +<number>. Empty = the one in telephony_identifier."
}

variable "score_calls" {
  type        = bool
  default     = false
  description = "Let a model in Foundry score calls every hour: how callers felt, and whether they got what they called for (docs/evaluation.md)."
}

variable "scoring_model" {
  type        = string
  default     = "gpt-5.4-mini"
  description = "The model that scores calls. The assistant never uses it."
}

variable "scoring_model_version" {
  type        = string
  default     = "2026-03-17"
  description = "Version of the model that scores calls."
}

variable "scoring_model_sku" {
  type        = string
  default     = "GlobalStandard"
  description = "Where that model may run: in any Azure region, in the data zone of this one, or only here."
  validation {
    condition     = contains(["GlobalStandard", "DataZoneStandard", "Standard"], var.scoring_model_sku)
    error_message = "scoring_model_sku must be GlobalStandard, DataZoneStandard or Standard."
  }
}

variable "scoring_model_capacity" {
  type        = number
  default     = 50
  description = "Quota for that model, in thousands of tokens per minute."
  validation {
    condition     = var.scoring_model_capacity >= 1
    error_message = "scoring_model_capacity must be at least 1."
  }
}
