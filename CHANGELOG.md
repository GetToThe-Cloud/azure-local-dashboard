# Changelog

All notable changes are documented here. This project follows Semantic Versioning.

## [Unreleased]

## [0.9.0] - 2026-12-28

### Added

- Save favorite clusters and named dashboard views per account.
- Rank VM resource usage, show recent VM inventory changes and estimate remaining CPU and memory capacity after a node outage.

### Fixed

- Make Entra configuration discoverable and show actionable deployment prerequisites and installer status.

## [0.8.0] - 2026-12-15

### Added

- Add optional Microsoft Entra ID sign-in and a setup wizard that provisions the app registration, enterprise application, and role groups through an authorized installer. Local administrator sign-in remains available.
- Let Platform Admins request an extra collector run and authorized admins refresh Azure Local version and update data for one cluster without installing updates.

### Fixed

- Show average reported node uptime on cluster cards and detail pages instead of a placeholder when Insights reports uptime.

Existing deployments need the updated infrastructure template to enable manual collector runs and Entra setup.

## [0.7.0] - 2026-12-14

### Security

- Resolve the client IP from the Container Apps ingress entry in `X-Forwarded-For`, so forged headers cannot bypass login rate limiting or falsify audit records.
- Rate-limit bootstrap and password-reset requests, and require bootstrap tokens of at least 32 characters.
- Deploy release images by digest: the release publishes `image.json` with the image digest and a build-provenance attestation, never rebuilds an existing version, and the updater installs only the approved version.
- Add Content Security Policy, HSTS, and related security headers; disable API caching and the production OpenAPI schema.
- Prevent removal of the last enabled Platform Admin.
- Use Kusto verbatim string literals in Log Analytics queries.
- Pin base images, Python dependencies (hashed lockfile), and GitHub Actions; run the release build without repository write access; add Dependabot.
- Add optional `allowedIngressIpRanges`, `monitoringResourceGroupIds`, and `publicOrigin` deployment parameters.

## [0.6.9] - 2026-12-14

### Added

- Add a notification bell for cluster health errors, warnings, and available cluster updates.

### Fixed

- Do not fall back to memory metrics in CPU charts; display the selected metric and unit explicitly.
- Collect memory capacity with gauge aggregations and exclude historical summed memory samples.

## [0.6.8] - 2026-12-14

### Added

- Show current Insights health severity and affected clusters alongside daily Log Analytics event counts.

### Fixed

- Associate Azure Monitor alerts with discovered Azure Local VMs and show alert targets on mobile.
- Distinguish VM inventory from Insights state counts and explain that snapshotting is a VM state, not an inventory of snapshots.
- Explain the difference between current health counts and historical events, including partial workspace results.

## [0.6.7] - 2026-12-11

### Added

- Add cluster and node metric history charts, expandable node details, and dedicated virtual machine details.
- Compact historical metric Parquet files daily and read monthly partitions concurrently.

### Fixed

- Normalize the Azure Monitor CPU REST metric name for charts and include cluster and Arc-node alert targets.

## [0.6.6] - 2026-12-11

### Added

- Show Azure Monitor alert instances for authorized clusters alongside, but separately from, Windows health events. Alerts include informational severity and can be filtered by severity and by fired or resolved condition without configuring Log Analytics.

### Fixed

- Query metrics by their Azure Monitor REST names and split them by the dimensions reported by each cluster. Use interval averages for CPU and capacity rather than summing repeated capacity samples.
- Calculate storage usage from matching total and available measurements per volume, counting shared volumes once. Exclude historical sum-based capacity measurements and correctly format negative byte readings.

## [0.6.5] - 2026-12-10

### Added

- Add LocalOps browser and Apple touch icons.

### Fixed

- Keep the mobile navigation drawer above its backdrop so menu items can be selected.

## [0.6.4] - 2026-12-10

### Added

- Automatically refresh collector-backed views when new collection results are available.

### Fixed

- Preserve the session CSRF token when reloading the dashboard, preventing update actions from failing CSRF validation.
- Advance relative history ranges when collector results change while preserving custom date ranges.

## [0.6.3] - 2026-12-10

### Added

- Platform Admins can check GitHub for a stable release immediately from Updates or Collector status.

### Fixed

- Discover Azure Local VM instances from Resource Graph's extensibility table and associate them through their Arc machine or custom location and Resource Bridge.
- Reject ambiguous custom-location associations rather than assigning VMs to an arbitrary cluster.
- Install the versioned image for the verified release instead of a potentially changing `latest` tag.
- Publish releases only from `main`, preventing a release from diverging from the source branch.

### Changed

- Restored the 0.6.2 application changes that were published from a commit outside `main`.

## [0.6.2] - 2026-12-10

### Added

- Added an Updates page entry point for Platform Admins to find and start application updates.

### Fixed

- Dashboard summaries retain known metric values when some clusters have missing data and report metric coverage.
- Empty or failed Insights snapshots no longer hide available storage metrics or VM inventory counts.

### Changed

- Release builds publish both versioned and `latest` GHCR image tags; the updater applies `latest` and records the release SemVer.

## [0.6.1] - 2026-12-10

### Added

- Read-only Azure Local VM inventory with cluster, resource-group, location, and provisioning-state details.

### Fixed

- Storage summaries include paired per-volume metrics when cluster-level metrics are unavailable.
- Storage trends display per-cluster history when fleet measurement timestamps do not align.

### Changed

- Updated frontend, backend, infrastructure, and deployment metadata to version 0.6.1.

## [0.6.0] - 2026-12-10

### Added

- Hourly-cached GitHub stable-release checks in the scheduled collector, persisted in the existing state store.
- Platform Admin release status and an explicit control to start a dedicated Container Apps updater job.
- A separate updater managed identity with resource-scoped Container Apps permissions, isolated from the collector's read-only monitoring identity.
- Updater verification and best-effort restoration of previous Container Apps templates when applying a release fails.
- Infrastructure CI assertions for manual updater-job configuration and least-privilege custom-role scopes.

### Changed

- Updated frontend, backend, and infrastructure release metadata to version 0.6.0.
- Documented release checks, update behavior, required role-assignment permissions, and the GHCR image transition.

## [0.5.0] - 2026-12-09

### Added

- Collection of the documented Azure Local metric catalog across node, drive, network, VHD, VM, and volume dimensions, intersected with live metric definitions.
- Optional, workspace-scoped Azure Local Insights collection for documented node, VM-state, volume, and cluster event snapshots.
- On-demand, read-only Azure Local event history with time/severity filters, raw event details, and backend-enforced cluster RBAC.
- RBAC-filtered storage history and dashboard trend using exact-time-aligned `Volume Size Total` and `Volume Size Available` Parquet measurements.
- Operations Admin storage threshold settings with input validation, ETag conditional persistence, audit records, and dashboard-wide application.
- Read-only Azure Local update summary, update package, and update-run collection with configurable six-hour default cadence, backend cluster RBAC, and dashboard history.
- Dashboard node/volume/aggregate-VM views and dimension-aware metric series/history.
- English-language responsive dashboard shell with role-gated administration, URL-backed navigation and time range, API-backed KPIs, cluster tiles, data-freshness indicators, and a persistent light/dark switch.
- Platform Admin user creation and management, with cluster permissions, plus direct-link SPA route fallback.
- Honest unavailable/empty states for individual VM inventory; missing or non-aligned storage measurements are not estimated.
- Component tests, a production bundle fixture sentinel, and opt-in Playwright navigation tests against an authenticated live API.

### Changed

- Insights event collection maps Azure Arc machine events back to their owning Azure Local cluster.
- Dashboard and cluster detail views show live ARM cluster status, connectivity, and last-sync time separately from Insights health.
- Container Apps environment logs and metrics route through Azure Monitor diagnostic settings to the approved Log Analytics workspace.
- Container Apps receives the user-assigned managed identity client ID so Azure SDK credentials can select it at startup.
- Cluster-level metric summaries no longer select arbitrary node/VM dimension values.
- Dashboard collection failures are filtered by cluster authorization.
- Update availability aggregates remain unknown when any accessible cluster lacks a known update state.
- Dashboard exposes storage, error/warning, update, uptime, and collection-interval aggregates from collected API data; staleness uses twice the configured interval.
- API errors include a correlation ID for troubleshooting.
- Deployment supports optional Log Analytics workspaces with workspace-scoped Log Analytics Reader role assignments.

### Known limitations

- Insights still requires externally configured DCR/agent collection; Insights snapshots and event history are not independently persisted, and update-run history is cached only in the latest summary.
- Per-VM inventory, historical backfill, Entra ID, password-reset email, private endpoints, automated rollback, and real-Azure integration tests are not implemented.
- Subscription/workspace/cluster selection and collection-interval management are not available in the admin UI.

## [0.1.0] - 2026-12-08

### Added

- Initial FastAPI backend and responsive React dashboard.
- Argon2id local accounts, one-time administrator bootstrap, sessions, CSRF checks, IP rate limiting, account lockout, password-reset tokens, audit records, and cluster-scoped RBAC.
- Azure Resource Graph cluster discovery and capability-driven Azure Monitor Metrics collection.
- Azure Table Storage metadata, Blob summaries and compressed partitioned Parquet history, DuckDB history queries, incremental checkpoints, and a renewing collector lease.
- Bicep infrastructure for Container Apps, scheduled collection, ACR, Storage, managed identity, role assignments, and retention lifecycle.
- PowerShell deployment automation and GitHub Actions CI and OIDC deployment workflows.
- README, architecture, deployment, and security documentation.

### Known limitations

- Insights is optional and requires prior DCR/agent configuration; full event/fault history, individual VM inventory, and backfill are not collected.
- Individual VM inventory, a complete admin UI, Entra ID, password-reset email, private endpoints, real-Azure tests, and automated rollback are not implemented.
