from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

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
            "bootstrap_token": "test-bootstrap-token-with-32-characters",
        },
    )
    assert response.status_code == 200
    return response.json()["user"]


def login_restricted_operator(client: TestClient, allowed_id: str) -> None:
    bootstrap_admin(client)
    create = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={
            "email": "operator@example.test",
            "display_name": "Operator",
            "password": "Another Safe Password 44!",
            "role": "Operator",
            "cluster_permissions": [allowed_id],
        },
    )
    assert create.status_code == 201
    client.post("/api/auth/logout", headers={"X-CSRF-Token": client.cookies["ops_csrf"]})
    login = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf(client)},
        json={"email": "operator@example.test", "password": "Another Safe Password 44!"},
    )
    assert login.status_code == 200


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
        [
            response_for_rows([make_event_row(allowed_node_id)]),
            SimpleNamespace(
                status=LogsQueryStatus.SUCCESS,
                tables=[SimpleNamespace(
                    columns=["_ResourceId", "day", "severity", "count"],
                    rows=[
                        (allowed_id, datetime(2026, 12, 10, tzinfo=UTC), "critical", 2),
                        (allowed_node_id, datetime(2026, 12, 10, tzinfo=UTC), "warning", 3),
                    ],
                )],
            ),
        ]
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
        login_restricted_operator(configured_client, allowed_id)

        response = configured_client.get("/api/events", params={"include_daily": "true"})

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "available"
        assert [event["cluster_name"] for event in payload["events"]] == ["visible"]
        assert payload["events"][0]["cluster_id"] == allowed_id
        assert payload["daily"] == {
            "status": "available",
            "points": [{"day": "2026-12-10", "critical": 2, "error": 0, "warning": 3}],
        }
        assert allowed_id in logs_client.queries[0]["query"]
        assert allowed_node_id in logs_client.queries[0]["query"]
        assert hidden_id not in logs_client.queries[0]["query"]
        assert hidden_node_id not in logs_client.queries[0]["query"]
        daily_query = logs_client.queries[1]["query"]
        assert allowed_id in daily_query and allowed_node_id in daily_query
        assert hidden_id not in daily_query and hidden_node_id not in daily_query
        assert "bin(TimeGenerated, 1d)" in daily_query
        assert "take " not in daily_query
        assert logs_client.closed

        logs_client.responses = iter([
            response_for_rows([make_event_row(allowed_node_id)]),
            HttpResponseError(message="Daily query unavailable"),
        ])
        failure_response = configured_client.get(
            "/api/events", params={"include_daily": "true", "severity": "warning"}
        )
        assert failure_response.status_code == 200
        assert failure_response.json()["daily"] == {"status": "unavailable", "points": []}
        assert "'Error'" in logs_client.queries[-1]["query"]
        assert "'Critical'" in logs_client.queries[-1]["query"]


def test_monitor_alerts_without_logs_respect_grants_and_portal_filters(client: TestClient) -> None:
    state = client.app.state
    prefix = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/"
    allowed, hidden = prefix + "visible", prefix + "hidden"
    allowed_node = (
        "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.HybridCompute/machines/node-01"
    )
    hidden_node = (
        "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.HybridCompute/machines/node-02"
    )
    allowed_vm = (
        "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.HybridCompute/machines/vm-01"
    )
    hidden_vm = (
        "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.HybridCompute/machines/vm-02"
    )
    vm_instance = allowed_vm + "/providers/Microsoft.AzureStackHCI/virtualMachineInstances/default"
    state.monitoring_store.summary["clusters"] = [
        {"id": allowed, "name": "visible", "arc_node_resource_ids": [allowed_node],
         "virtual_machines": [{"id": allowed_vm}]},
        {"id": hidden, "name": "hidden", "arc_node_resource_ids": [hidden_node],
         "virtual_machines": [{"id": hidden_vm}]},
    ]
    app = create_app(
        replace(state.settings, subscriptions=("sub",)), state.repository, state.monitoring_store,
    )
    params = {"start": "2026-12-10T09:00:00Z", "end": "2026-12-11T09:00:00Z"}
    row = {
        "id": "alert-1", "name": "Memory pressure", "target": allowed.upper(),
        "matched_target": allowed.upper(),
        "condition": "Fired", "severity": "Sev3", "fired_at": "2026-12-11T07:42:00Z",
    }
    node_row = {
        "id": "alert-node", "name": "Node heartbeat", "target": allowed_node,
        "matched_target": allowed_node,
        "condition": "Fired", "severity": "Sev1", "fired_at": "2026-12-11T07:40:00Z",
    }
    vm_row = {
        "id": "alert-vm", "name": "VM disconnected", "target": vm_instance,
        "matched_target": allowed_vm,
        "condition": "Fired", "severity": "Sev1", "fired_at": "2026-12-11T07:38:00Z",
    }
    with (
        TestClient(app) as api,
        patch("app.alerts.DefaultAzureCredential"),
        patch("app.alerts.ResourceGraphClient") as factory,
    ):
        graph = factory.return_value.__enter__.return_value
        graph.resources.return_value.data = [
            dict(row, id="other", target=hidden, matched_target=hidden),
            dict(node_row, id="hidden-node", target=hidden_node, matched_target=hidden_node),
            dict(vm_row, id="hidden-vm", target=hidden_vm, matched_target=hidden_vm),
            row,
            node_row,
            vm_row,
        ]
        assert api.get("/api/alerts", params=params).status_code == 401
        login_restricted_operator(api, allowed)
        assert api.get("/api/alerts", params={**params, "cluster_id": hidden}).status_code == 404
        graph.resources.assert_not_called()
        response = api.get("/api/alerts", params=params)
        assert response.status_code == 200
        assert response.json()["alerts"] == [
            {
                "id": "alert-1",
                "name": "Memory pressure",
                "cluster_name": "visible",
                "target_resource_id": allowed.upper(),
                "condition": "Fired",
                "severity": "Sev3",
                "fired_at": "2026-12-11T07:42:00Z",
            },
            {
                "id": "alert-node",
                "name": "Node heartbeat",
                "cluster_name": "visible",
                "target_resource_id": allowed_node,
                "condition": "Fired",
                "severity": "Sev1",
                "fired_at": "2026-12-11T07:40:00Z",
            },
            {
                "id": "alert-vm",
                "name": "VM disconnected",
                "cluster_name": "visible",
                "target_resource_id": vm_instance,
                "condition": "Fired",
                "severity": "Sev1",
                "fired_at": "2026-12-11T07:38:00Z",
            },
        ]
        request = graph.resources.call_args.args[0]
        assert request.subscriptions == ["sub"]
        assert allowed.lower() in request.query and allowed_node.lower() in request.query
        assert allowed_vm.lower() in request.query
        assert hidden.lower() not in request.query and hidden_node.lower() not in request.query
        assert hidden_vm.lower() not in request.query
        assert "alertTargetIDs" in request.query
        assert "virtualmachineinstances" in request.query
        assert 'condition =~ "Fired"' in request.query
        assert "where severity" not in request.query
        assert all(value in request.query for value in params.values())

        graph.resources.return_value.data = []
        filters = {**params, "cluster_id": allowed, "condition": "Resolved", "severity": "Sev2"}
        assert api.get("/api/alerts", params=filters).json()["alerts"] == []
        query = graph.resources.call_args.args[0].query
        assert 'condition =~ "Resolved"' in query and 'severity =~ "Sev2"' in query
        graph.resources.side_effect = HttpResponseError(message="Resource Graph unavailable")
        assert api.get("/api/alerts", params=params).status_code == 502


def test_daily_event_counts_report_partial_workspace_failure(client: TestClient) -> None:
    state = client.app.state
    cluster_id = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/a"
    state.monitoring_store.summary["clusters"] = [{"id": cluster_id, "name": "a"}]
    workspace = LogAnalyticsWorkspace(
        workspace_id="00000000-0000-0000-0000-000000000001",
        resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/a",
        subscription_id="sub",
        resource_group="rg",
        name="a",
    )
    second = replace(workspace, workspace_id="00000000-0000-0000-0000-000000000002")
    daily = SimpleNamespace(
        status=LogsQueryStatus.SUCCESS,
        tables=[SimpleNamespace(
            columns=["_ResourceId", "day", "severity", "count"],
            rows=[(cluster_id, "2026-12-10T00:00:00Z", "error", 4)],
        )],
    )
    logs = FakeLogsQueryClient([
        response_for_rows([]), daily,
        response_for_rows([]), HttpResponseError(message="Daily query unavailable"),
    ])
    app = create_app(
        replace(state.settings, log_analytics_workspaces=(workspace, second)),
        state.repository, state.monitoring_store, logs_query_client_factory=lambda: logs,
    )
    with TestClient(app) as api:
        bootstrap_admin(api)
        response = api.get("/api/events", params={"include_daily": "true", "severity": "warning"})
        assert response.status_code == 200
        assert response.json()["daily"] == {
            "status": "partial",
            "points": [{"day": "2026-12-10", "critical": 0, "error": 4, "warning": 0}],
        }
        assert "'Error'" not in logs.queries[0]["query"]
        assert "'Error'" in logs.queries[1]["query"]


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
