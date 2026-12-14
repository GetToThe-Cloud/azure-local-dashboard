from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.monitoring import empty_summary
from app.repository import SQLiteRepository
from app.settings import Settings


class FakeMonitoringStore:
    endpoint = None

    def __init__(self) -> None:
        self.summary = empty_summary()

    def read_summary(self) -> dict[str, Any]:
        return self.summary

    def query_history(
        self,
        cluster_id: str,
        start: Any,
        end: Any,
        metric_names: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        return []


@pytest.fixture
def client(tmp_path: Any) -> TestClient:
    settings = Settings(
        app_env="development",
        app_version="0.6.1",
        git_sha="test",
        build_timestamp="test",
        bootstrap_admin_token="test-bootstrap-token-with-32-characters",
        public_origin=None,
        database_path=str(tmp_path / "test.db"),
        table_endpoint=None,
        blob_endpoint=None,
        metric_container="metrics",
        summary_container="summaries",
        subscriptions=(),
        collector_interval_minutes=5,
        update_collection_interval_hours=6,
        retention_days=365,
        log_analytics_workspaces=(),
        static_dir=str(tmp_path / "missing"),
    )
    repository = SQLiteRepository(settings.database_path)
    monitoring_store = FakeMonitoringStore()
    app = create_app(settings, repository, monitoring_store)  # type: ignore[arg-type]
    with TestClient(app) as test_client:
        test_client.app.state.repository = repository
        test_client.app.state.monitoring_store = monitoring_store
        yield test_client
