from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from azure.mgmt.resourcegraph.models import QueryRequest

from app.collector import (
    discover_clusters,
    preserve_previous_insights,
    preserve_previous_updates,
    query_cluster_metrics,
    update_collection_due,
)
from app.monitoring import DOCUMENTED_CLUSTER_METRICS


def test_cluster_discovery_uses_supported_request_and_paginates() -> None:
    class FakeResourceGraphClient:
        def __init__(self) -> None:
            self.requests = []

        def resources(self, request: QueryRequest) -> SimpleNamespace:
            self.requests.append(request)
            if len(self.requests) == 1:
                return SimpleNamespace(
                    data=[{"id": "/clusters/one"}],
                    skip_token="next-page",
                )
            return SimpleNamespace(data=[{"id": "/clusters/two"}], skip_token=None)

    client = FakeResourceGraphClient()
    clusters = discover_clusters(client, ("subscription-id",))  # type: ignore[arg-type]

    assert clusters == [{"id": "/clusters/one"}, {"id": "/clusters/two"}]
    assert len(client.requests) == 2
    assert client.requests[0].subscriptions == ["subscription-id"]
    assert client.requests[0].options.top == 1000
    assert client.requests[1].options.skip_token == "next-page"


def test_metric_queries_respect_the_azure_monitor_twenty_name_limit() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(value=name),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum"],
        )
        for name in DOCUMENTED_CLUSTER_METRICS[:21]
    ]

    class FakeMetrics:
        def __init__(self) -> None:
            self.names: list[list[str]] = []

        def list(self, **kwargs: str) -> SimpleNamespace:
            self.names.append(kwargs["metricnames"].split(","))
            return SimpleNamespace(value=[])

    metrics = FakeMetrics()
    monitor = SimpleNamespace(
        metric_definitions=SimpleNamespace(list=lambda cluster_id: definitions),
        metrics=metrics,
    )
    query_cluster_metrics(
        monitor,  # type: ignore[arg-type]
        "/clusters/test",
        datetime(2026, 12, 8, 11, 55, tzinfo=UTC),
        datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        5,
    )

    assert [len(names) for names in metrics.names] == [20, 1]
    assert {name for names in metrics.names for name in names} == set(
        DOCUMENTED_CLUSTER_METRICS[:21]
    )


def test_metric_refresh_preserves_insights_event_freshness_metadata() -> None:
    cluster_summary = {"insights_status": "unconfigured"}
    previous_cluster = {
        "insights_status": "available",
        "insights_event_timestamps": {"3000": "2026-12-08T12:00:00Z"},
        "nodes": [{"name": "node-01"}],
    }

    preserve_previous_insights(cluster_summary, previous_cluster)

    assert cluster_summary["insights_event_timestamps"] == previous_cluster[
        "insights_event_timestamps"
    ]
    assert cluster_summary["nodes"] == previous_cluster["nodes"]


def test_update_collection_interval_uses_last_attempt_including_failed_attempts() -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    previous_cluster = {
        "update_collection_attempted_at": "2026-12-08T06:01:00Z",
    }

    assert not update_collection_due(previous_cluster, now, 6)
    assert update_collection_due(previous_cluster, now + timedelta(minutes=1), 6)
    assert update_collection_due({}, now, 6)


def test_metric_refresh_preserves_update_snapshot_until_next_update_interval() -> None:
    cluster_summary = {"update_status": "unavailable"}
    previous_cluster = {
        "update_status": "available",
        "current_version": "1.0.0",
        "available_version": "2.0.0",
        "update_collection_attempted_at": "2026-12-08T06:00:00Z",
        "updates": [{"name": "release-2"}],
        "update_runs": [{"state": "Failed"}],
    }

    preserve_previous_updates(cluster_summary, previous_cluster)

    assert cluster_summary["update_status"] == "available"
    assert cluster_summary["available_version"] == "2.0.0"
    assert cluster_summary["updates"] == previous_cluster["updates"]
    assert cluster_summary["update_runs"] == previous_cluster["update_runs"]
