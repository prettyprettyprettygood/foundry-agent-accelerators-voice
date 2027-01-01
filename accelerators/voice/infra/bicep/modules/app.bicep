// The API on Azure Container Apps: the pages, live calls and the assistant's tools. Its user-assigned identity holds
// only the roles it needs. azd deploys the image to the container app tagged azd-service-name=api.
param name string
@minLength(6)
param token string
param location string
param tags object
param appExists bool
param logAnalyticsId string
param appInsightsName string
@secure()
param appInsightsConnectionString string
param storageName string
param tableEndpoint string
param subnetId string // empty without private networking
param accountName string
param projectName string
param projectEndpoint string
param projectPrincipalId string
param principalId string
param existingEntraClientId string
param serviceManagementReference string
param pipelineClientId string
param voiceAgentName string
param callerAccess string
param demoMode bool
param retentionDays int
param transcriptRetentionDays int
param rememberCallers bool
param scoreCalls bool
param maxLiveCalls int
param maxAiMinutes int
param telephonyProvider string
param telephonyIdentifier string
param transferTo string
param sipAccount string
@secure()
param sipPassword string
param sipDomains string
param sipExtensionDigits int
param sipRingAddress string
param sipRingSeconds int
param sipRingClosesTickets bool
param twilioAccountSid string
param twilioApiKeySid string
@secure()
param twilioApiKeySecret string
param twilioNumber string

var appName = length(name) <= 25 ? 'ca-${name}-api' : 'ca-${token}-api' // 32 characters at most
var signInPath = '/.auth/login/aad/callback'
var issuer = '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0'
var azureCli = '04b07795-8ddb-461a-bbee-02f9e1bf7b46' // azd signs in with the same client
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  tableContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  agentConsumer: 'eed3b665-ab3a-47b6-8f48-c9382fb1dad6'
  metricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  logReader: '73c42c96-874c-492b-b04d-ab87d138a893'
  speechUser: 'f2dc8367-1007-4938-bd23-fe263f013447'
}

resource storage 'Microsoft.Storage/storageAccounts@2024-01-01' existing = { name: storageName }
resource appi 'Microsoft.Insights/components@2020-02-02' existing = { name: appInsightsName }
resource account 'Microsoft.CognitiveServices/accounts@2026-09-01' existing = { name: accountName }
resource project 'Microsoft.CognitiveServices/accounts/projects@2026-09-01' existing = {
  parent: account
  name: projectName
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: 'id-${name}-api'
  location: location
  tags: tags
  properties: { isolationScope: 'Regional' }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: take('cr${replace(name, '-', '')}${token}', 50)
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identity.id, roles.acrPull)
  scope: acr
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}

resource tableRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, roles.tableContributor)
  scope: storage
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.tableContributor) }
}

// The API talks to the project's voice agents. This role can't read, change or create any.
resource agentRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(project.id, identity.id, roles.agentConsumer)
  scope: project
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.agentConsumer) }
}

resource metricsRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appi.id, identity.id, roles.metricsPublisher)
  scope: appi
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.metricsPublisher) }
}

// The admin page takes its numbers from the traces that Foundry keeps of every call.
resource traceRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appi.id, identity.id, roles.logReader)
  scope: appi
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.logReader) }
}

// Phone callers hear a few sentences that aren't the assistant's, such as the notice at the start. Azure Speech says them.
resource speechRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, identity.id, roles.speechUser)
  scope: account
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.speechUser) }
}

resource env 'Microsoft.App/managedEnvironments@2025-07-01' = {
  name: 'cae-${name}-${token}'
  location: location
  tags: tags
  properties: union({
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
    // Logs flow through Azure Monitor diagnostic settings (below), so no workspace shared key is handed to the platform.
    appLogsConfiguration: { destination: 'azure-monitor' }
  }, empty(subnetId) ? {} : { vnetConfiguration: { infrastructureSubnetId: subnetId, internal: false } })
}

resource envLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: env
  properties: {
    workspaceId: logAnalyticsId
    logAnalyticsDestinationType: 'Dedicated' // ContainerAppConsoleLogs / ContainerAppSystemLogs tables
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
  }
}

module registration 'registration.bicep' = if (empty(existingEntraClientId)) {
  name: '${deployment().name}-registration'
  params: {
    name: name
    token: token
    redirectUri: 'https://${appName}.${env.properties.defaultDomain}${signInPath}'
    identityPrincipalId: identity.properties.principalId
    projectPrincipalId: projectPrincipalId
    principalId: principalId
    serviceManagementReference: serviceManagementReference
    azureCli: azureCli
  }
}

var clientId = empty(existingEntraClientId) ? registration!.outputs.clientId : existingEntraClientId

module image 'image.bicep' = {
  name: '${deployment().name}-image'
  params: { appName: appName, appExists: appExists }
}

resource app 'Microsoft.App/containerApps@2025-07-01' = {
  name: appName
  location: location
  tags: union(tags, { 'azd-service-name': 'api' })
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: true, targetPort: 8080, transport: 'auto', allowInsecure: false }
      registries: [ { server: acr.properties.loginServer, identity: identity.id } ]
      secrets: concat([
        // Not a secret: the name tells the platform to sign in with this identity instead of a client secret.
        { name: 'override-use-mi-fic-assertion-client-id', value: identity.properties.clientId }
      ], empty(sipPassword) ? [] : [ { name: 'sip-password', value: sipPassword } ], // the platform refuses an empty one
      empty(twilioApiKeySecret) ? [] : [ { name: 'twilio-api-key-secret', value: twilioApiKeySecret } ])
    }
    template: {
      containers: [
        {
          name: 'api'
          image: image.outputs.name
          resources: { cpu: json('1.0'), memory: '2Gi' } // sized for 20 live calls, see scripts/perf/README.md
          env: concat([
            { name: 'AUTH_MODE', value: 'container-apps' }
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
            { name: 'AZURE_TENANT_ID', value: tenant().tenantId }
            { name: 'MCP_AUDIENCE', value: '${clientId},api://${clientId}' }
            { name: 'MCP_CALLER_OBJECT_IDS', value: projectPrincipalId }
            { name: 'FOUNDRY_PROJECT_ENDPOINT', value: projectEndpoint }
            { name: 'VOICE_AGENT_NAME', value: voiceAgentName }
            { name: 'STORAGE_TABLE_ENDPOINT', value: tableEndpoint }
            { name: 'CALLER_ACCESS', value: callerAccess }
            { name: 'DEMO_MODE', value: string(demoMode) }
            { name: 'RETENTION_DAYS', value: string(retentionDays) }
            { name: 'TRANSCRIPT_RETENTION_DAYS', value: string(transcriptRetentionDays) }
            { name: 'REMEMBER_CALLERS', value: string(rememberCallers) }
            { name: 'SCORE_CALLS', value: string(scoreCalls) }
            { name: 'MAX_LIVE_CALLS', value: string(maxLiveCalls) }
            { name: 'MAX_AI_MINUTES', value: string(maxAiMinutes) }
            { name: 'TELEPHONY_PROVIDER', value: telephonyProvider }
            { name: 'TELEPHONY_IDENTIFIER', value: telephonyIdentifier }
            { name: 'TRANSFER_TO', value: transferTo }
            { name: 'SIP_ACCOUNT', value: sipAccount }
            { name: 'SIP_DOMAINS', value: sipDomains }
            { name: 'SIP_EXTENSION_DIGITS', value: string(sipExtensionDigits) }
            { name: 'SIP_RING_ADDRESS', value: sipRingAddress }
            { name: 'SIP_RING_SECONDS', value: string(sipRingSeconds) }
            { name: 'SIP_RING_CLOSES_TICKETS', value: string(sipRingClosesTickets) }
            { name: 'TWILIO_ACCOUNT_SID', value: twilioAccountSid }
            { name: 'TWILIO_API_KEY_SID', value: twilioApiKeySid }
            { name: 'TWILIO_NUMBER', value: twilioNumber }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsightsConnectionString }
            { name: 'APPLICATIONINSIGHTS_RESOURCE_ID', value: appi.id }
            { name: 'AZURE_AI_PROJECT_ID', value: project.id }
            { name: 'OTEL_SERVICE_NAME', value: 'call-center-api' }
          ], empty(sipPassword) ? [] : [ { name: 'SIP_PASSWORD', secretRef: 'sip-password' } ],
          empty(twilioApiKeySecret) ? [] : [ { name: 'TWILIO_API_KEY_SECRET', secretRef: 'twilio-api-key-secret' } ])
          probes: [
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8080 }, periodSeconds: 30, failureThreshold: 5, initialDelaySeconds: 10 }
          ]
        }
      ]
      // One replica: live calls and the pages that follow them share the memory of one process
      // (docs/production-readiness.md explains what to change before adding more).
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
  dependsOn: [ acrPull ]
}

// The platform signs people in and tells the API who they are. The API decides what each of them may do, on every
// request. The excluded paths have their own check (/mcp, /phone) or say nothing worth protecting (/healthz, /readyz).
resource signIn 'Microsoft.App/containerApps/authConfigs@2025-07-01' = {
  parent: app
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: { unauthenticatedClientAction: 'AllowAnonymous', excludedPaths: [ '/mcp', '/mcp/*', '/phone/*', '/healthz', '/readyz' ] }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: { clientId: clientId, clientSecretSettingName: 'override-use-mi-fic-assertion-client-id', openIdIssuer: issuer }
        validation: {
          allowedAudiences: [ 'api://${clientId}' ]
          // Test calls bring a token that azd or the pipeline got. Azure refuses a pipeline's with an empty 403 if it
          // isn't on this list. What the token's owner may do is still up to the API.
          defaultAuthorizationPolicy: { allowedApplications: filter([ clientId, azureCli, pipelineClientId ], id => !empty(id)) }
        }
      }
    }
    // Roles are read at sign-in, so somebody who loses one keeps it until the sign-in runs out.
    login: { tokenStore: { enabled: false }, cookieExpiration: { convention: 'FixedTime', timeToExpiration: '08:00:00' } }
  }
}

output url string = 'https://${app.properties.configuration.ingress.fqdn}'
output containerAppName string = app.name
output clientId string = clientId
output redirectUri string = 'https://${app.properties.configuration.ingress.fqdn}${signInPath}'
output identityPrincipalId string = identity.properties.principalId
output registryLoginServer string = acr.properties.loginServer
output registryName string = acr.name
