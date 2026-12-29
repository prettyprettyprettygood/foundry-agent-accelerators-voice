// With ENABLE_PRIVATE_NETWORKING: a network for the API, from which alone Table Storage can be reached. The pages and the
// tools stay public, because callers, associates and Foundry come from outside (docs/security.md#network).
param name string
param location string
param tags object
param addressPrefix string = '10.50.0.0/24'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${name}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [ addressPrefix ] }
    subnets: [
      {
        name: 'snet-api' // Container Apps wants it for itself, and its size can't be changed later
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 26, 0)
          delegations: [ { name: 'container-apps', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
      {
        name: 'snet-private-endpoints'
        properties: { addressPrefix: cidrSubnet(addressPrefix, 27, 2) }
      }
    ]
  }
}

// Within the network, the storage account's usual address leads to its private endpoint.
resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'privatelink.table.${environment().suffixes.storage}'
  location: 'global'
  tags: tags
}

resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: zone
  name: 'link-${vnet.name}'
  location: 'global'
  tags: tags
  properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
}

output apiSubnetId string = '${vnet.id}/subnets/snet-api'
output endpointSubnetId string = '${vnet.id}/subnets/snet-private-endpoints'
output tableZoneId string = zone.id
