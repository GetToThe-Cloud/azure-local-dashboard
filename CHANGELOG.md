# Changelog

All notable changes are documented here. This project follows Semantic Versioning.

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

- Health, node/VM inventory and relationships, capacity, events, and Azure Local update state/history are not collected.
- Log Analytics/Insights queries, backfill, a complete admin UI, Entra ID, password-reset email, private endpoints, real-Azure tests, and automated rollback are not implemented.
