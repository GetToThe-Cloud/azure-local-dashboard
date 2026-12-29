# Architecture

## Overview

```mermaid
flowchart LR
    Browser[React dashboard] -->|HTTPS, session cookie, CSRF| API[FastAPI Container App]
    API -->|Managed identity, ETag concurrency| Tables[Azure Table Storage]
    API -->|Read latest summary| Summary[Blob Storage JSON]
    API -->|Authorized partition reads| DuckDB[DuckDB in-process]
    DuckDB -->|Date/cluster-scoped Parquet| Metrics[Blob Storage Parquet]
    API -->|Read-only event queries after cluster RBAC| Logs[Configured Log Analytics workspaces]
    Job[Scheduled Container Apps Job] -->|Resource Graph| ARM[Azure Resource Graph]
    Job -->|Metric definitions and metric values| Monitor[Azure Monitor Metrics]
    Job -->|Optional Insights event snapshots| Logs
    Job -->|Managed identity| Tables
    Job -->|Lease, Parquet, summary| Metrics
    Job --> Summary
    Registry[GHCR release image or Azure Container Registry] --> API
    Registry --> Job
    GitHub[GitHub Releases API] -->|Latest stable release| Job
    API -->|Platform Admin: check release| GitHub
    API -->|Platform Admin: start update| Updater[Manual updater job]
    Updater -->|Resolve stable release| GitHub
    Updater -->|Versioned image and scoped ARM updates| API
    Updater --> Job
```

The web/API container has `minReplicas: 0`; the scheduled job is independent of dashboard traffic and exits after each collection run. The job uses a 60-second Blob lease with renewal to prevent overlapping executions. Azure SDK retry policies are used for transient control-plane and storage errors; failures are included in the dashboard summary and job logs.

## Frontend and current UI contract

![Azure Local Operations Monitor dashboard in its API-backed empty state](docs/screenshots/operations-monitor-empty.png)

_This screenshot was captured from the local application with an authenticated local account and an unconfigured Azure collector. The API returned no visible clusters; unavailable telemetry is shown as such, with no monitoring fixtures or mock production values._

The React application uses TanStack Query for authenticated reads from `/api/dashboard`, `/api/version`, `/api/cluster`, `/api/history`, `/api/events`, and the protected admin endpoints. The backend filters cluster data by the current user's role and exact resource-ID grants before returning it; UI role gates are presentation only. URL routes and query parameters carry list filters, detail tabs, and the global time range so dashboard links can be shared.

Each data panel identifies its source and latest collection time. Missing values render as unavailable, and collected data is marked stale after twice the configured collection interval. Overview KPIs and cluster tiles use backend aggregates; storage percentages are computed by the API from collected byte counts. Historical charts use supported `/api/history` series only. The event list queries documented Azure Monitor `Event` records on demand, applies time/severity filters and exact cluster resource IDs on the server, reports partial workspace failures, and exposes event details only to users with access to that cluster. Event results use the Log Analytics workspace retention; they are not copied into Blob history. Storage trends use the storage-history API; daily event charts remain clickable empty states because no event-history aggregation API is implemented.

The dashboard and cluster detail views also read the current cluster ARM `status`, `connectivityStatus`, and `lastSyncTimestamp` on demand. This live connectivity information is separate from cached Insights health and is shown as unavailable when ARM data cannot be read.

`/api/alerts` reads `Microsoft.AlertsManagement/alerts` from Resource Graph's `AlertsManagementResources` table, independently of `/api/events` or the metrics collector. It matches `properties.essentials.targetResource` against exact authorized cluster IDs, and filters on `startDateTime`, severity and monitor condition. **Fired** and **Resolved** are alert conditions, not user acknowledgements. Results are limited to the newest 250 matches and [Azure Monitor's 30-day retention](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/alerts-manage-alert-instances). These alert instances are not added to the Insights health counters.

The English-language interface includes separate health/update states, Platform Admin-only user/audit screens, Operations Admin collector/settings screens, repository-backed documentation pages, retryable API errors with correlation IDs, and responsive dark/light themes. Dark mode is the default; the user's theme selection persists in local storage. Dates use `dd-MM-yyyy HH:mm` in the user's local time zone, and numbers use English formatting. `/storage`, `/events`, `/updates`, and `/vms` use API-backed data; VM inventory shows Azure Local VM instances and their cluster/resource-group context while leaving unavailable runtime state unknown.

## Verified Azure Local data sources

Validation was performed against Microsoft Learn on 2026-12-08:

- The [Azure Local monitoring overview](https://learn.microsoft.com/en-us/azure/azure-local/concepts/monitoring-overview?view=azloc-2611) distinguishes Insights/Logs (Azure Monitor Agent and Log Analytics/KQL) from Metrics (Azure Monitor time-series metrics). It documents metrics for CPU, memory, network, and storage.
- [Monitor Azure Local with Azure Monitor Metrics](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-cluster-with-metrics?view=azloc-2611) documents the Monitoring-tab metrics: `Percentage CPU`, `Network In/Sec`, `Network Out/Sec`, `Disk Read Bytes/Sec`, `Disk Write Bytes/Sec`, `Disk Read Operations/Sec`, `Disk Write Operations/Sec`, and `Used Memory Bytes`. It also documents additional metrics and dimensions and states that platform metrics are retained for 93 days, with up to 30 days queried on a single chart in Metrics Explorer.
- That metrics guide documents 60+ metrics across nodes, drives, network adapters, VHDs, VMs, and volumes. The collector matches the catalog to the live definitions, queries Azure by REST name and stores each dimension series independently. For CPU and capacity it prefers `Average` to avoid summing repeated gauge samples over time.
- [Azure Local Insights for one system](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-single-23h2?view=azloc-2611) documents the two Windows event channels and requires Insights/DCR configuration to collect them. The [multi-system Insights guide](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-multi-23h2?view=azloc-2611) documents the `Event` table payloads: event 3000 servers, 3002 volumes, 3003 aggregate VM states, and 3004 cluster health/performance. The default SDDC event cache interval is one hour; Insights data must not be assumed present.
- The [Azure Monitor `Event` table schema](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/event) includes `_ResourceId`, `EventID`, `TimeGenerated`, and `RenderedDescription`. The collector filters exact discovered cluster resource IDs and parses only the documented event IDs and payload shapes.
- The [Azure Local documentation landing page](https://learn.microsoft.com/en-us/azure/azure-local/?view=azloc-2611) links the hyperconverged monitoring overview and metric guide separately from multi-rack and disconnected monitoring. This collector currently targets the documented hyperconverged cluster metrics only.
- The [Azure Local cluster ARM schema](https://learn.microsoft.com/en-us/azure/templates/microsoft.azurestackhci/2024-01-01/clusters) identifies the cluster resource type and its ARM properties. The collector uses Azure Resource Graph to discover cluster resource IDs; it does not infer operational health from the ARM resource's existence.
- The [Azure Local update ARM specification](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/azurestackhci/resource-manager/Microsoft.AzureStackHCI/StackHCI/stable/2026-10-01/hci.json) defines read operations for `updateSummaries/default`, `updates`, and `updateRuns`. The collector maps only documented summary states; `lastChecked` and `lastUpdated` come directly from the update summary. This integration does not invoke `checkUpdates`, `prepare`, or `apply`.
- Azure Local VM provisioning uses a [custom location](https://learn.microsoft.com/en-us/azure/azure-local/manage/create-arc-virtual-machines?view=azloc-2611). The collector reads `Microsoft.AzureStackHCI/virtualMachineInstances` from `ExtensibilityResources` and joins its `Microsoft.HybridCompute/machines` parent. It uses `parentClusterResourceId` when available; otherwise it follows the custom location's `hostResourceId` to the Resource Bridge resource group, as in the [Azure Local LENS workbook](https://github.com/Azure/AzureLocal-LENS-Workbook/blob/main/workbooks/VMs/VMs.workbook). The fallback is used only when that group contains exactly one discovered cluster. Ambiguous mappings fail inventory collection and retain the previous snapshot, rather than associating a VM with the wrong cluster.

The collector first queries ARM metric definitions and then requests only metric names from the documented catalog that the resource actually reports. It stores the requested aggregation and all returned dimensions. `latest_metrics` contains only series without dimensions or with a `Cluster` dimension; node/VM/volume series remain separate in `latest_metric_series` and historical Parquet. This avoids presenting an arbitrary node value as a cluster-wide value.

## Collection and storage

Cluster detail charts are built from the full authorized metric history, not the latest snapshot. CPU matching accepts both the localized `Percentage CPU` display name and its Azure REST metric name; node and VM charts select series by their reported dimensions. Alert instances are associated with authorized clusters through cluster resource IDs, their Arc node IDs, and discovered VM resource IDs or VM instance IDs in alert targets.

Metric files are consolidated per cluster and UTC day: the collector compacts the previous day every 24 hours, and its initial compaction also folds existing batch files into daily Parquet files. Identical time-series rows are deduplicated so compaction retries are safe. History queries list only matching month partitions and download the selected files concurrently.

1. The Container Apps Job queries `Microsoft.AzureStackHCI/clusters` and Azure Local VM instances in the configured subscription scopes using Azure Resource Graph. VM instances are associated using their Arc machine's parent-cluster ID or an unambiguous custom-location Resource Bridge resource group.
2. For each cluster, it queries available metric definitions and reads supported documented metrics from Azure Monitor Metrics.
3. Checkpoints are kept in Azure Table Storage. The collector overlaps the previous interval and writes deterministic batch paths so reruns replace the same Parquet batch rather than duplicating it.
4. If workspaces are configured, the collector makes read-only queries for `Event` rows with IDs 3000, 3002, 3003, and 3004 in the previous two hours. It uses the latest event of each type per cluster; partial query results are treated as failures. Insights snapshots are not copied to historical storage. Separately, `/api/events` queries warning/error/critical rows from the documented Health and SDDC event channels on demand, within the requested time range and exact authorized cluster IDs.
   The overview optionally requests separate UTC daily event occurrence counts across all severities, independent of the limited event list. Workspace failures are surfaced as partial or unavailable. Counts can overlap when workspaces contain the same events. Current Insights health counts are a different point-in-time aggregate and do not identify individual faults or imply matching event rows.
5. At the configured update interval (six hours by default), the collector uses ARM GET requests to read each cluster's update summary, update package list, and update-run history. The last successful app collection time is distinct from Azure's `lastChecked` field. Failed update queries preserve the last successful snapshot and are reported separately from metric-collection failures.
6. Parquet uses Zstandard compression and the path layout `cluster=<sha256-prefix>/year=YYYY/month=MM/day=DD/metrics-<UTC batch>.parquet`.
7. `summaries/latest.json` contains dimension-aware latest metrics, VM inventory, optional Insights snapshots, read-only update summaries/history, and collection status. The API filters clusters and collector failures by exact resource ID and cluster grants before returning dashboard data.
8. `/api/history` verifies cluster authorization, limits the range to 365 days, lists only that cluster's year partitions, downloads matching day files, and runs DuckDB over those files. It does not scan other clusters' histories.
9. `/api/storage/history` queries only `Volume Size Total` and `Volume Size Available` from the authorized clusters' Parquet history. Per-cluster series remain visible independently; fleet points are populated only when every accessible cluster has both values at the exact same timestamp. The dashboard can deep-link a selected timestamp to the corresponding cluster storage view.

The VM ranking and node failure estimate query only one authorized cluster's selected Parquet series from the last 24 hours. Rankings use comparable per-VM averages, not cluster or volume totals. The node estimate subtracts peak simultaneous cluster demand from remaining nominal capacity for each hypothetical node outage. It needs a fresh Insights server snapshot and complete CPU and memory readings for all nodes in at least 80% of the configured intervals, with an aligned sample no more than two intervals old. It does not model quorum, placement, reserves or maintenance constraints.

VM inventory history is kept in a cluster-scoped summary Blob. The collector compares successful observations by Arc VM ID under its existing lease, prunes entries older than 30 days, and does not advance the baseline after a failed query. **No longer seen** needs two successful observations without the VM; this is not proof of deletion. Dashboard favorites and saved URL filters are stored privately per account in the existing state repository. Favorites are rechecked against current cluster grants before being returned.

The collector checks GitHub's latest stable release at most hourly. A Platform Admin can instead invoke a CSRF-protected online check immediately; it bypasses the cache, persists the result, and records an audit event. The separate updater resolves the stable release again when it runs and applies its version-tagged GHCR image. Failures are exposed rather than treated as a successful update.

Azure Storage Tables are appropriate for the implemented low-throughput auth state because each account/session/rate-limit record is independently updated with ETags, and bootstrap is a single-partition entity-group transaction. Monitoring settings (including storage warning/critical thresholds) use the same ETag compare-and-swap mechanism and every change is audited. The implementation does not rely on cross-partition transactions. All auth records currently share one partition; load testing and partitioning are required before a large multi-tenant deployment.

## Data deliberately shown as unknown

Without a configured workspace and recent Insights rows, health, node inventory, aggregate VM power states, and Insights metrics are `unknown`/unavailable rather than zero or simulated. VM inventory comes from Azure Resource Graph; it does not provide per-VM runtime power or health state, and the dashboard does not infer those states from provisioning status. Event details are queried on demand from Log Analytics and are unavailable without a configured workspace, required Azure permissions, or retained matching rows; the application does not persist event history independently. Storage history shows each cluster where both documented volume-size metrics were collected; fleet totals remain unknown when measurements are missing or do not align at the same timestamp. Current storage summaries use a complete paired volume measurement from the latest collection window. Update data remains unknown when Azure returns an unknown state, the summary resource is unavailable, or the collector lacks permission; last known data is retained with its collection timestamp after read failures. Update-run history is whatever the Azure API currently returns and is cached in the latest summary; it is not archived independently in Parquet. The application does not infer a version from a node OS build or initiate updates. A stale (older than 90 minutes) Insights snapshot is retained with its source timestamp but health becomes `unknown`.

## Identity and authorization

- The Container App and collector job use a user-assigned managed identity. Bicep injects its client ID as `AZURE_CLIENT_ID`, allowing `DefaultAzureCredential` to select that identity in Azure Container Apps.
- Bicep grants Blob Data Contributor, Table Data Contributor, and ACR Pull at their respective resource scopes. Optional subscription-level Reader assignments are generated for the monitored subscriptions.
- For each explicitly configured Log Analytics workspace, Bicep assigns the managed identity the built-in Log Analytics Reader role at that workspace only. The deployment identity must be allowed to create role assignments at each workspace scope; workspace access-control mode and query permissions still require validation in Azure.
- The interactive event API uses the same workspace-scoped identity and filters `_ResourceId` against only the clusters the authenticated user may access. It returns event message and raw properties for authorized cluster events; protect workspace and dashboard access accordingly.
- Subscription Reader is not enough for workspace data queries. The collector never enables Insights, changes DCRs, or writes to Log Analytics.
- Application roles are `Platform Admin`, `Operations Admin`, `Operator`, and `Viewer`. Only Platform Admin can manage users. Non-admin dashboard queries filter clusters using the user's exact `cluster_permissions` IDs.
- The backend is the authorization boundary. Browser filters and hidden cards are not used as access control.

## Scale-to-zero and cost

The dashboard can scale to zero while the scheduled collector continues on its own schedule. Blob data is hot by default, transitions to Cool after 90 days, and expires after the configured retention period. Container Apps environment logs default to `none` to avoid unexpected ingestion; audit records are stored in the application metadata store. See [DEPLOYMENT.md](DEPLOYMENT.md) for the cost drivers and required Azure Pricing Calculator inputs.
