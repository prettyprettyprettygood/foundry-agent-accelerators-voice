param name string
param token string
param location string
param tags object
param appInsightsName string
@secure()
param appInsightsConnectionString string
param principalId string
param principalType string
param scoreCalls bool
param scoringModel string
param scoringModelVersion string
param scoringModelSku string
param scoringModelCapacity int

var accountName = 'ai-${name}-${token}'
var projectName = 'proj-${name}'
var foundryUser = '53ca6127-db72-4b80-b1b0-d745d6d5456d'
var reader = 'acdd72a7-3385-48ef-bd42-f606fba81ae7'
var monitoringMetricsPublisher = '3913510d-42f4-4e42-8a64-420c390055eb'

resource appi 'Microsoft.Insights/components@2020-02-02' existing = { name: appInsightsName }

// The voice agent needs no model deployment. Foundry runs its model and bills it by use (src/agent/voice-agent.yaml).
resource account 'Microsoft.CognitiveServices/accounts@2026-09-01' = {
  name: accountName
  location: location
  tags: tags
  kind: 'AIServices'
  sku: { name: 'S0' }
  identity: { type: 'SystemAssigned' }
  properties: {
    customSubDomainName: accountName
    allowProjectManagement: true
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled' // phone lines don't work with network-isolated projects
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2026-09-01' = {
  parent: account
  name: projectName
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: { displayName: 'Call center (${name})', description: 'The voice agent that answers calls' }
}

// Foundry sends a trace of every call here (Foundry portal > the agent > Traces), signed in as the project.
// https://learn.microsoft.com/azure/foundry/observability/how-to/trace-ingestion-entra-authentication
resource appiConn 'Microsoft.CognitiveServices/accounts/projects/connections@2026-09-01' = {
  parent: project
  name: 'appinsights'
  properties: {
    category: 'AppInsights'
    target: appi.id
    #disable-next-line BCP036 // newer than the published type definitions
    authType: 'ProjectManagedIdentity'
    isSharedToAll: false // the service stores false for identity-auth connections
    metadata: { ApiType: 'Azure', ResourceId: appi.id, ApplicationInsightsConnectionString: appInsightsConnectionString }
  }
}

resource projectTelemetry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appi.id, project.id, monitoringMetricsPublisher)
  scope: appi
  properties: {
    principalId: project.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', monitoringMetricsPublisher)
  }
}

// The deployer creates the voice agent and its phone line.
resource deployer 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(principalId)) {
  name: guid(account.id, principalId, foundryUser)
  scope: account
  properties: {
    principalId: principalId
    principalType: empty(principalType) ? null : principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUser)
  }
}

// Only with SCORE_CALLS: the model that scores calls, and the roles that let Foundry read their traces and use it.
// scripts/hooks/score_calls.py sets up the rest.
// https://learn.microsoft.com/azure/foundry/observability/how-to/evaluation-permissions
resource judge 'Microsoft.CognitiveServices/accounts/deployments@2026-09-01' = if (scoreCalls) {
  parent: account
  name: scoringModel
  sku: { name: scoringModelSku, capacity: scoringModelCapacity }
  properties: { model: { format: 'OpenAI', name: scoringModel, version: scoringModelVersion } }
  dependsOn: [ project ]
}

resource judgeUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scoreCalls) {
  name: guid(account.id, project.id, foundryUser)
  scope: account
  properties: {
    principalId: project.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUser)
  }
}

resource traceReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scoreCalls) {
  name: guid(appi.id, project.id, reader)
  scope: appi
  properties: {
    principalId: project.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', reader)
  }
}

output accountName string = account.name
output accountId string = account.id
output projectName string = project.name
output projectId string = project.id
output projectEndpoint string = 'https://${accountName}.services.ai.azure.com/api/projects/${projectName}'
output projectPrincipalId string = project.identity.principalId
output scoringModelDeployment string = scoreCalls ? judge.name : ''
