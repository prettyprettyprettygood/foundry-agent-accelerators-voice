param name string
param location string
param tags object
param alertEmail string
param appInsightsId string
param logAnalyticsId string

// Shared with Terraform (infra/terraform/alerts.tf). Each one has a runbook in docs/operations.md.
var rules = loadJsonContent('../../shared/alerts.json')

resource group 'Microsoft.Insights/actionGroups@2023-01-01' = if (!empty(alertEmail)) {
  name: 'ag-${name}'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'call-center'
    enabled: true
    emailReceivers: [ { name: 'operator', emailAddress: alertEmail, useCommonAlertSchema: true } ]
  }
}

resource alerts 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = [for rule in rules: {
  name: 'alert-${name}-${rule.name}'
  location: location
  tags: tags
  properties: {
    description: rule.description
    severity: rule.severity
    enabled: true
    scopes: [ rule.scope == 'logs' ? logAnalyticsId : appInsightsId ]
    evaluationFrequency: rule.every
    windowSize: rule.window
    skipQueryValidation: true // some tables appear only after the first data arrives
    autoMitigate: true // one email when it starts and one when it's over
    criteria: {
      allOf: [
        {
          query: join(rule.query, '\n')
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: empty(alertEmail) ? [] : [ group.id ] }
  }
}]
