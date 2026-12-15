targetScope = 'resourceGroup'

@description('Stable, globally unique Container App name.')
param appName string = 'azure-local-ops-${uniqueString(resourceGroup().id)}'

@description('Optional Azure Container Registry name. Leave empty to use a public container image.')
param registryName string = ''

@description('Globally unique lowercase Storage account name.')
param storageAccountName string = 'st${uniqueString(resourceGroup().id)}'

@description('Container Apps managed environment name.')
param environmentName string = '${appName}-env'

@description('Container image URI. Leave empty to deploy infrastructure only.')
param applicationImage string = ''

@description('Image version and commit metadata.')
param appVersion string = '0.8.0'
param gitSha string = 'unknown'
param buildTimestamp string = 'unknown'

@description('Subscription IDs where the collector discovers Azure Local resources.')
param monitoringSubscriptionIds array = []

@description('Optional resource group IDs that receive the Reader assignment instead of the monitored subscriptions. Include every group with Azure Local clusters, Arc machines, VM instances, custom locations, and Resource Bridges. Leave empty for subscription-level Reader.')
param monitoringResourceGroupIds array = []

@description('Optional IPv4 CIDR ranges allowed to reach the dashboard. Leave empty to allow all addresses.')
param allowedIngressIpRanges array = []

@description('Optional public dashboard origin such as https://ops.example.com. Leave empty to derive it from the request host.')
param publicOrigin string = ''

@description('Optional Log Analytics workspaces used by Azure Local Insights, with workspace_id and resource_id properties.')
param logAnalyticsWorkspaces array = []

@description('Optional ARM resource ID of the approved Log Analytics workspace for Container Apps diagnostics. Leave empty to disable diagnostic settings.')
param containerAppsLogAnalyticsWorkspaceResourceId string = ''

@description('Scheduled collection interval. Azure Local Metrics are sampled on the platform cadence.')
@minValue(1)
@maxValue(60)
param collectionIntervalMinutes int = 5

@description('Read-only Azure Local update collection interval in hours.')
@minValue(1)
@maxValue(168)
param updateCollectionIntervalHours int = 6

@description('Historical metrics retention in days.')
@minValue(30)
@maxValue(3650)
param retentionDays int = 365

@description('One-time administrator bootstrap secret of at least 32 characters. Remove after the first administrator is created.')
@secure()
param bootstrapAdminToken string = ''

param location string = resourceGroup().location

var metricsContainerName = 'metrics'
var summariesContainerName = 'summaries'
var blobContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var tableContributorRoleId = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
var jobStartRoleDefinitionGuid = guid(subscription().id, 'AzureLocalOperationsMonitorJobStarter')
var containerAppUpdateRoleDefinitionGuid = guid(subscription().id, 'AzureLocalOperationsMonitorUpdater')
var jobStartRoleDefinitionId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  jobStartRoleDefinitionGuid
)
var containerAppUpdateRoleDefinitionId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  containerAppUpdateRoleDefinitionGuid
)
// ARM still evaluates dependency resource IDs for conditional resources.
var acrResourceName = empty(registryName) ? 'acrdummy' : registryName
var collectorJobName = 'collector-${uniqueString(appName, resourceGroup().id)}'
var updateJobName = 'updater-${uniqueString(appName, resourceGroup().id)}'
var baseEnv = [
  {
    name: 'APP_ENV'
    value: 'production'
  }
  {
    name: 'APP_VERSION'
    value: appVersion
  }
  {
    name: 'GIT_SHA'
    value: gitSha
  }
  {
    name: 'BUILD_TIMESTAMP'
    value: buildTimestamp
  }
  {
    name: 'AZURE_CLIENT_ID'
    value: appIdentity.properties.clientId
  }
  {
    name: 'AZURE_TABLE_ENDPOINT'
    value: storage.properties.primaryEndpoints.table
  }
  {
    name: 'AZURE_BLOB_ENDPOINT'
    value: storage.properties.primaryEndpoints.blob
  }
  {
    name: 'AZURE_SUBSCRIPTIONS'
    value: join(monitoringSubscriptionIds, ',')
  }
  {
    name: 'LOG_ANALYTICS_WORKSPACES'
    value: string(logAnalyticsWorkspaces)
  }
  {
    name: 'COLLECTION_INTERVAL_MINUTES'
    value: string(collectionIntervalMinutes)
  }
  {
    name: 'UPDATE_COLLECTION_INTERVAL_HOURS'
    value: string(updateCollectionIntervalHours)
  }
  {
    name: 'RETENTION_DAYS'
    value: string(retentionDays)
  }
]
var appEnv = concat(baseEnv, [
  {
    name: 'ENTRA_TENANT_ID'
    value: tenant().tenantId
  }
  {
    name: 'ENTRA_DEFAULT_ORIGIN'
    value: 'https://${appName}.${managedEnvironment.properties.defaultDomain}'
  }
  {
    name: 'CONTAINER_APPS_COLLECTOR_JOB_RESOURCE_ID'
    value: empty(applicationImage) ? '' : resourceId('Microsoft.App/jobs', collectorJobName)
  }
  {
    name: 'CONTAINER_APPS_UPDATE_JOB_RESOURCE_ID'
    value: empty(applicationImage) ? '' : resourceId('Microsoft.App/jobs', updateJobName)
  }
], empty(publicOrigin) ? [] : [
  {
    name: 'PUBLIC_ORIGIN'
    value: publicOrigin
  }
], empty(bootstrapAdminToken) ? [] : [
  {
    name: 'BOOTSTRAP_ADMIN_TOKEN'
    secretRef: 'bootstrap-admin-token'
  }
])
var collectorEnv = baseEnv
var updateJobEnv = empty(applicationImage) ? [] : concat(baseEnv, [
  {
    name: 'UPDATER_IDENTITY_CLIENT_ID'
    value: updateIdentity!.properties.clientId
  }
  {
    name: 'UPDATE_TARGET_APP_RESOURCE_ID'
    value: resourceId('Microsoft.App/containerApps', appName)
  }
  {
    name: 'UPDATE_TARGET_COLLECTOR_JOB_RESOURCE_ID'
    value: resourceId('Microsoft.App/jobs', collectorJobName)
  }
  {
    name: 'UPDATE_TARGET_UPDATE_JOB_RESOURCE_ID'
    value: resourceId('Microsoft.App/jobs', updateJobName)
  }
])

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = if (!empty(registryName)) {
  name: acrResourceName
  location: location
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
  }
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: 'Enabled'
  }
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: {
      enabled: true
      days: 7
      allowPermanentDelete: false
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 7
    }
  }
}

resource metricsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: metricsContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource summariesContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: summariesContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource authTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = {
  parent: tableService
  name: 'OpsAuth'
}

resource auditTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = {
  parent: tableService
  name: 'OpsAudit'
}

resource lifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          enabled: true
          name: 'tier-and-expire-history'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${metricsContainerName}/'
              ]
            }
            actions: {
              baseBlob: {
                tierToCool: {
                  daysAfterModificationGreaterThan: 90
                }
                delete: {
                  daysAfterModificationGreaterThan: retentionDays
                }
              }
            }
          }
        }
      ]
    }
  }
}

resource appIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${appName}-identity'
  location: location
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource updateIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (!empty(applicationImage)) {
  name: '${appName}-updater'
  location: location
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

module updateRoles './modules/update-roles.bicep' = if (!empty(applicationImage)) {
  name: 'update-roles-${uniqueString(appName, resourceGroup().id)}'
  scope: subscription()
}

resource blobDataRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, appIdentity.id, blobContributorRoleId)
  scope: storage
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobContributorRoleId)
  }
}

resource tableDataRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, appIdentity.id, tableContributorRoleId)
  scope: storage
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', tableContributorRoleId)
  }
}

resource updateJobStartRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(applicationImage)) {
  name: guid(updateJob.id, appIdentity.id, jobStartRoleDefinitionId)
  scope: updateJob
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: jobStartRoleDefinitionId
  }
  dependsOn: [
    updateRoles
  ]
}

resource collectorJobStartRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(applicationImage)) {
  name: guid(collectorJob.id, appIdentity.id, jobStartRoleDefinitionId)
  scope: collectorJob
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: jobStartRoleDefinitionId
  }
  dependsOn: [
    updateRoles
  ]
}

module acrPullRole './modules/acr-pull-role.bicep' = if (!empty(registryName)) {
  name: 'acr-pull-${uniqueString(registryName, appName)}'
  params: {
    principalId: appIdentity.properties.principalId
    registryName: registryName
  }
  dependsOn: [
    registry!
  ]
}

module readerRoles './modules/reader-role.bicep' = [
  for subscriptionId in (empty(monitoringResourceGroupIds) ? monitoringSubscriptionIds : []): {
    name: 'reader-${uniqueString(subscriptionId, appName)}'
    scope: subscription(subscriptionId)
    params: {
      principalId: appIdentity.properties.principalId
    }
  }
]

module resourceGroupReaderRoles './modules/resource-group-reader-role.bicep' = [
  for resourceGroupId in monitoringResourceGroupIds: {
    name: 'rg-reader-${uniqueString(resourceGroupId, appName)}'
    scope: resourceGroup(split(resourceGroupId, '/')[2], split(resourceGroupId, '/')[4])
    params: {
      principalId: appIdentity.properties.principalId
    }
  }
]

module logAnalyticsRoles './modules/log-analytics-reader-role.bicep' = [
  for workspace in logAnalyticsWorkspaces: {
    name: 'logs-${uniqueString(workspace.resource_id, appName)}'
    scope: resourceGroup(
      split(workspace.resource_id, '/')[2],
      split(workspace.resource_id, '/')[4]
    )
    params: {
      principalId: appIdentity.properties.principalId
      workspaceName: split(workspace.resource_id, '/')[8]
    }
  }
]

resource managedEnvironment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: environmentName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'azure-monitor'
    }
    zoneRedundant: false
  }
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource managedEnvironmentDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(containerAppsLogAnalyticsWorkspaceResourceId)) {
  name: '${environmentName}-diagnostics'
  scope: managedEnvironment
  properties: {
    workspaceId: containerAppsLogAnalyticsWorkspaceResourceId
    logs: [
      {
        categoryGroup: 'allLogs'
        enabled: true
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
      }
    ]
  }
}

resource dashboard 'Microsoft.App/containerApps@2024-03-01' = if (!empty(applicationImage)) {
  name: appName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: managedEnvironment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: [
          for (ipRange, index) in allowedIngressIpRanges: {
            name: 'allow-${index}'
            ipAddressRange: ipRange
            action: 'Allow'
          }
        ]
      }
      registries: empty(registryName) ? [] : [
        {
          server: '${acrResourceName}.azurecr.io'
          identity: appIdentity.id
        }
      ]
      secrets: empty(bootstrapAdminToken) ? [] : [
        {
          name: 'bootstrap-admin-token'
          value: bootstrapAdminToken
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'dashboard'
          image: applicationImage
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: appEnv
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 3
        rules: [
          {
            name: 'http-concurrency'
            http: {
              metadata: {
                concurrentRequests: '50'
              }
            }
          }
        ]
      }
    }
  }
  dependsOn: [
    blobDataRole
    tableDataRole
    acrPullRole
    readerRoles
    resourceGroupReaderRoles
    logAnalyticsRoles
  ]
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource collectorJob 'Microsoft.App/jobs@2024-03-01' = if (!empty(applicationImage)) {
  name: collectorJobName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    environmentId: managedEnvironment.id
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 3600
      replicaRetryLimit: 3
      registries: empty(registryName) ? [] : [
        {
          server: '${acrResourceName}.azurecr.io'
          identity: appIdentity.id
        }
      ]
      scheduleTriggerConfig: {
        cronExpression: '*/${collectionIntervalMinutes} * * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
    }
    template: {
      containers: [
        {
          name: 'collector'
          image: applicationImage
          command: [
            'python'
            '-m'
            'app.collector'
          ]
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: collectorEnv
        }
      ]
    }
  }
  dependsOn: [
    blobDataRole
    tableDataRole
    acrPullRole
    readerRoles
    resourceGroupReaderRoles
    logAnalyticsRoles
  ]
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource updateJob 'Microsoft.App/jobs@2024-03-01' = if (!empty(applicationImage)) {
  name: updateJobName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
      '${updateIdentity!.id}': {}
    }
  }
  properties: {
    environmentId: managedEnvironment.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 3600
      replicaRetryLimit: 0
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: empty(registryName) ? [] : [
        {
          server: '${acrResourceName}.azurecr.io'
          identity: appIdentity.id
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'updater'
          image: applicationImage
          command: [
            'python'
            '-m'
            'app.update_deployer'
          ]
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: updateJobEnv
        }
      ]
    }
  }
  dependsOn: [
    tableDataRole
    acrPullRole
  ]
  tags: {
    application: 'azure-local-operations-monitor'
  }
}

resource appUpdateRoleOnDashboard 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(applicationImage)) {
  name: guid(dashboard.id, updateIdentity!.id, containerAppUpdateRoleDefinitionId)
  scope: dashboard
  properties: {
    principalId: updateIdentity!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: containerAppUpdateRoleDefinitionId
  }
  dependsOn: [
    updateRoles
  ]
}

resource appUpdateRoleOnCollector 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(applicationImage)) {
  name: guid(collectorJob.id, updateIdentity!.id, containerAppUpdateRoleDefinitionId)
  scope: collectorJob
  properties: {
    principalId: updateIdentity!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: containerAppUpdateRoleDefinitionId
  }
  dependsOn: [
    updateRoles
  ]
}

resource appUpdateRoleOnUpdater 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(applicationImage)) {
  name: guid(updateJob.id, updateIdentity!.id, containerAppUpdateRoleDefinitionId)
  scope: updateJob
  properties: {
    principalId: updateIdentity!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: containerAppUpdateRoleDefinitionId
  }
  dependsOn: [
    updateRoles
  ]
}

output registryLoginServer string = empty(registryName) ? '' : '${acrResourceName}.azurecr.io'
output storageBlobEndpoint string = storage.properties.primaryEndpoints.blob
output storageTableEndpoint string = storage.properties.primaryEndpoints.table
output identityPrincipalId string = appIdentity.properties.principalId
output applicationUrl string = empty(applicationImage) ? '' : 'https://${dashboard!.properties.configuration.ingress.fqdn}'
output collectorJobName string = empty(applicationImage) ? '' : collectorJob!.name
output updateJobName string = empty(applicationImage) ? '' : updateJob!.name
