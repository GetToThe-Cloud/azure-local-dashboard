from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq

from app.monitoring import (
    BlobMonitoringStore,
    build_storage_history,
    documented_metric_names,
    last_metric_values,
    latest_metric_series,
    metric_rows,
    parquet_blob_date,
    summarize_cluster,
)


def test_only_documented_metrics_exposed_by_resource_are_selected() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(value="Percentage CPU"),
            primary_aggregation_type="Average",
            supported_aggregation_types=["Average", "Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Undocumented Custom Metric"),
            primary_aggregation_type="Average",
            supported_aggregation_types=["Average"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Used Memory Bytes"),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Disk Read and Write"),
            primary_aggregation_type="Sum",
            supported_aggregation_types=["Sum", "Maximum"],
        ),
    ]
    assert documented_metric_names(definitions) == [
        ("Percentage CPU", "Average"),
        ("Used Memory Bytes", "Maximum"),
        ("Disk Read and Write", "Total"),
    ]


def test_metric_definitions_match_display_names_but_query_rest_names() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(
                value="Hyper-V Hypervisor Logical Processor\\% Total Run Time",
                localized_value="Percentage CPU",
            ),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Average", "Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="volume size total", localized_value="Volume Size Total"),
            primary_aggregation_type="Total",
            supported_aggregation_types=["Average", "Total"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Unknown REST metric", localized_value="Unknown Metric"),
            primary_aggregation_type="Average",
            supported_aggregation_types=["Average"],
        ),
    ]

    assert documented_metric_names(definitions) == [
        ("Hyper-V Hypervisor Logical Processor\\% Total Run Time", "Average"),
        ("volume size total", "Average"),
    ]


def test_new_documented_metric_families_are_selected_without_unknown_metrics() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(value="VM Percentage CPU"),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum", "Average"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Volume Size Available"),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="GPU Temperature"),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="Invented VM Metric"),
            primary_aggregation_type="Maximum",
            supported_aggregation_types=["Maximum"],
        ),
    ]
    assert documented_metric_names(definitions) == [
        ("VM Percentage CPU", "Average"),
        ("Volume Size Available", "Maximum"),
        ("GPU Temperature", "Maximum"),
    ]


def test_memory_capacity_uses_gauge_aggregations_instead_of_sum() -> None:
    definitions = [
        SimpleNamespace(
            name=SimpleNamespace(value="VM Memory Assigned"),
            primary_aggregation_type="Total",
            supported_aggregation_types=["Total", "Average", "Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="VM Memory Startup"),
            primary_aggregation_type="Total",
            supported_aggregation_types=["Total", "Maximum"],
        ),
        SimpleNamespace(
            name=SimpleNamespace(value="VM Memory Total"),
            primary_aggregation_type="Total",
            supported_aggregation_types=["Total"],
        ),
    ]
    assert documented_metric_names(definitions) == [
        ("VM Memory Assigned", "Average"),
        ("VM Memory Startup", "Maximum"),
    ]


def test_metric_rows_preserve_aggregation_dimensions_and_timestamp() -> None:
    timestamp = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    metric = SimpleNamespace(
        name=SimpleNamespace(
            value="Hyper-V Hypervisor Logical Processor\\% Total Run Time",
            localized_value="Percentage CPU",
        ),
        unit=SimpleNamespace(value="Percent"),
        timeseries=[
            SimpleNamespace(
                metadatavalues=[
                    SimpleNamespace(name=SimpleNamespace(value="Node"), value="node-01"),
                ],
                data=[
                    SimpleNamespace(
                        time_stamp=timestamp,
                        average=17.25,
                        minimum=12.0,
                        maximum=22.0,
                        total=float("nan"),
                        count=None,
                    )
                ],
            )
        ],
    )
    rows = metric_rows("/clusters/test", [metric])
    assert {row["aggregation"] for row in rows} == {"Average", "Minimum", "Maximum"}
    assert all(row["cluster_id"] == "/clusters/test" for row in rows)
    assert all(row["unit"] == "Percent" for row in rows)
    assert all(row["dimensions_json"] == '{"Node":"node-01"}' for row in rows)
    assert last_metric_values(rows) == {}
    assert latest_metric_series(rows)[0]["dimensions_json"] == '{"Node":"node-01"}'


def test_metric_rows_keep_the_requested_primary_aggregation_only() -> None:
    metric = SimpleNamespace(
        name=SimpleNamespace(value="Percentage CPU"),
        unit="Percent",
        timeseries=[
            SimpleNamespace(
                metadatavalues=[],
                data=[
                    SimpleNamespace(
                        time_stamp=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
                        average=17.25,
                        minimum=12.0,
                        maximum=22.0,
                        total=None,
                        count=None,
                    )
                ],
            )
        ],
    )
    rows = metric_rows("/clusters/test", [metric], "Maximum")
    assert [(row["aggregation"], row["value"]) for row in rows] == [("Maximum", 22.0)]
    assert last_metric_values(rows)["Percentage CPU"]["value"] == 22.0


def test_cluster_summary_does_not_infer_health_or_inventory() -> None:
    cluster = summarize_cluster(
        {
            "id": (
                "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/c1"
            ),
            "name": "c1",
            "subscriptionId": "sub",
            "resourceGroup": "rg",
            "location": "eastus",
        },
        None,
        {},
    )
    assert cluster["health_status"] == "unknown"
    assert cluster["node_count"] is None
    assert cluster["vm_count"] is None
    assert cluster["update_status"] == "unavailable"


def test_cluster_summary_normalizes_azure_monitor_storage_metric_names() -> None:
    cluster = summarize_cluster(
        {
            "id": (
                "/subscriptions/sub/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/c1"
            ),
            "name": "c1",
        },
        None,
        {
            "volume size total": {"value": 1000},
            "volume size available": {"value": 400},
        },
    )

    assert cluster["total_storage_bytes"] == 1000
    assert cluster["used_storage_bytes"] == 600


def test_cluster_summary_rejects_legacy_storage_totals_and_maximums() -> None:
    cluster = summarize_cluster(
        {
            "id": "/subscriptions/sub/clusters/c1",
            "name": "c1",
        },
        None,
        {
            "volume size total": {"value": 5000, "aggregation": "Total"},
            "volume size available": {"value": 400, "aggregation": "Maximum"},
        },
        storage_rows=[
            {
                "timestamp": datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
                "metric_name": "Volume Size Total",
                "aggregation": "Total",
                "value": 5000,
                "dimensions_json": "{}",
            },
            {
                "timestamp": datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
                "metric_name": "Volume Size Available",
                "aggregation": "Maximum",
                "value": 400,
                "dimensions_json": "{}",
            },
        ],
    )

    assert cluster["total_storage_bytes"] is None
    assert cluster["used_storage_bytes"] is None


def test_cluster_summary_aggregates_volume_dimensioned_storage_metrics() -> None:
    timestamp = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    rows = [
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 1000,
            "dimensions_json": '{"Volume":"vol-1"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 400,
            "dimensions_json": '{"Volume":"vol-1"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 2000,
            "dimensions_json": '{"Volume":"vol-2"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 500,
            "dimensions_json": '{"Volume":"vol-2"}',
        },
    ]

    cluster = summarize_cluster(
        {
            "id": "/subscriptions/sub/clusters/c1",
            "name": "c1",
        },
        None,
        {
            "volume size total": {"value": 5000},
            "volume size available": {"value": 1000},
        },
        storage_rows=rows,
    )

    assert cluster["total_storage_bytes"] == 3000
    assert cluster["used_storage_bytes"] == 2100


def test_blob_partition_date_is_parsed_without_scanning_other_clusters() -> None:
    path = "cluster=abc/year=2026/month=12/day=08/metrics-20261208T120000Z.parquet"
    assert parquet_blob_date(path).isoformat() == "2026-12-08"
    assert parquet_blob_date("unrelated/blob.parquet") is None


def test_daily_metric_compaction_merges_legacy_files_without_duplicate_rows() -> None:
    cluster_id = "/subscriptions/sub/clusters/cluster-a"
    day = datetime(2026, 12, 8, tzinfo=UTC).date()
    cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
    prefix = f"cluster={cluster_hash}/year=2026/month=12/day=08/"
    first = {
        "timestamp": datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        "cluster_id": cluster_id,
        "metric_name": "Percentage CPU",
        "unit": "Percent",
        "aggregation": "Average",
        "value": 42.0,
        "dimensions_json": '{"ClusterNodeName":"node-01"}',
    }
    second = {**first, "timestamp": datetime(2026, 12, 8, 12, 5, tzinfo=UTC), "value": 43.0}

    def parquet_bytes(rows: list[dict[str, object]]) -> bytes:
        output = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(rows), output, compression="zstd")
        return output.getvalue()

    class FakeContainer:
        def __init__(self) -> None:
            self.blobs = {
                f"{prefix}metrics-20261208T120000Z.parquet": parquet_bytes([first]),
                f"{prefix}metrics-20261208T120500Z.parquet": parquet_bytes([first, second]),
            }

        def list_blobs(self, name_starts_with: str) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(name=name)
                for name in self.blobs
                if name.startswith(name_starts_with)
            ]

        def download_blob(self, name: str) -> SimpleNamespace:
            return SimpleNamespace(readall=lambda: self.blobs[name])

        def delete_blob(self, name: str) -> None:
            del self.blobs[name]

    container = FakeContainer()

    class FakeBlobClient:
        def upload_blob(self, payload: bytes, **_: object) -> None:
            container.blobs[f"{prefix}metrics.parquet"] = payload

    class FakeBlobService:
        def get_container_client(self, _: str) -> FakeContainer:
            return container

        def get_blob_client(self, **_: str) -> FakeBlobClient:
            return FakeBlobClient()

    store = BlobMonitoringStore(None, "metrics", "summary")
    store._service = FakeBlobService()

    assert store.compact_metrics_day(cluster_id, day) == 2
    assert list(container.blobs) == [f"{prefix}metrics.parquet"]
    compacted_rows = pq.read_table(
        io.BytesIO(container.blobs[f"{prefix}metrics.parquet"])
    ).to_pylist()
    assert len(compacted_rows) == 2
    assert {row["value"] for row in compacted_rows} == {42.0, 43.0}


def test_storage_history_sums_exact_volume_measurements_without_interpolation() -> None:
    timestamp = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    rows = [
        {
            "timestamp": timestamp,
            "metric_name": "volume size total",
            "value": 1000,
            "dimensions_json": '{"Volume":"vol-1"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "volume size available",
            "value": 400,
            "dimensions_json": '{"Volume":"vol-1"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 2000,
            "dimensions_json": '{"Volume":"vol-2"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 500,
            "dimensions_json": '{"Volume":"vol-2"}',
        },
    ]

    points = build_storage_history("/clusters/one", "one", rows)

    assert points == [
        {
            "cluster_id": "/clusters/one",
            "cluster_name": "one",
            "timestamp": "2026-12-08T12:00:00Z",
            "used_bytes": 2100,
            "total_bytes": 3000,
            "used_percent": 70.0,
        }
    ]


def test_storage_history_marks_unpaired_dimensions_unknown() -> None:
    timestamp = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    rows = [
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 1000,
            "dimensions_json": '{"Volume":"vol-1"}',
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 400,
            "dimensions_json": '{"Volume":"vol-2"}',
        },
    ]

    points = build_storage_history("/clusters/one", "one", rows)

    assert points[0]["used_bytes"] is None
    assert points[0]["total_bytes"] is None
    assert points[0]["used_percent"] is None


def test_storage_history_deduplicates_shared_volumes_reported_by_multiple_nodes() -> None:
    timestamp = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    rows = [
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 1000,
            "dimensions_json": (
                '{"ClusterName":"cluster-1","ClusterNodeName":"node-01","LUN":"vol-1"}'
            ),
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 400,
            "dimensions_json": (
                '{"ClusterName":"cluster-1","ClusterNodeName":"node-01","LUN":"vol-1"}'
            ),
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Total",
            "value": 1000,
            "dimensions_json": (
                '{"ClusterName":"cluster-1","ClusterNodeName":"node-02","LUN":"vol-1"}'
            ),
        },
        {
            "timestamp": timestamp,
            "metric_name": "Volume Size Available",
            "value": 400,
            "dimensions_json": (
                '{"ClusterName":"cluster-1","ClusterNodeName":"node-02","LUN":"vol-1"}'
            ),
        },
    ]

    points = build_storage_history("/clusters/one", "one", rows)

    assert points[0]["total_bytes"] == 1000
    assert points[0]["used_bytes"] == 600
