from __future__ import annotations

from fastapi.testclient import TestClient


def csrf(client: TestClient) -> str:
    return client.get("/api/auth/csrf").json()["csrf_token"]


def bootstrap_admin(client: TestClient) -> None:
    response = client.post(
        "/api/auth/bootstrap",
        headers={"X-CSRF-Token": csrf(client)},
        json={
            "email": "admin@example.test",
            "display_name": "Platform Admin",
            "password": "Correct Horse Battery 42!",
            "bootstrap_token": "test-bootstrap-token-with-32-characters",
        },
    )
    assert response.status_code == 200


def test_monitoring_settings_are_validated_persisted_and_audited(client: TestClient) -> None:
    bootstrap_admin(client)
    defaults = client.get("/api/admin/monitoring-settings")
    assert defaults.status_code == 200
    assert defaults.json()["storage_warning_percent"] == 75
    assert defaults.json()["storage_critical_percent"] == 85
    assert defaults.json()["updated_at"] is None

    updated = client.put(
        "/api/admin/monitoring-settings",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={"storage_warning_percent": 80, "storage_critical_percent": 92},
    )
    assert updated.status_code == 200
    assert updated.json()["storage_warning_percent"] == 80
    assert updated.json()["storage_critical_percent"] == 92

    dashboard = client.get("/api/dashboard").json()
    assert dashboard["storage_thresholds"] == {
        "storage_warning_percent": 80,
        "storage_critical_percent": 92,
    }
    audit = client.get("/api/admin/audit").json()
    assert any(item["action"] == "admin.monitoring_settings_updated" for item in audit)

    invalid = client.put(
        "/api/admin/monitoring-settings",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={"storage_warning_percent": 90, "storage_critical_percent": 85},
    )
    assert invalid.status_code == 422
    boolean_threshold = client.put(
        "/api/admin/monitoring-settings",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={"storage_warning_percent": True, "storage_critical_percent": 85},
    )
    assert boolean_threshold.status_code == 422
    assert client.get("/api/dashboard").json()["storage_thresholds"] == {
        "storage_warning_percent": 80,
        "storage_critical_percent": 92,
    }


def test_monitoring_settings_api_rejects_non_admin_users(client: TestClient) -> None:
    bootstrap_admin(client)
    created = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={
            "email": "operator@example.test",
            "display_name": "Operator",
            "password": "Another Safe Password 44!",
            "role": "Operator",
            "cluster_permissions": [],
        },
    )
    assert created.status_code == 201
    assert client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
    ).status_code == 200
    logged_in = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf(client)},
        json={"email": "operator@example.test", "password": "Another Safe Password 44!"},
    )
    assert logged_in.status_code == 200

    assert client.get("/api/admin/monitoring-settings").status_code == 403
    denied = client.put(
        "/api/admin/monitoring-settings",
        headers={"X-CSRF-Token": client.cookies["ops_csrf"]},
        json={"storage_warning_percent": 80, "storage_critical_percent": 90},
    )
    assert denied.status_code == 403
