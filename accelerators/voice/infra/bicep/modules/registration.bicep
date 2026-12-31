// Who may sign in, and who may call the assistant's tools: one app registration without a secret. The container app's
// managed identity vouches for it instead. To bring your own registration, see docs/security.md.
extension microsoftGraphV1

param name string
param token string
param redirectUri string
param identityPrincipalId string
param projectPrincipalId string
param principalId string
param serviceManagementReference string
param azureCli string

var uniqueName = 'call-center-${name}-${token}'
var displayName = 'Call center (${name})'
var reference = empty(serviceManagementReference) ? null : serviceManagementReference
var roles = {
  Associate: 'Takes calls from the queue and completes requests that need a person.'
  Supervisor: 'Sees every call, approves exceptions and decides what the assistant may do on its own.'
  Admin: 'Looks after the customers and their records, and sees how the calls go.'
  Tester: 'Tries out the pages as one of the test users. Only does something in demo mode.'
  VoiceAgent: 'Uses the assistant\'s tools during a call. For the Foundry project, not for people.'
}
var scopeId = guid(uniqueName, 'access_as_user')

resource graph 'Microsoft.Graph/servicePrincipals@v1.0' existing = { appId: '00000003-0000-0000-c000-000000000000' }

resource app 'Microsoft.Graph/applications@v1.0' = {
  uniqueName: uniqueName
  displayName: displayName
  signInAudience: 'AzureADMyOrg'
  serviceManagementReference: reference
  web: { redirectUris: [ redirectUri ], implicitGrantSettings: { enableIdTokenIssuance: true } }
  // Only what signing in needs. An administrator can agree to it for everyone.
  requiredResourceAccess: [
    {
      resourceAppId: graph.appId
      resourceAccess: [for scope in [ 'openid', 'profile', 'email' ]: {
        id: filter(graph.oauth2PermissionScopes, s => s.value == scope)[0].id
        type: 'Scope'
      }]
    }
  ]
  appRoles: [for role in items(roles): {
    id: guid(uniqueName, role.key)
    value: role.key
    displayName: role.key
    description: role.value
    allowedMemberTypes: role.key == 'VoiceAgent' ? [ 'Application' ] : [ 'User', 'Application' ]
    isEnabled: true
  }]
  api: {
    requestedAccessTokenVersion: 2
    oauth2PermissionScopes: [
      {
        id: scopeId
        value: 'access_as_user'
        type: 'User'
        isEnabled: true
        adminConsentDisplayName: 'Use the call center'
        adminConsentDescription: 'Lets an app use the call center as the person who signed in.'
        userConsentDisplayName: 'Use the call center'
        userConsentDescription: 'Lets an app use the call center as you.'
      }
    ]
  }
}

// A second step, because the address needs the ID that the first one creates, and a scope must exist before an app is
// allowed to use it. Live evaluations sign in with azd (evals/run_evals.py).
resource appWithAddress 'Microsoft.Graph/applications@v1.0' = {
  uniqueName: uniqueName
  displayName: displayName
  serviceManagementReference: reference
  identifierUris: [ 'api://${app.appId}' ]
  appRoles: app.appRoles
  api: {
    requestedAccessTokenVersion: 2
    oauth2PermissionScopes: app.api.oauth2PermissionScopes
    preAuthorizedApplications: [ { appId: azureCli, delegatedPermissionIds: [ scopeId ] } ]
  }
}

resource credential 'Microsoft.Graph/applications/federatedIdentityCredentials@v1.0' = {
  name: '${app.uniqueName}/container-app'
  description: 'The container app proves who it is with its managed identity.'
  audiences: [ 'api://AzureADTokenExchange' ]
  issuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0'
  subject: identityPrincipalId
}

resource enterpriseApp 'Microsoft.Graph/servicePrincipals@v1.0' = {
  appId: app.appId
  tags: [ 'WindowsAzureActiveDirectoryIntegratedApp' ] // lists it under Enterprise applications, where people get roles
}

// Entra can refuse a token for this registration to an identity without a role here, whatever the setting "Assignment
// required" says. Then the assistant would have no tools.
resource voiceAgent 'Microsoft.Graph/appRoleAssignedTo@v1.0' = {
  appRoleId: guid(uniqueName, 'VoiceAgent')
  principalId: projectPrincipalId
  resourceId: enterpriseApp.id
}

// Whoever deploys can open every page.
resource deployer 'Microsoft.Graph/appRoleAssignedTo@v1.0' = [for role in [ 'Supervisor', 'Admin', 'Tester' ]: if (!empty(principalId)) {
  appRoleId: guid(uniqueName, role)
  principalId: principalId
  resourceId: enterpriseApp.id
}]

output clientId string = app.appId
