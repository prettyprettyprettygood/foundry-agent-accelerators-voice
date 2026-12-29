param name string
@minLength(6)
param token string
param location string
param tags object
param storageSku string
param endpointSubnetId string // both empty without private networking
param tableZoneId string

var private = !empty(endpointSubnetId)

// Calls, tickets, settings and the audit trail, in a table that the API creates. Entra-only: shared keys disabled.
resource storage 'Microsoft.Storage/storageAccounts@2024-01-01' = {
  name: 'st${take(replace(name, '-', ''), 16)}${token}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: storageSku }
  properties: {
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: private ? 'Disabled' : 'Enabled'
    networkAcls: { defaultAction: private ? 'Deny' : 'Allow', bypass: private ? 'None' : 'AzureServices' }
  }
}

resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (private) {
  name: 'pe-${storage.name}-table'
  location: location
  tags: tags
  properties: {
    subnet: { id: endpointSubnetId }
    privateLinkServiceConnections: [ { name: 'table', properties: { privateLinkServiceId: storage.id, groupIds: [ 'table' ] } } ]
  }

  resource dns 'privateDnsZoneGroups' = {
    name: 'default'
    properties: { privateDnsZoneConfigs: [ { name: 'table', properties: { privateDnsZoneId: tableZoneId } } ] }
  }
}

output storageName string = storage.name
output tableEndpoint string = storage.properties.primaryEndpoints.table
