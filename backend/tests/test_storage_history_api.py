from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient


def csrf(client: TestClient) -> str:
    return client.get("/api/auth/csrf").json()["csrf_token"]


def bootstrap_admin(client: TestClient) -> None:
    token = csrf(client)
    response = client.post(
        "/api/auth/bootstrap",
        headers={"X-CSRF-Token": token},
        json={
            "email": "admin@example.test",
            "display_name": "Platform Admin",
            "password": "Correct Horse Battery 42!",
            "bootstrap_token": "test-bootstrap-token-with-32-characters",
        },
    )
    assert response.status_code == 200


def log_in_as_operator(client: TestClient, cluster_id: str) -> None:
    response = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={
            "email": "operator@example.test",
            "display_name": "Operator",
            "password": "Another Safe Password 44!",
            "role": "Operator",
            "cluster_permissions": [cluster_id],
        },
    )
    assert response.status_code == 201
    client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
    )
    client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf(client)},
        json={
            "email": "operator@example.test",
            "password": "Another Safe Password 44!",
        },
    )


def capacity_rows(timestamp: datetime, dimension: str = "vol-1") -> list[dict[str, Any]]:
    return [
        {
            "timestamp": timestamp,
            "cluster_id": "unused",
            "metric_name": "Volume Size Total",
            "unit": "Bytes",
            "aggregation": "Average",
            "value": 1000,
            "dimensions_json": f'{{"Volume":"{dimension}"}}',
        },
        {
            "timestamp": timestamp,
            "cluster_id": "unused",
            "metric_name": "Volume Size Available",
            "unit": "Bytes",
            "aggregation": "Average",
            "value": 400,
            "dimensions_json": f'{{"Volume":"{dimension}"}}',
        },
    ]


def test_storage_history_queries_only_clusters_allowed_for_the_user(
    client: TestClient,
) -> None:
    allowed_id = (
        "/subscriptions/one/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/visible"
    )
    hidden_id = (
        "/subscriptions/two/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/hidden"
    )
    store = client.app.state.monitoring_store
    store.summary["clusters"] = [
        {"id": allowed_id, "name": "visible"},
        {"id": hidden_id, "name": "hidden"},
    ]
    calls: list[tuple[str, tuple[str, ...] | None]] = []
    timestamp = datetime.now(UTC) - timedelta(minutes=5)

    def query_history(
        cluster_id: str,
        start: datetime,
        end: datetime,
        metric_names: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        calls.append((cluster_id, metric_names))
        return capacity_rows(timestamp)

    store.query_history = query_history
    bootstrap_admin(client)
    log_in_as_operator(client, allowed_id)

    response = client.get("/api/storage/history")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "available"
    assert payload["expected_clusters"] == 1
    assert payload["points"][0]["used_bytes"] == 600
    assert calls == [
        (allowed_id, ("Volume Size Total", "Volume Size Available")),
    ]

    hidden = client.get("/api/storage/history", params={"cluster_id": hidden_id})
    assert hidden.status_code == 404


def test_storage_history_marks_non_aligned_cluster_data_as_partial(
    client: TestClient,
) -> None:
    first_id = "/subscriptions/one/clusters/first"
    second_id = "/subscriptions/two/clusters/second"
    store = client.app.state.monitoring_store
    store.summary["clusters"] = [
        {"id": first_id, "name": "first"},
        {"id": second_id, "name": "second"},
    ]
    timestamp = datetime.now(UTC) - timedelta(minutes=5)
    later_timestamp = timestamp + timedelta(minutes=5)

    def query_history(
        cluster_id: str,
        start: datetime,
        end: datetime,
        metric_names: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        return capacity_rows(timestamp if cluster_id == first_id else later_timestamp)

    store.query_history = query_history
    bootstrap_admin(client)

    response = client.get("/api/storage/history")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "partial"
    assert len(payload["points"]) == 2
    assert all(point["used_bytes"] is None for point in payload["points"])
    assert all(point["available_clusters"] == 1 for point in payload["points"])
