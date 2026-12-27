param name string
param token string
param location string
param tags object

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${name}-${token}'
  location: location
  tags: tags
  // Entra-only: no workspace shared keys (Container Apps logs arrive through diagnostic settings, app.bicep).
  // A role on Application Insights is enough to read what's in there. Without this, it would take one on the workspace,
  // and the API and the Foundry project don't have that.
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    features: { disableLocalAuth: true, enableLogAccessUsingOnlyResourcePermissions: true }
  }
}

// Entra-only ingestion: the Foundry project and the API publish telemetry with Monitoring Metrics Publisher
// (foundry.bicep, app.bicep). With local auth disabled, the connection string is an address and not a credential.
resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${name}-${token}'
  location: location
  tags: tags
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: law.id, DisableLocalAuth: true }
}

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(appi.id, 'call-center-workbook')
  location: location
  tags: tags
  kind: 'shared'
  properties: {
    displayName: 'Call center operations (${name})'
    category: 'workbook'
    sourceId: appi.id
    // Shared with Terraform (infra/terraform/main.tf) so both IaC flavors deploy the same workbook.
    serializedData: string(loadJsonContent('../../shared/workbook.json'))
  }
}

output logAnalyticsId string = law.id
output appInsightsId string = appi.id
output appInsightsName string = appi.name
output appInsightsConnectionString string = appi.properties.ConnectionString
