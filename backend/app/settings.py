from __future__ import annotations

import json
import os
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class LogAnalyticsWorkspace:
    workspace_id: str
    resource_id: str
    subscription_id: str
    resource_group: str
    name: str


def parse_log_analytics_workspaces(raw: str) -> tuple[LogAnalyticsWorkspace, ...]:
    if not raw.strip():
        return ()
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("LOG_ANALYTICS_WORKSPACES must be valid JSON") from error
    if not isinstance(values, list):
        raise ValueError("LOG_ANALYTICS_WORKSPACES must be a JSON array")

    workspaces: list[LogAnalyticsWorkspace] = []
    seen: set[str] = set()
    seen_workspace_ids: set[str] = set()
    for value in values:
        if not isinstance(value, dict):
            raise ValueError("Each Log Analytics workspace must be an object")
        workspace_id = value.get("workspace_id")
        resource_id = value.get("resource_id")
        if not isinstance(workspace_id, str) or not isinstance(resource_id, str):
            raise ValueError("Each workspace requires workspace_id and resource_id strings")
        try:
            normalized_workspace_id = str(UUID(workspace_id))
        except ValueError as error:
            raise ValueError("Log Analytics workspace_id must be a UUID") from error
        if normalized_workspace_id in seen_workspace_ids:
            raise ValueError("LOG_ANALYTICS_WORKSPACES contains a duplicate workspace_id")

        parts = [part for part in resource_id.strip("/").split("/") if part]
        if (
            len(parts) != 8
            or parts[0].casefold() != "subscriptions"
            or parts[2].casefold() != "resourcegroups"
            or parts[4].casefold() != "providers"
            or parts[5].casefold() != "microsoft.operationalinsights"
            or parts[6].casefold() != "workspaces"
            or not parts[7]
        ):
            raise ValueError(
                "Workspace resource_id must identify a "
                "Microsoft.OperationalInsights/workspaces resource"
            )
        try:
            subscription_id = str(UUID(parts[1]))
        except ValueError as error:
            raise ValueError("Workspace resource_id must contain a subscription UUID") from error

        normalized_resource_id = "/" + "/".join(parts)
        if normalized_resource_id.casefold() in seen:
            raise ValueError("LOG_ANALYTICS_WORKSPACES contains a duplicate resource_id")
        seen.add(normalized_resource_id.casefold())
        seen_workspace_ids.add(normalized_workspace_id)
        workspaces.append(
            LogAnalyticsWorkspace(
                workspace_id=normalized_workspace_id,
                resource_id=normalized_resource_id,
                subscription_id=subscription_id,
                resource_group=parts[3],
                name=parts[7],
            )
        )
    return tuple(workspaces)


@dataclass(frozen=True)
class Settings:
    app_env: str
    app_version: str
    git_sha: str
    build_timestamp: str
    bootstrap_admin_token: str | None
    public_origin: str | None
    database_path: str
    table_endpoint: str | None
    blob_endpoint: str | None
    metric_container: str
    summary_container: str
    subscriptions: tuple[str, ...]
    collector_interval_minutes: int
    update_collection_interval_hours: int
    retention_days: int
    log_analytics_workspaces: tuple[LogAnalyticsWorkspace, ...]
    static_dir: str
    update_job_resource_id: str | None = None
    collector_job_resource_id: str | None = None
    entra_tenant_id: str | None = None
    entra_default_origin: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        raw_subscriptions = os.getenv("AZURE_SUBSCRIPTIONS", "")
        interval = int(os.getenv("COLLECTION_INTERVAL_MINUTES", "5"))
        update_interval = int(os.getenv("UPDATE_COLLECTION_INTERVAL_HOURS", "6"))
        retention = int(os.getenv("RETENTION_DAYS", "365"))
        if not 1 <= interval <= 60:
            raise ValueError("COLLECTION_INTERVAL_MINUTES must be between 1 and 60")
        if not 1 <= update_interval <= 168:
            raise ValueError("UPDATE_COLLECTION_INTERVAL_HOURS must be between 1 and 168")
        if not 30 <= retention <= 3650:
            raise ValueError("RETENTION_DAYS must be between 30 and 3650")

        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            app_version=os.getenv("APP_VERSION", "0.8.0"),
            git_sha=os.getenv("GIT_SHA", "unknown"),
            build_timestamp=os.getenv("BUILD_TIMESTAMP", "unknown"),
            bootstrap_admin_token=os.getenv("BOOTSTRAP_ADMIN_TOKEN") or None,
            public_origin=os.getenv("PUBLIC_ORIGIN"),
            database_path=os.getenv("DATABASE_PATH", "./backend/data/operations.db"),
            table_endpoint=os.getenv("AZURE_TABLE_ENDPOINT"),
            blob_endpoint=os.getenv("AZURE_BLOB_ENDPOINT"),
            metric_container=os.getenv("METRIC_CONTAINER", "metrics"),
            summary_container=os.getenv("SUMMARY_CONTAINER", "summaries"),
            subscriptions=tuple(
                item.strip() for item in raw_subscriptions.split(",") if item.strip()
            ),
            collector_interval_minutes=interval,
            update_collection_interval_hours=update_interval,
            retention_days=retention,
            log_analytics_workspaces=parse_log_analytics_workspaces(
                os.getenv("LOG_ANALYTICS_WORKSPACES", "")
            ),
            static_dir=os.getenv("STATIC_DIR", "../frontend/dist"),
            update_job_resource_id=os.getenv("CONTAINER_APPS_UPDATE_JOB_RESOURCE_ID") or None,
            collector_job_resource_id=os.getenv("CONTAINER_APPS_COLLECTOR_JOB_RESOURCE_ID") or None,
            entra_tenant_id=os.getenv("ENTRA_TENANT_ID") or None,
            entra_default_origin=os.getenv("ENTRA_DEFAULT_ORIGIN") or None,
        )

    @property
    def production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def secure_cookies(self) -> bool:
        return self.production

    def validate_runtime(self) -> None:
        if self.production and (not self.table_endpoint or not self.blob_endpoint):
            raise ValueError("Production requires AZURE_TABLE_ENDPOINT and AZURE_BLOB_ENDPOINT")
