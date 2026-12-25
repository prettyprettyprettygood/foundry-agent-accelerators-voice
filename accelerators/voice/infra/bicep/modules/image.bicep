// The image that the API runs now. azd deploys new versions, so changing a setting must leave the version alone, no
// matter whose computer or which pipeline does it.
param appName string
param appExists bool

resource app 'Microsoft.App/containerApps@2025-07-01' existing = if (appExists) { name: appName }

// Until azd has deployed the API, a sample that answers on the same port and health address.
output name string = appExists ? app!.properties.template.containers[0].image : 'mcr.microsoft.com/dotnet/samples:aspnetapp'
