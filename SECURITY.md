# Security

## Security posture

This release is an implementation foundation and has not undergone an independent security review or a real-Azure penetration/configuration test. Run the CI dependency and image scans, review the actual deployed role assignments/network rules, and complete an organizational security review before production use.

## Authentication

- Passwords use Argon2id through `argon2-cffi` with explicit memory/time parameters. Passwords are never stored or returned in plaintext.
- Sessions use random bearer tokens; only SHA-256 token digests are persisted. Cookies are HTTP-only, `SameSite=Lax`, path `/`, and `Secure` in production.
- Session lifetime is eight hours. Logout, administrator revocation, and password reset revoke the stored session records.
- Mutating authenticated requests require a same-origin `Origin` check where supplied, a double-submit CSRF token, and a CSRF hash bound to the session. Login and bootstrap use double-submit CSRF before a session exists.
- Login attempts are limited per source IP and accounts are locked after five failed passwords for 15 minutes. Unknown-account password verification uses a dummy Argon2id hash to reduce account enumeration through timing.
- The first administrator is created exactly once using a high-entropy deployment secret. The deployment script removes the bootstrap secret after the account is established.
- Password-reset tokens are random, stored by digest, expire after 30 minutes, and are one-use. They are issued by Platform Admin and must be transferred through a verified secure channel; no email provider is configured.

The authentication provider is replaceable through a Python protocol, but only local accounts are implemented. Entra integration must use validated Microsoft identity tokens and an explicit account-linking workflow; matching email addresses alone is not sufficient.

## Authorization

- Only `Platform Admin` manages accounts and reads authentication audit records.
- `Platform Admin`, `Operations Admin`, `Operator`, and `Viewer` roles are represented in backend user records.
- Cluster grants are exact ARM resource IDs. The dashboard, detail, and history endpoints check the grant server-side; inaccessible clusters return 404 to avoid confirming their existence.
- The current deployment script grants the app identity subscription-level Reader on configured monitoring subscriptions. Remove subscriptions from configuration and role assignments when they are no longer monitored.
- Azure Local update visibility uses only ARM GET requests for update summaries, update resources, and update runs. The collector does not call `checkUpdates`, `prepare`, or `apply`; update state is read at the configured interval and cluster RBAC is enforced before data is returned.
- Optional Insights collection grants the app identity Log Analytics Reader at each configured workspace only. The collector uses read-only KQL against documented event IDs and does not create or modify workspaces, DCRs, or cluster resources. Workspace access-control mode and cross-subscription role assignment must be checked during deployment.
- The event-history endpoint uses that workspace-scoped identity for read-only KQL. It filters exact cluster resource IDs after applying the user's backend cluster grants; event messages and raw properties are returned only for those authorized clusters.
- Dashboard collection failures are filtered by the caller's exact cluster grants; the Operations Admin collector endpoint remains restricted to that role.
- Operations Admin may update only application storage warning/critical thresholds; the backend validates ordering and bounds, persists with ETag compare-and-swap, and audits each change. These settings do not change Azure resources.
- No Azure monitoring-resource write API or cluster update-execution API is implemented. Do not add update execution under this read-only application identity.

## Secrets and data

- Production uses `DefaultAzureCredential` with a user-assigned managed identity. Storage shared-key authentication is disabled, Blob containers are private, and the browser receives no Azure credential.
- ACR admin credentials are disabled. The managed identity has ACR Pull, Blob Data Contributor, and Table Data Contributor only at required resource scopes; subscription Reader is separate.
- The only deployment secret is the temporary bootstrap token. Do not use a long-lived Azure client secret. Add Key Vault/private networking if other persistent secrets are introduced.
- Audit events contain action, subject/actor IDs, timestamp, and source IP. Restrict access to the audit table and define an organization-specific audit retention policy.
- Insights snapshots include node names, VM-state totals, volume labels/paths, health counts, and capacity. Limit workspace and dashboard access to authorized operators and apply the organization's Log Analytics ingestion and retention policies.
- Local-development SQLite is not a production persistence option for a scale-to-zero or multi-replica deployment.
- Azure Table records use ETags for concurrent updates; the initial admin record and bootstrap marker use an entity-group transaction within one partition. Auth records currently share a partition and require load testing for larger deployments.

## Deployment and runtime hardening

- The image runs as UID 10001 in a slim Python base. CI builds the image and scans it with Trivy for high/critical vulnerabilities; `pip-audit` and `npm audit` scan dependencies.
- HTTPS ingress is enabled and insecure traffic is disabled. Storage public access is enabled at the network layer for initial deployment compatibility, while blobs are private and storage keys disabled. Configure private endpoints and network ACLs to meet stricter environments.
- Container Apps environment logs default to `none` to avoid unexpected ingestion. Use Azure Activity Logs, ACA Job execution logs, storage audit controls, and a separately costed, access-controlled logging destination as required by policy.
- Rate limiting uses a hashed source IP key in Azure Table Storage and persists one rate-window record per IP. Establish an operational cleanup/retention policy for these records if the service receives broad public traffic.
- Set `PUBLIC_ORIGIN` for a custom hostname or reverse-proxy topology. Confirm proxy header trust is restricted to the Container Apps ingress boundary.

## Reporting issues

Do not file credentials, reset tokens, session cookies, or sensitive cluster data in issues. Report suspected security vulnerabilities through the repository's private security reporting process.
