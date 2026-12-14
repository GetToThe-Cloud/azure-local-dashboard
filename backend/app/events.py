from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from azure.monitor.query import LogsQueryStatus

EVENT_LOGS = (
    "Microsoft-Windows-Health/Operational",
    "Microsoft-Windows-SDDC-Management/Operational",
)
RESOURCE_ID_BATCH_SIZE = 100


class EventQueryError(RuntimeError):
    pass


def query_daily_health_events(
    client: Any,
    workspace_id: str,
    cluster_ids: list[str],
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for offset in range(0, len(cluster_ids), RESOURCE_ID_BATCH_SIZE):
        resource_ids = cluster_ids[offset : offset + RESOURCE_ID_BATCH_SIZE]
        resource_literals = ", ".join(
            "'" + resource_id.replace("'", "''") + "'" for resource_id in resource_ids
        )
        query = f"""
        Event
        | where TimeGenerated between (
            datetime({_kusto_datetime(start)}) .. datetime({_kusto_datetime(end)})
        )
        | where _ResourceId in~ ({resource_literals})
        | where EventLog in~ ({_event_log_literals()})
        | where EventLevelName in~ ('Critical', 'Error', 'Warning')
        | summarize count = count() by _ResourceId, day = bin(TimeGenerated, 1d),
            severity = tolower(EventLevelName)
        """
        response = client.query_workspace(
            workspace_id=workspace_id,
            query=query,
            timespan=end.astimezone(UTC) - start.astimezone(UTC),
        )
        if response.status != LogsQueryStatus.SUCCESS:
            raise EventQueryError("Log Analytics returned a partial daily event result")
        for table in response.tables:
            columns = [
                column if isinstance(column, str) else getattr(column, "name", None)
                for column in table.columns
            ]
            if any(not isinstance(column, str) for column in columns):
                raise EventQueryError("Log Analytics returned an invalid table schema")
            records.extend(dict(zip(columns, row, strict=True)) for row in table.rows)
    return records


def query_health_events(
    client: Any,
    workspace_id: str,
    cluster_ids: list[str],
    start: datetime,
    end: datetime,
    limit: int,
    levels: list[str] | None = None,
) -> list[dict[str, Any]]:
    if not cluster_ids:
        return []
    selected_levels = levels or ["Critical", "Error", "Warning"]
    if not selected_levels or any(
        level not in {"Critical", "Error", "Warning"} for level in selected_levels
    ):
        raise ValueError("Unsupported event severity")
    records: list[dict[str, Any]] = []
    for offset in range(0, len(cluster_ids), RESOURCE_ID_BATCH_SIZE):
        resource_ids = cluster_ids[offset : offset + RESOURCE_ID_BATCH_SIZE]
        resource_literals = ", ".join(
            "'" + resource_id.replace("'", "''") + "'" for resource_id in resource_ids
        )
        level_literals = ", ".join("'" + level + "'" for level in selected_levels)
        query = f"""
        Event
        | where TimeGenerated between (
            datetime({_kusto_datetime(start)}) .. datetime({_kusto_datetime(end)})
        )
        | where _ResourceId in~ ({resource_literals})
        | where EventLog in~ ({_event_log_literals()})
        | where EventLevelName in~ ({level_literals})
        | extend event_message = iff(
            isempty(RenderedDescription),
            Message,
            RenderedDescription
        )
        | summarize
            first_seen = min(TimeGenerated),
            last_seen = max(TimeGenerated),
            occurrence_count = count(),
            arg_max(
                TimeGenerated,
                Computer,
                Source,
                EventData,
                ParameterXml,
                Message
            )
            by _ResourceId, EventID, EventLog, EventLevelName, event_message
        | project
            _ResourceId,
            EventID,
            EventLog,
            EventLevelName,
            event_message,
            first_seen,
            last_seen,
            occurrence_count,
            Computer,
            Source,
            EventData,
            ParameterXml,
            Message
        | order by last_seen desc
        | take {limit}
        """
        response = client.query_workspace(
            workspace_id=workspace_id,
            query=query,
            timespan=end.astimezone(UTC) - start.astimezone(UTC),
        )
        if response.status != LogsQueryStatus.SUCCESS:
            error = getattr(response, "partial_error", None)
            code = getattr(error, "code", "PartialResult")
            raise EventQueryError(f"Log Analytics returned a partial result: {code}")

        for table in response.tables:
            columns = [
                column if isinstance(column, str) else getattr(column, "name", None)
                for column in table.columns
            ]
            if any(not isinstance(column, str) for column in columns):
                raise EventQueryError("Log Analytics returned an invalid table schema")
            records.extend(dict(zip(columns, row, strict=True)) for row in table.rows)
    return records


def normalize_event(
    row: dict[str, Any],
    cluster_name: str | None = None,
    cluster_id: str | None = None,
) -> dict[str, Any] | None:
    resource_id = row.get("_ResourceId")
    if not isinstance(resource_id, str):
        return None
    try:
        event_id = int(row.get("EventID"))
        first_seen = _datetime(row.get("first_seen"))
        last_seen = _datetime(row.get("last_seen"))
    except (TypeError, ValueError):
        return None
    level = str(row.get("EventLevelName") or "").casefold()
    if level not in {"critical", "error", "warning"}:
        return None
    message = row.get("event_message") or row.get("Message")
    if not isinstance(message, str):
        message = ""
    event_log = row.get("EventLog")
    source = row.get("Source")
    computer = row.get("Computer")
    event_data = row.get("EventData")
    parameter_xml = row.get("ParameterXml")
    raw = {
        "event_data": event_data if isinstance(event_data, str) else None,
        "parameter_xml": parameter_xml if isinstance(parameter_xml, str) else None,
        "message": row.get("Message") if isinstance(row.get("Message"), str) else None,
    }
    identity = json.dumps(
        [
            resource_id.casefold(),
            event_id,
            str(event_log or "").casefold(),
            level,
            str(computer or "").casefold(),
            str(source or "").casefold(),
            message,
            raw["event_data"],
        ],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    occurrence_count = row.get("occurrence_count")
    try:
        occurrence_count = max(1, int(occurrence_count))
    except (TypeError, ValueError, OverflowError):
        occurrence_count = 1
    return {
        "id": hashlib.sha256(identity.encode()).hexdigest(),
        "event_id": event_id,
        "severity": level,
        "timestamp": last_seen.isoformat().replace("+00:00", "Z"),
        "first_seen": first_seen.isoformat().replace("+00:00", "Z"),
        "last_seen": last_seen.isoformat().replace("+00:00", "Z"),
        "occurrence_count": occurrence_count,
        "cluster_id": cluster_id or resource_id,
        "cluster_name": cluster_name or resource_id,
        "node": computer if isinstance(computer, str) else None,
        "message": message,
        "source": source if isinstance(source, str) else event_log,
        "resource_id": resource_id,
        "raw_properties": raw,
    }


def _event_log_literals() -> str:
    return ", ".join("'" + name.replace("'", "''") + "'" for name in EVENT_LOGS)


def _kusto_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Event query timestamps must include a timezone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("Invalid event timestamp")
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)
