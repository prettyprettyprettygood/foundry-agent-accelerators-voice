# With enable_private_networking: a network for the API, from which alone Table Storage can be reached. The pages and the
# tools stay public, because callers, associates and Foundry come from outside (docs/security.md#network). Mirrors
# infra/bicep/modules/network.bicep.
locals {
  address_prefix = "10.50.0.0/24"
}

resource "azurerm_virtual_network" "vnet" {
  count               = var.enable_private_networking ? 1 : 0
  name                = "vnet-${local.name}"
  location            = var.location
  resource_group_name = local.resource_group.name
  address_space       = [local.address_prefix]
  tags                = local.tags
}

resource "azurerm_subnet" "api" { # Container Apps wants it for itself, and its size can't be changed later
  count                = var.enable_private_networking ? 1 : 0
  name                 = "snet-api"
  resource_group_name  = local.resource_group.name
  virtual_network_name = azurerm_virtual_network.vnet[0].name
  address_prefixes     = [cidrsubnet(local.address_prefix, 2, 0)]
  delegation {
    name = "container-apps"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "private_endpoints" {
  count                = var.enable_private_networking ? 1 : 0
  name                 = "snet-private-endpoints"
  resource_group_name  = local.resource_group.name
  virtual_network_name = azurerm_virtual_network.vnet[0].name
  address_prefixes     = [cidrsubnet(local.address_prefix, 3, 2)]
}

# Within the network, the storage account's usual address leads to its private endpoint.
resource "azurerm_private_dns_zone" "table" {
  count               = var.enable_private_networking ? 1 : 0
  name                = "privatelink.table.core.windows.net"
  resource_group_name = local.resource_group.name
  tags                = local.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "table" {
  count                = var.enable_private_networking ? 1 : 0
  name                 = "link-${azurerm_virtual_network.vnet[0].name}"
  private_dns_zone_id  = azurerm_private_dns_zone.table[0].id
  virtual_network_id   = azurerm_virtual_network.vnet[0].id
  registration_enabled = false
  tags                 = local.tags
}

resource "azurerm_private_endpoint" "table" {
  count               = var.enable_private_networking ? 1 : 0
  name                = "pe-${azurerm_storage_account.st.name}-table"
  location            = var.location
  resource_group_name = local.resource_group.name
  subnet_id           = azurerm_subnet.private_endpoints[0].id
  tags                = local.tags
  private_service_connection {
    name                           = "table"
    private_connection_resource_id = azurerm_storage_account.st.id
    subresource_names              = ["table"]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [azurerm_private_dns_zone.table[0].id]
  }
  depends_on = [azurerm_private_dns_zone_virtual_network_link.table]
}
