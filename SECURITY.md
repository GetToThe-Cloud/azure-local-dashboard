# Security

## Security posture

This release is an implementation foundation and has not undergone an independent security review or a real-Azure penetration/configuration test. Run the CI dependency and image scans, review the actual deployed role assignments/network rules, and complete an organizational security review before production use.

## Authentication

- Passwords use Argon2id through `argon2-cffi` with explicit memory/time parameters. Passwords are never stored or returned in plaintext.
- Sessions use random bearer tokens; only SHA-256 token digests are persisted. Cookies are HTTP-only, `SameSite=Lax`, path `/`, and `Secure` in production.
- Session lifetime is eight hours. Logout, administrator revocation, and password reset revoke the stored session records.
- Mutating authenticated requests require a same-origin `Origin` check where supplied, a double-submit CSRF token, and a CSRF hash bound to the session. Login and bootstrap use double-submit CSRF before a session exists.
- Login, bootstrap, and password-reset attempts are limited per source IP, and accounts are locked after five failed passwords for 15 minutes. In production the source IP is the rightmost public `X-Forwarded-For` address appended by Container Apps ingress; client-supplied entries to its left are ignored, so the limit cannot be bypassed by forging the header. Unknown-account password verification uses a dummy Argon2id hash to reduce account enumeration through timing.
- The first administrator is created exactly once using a deployment secret of at least 32 characters. The deployment script removes the bootstrap secret after the account is established.
- Password-reset tokens are random, stored by digest, expire after 30 minutes, and are one-use. They are issued by Platform Admin and must be transferred through a verified secure channel; no email provider is configured.

Optional Microsoft Entra ID sign-in uses a single-tenant SPA registration with OIDC authorization code flow and PKCE. The backend validates the ID token signature, issuer, audience, tenant, lifetime and a browser-bound, single-use nonce. Entra identities use the tenant and object IDs, not email matching, and never link to local accounts. Entra sessions expire no later than the ID token or one hour; Entra role membership is reevaluated at the next sign-in, while cluster scope changes take effect on the next API request. Disabling Entra immediately invalidates all Entra sessions while leaving local accounts intact.

## Authorization

- Only `Platform Admin` manages accounts and reads authentication audit records. The last enabled Platform Admin cannot be demoted or disabled.
- `Platform Admin`, `Operations Admin`, `Operator`, and `Viewer` roles are represented in backend user records.
- Cluster grants are exact ARM resource IDs. The dashboard, detail, and history endpoints check the grant server-side; inaccessible clusters return 404 to avoid confirming their existence.
- The current deployment script grants the app identity subscription-level Reader on configured monitoring subscriptions. Set `monitoringResourceGroupIds` to assign Reader only to specific resource groups instead. Remove subscriptions from configuration and role assignments when they are no longer monitored.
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
- Entra setup requires a local Platform Admin session and a one-time installer file with a 45-minute ticket stored server-side only as a digest. The installer performs directory writes using the installer's Azure CLI session; the dashboard identity has no directory write permissions. Delete installer files after completion.
- Audit events contain action, subject/actor IDs, timestamp, and source IP. Restrict access to the audit table and define an organization-specific audit retention policy.
- Insights snapshots include node names, VM-state totals, volume labels/paths, health counts, and capacity. Limit workspace and dashboard access to authorized operators and apply the organization's Log Analytics ingestion and retention policies.
- Local-development SQLite is not a production persistence option for a scale-to-zero or multi-replica deployment.
- Azure Table records use ETags for concurrent updates; the initial admin record and bootstrap marker use an entity-group transaction within one partition. Auth records currently share a partition and require load testing for larger deployments.

## Deployment and runtime hardening

- The image runs as UID 10001 in a slim Python base. CI builds the image and scans it with Trivy for high/critical vulnerabilities; `pip-audit` and `npm audit` scan dependencies.
- Responses include a strict Content Security Policy (`script-src 'self'`, `frame-ancestors 'none'`), `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and, in production, HSTS. API responses are `Cache-Control: no-store`. The OpenAPI schema and API docs are disabled in production.
- Log Analytics queries use Kusto verbatim string literals, and Resource Graph queries use JSON-encoded literals for resource IDs.
- Release images are deployed by digest. The updater reads the digest from the release's `image.json` asset and refuses releases other than the approved version; release builds carry a GitHub build-provenance attestation. Base images, Python dependencies (with hashes), and GitHub Actions are pinned.
- HTTPS ingress is enabled and insecure traffic is disabled. Set `allowedIngressIpRanges` to restrict dashboard access to known networks. Storage public access is enabled at the network layer for initial deployment compatibility, while blobs are private and storage keys disabled. Configure private endpoints and network ACLs to meet stricter environments.
- Container Apps environment logs default to `none` to avoid unexpected ingestion. Use Azure Activity Logs, ACA Job execution logs, storage audit controls, and a separately costed, access-controlled logging destination as required by policy.
- Rate limiting uses a hashed source IP key in Azure Table Storage and persists one rate-window record per IP. Establish an operational cleanup/retention policy for these records if the service receives broad public traffic.
- Set `publicOrigin` (`PUBLIC_ORIGIN`) for a custom hostname or reverse-proxy topology. If another proxy with a public address sits in front of Container Apps ingress, the source IP is that proxy's address; restrict that proxy or adjust the client-IP resolution.

## Reporting issues

Do not file credentials, reset tokens, session cookies, or sensitive cluster data in issues. Report suspected security vulnerabilities through the repository's private security reporting process.
