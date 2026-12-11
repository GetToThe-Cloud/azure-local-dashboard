from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from azure.mgmt.resourcegraph.models import QueryRequest

from app.collector import (
    _collect_insights,
    compact_metric_history_daily,
    discover_cluster_nodes,
    discover_cluster_virtual_machines,
    discover_clusters,
    preserve_previous_insights,
    preserve_previous_updates,
    query_cluster_metrics,
    update_collection_due,
)
from app.monitoring import DOCUMENTED_CLUSTER_METRICS
from app.repository import SQLiteRepository


def test_metric_compaction_runs_once_per_day_and_catches_up(tmp_path: Any) -> None:
    class FakeMonitoringStore:
        def __init__(self) -> None:
            self.history_calls: list[str] = []
            self.daily_calls: list[tuple[str, date]] = []

        def compact_metrics_history(self, cluster_id: str) -> None:
            self.history_calls.append(cluster_id)

        def compact_metrics_day(self, cluster_id: str, day: date) -> None:
            self.daily_calls.append((cluster_id, day))

    repository = SQLiteRepository(str(tmp_path / "compaction.db"))
    store = FakeMonitoringStore()
    cluster_ids = ["/clusters/cluster-a"]

    assert compact_metric_history_daily(
        repository,  # type: ignore[arg-type]
        store,  # type: ignore[arg-type]
        cluster_ids,
        datetime(2026, 12, 10, 12, tzinfo=UTC),
    ) == []
    assert store.history_calls == cluster_ids
    assert repository.get("monitoring:metrics_compacted_through")[0]["day"] == "2026-12-09"

    assert compact_metric_history_daily(
        repository,  # type: ignore[arg-type]
        store,  # type: ignore[arg-type]
        cluster_ids,
        datetime(2026, 12, 10, 18, tzinfo=UTC),
    ) == []
    assert store.daily_calls == []

    assert compact_metric_history_daily(
        repository,  # type: ignore[arg-type]
        store,  # type: ignore[arg-type]
        cluster_ids,
        datetime(2026, 12, 12, 12, tzinfo=UTC),
    ) == []
    assert store.daily_calls == [
        (cluster_ids[0], date(2026, 12, 10)),
        (cluster_ids[0], date(2026, 12, 11)),
    ]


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


def test_cluster_node_discovery_uses_parent_relationship_and_paginates() -> None:
    cluster_a = "/subscriptions/test/clusters/cluster-a"
    cluster_b = "/subscriptions/test/clusters/cluster-b"

    class FakeResourceGraphClient:
        def __init__(self) -> None:
            self.requests = []

        def resources(self, request: QueryRequest) -> SimpleNamespace:
            self.requests.append(request)
            if len(self.requests) == 1:
                return SimpleNamespace(
                    data=[
                        {
                            "id": (
                                "/subscriptions/test/providers/Microsoft.HybridCompute/"
                                "machines/node-01"
                            ),
                            "parentClusterResourceId": cluster_a,
                        }
                    ],
                    skip_token="next-page",
                )
            return SimpleNamespace(
                data=[
                    {
                        "id": (
                            "/subscriptions/test/providers/Microsoft.HybridCompute/"
                            "machines/node-02"
                        ),
                        "parentClusterResourceId": cluster_b.upper(),
                    }
                ],
                skip_token=None,
            )

    client = FakeResourceGraphClient()
    nodes = discover_cluster_nodes(
        client,  # type: ignore[arg-type]
        ("subscription-id",),
        [{"id": cluster_a}, {"id": cluster_b}],
    )

    assert nodes == {
        cluster_a.casefold(): [
            "/subscriptions/test/providers/Microsoft.HybridCompute/machines/node-01"
        ],
        cluster_b.casefold(): [
            "/subscriptions/test/providers/Microsoft.HybridCompute/machines/node-02"
        ],
    }
    assert "properties.parentClusterResourceId" in client.requests[0].query
    assert cluster_a in client.requests[0].query
    assert client.requests[1].options.skip_token == "next-page"


def test_vm_discovery_resolves_custom_location_only_when_cluster_is_unambiguous() -> None:
    cluster = "/subscriptions/test/resourceGroups/site/providers/Microsoft.AzureStackHCI/clusters/a"
    host = (
        "/subscriptions/test/resourceGroups/site/providers/"
        "Microsoft.ResourceConnector/appliances/b"
    )

    class FakeResourceGraphClient:
        def resources(self, request: QueryRequest) -> SimpleNamespace:
            if "customlocations" in request.query:
                return SimpleNamespace(
                    data=[{"id": "/location", "hostResourceId": host}], skip_token=None
                )
            return SimpleNamespace(
                data=[{"vmResourceId": "/vm/one", "vmName": "vm-one",
                       "customLocationId": "/LOCATION/"}],
                skip_token=None,
            )

    client = FakeResourceGraphClient()
    result = discover_cluster_virtual_machines(client, ("test",), [{"id": cluster}])  # type: ignore[arg-type]
    assert result[cluster.casefold()][0]["name"] == "vm-one"

    with pytest.raises(ValueError, match="multiple monitored clusters"):
        discover_cluster_virtual_machines(
            client,  # type: ignore[arg-type]
            ("test",),
            [{"id": cluster}, {"id": cluster[:-1] + "b"}],
        )


def test_vm_discovery_joins_instance_custom_location_to_cluster_and_paginates() -> None:
    cluster_a = "/subscriptions/test/clusters/cluster-a"
    cluster_b = "/subscriptions/test/clusters/cluster-b"

    class FakeResourceGraphClient:
        def __init__(self) -> None:
            self.requests = []

        def resources(self, request: QueryRequest) -> SimpleNamespace:
            self.requests.append(request)
            if len(self.requests) == 1:
                return SimpleNamespace(
                    data=[
                        {
                            "clusterId": cluster_a.upper(),
                            "vmResourceId": (
                                "/subscriptions/test/resourceGroups/vms/providers/"
                                "Microsoft.HybridCompute/machines/vm-01"
                            ),
                            "vmName": "vm-01",
                            "vmResourceGroup": "vms",
                            "vmLocation": "westeurope",
                            "provisioningState": "Succeeded",
                            "vmSize": "Standard_D4s_v3",
                            "vmCpuCount": 4,
                            "vmMemoryMB": 8192,
                            "vmImageId": "/images/ubuntu",
                            "vmOsType": "Linux",
                            "vmDataDiskCount": 2,
                        },
                        {
                            "clusterId": "/subscriptions/test/clusters/unmonitored",
                            "vmResourceId": "/unmonitored/vm",
                            "vmName": "hidden-vm",
                        },
                    ],
                    skip_token="next-page",
                )
            return SimpleNamespace(
                data=[
                    {
                        "clusterId": cluster_b,
                        "vmResourceId": "/subscriptions/test/vm-02",
                        "vmName": "vm-02",
                        "vmResourceGroup": "vms-b",
                        "vmLocation": "eastus",
                        "provisioningState": "Succeeded",
                    }
                ],
                skip_token=None,
            )

    client = FakeResourceGraphClient()
    virtual_machines = discover_cluster_virtual_machines(
        client,  # type: ignore[arg-type]
        ("subscription-id",),
        [{"id": cluster_a}, {"id": cluster_b}],
    )

    assert virtual_machines == {
        cluster_a.casefold(): [
            {
                "id": (
                    "/subscriptions/test/resourceGroups/vms/providers/"
                    "Microsoft.HybridCompute/machines/vm-01"
                ),
                "name": "vm-01",
                "resource_group": "vms",
                "location": "westeurope",
                "provisioning_state": "Succeeded",
                "vm_size": "Standard_D4s_v3",
                "cpu_count": 4,
                "memory_mb": 8192,
                "image_id": "/images/ubuntu",
                "image_name": "ubuntu",
                "os_type": "Linux",
                "data_disk_count": 2,
            }
        ],
        cluster_b.casefold(): [
            {
                "id": "/subscriptions/test/vm-02",
                "name": "vm-02",
                "resource_group": "vms-b",
                "location": "eastus",
                "provisioning_state": "Succeeded",
                "vm_size": None,
                "cpu_count": None,
                "memory_mb": None,
                "image_id": None,
                "image_name": None,
                "os_type": None,
                "data_disk_count": None,
            }
        ],
    }
    assert "microsoft.azurestackhci/virtualmachineinstances" in client.requests[0].query
    assert "microsoft.hybridcompute/machines" in client.requests[0].query
    assert "properties.parentClusterResourceId" in client.requests[0].query
    assert "ExtensibilityResources" in client.requests[0].query
    assert "extendedLocation.name" in client.requests[0].query
    assert "properties.hardwareProfile.processors" in client.requests[0].query
    assert "properties.hardwareProfile.memoryMB" in client.requests[0].query
    assert "properties.storageProfile.imageReference.id" in client.requests[0].query
    assert client.requests[1].options.skip_token == "next-page"


def test_vm_discovery_skips_resource_graph_query_when_no_clusters_exist() -> None:
    class FakeResourceGraphClient:
        def resources(self, request: QueryRequest) -> SimpleNamespace:
            raise AssertionError("Resource Graph should not be queried without clusters")

    assert discover_cluster_virtual_machines(
        FakeResourceGraphClient(),  # type: ignore[arg-type]
        ("subscription-id",),
        [],
    ) == {}


def test_insights_collection_maps_arc_machine_events_to_parent_cluster(
    monkeypatch: Any,
) -> None:
    cluster_id = "/subscriptions/test/clusters/cluster-a"
    node_id = "/subscriptions/test/providers/Microsoft.HybridCompute/machines/node-01"
    queried_ids: list[str] = []

    class FakeLogsClient:
        def __init__(self, credential: Any) -> None:
            pass

        def close(self) -> None:
            pass

    def fake_query_insights_events(
        client: Any,
        workspace_id: str,
        resource_ids: list[str],
    ) -> list[dict[str, Any]]:
        queried_ids.extend(resource_ids)
        return [
            {
                "_ResourceId": node_id,
                "EventID": 3003,
                "TimeGenerated": datetime.now(UTC),
                "RenderedDescription": {
                    "m_totalVmsUnknown": 0,
                    "m_totalVmsRunning": 2,
                    "m_totalVmsStopped": 1,
                    "m_totalVmsFailed": 0,
                    "m_totalVmsPaused": 0,
                    "m_totalVmsSuspended": 0,
                    "m_totalVmsStarting": 0,
                    "m_totalVmsSnapshotting": 0,
                    "m_totalVmsSaving": 0,
                    "m_totalVmsStopping": 0,
                    "m_totalVmsPausing": 0,
                    "m_totalVmsResuming": 0,
                },
            }
        ]

    monkeypatch.setattr("app.collector.LogsQueryClient", FakeLogsClient)
    monkeypatch.setattr("app.collector.query_insights_events", fake_query_insights_events)
    cluster = {"id": cluster_id}
    failures: list[dict[str, str]] = []
    lease = SimpleNamespace(ensure_owned=lambda: None)
    config = SimpleNamespace(
        log_analytics_workspaces=(SimpleNamespace(workspace_id="workspace"),)
    )

    _collect_insights(
        None,
        config,  # type: ignore[arg-type]
        [{"id": cluster_id, "arc_node_resource_ids": [node_id]}],
        [cluster],
        failures,
        lease,  # type: ignore[arg-type]
    )

    assert cluster["running_vm_count"] == 2
    assert cluster["vm_count"] == 3
    assert failures == []
    assert cluster_id.casefold() in queried_ids
    assert node_id.casefold() in queried_ids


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


def test_metric_queries_use_rest_names_and_request_each_dimension() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(
                value="Hyper-V Hypervisor Logical Processor\\% Total Run Time",
                localized_value="Percentage CPU",
            ),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Average", "Maximum"],
            dimensions=[
                SimpleNamespace(value="ClusterName"),
                SimpleNamespace(value="ClusterNodeName"),
            ],
        ),
    ]

    class FakeMetrics:
        def __init__(self) -> None:
            self.queries: list[dict[str, Any]] = []

        def list(self, **kwargs: Any) -> SimpleNamespace:
            self.queries.append(kwargs)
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

    assert metrics.queries == [
        {
            "resource_uri": "/clusters/test",
            "timespan": "2026-12-08T11:55:00Z/2026-12-08T12:00:00Z",
            "interval": "PT5M",
            "metricnames": "Hyper-V Hypervisor Logical Processor\\% Total Run Time",
            "aggregation": "Average",
            "filter": "ClusterName eq '*' and ClusterNodeName eq '*'",
        }
    ]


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


def test_metric_refresh_prefers_current_storage_metrics_over_previous_insights() -> None:
    cluster_summary = {"total_storage_bytes": 1000, "used_storage_bytes": 600}
    previous_cluster = {"total_storage_bytes": None, "used_storage_bytes": None}

    preserve_previous_insights(cluster_summary, previous_cluster)

    assert cluster_summary["total_storage_bytes"] == 1000
    assert cluster_summary["used_storage_bytes"] == 600


def test_empty_insights_preserves_monitor_storage_and_resource_graph_vm_count(
    monkeypatch: Any,
) -> None:
    cluster_id = "/subscriptions/test/clusters/cluster-a"

    class FakeLogsClient:
        def __init__(self, credential: Any) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr("app.collector.LogsQueryClient", FakeLogsClient)
    monkeypatch.setattr("app.collector.query_insights_events", lambda *_: [])
    cluster = {
        "id": cluster_id,
        "total_storage_bytes": 1000,
        "used_storage_bytes": 600,
        "vm_inventory_status": "available",
        "virtual_machines": [{"id": "vm-1"}, {"id": "vm-2"}],
        "vm_count": None,
    }
    failures: list[dict[str, str]] = []
    lease = SimpleNamespace(ensure_owned=lambda: None)
    config = SimpleNamespace(
        log_analytics_workspaces=(SimpleNamespace(workspace_id="workspace"),)
    )

    _collect_insights(
        None,
        config,  # type: ignore[arg-type]
        [{"id": cluster_id, "arc_node_resource_ids": []}],
        [cluster],
        failures,
        lease,  # type: ignore[arg-type]
    )

    assert cluster["insights_status"] == "no_data"
    assert cluster["total_storage_bytes"] == 1000
    assert cluster["used_storage_bytes"] == 600
    assert cluster["vm_count"] == 2
    assert failures == []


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
