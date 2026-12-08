# Architecture

## Overview

```mermaid
flowchart LR
    Browser[React dashboard] -->|HTTPS, session cookie, CSRF| API[FastAPI Container App]
    API -->|Managed identity, ETag concurrency| Tables[Azure Table Storage]
    API -->|Read latest summary| Summary[Blob Storage JSON]
    API -->|Authorized partition reads| DuckDB[DuckDB in-process]
    DuckDB -->|Date/cluster-scoped Parquet| Metrics[Blob Storage Parquet]
    Job[Scheduled Container Apps Job] -->|Resource Graph| ARM[Azure Resource Graph]
    Job -->|Metric definitions and metric values| Monitor[Azure Monitor Metrics]
    Job -->|Optional Insights event snapshots| Logs[Configured Log Analytics workspaces]
    Job -->|Managed identity| Tables
    Job -->|Lease, Parquet, summary| Metrics
    Job --> Summary
    ACR[Azure Container Registry] --> API
    ACR --> Job
```

The web/API container has `minReplicas: 0`; the scheduled job is independent of dashboard traffic and exits after each collection run. The job uses a 60-second Blob lease with renewal to prevent overlapping executions. Azure SDK retry policies are used for transient control-plane and storage errors; failures are included in the dashboard summary and job logs.

## Frontend and current UI contract

![Azure Local Operations Monitor dashboard in its API-backed empty state](docs/screenshots/operations-monitor-empty.png)

_This screenshot was captured from the local application with an authenticated local account and an unconfigured Azure collector. The API returned no visible clusters; unavailable telemetry is shown as such, with no monitoring fixtures or mock production values._

The React application uses TanStack Query for authenticated reads from `/api/dashboard`, `/api/version`, `/api/cluster`, `/api/history`, and the protected admin endpoints. The backend filters cluster data by the current user's role and exact resource-ID grants before returning it; UI role gates are presentation only. URL routes and query parameters carry list filters, detail tabs, and the global time range so dashboard links can be shared.

Each data panel identifies its source and latest collection time. Missing values render as unavailable, and collected data is marked stale after twice the configured collection interval. Overview KPIs and cluster tiles use backend aggregates; storage percentages are computed by the API from collected byte counts. Historical charts use supported `/api/history` series only. Overview storage-trend and event charts remain clickable empty states because the current API does not provide those historical aggregates; the event list likewise remains empty because full event history is not collected.

The English-language interface includes separate health/update states, Platform Admin-only user/audit/collector sections, repository-backed documentation pages, retryable API errors with correlation IDs, and responsive dark/light themes. Dark mode is the default; the user's theme selection persists in local storage. Dates use `dd-MM-yyyy HH:mm` in the user's local time zone, and numbers use English formatting. The `/vms`, `/storage`, `/events`, and `/updates` destinations remain navigable but explicitly explain the missing API capability rather than displaying fabricated inventory or history.

## Verified Azure Local data sources

Validation was performed against Microsoft Learn on 2026-12-08:

- The [Azure Local monitoring overview](https://learn.microsoft.com/en-us/azure/azure-local/concepts/monitoring-overview?view=azloc-2611) distinguishes Insights/Logs (Azure Monitor Agent and Log Analytics/KQL) from Metrics (Azure Monitor time-series metrics). It documents metrics for CPU, memory, network, and storage.
- [Monitor Azure Local with Azure Monitor Metrics](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-cluster-with-metrics?view=azloc-2611) documents the Monitoring-tab metrics: `Percentage CPU`, `Network In/Sec`, `Network Out/Sec`, `Disk Read Bytes/Sec`, `Disk Write Bytes/Sec`, `Disk Read Operations/Sec`, `Disk Write Operations/Sec`, and `Used Memory Bytes`. It also documents additional metrics and dimensions and states that platform metrics are retained for 93 days, with up to 30 days queried on a single chart in Metrics Explorer.
- That metrics guide documents 60+ exact metric names across nodes, drives, network adapters, VHDs, VMs, and volumes, including supported aggregations and dimensions. The collector intersects that catalog with live Azure Monitor metric definitions, requests each metric's supported primary aggregation, and stores each dimension series independently.
- [Azure Local Insights for one system](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-single-23h2?view=azloc-2611) documents the two Windows event channels and requires Insights/DCR configuration to collect them. The [multi-system Insights guide](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-multi-23h2?view=azloc-2611) documents the `Event` table payloads: event 3000 servers, 3002 volumes, 3003 aggregate VM states, and 3004 cluster health/performance. The default SDDC event cache interval is one hour; Insights data must not be assumed present.
- The [Azure Monitor `Event` table schema](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/event) includes `_ResourceId`, `EventID`, `TimeGenerated`, and `RenderedDescription`. The collector filters exact discovered cluster resource IDs and parses only the documented event IDs and payload shapes.
- The [Azure Local documentation landing page](https://learn.microsoft.com/en-us/azure/azure-local/?view=azloc-2611) links the hyperconverged monitoring overview and metric guide separately from multi-rack and disconnected monitoring. This collector currently targets the documented hyperconverged cluster metrics only.
- The [Azure Local cluster ARM schema](https://learn.microsoft.com/en-us/azure/templates/microsoft.azurestackhci/2024-01-01/clusters) identifies the cluster resource type and its ARM properties. The collector uses Azure Resource Graph to discover cluster resource IDs; it does not infer operational health from the ARM resource's existence.
- Azure Local VM provisioning uses a [custom location](https://learn.microsoft.com/en-us/azure/azure-local/manage/create-arc-virtual-machines?view=azloc-2611). The current implementation does not resolve custom-location/cluster relationships, so it intentionally does not associate VMs by name.

The collector first queries ARM metric definitions and then requests only metric names from the documented catalog that the resource actually reports. It stores the requested primary aggregation and all returned dimensions. `latest_metrics` contains only series without dimensions or with a `Cluster` dimension; node/VM/volume series remain separate in `latest_metric_series` and historical Parquet. This avoids presenting an arbitrary node value as a cluster-wide value.

## Collection and storage

1. The Container Apps Job queries `Microsoft.AzureStackHCI/clusters` in the configured subscription scopes using Azure Resource Graph.
2. For each cluster, it queries available metric definitions and reads supported documented metrics from Azure Monitor Metrics.
3. Checkpoints are kept in Azure Table Storage. The collector overlaps the previous interval and writes deterministic batch paths so reruns replace the same Parquet batch rather than duplicating it.
4. If workspaces are configured, it makes read-only queries for `Event` rows with IDs 3000, 3002, 3003, and 3004 in the previous two hours. It uses the latest event of each type per cluster; partial query results are treated as failures. Insights events are not copied to historical storage.
5. Parquet uses Zstandard compression and the path layout `cluster=<sha256-prefix>/year=YYYY/month=MM/day=DD/metrics-<UTC batch>.parquet`.
6. `summaries/latest.json` contains dimension-aware latest metrics, optional Insights snapshots, and collection status. The API filters clusters and collector failures by exact resource ID and cluster grants before returning dashboard data.
7. `/api/history` verifies cluster authorization, limits the range to 365 days, lists only that cluster's year partitions, downloads matching day files, and runs DuckDB over those files. It does not scan other clusters' histories.

Azure Storage Tables are appropriate for the implemented low-throughput auth state because each account/session/rate-limit record is independently updated with ETags, and bootstrap is a single-partition entity-group transaction. The implementation does not rely on cross-partition transactions. All auth records currently share one partition; load testing and partitioning are required before a large multi-tenant deployment.

## Data deliberately shown as unknown

Without a configured workspace and recent Insights rows, health, node inventory, aggregate VM states, capacity, and Insights metrics are `unknown`/unavailable rather than zero or simulated. Insights exposes VM state counts, not a per-VM inventory. Detailed health-fault records and event history are not collected. Update availability/history remains unavailable; the application does not infer a version from a node OS build or initiate updates. A stale (older than 90 minutes) Insights snapshot is retained with its source timestamp but health becomes `unknown`.

## Identity and authorization

- The Container App and collector job use a user-assigned managed identity.
- Bicep grants Blob Data Contributor, Table Data Contributor, and ACR Pull at their respective resource scopes. Optional subscription-level Reader assignments are generated for the monitored subscriptions.
- For each explicitly configured Log Analytics workspace, Bicep assigns the managed identity the built-in Log Analytics Reader role at that workspace only. The deployment identity must be allowed to create role assignments at each workspace scope; workspace access-control mode and query permissions still require validation in Azure.
- Subscription Reader is not enough for workspace data queries. The collector never enables Insights, changes DCRs, or writes to Log Analytics.
- Application roles are `Platform Admin`, `Operations Admin`, `Operator`, and `Viewer`. Only Platform Admin can manage users. Non-admin dashboard queries filter clusters using the user's exact `cluster_permissions` IDs.
- The backend is the authorization boundary. Browser filters and hidden cards are not used as access control.

## Scale-to-zero and cost

The dashboard can scale to zero while the scheduled collector continues on its own schedule. Blob data is hot by default, transitions to Cool after 90 days, and expires after the configured retention period. Container Apps environment logs default to `none` to avoid unexpected ingestion; audit records are stored in the application metadata store. See [DEPLOYMENT.md](DEPLOYMENT.md) for the cost drivers and required Azure Pricing Calculator inputs.
