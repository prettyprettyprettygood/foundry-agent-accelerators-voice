// Foundry Voice Call Center Accelerator - Bicep entry point (azd: infra.provider = bicep, infra.path = infra/bicep).
// Terraform equivalent: infra/terraform. Every option below is documented in docs/options.md.
targetScope = 'subscription'

@minLength(1)
@maxLength(40)
@description('azd environment name; used in every resource name.')
param environmentName string

@allowed([
  'australiaeast'
  'canadacentral'
  'canadaeast'
  'centralus'
  'eastus'
  'eastus2'
  'francecentral'
  'japaneast'
  'northcentralus'
  'southcentralus'
  'southeastasia'
  'southindia'
  'swedencentral'
  'uksouth'
  'westcentralus'
  'westus'
  'westus3'
])
@metadata({ azd: { type: 'location', default: 'eastus2' } })
@description('Region for all resources. These offer Foundry voice agents together with the model used here.')
param location string

@description('Existing resource group in this subscription to deploy into without managing the group. Empty creates rg-<environmentName>.')
param existingResourceGroup string = ''

@description('Object id of the deployer (azd sets AZURE_PRINCIPAL_ID). Creates the voice agent and becomes the first supervisor.')
param principalId string = ''

@allowed([ '', 'User', 'ServicePrincipal' ])
@description('What the deployer is. Empty = Azure looks it up.')
param principalType string = ''

@description('Extra tags merged onto every resource as key=value pairs, e.g. Owner=me,CostCenter=123 (azd env RESOURCE_TAGS).')
param resourceTags string = ''

@allowed([ 'Standard_LRS', 'Standard_ZRS' ])
@description('Redundancy of the storage account that keeps calls and tickets.')
param storageSku string = 'Standard_LRS'

@description('Put the API in a virtual network, and close Table Storage to everything outside it. Only for a new environment (docs/security.md).')
param enablePrivateNetworking bool = false

@description('Email for operational alerts. Empty = alerts without notifications.')
param alertEmail string = ''

@description('Whether the container app exists already; azd sets SERVICE_API_RESOURCE_EXISTS before it provisions.')
param apiExists bool = false

@description('Client id of an app registration you manage yourself (docs/security.md says what it needs). Empty creates one.')
param existingEntraClientId string = ''

@description('Service management reference for the app registration, for tenants that require one.')
param serviceManagementReference string = ''

@description('Client id of the pipeline that deploys, if one does, so that its test calls get past sign-in. The workflow sets AZURE_CLIENT_ID.')
param pipelineClientId string = ''

@description('Name of the voice agent in Foundry, if one scenario runs here. Empty = the name in the scenario.')
param voiceAgentName string = ''

@allowed([ 'authenticated', 'public', 'off' ])
@description('Who may call from the web page: people who sign in, anyone, or nobody (phone line only).')
param callerAccess string = 'authenticated'

@description('Load the sample accounts and show callers and staff the demo aids. false for real data.')
param demoMode bool = true

@minValue(1)
@maxValue(365)
@description('Days to keep calls, tickets and the audit trail.')
param retentionDays int = 30

@minValue(0)
@maxValue(365)
@description('Days to keep the app\'s own transcripts. 0 = it keeps none. Never longer than retentionDays.')
param transcriptRetentionDays int = 0

@description('Let the assistant and associates see what a customer called about before, once the caller has proved who they are (docs/privacy.md).')
param rememberCallers bool = true

@minValue(1)
@maxValue(200)
@description('Most calls that go through the API at the same time, from the web page and by phone.')
param maxLiveCalls int = 20

@minValue(1)
@maxValue(55)
@description('Longest time a caller can talk to the assistant before the call goes to a person.')
param maxAiMinutes int = 20

@allowed([ '', 'acs', 'twilio' ])
@description('Phone line that Foundry answers itself: empty = none, acs = Teams Phone, twilio (docs/telephony.md).')
param telephonyProvider string = ''

@description('The line: +<number> for Twilio, 28:orgid:<object id> of the Teams resource account for Teams Phone. Callers see the number on their page, also if only the API answers it.')
param telephonyIdentifier string = ''

@description('Where the assistant transfers callers who need a person, on a line that Foundry answers itself: +<number>, or with Teams Phone the object id of a Teams user or resource account.')
param transferTo string = ''

@description('The call center\'s own account at a SIP service, name@domain, to ring associates\' phones. Empty = no phones (docs/associate-phones.md).')
param sipAccount string = ''

@secure()
@description('The password of that account. azd env set-secret SIP_PASSWORD keeps it in a key vault.')
param sipPassword string = ''

@description('Domains where associates\' phones may be, with commas between them. Empty = only the domain of the account.')
param sipDomains string = ''

@allowed([0, 4, 5, 6])
@description('How many digits the extensions of desk phones have, if a phone\'s name can be a number. 0 = it can\'t.')
param sipExtensionDigits int = 0

@description('A phone that rings for every caller who needs a person, name@domain, such as the queue of a contact center. Empty = none.')
param sipRingAddress string = ''

@minValue(5)
@maxValue(60)
@description('Seconds that a phone rings before the call center gives up.')
param sipRingSeconds int = 20

@description('Close a ticket once somebody answered it at that address and one of the two hung up. Only for a contact center that keeps its own record of every caller.')
param sipRingClosesTickets bool = false

@description('The Twilio account that calls associates on their phone numbers (AC and 32 characters). Empty = nobody is called (docs/forwarding.md).')
param twilioAccountSid string = ''

@description('An API key of that account (SK and 32 characters), restricted to creating and updating calls.')
param twilioApiKeySid string = ''

@secure()
@description('The secret of that key. azd env set-secret TWILIO_API_KEY_SECRET keeps it in a key vault.')
param twilioApiKeySecret string = ''

@description('The Twilio number that associates see when their phone rings: +<number>. Empty = the one in telephonyIdentifier.')
param twilioNumber string = ''

@description('Let a model in Foundry score calls every hour: how callers felt, and whether they got what they called for (docs/evaluation.md).')
param scoreCalls bool = false

@description('The model that scores calls. The assistant never uses it.')
param scoringModel string = 'gpt-5.4-mini'

@description('Version of the model that scores calls.')
param scoringModelVersion string = '2026-03-17'

@allowed([ 'GlobalStandard', 'DataZoneStandard', 'Standard' ])
@description('Where that model may run: in any Azure region, in the data zone of this one, or only here.')
param scoringModelSku string = 'GlobalStandard'

@minValue(1)
@description('Quota for that model, in thousands of tokens per minute.')
param scoringModelCapacity int = 50

var token = take(uniqueString(subscription().id, environmentName, location), 6)
var words = filter(split(toLower(environmentName), [ '-', '_', '.', '(', ')' ]), word => !empty(word))
var name = join(words, '-') // only what every resource type accepts
var rgName = empty(existingResourceGroup) ? 'rg-${environmentName}' : existingResourceGroup
var deploymentPrefix = empty(existingResourceGroup) ? '' : '${name}-'
var allTags = union({ 'azd-env-name': environmentName, solution: 'foundry-voice-call-center-accelerator' }, extraTags)
var tagPairs = filter(map(split(resourceTags, ','), kv => trim(kv)), kv => contains(kv, '='))
var extraTags = toObject(tagPairs, kv => trim(split(kv, '=')[0]), kv => trim(substring(kv, indexOf(kv, '=') + 1)))

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = if (empty(existingResourceGroup)) {
  name: rgName
  location: location
  tags: allTags
}

module monitoring 'modules/monitoring.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}monitoring'
  params: { name: name, token: token, location: location, tags: allTags }
  dependsOn: [ rg ]
}

module network 'modules/network.bicep' = if (enablePrivateNetworking) {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}network'
  params: { name: name, location: location, tags: allTags }
  dependsOn: [ rg ]
}

module storage 'modules/storage.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}storage'
  params: {
    name: name
    token: token
    location: location
    tags: allTags
    storageSku: storageSku
    endpointSubnetId: enablePrivateNetworking ? network!.outputs.endpointSubnetId : ''
    tableZoneId: enablePrivateNetworking ? network!.outputs.tableZoneId : ''
  }
  dependsOn: [ rg ]
}

module foundry 'modules/foundry.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}foundry'
  params: {
    name: name
    token: token
    location: location
    tags: allTags
    appInsightsName: monitoring.outputs.appInsightsName
    appInsightsConnectionString: monitoring.outputs.appInsightsConnectionString
    principalId: principalId
    principalType: principalType
    scoreCalls: scoreCalls
    scoringModel: scoringModel
    scoringModelVersion: scoringModelVersion
    scoringModelSku: scoringModelSku
    scoringModelCapacity: scoringModelCapacity
  }
}

module api 'modules/app.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}api'
  params: {
    name: name
    token: token
    location: location
    tags: allTags
    appExists: apiExists
    logAnalyticsId: monitoring.outputs.logAnalyticsId
    appInsightsName: monitoring.outputs.appInsightsName
    appInsightsConnectionString: monitoring.outputs.appInsightsConnectionString
    storageName: storage.outputs.storageName
    tableEndpoint: storage.outputs.tableEndpoint
    subnetId: enablePrivateNetworking ? network!.outputs.apiSubnetId : ''
    accountName: foundry.outputs.accountName
    projectName: foundry.outputs.projectName
    projectEndpoint: foundry.outputs.projectEndpoint
    projectPrincipalId: foundry.outputs.projectPrincipalId
    principalId: principalId
    existingEntraClientId: existingEntraClientId
    serviceManagementReference: serviceManagementReference
    pipelineClientId: pipelineClientId
    voiceAgentName: voiceAgentName
    callerAccess: callerAccess
    demoMode: demoMode
    retentionDays: retentionDays
    transcriptRetentionDays: min(transcriptRetentionDays, retentionDays)
    rememberCallers: rememberCallers
    scoreCalls: scoreCalls
    maxLiveCalls: maxLiveCalls
    maxAiMinutes: maxAiMinutes
    telephonyProvider: telephonyProvider
    telephonyIdentifier: telephonyIdentifier
    transferTo: transferTo
    sipAccount: sipAccount
    sipPassword: sipPassword
    sipDomains: sipDomains
    sipExtensionDigits: sipExtensionDigits
    sipRingAddress: sipRingAddress
    sipRingSeconds: sipRingSeconds
    sipRingClosesTickets: sipRingClosesTickets
    twilioAccountSid: twilioAccountSid
    twilioApiKeySid: twilioApiKeySid
    twilioApiKeySecret: twilioApiKeySecret
    twilioNumber: twilioNumber
  }
}

module connection 'modules/connection.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}connection'
  params: {
    accountName: foundry.outputs.accountName
    projectName: foundry.outputs.projectName
    apiUrl: api.outputs.url
    clientId: api.outputs.clientId
  }
}

module alerts 'modules/alerts.bicep' = {
  scope: resourceGroup(rgName)
  name: '${deploymentPrefix}alerts'
  params: {
    name: name
    location: location
    tags: allTags
    alertEmail: alertEmail
    appInsightsId: monitoring.outputs.appInsightsId
    logAnalyticsId: monitoring.outputs.logAnalyticsId
  }
}

// ---- outputs: become azd env values (consumed by azure.yaml, the hooks and the evals)
output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_RESOURCE_GROUP string = rgName
output AZURE_AI_ACCOUNT_NAME string = foundry.outputs.accountName
output AZURE_AI_ACCOUNT_ID string = foundry.outputs.accountId
output AZURE_AI_PROJECT_NAME string = foundry.outputs.projectName
output AZURE_AI_PROJECT_ENDPOINT string = foundry.outputs.projectEndpoint
output FOUNDRY_PROJECT_ENDPOINT string = foundry.outputs.projectEndpoint // read by the azd agents extension
output AZURE_AI_PROJECT_ID string = foundry.outputs.projectId
output AZURE_AI_PROJECT_PRINCIPAL_ID string = foundry.outputs.projectPrincipalId
output SCORING_MODEL_DEPLOYMENT string = foundry.outputs.scoringModelDeployment // empty unless calls get scores
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = api.outputs.registryLoginServer
output AZURE_CONTAINER_REGISTRY_NAME string = api.outputs.registryName
output AZURE_APPLICATION_INSIGHTS_RESOURCE_ID string = monitoring.outputs.appInsightsId
output AZURE_LOG_ANALYTICS_WORKSPACE_RESOURCE_ID string = monitoring.outputs.logAnalyticsId
output API_URL string = api.outputs.url
output API_CONTAINER_APP_NAME string = api.outputs.containerAppName
output API_IDENTITY_PRINCIPAL_ID string = api.outputs.identityPrincipalId
output ENTRA_CLIENT_ID string = api.outputs.clientId
output SIGN_IN_REDIRECT_URI string = api.outputs.redirectUri
output MCP_CONNECTION_NAME string = connection.outputs.name
output PRIVATE_NETWORKING bool = enablePrivateNetworking // read by scripts/hooks/voice_agent.py
