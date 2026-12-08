from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from azure.mgmt.resourcegraph.models import QueryRequest

from app.collector import (
    discover_clusters,
    preserve_previous_insights,
    query_cluster_metrics,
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
