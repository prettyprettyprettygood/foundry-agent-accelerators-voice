// How the voice agent reaches the assistant's tools. Foundry signs in as the project's managed identity, and the API
// accepts tool requests from that identity only.
param accountName string
param projectName string
param apiUrl string
param audience string

resource account 'Microsoft.CognitiveServices/accounts@2026-09-01' existing = { name: accountName }
resource project 'Microsoft.CognitiveServices/accounts/projects@2026-09-01' existing = {
  parent: account
  name: projectName
}

resource tools 'Microsoft.CognitiveServices/accounts/projects/connections@2026-09-01' = {
  parent: project
  name: 'call-center'
  properties: {
    category: 'RemoteTool'
    target: '${apiUrl}/mcp'
    #disable-next-line BCP036 // newer than the published type definitions
    authType: 'ProjectManagedIdentity'
    #disable-next-line BCP037
    audience: audience
    isSharedToAll: false
  }
}

output name string = tools.name
