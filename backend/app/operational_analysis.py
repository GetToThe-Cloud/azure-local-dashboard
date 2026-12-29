from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from app.insights import INSIGHTS_FRESHNESS
from app.security import isoformat, parse_datetime

ANALYSIS_WINDOW = timedelta(hours=24)
VM_RANK_METRICS = {
    "vm percentage cpu": ("cpu", "percent"),
    "virtual processor guest run time": ("cpu", "percent"),
    "vm memory used": ("memory", "bytes"),
    "disk read bytes/sec": ("read", "bytespersecond"),
    "disk write bytes/sec": ("write", "bytespersecond"),
}
NODE_METRICS = {
    "percentage cpu": ("cpu", "percent"),
    r"hyper-v hypervisor logical processor\% total run time": ("cpu", "percent"),
    "memory used": ("memory", "bytes"),
    "clusternode memory used": ("memory", "bytes"),
    "used memory bytes": ("memory", "bytes"),
}
VM_DIMENSIONS = {"vm", "vmid", "vmname", "virtualmachine", "virtualmachineid", "virtualmachinename"}
NODE_DIMENSIONS = {
    "node",
    "nodename",
    "clusternodename",
    "host",
    "hostname",
    "computer",
    "computername",
}
CLUSTER_DIMENSIONS = {"cluster", "clustername"}


def normalized_dimensions(row: dict[str, Any]) -> dict[str, str]:
    try:
        raw = json.loads(row.get("dimensions_json") or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        re.sub(r"[^a-z0-9]", "", key.casefold()): value.strip().casefold()
        for key, value in raw.items()
        if isinstance(value, str) and value.strip()
    }


def average_sample(
    row: dict[str, Any],
    metrics: dict[str, tuple[str, str]],
) -> tuple[str, datetime, float] | None:
    metric = metrics.get(str(row.get("metric_name", "")).casefold())
    if (
        metric is None
        or str(row.get("aggregation", "")).casefold() != "average"
        or str(row.get("unit", "")).casefold() != metric[1]
    ):
        return None
    value = row.get("value")
    timestamp = row.get("timestamp")
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or value < 0
        or (metric[1] == "percent" and value > 100)
        or not isinstance(timestamp, datetime)
        or timestamp.tzinfo is None
    ):
        return None
    return metric[0], timestamp, float(value)


def match_resource(
    dimensions: dict[str, str],
    identity_keys: set[str],
    lookup: dict[str, set[str]],
    context_keys: set[str] = CLUSTER_DIMENSIONS,
) -> str | None:
    if dimensions.keys() - identity_keys - context_keys:
        return None
    matches = [
        lookup.get(value, set()) for key, value in dimensions.items() if key in identity_keys
    ]
    if not matches:
        return None
    candidates = set.intersection(*matches)
    return next(iter(candidates)) if len(candidates) == 1 else None


def rank_vm_resources(
    machines: list[dict[str, Any]],
    rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    inventory = {vm["id"]: vm["name"] for vm in machines}
    lookup: dict[str, set[str]] = defaultdict(set)
    for vm_id, name in inventory.items():
        for label in (vm_id, vm_id.rsplit("/", maxsplit=1)[-1], name):
            lookup[label.casefold()].add(vm_id)

    points: dict[tuple[str, str, datetime], set[float]] = defaultdict(set)
    for row in rows:
        sample = average_sample(row, VM_RANK_METRICS)
        if sample is None:
            continue
        kind, timestamp, value = sample
        vm_metric = kind in {"cpu", "memory"}
        identifiers = VM_DIMENSIONS | {"instance"} if vm_metric else VM_DIMENSIONS
        context = CLUSTER_DIMENSIONS | NODE_DIMENSIONS
        if kind == "memory":
            context |= {"lun"}
        # Volume I/O has no VM dimension; never assign it to an individual VM.
        vm_id = match_resource(normalized_dimensions(row), identifiers, lookup, context)
        if vm_id is not None:
            points[vm_id, kind, timestamp].add(value)

    rates: dict[tuple[str, datetime], dict[str, float]] = defaultdict(dict)
    series: dict[tuple[str, str], list[float]] = defaultdict(list)
    for (vm_id, kind, timestamp), values in points.items():
        if len(values) != 1:
            continue
        value = next(iter(values))
        if kind in {"read", "write"}:
            rates[vm_id, timestamp][kind] = value
        else:
            series[vm_id, kind].append(value)
    for (vm_id, _), rate in rates.items():
        if "read" in rate and "write" in rate:
            series[vm_id, "disk"].append(rate["read"] + rate["write"])

    rankings: dict[str, list[dict[str, Any]]] = {"cpu": [], "memory": [], "disk": []}
    for (vm_id, kind), values in series.items():
        rankings[kind].append(
            {
                "vm_id": vm_id,
                "name": inventory[vm_id],
                "average": math.fsum(values) / len(values),
                "samples": len(values),
            }
        )
    return {
        kind: sorted(
            items, key=lambda row: (-row["average"], row["name"].casefold(), row["vm_id"])
        )[:10]
        for kind, items in rankings.items()
    }


def active_node_capacities(
    cluster: dict[str, Any],
    now: datetime,
) -> dict[str, tuple[int, int]]:
    reported_at = cluster.get("insights_event_timestamps", {}).get("3000")
    if (
        cluster.get("insights_status") != "available"
        or not reported_at
        or not timedelta() <= now - parse_datetime(reported_at) <= INSIGHTS_FRESHNESS
    ):
        return {}
    nodes = cluster.get("nodes") or []
    if len(nodes) < 2 or cluster.get("node_count") != len(nodes):
        return {}
    capacities: dict[str, tuple[int, int]] = {}
    for node in nodes:
        name, cpu, memory = (
            node["name"],
            node.get("logical_processors"),
            node.get("total_memory_bytes"),
        )
        if type(cpu) is not int or type(memory) is not int or cpu <= 0 or memory <= 0:
            return {}
        capacities[name] = (cpu, memory)
    if len({name.casefold() for name in capacities}) != len(nodes):
        return {}
    return capacities


def estimate_node_failure(
    capacities: dict[str, tuple[int, int]],
    rows: list[dict[str, Any]],
    now: datetime,
    interval_minutes: int,
) -> dict[str, Any]:
    insufficient: dict[str, Any] = {"status": "insufficient_data", "scenarios": []}
    if not capacities:
        return insufficient
    lookup: dict[str, set[str]] = defaultdict(set)
    for name in capacities:
        for label in (name.casefold(), name.split(".", maxsplit=1)[0].casefold()):
            lookup[label].add(name)
    points: dict[datetime, dict[tuple[str, str], set[float]]] = defaultdict(
        lambda: defaultdict(set)
    )
    not_aligned: set[datetime] = set()
    for row in rows:
        sample = average_sample(row, NODE_METRICS)
        if sample is None:
            continue
        kind, timestamp, value = sample
        if not now - ANALYSIS_WINDOW <= timestamp <= now:
            continue
        dimensions = normalized_dimensions(row)
        if not NODE_DIMENSIONS.intersection(dimensions):
            continue
        node = match_resource(dimensions, NODE_DIMENSIONS, lookup)
        if node is None or (kind == "memory" and value > capacities[node][1]):
            not_aligned.add(timestamp)
            continue
        points[timestamp][node, kind].add(
            value * capacities[node][0] / 100 if kind == "cpu" else value
        )

    keys = {(node, kind) for node in capacities for kind in ("cpu", "memory")}
    complete = {
        timestamp: values
        for timestamp, values in points.items()
        if timestamp not in not_aligned
        and values.keys() == keys and all(len(sample) == 1 for sample in values.values())
    }
    if not complete or now - max(complete) > timedelta(minutes=2 * interval_minutes):
        return insufficient
    interval_seconds = interval_minutes * 60
    expected = ANALYSIS_WINDOW.total_seconds() / interval_seconds
    observed_intervals = len(
        {int(timestamp.timestamp()) // interval_seconds for timestamp in complete}
    )
    if observed_intervals < math.ceil(expected * 0.8):
        return insufficient
    peak_cpu = max(
        math.fsum(next(iter(values[node, "cpu"])) for node in capacities)
        for values in complete.values()
    )
    peak_memory = max(
        math.fsum(next(iter(values[node, "memory"])) for node in capacities)
        for values in complete.values()
    )
    total_cpu = sum(cpu for cpu, _ in capacities.values())
    total_memory = sum(memory for _, memory in capacities.values())
    return {
        "status": "available",
        "last_sample_at": isoformat(max(complete)),
        "scenarios": [
            {
                "node": name,
                "cpu_margin": round(total_cpu - cpu - peak_cpu, 2),
                "memory_margin_bytes": round(total_memory - memory - peak_memory),
            }
            for name, (cpu, memory) in sorted(capacities.items())
        ],
    }
