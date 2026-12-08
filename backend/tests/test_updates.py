from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.updates import (
    ARM_BASE_URL,
    CLUSTER_API_VERSION,
    UPDATE_API_VERSION,
    AzureLocalUpdateClient,
    collect_cluster_live_status,
    collect_cluster_updates,
    update_collection_failure_status,
    update_status,
)

CLUSTER_ID = (
    "/subscriptions/00000000-0000-0000-0000-000000000001/"
    "resourceGroups/ops/providers/Microsoft.AzureStackHCI/clusters/cluster-a"
)


class FakeArmReader:
    def __init__(self, responses: dict[str, dict[str, Any]]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    def get_json(self, url: str) -> dict[str, Any]:
        self.urls.append(url)
        return self.responses[url]


def test_collect_cluster_live_status_reads_connectivity_without_inference() -> None:
    cluster_url = f"{ARM_BASE_URL}{CLUSTER_ID}?api-version={CLUSTER_API_VERSION}"
    client = FakeArmReader(
        {
            cluster_url: {
                "properties": {
                    "status": "NotConnectedRecently",
                    "connectivityStatus": "Disconnected",
                    "lastSyncTimestamp": "2026-12-07T10:19:50Z",
                }
            }
        }
    )

    result = collect_cluster_live_status(client, CLUSTER_ID, "2026-12-08T12:00:00Z")

    assert result == {
        "cluster_resource_status": "NotConnectedRecently",
        "connectivity_status": "Disconnected",
        "last_sync_timestamp": "2026-12-07T10:19:50Z",
        "live_status_checked_at": "2026-12-08T12:00:00Z",
        "live_status_collection_status": "available",
        "live_status_error": None,
    }
    assert client.urls == [cluster_url]


def test_collect_cluster_updates_reads_summary_updates_and_run_pages() -> None:
    cluster_path = CLUSTER_ID
    summary_url = (
        f"{ARM_BASE_URL}{cluster_path}/updateSummaries/default"
        f"?api-version={UPDATE_API_VERSION}"
    )
    updates_url = f"{ARM_BASE_URL}{cluster_path}/updates?api-version={UPDATE_API_VERSION}"
    updates_page_two = (
        f"{ARM_BASE_URL}{cluster_path}/updates?api-version={UPDATE_API_VERSION}&$skiptoken=two"
    )
    ready_runs_url = (
        f"{ARM_BASE_URL}{cluster_path}/updates/ready/updateRuns"
        f"?api-version={UPDATE_API_VERSION}"
    )
    installed_runs_url = (
        f"{ARM_BASE_URL}{cluster_path}/updates/installed/updateRuns"
        f"?api-version={UPDATE_API_VERSION}"
    )
    client = FakeArmReader(
        {
            summary_url: {
                "properties": {
                    "currentVersion": "1.0.0",
                    "lastUpdated": "2026-10-01T10:00:00Z",
                    "lastChecked": "2026-10-02T10:00:00Z",
                    "state": "UpdateAvailable",
                    "healthState": "Success",
                }
            },
            updates_url: {
                "value": [
                    {
                        "id": f"{cluster_path}/updates/ready",
                        "name": "ready",
                        "properties": {
                            "displayName": "Release 2",
                            "version": "2.0.0",
                            "state": "ReadyToInstall",
                            "packageType": "Solution Bundle",
                            "updateStateProperties": {"progressPercentage": 25},
                        },
                    }
                ],
                "nextLink": updates_page_two,
            },
            updates_page_two: {
                "value": [
                    {
                        "id": f"{cluster_path}/updates/installed",
                        "name": "installed",
                        "properties": {
                            "version": "1.0.0",
                            "state": "Installed",
                            "installedDate": "2026-10-01T10:00:00Z",
                        },
                    }
                ]
            },
            ready_runs_url: {
                "value": [
                    {
                        "id": f"{cluster_path}/updates/ready/updateRuns/run-1",
                        "name": "ready/run-1",
                        "properties": {
                            "timeStarted": "2026-10-02T10:00:00Z",
                            "lastUpdatedTime": "2026-10-02T10:05:00Z",
                            "duration": "PT5M",
                            "state": "InProgress",
                            "progress": {
                                "status": "InProgress",
                                "errorMessage": "",
                                "steps": [],
                            },
                        },
                    }
                ]
            },
            installed_runs_url: {"value": []},
        }
    )

    result = collect_cluster_updates(client, CLUSTER_ID, "2026-10-02T10:06:00Z")

    assert result["current_version"] == "1.0.0"
    assert result["available_version"] == "2.0.0"
    assert result["update_status"] == "available"
    assert result["update_last_checked_at"] == "2026-10-02T10:00:00Z"
    assert result["last_successful_update_at"] == "2026-10-01T10:00:00Z"
    assert result["updates_collected_at"] == "2026-10-02T10:06:00Z"
    assert [item["state"] for item in result["updates"]] == ["ReadyToInstall", "Installed"]
    assert result["update_runs"][0]["state"] == "InProgress"
    assert result["update_runs"][0]["progress"]["status"] == "InProgress"
    assert client.urls == [
        summary_url,
        updates_url,
        updates_page_two,
        ready_runs_url,
        installed_runs_url,
    ]
    assert all("/prepare" not in url and "/apply" not in url for url in client.urls)


@pytest.mark.parametrize(
    ("summary_state", "updates", "expected"),
    [
        ("UpdateAvailable", [], "available"),
        ("AppliedSuccessfully", [], "up_to_date"),
        ("UpdateInProgress", [], "in_progress"),
        ("UpdateFailed", [], "failed"),
        ("Unknown", [], "unavailable"),
        ("Unknown", [{"state": "Ready"}], "available"),
    ],
)
def test_update_status_uses_documented_api_states(
    summary_state: str,
    updates: list[dict[str, Any]],
    expected: str,
) -> None:
    assert update_status(summary_state, updates) == expected


def test_arm_client_sends_get_only() -> None:
    class FakeResponse:
        status_code = 200

        def text(self) -> str:
            return '{"value":[]}'

    class FakePipeline:
        def __init__(self) -> None:
            self.requests = []

        def run(self, request: Any) -> SimpleNamespace:
            self.requests.append(request)
            return SimpleNamespace(http_response=FakeResponse())

    pipeline = FakePipeline()
    client = AzureLocalUpdateClient(credential=None, pipeline=pipeline)  # type: ignore[arg-type]

    response = client.get_json(
        f"{ARM_BASE_URL}/subscriptions/test?api-version={UPDATE_API_VERSION}"
    )
    assert response == {"value": []}
    assert [request.method for request in pipeline.requests] == ["GET"]
    client.close()


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (401, "permission_denied"),
        (403, "permission_denied"),
        (404, "unavailable"),
        (429, "collection_failed"),
    ],
)
def test_update_api_failures_have_explicit_status(
    status_code: int,
    expected: str,
) -> None:
    error = RuntimeError("request failed")
    error.status_code = status_code  # type: ignore[attr-defined]
    assert update_collection_failure_status(error) == expected


def test_invalid_cluster_id_is_rejected_before_arm_requests() -> None:
    client = FakeArmReader({})

    with pytest.raises(ValueError, match="resource ID is invalid"):
        collect_cluster_updates(client, "/subscriptions/test/clusters/not-an-arm-id", "now")

    assert client.urls == []


@pytest.mark.parametrize(
    "next_link",
    [
        "https://management.azure.com.evil.example/continuation",
        "http://management.azure.com/continuation",
        "https://management.azure.com:444/continuation",
        "https://user@management.azure.com/continuation",
    ],
)
def test_unsafe_arm_pagination_links_are_rejected(next_link: str) -> None:
    summary_url = (
        f"{ARM_BASE_URL}{CLUSTER_ID}/updateSummaries/default"
        f"?api-version={UPDATE_API_VERSION}"
    )
    updates_url = f"{ARM_BASE_URL}{CLUSTER_ID}/updates?api-version={UPDATE_API_VERSION}"
    client = FakeArmReader(
        {
            summary_url: {"properties": {"state": "Unknown"}},
            updates_url: {"value": [], "nextLink": next_link},
        }
    )

    with pytest.raises(ValueError, match="unsafe next link"):
        collect_cluster_updates(client, CLUSTER_ID, "2026-10-02T10:06:00Z")

    assert client.urls == [summary_url, updates_url]
