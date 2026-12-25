# Operational alerts. Mirrors infra/bicep/modules/alerts.bicep; both read infra/shared/alerts.json. Each alert has a
# runbook in docs/operations.md.
resource "azurerm_monitor_action_group" "ops" {
  count               = var.alert_email == "" ? 0 : 1
  name                = "ag-${local.name}"
  resource_group_name = local.resource_group.name
  short_name          = "call-center"
  tags                = local.tags
  email_receiver {
    name                    = "operator"
    email_address           = var.alert_email
    use_common_alert_schema = true
  }
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "alerts" {
  for_each                = { for alert in jsondecode(file("${path.module}/../shared/alerts.json")) : alert.name => alert }
  name                    = "alert-${local.name}-${each.key}"
  resource_group_name     = local.resource_group.name
  location                = var.location
  scopes                  = [each.value.scope == "logs" ? azurerm_log_analytics_workspace.law.id : azurerm_application_insights.appi.id]
  description             = each.value.description
  severity                = each.value.severity
  evaluation_frequency    = each.value.every
  window_duration         = each.value.window
  skip_query_validation   = true # some tables appear only after the first data arrives
  auto_mitigation_enabled = true # one email when it starts and one when it's over
  tags                    = local.tags
  criteria {
    query                   = join("\n", each.value.query)
    time_aggregation_method = "Count"
    operator                = "GreaterThan"
    threshold               = 0
    failing_periods {
      number_of_evaluation_periods             = 1
      minimum_failing_periods_to_trigger_alert = 1
    }
  }
  dynamic "action" {
    for_each = var.alert_email == "" ? [] : [1] # an empty block reads back absent and drifts
    content {
      action_groups = [azurerm_monitor_action_group.ops[0].id]
    }
  }
}
