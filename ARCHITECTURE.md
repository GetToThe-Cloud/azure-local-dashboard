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
    Job -->|Managed identity| Tables
    Job -->|Lease, Parquet, summary| Metrics
    Job --> Summary
    ACR[Azure Container Registry] --> API
    ACR --> Job
```

The web/API container has `minReplicas: 0`; the scheduled job is independent of dashboard traffic and exits after each collection run. The job uses a 60-second Blob lease with renewal to prevent overlapping executions. Azure SDK retry policies are used for transient control-plane and storage errors; failures are included in the dashboard summary and job logs.

## Verified Azure Local data sources

Validation was performed against Microsoft Learn on 2026-12-08:

- The [Azure Local monitoring overview](https://learn.microsoft.com/en-us/azure/azure-local/concepts/monitoring-overview?view=azloc-2611) distinguishes Insights/Logs (Azure Monitor Agent and Log Analytics/KQL) from Metrics (Azure Monitor time-series metrics). It documents metrics for CPU, memory, network, and storage.
- [Monitor Azure Local with Azure Monitor Metrics](https://learn.microsoft.com/en-us/azure/azure-local/manage/monitor-cluster-with-metrics?view=azloc-2611) documents the Monitoring-tab metrics: `Percentage CPU`, `Network In/Sec`, `Network Out/Sec`, `Disk Read Bytes/Sec`, `Disk Write Bytes/Sec`, `Disk Read Operations/Sec`, `Disk Write Operations/Sec`, and `Used Memory Bytes`. It also documents additional metrics and dimensions and states that platform metrics are retained for 93 days, with up to 30 days queried on a single chart in Metrics Explorer.
- The [Azure Local documentation landing page](https://learn.microsoft.com/en-us/azure/azure-local/?view=azloc-2611) links the hyperconverged monitoring overview and metric guide separately from multi-rack and disconnected monitoring. This collector currently targets the documented hyperconverged cluster metrics only.
- The [Azure Local cluster ARM schema](https://learn.microsoft.com/en-us/azure/templates/microsoft.azurestackhci/2024-01-01/clusters) identifies the cluster resource type and its ARM properties. The collector uses Azure Resource Graph to discover cluster resource IDs; it does not infer operational health from the ARM resource's existence.
- Azure Local VM provisioning uses a [custom location](https://learn.microsoft.com/en-us/azure/azure-local/manage/create-arc-virtual-machines?view=azloc-2611). The current implementation does not resolve custom-location/cluster relationships, so it intentionally does not associate VMs by name.

The collector first queries ARM metric definitions and then requests the intersection of those returned definitions and the eight documented metric names above. It uses each returned metric's supported primary aggregation (or `Average` where available). Unsupported metrics are omitted. No metric endpoint or KQL schema is fabricated.

## Collection and storage

1. The Container Apps Job queries `Microsoft.AzureStackHCI/clusters` in the configured subscription scopes using Azure Resource Graph.
2. For each cluster, it queries available metric definitions and reads supported documented metrics from Azure Monitor Metrics.
3. Checkpoints are kept in Azure Table Storage. The collector overlaps the previous interval and writes deterministic batch paths so reruns replace the same Parquet batch rather than duplicating it.
4. Parquet uses Zstandard compression and the path layout `cluster=<sha256-prefix>/year=YYYY/month=MM/day=DD/metrics-<UTC batch>.parquet`.
5. `summaries/latest.json` contains the last supported metric values and collection status. The API filters clusters by exact resource ID before computing dashboard totals.
6. `/api/history` verifies cluster authorization, limits the range to 365 days, lists only that cluster's year partitions, downloads matching day files, and runs DuckDB over those files. It does not scan other clusters' histories.

Azure Storage Tables are appropriate for the implemented low-throughput auth state because each account/session/rate-limit record is independently updated with ETags, and bootstrap is a single-partition entity-group transaction. The implementation does not rely on cross-partition transactions. All auth records currently share one partition; load testing and partitioning are required before a large multi-tenant deployment.

## Data deliberately shown as unknown

The dashboard only renders values collected into the summary. The current collector does not query Azure Local Insights Log Analytics tables, health-alert records, cluster node resources, VM resource relationships, storage capacity, or update resources. Therefore health, nodes, VM counts, storage capacity, event counts, and update status are `unknown`/unavailable rather than zero or simulated. The frontend has explicit unavailable states for inventory and update history.

## Identity and authorization

- The Container App and collector job use a user-assigned managed identity.
- Bicep grants Blob Data Contributor, Table Data Contributor, and ACR Pull at their respective resource scopes. Optional subscription-level Reader assignments are generated for the monitored subscriptions.
- Subscription Reader is not enough for every possible Log Analytics query or resource-provider operation; those permissions must be reassessed when those collectors are added.
- Application roles are `Platform Admin`, `Operations Admin`, `Operator`, and `Viewer`. Only Platform Admin can manage users. Non-admin dashboard queries filter clusters using the user's exact `cluster_permissions` IDs.
- The backend is the authorization boundary. Browser filters and hidden cards are not used as access control.

## Scale-to-zero and cost

The dashboard can scale to zero while the scheduled collector continues on its own schedule. Blob data is hot by default, transitions to Cool after 90 days, and expires after the configured retention period. Container Apps environment logs default to `none` to avoid unexpected ingestion; audit records are stored in the application metadata store. See [DEPLOYMENT.md](DEPLOYMENT.md) for the cost drivers and required Azure Pricing Calculator inputs.
