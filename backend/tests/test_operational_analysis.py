from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from app.operational_analysis import (
    active_node_capacities,
    estimate_node_failure,
    rank_vm_resources,
)
from app.vm_inventory_history import record_vm_inventory

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)


def sample(
    name: str,
    unit: str,
    value: float,
    dimensions: dict[str, str],
    timestamp: datetime = NOW,
    aggregation: str = "Average",
) -> dict[str, Any]:
    return {
        "metric_name": name,
        "unit": unit,
        "value": value,
        "timestamp": timestamp,
        "dimensions_json": json.dumps(dimensions),
        "aggregation": aggregation,
    }


def test_vm_rankings_use_documented_dimensions_and_comparable_readings() -> None:
    machines = [
        {"id": "/rg-a/vm-a", "name": "Same"},
        {"id": "/rg-b/vm-b", "name": "Same"},
        {"id": "/rg-a/vm-c", "name": "Third"},
    ]
    vm_a = {"Instance": "VM-A", "ClusterNodeName": "node-a", "ClusterName": "cluster"}
    rows = [
        sample("Virtual Processor Guest Run Time", "Percent", 40, vm_a),
        sample("VM Percentage CPU", "Percent", 20, vm_a, NOW - timedelta(minutes=5)),
        sample("VM Percentage CPU", "Percent", 99, {"Instance": "Same"}),
        sample("VM Percentage CPU", "Percent", 55, {"Instance": "Third"}),
        sample("VM Memory Used", "Bytes", 4096, {**vm_a, "LUN": ""}),
        sample("VM Memory Used", "Bytes", 8192, {**vm_a, "LUN": "vm-a"}, aggregation="Total"),
        sample("Disk Read Bytes/Sec", "BytesPerSecond", 999, {"LUN": "volume01"}),
        sample("Disk Read Bytes/Sec", "BytesPerSecond", 100, {"VMName": "Third"}),
        sample("Disk Write Bytes/Sec", "BytesPerSecond", 150, {"VMName": "Third"}),
        sample("Disk Read Bytes/Sec", "BytesPerSecond", 999, {"VMName": "vm-a"}),
    ]

    ranks = rank_vm_resources(machines, rows)

    assert [(row["vm_id"], row["average"]) for row in ranks["cpu"]] == [
        ("/rg-a/vm-c", 55),
        ("/rg-a/vm-a", 30),
    ]
    assert [row["average"] for row in ranks["memory"]] == [4096]
    assert [(row["vm_id"], row["average"]) for row in ranks["disk"]] == [("/rg-a/vm-c", 250)]


def test_node_outage_margins_use_simultaneous_load_and_require_coverage() -> None:
    cluster = {
        "insights_status": "available",
        "insights_event_timestamps": {"3000": NOW.isoformat()},
        "node_count": 2,
        "nodes": [
            {"name": "node-a", "logical_processors": 20, "total_memory_bytes": 1000},
            {"name": "node-b", "logical_processors": 10, "total_memory_bytes": 2000},
        ],
    }
    capacities = active_node_capacities(cluster, NOW)
    rows = []
    for hour in range(1, 21):
        timestamp = NOW - timedelta(hours=hour)
        for node, cpu, memory in (
            ("node-a", 50 if hour % 2 else 10, 50 if hour % 2 else 800),
            ("node-b", 10 if hour % 2 else 90, 1500 if hour % 2 else 100),
        ):
            dimension = {"ClusterNodeName": node}
            rows.append(
                sample(
                    r"Hyper-V Hypervisor Logical Processor\% Total Run Time",
                    "Percent",
                    cpu,
                    dimension,
                    timestamp,
                )
            )
            rows.append(sample("Clusternode Memory Used", "Bytes", memory, dimension, timestamp))

    result = estimate_node_failure(capacities, rows, NOW, interval_minutes=60)

    assert result["status"] == "available"
    assert result["scenarios"] == [
        {"node": "node-a", "cpu_margin": -1, "memory_margin_bytes": 450},
        {"node": "node-b", "cpu_margin": 9, "memory_margin_bytes": -550},
    ]
    assert estimate_node_failure(capacities, rows[:-1], NOW, 60)["status"] == "insufficient_data"
    removed_node = sample(
        "Clusternode Memory Used", "Bytes", 20,
        {"ClusterNodeName": "removed-node"}, NOW - timedelta(hours=2),
    )
    assert estimate_node_failure(
        capacities, [*rows, removed_node], NOW, 60,
    )["status"] == "insufficient_data"
    assert active_node_capacities(cluster, NOW + timedelta(minutes=91)) == {}


def test_vm_history_requires_two_distinct_misses_and_prunes_old_changes() -> None:
    vm_a = {"id": "/vm-a", "name": "VM A", "cpu_count": 2}
    vm_b = {"id": "/vm-b", "name": "VM B", "data_disk_count": 1}
    baseline = record_vm_inventory(None, [vm_a, vm_b], NOW)
    assert baseline["changes"] == []
    next_collection = NOW + timedelta(minutes=5)
    vm_a_scaled = {**vm_a, "id": "/VM-A", "cpu_count": 4}
    changed = record_vm_inventory(baseline, [vm_a_scaled], next_collection)
    assert [(change["kind"], change.get("fields")) for change in changed["changes"]] == [
        ("configuration_changed", {"cpu_count": {"before": 2, "after": 4}}),
    ]
    assert record_vm_inventory(changed, [vm_a_scaled], next_collection) == changed
    returned = record_vm_inventory(changed, [vm_a_scaled, vm_b], NOW + timedelta(minutes=10))
    assert returned["changes"] == changed["changes"]

    confirmed = record_vm_inventory(changed, [vm_a_scaled], NOW + timedelta(minutes=10))
    assert confirmed["changes"][-1]["kind"] == "not_seen"
    assert (
        record_vm_inventory(
            confirmed,
            [vm_a_scaled],
            NOW + timedelta(days=31),
        )["changes"]
        == []
    )
