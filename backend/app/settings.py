from __future__ import annotations

import os
from dataclasses import dataclass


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
    retention_days: int
    static_dir: str

    @classmethod
    def from_env(cls) -> Settings:
        raw_subscriptions = os.getenv("AZURE_SUBSCRIPTIONS", "")
        interval = int(os.getenv("COLLECTION_INTERVAL_MINUTES", "5"))
        retention = int(os.getenv("RETENTION_DAYS", "365"))
        if not 1 <= interval <= 60:
            raise ValueError("COLLECTION_INTERVAL_MINUTES must be between 1 and 60")
        if not 30 <= retention <= 3650:
            raise ValueError("RETENTION_DAYS must be between 30 and 3650")

        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            app_version=os.getenv("APP_VERSION", "0.1.0"),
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
            retention_days=retention,
            static_dir=os.getenv("STATIC_DIR", "../frontend/dist"),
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
