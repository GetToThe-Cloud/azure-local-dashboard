# Deployment

## Prerequisites

- Azure CLI, signed in to the intended tenant/subscription.
- Azure permissions to create resource groups/resources, create custom role definitions and role assignments, and assign Reader at each monitored subscription. The deployment identity generally needs `Owner` or a combination including `Microsoft.Authorization/roleDefinitions/write` and role-assignment permissions at all target scopes.
- A supported Container Apps region and a globally available ACR and Storage account name.
- PowerShell 7+ for `deploy.ps1`. The script uses ACR's remote build, so a local Docker daemon is not required.

## Deploy from PowerShell

From the repository root:

```powershell
./deploy.ps1 `
  -SubscriptionId '<deployment-subscription-id>' `
  -ResourceGroupName 'rg-azure-local-ops' `
  -Location 'eastus' `
  -ContainerAppsLogAnalyticsWorkspaceResourceId '/subscriptions/<workspace-subscription-id>/resourceGroups/<workspace-resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>' `
  -MonitoringSubscriptionIds @('<cluster-subscription-id>') `
  -LogAnalyticsWorkspaceIds @('<workspace-guid>') `
  -LogAnalyticsWorkspaceResourceIds @('/subscriptions/<workspace-subscription-id>/resourceGroups/<workspace-resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>') `
  -AdminEmail 'ops-admin@example.com' `
  -AdminDisplayName 'Operations Admin'
```

If `-MonitoringSubscriptionIds` is omitted, the script lists enabled subscriptions in the signed-in deployment tenant and prompts for one or more numbers separated by commas. Press Enter to monitor only the deployment subscription. Pass `-MonitoringSubscriptionIds` explicitly to skip the prompt, for example in automation.

If `-AdminPassword` is omitted, the script prompts using a SecureString. To run noninteractively, pass a SecureString from a secure job and provide all deployment parameters. Do not put an administrator password or bootstrap value in repository files or command history.

The script deterministically names ACR and Storage from the subscription, resource group, and app name. It writes ARM parameters to a temporary user-restricted file, removes it after deployment, and never puts the bootstrap token in Azure CLI arguments. It then:

1. Validates Azure CLI access and selects the deployment subscription.
2. Creates the resource group and deploys base infrastructure.
3. Builds the image remotely in ACR and deploys the dashboard and scheduled collector.
4. Waits until `/api/version` reports the deployed commit and build timestamp, then uses a random, one-time bootstrap token to create the initial Platform Admin over HTTPS and redeploys without that token.
5. Prints the application URL and job name.

The Container Apps environment sends console/system logs and metrics through Azure Monitor diagnostic settings to the workspace supplied by `-ContainerAppsLogAnalyticsWorkspaceResourceId`. Use the approved workspace; its existing daily ingestion cap remains managed by the landing zone. This platform logging destination is separate from the optional `LogAnalyticsWorkspaceIds` and `LogAnalyticsWorkspaceResourceIds` parameters below, which configure application queries against Azure Local Insights workspaces.

Subsequent runs check the existing app's explicit bootstrap-initialized state, do not reset existing users, and ensure the one-time token is absent. Resource names are stable for the same deployment inputs. The selected monitoring subscriptions receive Reader assignments for the app identity; every target scope must allow role assignment by the deployment identity.

The optional workspace parameters enable read-only Azure Local Insights collection and the on-demand `/api/events` endpoint. Configure Insights and its DCR for each cluster before adding a workspace; this deployment does not install agents or create DCRs. Include every workspace that receives those DCR events. The Container Apps diagnostics workspace is not implicitly reused, even if it happens to be the same workspace. Each configured workspace receives a workspace-scoped Log Analytics Reader assignment for the app identity. The deployment identity must be permitted to create that assignment, including in cross-subscription workspace scopes. Event queries use the workspace's retention and ingestion delay; event history is not copied into Blob Storage. Without this configuration, Insights-derived health, VM counts, alerts, and volume inventory remain unknown, and `/api/events` reports `unconfigured`.

The dashboard also reads each authorized cluster's current `status`, `connectivityStatus`, and `lastSyncTimestamp` from the Azure Local ARM resource when the dashboard or cluster detail is requested. This live connectivity indicator is separate from the Insights health status and requires read access to the cluster resource.

Cluster cards and details show average uptime across nodes that actually report uptime through Insights. Clusters without uptime telemetry show `—`; the time since a cluster was last collected or updated is not its uptime.

Azure Monitor alert instances use the existing subscription Reader role, not the Log Analytics workspace role. `/api/alerts` queries Resource Graph on demand for alerts targeting the user's authorized cluster resource IDs. No additional workspace, DCR, alert rule or write permission is needed.

On **Collector status**, a **Platform Admin** can use **Run collector now** to request an extra execution of the scheduled collector job. **Refresh status** only reloads the status. Existing installations must redeploy the infrastructure to configure `CONTAINER_APPS_COLLECTOR_JOB_RESOURCE_ID` and grant `Microsoft.App/jobs/start/action` on that job; updating the application image alone does not grant this permission.

**Refresh cluster data** lets Platform Admins and scoped Operations Admins reread the selected cluster's version, update summary, packages and run history from Azure, then reload on-demand data such as live connectivity and any open alerts or events. It does not collect metrics, trigger Azure update checks or install an update. If a scheduled collection is running, retry after it finishes.

The infrastructure-only deployment mode is also available by omitting `applicationImage`. The two-phase deployment is intentional: it provisions ACR before building and deploying the private image.

## Optional Microsoft Entra ID sign-in

After deploying from either Azure Portal or PowerShell, sign in with the local **Platform Admin** account and open **Administration → Microsoft Entra ID**. Existing deployments need the updated infrastructure to provide the tenant and the HTTPS origin. For a custom hostname, set `publicOrigin` to the canonical HTTPS origin before setting up Entra.

1. Select **Configure Microsoft Entra ID**, then **Download installer**. If setup is unavailable because the tenant is missing, redeploy the current infrastructure template with the existing settings; an image-only upgrade does not add the deployment configuration. Within 45 minutes, run `python3 localops-entra-setup.py` in Azure Cloud Shell (Bash, after uploading the file) or locally with Python 3 and Azure CLI. Use an account in the deployment tenant that can create and manage app registrations, enterprise apps and security groups, assign groups to app roles, and add group members. Group-based application assignment requires the appropriate Microsoft Entra ID licence. The installer uses your Azure CLI sign-in and prompts for sign-in if needed; it does not ask for a password or service principal secret.
2. The installer creates a single-tenant app registration, the enterprise application, and security groups for **Platform Admin**, **Operations Admin**, **Operator** and **Viewer**. It assigns each group to its app role, adds the installer as the first Entra Platform Admin and activates Entra sign-in. If the CLI reports a failure, resolve the permission or connectivity issue and rerun. Download a new installer if the old one expired. Treat the download as a temporary secret and delete it, including any Cloud Shell copy, after use.
3. Use **Cluster access** in the wizard to grant non-admin Entra groups access to specific discovered clusters. They have no cluster access by default; Platform Admins have access to all clusters. Manage direct memberships in Entra. For users in multiple role groups, the highest role is used.
4. Verify sign-in in a separate browser session before signing out of the local admin account. The local sign-in stays available. A local Platform Admin can disable Entra sign-in; this invalidates dashboard Entra sessions without deleting Entra objects.

The dashboard identity is not granted Microsoft Graph directory permissions. No Entra app client secret is generated or stored. Entra directory writes occur only when an authorized installer runs the setup file.

## Container image and configuration

The root `Dockerfile` builds the Vite frontend and installs the FastAPI backend in a Python 3.12 slim image. The runtime user is non-root and serves the compiled UI and `/api` from the same origin. Container App settings include:

- The release version is sourced from `frontend/package.json`; the deployment workflow uses it for the image tag and `APP_VERSION`. Keep it aligned with `frontend/package-lock.json` and `backend/pyproject.toml`; the backend and Bicep defaults provide the same version for local and infrastructure-only deployments.
- `APP_ENV=production`, `APP_VERSION`, `GIT_SHA`, and `BUILD_TIMESTAMP`.
- `AZURE_CLIENT_ID` for selecting the assigned user-managed identity, plus its Azure Table and Blob endpoints.
- `AZURE_SUBSCRIPTIONS`, `COLLECTION_INTERVAL_MINUTES`, `UPDATE_COLLECTION_INTERVAL_HOURS`, and `RETENTION_DAYS`.
- Optional `LOG_ANALYTICS_WORKSPACES`, a JSON array with `workspace_id` and `resource_id` for each Insights-enabled workspace.
- A one-time `BOOTSTRAP_ADMIN_TOKEN` only during initial setup.

The Container App is HTTPS-only, uses consumption resources, scales from zero to three replicas, and uses an HTTP concurrency rule. The scheduled job defaults to every five minutes and terminates after collection. Metrics and Insights use that cadence; read-only Azure Local update resources are queried every six hours by default (`UPDATE_COLLECTION_INTERVAL_HOURS`, configurable from 1 to 168). The collector uses one shared managed identity and a renewable Blob lease. Check runtime support, quota, API-version availability, and read permissions in the target Azure environment before production.

The default Storage account permits public network access but disables public blob access and shared-key authentication. Configure private endpoints, DNS, and Container Apps VNet integration before using this with storage accounts that require private connectivity.

## Release updates

Merging a new SemVer version at the top of `CHANGELOG.md` to `main` automatically starts the Release workflow. It publishes the versioned GHCR image and moves the `latest` image tag to that release, then publishes the GitHub release and updates the Azure portal template on `main`. The workflow skips main-branch pushes when that changelog version is already released. Manual dispatch is supported only from `main`; tag pushes do not publish releases. The `GHCR_TOKEN` repository secret must have package-write access.

The scheduled collector checks the public GitHub Releases API for the latest stable project release. It reads the API at most once per hour and stores the result in the existing Azure Table state store, so the check continues while the dashboard scales to zero. For **Platform Admins**, the **Updates** and **Collector status** pages show the installed version, latest release, last check, and update-job state. Use **Check online for updates** to bypass the hourly cache and refresh the GitHub link and status immediately. Only a **Platform Admin** can check or start an update from either page, and starting one is an explicit action; new releases are not rolled out automatically. A failed check is shown in the panel.

The template creates a separate manual Container Apps Job and a dedicated updater managed identity. The dashboard identity receives only `Microsoft.App/jobs/start/action` on the release updater and collector jobs. The updater identity receives read/write permissions only on the dashboard Container App, collector Job, and updater job; it does not receive write access to monitored subscriptions. The collector identity retains its existing read-only monitoring permissions. The updater installs only the release version that the Platform Admin approved; if a newer release appears before the job runs, it fails with `ReleaseChangedSinceApproval` and the admin can check again. It reads the release's `image.json` asset and applies the digest-pinned image `ghcr.io/buzzict/azure-local-dashboard@sha256:<digest>`, so a later change to a GHCR tag cannot alter the deployed code. It records the release's SemVer in app metadata. It preserves the existing Container Apps template configuration and updates the app, collector, and updater job together. If an Azure update fails, it attempts to restore the previous templates and reports whether rollback also failed.

The release image is public GHCR. If the deployment currently runs an image built into ACR, the first GitHub release update switches the three workloads to the public GHCR release image; the ACR can remain provisioned but is no longer used for those workloads. Keep the GHCR package public for the update job to pull it. Applying updates requires a deployment identity that can create the two custom roles at the deployment subscription scope and assign them to the three Container Apps resources. If those role-definition permissions are unavailable, the Bicep deployment fails rather than falling back to broader built-in permissions.

### First upgrade from 0.5.0

The 0.5.0 deployment does not yet have the updater job or its managed identity, so it cannot use the in-app update button to install its first 0.6.0 release. After the 0.6.0 release is published, redeploy the current portal template to the same deployment subscription and resource group, using the existing app name and the same monitoring-subscription and workspace settings. The release-pinned template applies the 0.6.0 image and provisions the updater resources in that deployment. The deployment identity must also be able to create the subscription-scoped updater roles and assign them to the Container Apps resources. Keep existing resource names and settings, leave `bootstrapAdminToken` empty, and do not delete the resource group. Verify `/api/version` reports 0.6.0 and **Collector status** shows the updater job configured. Later releases are checked hourly and can be started by a Platform Admin from the **Updates** or **Collector status** page.

If the tenant was originally deployed with `deploy.ps1`, use the checkout for the target release and rerun the same command with the same subscription, resource group, app name, monitoring subscriptions, and workspace settings. For 0.7.0, the image tag defaults to `0.7.0`. The script rebuilds the image in the existing ACR, updates the application and provisions the updater resources; it detects the existing administrator bootstrap state and will not reset the account.

To verify a release image, run `gh attestation verify oci://ghcr.io/buzzict/azure-local-dashboard@sha256:<digest> --repo GetToThe-Cloud/azure-local-dashboard`.

Python runtime dependencies are installed from `backend/requirements.lock` with `pip --require-hashes`. After changing dependencies in `backend/pyproject.toml`, regenerate it with `uv pip compile backend/pyproject.toml --universal --python-version 3.12 --generate-hashes -o backend/requirements.lock`. Base images and GitHub Actions are pinned to digests and commit SHAs; Dependabot proposes updates.

## GitHub Actions with OIDC

Configure a federated identity credential on the deployment service principal for the repository and `production` environment. Do not create a client secret. Grant the principal the deployment and role-assignment permissions described above.

Add these repository/environment variables:

- `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
- `AZURE_RESOURCE_GROUP`, `AZURE_REGION`
- `APP_NAME`, `ACR_NAME`, `STORAGE_ACCOUNT_NAME`, `CONTAINER_APPS_ENVIRONMENT`
- `MONITORING_SUBSCRIPTIONS` as comma-separated subscription IDs
- `CONTAINER_APPS_LOG_ANALYTICS_WORKSPACE_RESOURCE_ID` as the ARM resource ID of the approved platform Log Analytics workspace
- Optional `LOG_ANALYTICS_WORKSPACES_JSON`, a JSON array such as:
  `[{"workspace_id":"<workspace-guid>","resource_id":"/subscriptions/<subscription-guid>/resourceGroups/<resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>"}]`

Add the `BOOTSTRAP_ADMIN_TOKEN` Actions secret only for first-time bootstrap. Run the `Deploy` workflow manually and enter the token in the initial setup form to create the administrator. The workflow checks `/api/auth/status` and only requires this secret while bootstrap is uninitialized. After setup, remove the GitHub secret and run Deploy again; that deployment clears the ACA bootstrap secret. Later deployments do not require bootstrap credentials. Deployment parameters, including the token, are passed to Azure CLI through a short-lived, mode-600 file rather than command-line values.

CI runs the frontend build/linter/audit, backend tests/linter/dependency audit, Bicep compilation, Docker build, and Trivy high/critical image scan. Deployment builds a commit-tagged image, applies Bicep with OIDC, checks `/api/healthz`, and verifies `/api/version` returns the expected commit.

## Deploy a published release with the Azure button

The README's **Deploy to Azure** button loads the version-pinned `azuredeploy.json` from `raw.githubusercontent.com/GetToThe-Cloud/azure-local-dashboard/main/azuredeploy.json`. This endpoint provides the CORS header required by the Azure portal; GitHub release-asset download URLs do not. The Release workflow updates the file on `main` after publishing the latest release and also attaches the same template to the GitHub release. A new SemVer section merged to `main` starts publication automatically; the workflow may also be dispatched manually from `main`. The version must match the newest SemVer heading in `CHANGELOG.md` (without a `v` prefix), `frontend/package.json`, and `backend/pyproject.toml`. For example, to publish manually:

```bash
gh workflow run release.yml --ref main -f release_version=0.9.0
```

The workflow builds and pushes `ghcr.io/buzzict/azure-local-dashboard:<version>` and `ghcr.io/buzzict/azure-local-dashboard:latest` and records a GitHub build-provenance attestation for the image digest. An existing version tag is never rebuilt; a rerun reuses its published digest. The workflow then compiles the Bicep template, pins it to the release's image digest and version metadata, creates a GitHub release with the matching changelog notes, `azuredeploy.json` and `image.json` attached, and synchronizes the pinned template to the CORS-enabled `main` URL used by the button. Because the image is in a personal GHCR namespace, create a classic personal access token with only the `write:packages` scope and add it as the repository Actions secret `GHCR_TOKEN`. The workflow uses `GITHUB_TOKEN` separately to publish the GitHub release and update the generated template on `main`; no Azure credentials are needed to publish a release.

After the first image is published, make the `azure-local-dashboard` GHCR package public in its package settings. The `GHCR_TOKEN` secret is used to publish subsequent versions. GitHub release assets inherit the repository's visibility; to let anyone use the button, the repository itself must be public as well. A public package alone does not make a release asset public.

This deployment path uses the public GHCR release image. **Leave `registryName` empty** to avoid creating an unnecessary Azure Container Registry. The template supplies defaults for release metadata and most resource names; ARM expressions may appear literally in the portal form, but are evaluated by Azure during deployment.

### 1. Choose the deployment scope

Open the **Deploy to Azure** button in the README. In the Azure portal:

1. Select the subscription that will contain the dashboard, storage account, and Container Apps environment.
2. Select an existing resource group or create one.
3. Choose a region that supports Azure Container Apps and the resources in this template.

The deployment identity must be allowed to create the resources and assign the required roles. It also needs permission to assign Reader at each monitored subscription and Log Analytics workspace scope you configure.

### 2. Review the template parameters

Keep the release image and version fields at their supplied defaults. Configure the other fields as follows:

| Parameter | What to enter |
|---|---|
| `appName` | Keep the generated default. The portal may show an ARM expression such as `[format(...)]`; do not replace it with that expression as a literal name. |
| `registryName` | Leave empty for the public GHCR release image. A non-empty value creates a Basic ACR in the deployment resource group and configures managed-identity image pulls. Only set it when you intend to use that registry. |
| `storageAccountName` | Keep the generated default. If replacing it, use a globally unique name of 3–24 lowercase letters or digits. |
| `environmentName` | Keep the generated default. |
| `applicationImage`, `appVersion`, `gitSha`, `buildTimestamp` | Keep the pinned release values. |
| `monitoringSubscriptionIds` | Enter a JSON array of subscription GUIDs containing the Azure Local clusters to monitor, for example `["<subscription-guid>"]`. Do not enter a bare GUID or a comma-separated string. The app identity receives Reader at these subscription scopes. |
| `logAnalyticsWorkspaces` | Enter `[]` if you are not configuring Azure Local Insights. Otherwise enter a JSON array of objects containing both `workspace_id` (workspace GUID) and `resource_id` (full workspace ARM ID), as shown below. The property names, including the underscore, must match exactly. |
| `containerAppsLogAnalyticsWorkspaceResourceId` | Leave empty to disable Container Apps diagnostic settings. To enable them, enter the full Log Analytics workspace ARM ID as a plain string—not a GUID and not an array. This setting is separate from `logAnalyticsWorkspaces`. |
| `collectionIntervalMinutes` | Keep the default `5` unless you have a reason to change it. |
| `updateCollectionIntervalHours` | Keep the default `6` unless you have a reason to change it. |
| `retentionDays` | Keep the default `365` or select a value from `30` to `3650`. |
| `bootstrapAdminToken` | Enter a random one-time secret of at least 32 characters. Shorter tokens are rejected by the app. Keep it private; you will need it once to create the first administrator. |
| `monitoringResourceGroupIds` | Optional. Leave `[]` for subscription-level Reader. To restrict the app identity, enter a JSON array of resource group ARM IDs; Reader is then assigned to those groups instead of the subscriptions. Include every group that contains Azure Local clusters, Arc machines, VM instances, custom locations, and Resource Bridges, or those resources will not appear. |
| `allowedIngressIpRanges` | Optional. Leave `[]` to allow all addresses. Enter a JSON array of IPv4 CIDR ranges, such as `["203.0.113.0/24"]`, to accept dashboard traffic only from those ranges. |
| `publicOrigin` | Optional. Leave empty to derive the origin from the request. Set it, for example to `https://ops.example.com`, when you use a custom domain or reverse proxy. |
| `location` | Keep the resource group's location unless you intentionally need another supported region. |

Example `logAnalyticsWorkspaces` value for one Insights workspace:

```json
[
  {
    "workspace_id": "<workspace-guid>",
    "resource_id": "/subscriptions/<workspace-subscription-guid>/resourceGroups/<workspace-resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>"
  }
]
```

Use the full ARM resource ID for `containerAppsLogAnalyticsWorkspaceResourceId` too if you enable Container Apps diagnostics, but enter it there as a single string. Do not put that setting in brackets. If you do not need Insights or Container Apps diagnostics, leave the workspace array as `[]` and the diagnostics field empty.

### 3. Deploy and create the administrator

1. Select **Review + create**, resolve any validation errors, then select **Create**.
2. Wait for the deployment to finish. Open the dashboard URL from the deployment outputs.
3. On the **Create administrator** screen, enter the same one-time bootstrap token, email, display name, and a password of at least 12 characters.
4. After the administrator is created, redeploy the template with the same resource settings and `bootstrapAdminToken` left empty. This removes the bootstrap secret from the Container App. Do not redeploy with the token before finishing initial setup.
5. Allow up to one collection interval for the scheduled collector's first run, then check the dashboard's collection timestamp and the Container Apps Job execution history.

### Troubleshooting common portal errors

| Error or symptom | Cause and correction |
|---|---|
| `monitoringSubscriptionIds` expects an Array but received a String | Use JSON array syntax such as `["<subscription-guid>"]`. |
| `logAnalyticsWorkspaces[...].resource_id` cannot be evaluated | Each workspace entry must be an object with both `workspace_id` and `resource_id`; an array of workspace IDs or resource-ID strings is not sufficient. Use `[]` if Insights is not configured. |
| A Container Apps workspace error mentions an invalid `workspaceId` | `containerAppsLogAnalyticsWorkspaceResourceId` takes a full ARM resource ID as a string. A workspace GUID alone or `[]` is not valid; leave it empty to disable diagnostics. |
| `Microsoft.ContainerRegistry/` is malformed | The template may be an older copy or still contain an empty ACR reference. Close the old portal deployment and reopen the README button to load the updated template. With the public GHCR image, `registryName` should be empty; do not create an ACR merely to work around an outdated template. |
| `Invalid ContainerAppsJob name` or a job name longer than 32 characters | The portal has an older template that appends `-collector` to the full app name. Reload the current template; it gives the collector job its own short, deterministic name. As a temporary workaround with the old template, set `appName` to 22 characters or fewer so the added suffix stays within Azure's 32-character limit. Avoid changing names if a previous attempt already created resources in the same resource group. |
| `RoleAssignmentUpdateNotPermitted` | An existing role assignment cannot be changed in place to use a different principal, role, or scope. Inspect the failed deployment operation and the existing assignment before deciding whether it is safe to remove and recreate. |

If deployment fails, open the deployment's **Operation details** in the Azure portal and use the first failed resource operation as the diagnostic error. A top-level `DeploymentFailed` message alone does not identify the resource that needs correction.

This public-image deployment omits ACR. The existing `Deploy` GitHub Actions workflow and `deploy.ps1` continue to create/use a private ACR for your own test deployments.

## Cost model and optimization

There is no defensible universal monthly amount without a region, cluster count, metrics returned, history volume, query rate, and schedule. Estimate in the [Azure Pricing Calculator](https://azure.microsoft.com/pricing/calculator/) using:

| Cost area | Main variables | Current setting |
|---|---|---|
| Container Apps | vCPU-seconds, memory-seconds, requests, cold-start and active time | Consumption; app min replicas 0; one 0.25 vCPU/0.5 GiB job per interval |
| Container Apps Jobs | Runtime per cluster, retries, interval | Five-minute default; job exits on completion |
| Storage | Region, Parquet bytes, read/write transactions, lifecycle tier | Standard LRS, Hot then Cool after 90 days, configurable 365-day retention |
| ACR | Basic registry tier and image retention | Basic; admin account disabled |
| Logs/monitoring | Workspace ingestion volume, query frequency, retention | ACA environment logs and metrics route to the configured workspace; its existing daily cap applies; Insights event ingestion and retention are billed by Azure Monitor |
| Network | Egress and private endpoints | Public HTTPS endpoints by default; private networking is a deployment extension |

Use the Azure Local metrics guide's stated platform metric availability and actual Azure Monitor responses when estimating query volume. Storage grows approximately with `(metric rows per interval × average compressed row size × clusters × intervals/day × retained days)`, while deterministic reruns replace the same batch.

## Operational checks and rollback

- Confirm the first collection in `/api/admin/collector` and verify `summaries/latest.json` exists.
- Check Container Apps Job execution history and storage/data-plane role assignments when collection is stale.
- Check `/api/version` after each deployment.
- If an update fails, its updater makes a best-effort attempt to restore the previous Container Apps templates; this does not guarantee application health or reverse external side effects. For a deliberate rollback, redeploy the previous image tag through the same Bicep workflow. There is no separate rollback controller or database migration mechanism.
- Test upgrades and rollback in a non-production resource group first. The backend schema is versioned only through the application release; no production migration has been run here.

## Real Azure validation still required

This repository has not been deployed into an Azure subscription. Before production use, validate Container Apps API support and quotas in the chosen region, cross-subscription role assignments, table/blob managed-identity access with shared keys disabled, ACR image pulls, Azure Monitor metric definitions and metric query cadence, workspace-scoped Log Analytics Reader access, Insights `Event` rows with the expected cluster `_ResourceId` and `RenderedDescription` payloads, Insights/DCR event delay, cold-start behavior, collector lease renewal, lifecycle policy behavior, and measured cost.
