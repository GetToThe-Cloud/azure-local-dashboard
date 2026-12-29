from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import jwt
from azure.core.exceptions import AzureError as AzureSdkError
from azure.identity import DefaultAzureCredential
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from app.alerts import AlertCondition, AlertSeverity, query_cluster_alerts
from app.collector import CollectorAlreadyRunning, CollectorLease
from app.container_apps import ContainerAppsJobStarter, ContainerAppsJobStartError
from app.entra import (
    ENTRA_HOST,
    ENTRA_KEY,
    ENTRA_ROLES,
    configured_https_origin,
    validate_identity,
)
from app.events import (
    EventQueryError,
    normalize_event,
    query_daily_health_events,
    query_health_events,
)
from app.monitoring import BlobMonitoringStore, HistoryUnavailable, build_storage_history
from app.operational_analysis import (
    ANALYSIS_WINDOW,
    NODE_METRICS,
    VM_RANK_METRICS,
    active_node_capacities,
    estimate_node_failure,
    rank_vm_resources,
)
from app.release_updates import (
    UPDATE_EXECUTION_KEY,
    application_update_status,
    claim_update_execution,
    refresh_release_status,
    update_execution_if_request,
)
from app.repository import (
    StateRepository,
    create_repository,
    retry_update,
)
from app.security import (
    SESSION_TTL,
    AuthenticationProvider,
    LocalAccountProvider,
    check_csrf,
    create_session,
    digest,
    hash_password,
    isoformat,
    new_reset_token,
    new_user,
    normalize_email,
    parse_datetime,
    user_key,
    utc_now,
)
from app.settings import Settings
from app.updates import (
    AzureLocalUpdateClient,
    collect_cluster_live_status,
    collect_cluster_updates,
    update_collection_error_code,
    update_collection_failure_status,
)
from app.vm_inventory_history import VM_HISTORY_RETENTION

logger = logging.getLogger(__name__)
ROLES = {"Platform Admin", "Operations Admin", "Operator", "Viewer"}
STORAGE_HISTORY_METRICS = ("Volume Size Total", "Volume Size Available")
MAX_LOGIN_ATTEMPTS_PER_MINUTE = 10
MIN_BOOTSTRAP_TOKEN_LENGTH = 32
CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
MAX_FAILED_PASSWORDS = 5
LOCKOUT_DURATION = timedelta(minutes=15)


class SpaStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as error:
            normalized_path = path.lstrip("/")
            is_static_asset = (
                normalized_path == "assets"
                or normalized_path.startswith("assets/")
                or ("/" not in normalized_path and bool(Path(normalized_path).suffix))
            )
            if (
                error.status_code != 404
                or normalized_path == "api"
                or normalized_path.startswith("api/")
                or is_static_asset
            ):
                raise
            return await super().get_response("index.html", scope)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginBody(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class BootstrapBody(LoginBody):
    display_name: str = Field(min_length=1, max_length=120)
    bootstrap_token: str = Field(min_length=1, max_length=512)


class CreateUserBody(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=12, max_length=128)
    role: str
    cluster_permissions: list[str] = Field(default_factory=list, max_length=500)


class UpdateUserBody(StrictModel):
    role: str | None = None
    cluster_permissions: list[str] | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class ResetPasswordBody(StrictModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=128)


class MonitoringSettingsBody(StrictModel):
    storage_warning_percent: int = Field(strict=True, ge=1, le=98)
    storage_critical_percent: int = Field(strict=True, ge=2, le=99)


class EntraSetupBody(StrictModel):
    client_id: uuid.UUID
    group_ids: dict[str, uuid.UUID] = Field(max_length=len(ENTRA_ROLES))


class EntraScopesBody(StrictModel):
    cluster_permissions: list[str] = Field(max_length=250)


class EntraLoginBody(StrictModel):
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    id_token: str = Field(min_length=1, max_length=16384)


DashboardViewKey = Literal[
    "subscription", "resource_group", "health", "search", "range", "start", "end"
]
FavoriteClusterId = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class SavedDashboardView(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    params: dict[DashboardViewKey, Annotated[str, StringConstraints(max_length=256)]]


class DashboardPreferencesBody(StrictModel):
    revision: uuid.UUID | None = None
    favorite_cluster_ids: list[FavoriteClusterId] = Field(max_length=12)
    views: list[SavedDashboardView] = Field(max_length=12)


def create_app(
    settings: Settings | None = None,
    repository: StateRepository | None = None,
    blob_store: BlobMonitoringStore | None = None,
    authentication_provider: AuthenticationProvider | None = None,
    logs_query_client_factory: Callable[[], Any] | None = None,
    arm_json_client_factory: Callable[[], Any] | None = None,
    job_start_client_factory: Callable[[], Any] | None = None,
    collector_job_start_client_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    config = settings or Settings.from_env()
    config.validate_runtime()
    state_repository = repository or create_repository(config.database_path, config.table_endpoint)
    monitoring_store = blob_store or BlobMonitoringStore(
        config.blob_endpoint,
        config.metric_container,
        config.summary_container,
    )
    auth_provider = authentication_provider or LocalAccountProvider()

    app = FastAPI(
        title="Azure Local Operations Monitor",
        version=config.app_version,
        docs_url="/api/docs" if not config.production else None,
        redoc_url=None,
        openapi_url="/openapi.json" if not config.production else None,
    )
    app.state.settings = config
    app.state.repository = state_repository
    app.state.monitoring_store = monitoring_store
    app.state.logs_query_client_factory = logs_query_client_factory
    app.state.arm_json_client_factory = arm_json_client_factory
    app.state.job_start_client_factory = job_start_client_factory
    entra_origin = (
        configured_https_origin(config.public_origin or config.entra_default_origin)
        if config.entra_tenant_id
        else None
    )
    entra_tenant = str(uuid.UUID(config.entra_tenant_id)) if config.entra_tenant_id else None
    if entra_tenant and not entra_origin:
        logger.warning("Entra sign-in is unavailable: a canonical HTTPS origin is required")

    def entra_matches_deployment(record: dict[str, Any]) -> bool:
        return bool(
            entra_tenant and entra_origin
            and record.get("tenant_id") == entra_tenant and record.get("origin") == entra_origin
        )

    def active_entra() -> dict[str, Any] | None:
        saved = state_repository.get(ENTRA_KEY) if entra_tenant and entra_origin else None
        if saved and saved[0].get("status") == "enabled" and entra_matches_deployment(saved[0]):
            return saved[0]
        return None

    def local_platform_admin(request: Request) -> dict[str, Any]:
        session, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        require_usable_account(actor)
        if "entra_user" in session:
            raise HTTPException(
                status_code=403, detail="A local Platform Admin must manage the identity provider"
            )
        return actor

    def write_entra_settings(
        previous: tuple[dict[str, Any], str | int] | None, updated: dict[str, Any],
    ) -> None:
        saved = (
            state_repository.compare_and_swap(ENTRA_KEY, updated, previous[1])
            if previous else state_repository.create(ENTRA_KEY, updated)
        )
        if not saved:
            raise HTTPException(
                status_code=409, detail="Entra configuration changed. Reload first."
            )

    @contextmanager
    def cluster_arm_client():
        factory = app.state.arm_json_client_factory
        if factory is not None:
            client = factory()
            try:
                yield client
            finally:
                client.close()
            return
        with DefaultAzureCredential(exclude_interactive_browser_credential=True) as credential:
            client = AzureLocalUpdateClient(credential)
            try:
                yield client
            finally:
                client.close()

    def with_live_cluster_status(clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
        enriched = [dict(cluster) for cluster in clusters]
        if not enriched:
            return enriched
        factory = app.state.arm_json_client_factory
        if factory is None and not config.subscriptions:
            for cluster in enriched:
                cluster.update(
                    {
                        "cluster_resource_status": None,
                        "connectivity_status": None,
                        "last_sync_timestamp": None,
                        "live_status_checked_at": None,
                        "live_status_collection_status": "unconfigured",
                        "live_status_error": None,
                    }
                )
            return enriched

        with cluster_arm_client() as arm_client:
            for cluster in enriched:
                checked_at = isoformat(utc_now())
                try:
                    cluster.update(
                        collect_cluster_live_status(
                            arm_client,
                            str(cluster["id"]),
                            checked_at,
                        )
                    )
                except (AzureSdkError, ValueError) as error:
                    error_code = update_collection_error_code(error)
                    logger.warning(
                        "Live Azure Local cluster status query failed",
                        extra={"cluster_id": cluster.get("id"), "error": error_code},
                    )
                    cluster.update(
                        {
                            "cluster_resource_status": None,
                            "connectivity_status": None,
                            "last_sync_timestamp": None,
                            "live_status_checked_at": checked_at,
                            "live_status_collection_status": update_collection_failure_status(
                                error
                            ),
                            "live_status_error": error_code,
                        }
                    )
        return enriched

    @app.middleware("http")
    async def add_response_headers(request: Request, call_next: Any) -> Response:
        correlation_id = uuid.uuid4().hex
        request.state.correlation_id = correlation_id
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        policy = (
            CONTENT_SECURITY_POLICY.replace(
                "connect-src 'self'", f"connect-src 'self' {ENTRA_HOST}"
            )
            if entra_origin and request.url.path == "/entra/callback" else CONTENT_SECURITY_POLICY
        )
        response.headers.setdefault("Content-Security-Policy", policy)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), geolocation=(), microphone=(), payment=()"
        )
        if config.production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/version")
    def version() -> dict[str, str]:
        return {
            "version": config.app_version,
            "commit": config.git_sha,
            "build_timestamp": config.build_timestamp,
        }

    @app.get("/api/auth/status")
    def auth_status() -> dict[str, bool]:
        initialized = state_repository.get("bootstrap") is not None
        return {
            "bootstrap_available": bool(config.bootstrap_admin_token) and not initialized,
            "bootstrap_initialized": initialized,
            **({"entra_available": True} if active_entra() else {}),
        }

    @app.get("/api/auth/csrf")
    def csrf_token(request: Request, response: Response) -> dict[str, str]:
        session_token = request.cookies.get(session_cookie_name(config))
        if session_token:
            try:
                session, _ = authenticate_store_request(request, state_repository, config)
            except HTTPException as error:
                if error.status_code != 401:
                    raise
            else:
                existing_token = request.cookies.get(csrf_cookie_name(config))
                if existing_token and hmac.compare_digest(
                    digest(existing_token), session["csrf_hash"]
                ):
                    return {"csrf_token": existing_token}
                state_repository.delete(f"session:{digest(session_token)}")
            response.delete_cookie(
                session_cookie_name(config),
                secure=config.secure_cookies,
                httponly=True,
                samesite="lax",
                path="/",
            )
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            csrf_cookie_name(config),
            token,
            httponly=False,
            secure=config.secure_cookies,
            samesite="lax",
            path="/",
            max_age=3600,
        )
        return {"csrf_token": token}

    @app.post("/api/auth/bootstrap")
    def bootstrap(
        body: BootstrapBody,
        request: Request,
        response: Response,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        check_request_origin(request, config)
        validate_csrf(request, csrf_header, config)
        if not config.bootstrap_admin_token:
            raise HTTPException(
                status_code=503,
                detail="Administrator bootstrap is not configured",
            )
        if len(config.bootstrap_admin_token) < MIN_BOOTSTRAP_TOKEN_LENGTH:
            raise HTTPException(
                status_code=503,
                detail=(
                    "The configured bootstrap token is too short. Redeploy with a token of "
                    f"at least {MIN_BOOTSTRAP_TOKEN_LENGTH} characters."
                ),
            )
        enforce_rate_limit(state_repository, "bootstrap-ip", client_ip(request, config))
        if not hmac.compare_digest(
            body.bootstrap_token.encode(),
            config.bootstrap_admin_token.encode(),
        ):
            raise HTTPException(status_code=401, detail="Invalid bootstrap token")
        if state_repository.get("bootstrap") is not None:
            raise HTTPException(status_code=409, detail="Administrator is already configured")
        try:
            user = new_user(
                body.email,
                body.display_name,
                body.password,
                "Platform Admin",
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not state_repository.bootstrap_admin(user["id"], user):
            raise HTTPException(status_code=409, detail="Administrator is already configured")
        append_audit(
            state_repository,
            request,
            "auth.bootstrap",
            user["id"],
            config,
        )
        establish_session(state_repository, user, response, config)
        return {"user": public_user(user)}

    @app.post("/api/auth/login")
    def login(
        body: LoginBody,
        request: Request,
        response: Response,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        check_request_origin(request, config)
        validate_csrf(request, csrf_header, config)
        normalized_email = normalize_email(body.email)
        email_hash = user_key(normalized_email)
        enforce_rate_limit(state_repository, "login-ip", client_ip(request, config))

        record = state_repository.get(f"user:{email_hash}")
        user = record[0] if record else None
        password_matches = auth_provider.authenticate(
            normalized_email,
            body.password,
            user,
        )
        now = utc_now()
        locked = bool(
            user and user.get("locked_until") and parse_datetime(user["locked_until"]) > now
        )
        if not user or not password_matches or not user["enabled"] or locked:
            if user and not locked:
                update_failed_login(state_repository, email_hash)
            append_audit(
                state_repository,
                request,
                "auth.login_failed",
                email_hash,
                config,
            )
            raise HTTPException(status_code=401, detail="Invalid email or password")

        updated = retry_update(
            state_repository,
            f"user:{email_hash}",
            lambda value: {**value, "failed_attempts": 0, "locked_until": None},
        )
        if updated is None:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        append_audit(
            state_repository,
            request,
            "auth.login_succeeded",
            updated["id"],
            config,
        )
        establish_session(state_repository, updated, response, config)
        return {
            "user": public_user(updated),
            "force_password_reset": updated.get("force_password_reset", False),
        }

    @app.get("/api/auth/session")
    def get_current_session(request: Request) -> dict[str, Any]:
        session, user = authenticated(request, state_repository, config)
        return {
            "user": public_user(user),
            "force_password_reset": user.get("force_password_reset", False),
            "expires_at": session["expires_at"],
        }

    def accessible_favorites(user: dict[str, Any], ids: list[str]) -> list[dict[str, str]]:
        if not ids:
            return []
        clusters = {
            cluster["id"].casefold(): {"id": cluster["id"], "name": cluster["name"]}
            for cluster in monitoring_store.read_summary().get("clusters", [])
            if can_access_cluster(user, cluster["id"])
        }
        keys = dict.fromkeys(id_.casefold() for id_ in ids)
        return [clusters[item] for item in keys if item in clusters]

    @app.get("/api/preferences")
    def get_dashboard_preferences(request: Request) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        saved = state_repository.get(f"preferences:{user['id']}")
        state = saved[0] if saved else {}
        return {
            "revision": state.get("revision"),
            "favorites": accessible_favorites(user, state.get("favorite_cluster_ids", [])),
            "views": state.get("views", []),
        }

    @app.put("/api/preferences")
    def save_dashboard_preferences(
        body: DashboardPreferencesBody, request: Request,
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        key = f"preferences:{user['id']}"
        previous = state_repository.get(key)
        revision = str(body.revision) if body.revision else None
        conflict = "Preferences changed. Reload and try again."
        if revision != (previous[0]["revision"] if previous else None):
            raise HTTPException(status_code=409, detail=conflict)
        favorites = accessible_favorites(user, body.favorite_cluster_ids)
        if len(favorites) != len({id_.casefold() for id_ in body.favorite_cluster_ids}):
            raise HTTPException(status_code=422, detail="A favorite cluster is no longer available")
        if len({view.name.casefold() for view in body.views}) != len(body.views):
            raise HTTPException(status_code=422, detail="Saved view names must be unique")
        updated = {
            "revision": str(uuid.uuid4()),
            "favorite_cluster_ids": [cluster["id"] for cluster in favorites],
            "views": [view.model_dump() for view in body.views],
        }
        if len(json.dumps(updated, separators=(",", ":")).encode("utf-16-le")) > 60_000:
            raise HTTPException(status_code=422, detail="Dashboard preferences are too large")
        saved = (
            state_repository.compare_and_swap(key, updated, previous[1])
            if previous else state_repository.create(key, updated)
        )
        if not saved:
            raise HTTPException(status_code=409, detail=conflict)
        return {"revision": updated["revision"], "favorites": favorites, "views": updated["views"]}

    @app.get("/api/admin/entra")
    def entra_settings(request: Request) -> dict[str, Any]:
        local_platform_admin(request)
        saved = state_repository.get(ENTRA_KEY) if entra_tenant and entra_origin else None
        record = saved[0] if saved else {}
        provider = None
        expires_at = None
        if not entra_tenant or not entra_origin:
            status = "unavailable"
        elif record.get("status") == "enabled":
            if entra_matches_deployment(record):
                status = "enabled"
                provider = record
            else:
                status = "configuration_changed"
        elif record.get("status") == "pending" and entra_matches_deployment(record):
            expires_at = record["expires_at"]
            status = "awaiting_installer" if parse_datetime(expires_at) > utc_now() else "expired"
        else:
            status = "not_configured"
        return {
            "available": bool(entra_origin and entra_tenant),
            "enabled": provider is not None,
            "tenant_id": entra_tenant,
            "setup_status": status,
            "setup_origin": entra_origin,
            "installer_expires_at": expires_at,
            "group_ids": provider["group_ids"] if provider else {},
            "cluster_permissions": provider["cluster_permissions"] if provider else [],
        }

    @app.post("/api/admin/entra/installer")
    def download_entra_installer(request: Request) -> Response:
        actor = local_platform_admin(request)
        if not entra_origin or not entra_tenant:
            raise HTTPException(status_code=503, detail="Entra setup requires an Azure deployment")
        previous = state_repository.get(ENTRA_KEY)
        if previous and previous[0]["status"] == "enabled":
            raise HTTPException(
                status_code=409, detail="Disable Entra before creating an installer"
            )
        ticket = secrets.token_urlsafe(32)
        resource_key = (previous[0].get("resource_key") if previous else None) or uuid.uuid4().hex
        source = Path(__file__).with_name("entra_installer.py").read_text(encoding="utf-8")
        install_config = {
            "tenant_id": entra_tenant, "origin": entra_origin, "ticket": ticket,
            "roles": ENTRA_ROLES, "resource_key": resource_key,
        }
        write_entra_settings(previous, {
            "status": "pending", "ticket_hash": digest(ticket), "initiator_id": actor["id"],
            "resource_key": resource_key, "tenant_id": entra_tenant, "origin": entra_origin,
            "expires_at": isoformat(utc_now() + timedelta(minutes=45)),
        })
        append_audit(state_repository, request, "entra.setup_requested", actor["id"], config)
        return Response(
            f"{source}\n\nrun_installer({install_config!r})\n",
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="localops-entra-setup.py"'},
        )

    def authorized_installer(
        request: Request, authorization: str,
    ) -> tuple[dict[str, Any], str | int]:
        enforce_rate_limit(state_repository, "entra-setup-ip", client_ip(request, config))
        previous = state_repository.get(ENTRA_KEY)
        pending = previous[0] if previous else {}
        ticket = authorization.removeprefix("Bearer ")
        if (
            not previous or not entra_origin or not entra_tenant
            or pending.get("status") != "pending"
            or pending.get("tenant_id") != entra_tenant or pending.get("origin") != entra_origin
            or not authorization.startswith("Bearer ")
            or not hmac.compare_digest(digest(ticket), pending["ticket_hash"])
            or parse_datetime(pending["expires_at"]) <= utc_now()
        ):
            raise HTTPException(status_code=403, detail="Invalid or expired Entra installer")
        actor = state_repository.get(f"user:{pending['initiator_id']}")
        if not actor or not is_active_platform_admin(actor[0]):
            raise HTTPException(status_code=403, detail="Installer authorization no longer active")
        return previous

    @app.post("/api/entra/setup/verify")
    def verify_entra_setup(
        request: Request, authorization: str = Header(default="", max_length=256),
    ) -> dict[str, bool]:
        authorized_installer(request, authorization)
        return {"authorized": True}

    @app.post("/api/entra/setup/complete")
    def complete_entra_setup(
        body: EntraSetupBody, request: Request,
        authorization: str = Header(default="", max_length=256),
    ) -> dict[str, bool]:
        previous = authorized_installer(request, authorization)
        pending = previous[0]
        if (
            set(body.group_ids) != set(ENTRA_ROLES)
            or len(set(body.group_ids.values())) != len(ENTRA_ROLES)
        ):
            raise HTTPException(status_code=422, detail="Expected a distinct group for each role")
        write_entra_settings(previous, {
            "status": "enabled", "tenant_id": entra_tenant, "origin": entra_origin,
            "client_id": str(body.client_id), "generation": uuid.uuid4().hex,
            "resource_key": pending["resource_key"],
            "group_ids": {role: str(group) for role, group in body.group_ids.items()},
            "cluster_permissions": [],
        })
        append_audit(
            state_repository, request, "entra.enabled", str(body.client_id), config,
            actor_id=pending["initiator_id"],
        )
        return {"enabled": True}

    @app.put("/api/admin/entra/scopes")
    def set_entra_scopes(body: EntraScopesBody, request: Request) -> dict[str, list[str]]:
        actor = local_platform_admin(request)
        previous = state_repository.get(ENTRA_KEY)
        if not previous or previous[0]["status"] != "enabled":
            raise HTTPException(status_code=409, detail="Entra is not configured")
        known_ids = {
            cluster["id"].casefold(): cluster["id"]
            for cluster in monitoring_store.read_summary().get("clusters", [])
        }
        try:
            scopes = sorted({known_ids[item.casefold()] for item in body.cluster_permissions})
        except KeyError as error:
            raise HTTPException(status_code=422, detail="Unknown cluster grant") from error
        if sum(len(scope.encode("utf-16-le")) + 8 for scope in scopes) > 60_000:
            raise HTTPException(status_code=422, detail="Entra cluster grant list is too large")
        write_entra_settings(previous, {**previous[0], "cluster_permissions": scopes})
        append_audit(state_repository, request, "entra.scopes_changed", actor["id"], config)
        return {"cluster_permissions": scopes}

    @app.delete("/api/admin/entra")
    def disable_entra(request: Request) -> dict[str, bool]:
        actor = local_platform_admin(request)
        previous = state_repository.get(ENTRA_KEY)
        write_entra_settings(previous, {
            "status": "disabled",
            "resource_key": previous[0].get("resource_key") if previous else None,
        })
        append_audit(state_repository, request, "entra.disabled", actor["id"], config)
        return {"enabled": False}

    @app.post("/api/auth/entra/start")
    def begin_entra_login(request: Request, response: Response) -> dict[str, str]:
        check_request_origin(request, config)
        validate_csrf(request, request.headers.get("x-csrf-token"), config)
        enforce_rate_limit(state_repository, "entra-login-ip", client_ip(request, config))
        provider = active_entra()
        if not provider:
            raise HTTPException(status_code=404, detail="Entra login is not enabled")
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        if not state_repository.create(f"entra-login:{digest(state)}", {
            "nonce": nonce, "generation": provider["generation"],
            "expires_at": isoformat(utc_now() + timedelta(minutes=5)),
        }):
            raise HTTPException(status_code=503, detail="Unable to start Entra login")
        response.set_cookie(
            entra_login_cookie(config), state, secure=config.secure_cookies, httponly=True,
            samesite="lax", path="/", max_age=300,
        )
        return {
            "tenant_id": provider["tenant_id"], "client_id": provider["client_id"],
            "redirect_uri": f"{provider['origin']}/entra/callback", "state": state, "nonce": nonce,
        }

    @app.post("/api/auth/entra/finish")
    def finish_entra_login(body: EntraLoginBody, request: Request, response: Response) -> None:
        check_request_origin(request, config)
        validate_csrf(request, request.headers.get("x-csrf-token"), config)
        enforce_rate_limit(state_repository, "entra-finish-ip", client_ip(request, config))
        provider = active_entra()
        cookie = request.cookies.get(entra_login_cookie(config), "")
        key = f"entra-login:{digest(body.state)}"
        challenge = state_repository.get(key) if cookie == body.state else None
        if (
            not provider or not challenge or challenge[0].get("consumed")
            or challenge[0]["generation"] != provider["generation"]
            or parse_datetime(challenge[0]["expires_at"]) <= utc_now()
            or not state_repository.compare_and_swap(key, {"consumed": True}, challenge[1])
        ):
            raise HTTPException(status_code=401, detail="Entra sign-in expired. Start again.")
        state_repository.delete(key)
        try:
            user, expires = validate_identity(
                body.id_token, provider["tenant_id"], provider["client_id"], challenge[0]["nonce"],
            )
        except PermissionError as error:
            raise HTTPException(
                status_code=403, detail="No dashboard role assigned in Entra"
            ) from error
        except jwt.PyJWKClientConnectionError as error:
            raise HTTPException(status_code=503, detail="Entra signing keys unavailable") from error
        except (jwt.PyJWTError, ValueError) as error:
            raise HTTPException(status_code=401, detail="Entra token validation failed") from error
        previous_token = request.cookies.get(session_cookie_name(config))
        if previous_token:
            state_repository.delete(f"session:{digest(previous_token)}")
        ttl = min(3600, expires - int(utc_now().timestamp()))
        if ttl <= 0:
            raise HTTPException(status_code=401, detail="Entra sign-in expired. Start again.")
        establish_session(
            state_repository, user, response, config, max_age=ttl,
            session_data={"entra_user": user, "entra_generation": provider["generation"]},
        )
        response.delete_cookie(
            entra_login_cookie(config), secure=config.secure_cookies, httponly=True, path="/",
        )
        append_audit(state_repository, request, "auth.entra_login_succeeded", user["id"], config)

    @app.post("/api/auth/logout")
    def logout(
        request: Request,
        response: Response,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, bool]:
        session, user = authenticated(request, state_repository, config)
        validate_csrf(request, csrf_header, config, session)
        token = request.cookies.get(session_cookie_name(config))
        if token:
            state_repository.delete(f"session:{digest(token)}")
        append_audit(state_repository, request, "auth.logout", user["id"], config)
        response.delete_cookie(
            session_cookie_name(config),
            secure=config.secure_cookies,
            httponly=True,
            samesite="lax",
            path="/",
        )
        response.delete_cookie(
            csrf_cookie_name(config),
            secure=config.secure_cookies,
            samesite="lax",
            path="/",
        )
        return {"logged_out": True}

    @app.post("/api/auth/reset-password")
    def reset_password(
        body: ResetPasswordBody,
        request: Request,
        response: Response,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, bool]:
        check_request_origin(request, config)
        validate_csrf(request, csrf_header, config)
        enforce_rate_limit(state_repository, "reset-ip", client_ip(request, config))
        reset_key = f"reset:{digest(body.token)}"
        reset_record = state_repository.get(reset_key)
        if not reset_record:
            raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
        reset, _ = reset_record
        if parse_datetime(reset["expires_at"]) <= utc_now():
            state_repository.delete(reset_key)
            raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
        try:
            password_hash = hash_password(body.new_password)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        user_record = state_repository.get(f"user:{reset['user_id']}")
        if not user_record:
            state_repository.delete(reset_key)
            raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
        user, version = user_record
        user.update(
            password_hash=password_hash,
            force_password_reset=False,
            failed_attempts=0,
            locked_until=None,
        )
        if not state_repository.compare_and_swap(f"user:{reset['user_id']}", user, version):
            raise HTTPException(
                status_code=409,
                detail="Account changed during reset. Request a new reset token.",
            )
        state_repository.delete(reset_key)
        revoke_sessions(state_repository, reset["user_id"])
        append_audit(
            state_repository,
            request,
            "auth.password_reset",
            reset["user_id"],
            config,
        )
        response.delete_cookie(
            session_cookie_name(config),
            secure=config.secure_cookies,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"password_updated": True}

    @app.get("/api/collection-version")
    def collection_version(request: Request) -> dict[str, str | None]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        return {"generated_at": monitoring_store.read_summary().get("generated_at")}

    @app.get("/api/dashboard")
    def dashboard(
        request: Request,
        subscription: str | None = None,
        resource_group: str | None = None,
        cluster: str | None = None,
        health: str | None = None,
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        summary = monitoring_store.read_summary()
        clusters = [
            item
            for item in summary.get("clusters", [])
            if can_access_cluster(user, item.get("id", ""))
        ]
        if subscription:
            clusters = [item for item in clusters if item.get("subscription_id") == subscription]
        if resource_group:
            clusters = [
                item
                for item in clusters
                if (item.get("resource_group") or "").casefold() == resource_group.casefold()
            ]
        if cluster:
            clusters = [item for item in clusters if cluster.casefold() in item["name"].casefold()]
        if health:
            clusters = [
                item
                for item in clusters
                if (
                    cluster_monitoring_state(item, config.collector_interval_minutes)
                    == health.casefold()
                )
                or item.get("health_status", "unknown").casefold() == health.casefold()
            ]
        clusters = with_live_cluster_status(clusters)
        clusters = [with_storage_metrics(item) for item in clusters]
        storage_clusters = [
            item
            for item in clusters
            if type(item.get("total_storage_bytes")) in (int, float)
            and type(item.get("used_storage_bytes")) in (int, float)
            and item["total_storage_bytes"] >= item["used_storage_bytes"] >= 0
        ]
        total_storage_bytes = sum_available(
            item.get("total_storage_bytes") for item in storage_clusters
        )
        used_storage_bytes = sum_available(
            item.get("used_storage_bytes") for item in storage_clusters
        )
        storage_used_percent = storage_percent(used_storage_bytes, total_storage_bytes)
        thresholds = read_monitoring_settings(state_repository)
        known_update_states = [
            item.get("update_status")
            for item in clusters
            if item.get("update_status") in {"available", "up_to_date"}
        ]
        uptimes = [
            node["uptime_seconds"]
            for item in clusters
            for node in item.get("nodes") or []
            if isinstance(node.get("uptime_seconds"), (int, float))
        ]
        health_counts = {
            status: sum(
                item.get("health_status", "unknown").casefold() == status for item in clusters
            )
            for status in ("healthy", "warning", "critical", "unknown")
        }
        vm_counts = []
        for item in clusters:
            vm_count = item.get("vm_count")
            if item.get("vm_inventory_status") == "available":
                virtual_machines = item.get("virtual_machines")
                vm_count = len(virtual_machines) if isinstance(virtual_machines, list) else None
            vm_counts.append(vm_count)
        metric_coverage = {
            "expected_clusters": len(clusters),
            "vm_inventory_clusters": sum(
                type(value) in (int, float) for value in vm_counts
            ),
            "vm_state_clusters": sum(
                type(item.get("running_vm_count")) in (int, float)
                and type(item.get("stopped_vm_count")) in (int, float)
                for item in clusters
            ),
            "storage_clusters": len(storage_clusters),
            "event_clusters": sum(
                type(item.get("active_errors")) in (int, float)
                or type(item.get("active_warnings")) in (int, float)
                for item in clusters
            ),
        }
        return {
            "generated_at": summary.get("generated_at"),
            "last_successful_collection": summary.get("last_successful_collection"),
            "collection_interval_minutes": config.collector_interval_minutes,
            "update_collection_interval_hours": config.update_collection_interval_hours,
            "collection_failures": [
                failure
                for failure in summary.get("collection_failures", [])
                if can_access_cluster(user, failure.get("cluster_id", ""))
            ],
            "total_clusters": len(clusters),
            "health_counts": health_counts,
            "stale_clusters": sum(
                cluster_monitoring_state(item, config.collector_interval_minutes) == "stale"
                for item in clusters
            ),
            "total_vms": sum_available(vm_counts),
            "running_vms": sum_available(item.get("running_vm_count") for item in clusters),
            "stopped_vms": sum_available(item.get("stopped_vm_count") for item in clusters),
            "total_storage_bytes": total_storage_bytes,
            "used_storage_bytes": used_storage_bytes,
            "storage_used_percent": storage_used_percent,
            "metric_coverage": metric_coverage,
            "storage_thresholds": {
                "storage_warning_percent": thresholds["storage_warning_percent"],
                "storage_critical_percent": thresholds["storage_critical_percent"],
            },
            "active_errors": sum_available(item.get("active_errors") for item in clusters),
            "active_warnings": sum_available(item.get("active_warnings") for item in clusters),
            "updates_available": (
                sum(state == "available" for state in known_update_states)
                if clusters and len(known_update_states) == len(clusters)
                else None
            ),
            "average_uptime_seconds": sum(uptimes) / len(uptimes) if uptimes else None,
            "clusters": clusters,
        }

    def authorized_cluster(request: Request, cluster_id: str) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        if not can_access_cluster(user, cluster_id):
            raise HTTPException(status_code=404, detail="Cluster not found")
        summary = monitoring_store.read_summary()
        for item in summary.get("clusters", []):
            if str(item.get("id", "")).casefold() == cluster_id.casefold():
                return item
        raise HTTPException(status_code=404, detail="Cluster not found")

    @app.get("/api/cluster")
    def cluster_details(request: Request, cluster_id: str = Query(min_length=1)) -> dict[str, Any]:
        cluster = authorized_cluster(request, cluster_id)
        return with_storage_metrics(with_live_cluster_status([cluster])[0])

    @app.get("/api/cluster/vm-changes")
    def vm_inventory_changes(
        request: Request,
        cluster_id: str = Query(min_length=1),
        days: Literal["1", "30"] = "1",
    ) -> dict[str, Any]:
        cluster = authorized_cluster(request, cluster_id)
        try:
            history = monitoring_store.read_vm_inventory_history(cluster["id"])
        except (AzureSdkError, HistoryUnavailable, OSError, ValueError) as error:
            logger.warning("VM inventory history unavailable: %s", error.__class__.__name__)
            raise HTTPException(
                status_code=503, detail="VM inventory history is unavailable",
            ) from error
        now = utc_now()
        cutoff = now - min(timedelta(days=int(days)), VM_HISTORY_RETENTION)
        changes = [
            change for change in reversed(history["changes"])
            if parse_datetime(change["observed_at"]) >= cutoff
        ] if history else []
        checked_at = cluster.get("vm_inventory_checked_at")
        stale_after = timedelta(minutes=2 * config.collector_interval_minutes)
        return {
            "started_at": history["started_at"] if history else None,
            "checked_at": checked_at,
            "stale": cluster.get("vm_inventory_status") != "available"
            or cluster.get("vm_history_status") == "collection_failed"
            or not checked_at or now - parse_datetime(checked_at) > stale_after,
            "changes": changes[:100],
            "truncated": len(changes) > 100,
        }

    def analysis_history(
        cluster_id: str, end: datetime, metric_names: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        try:
            return monitoring_store.query_history(
                cluster_id, end - ANALYSIS_WINDOW, end, metric_names,
            )
        except (AzureSdkError, HistoryUnavailable, OSError, ValueError) as error:
            logger.warning("Cluster analysis history unavailable: %s", error.__class__.__name__)
            raise HTTPException(status_code=503, detail="Metric history is unavailable") from error

    @app.get("/api/cluster/vm-top")
    def vm_top_consumers(request: Request, cluster_id: str = Query(min_length=1)) -> dict[str, Any]:
        cluster = authorized_cluster(request, cluster_id)
        end = utc_now()
        machines = cluster.get("virtual_machines") or []
        rows = analysis_history(cluster["id"], end, tuple(VM_RANK_METRICS)) if machines else []
        return {
            "inventory_status": cluster.get("vm_inventory_status", "unavailable"),
            "start": end - ANALYSIS_WINDOW,
            "end": end,
            **rank_vm_resources(machines, rows),
        }

    @app.get("/api/cluster/node-failure")
    def node_failure_scenarios(
        request: Request, cluster_id: str = Query(min_length=1),
    ) -> dict[str, Any]:
        cluster = authorized_cluster(request, cluster_id)
        now = utc_now()
        capacities = active_node_capacities(cluster, now)
        rows = analysis_history(cluster["id"], now, tuple(NODE_METRICS)) if capacities else []
        return estimate_node_failure(capacities, rows, now, config.collector_interval_minutes)

    @app.post("/api/cluster/refresh")
    def refresh_cluster(
        request: Request,
        cluster_id: str = Query(min_length=1),
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, str]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Operations Admin")
        require_usable_account(actor)
        validate_csrf(request, csrf_header, config)
        if not can_access_cluster(actor, cluster_id):
            raise HTTPException(status_code=404, detail="Cluster not found")
        if monitoring_store.endpoint is None:
            raise HTTPException(status_code=503, detail="Cluster refresh requires blob storage")

        try:
            with CollectorLease(monitoring_store) as lease:
                summary = monitoring_store.read_summary()
                cluster = next(
                    (
                        item for item in summary.get("clusters", [])
                        if str(item.get("id", "")).casefold() == cluster_id.casefold()
                    ),
                    None,
                )
                if cluster is None:
                    raise HTTPException(status_code=404, detail="Cluster not found")

                resource_id = cluster["id"]
                collected_at = isoformat(utc_now())
                with cluster_arm_client() as client:
                    updates = collect_cluster_updates(client, resource_id, collected_at)
                cluster.update(updates)
                summary["update_collection_failures"] = [
                    failure for failure in summary.get("update_collection_failures", [])
                    if failure.get("cluster_id", "").casefold() != resource_id.casefold()
                ]
                lease.ensure_owned()
                monitoring_store.write_summary(summary)
        except CollectorAlreadyRunning as error:
            raise HTTPException(
                status_code=409, detail="A collection or refresh is in progress. Try again shortly."
            ) from error
        except (AzureSdkError, OSError, RuntimeError, ValueError) as error:
            code = update_collection_error_code(error)
            logger.warning("Manual cluster refresh failed for %s: %s", cluster_id, code)
            raise HTTPException(
                status_code=502, detail=f"Cluster refresh failed ({code})."
            ) from error

        append_audit(
            state_repository, request, "cluster.refreshed", resource_id, config,
            actor_id=actor["id"],
        )
        return {"updates_collected_at": collected_at}

    @app.get("/api/history")
    def cluster_history(
        request: Request,
        cluster_id: Annotated[str, Query(min_length=1)],
        start: Annotated[datetime, Query()],
        end: Annotated[datetime, Query()],
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        if not can_access_cluster(user, cluster_id):
            raise HTTPException(status_code=404, detail="Cluster not found")
        try:
            records = monitoring_store.query_history(cluster_id, start, end)
        except HistoryUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "cluster_id": cluster_id,
            "start": start.astimezone(UTC),
            "end": end.astimezone(UTC),
            "records": records,
        }

    @app.get("/api/alerts")
    def monitor_alerts(
        request: Request,
        start: datetime,
        end: datetime,
        cluster_id: str | None = Query(default=None, min_length=1),
        condition: AlertCondition = "Fired",
        severity: AlertSeverity = "all",
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise HTTPException(status_code=422, detail="A valid timezone-aware range is required")
        if end - start > timedelta(days=365):
            raise HTTPException(status_code=422, detail="Alert queries are limited to 365 days")
        clusters: dict[str, str] = {}
        for item in monitoring_store.read_summary().get("clusters", []):
            item_id = item.get("id")
            if (
                not isinstance(item_id, str)
                or not can_access_cluster(user, item_id)
                or (cluster_id is not None and item_id.casefold() != cluster_id.casefold())
            ):
                continue
            cluster_name = item.get("name") or item_id
            clusters[item_id] = cluster_name
            for node_id in item.get("arc_node_resource_ids", []):
                if isinstance(node_id, str):
                    clusters[node_id] = cluster_name
            for vm in item.get("virtual_machines") or []:
                if isinstance(vm, dict) and isinstance(vm.get("id"), str):
                    clusters[vm["id"]] = cluster_name
        if cluster_id and not clusters:
            raise HTTPException(status_code=404, detail="Cluster not found")
        if not config.subscriptions:
            raise HTTPException(status_code=503, detail="No monitoring subscriptions configured")
        if not clusters:
            return {"status": "no_clusters", "alerts": [], "truncated": False}
        try:
            alerts, truncated = query_cluster_alerts(
                config.subscriptions, clusters, start, end, condition, severity
            )
        except AzureSdkError as error:
            code = update_collection_error_code(error)
            logger.warning("Azure Monitor alerts query failed: %s", code)
            detail = (
                "The application identity cannot read Azure Monitor alerts"
                if code == "PermissionDenied" else "Could not read Azure Monitor alerts"
            )
            raise HTTPException(status_code=502, detail=detail) from error
        return {"status": "available", "alerts": alerts, "truncated": truncated}

    @app.get("/api/events")
    def event_history(
        request: Request,
        start: datetime | None = None,
        end: datetime | None = None,
        cluster_id: str | None = Query(default=None, min_length=1),
        severity: str = "all",
        limit: int = Query(default=250, ge=1, le=500),
        include_daily: bool = False,
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)

        if severity not in {"all", "critical", "error", "warning"}:
            raise HTTPException(status_code=422, detail="Invalid event severity")
        if start is None and end is None:
            end = utc_now()
            start = end - timedelta(hours=24)
        elif start is None or end is None:
            raise HTTPException(status_code=422, detail="Both start and end are required")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise HTTPException(
                status_code=422,
                detail="A valid timezone-aware event date range is required",
            )
        if end - start > timedelta(days=365):
            raise HTTPException(
                status_code=422,
                detail="Event queries are limited to 365 days",
            )

        summary = monitoring_store.read_summary()
        clusters = [
            item
            for item in summary.get("clusters", [])
            if can_access_cluster(user, item.get("id", ""))
        ]
        if cluster_id:
            clusters = [
                item
                for item in clusters
                if str(item.get("id", "")).casefold() == cluster_id.casefold()
            ]
            if not clusters:
                raise HTTPException(status_code=404, detail="Cluster not found")
        if not clusters:
            return {
                "status": "no_clusters",
                "source": "Log Analytics Event table",
                "queried_at": None,
                "start": start.astimezone(UTC),
                "end": end.astimezone(UTC),
                "events": [],
                "warnings": [],
                "reason": "No accessible clusters are available",
            }
        if not config.log_analytics_workspaces:
            return {
                "status": "unconfigured",
                "source": "Log Analytics Event table",
                "queried_at": None,
                "start": start.astimezone(UTC),
                "end": end.astimezone(UTC),
                "events": [],
                "warnings": [],
                "reason": "No Log Analytics workspaces are configured",
            }

        resource_id_to_cluster: dict[str, str] = {}
        visible_resource_ids: dict[str, str] = {}
        for item in clusters:
            cluster_resource_id = str(item["id"])
            resource_id_to_cluster[cluster_resource_id.casefold()] = cluster_resource_id
            visible_resource_ids.setdefault(cluster_resource_id.casefold(), cluster_resource_id)
            for node_resource_id in item.get("arc_node_resource_ids") or []:
                if isinstance(node_resource_id, str):
                    resource_id_to_cluster[node_resource_id.casefold()] = cluster_resource_id
                    visible_resource_ids.setdefault(
                        node_resource_id.casefold(),
                        node_resource_id,
                    )
        cluster_names = {
            str(item["id"]).casefold(): str(item.get("name") or item["id"]) for item in clusters
        }
        selected_levels = {
            "critical": ["Critical"],
            "error": ["Error"],
            "warning": ["Warning"],
        }.get(severity)
        factory = app.state.logs_query_client_factory
        credential = None
        if factory is None:
            from azure.identity import DefaultAzureCredential
            from azure.monitor.query import LogsQueryClient

            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
            logs_client = LogsQueryClient(credential)
        else:
            logs_client = factory()

        rows: list[dict[str, Any]] = []
        query_failures: list[str] = []
        successful_workspaces = 0
        daily_rows: list[dict[str, Any]] = []
        daily_failures = 0
        daily_successes = 0
        try:
            for workspace in config.log_analytics_workspaces:
                try:
                    rows.extend(
                        query_health_events(
                            logs_client,
                            workspace.workspace_id,
                            list(visible_resource_ids.values()),
                            start,
                            end,
                            limit,
                            selected_levels,
                        )
                    )
                    successful_workspaces += 1
                except (EventQueryError, AzureSdkError) as error:
                    logger.warning(
                        "Log Analytics event query failed for configured workspace",
                        extra={"workspace_id": workspace.workspace_id, "error": str(error)},
                    )
                    query_failures.append("A configured workspace query failed")
                if include_daily:
                    try:
                        daily_rows.extend(
                            query_daily_health_events(
                                logs_client, workspace.workspace_id,
                                list(visible_resource_ids.values()), start, end,
                            )
                        )
                        daily_successes += 1
                    except (EventQueryError, AzureSdkError) as error:
                        logger.warning(
                            "Log Analytics daily event query failed for configured workspace",
                            extra={"workspace_id": workspace.workspace_id, "error": str(error)},
                        )
                        daily_failures += 1
        finally:
            logs_client.close()
            if credential is not None:
                credential.close()

        if successful_workspaces == 0:
            raise HTTPException(
                status_code=502,
                detail="Event history could not be queried from configured workspaces",
            )

        events_by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            source_resource_id = row.get("_ResourceId")
            cluster_resource_id = (
                resource_id_to_cluster.get(source_resource_id.casefold())
                if isinstance(source_resource_id, str)
                else None
            )
            if cluster_resource_id is None:
                continue
            normalized = normalize_event(
                row,
                cluster_names.get(cluster_resource_id.casefold()),
                cluster_resource_id,
            )
            if normalized is None:
                continue
            existing = events_by_id.get(normalized["id"])
            if existing is None:
                events_by_id[normalized["id"]] = normalized
                continue
            existing["first_seen"] = min(existing["first_seen"], normalized["first_seen"])
            existing["last_seen"] = max(existing["last_seen"], normalized["last_seen"])
            existing["timestamp"] = existing["last_seen"]
            existing["occurrence_count"] = max(
                existing["occurrence_count"],
                normalized["occurrence_count"],
            )

        events = sorted(
            events_by_id.values(),
            key=lambda item: item["last_seen"],
            reverse=True,
        )[:limit]
        daily_counts: dict[str, dict[str, Any]] = {}
        for row in daily_rows:
            resource_id = row.get("_ResourceId")
            severity_value = row.get("severity")
            count = row.get("count")
            if (
                not isinstance(resource_id, str)
                or resource_id.casefold() not in resource_id_to_cluster
                or severity_value not in {"critical", "error", "warning"}
                or type(count) is not int
                or count < 0
            ):
                raise HTTPException(status_code=502, detail="Invalid daily event query result")
            try:
                raw_day = row["day"]
                day = (
                    raw_day.astimezone(UTC)
                    if isinstance(raw_day, datetime) and raw_day.tzinfo is not None
                    else parse_datetime(raw_day) if isinstance(raw_day, str)
                    else None
                )
                if day is None:
                    raise ValueError("Invalid day")
                day = day.date().isoformat()
            except (KeyError, TypeError, ValueError):
                raise HTTPException(
                    status_code=502, detail="Invalid daily event query result"
                ) from None
            point = daily_counts.setdefault(
                day, {"day": day, "critical": 0, "error": 0, "warning": 0}
            )
            point[severity_value] += count
        return {
            "status": "partial" if query_failures else ("available" if events else "empty"),
            "source": "Log Analytics Event table",
            "queried_at": utc_now(),
            "start": start.astimezone(UTC),
            "end": end.astimezone(UTC),
            "events": events,
            "warnings": sorted(set(query_failures)),
            "daily": (
                {
                    "status": (
                        "unavailable" if not daily_successes
                        else "partial" if daily_failures
                        else "available"
                    ),
                    "points": sorted(daily_counts.values(), key=lambda item: item["day"]),
                }
                if include_daily else None
            ),
            "reason": (
                "No matching events were found in configured workspaces; results follow "
                "workspace retention and ingestion delay"
                if not events
                else None
            ),
        }

    @app.get("/api/storage/history")
    def storage_history(
        request: Request,
        start: datetime | None = None,
        end: datetime | None = None,
        cluster_id: str | None = Query(default=None, min_length=1),
    ) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_usable_account(user)
        if start is None and end is None:
            end = utc_now()
            start = end - timedelta(hours=24)
        elif start is None or end is None:
            raise HTTPException(status_code=422, detail="Both start and end are required")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise HTTPException(
                status_code=422,
                detail="A valid timezone-aware storage date range is required",
            )
        if end - start > timedelta(days=365):
            raise HTTPException(
                status_code=422,
                detail="Storage history requests are limited to 365 days",
            )

        summary = monitoring_store.read_summary()
        clusters = [
            item
            for item in summary.get("clusters", [])
            if can_access_cluster(user, item.get("id", ""))
        ]
        if cluster_id:
            clusters = [
                item
                for item in clusters
                if str(item.get("id", "")).casefold() == cluster_id.casefold()
            ]
            if not clusters:
                raise HTTPException(status_code=404, detail="Cluster not found")
        if not clusters:
            return {
                "status": "no_clusters",
                "source": "Azure Monitor Metrics",
                "queried_at": None,
                "start": start.astimezone(UTC),
                "end": end.astimezone(UTC),
                "expected_clusters": 0,
                "clusters": [],
                "points": [],
                "warnings": [],
                "reason": "No accessible clusters are available",
            }

        cluster_series = []
        query_failures = []
        for cluster in clusters:
            selected_cluster_id = str(cluster["id"])
            try:
                rows = monitoring_store.query_history(
                    selected_cluster_id,
                    start,
                    end,
                    metric_names=STORAGE_HISTORY_METRICS,
                )
            except HistoryUnavailable as error:
                raise HTTPException(status_code=503, detail=str(error)) from error
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            except AzureSdkError as error:
                logger.warning(
                    "Storage history query failed for an authorized cluster",
                    extra={"cluster_id": selected_cluster_id, "error": str(error)},
                )
                query_failures.append(selected_cluster_id)
                rows = []
            cluster_series.append(
                {
                    "cluster_id": selected_cluster_id,
                    "cluster_name": str(cluster.get("name") or selected_cluster_id),
                    "points": build_storage_history(
                        selected_cluster_id,
                        str(cluster.get("name") or selected_cluster_id),
                        rows,
                    ),
                }
            )
        if query_failures and len(query_failures) == len(clusters):
            raise HTTPException(
                status_code=502,
                detail="Storage history could not be queried for any accessible cluster",
            )

        points_by_timestamp: dict[str, dict[str, dict[str, Any]]] = {}
        for series in cluster_series:
            for point in series["points"]:
                points_by_timestamp.setdefault(point["timestamp"], {})[series["cluster_id"]] = point

        fleet_points = []
        for timestamp, cluster_points in sorted(points_by_timestamp.items()):
            known_points = [cluster_points.get(str(cluster["id"])) for cluster in clusters]
            complete = len(cluster_points) == len(clusters) and all(
                point is not None
                and point["used_bytes"] is not None
                and point["total_bytes"] is not None
                for point in known_points
            )
            used_bytes = (
                sum(point["used_bytes"] for point in known_points if point is not None)
                if complete
                else None
            )
            total_bytes = (
                sum(point["total_bytes"] for point in known_points if point is not None)
                if complete
                else None
            )
            fleet_points.append(
                {
                    "timestamp": timestamp,
                    "used_bytes": used_bytes,
                    "total_bytes": total_bytes,
                    "used_percent": (
                        round(used_bytes / total_bytes * 100, 1)
                        if complete and total_bytes and used_bytes is not None
                        else None
                    ),
                    "available_clusters": sum(point is not None for point in known_points),
                    "expected_clusters": len(clusters),
                }
            )

        has_values = any(point["used_bytes"] is not None for point in fleet_points)
        has_incomplete_points = any(
            point["available_clusters"] > 0
            and point["available_clusters"] < point["expected_clusters"]
            for point in fleet_points
        )
        warnings = []
        if query_failures:
            warnings.append("Storage data could not be queried for one or more accessible clusters")
        if has_incomplete_points:
            warnings.append("Measurements are missing or not time-aligned across clusters")
        return {
            "status": (
                "partial"
                if query_failures or has_incomplete_points
                else "available"
                if has_values
                else "empty"
            ),
            "source": "Azure Monitor Metrics · Volume Size Total/Available",
            "queried_at": utc_now(),
            "start": start.astimezone(UTC),
            "end": end.astimezone(UTC),
            "expected_clusters": len(clusters),
            "clusters": cluster_series,
            "points": fleet_points,
            "warnings": warnings,
            "reason": (
                "No aligned storage measurements were found in this time range"
                if not has_values
                else None
            ),
        }

    @app.get("/api/admin/users")
    def list_users(request: Request) -> list[dict[str, Any]]:
        _, user = authenticated(request, state_repository, config)
        require_role(user, "Platform Admin")
        return [public_user(item, include_email=True) for item in state_repository.list_users()]

    @app.post("/api/admin/users", status_code=201)
    def create_user(
        body: CreateUserBody,
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        validate_role(body.role)
        try:
            user = new_user(
                body.email,
                body.display_name,
                body.password,
                body.role,
                body.cluster_permissions,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not state_repository.create(f"user:{user['id']}", user):
            raise HTTPException(status_code=409, detail="An account with this email exists")
        append_audit(
            state_repository,
            request,
            "admin.user_created",
            user["id"],
            config,
            actor_id=actor["id"],
        )
        return public_user(user, include_email=True)

    @app.patch("/api/admin/users/{target_user_id}")
    def update_user(
        target_user_id: str,
        body: UpdateUserBody,
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        if body.role is not None:
            validate_role(body.role)
        key = f"user:{target_user_id}"
        stored = state_repository.get(key)
        if not stored:
            raise HTTPException(status_code=404, detail="User not found")
        changes = body.model_dump(exclude_unset=True)
        if not changes:
            return public_user(stored[0], include_email=True)
        for _attempt in range(5):
            stored = state_repository.get(key)
            if not stored:
                raise HTTPException(status_code=404, detail="User not found")
            current, version = stored
            updated = {**current, **changes}
            updated["cluster_permissions"] = sorted(set(updated.get("cluster_permissions", [])))
            if is_active_platform_admin(current) and not is_active_platform_admin(updated):
                other_admins = [
                    user
                    for user in state_repository.list_users()
                    if user.get("id") != current.get("id") and is_active_platform_admin(user)
                ]
                if not other_admins:
                    raise HTTPException(
                        status_code=409,
                        detail="At least one enabled Platform Admin must remain",
                    )
            if state_repository.compare_and_swap(key, updated, version):
                append_audit(
                    state_repository,
                    request,
                    "admin.user_updated",
                    target_user_id,
                    config,
                    actor_id=actor["id"],
                )
                return public_user(updated, include_email=True)
        raise HTTPException(status_code=409, detail="User changed concurrently. Retry the request.")

    @app.post("/api/admin/users/{target_user_id}/reset-password")
    def issue_password_reset(
        target_user_id: str,
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        user_record = state_repository.get(f"user:{target_user_id}")
        if not user_record:
            raise HTTPException(status_code=404, detail="User not found")
        token, record = new_reset_token(target_user_id)
        if not state_repository.create(f"reset:{digest(token)}", record):
            raise HTTPException(status_code=503, detail="Unable to create reset token")
        append_audit(
            state_repository,
            request,
            "admin.password_reset_issued",
            target_user_id,
            config,
            actor_id=actor["id"],
        )
        return {
            "reset_token": token,
            "expires_at": record["expires_at"],
            "delivery": "Copy this token to the user through a verified secure channel.",
        }

    @app.post("/api/admin/users/{target_user_id}/revoke-sessions")
    def revoke_user_sessions(
        target_user_id: str,
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, int]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        if state_repository.get(f"user:{target_user_id}") is None:
            raise HTTPException(status_code=404, detail="User not found")
        revoked = revoke_sessions(state_repository, target_user_id)
        append_audit(
            state_repository,
            request,
            "admin.sessions_revoked",
            target_user_id,
            config,
            actor_id=actor["id"],
        )
        return {"revoked_sessions": revoked}

    @app.get("/api/admin/audit")
    def audit_events(
        request: Request,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        _, user = authenticated(request, state_repository, config)
        require_role(user, "Platform Admin")
        return state_repository.list_audit(limit)

    @app.get("/api/admin/collector")
    def collector_status(request: Request) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_role(user, "Operations Admin")
        summary = monitoring_store.read_summary()
        return {
            "generated_at": summary.get("generated_at"),
            "last_successful_collection": summary.get("last_successful_collection"),
            "update_collection_interval_hours": config.update_collection_interval_hours,
            "manual_collection_available": (
                user["role"] == "Platform Admin" and bool(config.collector_job_resource_id)
            ),
            "collection_failures": [
                failure
                for failure in summary.get("collection_failures", [])
                if can_access_cluster(user, failure.get("cluster_id", ""))
            ],
            "update_collection_failures": [
                failure
                for failure in summary.get("update_collection_failures", [])
                if can_access_cluster(user, failure.get("cluster_id", ""))
            ],
            "configured_subscriptions": len(config.subscriptions),
        }

    @app.post("/api/admin/collector/start", status_code=202)
    def start_collector(
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        require_usable_account(actor)
        validate_csrf(request, csrf_header, config)
        if not config.collector_job_resource_id:
            raise HTTPException(status_code=503, detail="Manual collection is not configured")
        try:
            starter = (
                collector_job_start_client_factory()
                if collector_job_start_client_factory is not None
                else ContainerAppsJobStarter(config.collector_job_resource_id)
            )
            execution = starter.start()
        except (AzureSdkError, ContainerAppsJobStartError, ValueError) as error:
            logger.warning("Collector job start failed: %s", error)
            raise HTTPException(
                status_code=502, detail="Unable to start the collector job"
            ) from error
        append_audit(
            state_repository, request, "collector.started", config.collector_job_resource_id,
            config, actor_id=actor["id"],
        )
        return execution

    @app.get("/api/admin/application-update")
    def application_update(request: Request) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_role(user, "Platform Admin")
        status = application_update_status(state_repository, config.app_version)
        execution = state_repository.get(UPDATE_EXECUTION_KEY)
        execution_status = execution[0] if execution is not None else {}
        return {
            **status,
            "update_job_configured": bool(config.update_job_resource_id),
            "execution": {
                key: execution_status.get(key)
                for key in (
                    "status",
                    "target_version",
                    "requested_at",
                    "completed_at",
                    "error_code",
                    "execution_id",
                    "execution_name",
                )
            },
        }

    @app.post("/api/admin/application-update/check")
    def check_application_update(
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        status = refresh_release_status(state_repository, config.app_version, force=True)
        append_audit(
            state_repository, request, "application.update_checked", actor["id"], config,
            actor_id=actor["id"],
        )
        return status

    @app.post("/api/admin/application-update/start", status_code=202)
    def start_application_update(
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Platform Admin")
        validate_csrf(request, csrf_header, config)
        if not config.update_job_resource_id:
            raise HTTPException(
                status_code=503,
                detail="GitHub release updates are not configured for this deployment",
            )

        release_status = application_update_status(state_repository, config.app_version)
        target_version = release_status.get("latest_version")
        if release_status.get("check_status") != "available" or not isinstance(target_version, str):
            raise HTTPException(
                status_code=409,
                detail="There is no verified newer GitHub release to install",
            )

        request_id = uuid.uuid4().hex
        requested_at = utc_now()
        try:
            claimed = claim_update_execution(
                state_repository,
                request_id,
                actor["id"],
                target_version,
                requested_at,
            )
        except RuntimeError as error:
            raise HTTPException(
                status_code=503,
                detail="Unable to reserve the application update. Retry shortly.",
            ) from error
        if not claimed:
            raise HTTPException(
                status_code=409,
                detail="An application update is already queued or running",
            )

        try:
            factory = app.state.job_start_client_factory
            starter = (
                factory()
                if factory is not None
                else ContainerAppsJobStarter(config.update_job_resource_id)
            )
            execution_result = starter.start()
        except (AzureSdkError, ContainerAppsJobStartError, ValueError) as error:
            logger.error("Application update job start failed: %s", error.__class__.__name__)
            update_execution_if_request(
                state_repository,
                request_id,
                {
                    "status": "failed",
                    "completed_at": isoformat(utc_now()),
                    "error_code": "JobStartFailed",
                },
                only_if_status="starting",
            )
            append_audit(
                state_repository,
                request,
                "application.update_start_failed",
                target_version,
                config,
                actor_id=actor["id"],
            )
            raise HTTPException(
                status_code=502,
                detail="The application update job could not be started",
            ) from error

        queued = update_execution_if_request(
            state_repository,
            request_id,
            {
                "execution_id": execution_result.get("execution_id"),
                "execution_name": execution_result.get("execution_name"),
            },
        )
        append_audit(
            state_repository,
            request,
            "application.update_started",
            target_version,
            config,
            actor_id=actor["id"],
        )
        return {
            "target_version": target_version,
            "execution": {
                key: queued.get(key) if queued else None
                for key in ("status", "requested_at", "execution_id", "execution_name")
            },
        }

    @app.get("/api/admin/monitoring-settings")
    def get_monitoring_settings(request: Request) -> dict[str, Any]:
        _, user = authenticated(request, state_repository, config)
        require_role(user, "Operations Admin")
        return read_monitoring_settings(state_repository)

    @app.put("/api/admin/monitoring-settings")
    def update_monitoring_settings(
        body: MonitoringSettingsBody,
        request: Request,
        csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> dict[str, Any]:
        _, actor = authenticated(request, state_repository, config)
        require_role(actor, "Operations Admin")
        validate_csrf(request, csrf_header, config)
        if body.storage_critical_percent <= body.storage_warning_percent:
            raise HTTPException(
                status_code=422,
                detail="Critical storage threshold must be greater than the warning threshold",
            )

        updated = {
            **body.model_dump(),
            "updated_at": isoformat(utc_now()),
            "updated_by": actor["id"],
        }
        saved = False
        for _attempt in range(5):
            stored = state_repository.get("monitoring:settings")
            if stored is None:
                saved = state_repository.create("monitoring:settings", updated)
            else:
                _, version = stored
                saved = state_repository.compare_and_swap(
                    "monitoring:settings",
                    updated,
                    version,
                )
            if saved:
                break
        if not saved:
            raise HTTPException(
                status_code=409,
                detail="Monitoring settings changed concurrently. Retry the request.",
            )

        append_audit(
            state_repository,
            request,
            "admin.monitoring_settings_updated",
            "monitoring:settings",
            config,
            actor_id=actor["id"],
        )
        return updated

    static_directory = Path(config.static_dir)
    if static_directory.is_dir():
        app.mount(
            "/",
            SpaStaticFiles(directory=static_directory, html=True),
            name="frontend",
        )
    return app


def authenticate_store_request(
    request: Request,
    repository: StateRepository,
    config: Settings,
) -> tuple[dict[str, Any], dict[str, Any]]:
    token = request.cookies.get(session_cookie_name(config))
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    session_key = f"session:{digest(token)}"
    stored_session = repository.get(session_key)
    if not stored_session:
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    session = stored_session[0]
    if parse_datetime(session["expires_at"]) <= utc_now():
        repository.delete(session_key)
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    if "entra_user" in session:
        record = repository.get(ENTRA_KEY) if config.entra_tenant_id else None
        origin = config.public_origin or config.entra_default_origin or ""
        if (
            not record or record[0].get("status") != "enabled"
            or record[0]["generation"] != session.get("entra_generation")
            or record[0]["tenant_id"] != str(uuid.UUID(config.entra_tenant_id or ""))
            or record[0]["origin"] != configured_https_origin(origin)
        ):
            repository.delete(session_key)
            raise HTTPException(status_code=401, detail="Entra session is invalid or expired")
        user = {**session["entra_user"], "cluster_permissions": record[0]["cluster_permissions"]}
        return session, user
    user_record = repository.get(f"user:{session['user_id']}")
    if not user_record or not user_record[0].get("enabled", False):
        repository.delete(session_key)
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    return session, user_record[0]


def authenticated(
    request: Request,
    repository: StateRepository,
    config: Settings,
) -> tuple[dict[str, Any], dict[str, Any]]:
    session, user = authenticate_store_request(request, repository, config)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        check_request_origin(request, config)
        validate_csrf(
            request,
            request.headers.get("x-csrf-token"),
            config,
            session,
        )
    return session, user


def establish_session(
    repository: StateRepository,
    user: dict[str, Any],
    response: Response,
    config: Settings,
    *,
    max_age: int = int(SESSION_TTL.total_seconds()),
    session_data: dict[str, Any] | None = None,
) -> None:
    token, csrf_token, session = create_session(user["id"])
    if session_data:
        session.update(session_data)
        session["expires_at"] = isoformat(utc_now() + timedelta(seconds=max_age))
    if not repository.create(f"session:{digest(token)}", session):
        raise HTTPException(status_code=503, detail="Unable to create session")
    response.set_cookie(
        session_cookie_name(config),
        token,
        httponly=True,
        secure=config.secure_cookies,
        samesite="lax",
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        csrf_cookie_name(config),
        csrf_token,
        httponly=False,
        secure=config.secure_cookies,
        samesite="lax",
        path="/",
        max_age=max_age,
    )


def validate_csrf(
    request: Request,
    header_value: str | None,
    config: Settings,
    session: dict[str, Any] | None = None,
) -> None:
    cookie_value = request.cookies.get(csrf_cookie_name(config))
    if not check_csrf(cookie_value, header_value):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    if session and not hmac.compare_digest(digest(cookie_value or ""), session["csrf_hash"]):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


def check_request_origin(request: Request, config: Settings) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    expected = config.public_origin or str(request.base_url).rstrip("/")
    if origin.rstrip("/") != expected.rstrip("/"):
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")


def client_ip(request: Request, config: Settings) -> str:
    """Resolve the client address without trusting client-supplied forwarding entries.

    Azure Container Apps ingress appends the connecting address to X-Forwarded-For, so
    entries to its left are client-controlled. Private proxy hops are skipped from the right.
    """
    peer = request.client.host if request.client else "unknown"
    if not config.production:
        return peer
    entries = [
        entry.strip()
        for header in request.headers.getlist("x-forwarded-for")
        for entry in header.split(",")
        if entry.strip()
    ]
    rightmost: str | None = None
    for entry in reversed(entries):
        try:
            address = ipaddress.ip_address(entry)
        except ValueError:
            break
        rightmost = rightmost or str(address)
        if address.is_global:
            return str(address)
        if not (address.is_private or address.is_loopback or address.is_link_local):
            break
    return rightmost or peer


def enforce_rate_limit(repository: StateRepository, scope: str, source_ip: str) -> None:
    if not consume_login_limit(repository, digest(f"{scope}:{source_ip}")):
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Try again in one minute.",
            headers={"Retry-After": "60"},
        )


def is_active_platform_admin(user: dict[str, Any]) -> bool:
    return user.get("role") == "Platform Admin" and bool(user.get("enabled", False))


def consume_login_limit(repository: StateRepository, email_hash: str) -> bool:
    key = f"login-rate:{email_hash}"
    now = int(time.time())
    for _ in range(5):
        stored = repository.get(key)
        if stored is None:
            if repository.create(key, {"window": now, "count": 1}):
                return True
            continue
        value, version = stored
        window = int(value["window"])
        count = int(value["count"])
        if now - window >= 60:
            updated = {"window": now, "count": 1}
        elif count >= MAX_LOGIN_ATTEMPTS_PER_MINUTE:
            return False
        else:
            updated = {"window": window, "count": count + 1}
        if repository.compare_and_swap(key, updated, version):
            return True
    raise RuntimeError("Login rate limiter encountered concurrent updates")


def update_failed_login(repository: StateRepository, email_hash: str) -> None:
    now = utc_now()

    def increment(user: dict[str, Any]) -> dict[str, Any]:
        attempts = int(user.get("failed_attempts", 0)) + 1
        locked_until = user.get("locked_until")
        if attempts >= MAX_FAILED_PASSWORDS:
            locked_until = isoformat(now + LOCKOUT_DURATION)
            attempts = 0
        return {**user, "failed_attempts": attempts, "locked_until": locked_until}

    retry_update(repository, f"user:{email_hash}", increment)


def append_audit(
    repository: StateRepository,
    request: Request,
    action: str,
    subject_id: str,
    config: Settings,
    actor_id: str | None = None,
) -> None:
    repository.append_audit(
        {
            "id": uuid.uuid4().hex,
            "timestamp": isoformat(utc_now()),
            "action": action,
            "actor_id": actor_id or subject_id,
            "subject_id": subject_id,
            "source_ip": client_ip(request, config),
        }
    )


def public_user(user: dict[str, Any], include_email: bool = False) -> dict[str, Any]:
    result = {
        "id": user["id"],
        "display_name": user["display_name"],
        "role": user["role"],
        "cluster_permissions": user.get("cluster_permissions", []),
        "enabled": user.get("enabled", False),
        "force_password_reset": user.get("force_password_reset", False),
    }
    if include_email:
        result["email"] = user["email"]
    if "identity_provider" in user:
        result["identity_provider"] = user["identity_provider"]
    return result


def validate_role(role: str) -> None:
    if role not in ROLES:
        raise HTTPException(status_code=422, detail="Invalid application role")


def read_monitoring_settings(repository: StateRepository) -> dict[str, Any]:
    stored = repository.get("monitoring:settings")
    if stored is None:
        return {
            "storage_warning_percent": 75,
            "storage_critical_percent": 85,
            "updated_at": None,
            "updated_by": None,
        }

    settings, _ = stored
    warning = settings.get("storage_warning_percent")
    critical = settings.get("storage_critical_percent")
    if (
        not isinstance(warning, int)
        or isinstance(warning, bool)
        or not isinstance(critical, int)
        or isinstance(critical, bool)
        or not 1 <= warning < critical <= 99
    ):
        logger.error("Stored monitoring settings are invalid")
        raise HTTPException(status_code=500, detail="Stored monitoring settings are invalid")
    return {
        "storage_warning_percent": warning,
        "storage_critical_percent": critical,
        "updated_at": settings.get("updated_at"),
        "updated_by": settings.get("updated_by"),
    }


def require_role(user: dict[str, Any], role: str) -> None:
    if user.get("role") != role and user.get("role") != "Platform Admin":
        raise HTTPException(status_code=403, detail="Insufficient permissions")


def require_usable_account(user: dict[str, Any]) -> None:
    if user.get("force_password_reset"):
        raise HTTPException(status_code=403, detail="Password reset is required")


def can_access_cluster(user: dict[str, Any], cluster_id: str) -> bool:
    return user["role"] == "Platform Admin" or any(
        authorized_id.casefold() == cluster_id.casefold()
        for authorized_id in user.get("cluster_permissions", [])
    )


def cluster_monitoring_state(
    cluster: dict[str, Any],
    collection_interval_minutes: int,
) -> str:
    collected = cluster.get("last_collected_at")
    if not collected:
        return "stale"
    try:
        stale_after = timedelta(minutes=2 * collection_interval_minutes)
        return "stale" if utc_now() - parse_datetime(collected) > stale_after else "current"
    except (ValueError, TypeError):
        return "stale"


def storage_percent(used: Any, total: Any) -> float | None:
    if not isinstance(used, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
        return None
    return round(used / total * 100, 1)


def with_storage_metrics(cluster: dict[str, Any]) -> dict[str, Any]:
    volumes = cluster.get("volumes")
    return {
        **cluster,
        "storage_used_percent": storage_percent(
            cluster.get("used_storage_bytes"),
            cluster.get("total_storage_bytes"),
        ),
        "volumes": [
            {
                **volume,
                "used_percent": storage_percent(
                    volume.get("used_bytes"),
                    volume.get("total_bytes"),
                ),
            }
            for volume in volumes
            if isinstance(volume, dict)
        ]
        if isinstance(volumes, list)
        else [],
    }


def sum_available(values: Any) -> int | float | None:
    items = [value for value in values if type(value) in (int, float)]
    if not items:
        return None
    return sum(items)


def revoke_sessions(repository: StateRepository, user_id: str) -> int:
    revoke = getattr(repository, "revoke_sessions_for_user", None)
    if revoke is None:
        raise RuntimeError("Session revocation is not supported by this repository")
    return revoke(user_id)


def session_cookie_name(config: Settings) -> str:
    return "__Host-ops_session" if config.secure_cookies else "ops_session"


def csrf_cookie_name(config: Settings) -> str:
    return "__Host-ops_csrf" if config.secure_cookies else "ops_csrf"


def entra_login_cookie(config: Settings) -> str:
    return "__Host-ops_entra" if config.secure_cookies else "ops_entra"


app = create_app()
