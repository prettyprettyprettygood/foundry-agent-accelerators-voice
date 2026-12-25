param name string
@minLength(6)
param token string
param location string
param tags object
param storageSku string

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
  }
}

output storageName string = storage.name
output tableEndpoint string = storage.properties.primaryEndpoints.table
