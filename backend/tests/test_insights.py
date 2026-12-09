from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from azure.monitor.query import LogsQueryStatus

from app.insights import InsightsQueryError, query_insights_events, snapshot_from_events

CLUSTER_ID = (
    "/subscriptions/00000000-0000-0000-0000-000000000001/"
    "resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/cluster-1"
)


class FakeLogsClient:
    def __init__(self, response: object | None = None) -> None:
        self.response = response
        self.queries: list[str] = []

    def query_workspace(self, workspace_id: str, query: str, timespan: object) -> object:
        assert workspace_id == "00000000-0000-0000-0000-000000000002"
        self.queries.append(query)
        return self.response


def test_insights_query_is_limited_to_documented_events_and_exact_cluster_ids() -> None:
    table = SimpleNamespace(
        columns=[SimpleNamespace(name=name) for name in (
            "TimeGenerated",
            "EventID",
            "_ResourceId",
            "RenderedDescription",
        )],
        rows=[],
    )
    client = FakeLogsClient(
        SimpleNamespace(status=LogsQueryStatus.SUCCESS, tables=[table])
    )
    assert query_insights_events(
        client,
        "00000000-0000-0000-0000-000000000002",
        [CLUSTER_ID],
    ) == []
    assert "EventID in (3000, 3002, 3003, 3004)" in client.queries[0]
    assert "Microsoft-Windows-SDDC-Management/Operational" in client.queries[0]
    assert f"'{CLUSTER_ID}'" in client.queries[0]
    assert "TimeGenerated >= ago(2h)" in client.queries[0]


def test_insights_query_accepts_string_column_names_from_logs_sdk() -> None:
    columns = [
        "TimeGenerated",
        "EventID",
        "_ResourceId",
        "RenderedDescription",
    ]
    row = (datetime.now(UTC), 3003, CLUSTER_ID, {"m_totalVmsRunning": 1})
    client = FakeLogsClient(
        SimpleNamespace(
            status=LogsQueryStatus.SUCCESS,
            tables=[SimpleNamespace(columns=columns, rows=[row])],
        )
    )

    records = query_insights_events(
        client,
        "00000000-0000-0000-0000-000000000002",
        [CLUSTER_ID],
    )

    assert records == [dict(zip(columns, row, strict=True))]


def test_insights_queries_are_bounded_for_large_cluster_sets() -> None:
    table = SimpleNamespace(columns=[], rows=[])
    client = FakeLogsClient(
        SimpleNamespace(status=LogsQueryStatus.SUCCESS, tables=[table])
    )
    cluster_ids = [f"/subscriptions/sub/resourceGroups/rg/clusters/{index}" for index in range(101)]
    assert query_insights_events(
        client,
        "00000000-0000-0000-0000-000000000002",
        cluster_ids,
    ) == []
    assert len(client.queries) == 2
    assert client.queries[0].count("'/subscriptions/") == 100
    assert client.queries[1].count("'/subscriptions/") == 1


def test_partial_log_query_results_are_not_treated_as_complete() -> None:
    client = FakeLogsClient(
        SimpleNamespace(
            status=LogsQueryStatus.PARTIAL,
            partial_error=SimpleNamespace(code="ThrottledError"),
            partial_data=[],
        )
    )
    with pytest.raises(InsightsQueryError, match="ThrottledError"):
        query_insights_events(
            client,
            "00000000-0000-0000-0000-000000000002",
            [CLUSTER_ID],
        )


def test_insights_snapshot_normalizes_documented_node_vm_volume_and_cluster_events() -> None:
    timestamp = datetime.now(UTC)
    rows = [
        {
            "TimeGenerated": timestamp,
            "EventID": 3000,
            "_ResourceId": CLUSTER_ID,
            "RenderedDescription": {
                "m_servers": [
                    {
                        "m_name": "node-01",
                        "m_statusCategory": 0,
                        "m_status": [0],
                        "m_totalPhysicalMemoryInBytes": 128000,
                        "m_usedPhysicalMemoryInBytes": 64000,
                        "m_totalProcessorsUsedPercentage": 42,
                        "m_uptimeInSeconds": 7200,
                        "m_totalLogicalProcessors": 32,
                        "m_osVersion": "10.0.1",
                    }
                ],
                "m_alerts": {
                    "m_totalUnknown": 0,
                    "m_totalHealthy": 4,
                    "m_totalWarning": 1,
                    "m_totalCritical": 0,
                },
            },
        },
        {
            "TimeGenerated": timestamp,
            "EventID": 3002,
            "_ResourceId": CLUSTER_ID,
            "RenderedDescription": {
                "VolumeList": [
                    {
                        "m_Id": "volume-id",
                        "m_Label": "ClusterVolume1",
                        "m_Path": "C:\\ClusterStorage\\Volume1",
                        "m_StatusCategory": 0,
                        "m_Size": 1000,
                        "m_SizeUsed": 400,
                        "m_TotalIops": 12.5,
                        "m_TotalThroughput": 200.0,
                        "m_AverageLatency": 0.02,
                    }
                ]
            },
        },
        {
            "TimeGenerated": timestamp,
            "EventID": 3003,
            "_ResourceId": CLUSTER_ID,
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
        },
        {
            "TimeGenerated": timestamp,
            "EventID": 3004,
            "_ResourceId": CLUSTER_ID,
            "RenderedDescription": {
                "m_cpuUsage": 40.5,
                "m_totalVolumeSizeInBytes": 1000,
                "m_usedVolumeSizeInBytes": 400,
                "m_usedMemoryInBytes": 64000,
                "m_alerts": {
                    "m_totalUnknown": 0,
                    "m_totalHealthy": 4,
                    "m_totalWarning": 2,
                    "m_totalCritical": 0,
                },
            },
        },
    ]
    snapshot = snapshot_from_events(CLUSTER_ID, rows)

    assert snapshot["health_status"] == "warning"
    assert snapshot["active_warnings"] == 2
    assert snapshot["node_count"] == 1
    assert snapshot["nodes"][0]["cpu_usage_percent"] == 42
    assert snapshot["vm_count"] == 3
    assert snapshot["running_vm_count"] == 2
    assert snapshot["stopped_vm_count"] == 1
    assert snapshot["total_storage_bytes"] == 1000
    assert snapshot["used_storage_bytes"] == 400
    assert snapshot["volumes"][0]["average_latency_seconds"] == 0.02
    assert snapshot["insights_metrics"]["cpu_usage_percent"] == 40.5


def test_insights_without_events_remains_unknown_not_zero() -> None:
    snapshot = snapshot_from_events(CLUSTER_ID, [])
    assert snapshot["insights_status"] == "no_data"
    assert snapshot["health_status"] == "unknown"
    assert snapshot["node_count"] is None
    assert snapshot["vm_count"] is None
    assert snapshot["total_storage_bytes"] is None


def test_missing_node_inventory_does_not_report_zero_nodes() -> None:
    snapshot = snapshot_from_events(
        CLUSTER_ID,
        [
            {
                "TimeGenerated": datetime.now(UTC),
                "EventID": 3000,
                "_ResourceId": CLUSTER_ID,
                "RenderedDescription": {},
            }
        ],
    )

    assert snapshot["nodes"] == []
    assert snapshot["node_count"] is None


def test_fresh_volume_event_does_not_make_old_node_health_look_current() -> None:
    now = datetime.now(UTC)
    rows = [
        {
            "TimeGenerated": now - timedelta(hours=2),
            "EventID": 3000,
            "_ResourceId": CLUSTER_ID,
            "RenderedDescription": {
                "m_servers": [
                    {"m_name": "node-01", "m_statusCategory": 0, "m_status": [0]}
                ],
                "m_alerts": {
                    "m_totalUnknown": 0,
                    "m_totalHealthy": 1,
                    "m_totalWarning": 0,
                    "m_totalCritical": 0,
                },
            },
        },
        {
            "TimeGenerated": now,
            "EventID": 3002,
            "_ResourceId": CLUSTER_ID,
            "RenderedDescription": {
                "VolumeList": [
                    {
                        "m_Id": "volume-id",
                        "m_Label": "ClusterVolume1",
                        "m_Size": 1000,
                        "m_SizeUsed": 400,
                    }
                ]
            },
        },
    ]
    snapshot = snapshot_from_events(CLUSTER_ID, rows)

    assert snapshot["insights_status"] == "available"
    assert snapshot["health_status"] == "unknown"
    assert snapshot["active_errors"] is None
    assert snapshot["node_count"] is None
    assert snapshot["total_storage_bytes"] == 1000
