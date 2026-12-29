# Azure Local Operations Monitor

A low-cost, read-only operations dashboard for Azure Local clusters. The repository contains a React/TypeScript dashboard, FastAPI service, Azure Resource Graph and Azure Monitor Metrics collector, Azure Table/Blob persistence, Container Apps infrastructure, and GitHub Actions workflows.

> **Implementation status:** this is the 0.9.0 codebase, not the full feature set in the original product brief. The implemented boundaries and Azure validation still required are listed below. Unknown telemetry is shown as unavailable; production views never synthesize monitoring data.

## What works today

- Local accounts with Argon2id password hashes, eight-hour HTTP-only sessions, CSRF tokens, IP request limiting, account lockout, administrator-issued one-time password-reset tokens, and audit records.
- Optional Microsoft Entra ID sign-in with a setup wizard, Entra role groups, and local administrator recovery. See [Entra setup](DEPLOYMENT.md#optional-microsoft-entra-id-sign-in).
- Four roles and case-insensitive ARM cluster-resource-ID grants enforced in the API, including dashboard aggregates and historical queries.
- Atomic one-time administrator bootstrap. Azure Table Storage uses ETag conditional updates and an entity-group transaction for the bootstrap marker and initial account.
- Azure Resource Graph discovery of `Microsoft.AzureStackHCI/clusters` in configured subscriptions.
- Azure Monitor metric-definition discovery followed by queries for the official Azure Local metric catalog (60+ documented metrics), limited to metric names and aggregations reported by each resource.
- Optional Azure Local Insights queries against explicitly configured Log Analytics workspaces. When Insights and its DCR are already enabled, documented events provide node snapshots, aggregate VM states, volume capacity, cluster health counts, and cluster CPU/memory snapshots.
- Read-only Azure Local VM inventory from Resource Graph, associated to clusters through each VM's Arc parent-cluster resource ID; the list includes VM name, resource group, location, and provisioning state when available.
- Zstandard-compressed Parquet metric files in date- and cluster-hash-partitioned Blob paths, incremental checkpoints, idempotent batch writes, and a renewable Blob lease to prevent overlapping collectors.
- Daily Parquet compaction that merges completed collector batches per cluster/day, plus parallel history-file reads to keep metric charts responsive.
- Summary JSON for dashboard loading, a DuckDB-backed, cluster-authorized metric-history endpoint, and a 365-day maximum query range.
- The dashboard checks for new collector results every minute while the tab is active and refreshes the affected views automatically; it also checks when the tab regains focus.
- A storage-history endpoint that displays per-cluster `Volume Size Total` and `Volume Size Available` measurements even when timestamps do not align across the fleet; incomplete fleet totals remain unavailable.
- Operations Admin-configurable storage warning/critical thresholds persisted with conditional updates and recorded in the audit log.
- Read-only Azure Local update summaries, update packages, and update-run progress/history from the supported ARM API; collection defaults to every six hours and does not trigger scans, prepare, or apply updates.
- Live Azure Local ARM cluster status, connectivity, and last-sync metadata on dashboard and cluster detail views, separate from Insights health.
- On-demand, read-only event history from configured Log Analytics workspaces, filtered by exact cluster grants, time range, and severity.
- Overview health severity uses current Insights critical/warning counts; the daily chart separately counts Log Analytics events in UTC and does not represent historical active health. Counts across workspaces can overlap if the same events are ingested into multiple workspaces.
- **Errors & warnings** and each cluster's **Events** tab also show Azure Monitor alert instances independently of Log Analytics. Select the same time range and condition as in the Azure portal to compare results. The default condition is **Fired**, with all severities included.
- English-language, dark-default responsive dashboard with a persistent light/dark switch, URL-backed filters and time range, search, six API-backed KPIs, cluster tiles, freshness indicators, and accessible loading/empty/error states.
- The overview includes account-specific favorite clusters and named saved views. Open a cluster to add it to favorites; saved views are applied only when selected.
- A notification bell lists current Insights critical/warning counts and available cluster updates for the accessible clusters in the current view. Its badge counts notification entries, not unread messages; links open the cluster's Events or Updates tab.
- CPU charts never substitute a memory metric when CPU history is missing. Metric charts show the selected metric and Azure unit. Memory-capacity collection prefers averages; historical summed capacity samples are excluded rather than interpreted as assigned bytes.
- Cluster detail pages with URL-backed tabs, supported Azure Monitor metric history, Azure Local VM inventory, and optional node, volume, and aggregate VM-state snapshots from Insights.
- Cluster memory and selectable metric-history charts, expandable per-node memory trends, and VM detail pages with reported CPU, memory, image, OS, and VM metric history.
- On a cluster's **VMs** tab, see top consumers based on the last 24 hours of comparable telemetry and up to 30 days of inventory changes since collection began. Disk I/O is unavailable unless a reading can be attributed to an individual VM.
- On **Nodes**, estimate the CPU and memory margin if any one node goes offline, using recent aligned metrics and current Insights capacity. This estimate does not predict failover success.
- Platform Admin user/audit views and Operations Admin collector/monitoring-settings views; documentation navigation renders repository Markdown.
- Per-VM power and health states remain unavailable unless a supported source reports them; the dashboard does not infer them from provisioning state.
- Scale-to-zero Container App, scheduled Container Apps Job, managed identity, storage lifecycle policy, Docker build, Bicep, deployment script, CI scanning, and OIDC deployment workflow.

## Deploy a published release to Azure

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FGetToThe-Cloud%2Fazure-local-dashboard%2Fmain%2Fazuredeploy.json)

The button loads the latest version-pinned ARM template from the `main` branch through `raw.githubusercontent.com`, which allows the Azure portal to read it cross-origin. The Release workflow updates this file after publishing a release and also attaches the template to the GitHub release. Select a subscription and resource group, then provide the monitored subscription IDs and a one-time bootstrap token. Resource names have defaults; Log Analytics workspace settings are optional. The Azure identity deploying the template must be allowed to create resources and assign the required Reader roles at the monitored subscription and workspace scopes.

See the [portal deployment guide](DEPLOYMENT.md#deploy-a-published-release-with-the-azure-button) for parameter formats, first-admin setup, and troubleshooting.

Merging a new SemVer section at the top of `CHANGELOG.md` to `main` automatically runs the Release workflow. It verifies the frontend/backend versions, builds and publishes the versioned image in `ghcr.io/buzzict/azure-local-dashboard`, compiles a matching ARM template, creates the GitHub release, and updates the CORS-enabled `azuredeploy.json` on `main`. Manual workflow dispatch from `main` is also supported. Configure a classic personal access token with `write:packages` scope as the repository Actions secret `GHCR_TOKEN`; keep the GHCR package public after its first publication. GitHub release assets follow repository visibility, so the repository must also be public for everyone to use the button. The existing **Deploy** workflow remains available for testing your own Azure environment.

Existing deployments check GitHub for a newer stable release hourly through the scheduled collector. A Platform Admin can check online immediately and start the dedicated update job from **Updates** or **Collector status**; updates are not applied automatically. See the [deployment guide](DEPLOYMENT.md#release-updates) for the updater identity, required Azure permissions, and behavior.

## Important capability boundaries

These features are **not implemented yet** and must not be interpreted as collected or supported:

- Per-VM power and health details, persistent event history independent of Log Analytics retention, and historical Insights snapshots.
- Existing VM checkpoint/snapshot inventory: the Insights `Snapshotting` state counts VMs temporarily in that state, not stored snapshots.
- Update-run history is exposed from Azure's update API and cached in the latest summary; it is not archived independently for 365 days.
- Subscription/workspace/cluster selection, collection-interval settings, and historical backfill. Log Analytics workspace IDs and subscription IDs must currently be provided during deployment; the app does not enable Insights, install agents, or create DCRs.
- Full cluster-configuration screens. User management and audit screens are Platform Admin-only; collector status and storage-threshold settings are available to Operations Admin. Backend authorization remains the enforcement boundary.
- Password-reset email delivery. A Platform Admin issues a short-lived reset token and must share it through a verified secure channel.
- Private endpoints/VNet integration, Key Vault integration, rollback beyond the updater's best-effort restoration of previous container templates, and real-Azure integration tests.

The Azure Local metrics integration is deliberately capability-driven: it intersects the official documented metric catalog with each resource's live metric definitions and keeps dimension-specific time series separate. Insights snapshots and the event-history API are optional and require configured, accessible Log Analytics workspaces. Event queries use exact cluster ARM resource IDs and enforce cluster permissions in the backend; results follow the workspace's retention and ingestion delay. Update visibility uses read-only Azure Local ARM update-summary, update-package, and update-run APIs; the app never invokes update scans or execution. Without recent Insights data, health remains `unknown`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the sources and remaining gaps.

VM state totals from Insights include all VMs reported by the cluster and may include infrastructure VMs such as the Arc resource bridge. Azure Resource Graph inventory contains Azure Local VM instances; these totals are not directly comparable. When inventory is unavailable, the VM total can fall back to Insights. Azure Monitor alerts are matched to accessible clusters and their discovered Arc nodes and Azure Local VM resources; alerts whose target is not one of those resources cannot be associated reliably.

## Local development

Requirements: Python 3.12+, Node.js 22+, npm.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e 'backend[dev]'
export BOOTSTRAP_ADMIN_TOKEN='local-only-change-this-token'
export PUBLIC_ORIGIN='http://127.0.0.1:5173'
.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000
```

In another terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open the Vite URL and use the bootstrap token to create the first administrator. Local development uses SQLite at `backend/data/operations.db`; this is **not** the production datastore. Without Azure settings, the dashboard is empty and the collector exits with a configuration error.

To run a real collector locally, authenticate with `az login`, set `AZURE_SUBSCRIPTIONS`, `AZURE_TABLE_ENDPOINT`, and `AZURE_BLOB_ENDPOINT`, and grant your signed-in identity the required data-plane roles. The app uses `DefaultAzureCredential`; no storage keys are accepted or sent to the browser.

## Validation

```bash
.venv/bin/ruff check backend
.venv/bin/pytest backend/tests
cd frontend && npm test && npm run test:production-bundle && npm run lint
cd .. && az bicep build --file infra/main.bicep --stdout > /dev/null
```

The Playwright suite is opt-in and uses an already running API/frontend plus an authorized account; it does not inject monitoring fixtures:

```bash
cd frontend
OPS_E2E_BASE_URL=http://127.0.0.1:5173 OPS_E2E_EMAIL='<authorized-email>' OPS_E2E_PASSWORD='<authorized-password>' npm run test:e2e
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for Azure setup and [SECURITY.md](SECURITY.md) for the threat boundaries and required review before production use.

## Documentation

- [Architecture and Azure API evidence](ARCHITECTURE.md)
- [Deployment, OIDC, and cost model](DEPLOYMENT.md)
- [Authentication, authorization, and operational security](SECURITY.md)
- [Release history](CHANGELOG.md)
