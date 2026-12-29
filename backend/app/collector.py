from __future__ import annotations

import json
import logging
import os
import sys
import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any

from azure.core.exceptions import AzureError, HttpResponseError, ResourceExistsError
from azure.identity import DefaultAzureCredential
from azure.mgmt.monitor import MonitorManagementClient
from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest, QueryRequestOptions
from azure.monitor.query import LogsQueryClient

from app.insights import InsightsQueryError, query_insights_events, snapshot_from_events
from app.monitoring import (
    BlobMonitoringStore,
    documented_metric_names,
    last_metric_values,
    latest_metric_series,
    metric_dimension_filter,
    metric_rows,
    summarize_cluster,
)
from app.release_updates import refresh_release_status
from app.repository import StateRepository, create_repository
from app.security import isoformat, parse_datetime
from app.settings import Settings
from app.updates import (
    AzureLocalUpdateClient,
    collect_cluster_updates,
    update_collection_error_code,
    update_collection_failure_status,
)
from app.vm_inventory_history import record_vm_inventory

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("azure_local_collector")
METRIC_NAME_BATCH_SIZE = 20
CLUSTER_NODE_ID_BATCH_SIZE = 100
METRICS_COMPACTION_KEY = "monitoring:metrics_compacted_through"


class CollectorAlreadyRunning(RuntimeError):
    pass


class CollectorLease:
    def __init__(self, monitoring_store: BlobMonitoringStore) -> None:
        self.blob = monitoring_store.get_lock_blob()
        try:
            self.blob.upload_blob(b"", overwrite=False)
        except ResourceExistsError:
            pass
        try:
            self.lease = self.blob.acquire_lease(lease_duration=60)
        except HttpResponseError as error:
            if error.status_code == 409:
                raise CollectorAlreadyRunning from error
            raise
        self._stop = threading.Event()
        self._lost: AzureError | None = None
        self._thread = threading.Thread(target=self._renew, daemon=True)

    def __enter__(self) -> CollectorLease:
        self._thread.start()
        return self

    def __exit__(self, error_type: Any, error: Any, traceback: Any) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        try:
            self.lease.release()
        except AzureError:
            if error is None:
                raise
            logger.error("Unable to release collector lease after a failed run")

    def ensure_owned(self) -> None:
        if self._lost is not None:
            raise RuntimeError("Collector lease was lost") from self._lost

    def _renew(self) -> None:
        while not self._stop.wait(25):
            try:
                self.lease.renew()
            except AzureError as error:
                self._lost = error
                return


def discover_clusters(
    client: ResourceGraphClient,
    subscriptions: tuple[str, ...],
) -> list[dict[str, Any]]:
    request = QueryRequest(
        subscriptions=list(subscriptions),
        query=(
            "Resources "
            "| where type =~ 'microsoft.azurestackhci/clusters' "
            "| project id, name, subscriptionId, resourceGroup, location, tags"
        ),
        options=QueryRequestOptions(top=1000),
    )
    resources: list[dict[str, Any]] = []
    while True:
        result = client.resources(request)
        resources.extend(result.data)
        if not result.skip_token:
            return resources
        request.options.skip_token = result.skip_token


def discover_cluster_nodes(
    client: ResourceGraphClient,
    subscriptions: tuple[str, ...],
    cluster_resources: list[dict[str, Any]],
) -> dict[str, list[str]]:
    cluster_ids = [
        resource["id"] for resource in cluster_resources if isinstance(resource.get("id"), str)
    ]
    nodes_by_cluster: dict[str, list[str]] = {
        cluster_id.casefold(): [] for cluster_id in cluster_ids
    }
    for offset in range(0, len(cluster_ids), CLUSTER_NODE_ID_BATCH_SIZE):
        cluster_batch = cluster_ids[offset : offset + CLUSTER_NODE_ID_BATCH_SIZE]
        resource_literals = ", ".join(json.dumps(cluster_id) for cluster_id in cluster_batch)
        request = QueryRequest(
            subscriptions=list(subscriptions),
            query=(
                "Resources "
                "| where type =~ 'microsoft.hybridcompute/machines' "
                "| extend parentClusterResourceId = tostring(properties.parentClusterResourceId) "
                f"| where parentClusterResourceId in~ ({resource_literals}) "
                "| project id, parentClusterResourceId"
            ),
            options=QueryRequestOptions(top=1000),
        )
        while True:
            result = client.resources(request)
            for item in result.data:
                resource_id = item.get("id")
                parent_id = item.get("parentClusterResourceId")
                if isinstance(resource_id, str) and isinstance(parent_id, str):
                    nodes_by_cluster.setdefault(parent_id.casefold(), []).append(resource_id)
            if not result.skip_token:
                break
            request.options.skip_token = result.skip_token
    return nodes_by_cluster


def discover_cluster_virtual_machines(
    client: ResourceGraphClient,
    subscriptions: tuple[str, ...],
    cluster_resources: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    cluster_ids = [
        resource["id"]
        for resource in cluster_resources
        if isinstance(resource.get("id"), str)
    ]
    virtual_machines: dict[str, list[dict[str, Any]]] = {
        cluster_id.casefold(): [] for cluster_id in cluster_ids
    }
    if not cluster_ids:
        return virtual_machines

    request = QueryRequest(
        subscriptions=list(subscriptions),
        query="""
        ExtensibilityResources
        | where type =~ 'microsoft.azurestackhci/virtualmachineinstances'
        | extend vmResourceId = substring(
            tolower(id),
            0,
            indexof(tolower(id), '/providers/microsoft.azurestackhci/virtualmachineinstances/')
        )
        | extend provisioningState = tostring(properties.provisioningState)
        | extend customLocationId = tolower(trim_end('/', tostring(extendedLocation.name)))
        | extend vmSize = tostring(properties.hardwareProfile.vmSize),
            vmCpuCount = toint(properties.hardwareProfile.processors),
            vmMemoryMB = tolong(properties.hardwareProfile.memoryMB),
            vmImageId = tostring(properties.storageProfile.imageReference.id),
            vmOsType = tostring(properties.storageProfile.osDisk.osType),
            vmDataDiskCount = array_length(properties.storageProfile.dataDisks)
        | join kind=inner (
            Resources
            | where type =~ 'microsoft.hybridcompute/machines'
            | project
                vmResourceId = tolower(id),
                vmName = name,
                vmResourceGroup = resourceGroup,
                vmLocation = location,
                clusterId = tolower(tostring(properties.parentClusterResourceId))
        ) on vmResourceId
        | project id, vmResourceId, vmName, vmResourceGroup, vmLocation, provisioningState,
            vmSize, vmCpuCount, vmMemoryMB, vmImageId, vmOsType, vmDataDiskCount,
            clusterId, customLocationId
        """,
        options=QueryRequestOptions(top=1000),
    )
    cluster_groups: dict[str, list[str]] = {}
    for cluster_id in cluster_ids:
        parts = cluster_id.casefold().strip("/").split("/")
        if len(parts) >= 4 and parts[0] == "subscriptions" and parts[2] == "resourcegroups":
            cluster_groups.setdefault("/".join(parts[:4]), []).append(cluster_id.casefold())
    items: list[dict[str, Any]] = []
    while True:
        result = client.resources(request)
        items.extend(result.data)
        if not result.skip_token:
            if getattr(result, "result_truncated", None) == "true":
                raise ValueError("VM inventory results were truncated without a continuation token")
            break
        request.options.skip_token = result.skip_token

    custom_location_hosts: dict[str, str] = {}
    if any(not item.get("clusterId") and item.get("customLocationId") for item in items):
        location_request = QueryRequest(
            subscriptions=list(subscriptions),
            query=(
                "Resources "
                "| where type =~ 'microsoft.extendedlocation/customlocations' "
                "| project id, hostResourceId = tostring(properties.hostResourceId)"
            ),
            options=QueryRequestOptions(top=1000),
        )
        while True:
            result = client.resources(location_request)
            for location in result.data:
                location_id = location.get("id")
                host_id = location.get("hostResourceId")
                if isinstance(location_id, str) and isinstance(host_id, str):
                    custom_location_hosts[location_id.rstrip("/").casefold()] = host_id
            if not result.skip_token:
                if getattr(result, "result_truncated", None) == "true":
                    raise ValueError("VM custom location results were truncated")
                break
            location_request.options.skip_token = result.skip_token

    for item in items:
        cluster_id = item.get("clusterId")
        vm_id = item.get("vmResourceId")
        vm_name = item.get("vmName")
        location_id = item.get("customLocationId")
        host_id = (
            custom_location_hosts.get(location_id.rstrip("/").casefold())
            if isinstance(location_id, str)
            else None
        )
        if not isinstance(cluster_id, str) or not cluster_id:
            parts = host_id.casefold().strip("/").split("/") if isinstance(host_id, str) else []
            group = "/".join(parts[:4])
            candidates = cluster_groups.get(group, [])
            if len(candidates) > 1:
                raise ValueError("VM custom location maps to multiple monitored clusters")
            cluster_id = candidates[0] if candidates else ""
        if (
            not isinstance(cluster_id, str)
            or not isinstance(vm_id, str)
            or not isinstance(vm_name, str)
            or cluster_id.casefold() not in virtual_machines
        ):
            continue
        image_id = _optional_string(item.get("vmImageId"))
        virtual_machines[cluster_id.casefold()].append(
            {
                "id": vm_id,
                "name": vm_name,
                "resource_group": _optional_string(item.get("vmResourceGroup")),
                "location": _optional_string(item.get("vmLocation")),
                "provisioning_state": _optional_string(item.get("provisioningState")),
                "vm_size": _optional_string(item.get("vmSize")),
                "cpu_count": _optional_integer(item.get("vmCpuCount")),
                "memory_mb": _optional_integer(item.get("vmMemoryMB")),
                "image_id": image_id,
                "image_name": image_id.rstrip("/").split("/")[-1] if image_id else None,
                "os_type": _optional_string(item.get("vmOsType")),
                "data_disk_count": _optional_integer(item.get("vmDataDiskCount")),
            }
        )
    for machines in virtual_machines.values():
        machines.sort(key=lambda machine: (machine["name"].casefold(), machine["id"].casefold()))
    return virtual_machines


def _optional_string(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _optional_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        integer = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return integer if integer >= 0 else None


def checkpoint_window(
    repository: StateRepository,
    cluster_id: str,
    interval_minutes: int,
    now: datetime,
) -> tuple[datetime, datetime]:
    end = now.astimezone(UTC).replace(second=0, microsecond=0)
    end = end - timedelta(minutes=end.minute % interval_minutes)
    key = checkpoint_key(cluster_id)
    saved = repository.get(key)
    if saved:
        previous = parse_datetime(saved[0]["timestamp"])
        start = min(previous, end - timedelta(minutes=interval_minutes))
        start = max(start, end - timedelta(days=30))
    else:
        start = end - timedelta(minutes=interval_minutes)
    return start, end


def checkpoint_key(cluster_id: str) -> str:
    import hashlib

    return f"checkpoint:{hashlib.sha256(cluster_id.casefold().encode()).hexdigest()}"


def advance_checkpoint(
    repository: StateRepository,
    cluster_id: str,
    timestamp: datetime,
) -> None:
    key = checkpoint_key(cluster_id)
    value = {"timestamp": isoformat(timestamp)}
    for _ in range(5):
        stored = repository.get(key)
        if stored is None:
            if repository.create(key, value):
                return
            continue
        if repository.compare_and_swap(key, value, stored[1]):
            return
    raise RuntimeError("Unable to advance collector checkpoint after concurrent updates")


def compact_metric_history_daily(
    repository: StateRepository,
    monitoring_store: BlobMonitoringStore,
    cluster_ids: list[str],
    now: datetime,
) -> list[dict[str, str]]:
    if not cluster_ids:
        return []

    compact_through = now.astimezone(UTC).date() - timedelta(days=1)
    stored = repository.get(METRICS_COMPACTION_KEY)
    last_compacted_day = None
    if stored:
        try:
            last_compacted_day = date.fromisoformat(stored[0]["day"])
        except (KeyError, TypeError, ValueError):
            last_compacted_day = None

    failures: list[dict[str, str]] = []
    if last_compacted_day is None:
        for cluster_id in cluster_ids:
            try:
                monitoring_store.compact_metrics_history(cluster_id)
            except (AzureError, OSError, RuntimeError, ValueError) as error:
                code = getattr(getattr(error, "error", None), "code", None)
                code = code or error.__class__.__name__
                logger.error(
                    "Initial metric compaction failed for cluster %s: %s",
                    cluster_id,
                    code,
                )
                failures.append({"cluster_id": cluster_id, "error": str(code)})
        if failures:
            return failures
        advance_metrics_compaction_checkpoint(repository, compact_through)
        return []

    day = last_compacted_day + timedelta(days=1)
    while day <= compact_through:
        for cluster_id in cluster_ids:
            try:
                monitoring_store.compact_metrics_day(cluster_id, day)
            except (AzureError, OSError, RuntimeError, ValueError) as error:
                code = getattr(getattr(error, "error", None), "code", None)
                code = code or error.__class__.__name__
                logger.error(
                    "Daily metric compaction failed for cluster %s: %s",
                    cluster_id,
                    code,
                )
                failures.append({"cluster_id": cluster_id, "error": str(code)})
        if failures:
            return failures
        advance_metrics_compaction_checkpoint(repository, day)
        day += timedelta(days=1)
    return []


def advance_metrics_compaction_checkpoint(
    repository: StateRepository,
    day: date,
) -> None:
    value = {"day": day.isoformat()}
    for _ in range(5):
        stored = repository.get(METRICS_COMPACTION_KEY)
        if stored is None:
            if repository.create(METRICS_COMPACTION_KEY, value):
                return
            continue
        try:
            if date.fromisoformat(stored[0]["day"]) >= day:
                return
        except (KeyError, TypeError, ValueError):
            pass
        if repository.compare_and_swap(METRICS_COMPACTION_KEY, value, stored[1]):
            return
    raise RuntimeError("Unable to advance metric compaction checkpoint")


def query_cluster_metrics(
    monitor: MonitorManagementClient,
    cluster_id: str,
    start: datetime,
    end: datetime,
    interval_minutes: int,
) -> list[dict[str, Any]]:
    definitions = list(monitor.metric_definitions.list(cluster_id))
    if not definitions:
        return []

    grouped: dict[tuple[str, str | None], list[str]] = {}
    for definition in definitions:
        supported = documented_metric_names([definition])
        if not supported:
            continue
        name, aggregation = supported[0]
        dimension_filter = metric_dimension_filter(definition)
        grouped.setdefault((aggregation, dimension_filter), []).append(name)

    rows: list[dict[str, Any]] = []
    timespan = f"{isoformat(start)}/{isoformat(end)}"
    for (aggregation, dimension_filter), names in grouped.items():
        for offset in range(0, len(names), METRIC_NAME_BATCH_SIZE):
            query = dict(
                resource_uri=cluster_id,
                timespan=timespan,
                interval=f"PT{interval_minutes}M",
                metricnames=",".join(names[offset : offset + METRIC_NAME_BATCH_SIZE]),
                aggregation=aggregation,
            )
            if dimension_filter:
                query["filter"] = dimension_filter
            metrics = monitor.metrics.list(**query)
            rows.extend(metric_rows(cluster_id, list(metrics.value), aggregation))
    return rows


def update_collection_due(
    previous_cluster: dict[str, Any],
    now: datetime,
    interval_hours: int,
) -> bool:
    attempted_at = previous_cluster.get("update_collection_attempted_at")
    if not isinstance(attempted_at, str):
        return True
    try:
        previous_attempt = parse_datetime(attempted_at)
    except (TypeError, ValueError):
        return True
    return now.astimezone(UTC) - previous_attempt >= timedelta(hours=interval_hours)


def preserve_previous_updates(
    cluster_summary: dict[str, Any],
    previous_cluster: dict[str, Any],
) -> None:
    for field in (
        "current_version",
        "available_version",
        "update_status",
        "update_summary_state",
        "update_last_checked_at",
        "last_successful_update_at",
        "update_health_state",
        "updates_collected_at",
        "update_collection_attempted_at",
        "update_collection_status",
        "update_collection_error",
        "updates",
        "update_runs",
    ):
        if field in previous_cluster:
            cluster_summary[field] = previous_cluster[field]


def collect_once(
    config: Settings,
    repository: StateRepository,
    monitoring_store: BlobMonitoringStore,
) -> dict[str, Any]:
    if not config.subscriptions:
        raise ValueError("Set AZURE_SUBSCRIPTIONS to one or more subscription IDs")
    if monitoring_store.endpoint is None:
        raise ValueError("Set AZURE_BLOB_ENDPOINT before running the collector")

    with CollectorLease(monitoring_store) as lease:
        return _collect_under_lease(config, repository, monitoring_store, lease)


def _collect_under_lease(
    config: Settings,
    repository: StateRepository,
    monitoring_store: BlobMonitoringStore,
    lease: CollectorLease,
) -> dict[str, Any]:
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    resource_graph = ResourceGraphClient(credential)
    resources = discover_clusters(resource_graph, config.subscriptions)
    try:
        virtual_machines_by_cluster = discover_cluster_virtual_machines(
            resource_graph,
            config.subscriptions,
            resources,
        )
        vm_inventory_error = None
        vm_inventory_checked_at = isoformat(datetime.now(UTC))
    except (AzureError, ValueError) as error:
        virtual_machines_by_cluster = None
        vm_inventory_error = (
            getattr(getattr(error, "error", None), "code", None)
            or error.__class__.__name__
        )
        vm_inventory_checked_at = None
        logger.error("VM inventory collection failed: %s", vm_inventory_error)
    nodes_by_cluster = (
        discover_cluster_nodes(resource_graph, config.subscriptions, resources)
        if config.log_analytics_workspaces
        else {}
    )
    for resource in resources:
        if virtual_machines_by_cluster is not None:
            resource["virtual_machines"] = virtual_machines_by_cluster.get(
                str(resource["id"]).casefold(),
                [],
            )
            resource["vm_inventory_status"] = "available"
            resource["vm_inventory_checked_at"] = vm_inventory_checked_at
        resource["arc_node_resource_ids"] = nodes_by_cluster.get(
            str(resource["id"]).casefold(),
            [],
        )
    now = datetime.now(UTC)
    completed_at = now.replace(second=0, microsecond=0)
    clusters: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    previous_summary = monitoring_store.read_summary()
    previous_clusters = {
        str(item.get("id", "")).casefold(): item for item in previous_summary.get("clusters", [])
    }

    monitor_clients: dict[str, MonitorManagementClient] = {}
    update_failures: list[dict[str, str]] = []
    update_client = AzureLocalUpdateClient(credential)
    try:
        for resource in resources:
            lease.ensure_owned()
            cluster_id = resource["id"]
            subscription_id = resource["subscriptionId"]
            previous_cluster = previous_clusters.get(cluster_id.casefold(), {})
            cluster_summary = (
                dict(previous_cluster)
                if previous_cluster
                else summarize_cluster(resource, None, {}, [])
            )
            start, end = checkpoint_window(
                repository,
                cluster_id,
                config.collector_interval_minutes,
                now,
            )
            try:
                monitor = monitor_clients.get(subscription_id)
                if monitor is None:
                    monitor = MonitorManagementClient(credential, subscription_id)
                    monitor_clients[subscription_id] = monitor
                rows = query_cluster_metrics(
                    monitor,
                    cluster_id,
                    start,
                    end,
                    config.collector_interval_minutes,
                )
                monitoring_store.write_metrics(cluster_id, end, rows)
                advance_checkpoint(repository, cluster_id, end)
                cluster_summary = summarize_cluster(
                    resource,
                    isoformat(end),
                    last_metric_values(rows),
                    latest_metric_series(rows),
                    storage_rows=rows,
                )
                if config.log_analytics_workspaces:
                    preserve_previous_insights(cluster_summary, previous_cluster)
            except AzureError as error:
                error_code = getattr(error, "error", None)
                code = getattr(error_code, "code", None) or error.__class__.__name__
                logger.error("Collection failed for cluster %s: %s", cluster_id, code)
                failures.append({"cluster_id": cluster_id, "error": str(code)})
            except (OSError, RuntimeError, ValueError) as error:
                logger.error(
                    "Collection failed for cluster %s: %s",
                    cluster_id,
                    error.__class__.__name__,
                )
                failures.append({"cluster_id": cluster_id, "error": error.__class__.__name__})

            preserve_previous_updates(cluster_summary, previous_cluster)
            if update_collection_due(
                previous_cluster,
                now,
                config.update_collection_interval_hours,
            ):
                attempted_at = isoformat(now)
                cluster_summary["update_collection_attempted_at"] = attempted_at
                try:
                    cluster_summary.update(
                        collect_cluster_updates(update_client, cluster_id, attempted_at)
                    )
                except (AzureError, OSError, RuntimeError, ValueError) as error:
                    status = update_collection_failure_status(error)
                    code = update_collection_error_code(error)
                    logger.error(
                        "Update collection failed for cluster %s: %s",
                        cluster_id,
                        code,
                    )
                    cluster_summary["update_collection_status"] = status
                    cluster_summary["update_collection_error"] = code
                    update_failures.append({"cluster_id": cluster_id, "error": code})
            if virtual_machines_by_cluster is None:
                cluster_summary["virtual_machines"] = previous_cluster.get(
                    "virtual_machines",
                    [],
                )
                cluster_summary["vm_inventory_status"] = "collection_failed"
                cluster_summary["vm_inventory_checked_at"] = previous_cluster.get(
                    "vm_inventory_checked_at"
                )
            elif vm_inventory_checked_at is not None:
                cluster_summary.update(
                    {
                        "virtual_machines": resource["virtual_machines"],
                        "vm_inventory_status": "available",
                        "vm_inventory_checked_at": vm_inventory_checked_at,
                        "vm_count": len(resource["virtual_machines"]),
                    }
                )
                try:
                    previous_inventory = monitoring_store.read_vm_inventory_history(cluster_id)
                    inventory = record_vm_inventory(
                        previous_inventory, resource["virtual_machines"],
                        parse_datetime(vm_inventory_checked_at),
                    )
                    if inventory != previous_inventory:
                        lease.ensure_owned()
                        monitoring_store.write_vm_inventory_history(cluster_id, inventory)
                    cluster_summary["vm_history_status"] = "available"
                except (AzureError, OSError, RuntimeError, ValueError) as error:
                    code = error.__class__.__name__
                    logger.error("VM inventory history failed for cluster %s: %s", cluster_id, code)
                    cluster_summary["vm_history_status"] = "collection_failed"
                    failures.append({"cluster_id": cluster_id, "error": f"VmHistory:{code}"})
            clusters.append(cluster_summary)
    finally:
        update_client.close()

    compaction_cluster_ids = {
        str(resource["id"])
        for resource in resources
        if isinstance(resource.get("id"), str)
    }
    compaction_cluster_ids.update(
        str(cluster.get("id"))
        for cluster in previous_summary.get("clusters", [])
        if isinstance(cluster.get("id"), str)
    )
    failures.extend(
        compact_metric_history_daily(
            repository,
            monitoring_store,
            sorted(compaction_cluster_ids, key=str.casefold),
            now,
        )
    )

    if config.log_analytics_workspaces:
        _collect_insights(
            credential,
            config,
            resources,
            clusters,
            failures,
            lease,
        )

    summary = {
        "generated_at": isoformat(now),
        "last_successful_collection": isoformat(completed_at)
        if not failures
        else previous_summary.get("last_successful_collection"),
        "collection_failures": failures,
        "update_collection_failures": update_failures,
        "clusters": clusters,
    }
    lease.ensure_owned()
    monitoring_store.write_summary(summary)
    logger.info(
        "Collection completed: discovered=%d failed=%d",
        len(resources),
        len(failures),
    )
    return summary


def preserve_previous_insights(
    cluster_summary: dict[str, Any],
    previous_cluster: dict[str, Any],
) -> None:
    for field in (
        "insights_status",
        "insights_reported_at",
        "insights_event_timestamps",
        "nodes",
        "volumes",
        "vm_states",
        "insights_metrics",
        "node_count",
        "vm_count",
        "running_vm_count",
        "stopped_vm_count",
        "total_storage_bytes",
        "used_storage_bytes",
        "active_errors",
        "active_warnings",
        "health_status",
    ):
        if field in previous_cluster:
            if (
                field in {"total_storage_bytes", "used_storage_bytes"}
                and cluster_summary.get(field) is not None
            ):
                continue
            cluster_summary[field] = previous_cluster[field]


def _collect_insights(
    credential: Any,
    config: Settings,
    resources: list[dict[str, Any]],
    clusters: list[dict[str, Any]],
    failures: list[dict[str, str]],
    lease: CollectorLease,
) -> None:
    cluster_ids = [str(resource["id"]) for resource in resources]
    resource_id_to_cluster: dict[str, str] = {}
    for resource in resources:
        cluster_id = str(resource["id"])
        resource_id_to_cluster[cluster_id.casefold()] = cluster_id
        for node_id in resource.get("arc_node_resource_ids") or []:
            if isinstance(node_id, str):
                resource_id_to_cluster[node_id.casefold()] = cluster_id
    query_resource_ids = list(resource_id_to_cluster)
    events_by_cluster: dict[str, list[dict[str, Any]]] = {
        cluster_id.casefold(): [] for cluster_id in cluster_ids
    }
    failed_clusters: set[str] = set()
    successful_workspaces = 0
    client = LogsQueryClient(credential)
    try:
        for workspace in config.log_analytics_workspaces:
            lease.ensure_owned()
            try:
                rows = query_insights_events(
                    client,
                    workspace.workspace_id,
                    query_resource_ids,
                )
                successful_workspaces += 1
            except (AzureError, InsightsQueryError) as error:
                error_code = getattr(error, "code", None) or error.__class__.__name__
                logger.error(
                    "Insights collection failed for workspace %s: %s",
                    workspace.resource_id,
                    error_code,
                )
                failed_clusters.update(cluster_id.casefold() for cluster_id in cluster_ids)
                continue
            for row in rows:
                resource_id = row.get("_ResourceId")
                if isinstance(resource_id, str):
                    cluster_id = resource_id_to_cluster.get(resource_id.casefold())
                    if cluster_id:
                        events_by_cluster.setdefault(cluster_id.casefold(), []).append(
                            {**row, "_ResourceId": cluster_id}
                        )
    finally:
        client.close()

    clusters_by_id = {str(item.get("id", "")).casefold(): item for item in clusters}
    for cluster_id in cluster_ids:
        lease.ensure_owned()
        key = cluster_id.casefold()
        cluster = clusters_by_id.get(key)
        if cluster is None:
            continue
        rows = events_by_cluster.get(key, [])
        if rows:
            try:
                snapshot = snapshot_from_events(cluster_id, rows)
                _apply_insights_snapshot(cluster, snapshot)
            except InsightsQueryError as error:
                logger.error("Insights payload was invalid for cluster %s", cluster_id)
                _mark_insights_failed(cluster)
                _restore_inventory_vm_count(cluster)
                failures.append({"cluster_id": cluster_id, "error": error.__class__.__name__})
        elif successful_workspaces and key not in failed_clusters:
            _apply_insights_snapshot(cluster, snapshot_from_events(cluster_id, []))
        else:
            _mark_insights_failed(cluster)
            _restore_inventory_vm_count(cluster)
        if key in failed_clusters:
            failures.append({"cluster_id": cluster_id, "error": "InsightsQueryFailed"})


def _apply_insights_snapshot(
    cluster: dict[str, Any],
    snapshot: dict[str, Any],
) -> None:
    for field in ("total_storage_bytes", "used_storage_bytes"):
        if snapshot.get(field) is None:
            snapshot[field] = cluster.get(field)
    cluster.update(snapshot)
    _restore_inventory_vm_count(cluster)


def _restore_inventory_vm_count(cluster: dict[str, Any]) -> None:
    if cluster.get("vm_inventory_status") != "available":
        return
    virtual_machines = cluster.get("virtual_machines")
    if isinstance(virtual_machines, list):
        cluster["vm_count"] = len(virtual_machines)


def _mark_insights_failed(cluster: dict[str, Any]) -> None:
    cluster["insights_status"] = "collection_failed"
    cluster["health_status"] = "unknown"
    for field in (
        "node_count",
        "vm_count",
        "running_vm_count",
        "stopped_vm_count",
        "active_errors",
        "active_warnings",
        "insights_metrics",
    ):
        cluster[field] = None


def main() -> int:
    config = Settings.from_env()
    config.validate_runtime()
    repository = create_repository(config.database_path, config.table_endpoint)
    monitoring_store = BlobMonitoringStore(
        config.blob_endpoint,
        config.metric_container,
        config.summary_container,
    )
    try:
        refresh_release_status(repository, config.app_version)
    except (AzureError, OSError, RuntimeError, ValueError) as error:
        logger.error("GitHub release status could not be saved: %s", error.__class__.__name__)
    try:
        collect_once(config, repository, monitoring_store)
    except CollectorAlreadyRunning:
        logger.info("Skipped collection because another execution holds the lease")
        return 0
    except (AzureError, OSError, RuntimeError, ValueError) as error:
        logger.error("Collector failed: %s", error.__class__.__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
