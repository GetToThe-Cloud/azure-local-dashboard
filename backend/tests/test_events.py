from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from azure.core.exceptions import HttpResponseError
from azure.monitor.query import LogsQueryStatus
from fastapi.testclient import TestClient

from app.events import normalize_event, query_health_events
from app.main import create_app
from app.settings import LogAnalyticsWorkspace


def csrf(client: TestClient) -> str:
    return client.get("/api/auth/csrf").json()["csrf_token"]


def bootstrap_admin(client: TestClient) -> dict[str, Any]:
    token = csrf(client)
    response = client.post(
        "/api/auth/bootstrap",
        headers={"X-CSRF-Token": token},
        json={
            "email": "admin@example.test",
            "display_name": "Platform Admin",
            "password": "Correct Horse Battery 42!",
            "bootstrap_token": "test-bootstrap-token",
        },
    )
    assert response.status_code == 200
    return response.json()["user"]


class FakeLogsQueryClient:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = iter(responses)
        self.queries: list[dict[str, Any]] = []
        self.closed = False

    def query_workspace(self, **kwargs: Any) -> Any:
        self.queries.append(kwargs)
        response = next(self.responses)
        if isinstance(response, BaseException):
            raise response
        return response

    def close(self) -> None:
        self.closed = True


def response_for_rows(rows: list[tuple[Any, ...]], *, string_columns: bool = False) -> Any:
    columns = [
        "_ResourceId",
        "EventID",
        "EventLog",
        "EventLevelName",
        "event_message",
        "first_seen",
        "last_seen",
        "occurrence_count",
        "Computer",
        "Source",
        "EventData",
        "ParameterXml",
        "Message",
    ]
    return SimpleNamespace(
        status=LogsQueryStatus.SUCCESS,
        tables=[
            SimpleNamespace(
                columns=(
                    columns
                    if string_columns
                    else [SimpleNamespace(name=name) for name in columns]
                ),
                rows=rows,
            )
        ],
    )


def make_event_row(resource_id: str) -> tuple[Any, ...]:
    timestamp = datetime.now(UTC) - timedelta(minutes=3)
    return (
        resource_id,
        1234,
        "Microsoft-Windows-Health/Operational",
        "Error",
        "Health service reported an error",
        timestamp - timedelta(minutes=2),
        timestamp,
        2,
        "node-01",
        "HealthService",
        "<EventData />",
        None,
        "Health service reported an error",
    )


def test_query_health_events_uses_exact_resources_and_bounded_severity() -> None:
    resource_id = (
        "/subscriptions/one/resourceGroups/rg/providers/"
        "Microsoft.AzureStackHCI/clusters/visible"
    )
    client = FakeLogsQueryClient([response_for_rows([make_event_row(resource_id)])])
    start = datetime.now(UTC) - timedelta(hours=1)
    end = datetime.now(UTC)

    records = query_health_events(
        client,
        "workspace",
        [resource_id],
        start,
        end,
        100,
        ["Error"],
    )

    assert len(records) == 1
    query = client.queries[0]["query"]
    assert "Event" in query
    assert "Microsoft-Windows-Health/Operational" in query
    assert "'Error'" in query
    assert "'Warning'" not in query
    assert resource_id in query
    assert client.queries[0]["timespan"] == end - start


def test_query_health_events_accepts_string_column_names_from_logs_sdk() -> None:
    resource_id = "/subscriptions/one/resourceGroups/rg/clusters/visible"
    client = FakeLogsQueryClient(
        [response_for_rows([make_event_row(resource_id)], string_columns=True)]
    )

    records = query_health_events(
        client,
        "workspace",
        [resource_id],
        datetime.now(UTC) - timedelta(hours=1),
        datetime.now(UTC),
        100,
    )

    assert len(records) == 1
    assert records[0]["_ResourceId"] == resource_id
    assert records[0]["EventID"] == 1234


def test_query_health_events_batches_cluster_resource_ids() -> None:
    resource_ids = [f"/subscriptions/test/clusters/cluster-{index}" for index in range(101)]
    client = FakeLogsQueryClient(
        [response_for_rows([]), response_for_rows([])],
    )

    records = query_health_events(
        client,
        "workspace",
        resource_ids,
        datetime.now(UTC) - timedelta(hours=1),
        datetime.now(UTC),
        100,
    )

    assert records == []
    assert len(client.queries) == 2
    assert resource_ids[-1] in client.queries[1]["query"]
    assert resource_ids[0] not in client.queries[1]["query"]


def test_normalize_event_preserves_real_details_and_rejects_bad_rows() -> None:
    row = dict(zip(
        [
            "_ResourceId",
            "EventID",
            "EventLog",
            "EventLevelName",
            "event_message",
            "first_seen",
            "last_seen",
            "occurrence_count",
            "Computer",
            "Source",
            "EventData",
            "ParameterXml",
            "Message",
        ],
        make_event_row("/subscriptions/one/clusters/real-cluster"),
        strict=True,
    ))

    event = normalize_event(row, "real-cluster")

    assert event is not None
    assert event["severity"] == "error"
    assert event["cluster_name"] == "real-cluster"
    assert event["occurrence_count"] == 2
    assert event["raw_properties"]["event_data"] == "<EventData />"
    assert normalize_event({"EventID": 3}) is None


def test_events_api_reports_unconfigured_workspace_without_fake_records(
    client: TestClient,
) -> None:
    bootstrap_admin(client)
    cluster_id = (
        "/subscriptions/one/resourceGroups/rg/providers/"
        "Microsoft.AzureStackHCI/clusters/real"
    )
    client.app.state.monitoring_store.summary["clusters"] = [
        {"id": cluster_id, "name": "real cluster"},
    ]

    response = client.get("/api/events")

    assert response.status_code == 200
    assert response.json()["status"] == "unconfigured"
    assert response.json()["events"] == []
    assert "No Log Analytics workspaces" in response.json()["reason"]


def test_events_api_limits_query_to_user_cluster_permissions(
    client: TestClient,
) -> None:
    repository = client.app.state.repository
    store = client.app.state.monitoring_store
    workspace = LogAnalyticsWorkspace(
        workspace_id="00000000-0000-0000-0000-000000000001",
        resource_id="/subscriptions/00000000-0000-0000-0000-000000000002/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/logs",
        subscription_id="00000000-0000-0000-0000-000000000002",
        resource_group="rg",
        name="logs",
    )
    allowed_id = (
        "/subscriptions/one/resourceGroups/rg/providers/"
        "Microsoft.AzureStackHCI/clusters/visible"
    )
    hidden_id = (
        "/subscriptions/two/resourceGroups/rg/providers/"
        "Microsoft.AzureStackHCI/clusters/hidden"
    )
    allowed_node_id = (
        "/subscriptions/one/resourceGroups/rg/providers/"
        "Microsoft.HybridCompute/machines/node-01"
    )
    hidden_node_id = (
        "/subscriptions/two/resourceGroups/rg/providers/"
        "Microsoft.HybridCompute/machines/node-02"
    )
    store.summary["clusters"] = [
        {"id": allowed_id, "name": "visible", "arc_node_resource_ids": [allowed_node_id]},
        {"id": hidden_id, "name": "hidden", "arc_node_resource_ids": [hidden_node_id]},
    ]
    logs_client = FakeLogsQueryClient(
        [response_for_rows([make_event_row(allowed_node_id)])]
    )
    settings = replace(
        client.app.state.settings,
        log_analytics_workspaces=(workspace,),
    )
    app = create_app(
        settings,
        repository,
        store,
        logs_query_client_factory=lambda: logs_client,
    )
    with TestClient(app) as configured_client:
        bootstrap_admin(configured_client)
        create = configured_client.post(
            "/api/admin/users",
            headers={"X-CSRF-Token": configured_client.cookies["ops_csrf"]},
            json={
                "email": "operator@example.test",
                "display_name": "Operator",
                "password": "Another Safe Password 44!",
                "role": "Operator",
                "cluster_permissions": [allowed_id],
            },
        )
        assert create.status_code == 201
        configured_client.post(
            "/api/auth/logout",
            headers={"X-CSRF-Token": configured_client.cookies["ops_csrf"]},
        )
        configured_client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf(configured_client)},
            json={
                "email": "operator@example.test",
                "password": "Another Safe Password 44!",
            },
        )

        response = configured_client.get("/api/events")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "available"
        assert [event["cluster_name"] for event in payload["events"]] == ["visible"]
        assert payload["events"][0]["cluster_id"] == allowed_id
        assert allowed_id in logs_client.queries[0]["query"]
        assert allowed_node_id in logs_client.queries[0]["query"]
        assert hidden_id not in logs_client.queries[0]["query"]
        assert hidden_node_id not in logs_client.queries[0]["query"]
        assert logs_client.closed


def test_events_api_surfaces_workspace_query_failures_with_correlation_id(
    client: TestClient,
) -> None:
    repository = client.app.state.repository
    store = client.app.state.monitoring_store
    workspace = LogAnalyticsWorkspace(
        workspace_id="00000000-0000-0000-0000-000000000001",
        resource_id="/subscriptions/00000000-0000-0000-0000-000000000002/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/logs",
        subscription_id="00000000-0000-0000-0000-000000000002",
        resource_group="rg",
        name="logs",
    )
    store.summary["clusters"] = [
        {"id": "/subscriptions/one/clusters/visible", "name": "visible"},
    ]
    logs_client = FakeLogsQueryClient(
        [HttpResponseError(message="workspace unavailable")],
    )
    settings = replace(
        client.app.state.settings,
        log_analytics_workspaces=(workspace,),
    )
    app = create_app(
        settings,
        repository,
        store,
        logs_query_client_factory=lambda: logs_client,
    )
    with TestClient(app) as configured_client:
        bootstrap_admin(configured_client)

        response = configured_client.get("/api/events")

        assert response.status_code == 502
        assert response.json()["detail"]
        assert response.headers["x-correlation-id"]
        assert logs_client.closed
