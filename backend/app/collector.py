from __future__ import annotations

import logging
import os
import sys
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from azure.core.exceptions import AzureError, HttpResponseError, ResourceExistsError
from azure.identity import DefaultAzureCredential
from azure.mgmt.monitor import MonitorManagementClient
from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest, QueryRequestOptions

from app.monitoring import (
    BlobMonitoringStore,
    documented_metric_names,
    last_metric_values,
    metric_rows,
    summarize_cluster,
)
from app.repository import StateRepository, create_repository
from app.security import isoformat, parse_datetime
from app.settings import Settings

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("azure_local_collector")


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


def query_cluster_metrics(
    monitor: MonitorManagementClient,
    cluster_id: str,
    start: datetime,
    end: datetime,
    interval_minutes: int,
) -> list[dict[str, Any]]:
    definitions = list(monitor.metric_definitions.list(cluster_id))
    supported = documented_metric_names(definitions)
    if not supported:
        return []

    grouped: dict[str, list[str]] = {}
    for name, aggregation in supported:
        grouped.setdefault(aggregation, []).append(name)

    rows: list[dict[str, Any]] = []
    timespan = f"{isoformat(start)}/{isoformat(end)}"
    for aggregation, names in grouped.items():
        metrics = monitor.metrics.list(
            resource_uri=cluster_id,
            timespan=timespan,
            interval=f"PT{interval_minutes}M",
            metricnames=",".join(names),
            aggregation=aggregation,
        )
        rows.extend(metric_rows(cluster_id, list(metrics.value)))
    return rows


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
    now = datetime.now(UTC)
    completed_at = now.replace(second=0, microsecond=0)
    clusters: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []

    monitor_clients: dict[str, MonitorManagementClient] = {}
    for resource in resources:
        lease.ensure_owned()
        cluster_id = resource["id"]
        subscription_id = resource["subscriptionId"]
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
            clusters.append(
                summarize_cluster(
                    resource,
                    isoformat(end),
                    last_metric_values(rows),
                )
            )
        except AzureError as error:
            error_code = getattr(error, "error", None)
            code = getattr(error_code, "code", None) or error.__class__.__name__
            logger.error("Collection failed for cluster %s: %s", cluster_id, code)
            failures.append({"cluster_id": cluster_id, "error": str(code)})
            previous_summary = monitoring_store.read_summary()
            clusters.extend(
                item
                for item in previous_summary.get("clusters", [])
                if item.get("id") == cluster_id
            )
        except (OSError, RuntimeError, ValueError) as error:
            logger.error(
                "Collection failed for cluster %s: %s",
                cluster_id,
                error.__class__.__name__,
            )
            failures.append({"cluster_id": cluster_id, "error": error.__class__.__name__})
            previous_summary = monitoring_store.read_summary()
            clusters.extend(
                item
                for item in previous_summary.get("clusters", [])
                if item.get("id") == cluster_id
            )

    summary = {
        "generated_at": isoformat(now),
        "last_successful_collection": isoformat(completed_at)
        if not failures
        else monitoring_store.read_summary().get("last_successful_collection"),
        "collection_failures": failures,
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
