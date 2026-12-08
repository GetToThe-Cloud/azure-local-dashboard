# Azure Local Operations Monitor

A low-cost, read-only operations dashboard for Azure Local clusters. The repository contains a React/TypeScript dashboard, FastAPI service, Azure Resource Graph and Azure Monitor Metrics collector, Azure Table/Blob persistence, Container Apps infrastructure, and GitHub Actions workflows.

> **Implementation status:** this is a working first release, not the full feature set in the original product brief. The implemented boundaries and Azure validation still required are listed below. Unknown telemetry is shown as unavailable; production views never synthesize monitoring data.

## What works today

- Local accounts with Argon2id password hashes, eight-hour HTTP-only sessions, CSRF tokens, IP request limiting, account lockout, administrator-issued one-time password-reset tokens, and audit records.
- Four roles and case-insensitive ARM cluster-resource-ID grants enforced in the API, including dashboard aggregates and historical queries.
- Atomic one-time administrator bootstrap. Azure Table Storage uses ETag conditional updates and an entity-group transaction for the bootstrap marker and initial account.
- Azure Resource Graph discovery of `Microsoft.AzureStackHCI/clusters` in configured subscriptions.
- Azure Monitor metric-definition discovery followed by queries only for documented Azure Local cluster metrics that the resource reports as supported.
- Zstandard-compressed Parquet metric files in date- and cluster-hash-partitioned Blob paths, incremental checkpoints, idempotent batch writes, and a renewable Blob lease to prevent overlapping collectors.
- Summary JSON for dashboard loading, a DuckDB-backed, cluster-authorized history endpoint, and a 365-day maximum query range.
- Responsive dark/light dashboard, separate health and update indicators, filtering, cluster details, and an actual-metrics-only CPU history chart.
- Scale-to-zero Container App, scheduled Container Apps Job, managed identity, storage lifecycle policy, Docker build, Bicep, deployment script, CI scanning, and OIDC deployment workflow.

## Important capability boundaries

These features are **not implemented yet** and must not be interpreted as collected or supported:

- Azure Local node and VM inventory, VM-to-cluster associations, health faults, storage capacity totals, events/errors/warnings, update availability, installed-update history, and update progress.
- A Log Analytics/KQL collector, monitoring configuration UI, and backfill workflow.
- User-management and cluster-configuration screens. User administration is available through restricted API endpoints; there is no finished admin portal.
- Password-reset email delivery. A Platform Admin issues a short-lived reset token and must share it through a verified secure channel.
- Microsoft Entra ID authentication/account linking. A provider interface is present, but only local password authentication is implemented.
- Private endpoints/VNet integration, Key Vault integration, automated rollback, and real-Azure integration tests.

The Azure Local metrics integration is deliberately capability-driven: it intersects the official documented monitoring-tab metrics with each resource's live metric definitions. It does not assume metric availability, node relationships, or update fields. Health remains `unknown` until an authoritative health source is added. See [ARCHITECTURE.md](ARCHITECTURE.md) for the corresponding sources and gaps.

## Local development

Requirements: Python 3.12+, Node.js 22+, npm.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e 'backend[dev]'
export BOOTSTRAP_ADMIN_TOKEN='local-only-change-this-token'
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
cd frontend && npm run lint && npm run build
cd .. && az bicep build --file infra/main.bicep --stdout > /dev/null
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for Azure setup and [SECURITY.md](SECURITY.md) for the threat boundaries and required review before production use.

## Documentation

- [Architecture and Azure API evidence](ARCHITECTURE.md)
- [Deployment, OIDC, and cost model](DEPLOYMENT.md)
- [Authentication, authorization, and operational security](SECURITY.md)
- [Release history](CHANGELOG.md)
