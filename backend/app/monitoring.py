from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

logger = logging.getLogger(__name__)

AVERAGE_METRICS = {
    "percentage cpu",
    "percentage cpu guest",
    "percentage cpu host",
    "vm percentage cpu",
    "memory total",
    "memory available",
    "memory used",
    "used memory bytes",
    "vm memory assigned",
    "vm memory available",
    "vm memory used",
    "vm memory maximum",
    "vm memory minimum",
    "vm memory startup",
    "vm memory total",
    "physicaldisk capacity size total",
    "physicaldisk capacity size used",
    "volume size total",
    "volume size available",
}

DOCUMENTED_CLUSTER_METRICS = (
    "Percentage CPU",
    "Percentage CPU Guest",
    "Percentage CPU Host",
    "Memory Total",
    "Memory Available",
    "Memory Used",
    "Percentage Memory",
    "Percentage Memory Guest",
    "Percentage Memory Host",
    "Csvcache Read Hit",
    "Csvcache Read Hitrate",
    "Csvcache Read Miss",
    "Storage Degraded",
    "Physicaldisk Read Operations/Sec",
    "Physicaldisk Write Operations/Sec",
    "Physicaldisk Read and Write Operations/Sec",
    "Physicaldisk Read Bytes/Sec",
    "Physicaldisk Write Bytes/Sec",
    "Physicaldisk Read and Write",
    "Physicaldisk Latency Read",
    "Physicaldisk Latency Write",
    "Physicaldisk Latency Average",
    "Physicaldisk Capacity Size Total",
    "Physicaldisk Capacity Size Used",
    "Network In/Sec",
    "Network Out/Sec",
    "Network Total/Sec",
    "Netadapter Bandwidth Rdma Inbound",
    "Netadapter Bandwidth Rdma Outbound",
    "Netadapter Bandwidth Rdma Total",
    "VHD Read Operations/Sec",
    "VHD Write Operations/Sec",
    "VHD Read and Write Operations/Sec",
    "VHD Read Bytes/Sec",
    "VHD Write Bytes/Sec",
    "VHD Read and Write Bytes/Sec",
    "VHD Latency Average",
    "VHD Size Current",
    "VHD Size Maximum",
    "VM Percentage CPU",
    "VM Memory Assigned",
    "VM Memory Available",
    "VM Memory Used",
    "VM Memory Maximum",
    "VM Memory Minimum",
    "VM Memory Pressure",
    "VM Memory Startup",
    "VM Memory Total",
    "Vmnetworkadapter Network In/Sec",
    "Vmnetworkadapter Network Out/Sec",
    "Vmnetworkadapter Network In and Out/Sec",
    "Percentage GPU",
    "Percentage GPU Memory",
    "GPU Temperature",
    "GPU Graphics Clock Speed",
    "GPU Memory Clock speed",
    "Disk Read Bytes/Sec",
    "Disk Write Bytes/Sec",
    "Disk Read Operations/Sec",
    "Disk Write Operations/Sec",
    "Disk Read and Write Operations/Sec",
    "Disk Read and Write",
    "Volume Latency Read",
    "Volume Latency Write",
    "Volume Latency Average",
    "Volume Size Total",
    "Volume Size Available",
    "Used Memory Bytes",
)


class HistoryUnavailable(RuntimeError):
    pass


class BlobMonitoringStore:
    def __init__(
        self,
        endpoint: str | None,
        metric_container: str,
        summary_container: str,
    ) -> None:
        self.endpoint = endpoint
        self.metric_container = metric_container
        self.summary_container = summary_container
        self._service = None
        if endpoint:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient

            self._service = BlobServiceClient(
                account_url=endpoint,
                credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
            )

    def get_lock_blob(self) -> Any:
        if self._service is None:
            raise RuntimeError("Blob storage is required for collection")
        return self._service.get_blob_client(
            container=self.summary_container,
            blob="collector.lock",
        )

    def read_summary(self) -> dict[str, Any]:
        if self._service is None:
            return empty_summary()

        from azure.core.exceptions import ResourceNotFoundError

        blob = self._service.get_blob_client(container=self.summary_container, blob="latest.json")
        try:
            payload = blob.download_blob().readall()
        except ResourceNotFoundError:
            return empty_summary()
        return json.loads(payload)

    def write_summary(self, summary: dict[str, Any]) -> None:
        if self._service is None:
            raise RuntimeError("Blob storage is required for collection")

        from azure.storage.blob import ContentSettings

        blob = self._service.get_blob_client(container=self.summary_container, blob="latest.json")
        blob.upload_blob(
            json.dumps(summary, separators=(",", ":"), allow_nan=False).encode(),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/json"),
        )

    def read_vm_inventory_history(self, cluster_id: str) -> dict[str, Any] | None:
        if self._service is None:
            raise HistoryUnavailable("VM inventory history storage is not configured")
        from azure.core.exceptions import ResourceNotFoundError

        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        path = f"vm-history/{cluster_hash}.json"
        try:
            payload = self._service.get_blob_client(self.summary_container, path).download_blob()
            return json.loads(payload.readall())
        except ResourceNotFoundError:
            return None

    def write_vm_inventory_history(self, cluster_id: str, state: dict[str, Any]) -> None:
        if self._service is None:
            raise HistoryUnavailable("VM inventory history storage is not configured")
        from azure.storage.blob import ContentSettings

        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        path = f"vm-history/{cluster_hash}.json"
        self._service.get_blob_client(self.summary_container, path).upload_blob(
            json.dumps(state, separators=(",", ":"), allow_nan=False).encode(),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/json"),
        )

    def write_metrics(
        self,
        cluster_id: str,
        batch_end: datetime,
        rows: list[dict[str, Any]],
    ) -> str | None:
        if self._service is None:
            raise RuntimeError("Blob storage is required for collection")
        if not rows:
            return None

        import pyarrow as pa
        import pyarrow.parquet as pq
        from azure.storage.blob import ContentSettings

        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        day = batch_end.astimezone(UTC)
        path = (
            f"cluster={cluster_hash}/year={day:%Y}/month={day:%m}/day={day:%d}/"
            f"metrics-{day:%Y%m%dT%H%M%SZ}.parquet"
        )
        table = pa.Table.from_pylist(rows)
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression="zstd", use_dictionary=True)
        blob = self._service.get_blob_client(container=self.metric_container, blob=path)
        blob.upload_blob(
            buffer.getvalue(),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/vnd.apache.parquet"),
        )
        return path

    def compact_metrics_day(self, cluster_id: str, day: date) -> int:
        if self._service is None:
            raise RuntimeError("Blob storage is required for metric compaction")

        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        prefix = (
            f"cluster={cluster_hash}/year={day:%Y}/month={day:%m}/day={day:%d}/"
        )
        canonical_path = f"{prefix}metrics.parquet"
        container = self._service.get_container_client(self.metric_container)
        blob_names = sorted(
            item.name for item in container.list_blobs(name_starts_with=prefix)
        )
        if not blob_names or blob_names == [canonical_path]:
            return 0

        with tempfile.TemporaryDirectory(prefix="ops-compact-") as directory:
            local_files = []
            for index, blob_name in enumerate(blob_names):
                destination = Path(directory) / f"{index}.parquet"
                destination.write_bytes(container.download_blob(blob_name).readall())
                local_files.append(str(destination))

            paths = ", ".join(
                "'" + path.replace("'", "''") + "'" for path in local_files
            )
            output_path = Path(directory) / "compacted.parquet"
            output_sql_path = str(output_path).replace("'", "''")
            with duckdb.connect(":memory:") as connection:
                connection.execute(
                    f"""
                    COPY (
                        SELECT DISTINCT timestamp, cluster_id, metric_name, unit,
                               aggregation, value, dimensions_json
                        FROM read_parquet([{paths}], union_by_name = true)
                        ORDER BY timestamp, metric_name, aggregation, dimensions_json
                    )
                    TO '{output_sql_path}'
                    (FORMAT PARQUET, COMPRESSION ZSTD)
                    """
                )

            canonical_blob = self._service.get_blob_client(
                container=self.metric_container,
                blob=canonical_path,
            )
            from azure.storage.blob import ContentSettings

            canonical_blob.upload_blob(
                output_path.read_bytes(),
                overwrite=True,
                content_settings=ContentSettings(content_type="application/vnd.apache.parquet"),
            )
            for blob_name in blob_names:
                if blob_name != canonical_path:
                    container.delete_blob(blob_name)

        return len(blob_names)

    def compact_metrics_history(self, cluster_id: str) -> list[date]:
        if self._service is None:
            raise RuntimeError("Blob storage is required for metric compaction")

        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        prefix = f"cluster={cluster_hash}/"
        container = self._service.get_container_client(self.metric_container)
        days = {
            item_date
            for item in container.list_blobs(name_starts_with=prefix)
            if (item_date := parquet_blob_date(item.name)) is not None
        }
        compacted_days = sorted(days)
        for day in compacted_days:
            self.compact_metrics_day(cluster_id, day)
        return compacted_days

    def query_history(
        self,
        cluster_id: str,
        start: datetime,
        end: datetime,
        metric_names: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if self._service is None:
            raise HistoryUnavailable("Historical storage is not configured")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("A valid UTC date range is required")
        if end - start > timedelta(days=365):
            raise ValueError("History requests are limited to 365 days")

        start_utc = start.astimezone(UTC)
        end_utc = end.astimezone(UTC)
        cluster_hash = hashlib.sha256(cluster_id.casefold().encode()).hexdigest()[:32]
        container = self._service.get_container_client(self.metric_container)
        blobs: list[str] = []
        month = date(start_utc.year, start_utc.month, 1)
        last_month = date(end_utc.year, end_utc.month, 1)
        while month <= last_month:
            prefix = (
                f"cluster={cluster_hash}/year={month:%Y}/month={month:%m}/"
            )
            for item in container.list_blobs(name_starts_with=prefix):
                item_date = parquet_blob_date(item.name)
                if item_date and start_utc.date() <= item_date <= end_utc.date():
                    blobs.append(item.name)
            month = (
                date(month.year + 1, 1, 1)
                if month.month == 12
                else date(month.year, month.month + 1, 1)
            )
        if not blobs:
            return []

        with tempfile.TemporaryDirectory(prefix="ops-history-") as directory:
            def download(item: tuple[int, str]) -> tuple[int, bytes]:
                index, blob_name = item
                return index, container.download_blob(blob_name).readall()

            local_files = [str(Path(directory) / f"{index}.parquet") for index in range(len(blobs))]
            with ThreadPoolExecutor(max_workers=min(8, len(blobs))) as executor:
                for index, payload in executor.map(download, enumerate(blobs)):
                    Path(local_files[index]).write_bytes(payload)

            paths = ", ".join("'" + path.replace("'", "''") + "'" for path in local_files)
            metric_filter = ""
            parameters: list[Any] = [
                cluster_id,
                start_utc,
                end_utc,
            ]
            if metric_names:
                placeholders = ", ".join("?" for _ in metric_names)
                metric_filter = f"AND lower(metric_name) IN ({placeholders})"
                parameters.extend(name.casefold() for name in metric_names)
            query = f"""
                SELECT DISTINCT timestamp, cluster_id, metric_name, unit, aggregation,
                       value, dimensions_json
                FROM read_parquet([{paths}], union_by_name = true)
                WHERE lower(cluster_id) = lower(?)
                  AND timestamp >= ? AND timestamp <= ?
                  {metric_filter}
                ORDER BY timestamp, metric_name, aggregation
            """
            with duckdb.connect(":memory:") as connection:
                cursor = connection.execute(query, parameters)
                columns = [description[0] for description in cursor.description]
                return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def parquet_blob_date(blob_name: str) -> date | None:
    parts = blob_name.split("/")
    try:
        values = {part.split("=", 1)[0]: part.split("=", 1)[1] for part in parts if "=" in part}
        return date(
            int(values["year"]),
            int(values["month"]),
            int(values["day"]),
        )
    except (KeyError, ValueError):
        return None


def empty_summary() -> dict[str, Any]:
    return {
        "generated_at": None,
        "last_successful_collection": None,
        "collection_failures": [],
        "update_collection_failures": [],
        "clusters": [],
    }


def summarize_cluster(
    resource: dict[str, Any],
    last_collected_at: str | None,
    latest_metrics: dict[str, dict[str, Any]],
    latest_metric_series: list[dict[str, Any]] | None = None,
    storage_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Keep unknown values explicit; ARM resource shape alone does not prove health."""
    total_storage_bytes, used_storage_bytes = storage_values_from_metrics(
        latest_metrics,
        storage_rows,
    )
    return {
        "id": resource["id"],
        "name": resource["name"],
        "subscription_id": resource.get("subscriptionId"),
        "resource_group": resource.get("resourceGroup"),
        "location": resource.get("location"),
        "health_status": "unknown",
        "node_count": None,
        "vm_count": None,
        "total_storage_bytes": total_storage_bytes,
        "used_storage_bytes": used_storage_bytes,
        "storage_used_percent": None,
        "active_errors": None,
        "active_warnings": None,
        "current_version": None,
        "available_version": None,
        "update_status": "unavailable",
        "update_summary_state": None,
        "update_last_checked_at": None,
        "last_successful_update_at": None,
        "updates_collected_at": None,
        "update_collection_attempted_at": None,
        "update_collection_status": "unavailable",
        "update_collection_error": None,
        "update_health_state": None,
        "updates": [],
        "update_runs": [],
        "last_collected_at": last_collected_at,
        "latest_metrics": latest_metrics,
        "latest_metric_series": latest_metric_series or [],
        "arc_node_resource_ids": resource.get("arc_node_resource_ids", []),
        "insights_status": "unconfigured",
        "insights_reported_at": None,
        "nodes": [],
        "volumes": [],
        "vm_states": None,
        "virtual_machines": resource.get("virtual_machines", []),
        "vm_inventory_status": resource.get("vm_inventory_status", "unavailable"),
        "vm_inventory_checked_at": resource.get("vm_inventory_checked_at"),
        "insights_metrics": None,
    }


def storage_values_from_metrics(
    latest_metrics: dict[str, dict[str, Any]],
    storage_rows: list[dict[str, Any]] | None = None,
) -> tuple[int | float | None, int | float | None]:
    if storage_rows:
        for point in reversed(build_storage_history("", "", storage_rows)):
            used = point["used_bytes"]
            total = point["total_bytes"]
            if _valid_storage_values(used, total):
                return total, used
        return None, None

    values = {
        name.casefold(): item
        for name, item in latest_metrics.items()
        if isinstance(item, dict)
    }
    total_item = values.get("volume size total", {})
    available_item = values.get("volume size available", {})
    total = total_item.get("value")
    available = available_item.get("value")
    if (
        str(total_item.get("aggregation") or "Average").casefold() == "average"
        and str(available_item.get("aggregation") or "Average").casefold() == "average"
        and type(total) in (int, float)
        and type(available) in (int, float)
        and math.isfinite(total)
        and math.isfinite(available)
        and total >= 0
        and available >= 0
        and available <= total
    ):
        return total, total - available

    return None, None


def _valid_storage_values(used: Any, total: Any) -> bool:
    return (
        type(used) in (int, float)
        and type(total) in (int, float)
        and math.isfinite(used)
        and math.isfinite(total)
        and used >= 0
        and total >= used
    )


def last_metric_values(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            dimensions = json.loads(row.get("dimensions_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(dimensions, dict) or any(
            str(name).casefold() != "cluster" for name in dimensions
        ):
            continue
        name = row["metric_name"]
        current = latest.get(name)
        if current is None or row["timestamp"] > current["timestamp"]:
            latest[name] = {
                "value": row["value"],
                "unit": row["unit"],
                "aggregation": row["aggregation"],
                "timestamp": row["timestamp"].isoformat().replace("+00:00", "Z"),
            }
    return latest


def latest_metric_series(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        dimensions_json = row.get("dimensions_json") or "{}"
        key = (row["metric_name"], row["aggregation"], dimensions_json)
        current = latest.get(key)
        if current is None or row["timestamp"] > current["timestamp"]:
            latest[key] = {
                "metric_name": row["metric_name"],
                "unit": row["unit"],
                "aggregation": row["aggregation"],
                "value": row["value"],
                "timestamp": row["timestamp"].isoformat().replace("+00:00", "Z"),
                "dimensions_json": dimensions_json,
            }
    return sorted(
        latest.values(),
        key=lambda item: (
            item["metric_name"].casefold(),
            item["dimensions_json"],
            item["aggregation"].casefold(),
        ),
    )


def build_storage_history(
    cluster_id: str,
    cluster_name: str,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[datetime, tuple[tuple[str, str], ...]], dict[str, list[float]]] = {}
    for row in rows:
        metric_name = {
            "volume size total": "Volume Size Total",
            "volume size available": "Volume Size Available",
        }.get(str(row.get("metric_name", "")).casefold())
        if metric_name is None:
            continue
        aggregation = row.get("aggregation")
        if isinstance(aggregation, str) and aggregation.casefold() != "average":
            continue
        timestamp = row.get("timestamp")
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(timestamp, datetime):
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        else:
            timestamp = timestamp.astimezone(UTC)
        dimensions = row.get("dimensions_json") or "{}"
        value = row.get("value")
        if type(value) not in (int, float) or not math.isfinite(value):
            continue
        try:
            parsed_dimensions = json.loads(dimensions) if isinstance(dimensions, str) else {}
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed_dimensions, dict):
            continue
        volume_dimensions = tuple(
            sorted(
                (str(name).casefold(), str(dimension_value))
                for name, dimension_value in parsed_dimensions.items()
                if str(name).casefold() not in {"clustername", "clusternodename", "cluster"}
            )
        )
        grouped.setdefault((timestamp, volume_dimensions), {}).setdefault(
            metric_name, []
        ).append(float(value))

    by_timestamp: dict[datetime, list[dict[str, float]]] = {}
    for (timestamp, _), values in grouped.items():
        by_timestamp.setdefault(timestamp, []).append(
            {name: sum(samples) / len(samples) for name, samples in values.items()}
        )

    points = []
    for timestamp, volume_values in by_timestamp.items():
        if not all(
            "Volume Size Total" in values and "Volume Size Available" in values
            for values in volume_values
        ):
            points.append(_unknown_storage_point(cluster_id, cluster_name, timestamp))
            continue
        total_bytes = sum(values["Volume Size Total"] for values in volume_values)
        available_bytes = sum(values["Volume Size Available"] for values in volume_values)
        used_bytes = total_bytes - available_bytes
        used_percent = used_bytes / total_bytes * 100 if total_bytes > 0 else None
        if used_bytes < 0 or available_bytes < 0 or used_percent is None:
            points.append(_unknown_storage_point(cluster_id, cluster_name, timestamp))
            continue
        points.append(
            {
                "cluster_id": cluster_id,
                "cluster_name": cluster_name,
                "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
                "used_bytes": used_bytes,
                "total_bytes": total_bytes,
                "used_percent": round(used_percent, 1),
            }
        )
    return sorted(points, key=lambda point: point["timestamp"])


def _unknown_storage_point(
    cluster_id: str,
    cluster_name: str,
    timestamp: datetime,
) -> dict[str, Any]:
    return {
        "cluster_id": cluster_id,
        "cluster_name": cluster_name,
        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        "used_bytes": None,
        "total_bytes": None,
        "used_percent": None,
    }


def documented_metric_names(definitions: list[Any]) -> list[tuple[str, str]]:
    """Return only documented metrics actually offered by this Azure resource."""
    supported = {name.casefold() for name in DOCUMENTED_CLUSTER_METRICS}
    result: list[tuple[str, str]] = []
    for definition in definitions:
        metric_name = getattr(definition, "name", None)
        rest_name = getattr(metric_name, "value", None)
        display_name = (
            getattr(metric_name, "localized_value", None)
            or getattr(metric_name, "localizedValue", None)
            or rest_name
        )
        if not rest_name or not display_name or display_name.casefold() not in supported:
            continue
        aggregations = [
            _aggregation_name(item)
            for item in (getattr(definition, "supported_aggregation_types", None) or [])
        ]
        primary = _aggregation_name(
            getattr(definition, "primary_aggregation_type", None)
        )
        if display_name.casefold() in AVERAGE_METRICS and "Average" in aggregations:
            primary = "Average"
        elif (
            display_name.casefold() in AVERAGE_METRICS
            and "memory" in display_name.casefold()
            and primary in {"Total", "Count"}
        ):
            primary = next(
                (item for item in ("Maximum", "Minimum") if item in aggregations), ""
            )
            if not primary:
                logger.warning(
                    "Ignoring memory capacity metric without gauge aggregation: %s", rest_name
                )
                continue
        aggregation = (
            primary
            if primary in aggregations
            else next((item for item in aggregations if item == "Average"), "")
        )
        if aggregation:
            result.append((rest_name, aggregation))
    return result


def metric_dimension_filter(definition: Any) -> str | None:
    dimensions = getattr(definition, "dimensions", None) or []
    names = []
    for dimension in dimensions:
        name = (
            dimension
            if isinstance(dimension, str)
            else getattr(dimension, "value", None)
        )
        if name:
            names.append(str(name))
    return " and ".join(f"{name} eq '*'" for name in names) or None


def _aggregation_name(value: Any) -> str:
    name = str(getattr(value, "value", value) or "").split(".")[-1].title()
    return "Total" if name.casefold() == "sum" else name


def metric_rows(
    cluster_id: str,
    metrics: list[Any],
    requested_aggregation: str | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for metric in metrics:
        name = getattr(metric, "name", None)
        metric_name = (
            getattr(name, "localized_value", None)
            or getattr(name, "localizedValue", None)
            or getattr(name, "value", None)
        )
        if not metric_name:
            continue
        unit_value = getattr(metric, "unit", None)
        unit = str(getattr(unit_value, "value", unit_value) or "Unknown").split(".")[-1]
        for timeseries in getattr(metric, "timeseries", None) or []:
            dimensions = {
                str(getattr(item.name, "value", item.name)): item.value
                for item in (getattr(timeseries, "metadatavalues", None) or [])
            }
            for point in getattr(timeseries, "data", None) or []:
                timestamp = getattr(point, "time_stamp", None)
                if timestamp is None:
                    continue
                aggregations = (
                    (requested_aggregation.casefold(),)
                    if requested_aggregation
                    else ("average", "minimum", "maximum", "total", "count")
                )
                for aggregation in aggregations:
                    value = getattr(point, aggregation, None)
                    if value is None:
                        continue
                    numeric_value = float(value)
                    if not math.isfinite(numeric_value):
                        logger.warning(
                            "Ignoring non-finite Azure Monitor value: metric=%s aggregation=%s",
                            metric_name,
                            aggregation,
                        )
                        continue
                    rows.append(
                        {
                            "timestamp": timestamp.astimezone(UTC),
                            "cluster_id": cluster_id,
                            "metric_name": metric_name,
                            "unit": unit,
                            "aggregation": aggregation.title(),
                            "value": numeric_value,
                            "dimensions_json": json.dumps(
                                dimensions, separators=(",", ":"), sort_keys=True
                            ),
                        }
                    )
    return rows
