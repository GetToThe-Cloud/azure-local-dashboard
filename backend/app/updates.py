from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import quote, urljoin, urlsplit

from azure.core.exceptions import HttpResponseError
from azure.core.pipeline import Pipeline
from azure.core.pipeline.policies import BearerTokenCredentialPolicy, RetryPolicy
from azure.core.pipeline.transport import RequestsTransport
from azure.core.rest import HttpRequest

ARM_BASE_URL = "https://management.azure.com"
ARM_SCOPE = "https://management.azure.com/.default"
UPDATE_API_VERSION = "2026-10-01"
CLUSTER_API_VERSION = "2024-01-01"

AVAILABLE_UPDATE_STATES = {
    "AdditionalContentRequired",
    "HasPrerequisite",
    "Ready",
    "ReadyToInstall",
}
IN_PROGRESS_SUMMARY_STATES = {"PreparationInProgress", "UpdateInProgress"}
FAILED_SUMMARY_STATES = {"NeedsAttention", "PreparationFailed", "UpdateFailed"}


class ArmJsonReader(Protocol):
    def get_json(self, url: str) -> dict[str, Any]: ...


class AzureLocalUpdateClient:
    def __init__(self, credential: Any, pipeline: Any | None = None) -> None:
        self._transport = None
        if pipeline is None:
            self._transport = RequestsTransport()
            pipeline = Pipeline(
                transport=self._transport,
                policies=[
                    BearerTokenCredentialPolicy(credential, ARM_SCOPE),
                    RetryPolicy(retry_total=3),
                ],
            )
        self._pipeline = pipeline

    def get_json(self, url: str) -> dict[str, Any]:
        response = self._pipeline.run(
            HttpRequest("GET", url, headers={"Accept": "application/json"})
        ).http_response
        if not 200 <= response.status_code < 300:
            raise HttpResponseError(response=response)
        try:
            payload = json.loads(response.text())
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError("Azure Resource Manager returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise ValueError("Azure Resource Manager returned an invalid object")
        return payload

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()


def collect_cluster_updates(
    client: ArmJsonReader,
    cluster_id: str,
    collected_at: str,
) -> dict[str, Any]:
    encoded_cluster_id = _cluster_resource_path(cluster_id)
    summary_url = (
        f"{ARM_BASE_URL}{encoded_cluster_id}/updateSummaries/default"
        f"?api-version={UPDATE_API_VERSION}"
    )
    summary_resource = client.get_json(summary_url)
    summary_properties = _properties(summary_resource, "update summary")

    updates_url = (
        f"{ARM_BASE_URL}{encoded_cluster_id}/updates?api-version={UPDATE_API_VERSION}"
    )
    update_resources = _list_values(client, updates_url)
    updates = [_normalize_update(item) for item in update_resources]

    runs: list[dict[str, Any]] = []
    for update in updates:
        update_name = update.get("name")
        if not isinstance(update_name, str) or not update_name:
            continue
        update_path = f"{encoded_cluster_id}/updates/{quote(update_name, safe='-._~')}"
        runs_url = (
            f"{ARM_BASE_URL}{update_path}/updateRuns?api-version={UPDATE_API_VERSION}"
        )
        runs.extend(
            _normalize_update_run(item, update_name)
            for item in _list_values(client, runs_url)
        )

    runs.sort(
        key=lambda item: item.get("time_started") or item.get("last_updated_at") or "",
        reverse=True,
    )
    update_state = summary_properties.get("state")
    candidate_versions = {
        update["version"]
        for update in updates
        if update.get("state") in AVAILABLE_UPDATE_STATES
        and isinstance(update.get("version"), str)
        and update["version"]
    }

    return {
        "current_version": _optional_string(summary_properties.get("currentVersion")),
        "available_version": (
            next(iter(candidate_versions)) if len(candidate_versions) == 1 else None
        ),
        "update_status": update_status(update_state, updates),
        "update_summary_state": _optional_string(update_state),
        "update_last_checked_at": _optional_string(summary_properties.get("lastChecked")),
        "last_successful_update_at": _optional_string(summary_properties.get("lastUpdated")),
        "update_health_state": _optional_string(summary_properties.get("healthState")),
        "updates_collected_at": collected_at,
        "update_collection_attempted_at": collected_at,
        "update_collection_status": "available",
        "update_collection_error": None,
        "updates": updates,
        "update_runs": runs,
    }


def collect_cluster_live_status(
    client: ArmJsonReader,
    cluster_id: str,
    checked_at: str,
) -> dict[str, Any]:
    cluster_path = _cluster_resource_path(cluster_id)
    resource = client.get_json(
        f"{ARM_BASE_URL}{cluster_path}?api-version={CLUSTER_API_VERSION}"
    )
    properties = _properties(resource, "Azure Local cluster")
    return {
        "cluster_resource_status": _optional_string(
            properties.get("status", resource.get("status"))
        ),
        "connectivity_status": _optional_string(properties.get("connectivityStatus")),
        "last_sync_timestamp": _optional_string(properties.get("lastSyncTimestamp")),
        "live_status_checked_at": checked_at,
        "live_status_collection_status": "available",
        "live_status_error": None,
    }


def update_status(summary_state: Any, updates: list[dict[str, Any]]) -> str:
    state = summary_state if isinstance(summary_state, str) else ""
    if state in FAILED_SUMMARY_STATES:
        return "failed"
    if state in IN_PROGRESS_SUMMARY_STATES:
        return "in_progress"
    if state == "UpdateAvailable" or any(
        item.get("state") in AVAILABLE_UPDATE_STATES for item in updates
    ):
        return "available"
    if state == "AppliedSuccessfully":
        return "up_to_date"
    return "unavailable"


def update_collection_failure_status(error: Exception) -> str:
    status_code = getattr(error, "status_code", None)
    if status_code in {401, 403}:
        return "permission_denied"
    if status_code == 404:
        return "unavailable"
    return "collection_failed"


def update_collection_error_code(error: Exception) -> str:
    status_code = getattr(error, "status_code", None)
    if status_code in {401, 403}:
        return "PermissionDenied"
    if status_code == 404:
        return "NotFound"
    if status_code == 429:
        return "Throttled"
    if isinstance(status_code, int):
        return f"HTTP{status_code}"
    return error.__class__.__name__


def _cluster_resource_path(cluster_id: str) -> str:
    parts = [part for part in cluster_id.strip("/").split("/") if part]
    if (
        len(parts) != 8
        or parts[0].casefold() != "subscriptions"
        or parts[2].casefold() != "resourcegroups"
        or parts[4].casefold() != "providers"
        or parts[5].casefold() != "microsoft.azurestackhci"
        or parts[6].casefold() != "clusters"
        or not parts[7]
    ):
        raise ValueError("Azure Local cluster resource ID is invalid")
    return "/" + "/".join(quote(part, safe="-._~%") for part in parts)


def _list_values(client: ArmJsonReader, url: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    visited: set[str] = set()
    current_url = url
    while True:
        if current_url in visited:
            raise ValueError("Azure Resource Manager returned a repeated next link")
        visited.add(current_url)
        response = client.get_json(current_url)
        values = response.get("value")
        if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
            raise ValueError("Azure Resource Manager returned an invalid list")
        items.extend(values)
        next_link = response.get("nextLink")
        if next_link is None:
            return items
        if not isinstance(next_link, str) or not next_link:
            raise ValueError("Azure Resource Manager returned an invalid next link")
        current_url = _validated_next_link(current_url, next_link)


def _validated_next_link(current_url: str, next_link: str) -> str:
    url = urljoin(current_url, next_link)
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("Azure Resource Manager returned an unsafe next link") from error
    if (
        parsed.scheme != "https"
        or parsed.hostname is None
        or parsed.hostname.casefold() != "management.azure.com"
        or port not in {None, 443}
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Azure Resource Manager returned an unsafe next link")
    return url


def _normalize_update(resource: Mapping[str, Any]) -> dict[str, Any]:
    properties = _properties(resource, "update")
    state_properties = properties.get("updateStateProperties")
    if state_properties is not None and not isinstance(state_properties, dict):
        raise ValueError("Azure Resource Manager returned invalid update state properties")
    return {
        "id": _optional_string(resource.get("id")),
        "name": _optional_string(resource.get("name")),
        "display_name": _optional_string(properties.get("displayName")),
        "version": _optional_string(properties.get("version")),
        "state": _optional_string(properties.get("state")),
        "installed_at": _optional_string(properties.get("installedDate")),
        "health_state": _optional_string(properties.get("healthState")),
        "health_check_results": properties.get("healthCheckResult")
        if isinstance(properties.get("healthCheckResult"), list)
        else [],
        "package_type": _optional_string(properties.get("packageType")),
        "publisher": _optional_string(properties.get("publisher")),
        "availability_type": _optional_string(properties.get("availabilityType")),
        "release_link": _optional_string(properties.get("releaseLink")),
        "progress_percentage": (
            state_properties.get("progressPercentage")
            if isinstance(state_properties, dict)
            else None
        ),
    }


def _normalize_update_run(
    resource: Mapping[str, Any],
    update_name: str,
) -> dict[str, Any]:
    properties = _properties(resource, "update run")
    progress = properties.get("progress")
    if progress is not None and not isinstance(progress, dict):
        raise ValueError("Azure Resource Manager returned invalid update progress")
    return {
        "id": _optional_string(resource.get("id")),
        "name": _optional_string(resource.get("name")),
        "update_name": update_name,
        "time_started": _optional_string(properties.get("timeStarted")),
        "last_updated_at": _optional_string(properties.get("lastUpdatedTime")),
        "duration": _optional_string(properties.get("duration")),
        "state": _optional_string(properties.get("state")),
        "progress": progress,
    }


def _properties(resource: Mapping[str, Any], resource_kind: str) -> dict[str, Any]:
    properties = resource.get("properties")
    if not isinstance(properties, dict):
        raise ValueError(f"Azure Resource Manager returned invalid {resource_kind} properties")
    return properties


def _optional_string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
