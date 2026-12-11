[CmdletBinding()]
param(
    [string] $SubscriptionId,
    [string] $ResourceGroupName,
    [string] $Location,
    [string] $AppName = 'azure-local-ops',
    [string[]] $MonitoringSubscriptionIds = @(),
    [string[]] $LogAnalyticsWorkspaceIds = @(),
    [string[]] $LogAnalyticsWorkspaceResourceIds = @(),
    [string] $ContainerAppsLogAnalyticsWorkspaceResourceId,
    [int] $RetentionDays = 365,
    [int] $CollectionIntervalMinutes = 5,
    [string] $ImageTag = '0.6.6',
    [string] $AdminEmail,
    [string] $AdminDisplayName = 'Platform Administrator',
    [securestring] $AdminPassword
)

$ErrorActionPreference = 'Stop'

function Assert-AzCommand {
    param([string[]] $Arguments)
    & az @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Azure CLI command failed (exit code $LASTEXITCODE)."
    }
}

function Get-AzValue {
    param([string[]] $Arguments)
    $result = & az @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Azure CLI query failed (exit code $LASTEXITCODE)."
    }
    return ($result -join "`n").Trim()
}

function Select-MonitoringSubscriptionIds {
    param([string] $DeploymentSubscriptionId)

    $tenantId = Get-AzValue -Arguments @('account', 'show', '--query', 'tenantId', '--output', 'tsv')
    $accountsJson = Get-AzValue -Arguments @('account', 'list', '--all', '--output', 'json')
    $subscriptions = @(
        $accountsJson |
            ConvertFrom-Json |
            Where-Object { $_.tenantId -eq $tenantId -and $_.state -eq 'Enabled' } |
            Sort-Object -Property name
    )
    if ($subscriptions.Count -eq 0) {
        throw "No enabled subscriptions were found in tenant '$tenantId'."
    }

    Write-Host 'Choose one or more subscriptions containing Azure Local clusters:'
    for ($index = 0; $index -lt $subscriptions.Count; $index++) {
        $subscription = $subscriptions[$index]
        $deploymentMarker = if ($subscription.id -eq $DeploymentSubscriptionId) {
            ' [deployment subscription]'
        }
        else {
            ''
        }
        Write-Host ('  {0}. {1} ({2}){3}' -f ($index + 1), $subscription.name, $subscription.id, $deploymentMarker)
    }

    $selection = Read-Host 'Enter subscription numbers separated by commas (Enter uses the deployment subscription)'
    if ([string]::IsNullOrWhiteSpace($selection)) {
        return @($DeploymentSubscriptionId)
    }

    $selectedIds = [Collections.Generic.List[string]]::new()
    foreach ($item in $selection.Split(',')) {
        $value = $item.Trim()
        if ($value -notmatch '^\d+$') {
            throw "Invalid subscription selection '$value'. Enter the displayed numbers separated by commas."
        }
        $selectedIndex = [int]$value - 1
        if ($selectedIndex -lt 0 -or $selectedIndex -ge $subscriptions.Count) {
            throw "Subscription selection '$value' is outside the displayed range."
        }
        $subscriptionId = $subscriptions[$selectedIndex].id
        if (-not $selectedIds.Contains($subscriptionId)) {
            $selectedIds.Add($subscriptionId)
        }
    }
    if ($selectedIds.Count -eq 0) {
        throw 'Select at least one monitoring subscription.'
    }
    return $selectedIds.ToArray()
}

function Invoke-BicepDeployment {
    param(
        [string] $TargetResourceGroup,
        [System.Collections.IDictionary] $Parameters
    )

    $values = @{}
    foreach ($name in $Parameters.Keys) {
        $values[$name] = @{ value = $Parameters[$name] }
    }
    $document = [ordered]@{
        '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
        contentVersion = '1.0.0.0'
        parameters = $values
    }
    $parameterFile = Join-Path ([IO.Path]::GetTempPath()) "ops-monitor-$([Guid]::NewGuid().ToString('N')).json"
    $stream = $null
    try {
        $stream = [IO.File]::Open(
            $parameterFile,
            [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write,
            [IO.FileShare]::None
        )
        if (-not $IsWindows) {
            [IO.File]::SetUnixFileMode(
                $parameterFile,
                [IO.UnixFileMode]::UserRead -bor [IO.UnixFileMode]::UserWrite
            )
        }
        $json = ConvertTo-Json -InputObject $document -Depth 20 -Compress
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes($json)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Dispose()
        $stream = $null

        Assert-AzCommand -Arguments @(
            'deployment', 'group', 'create',
            '--name', 'opsmonitor',
            '--resource-group', $TargetResourceGroup,
            '--template-file', 'infra/main.bicep',
            '--parameters', "@$parameterFile",
            '--output', 'none'
        )
    }
    finally {
        if ($stream) {
            $stream.Dispose()
        }
        if (Test-Path -LiteralPath $parameterFile) {
            Remove-Item -LiteralPath $parameterFile -Force
        }
    }
}

function ConvertTo-PlainText {
    param([securestring] $Value)
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Value)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

function New-BootstrapToken {
    $bytes = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Invoke-Bootstrap {
    param(
        [string] $BaseUrl,
        [string] $Token,
        [string] $Email,
        [string] $DisplayName,
        [string] $Password
    )
    $session = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
    $csrf = $null
    $deadline = (Get-Date).AddMinutes(10)
    while ((Get-Date) -lt $deadline) {
        try {
            $csrf = Invoke-RestMethod -Uri "$BaseUrl/api/auth/csrf" -WebSession $session -TimeoutSec 20
            break
        }
        catch {
            Start-Sleep -Seconds 5
        }
    }
    if (-not $csrf) {
        throw 'Dashboard did not become ready for administrator bootstrap.'
    }
    $headers = @{ 'X-CSRF-Token' = $csrf.csrf_token }
    $body = @{
        email = $Email
        display_name = $DisplayName
        password = $Password
        bootstrap_token = $Token
    } | ConvertTo-Json -Compress
    Invoke-RestMethod `
        -Uri "$BaseUrl/api/auth/bootstrap" `
        -Method Post `
        -WebSession $session `
        -Headers $headers `
        -ContentType 'application/json' `
        -Body $body | Out-Null
}

function Wait-ForDashboardVersion {
    param(
        [string] $BaseUrl,
        [string] $ExpectedCommit,
        [string] $ExpectedBuildTimestamp
    )
    $deadline = (Get-Date).AddMinutes(10)
    $lastObservedVersion = 'unavailable'
    $lastError = $null
    while ((Get-Date) -lt $deadline) {
        try {
            $version = Invoke-RestMethod -Uri "$BaseUrl/api/version" -TimeoutSec 20
            $lastError = $null
            $actualBuildTimestamp = ([DateTime]$version.build_timestamp).
                ToUniversalTime().
                ToString('yyyy-MM-ddTHH:mm:ssZ', [System.Globalization.CultureInfo]::InvariantCulture)
            $lastObservedVersion = "$($version.commit) / $actualBuildTimestamp"
            if (
                $version.commit -eq $ExpectedCommit -and
                $actualBuildTimestamp -eq $ExpectedBuildTimestamp
            ) {
                return
            }
        }
        catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Seconds 5
    }
    if ($lastError) {
        throw "Dashboard did not serve the expected deployment before timeout. Expected commit '$ExpectedCommit' and build timestamp '$ExpectedBuildTimestamp'; last observed '$lastObservedVersion'. Last request error: $lastError"
    }
    throw "Dashboard did not serve the expected deployment before timeout. Expected commit '$ExpectedCommit' and build timestamp '$ExpectedBuildTimestamp'; last observed '$lastObservedVersion'."
}

Write-Host 'Validating deployment prerequisites...'
if ($PSVersionTable.PSVersion.Major -lt 7) {
    throw 'PowerShell 7 or later is required.'
}
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw 'Azure CLI (az) is required.'
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host 'Docker is not required; Azure Container Registry builds the image.'
}
if (-not $SubscriptionId) {
    $SubscriptionId = Get-AzValue -Arguments @('account', 'show', '--query', 'id', '--output', 'tsv')
}
Assert-AzCommand -Arguments @('account', 'set', '--subscription', $SubscriptionId)
if (-not $ResourceGroupName) {
    $ResourceGroupName = Read-Host 'Resource group name'
}
if (-not $Location) {
    $Location = Read-Host 'Azure region (for example, eastus)'
}
if (-not $ResourceGroupName -or -not $Location) {
    throw 'Resource group and region are required.'
}
if (-not $ContainerAppsLogAnalyticsWorkspaceResourceId) {
    $ContainerAppsLogAnalyticsWorkspaceResourceId = Read-Host 'Container Apps Log Analytics workspace resource ID'
}
$ContainerAppsLogAnalyticsWorkspaceResourceId = $ContainerAppsLogAnalyticsWorkspaceResourceId.TrimEnd('/')
if ($ContainerAppsLogAnalyticsWorkspaceResourceId -notmatch '^/subscriptions/([0-9a-f-]{36})/resourceGroups/([^/]+)/providers/Microsoft\.OperationalInsights/workspaces/([^/]+)$') {
    throw 'Container Apps Log Analytics workspace resource ID must identify a Microsoft.OperationalInsights/workspaces resource.'
}
if ($MonitoringSubscriptionIds.Count -eq 0) {
    $MonitoringSubscriptionIds = Select-MonitoringSubscriptionIds -DeploymentSubscriptionId $SubscriptionId
}
if ($LogAnalyticsWorkspaceIds.Count -ne $LogAnalyticsWorkspaceResourceIds.Count) {
    throw 'Provide one Log Analytics workspace resource ID for every workspace ID.'
}
$logAnalyticsWorkspaces = @()
$seenWorkspaceIds = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
$seenWorkspaceResourceIds = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
for ($index = 0; $index -lt $LogAnalyticsWorkspaceIds.Count; $index++) {
    $workspaceId = [Guid]::Parse($LogAnalyticsWorkspaceIds[$index]).ToString()
    $resourceId = $LogAnalyticsWorkspaceResourceIds[$index].TrimEnd('/')
    if ($resourceId -notmatch '^/subscriptions/([0-9a-f-]{36})/resourceGroups/([^/]+)/providers/Microsoft\.OperationalInsights/workspaces/([^/]+)$') {
        throw 'Log Analytics workspace resource IDs must identify Microsoft.OperationalInsights/workspaces resources.'
    }
    $workspaceSubscription = [Guid]::Parse($Matches[1]).ToString()
    if (-not $seenWorkspaceIds.Add($workspaceId) -or -not $seenWorkspaceResourceIds.Add($resourceId)) {
        throw 'Log Analytics workspace IDs and resource IDs must not be duplicated.'
    }
    $logAnalyticsWorkspaces += [ordered]@{
        workspace_id = $workspaceId
        resource_id = $resourceId
        subscription_id = $workspaceSubscription
    }
}
if (-not (Test-Path 'infra/main.bicep') -or -not (Test-Path 'Dockerfile')) {
    throw 'Run deploy.ps1 from the repository root.'
}

$seed = "$SubscriptionId/$ResourceGroupName/$AppName"
$hash = [Convert]::ToHexString(
    [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($seed))
).Substring(0, 8).ToLowerInvariant()
$registryName = "ops$hash"
$storageAccountName = "opslocal$hash"
$environmentName = "$AppName-env"

Write-Host "Creating or updating resource group $ResourceGroupName..."
Assert-AzCommand -Arguments @(
    'group', 'create', '--name', $ResourceGroupName, '--location', $Location,
    '--output', 'none'
)

$appsJson = Get-AzValue -Arguments @(
    'containerapp', 'list', '--resource-group', $ResourceGroupName, '--output', 'json'
)
$apps = if ($appsJson) { @($appsJson | ConvertFrom-Json) } else { @() }
$existingApps = @($apps | Where-Object { $_.name -eq $AppName })
if ($existingApps.Count -gt 1) {
    throw 'Azure returned multiple Container Apps with the requested name.'
}
$existingApp = $existingApps | Select-Object -First 1
$bootstrapNeeded = $true
if ($existingApp) {
    $fqdn = $existingApp.properties.configuration.ingress.fqdn
    if (-not $fqdn) {
        throw 'Existing Container App has no ingress hostname; refusing to infer bootstrap state.'
    }
    $status = $null
    $lastStatusError = $null
    $statusDeadline = (Get-Date).AddMinutes(5)
    while ((Get-Date) -lt $statusDeadline) {
        try {
            $status = Invoke-RestMethod -Uri "https://$fqdn/api/auth/status" -TimeoutSec 30
            break
        }
        catch {
            $lastStatusError = $_.Exception.Message
            if ((Get-Date) -lt $statusDeadline) {
                Start-Sleep -Seconds 5
            }
        }
    }
    if ($null -eq $status) {
        $message = 'Existing dashboard bootstrap state could not be verified after 5 minutes.'
        if ($lastStatusError) {
            $message += " Last request error: $lastStatusError"
        }
        throw $message
    }
    if ($null -eq $status.PSObject.Properties['bootstrap_initialized']) {
        throw 'Existing dashboard does not report bootstrap initialization state; update it before continuing.'
    }
    $bootstrapNeeded = -not [bool]$status.bootstrap_initialized
}
if ($bootstrapNeeded) {
    if (-not $AdminEmail) {
        $AdminEmail = Read-Host 'Initial administrator email'
    }
    if (-not $AdminDisplayName) {
        $AdminDisplayName = Read-Host 'Initial administrator display name'
    }
    if (-not $AdminPassword) {
        $AdminPassword = Read-Host 'Initial administrator password (12+ characters)' -AsSecureString
    }
}

$baseParameters = [ordered]@{
    appName = $AppName
    registryName = $registryName
    storageAccountName = $storageAccountName
    environmentName = $environmentName
    monitoringSubscriptionIds = @($MonitoringSubscriptionIds)
    logAnalyticsWorkspaces = @($logAnalyticsWorkspaces)
    containerAppsLogAnalyticsWorkspaceResourceId = $ContainerAppsLogAnalyticsWorkspaceResourceId
    collectionIntervalMinutes = $CollectionIntervalMinutes
    retentionDays = $RetentionDays
    applicationImage = ''
}

Write-Host 'Deploying cost-efficient base infrastructure...'
Invoke-BicepDeployment -TargetResourceGroup $ResourceGroupName -Parameters $baseParameters

$image = "$registryName.azurecr.io/operations-monitor:$ImageTag"
Write-Host "Building and pushing $image in Azure Container Registry..."
Assert-AzCommand -Arguments @(
    'acr', 'build', '--registry', $registryName,
    '--image', "operations-monitor:$ImageTag",
    '--file', 'Dockerfile', '.',
    '--output', 'none'
)

$gitSha = (& git rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0) {
    throw 'Unable to read the current Git commit SHA.'
}
$buildTimestamp = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
$bootstrapToken = if ($bootstrapNeeded) { New-BootstrapToken } else { '' }
$deploymentParameters = [ordered]@{
    appName = $AppName
    registryName = $registryName
    storageAccountName = $storageAccountName
    environmentName = $environmentName
    monitoringSubscriptionIds = @($MonitoringSubscriptionIds)
    logAnalyticsWorkspaces = @($logAnalyticsWorkspaces)
    containerAppsLogAnalyticsWorkspaceResourceId = $ContainerAppsLogAnalyticsWorkspaceResourceId
    collectionIntervalMinutes = $CollectionIntervalMinutes
    retentionDays = $RetentionDays
    applicationImage = $image
    appVersion = $ImageTag
    gitSha = $gitSha
    buildTimestamp = $buildTimestamp
    bootstrapAdminToken = $bootstrapToken
}

Write-Host 'Deploying the dashboard and scheduled collector...'
Invoke-BicepDeployment -TargetResourceGroup $ResourceGroupName -Parameters $deploymentParameters

$applicationUrl = Get-AzValue -Arguments @(
    'containerapp', 'show', '--name', $AppName,
    '--resource-group', $ResourceGroupName,
    '--query', "properties.configuration.ingress.fqdn", '--output', 'tsv'
)
$applicationUrl = "https://$applicationUrl"
Wait-ForDashboardVersion `
    -BaseUrl $applicationUrl `
    -ExpectedCommit $gitSha `
    -ExpectedBuildTimestamp $buildTimestamp

if ($bootstrapNeeded) {
    $plainPassword = ConvertTo-PlainText -Value $AdminPassword
    try {
        Invoke-Bootstrap `
            -BaseUrl $applicationUrl `
            -Token $bootstrapToken `
            -Email $AdminEmail `
            -DisplayName $AdminDisplayName `
            -Password $plainPassword
    }
    finally {
        $plainPassword = $null
    }

    Write-Host 'Removing the one-time bootstrap secret from the Container App...'
    $deploymentParameters.bootstrapAdminToken = ''
    Invoke-BicepDeployment -TargetResourceGroup $ResourceGroupName -Parameters $deploymentParameters
}

Write-Host ''
Write-Host "Deployment complete: $applicationUrl"
Write-Host "Collector job: $AppName-collector"
Write-Host 'Monitoring continues on its schedule when the dashboard scales to zero.'
