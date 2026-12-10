targetScope = 'subscription'

var jobStartRoleId = guid(subscription().id, 'AzureLocalOperationsMonitorJobStarter')
var containerAppUpdateRoleId = guid(subscription().id, 'AzureLocalOperationsMonitorUpdater')

resource jobStartRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: jobStartRoleId
  properties: {
    roleName: 'Azure Local Operations Monitor Job Starter'
    description: 'Start the Azure Local Operations Monitor release updater job.'
    type: 'CustomRole'
    permissions: [
      {
        actions: [
          'Microsoft.App/jobs/start/action'
        ]
        notActions: []
        dataActions: []
        notDataActions: []
      }
    ]
    assignableScopes: [
      subscription().id
    ]
  }
}

resource containerAppUpdateRole 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: containerAppUpdateRoleId
  properties: {
    roleName: 'Azure Local Operations Monitor Container Image Updater'
    description: 'Read and update only Azure Local Operations Monitor Container Apps and Jobs.'
    type: 'CustomRole'
    permissions: [
      {
        actions: [
          'Microsoft.App/containerApps/read'
          'Microsoft.App/containerApps/write'
          'Microsoft.App/jobs/read'
          'Microsoft.App/jobs/write'
        ]
        notActions: []
        dataActions: []
        notDataActions: []
      }
    ]
    assignableScopes: [
      subscription().id
    ]
  }
}

output jobStartRoleDefinitionId string = jobStartRole.id
output containerAppUpdateRoleDefinitionId string = containerAppUpdateRole.id
