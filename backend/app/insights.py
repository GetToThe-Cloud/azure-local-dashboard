from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from azure.monitor.query import LogsQueryStatus

INSIGHTS_EVENT_IDS = (3000, 3002, 3003, 3004)
INSIGHTS_FRESHNESS = timedelta(minutes=90)
RESOURCE_ID_BATCH_SIZE = 100
VM_STATE_FIELDS = {
    "unknown": "m_totalVmsUnknown",
    "running": "m_totalVmsRunning",
    "stopped": "m_totalVmsStopped",
    "failed": "m_totalVmsFailed",
    "paused": "m_totalVmsPaused",
    "suspended": "m_totalVmsSuspended",
    "starting": "m_totalVmsStarting",
    "snapshotting": "m_totalVmsSnapshotting",
    "saving": "m_totalVmsSaving",
    "stopping": "m_totalVmsStopping",
    "pausing": "m_totalVmsPausing",
    "resuming": "m_totalVmsResuming",
}


class InsightsQueryError(RuntimeError):
    pass


def query_insights_events(
    client: Any,
    workspace_id: str,
    cluster_ids: list[str],
) -> list[dict[str, Any]]:
    if not cluster_ids:
        return []
    records: list[dict[str, Any]] = []
    for offset in range(0, len(cluster_ids), RESOURCE_ID_BATCH_SIZE):
        resource_ids = cluster_ids[offset : offset + RESOURCE_ID_BATCH_SIZE]
        resource_literals = ", ".join(
            "'" + cluster_id.replace("'", "''") + "'" for cluster_id in resource_ids
        )
        query = f"""
        Event
        | where TimeGenerated >= ago(2h)
        | where EventID in ({", ".join(str(event_id) for event_id in INSIGHTS_EVENT_IDS)})
        | where EventLog =~ 'Microsoft-Windows-SDDC-Management/Operational'
        | where _ResourceId in~ ({resource_literals})
        | summarize arg_max(TimeGenerated, RenderedDescription) by _ResourceId, EventID
        | project TimeGenerated, EventID, _ResourceId, RenderedDescription
        """
        response = client.query_workspace(
            workspace_id=workspace_id,
            query=query,
            timespan=timedelta(hours=2),
        )
        if response.status != LogsQueryStatus.SUCCESS:
            error = getattr(response, "partial_error", None)
            code = getattr(error, "code", "PartialResult")
            raise InsightsQueryError(f"Log Analytics returned a partial result: {code}")

        for table in response.tables:
            columns = [
                column if isinstance(column, str) else getattr(column, "name", None)
                for column in table.columns
            ]
            if any(not isinstance(column, str) for column in columns):
                raise InsightsQueryError("Log Analytics returned an invalid table schema")
            records.extend(dict(zip(columns, row, strict=True)) for row in table.rows)
    return records


def snapshot_from_events(
    cluster_id: str,
    event_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    latest: dict[int, tuple[datetime, dict[str, Any]]] = {}
    for row in event_rows:
        resource_id = row.get("_ResourceId")
        if not isinstance(resource_id, str) or resource_id.casefold() != cluster_id.casefold():
            continue
        try:
            event_id = int(row.get("EventID"))
        except (TypeError, ValueError):
            continue
        if event_id not in INSIGHTS_EVENT_IDS:
            continue
        timestamp = _timestamp(row.get("TimeGenerated"))
        payload_value = row.get("RenderedDescription")
        if isinstance(payload_value, str):
            try:
                payload = json.loads(payload_value)
            except json.JSONDecodeError as error:
                raise InsightsQueryError(
                    f"Azure Local Insights event {event_id} was not valid JSON"
                ) from error
        else:
            payload = payload_value
        if not isinstance(payload, dict):
            raise InsightsQueryError(
                f"Azure Local Insights event {event_id} had an unsupported payload"
            )
        current = latest.get(event_id)
        if current is None or timestamp > current[0]:
            latest[event_id] = (timestamp, payload)

    if not latest:
        return {
            "insights_status": "no_data",
            "insights_reported_at": None,
            "insights_event_timestamps": {},
            "nodes": [],
            "volumes": [],
            "vm_states": None,
            "insights_metrics": None,
            "node_count": None,
            "vm_count": None,
            "running_vm_count": None,
            "stopped_vm_count": None,
            "total_storage_bytes": None,
            "used_storage_bytes": None,
            "active_errors": None,
            "active_warnings": None,
            "health_status": "unknown",
        }

    payloads = {event_id: payload for event_id, (_, payload) in latest.items()}
    event_timestamps = {
        str(event_id): timestamp.isoformat().replace("+00:00", "Z")
        for event_id, (timestamp, _) in latest.items()
    }
    fresh_events = {
        event_id: datetime.now(UTC) - timestamp <= INSIGHTS_FRESHNESS
        for event_id, (timestamp, _) in latest.items()
    }
    reported_at = max(timestamp for timestamp, _ in latest.values())
    insights_status = "available" if any(fresh_events.values()) else "stale"
    server_event = payloads.get(3000, {})
    volume_event = payloads.get(3002, {})
    vm_event = payloads.get(3003, {})
    cluster_event = payloads.get(3004, {})

    nodes = _nodes(server_event.get("m_servers"))
    volumes = _volumes(volume_event.get("VolumeList"))
    vm_counts = _vm_counts(vm_event)
    alert_candidates = [
        (latest[event_id][0], _alerts(payload.get("m_alerts")))
        for event_id, payload in ((3004, cluster_event), (3000, server_event))
        if event_id in payloads and fresh_events[event_id]
    ]
    alerts = next(
        (
            value
            for _, value in sorted(alert_candidates, key=lambda item: item[0], reverse=True)
            if value
        ),
        None,
    )
    total_storage = (
        _integer(cluster_event.get("m_totalVolumeSizeInBytes"))
        if fresh_events.get(3004)
        else None
    )
    used_storage = (
        _integer(cluster_event.get("m_usedVolumeSizeInBytes"))
        if fresh_events.get(3004)
        else None
    )
    if (
        total_storage is None
        and fresh_events.get(3002)
        and volumes
        and all(
            item["total_bytes"] is not None for item in volumes
        )
    ):
        total_storage = sum(item["total_bytes"] for item in volumes)
    if (
        used_storage is None
        and fresh_events.get(3002)
        and volumes
        and all(item["used_bytes"] is not None for item in volumes)
    ):
        used_storage = sum(item["used_bytes"] for item in volumes)

    health_status = "unknown"
    if insights_status == "available" and alerts:
        if alerts["critical"] > 0:
            health_status = "critical"
        elif alerts["warning"] > 0:
            health_status = "warning"
        elif alerts["healthy"] > 0:
            health_status = "healthy"

    return {
        "insights_status": insights_status,
        "insights_reported_at": reported_at.isoformat().replace("+00:00", "Z"),
        "insights_event_timestamps": event_timestamps,
        "nodes": nodes,
        "volumes": volumes,
        "vm_states": vm_counts["states"] if vm_counts and fresh_events.get(3003) else None,
        "node_count": len(nodes)
        if isinstance(server_event.get("m_servers"), list) and fresh_events.get(3000)
        else None,
        "vm_count": vm_counts["total"] if vm_counts and fresh_events.get(3003) else None,
        "running_vm_count": vm_counts["running"]
        if vm_counts and fresh_events.get(3003)
        else None,
        "stopped_vm_count": vm_counts["stopped"]
        if vm_counts and fresh_events.get(3003)
        else None,
        "total_storage_bytes": total_storage,
        "used_storage_bytes": used_storage,
        "active_errors": alerts["critical"] if alerts else None,
        "active_warnings": alerts["warning"] if alerts else None,
        "health_status": health_status,
        "insights_metrics": {
            "cpu_usage_percent": _number(cluster_event.get("m_cpuUsage")),
            "used_memory_bytes": _integer(cluster_event.get("m_usedMemoryInBytes")),
        }
        if 3004 in payloads and fresh_events.get(3004)
        else None,
    }


def _timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise InsightsQueryError(
                "Azure Local Insights returned an invalid timestamp"
            ) from error
    else:
        raise InsightsQueryError("Azure Local Insights returned an invalid timestamp")
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number >= 0 else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _health(value: Any) -> str:
    return {
        0: "healthy",
        1: "warning",
        2: "critical",
        255: "unknown",
    }.get(_integer(value), "unknown")


def _nodes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    nodes: list[dict[str, Any]] = []
    for node in value:
        if not isinstance(node, dict):
            continue
        name = node.get("m_name")
        if not isinstance(name, str) or not name.strip():
            continue
        nodes.append(
            {
                "name": name,
                "health_status": _health(node.get("m_statusCategory")),
                "status_codes": [
                    code
                    for code in node.get("m_status", [])
                    if isinstance(code, int) and not isinstance(code, bool)
                ]
                if isinstance(node.get("m_status"), list)
                else [],
                "cpu_usage_percent": _number(node.get("m_totalProcessorsUsedPercentage")),
                "total_memory_bytes": _integer(node.get("m_totalPhysicalMemoryInBytes")),
                "used_memory_bytes": _integer(node.get("m_usedPhysicalMemoryInBytes")),
                "uptime_seconds": _integer(node.get("m_uptimeInSeconds")),
                "logical_processors": _integer(node.get("m_totalLogicalProcessors")),
                "os_version": node.get("m_osVersion")
                if isinstance(node.get("m_osVersion"), str)
                else None,
            }
        )
    return nodes


def _volumes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    volumes: list[dict[str, Any]] = []
    for volume in value:
        if not isinstance(volume, dict):
            continue
        volume_id = volume.get("m_Id")
        name = volume.get("m_Label")
        if not isinstance(volume_id, str) or not isinstance(name, str):
            continue
        volumes.append(
            {
                "id": volume_id,
                "name": name,
                "path": volume.get("m_Path")
                if isinstance(volume.get("m_Path"), str)
                else None,
                "health_status": _health(volume.get("m_StatusCategory")),
                "total_bytes": _integer(volume.get("m_Size")),
                "used_bytes": _integer(volume.get("m_SizeUsed")),
                "used_percent": _percent(
                    _integer(volume.get("m_SizeUsed")),
                    _integer(volume.get("m_Size")),
                ),
                "iops": _number(volume.get("m_TotalIops")),
                "throughput_bytes_per_second": _number(volume.get("m_TotalThroughput")),
                "average_latency_seconds": _number(volume.get("m_AverageLatency")),
            }
        )
    return volumes


def _percent(used: int | None, total: int | None) -> float | None:
    if used is None or total is None or total <= 0:
        return None
    return round(used / total * 100, 1)


def _vm_counts(event: dict[str, Any]) -> dict[str, Any] | None:
    fields = {name: _integer(event.get(field)) for name, field in VM_STATE_FIELDS.items()}
    if any(value is None for value in fields.values()):
        return None
    states = {name: int(value) for name, value in fields.items()}
    return {
        "states": states,
        "total": sum(states.values()),
        "running": states["running"],
        "stopped": states["stopped"],
    }


def _alerts(value: Any) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    fields = {
        "unknown": _integer(value.get("m_totalUnknown")),
        "healthy": _integer(value.get("m_totalHealthy")),
        "warning": _integer(value.get("m_totalWarning")),
        "critical": _integer(value.get("m_totalCritical")),
    }
    if any(count is None for count in fields.values()):
        return None
    return {name: int(count) for name, count in fields.items()}
