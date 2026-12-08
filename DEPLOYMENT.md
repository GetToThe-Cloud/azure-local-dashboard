# Deployment

## Prerequisites

- Azure CLI, signed in to the intended tenant/subscription.
- Azure permissions to create resource groups/resources, assign managed-identity roles, and assign Reader at each monitored subscription. The deployment identity generally needs `Owner` or a combination including role-assignment permissions at all target scopes.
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

If `-AdminPassword` is omitted, the script prompts using a SecureString. To run noninteractively, pass a SecureString from a secure job and provide all deployment parameters. Do not put an administrator password or bootstrap value in repository files or command history.

The script deterministically names ACR and Storage from the subscription, resource group, and app name. It writes ARM parameters to a temporary user-restricted file, removes it after deployment, and never puts the bootstrap token in Azure CLI arguments. It then:

1. Validates Azure CLI access and selects the deployment subscription.
2. Creates the resource group and deploys base infrastructure.
3. Builds the image remotely in ACR and deploys the dashboard and scheduled collector.
4. Waits until `/api/version` reports the deployed commit and build timestamp, then uses a random, one-time bootstrap token to create the initial Platform Admin over HTTPS and redeploys without that token.
5. Prints the application URL and job name.

The Container Apps environment sends console/system logs and metrics through Azure Monitor diagnostic settings to the workspace supplied by `-ContainerAppsLogAnalyticsWorkspaceResourceId`. Use the approved workspace; its existing daily ingestion cap remains managed by the landing zone. This platform logging destination is separate from the optional `LogAnalyticsWorkspaceIds` and `LogAnalyticsWorkspaceResourceIds` parameters below, which configure application queries against Azure Local Insights workspaces.

Subsequent runs check the existing app's explicit bootstrap-initialized state, do not reset existing users, and ensure the one-time token is absent. Resource names are stable for the same deployment inputs. Target subscription role assignments are optional by supplying `-MonitoringSubscriptionIds`; every target scope must allow role assignment by the deployment identity.

The optional workspace parameters enable read-only Azure Local Insights collection and the on-demand `/api/events` endpoint. Configure Insights and its DCR for each cluster before adding a workspace; this deployment does not install agents or create DCRs. Include every workspace that receives those DCR events. The Container Apps diagnostics workspace is not implicitly reused, even if it happens to be the same workspace. Each configured workspace receives a workspace-scoped Log Analytics Reader assignment for the app identity. The deployment identity must be permitted to create that assignment, including in cross-subscription workspace scopes. Event queries use the workspace's retention and ingestion delay; event history is not copied into Blob Storage. Without this configuration, Insights-derived health, VM counts, alerts, and volume inventory remain unknown, and `/api/events` reports `unconfigured`.

The dashboard also reads each authorized cluster's current `status`, `connectivityStatus`, and `lastSyncTimestamp` from the Azure Local ARM resource when the dashboard or cluster detail is requested. This live connectivity indicator is separate from the Insights health status and requires read access to the cluster resource.

The infrastructure-only deployment mode is also available by omitting `applicationImage`. The two-phase deployment is intentional: it provisions ACR before building and deploying the private image.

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
- Roll back by redeploying the previous image tag through the same Bicep deployment workflow. The app currently has no automated rollback controller or database migration mechanism.
- Test upgrades and rollback in a non-production resource group first. The backend schema is versioned only through the application release; no production migration has been run here.

## Real Azure validation still required

This repository has not been deployed into an Azure subscription. Before production use, validate Container Apps API support and quotas in the chosen region, cross-subscription role assignments, table/blob managed-identity access with shared keys disabled, ACR image pulls, Azure Monitor metric definitions and metric query cadence, workspace-scoped Log Analytics Reader access, Insights `Event` rows with the expected cluster `_ResourceId` and `RenderedDescription` payloads, Insights/DCR event delay, cold-start behavior, collector lease renewal, lifecycle policy behavior, and measured cost.
