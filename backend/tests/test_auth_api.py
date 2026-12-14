from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.updates import ARM_BASE_URL, CLUSTER_API_VERSION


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


def test_bootstrap_is_one_time_and_uses_secure_session(client: TestClient) -> None:
    assert client.get("/api/auth/status").json() == {
        "bootstrap_available": True,
        "bootstrap_initialized": False,
    }
    user = bootstrap_admin(client)
    assert user["role"] == "Platform Admin"
    assert client.cookies.get("ops_session")
    assert client.get("/api/auth/status").json() == {
        "bootstrap_available": False,
        "bootstrap_initialized": True,
    }

    second_token = csrf(client)
    response = client.post(
        "/api/auth/bootstrap",
        headers={"X-CSRF-Token": second_token},
        json={
            "email": "other@example.test",
            "display_name": "Other Admin",
            "password": "Correct Horse Battery 43!",
            "bootstrap_token": "test-bootstrap-token-with-32-characters",
        },
    )
    assert response.status_code == 409


def test_csrf_refresh_preserves_authenticated_session(client: TestClient) -> None:
    bootstrap_admin(client)
    original_token = client.cookies["ops_csrf"]

    response = client.get("/api/auth/csrf")

    assert response.json()["csrf_token"] == original_token
    assert "set-cookie" not in response.headers
    logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": original_token})
    assert logout.status_code == 200


def test_csrf_refresh_recovers_from_mismatched_session_token(client: TestClient) -> None:
    bootstrap_admin(client)
    client.cookies.set("ops_csrf", "stale-token", domain="testserver.local", path="/")

    token = csrf(client)

    assert client.get("/api/auth/session").status_code == 401
    assert token != "stale-token"
    response = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"email": "admin@example.test", "password": "Correct Horse Battery 42!"},
    )
    assert response.status_code == 200


def test_api_errors_include_correlation_id(client: TestClient) -> None:
    response = client.get("/api/dashboard")
    assert response.status_code == 401
    correlation_id = response.headers.get("x-correlation-id")
    assert correlation_id is not None
    assert len(correlation_id) == 32


def test_collection_version_requires_authentication_and_tracks_latest_summary(
    client: TestClient,
) -> None:
    assert client.get("/api/collection-version").status_code == 401
    bootstrap_admin(client)
    assert client.get("/api/collection-version").json() == {"generated_at": None}

    client.app.state.monitoring_store.summary["generated_at"] = "2026-12-10T10:00:00Z"
    assert client.get("/api/collection-version").json() == {
        "generated_at": "2026-12-10T10:00:00Z"
    }


def test_spa_routes_fall_back_to_index_without_masking_missing_api_or_assets(
    client: TestClient,
    tmp_path: Any,
) -> None:
    static_directory = tmp_path / "static"
    static_directory.mkdir()
    (static_directory / "index.html").write_text("<main>app shell</main>", encoding="utf-8")
    settings = replace(client.app.state.settings, static_dir=str(static_directory))
    app = create_app(settings, client.app.state.repository, client.app.state.monitoring_store)

    with TestClient(app) as static_client:
        route_response = static_client.get("/admin/users")
        dotted_route_response = static_client.get("/clusters/cluster.with-dots")
        missing_api_response = static_client.get("/api/missing")
        missing_asset_response = static_client.get("/assets/missing.js")

    assert route_response.status_code == 200
    assert route_response.text == "<main>app shell</main>"
    assert dotted_route_response.status_code == 200
    assert missing_api_response.status_code == 404
    assert missing_api_response.headers["content-type"].startswith("application/json")
    assert missing_asset_response.status_code == 404


def test_dashboard_marks_aggregates_unknown_when_no_clusters_are_collected(
    client: TestClient,
) -> None:
    bootstrap_admin(client)

    dashboard = client.get("/api/dashboard").json()

    assert dashboard["total_clusters"] == 0
    for field in (
        "total_vms",
        "running_vms",
        "stopped_vms",
        "total_storage_bytes",
        "used_storage_bytes",
        "active_errors",
        "active_warnings",
    ):
        assert dashboard[field] is None


def test_dashboard_reads_live_connectivity_separately_from_insights_health(
    client: TestClient,
) -> None:
    cluster_id = (
        "/subscriptions/00000000-0000-0000-0000-000000000001/"
        "resourceGroups/rg/providers/Microsoft.AzureStackHCI/clusters/cluster-a"
    )
    client.app.state.monitoring_store.summary["clusters"] = [
        {
            "id": cluster_id,
            "name": "cluster-a",
            "health_status": "unknown",
            "latest_metrics": {},
        }
    ]
    cluster_url = f"{ARM_BASE_URL}{cluster_id}?api-version={CLUSTER_API_VERSION}"

    class FakeArmJsonClient:
        def __init__(self) -> None:
            self.urls: list[str] = []
            self.closed = False

        def get_json(self, url: str) -> dict[str, Any]:
            self.urls.append(url)
            return {
                "properties": {
                    "status": "NotConnectedRecently",
                    "connectivityStatus": "Disconnected",
                    "lastSyncTimestamp": "2026-12-07T10:19:50Z",
                }
            }

        def close(self) -> None:
            self.closed = True

    arm_client = FakeArmJsonClient()
    settings = replace(
        client.app.state.settings,
        subscriptions=("00000000-0000-0000-0000-000000000001",),
    )
    app = create_app(
        settings,
        client.app.state.repository,
        client.app.state.monitoring_store,
        arm_json_client_factory=lambda: arm_client,
    )
    with TestClient(app) as configured_client:
        bootstrap_admin(configured_client)
        response = configured_client.get("/api/dashboard")

    assert response.status_code == 200
    cluster = response.json()["clusters"][0]
    assert cluster["health_status"] == "unknown"
    assert cluster["connectivity_status"] == "Disconnected"
    assert cluster["cluster_resource_status"] == "NotConnectedRecently"
    assert cluster["live_status_collection_status"] == "available"
    assert arm_client.urls == [cluster_url]
    assert arm_client.closed


def test_dashboard_uses_api_metrics_and_marks_clusters_stale_after_two_intervals(
    client: TestClient,
) -> None:
    bootstrap_admin(client)
    now = datetime.now(UTC)
    current_cluster = {
        "id": (
            "/subscriptions/one/resourceGroups/rg/providers/"
            "Microsoft.AzureStackHCI/clusters/current"
        ),
        "name": "current",
        "subscription_id": "one",
        "resource_group": "rg",
        "health_status": "healthy",
        "last_collected_at": (now - timedelta(minutes=9)).isoformat(),
        "latest_metrics": {},
        "used_storage_bytes": 50,
        "total_storage_bytes": 100,
        "active_errors": 2,
        "active_warnings": 1,
        "update_status": "available",
        "nodes": [{"uptime_seconds": 600}],
        "volumes": [{"name": "volume-a", "used_bytes": 30, "total_bytes": 50}],
    }
    stale_cluster = {
        "id": (
            "/subscriptions/one/resourceGroups/rg/providers/"
            "Microsoft.AzureStackHCI/clusters/stale"
        ),
        "name": "stale",
        "subscription_id": "one",
        "resource_group": "rg",
        "health_status": "unknown",
        "last_collected_at": (now - timedelta(minutes=11)).isoformat(),
        "latest_metrics": {},
        "used_storage_bytes": 50,
        "total_storage_bytes": 100,
        "active_errors": 3,
        "active_warnings": 4,
        "update_status": "up_to_date",
        "nodes": [{"uptime_seconds": 1200}],
        "volumes": [{"name": "volume-b", "used_bytes": None, "total_bytes": None}],
    }
    client.app.state.monitoring_store.summary["clusters"] = [current_cluster, stale_cluster]

    response = client.get("/api/dashboard")

    assert response.status_code == 200
    dashboard = response.json()
    assert dashboard["stale_clusters"] == 1
    assert dashboard["storage_used_percent"] == 50.0
    assert dashboard["active_errors"] == 5
    assert dashboard["active_warnings"] == 5
    assert dashboard["updates_available"] == 1
    assert dashboard["update_collection_interval_hours"] == 6
    assert dashboard["average_uptime_seconds"] == 900
    assert dashboard["clusters"][0]["volumes"][0]["used_percent"] == 60.0
    assert dashboard["clusters"][1]["volumes"][0]["used_percent"] is None


def test_dashboard_prefers_vm_inventory_count_when_available(client: TestClient) -> None:
    bootstrap_admin(client)
    client.app.state.monitoring_store.summary["clusters"] = [
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/current"
            ),
            "name": "current",
            "subscription_id": "one",
            "resource_group": "rg",
            "health_status": "healthy",
            "last_collected_at": datetime.now(UTC).isoformat(),
            "latest_metrics": {},
            "vm_count": 9,
            "virtual_machines": [{"id": "vm-1"}, {"id": "vm-2"}],
            "vm_inventory_status": "available",
        }
    ]

    dashboard = client.get("/api/dashboard").json()

    assert dashboard["total_vms"] == 2


def test_dashboard_shows_known_partial_metrics_with_cluster_coverage(
    client: TestClient,
) -> None:
    bootstrap_admin(client)
    client.app.state.monitoring_store.summary["clusters"] = [
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/reported"
            ),
            "name": "reported",
            "vm_inventory_status": "available",
            "virtual_machines": [{"id": "vm-1"}, {"id": "vm-2"}],
            "running_vm_count": 1,
            "stopped_vm_count": 1,
            "used_storage_bytes": 60,
            "total_storage_bytes": 100,
            "active_errors": 2,
            "active_warnings": 1,
            "latest_metrics": {},
        },
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/missing"
            ),
            "name": "missing",
            "vm_inventory_status": "collection_failed",
            "latest_metrics": {},
        },
    ]

    dashboard = client.get("/api/dashboard").json()

    assert dashboard["total_vms"] == 2
    assert dashboard["running_vms"] == 1
    assert dashboard["total_storage_bytes"] == 100
    assert dashboard["used_storage_bytes"] == 60
    assert dashboard["storage_used_percent"] == 60.0
    assert dashboard["active_errors"] == 2
    assert dashboard["metric_coverage"] == {
        "expected_clusters": 2,
        "vm_inventory_clusters": 1,
        "vm_state_clusters": 1,
        "storage_clusters": 1,
        "event_clusters": 1,
    }


def test_update_aggregate_remains_unknown_when_any_accessible_cluster_is_unknown(
    client: TestClient,
) -> None:
    bootstrap_admin(client)
    monitoring_store = client.app.state.monitoring_store
    monitoring_store.summary["clusters"] = [
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/current"
            ),
            "name": "current",
            "update_status": "up_to_date",
            "latest_metrics": {},
        },
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/unknown"
            ),
            "name": "unknown",
            "update_status": "unavailable",
            "latest_metrics": {},
        },
    ]

    dashboard = client.get("/api/dashboard").json()

    assert dashboard["updates_available"] is None
    assert dashboard["clusters"][0]["update_status"] == "up_to_date"
    assert dashboard["clusters"][1]["update_status"] == "unavailable"


def test_login_requires_csrf_and_authenticates_local_account(client: TestClient) -> None:
    bootstrap_admin(client)
    client.post("/api/auth/logout", headers={"X-CSRF-Token": client.cookies["ops_csrf"]})
    token = csrf(client)
    denied = client.post(
        "/api/auth/login",
        json={"email": "admin@example.test", "password": "Correct Horse Battery 42!"},
    )
    assert denied.status_code == 403

    response = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"email": "ADMIN@example.test", "password": "Correct Horse Battery 42!"},
    )
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "Platform Admin"
    assert client.cookies.get("ops_session")


def test_cluster_permissions_filter_aggregates_and_detail_reads(client: TestClient) -> None:
    admin = bootstrap_admin(client)
    monitoring_store = client.app.state.monitoring_store
    monitoring_store.summary["clusters"] = [
        {
            "id": (
                "/subscriptions/one/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/visible"
            ),
            "name": "visible",
            "subscription_id": "one",
            "resource_group": "rg",
            "health_status": "unknown",
            "last_collected_at": None,
            "latest_metrics": {},
            "vm_count": 2,
            "updates": [{"name": "visible-update"}],
            "update_runs": [{"state": "Succeeded"}],
        },
        {
            "id": (
                "/subscriptions/two/resourceGroups/rg/providers/"
                "Microsoft.AzureStackHCI/clusters/hidden"
            ),
            "name": "hidden",
            "subscription_id": "two",
            "resource_group": "rg",
            "health_status": "critical",
            "last_collected_at": None,
            "latest_metrics": {},
            "vm_count": None,
            "updates": [{"name": "hidden-update"}],
            "update_runs": [{"state": "Failed"}],
        },
    ]
    monitoring_store.summary["collection_failures"] = [
        {"cluster_id": monitoring_store.summary["clusters"][0]["id"], "error": "MonitorError"},
        {"cluster_id": monitoring_store.summary["clusters"][1]["id"], "error": "MonitorError"},
    ]
    admin_dashboard = client.get("/api/dashboard").json()
    assert admin_dashboard["total_vms"] == 2
    assert admin_dashboard["metric_coverage"]["vm_inventory_clusters"] == 1
    assert admin_dashboard["metric_coverage"]["expected_clusters"] == 2
    token = client.cookies["ops_csrf"]
    create = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": token},
        json={
            "email": "operator@example.test",
            "display_name": "Assigned Operator",
            "password": "Another Safe Password 44!",
            "role": "Operator",
            "cluster_permissions": [monitoring_store.summary["clusters"][0]["id"]],
        },
    )
    assert create.status_code == 201
    assert admin["role"] == "Platform Admin"

    client.post("/api/auth/logout", headers={"X-CSRF-Token": client.cookies["ops_csrf"]})
    token = csrf(client)
    login = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"email": "operator@example.test", "password": "Another Safe Password 44!"},
    )
    assert login.status_code == 200

    dashboard = client.get("/api/dashboard")
    assert dashboard.status_code == 200
    assert [cluster["name"] for cluster in dashboard.json()["clusters"]] == ["visible"]
    assert dashboard.json()["total_vms"] == 2
    assert dashboard.json()["metric_coverage"]["expected_clusters"] == 1
    assert dashboard.json()["clusters"][0]["updates"] == [{"name": "visible-update"}]
    assert dashboard.json()["clusters"][0]["update_runs"] == [{"state": "Succeeded"}]
    assert dashboard.json()["total_clusters"] == 1
    assert dashboard.json()["total_vms"] == 2
    assert dashboard.json()["collection_failures"] == [
        {
            "cluster_id": monitoring_store.summary["clusters"][0]["id"],
            "error": "MonitorError",
        }
    ]
    hidden = client.get(
        "/api/cluster",
        params={
            "cluster_id": monitoring_store.summary["clusters"][1]["id"],
        },
    )
    assert hidden.status_code == 404
    visible_case_variant = client.get(
        "/api/cluster",
        params={
            "cluster_id": monitoring_store.summary["clusters"][0]["id"].upper(),
        },
    )
    assert visible_case_variant.status_code == 200


def test_password_reset_revokes_existing_sessions(client: TestClient) -> None:
    admin = bootstrap_admin(client)
    token = client.cookies["ops_csrf"]
    issued = client.post(
        f"/api/admin/users/{admin['id']}/reset-password",
        headers={"X-CSRF-Token": token},
    )
    assert issued.status_code == 200
    reset_token = issued.json()["reset_token"]

    token = csrf(client)
    reset = client.post(
        "/api/auth/reset-password",
        headers={"X-CSRF-Token": token},
        json={"token": reset_token, "new_password": "New Secure Password 55!"},
    )
    assert reset.status_code == 200
    assert client.get("/api/auth/session").status_code == 401

    token = csrf(client)
    login = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"email": "admin@example.test", "password": "New Secure Password 55!"},
    )
    assert login.status_code == 200


def test_non_admin_cannot_read_user_directory(client: TestClient) -> None:
    bootstrap_admin(client)
    client.post("/api/auth/logout", headers={"X-CSRF-Token": client.cookies["ops_csrf"]})
    token = csrf(client)
    response = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"email": "missing@example.test", "password": "not the password"},
    )
    assert response.status_code == 401
    assert client.get("/api/admin/users").status_code == 401


def test_responses_include_security_headers_and_api_responses_are_not_cached(
    client: TestClient,
) -> None:
    response = client.get("/api/auth/status")

    policy = response.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "script-src 'self'" in policy and "unsafe-eval" not in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in response.headers


def test_production_hides_openapi_schema_and_enables_hsts(client: TestClient) -> None:
    settings = replace(
        client.app.state.settings,
        app_env="production",
        table_endpoint="https://example.table.core.windows.net/",
        blob_endpoint="https://example.blob.core.windows.net/",
    )
    app = create_app(
        settings,
        client.app.state.repository,
        client.app.state.monitoring_store,
    )
    with TestClient(app, base_url="https://testserver") as production_client:
        assert client.get("/openapi.json").status_code == 200
        assert production_client.get("/openapi.json").status_code == 404
        response = production_client.get("/api/healthz")
        assert response.headers["strict-transport-security"].startswith("max-age=31536000")


def _request_with_forwarded_for(peer: str, *forwarded_for: str) -> Any:
    from starlette.requests import Request

    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"x-forwarded-for", value.encode()) for value in forwarded_for],
            "client": (peer, 443),
        }
    )


def test_client_ip_ignores_client_supplied_forwarded_entries(client: TestClient) -> None:
    from app.main import client_ip

    production = replace(client.app.state.settings, app_env="production")
    development = client.app.state.settings

    spoofed = _request_with_forwarded_for("100.64.0.1", "1.1.1.1, 20.50.60.70")
    assert client_ip(spoofed, production) == "20.50.60.70"
    assert client_ip(spoofed, development) == "100.64.0.1"

    behind_internal_hop = _request_with_forwarded_for(
        "10.0.0.2", "1.1.1.1, 20.50.60.70, 10.0.0.5"
    )
    assert client_ip(behind_internal_hop, production) == "20.50.60.70"

    garbage = _request_with_forwarded_for("10.0.0.2", "20.50.60.70, not-an-ip")
    assert client_ip(garbage, production) == "10.0.0.2"
    assert client_ip(_request_with_forwarded_for("10.0.0.2"), production) == "10.0.0.2"


def test_login_rate_limit_cannot_be_bypassed_with_forwarded_headers(client: TestClient) -> None:
    settings = replace(
        client.app.state.settings,
        app_env="production",
        table_endpoint="https://example.table.core.windows.net/",
        blob_endpoint="https://example.blob.core.windows.net/",
    )
    app = create_app(settings, client.app.state.repository, client.app.state.monitoring_store)
    with TestClient(app, base_url="https://testserver") as production_client:
        token = csrf(production_client)
        statuses = [
            production_client.post(
                "/api/auth/login",
                headers={
                    "X-CSRF-Token": token,
                    "X-Forwarded-For": f"1.1.1.{attempt}, 20.50.60.70",
                },
                json={"email": "nobody@example.test", "password": "wrong-password"},
            ).status_code
            for attempt in range(11)
        ]

    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


def test_bootstrap_is_rate_limited(client: TestClient) -> None:
    token = csrf(client)
    statuses = [
        client.post(
            "/api/auth/bootstrap",
            headers={"X-CSRF-Token": token},
            json={
                "email": "admin@example.test",
                "display_name": "Platform Admin",
                "password": "Correct Horse Battery 42!",
                "bootstrap_token": "wrong-token-é",
            },
        ).status_code
        for _attempt in range(11)
    ]

    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


def test_bootstrap_rejects_a_configured_token_shorter_than_32_characters(
    client: TestClient,
) -> None:
    settings = replace(client.app.state.settings, bootstrap_admin_token="short-token")
    app = create_app(settings, client.app.state.repository, client.app.state.monitoring_store)
    with TestClient(app) as short_token_client:
        token = csrf(short_token_client)
        response = short_token_client.post(
            "/api/auth/bootstrap",
            headers={"X-CSRF-Token": token},
            json={
                "email": "admin@example.test",
                "display_name": "Platform Admin",
                "password": "Correct Horse Battery 42!",
                "bootstrap_token": "short-token",
            },
        )

    assert response.status_code == 503
    assert "at least 32 characters" in response.json()["detail"]


def test_last_enabled_platform_admin_cannot_be_demoted_or_disabled(client: TestClient) -> None:
    admin = bootstrap_admin(client)
    token = client.cookies["ops_csrf"]

    for change in ({"role": "Viewer"}, {"enabled": False}):
        response = client.patch(
            f"/api/admin/users/{admin['id']}",
            headers={"X-CSRF-Token": token},
            json=change,
        )
        assert response.status_code == 409

    second = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": token},
        json={
            "email": "second-admin@example.test",
            "display_name": "Second Admin",
            "password": "Correct Horse Battery 43!",
            "role": "Platform Admin",
        },
    )
    assert second.status_code == 201
    response = client.patch(
        f"/api/admin/users/{admin['id']}",
        headers={"X-CSRF-Token": token},
        json={"role": "Operations Admin"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "Operations Admin"
