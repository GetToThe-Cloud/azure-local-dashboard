from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.release_updates import (
    RELEASE_STATUS_KEY,
    UPDATE_EXECUTION_KEY,
    ReleaseCheckError,
    application_update_status,
    fetch_latest_release,
    refresh_release_status,
    validate_release_image_manifest,
    version_tuple,
    write_state,
)
from app.repository import SQLiteRepository
from app.security import isoformat
from app.update_deployer import (
    UpdateDeploymentError,
    UpdateTarget,
    apply_release_update,
    resource_matches,
    update_container_template,
)

IMAGE_REPOSITORY = "ghcr.io/buzzict/azure-local-dashboard"
PINNED_IMAGE = f"{IMAGE_REPOSITORY}@sha256:{'a' * 64}"


def _release(version: str) -> dict[str, str]:
    return {
        "version": version,
        "url": f"https://github.com/GetToThe-Cloud/azure-local-dashboard/releases/tag/{version}",
        "published_at": "2026-01-01T00:00:00Z",
    }


def test_version_tuple_accepts_only_repository_release_versions() -> None:
    assert version_tuple("0.12.3") == (0, 12, 3)
    with pytest.raises(ReleaseCheckError):
        version_tuple("v0.12.3")
    with pytest.raises(ReleaseCheckError):
        version_tuple("0.12")


def test_fetch_latest_release_validates_github_response(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(
        {
            "tag_name": "0.6.0",
            "html_url": "https://github.com/GetToThe-Cloud/azure-local-dashboard/releases/tag/0.6.0",
            "published_at": "2026-01-01T00:00:00Z",
            "draft": False,
            "prerelease": False,
        }
    ).encode()

    class Response:
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return payload

    requests: list[Any] = []

    def fake_urlopen(request: Any, timeout: int) -> Response:
        requests.append((request, timeout))
        return Response()

    monkeypatch.setattr("app.release_updates.urlopen", fake_urlopen)

    assert fetch_latest_release() == _release("0.6.0")
    request, timeout = requests[0]
    assert (
        request.full_url
        == "https://api.github.com/repos/GetToThe-Cloud/azure-local-dashboard/releases/latest"
    )
    assert request.headers["User-agent"] == "azure-local-operations-monitor"
    assert timeout == 10


def test_release_workflow_publishes_digest_pinned_image_without_rebuilding_versions() -> None:
    repository_root = Path(__file__).resolve().parents[2]
    workflow = (repository_root / ".github/workflows/release.yml").read_text(
        encoding="utf-8"
    )
    image_job = workflow.split("\n  image:\n", maxsplit=1)[1].split("\n  publish:\n")[0]
    publish_job = workflow.split("\n  publish:\n", maxsplit=1)[1]

    assert "contents: write" not in image_job
    assert "secrets.GHCR_TOKEN" not in publish_job
    assert "steps.existing.outputs.digest == ''" in image_job
    assert "actions/attest-build-provenance@" in image_job
    assert "applicationImage: image" in publish_job
    assert "azuredeploy.json image.json" in publish_job
    for line in workflow.splitlines():
        if "uses:" in line:
            assert re.search(r"@[0-9a-f]{40}\b", line), line


def test_release_status_is_cached_for_one_hour_and_tracks_newer_release(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "release-status.db"))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    calls = 0

    def fetcher() -> dict[str, str]:
        nonlocal calls
        calls += 1
        return _release("0.6.0")

    first = refresh_release_status(repository, "0.5.0", now, fetcher)
    cached = refresh_release_status(
        repository,
        "0.5.0",
        now + timedelta(minutes=30),
        lambda: (_ for _ in ()).throw(AssertionError("cache should avoid a GitHub request")),
    )

    assert calls == 1
    assert first["check_status"] == "available"
    assert cached["update_available"] is True
    assert application_update_status(repository, "0.6.0")["check_status"] == "up_to_date"


def test_release_status_surfaces_failed_checks(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "release-error.db"))

    def fail() -> dict[str, str]:
        raise ReleaseCheckError("GitHubUnavailable")

    status = refresh_release_status(
        repository,
        "0.5.0",
        datetime(2026, 1, 1, tzinfo=UTC),
        fail,
    )

    assert status["check_status"] == "check_failed"
    assert status["error_code"] == "GitHubUnavailable"
    assert status["update_available"] is False


def test_manual_release_check_bypasses_hourly_cache(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "manual-release.db"))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    refresh_release_status(repository, "0.6.1", now, lambda: _release("0.6.1"))
    status = refresh_release_status(
        repository, "0.6.1", now + timedelta(minutes=1), lambda: _release("0.6.2"), force=True
    )
    assert status["latest_version"] == "0.6.2"
    assert status["update_available"] is True


def test_update_template_preserves_configuration_and_updates_version() -> None:
    resource = {
        "location": "eastus",
        "properties": {
            "template": {
                "containers": [
                    {
                        "name": "dashboard",
                        "image": "old/image:0.5.0",
                        "env": [
                            {"name": "APP_VERSION", "value": "0.5.0"},
                            {"name": "SECRET", "secretRef": "existing-secret"},
                        ],
                    }
                ],
                "scale": {"minReplicas": 0, "maxReplicas": 3},
            }
        },
    }

    updated = update_container_template(
        resource,
        "dashboard",
        f"{IMAGE_REPOSITORY}:0.6.0",
        "0.6.0",
        "2026-01-01T00:00:00Z",
    )

    assert updated["containers"][0]["image"] == f"{IMAGE_REPOSITORY}:0.6.0"
    environment = {entry["name"]: entry for entry in updated["containers"][0]["env"]}
    assert environment["APP_VERSION"]["value"] == "0.6.0"
    assert environment["GIT_SHA"]["value"] == "unknown"
    assert environment["BUILD_TIMESTAMP"]["value"] == "2026-01-01T00:00:00Z"
    assert environment["SECRET"]["secretRef"] == "existing-secret"
    assert updated["scale"] == {"minReplicas": 0, "maxReplicas": 3}
    assert resource["properties"]["template"]["containers"][0]["image"] == "old/image:0.5.0"


class FakeArmClient:
    def __init__(self, resources: dict[str, dict[str, Any]]) -> None:
        self.resources = resources
        self.fail_once_for: str | None = None

    def get_resource(self, resource_id: str) -> dict[str, Any]:
        return deepcopy(self.resources[resource_id])

    def patch_resource(
        self,
        resource_id: str,
        body: dict[str, Any],
        target: UpdateTarget,
        expected_image: str,
        expected_version: str | None,
    ) -> None:
        if self.fail_once_for == resource_id:
            self.fail_once_for = None
            raise UpdateDeploymentError("AzureResourceRequestFailed")
        resource = self.resources[resource_id]
        resource["properties"]["template"] = deepcopy(body["properties"]["template"])
        if "location" in body:
            resource["location"] = body["location"]
        assert resource_matches(resource, target.container_name, expected_image, expected_version)


def _resource(resource_id: str, container_name: str) -> dict[str, Any]:
    return {
        "id": resource_id,
        "location": "eastus",
        "properties": {
            "provisioningState": "Succeeded",
            "template": {
                "containers": [
                    {
                        "name": container_name,
                        "image": "ghcr.io/buzzict/azure-local-dashboard:0.5.0",
                        "env": [{"name": "APP_VERSION", "value": "0.5.0"}],
                    }
                ]
            },
        },
    }


def test_update_applies_versioned_image_to_all_targets_and_records_status(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "update-success.db"))
    write_state(
        repository,
        UPDATE_EXECUTION_KEY,
        {"request_id": "request-1", "status": "queued", "target_version": "0.6.2"},
    )
    targets = [
        UpdateTarget(
            "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/containerApps/app",
            "dashboard",
        ),
        UpdateTarget(
            "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/jobs/collector",
            "collector",
        ),
        UpdateTarget(
            "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/jobs/updater", "updater"
        ),
    ]
    arm = FakeArmClient(
        {
            target.resource_id: _resource(target.resource_id, target.container_name)
            for target in targets
        }
    )

    result = apply_release_update(
        repository,
        "0.5.0",
        targets,
        arm,  # type: ignore[arg-type]
        lambda: _release("0.6.2"),
        lambda version: PINNED_IMAGE,
    )

    assert result["status"] == "succeeded"
    assert result["target_version"] == "0.6.2"
    for target in targets:
        resource = arm.resources[target.resource_id]
        assert resource_matches(
            resource,
            target.container_name,
            PINNED_IMAGE,
            "0.6.2",
        )
    assert repository.get(UPDATE_EXECUTION_KEY)[0]["status"] == "succeeded"


def test_update_rolls_back_targets_after_partial_failure(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "update-rollback.db"))
    write_state(
        repository,
        UPDATE_EXECUTION_KEY,
        {"request_id": "request-2", "status": "queued", "target_version": "0.6.0"},
    )
    targets = [
        UpdateTarget(
            "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/containerApps/app",
            "dashboard",
        ),
        UpdateTarget(
            "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/jobs/collector",
            "collector",
        ),
    ]
    arm = FakeArmClient(
        {
            target.resource_id: _resource(target.resource_id, target.container_name)
            for target in targets
        }
    )
    arm.fail_once_for = targets[1].resource_id

    with pytest.raises(UpdateDeploymentError, match="UpdateFailedAndRolledBack"):
        apply_release_update(
            repository,
            "0.5.0",
            targets,
            arm,  # type: ignore[arg-type]
            lambda: _release("0.6.0"),
            lambda version: PINNED_IMAGE,
        )

    for target in targets:
        resource = arm.resources[target.resource_id]
        assert resource_matches(
            resource,
            target.container_name,
            f"{IMAGE_REPOSITORY}:0.5.0",
            "0.5.0",
        )
    assert repository.get(UPDATE_EXECUTION_KEY)[0]["status"] == "failed"


def test_update_refuses_a_release_other_than_the_approved_version(tmp_path: Any) -> None:
    repository = SQLiteRepository(str(tmp_path / "update-approved.db"))
    write_state(
        repository,
        UPDATE_EXECUTION_KEY,
        {"request_id": "request-3", "status": "queued", "target_version": "0.6.0"},
    )
    target = UpdateTarget(
        "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/containerApps/app",
        "dashboard",
    )
    arm = FakeArmClient({target.resource_id: _resource(target.resource_id, "dashboard")})

    with pytest.raises(UpdateDeploymentError, match="ReleaseChangedSinceApproval"):
        apply_release_update(
            repository,
            "0.5.0",
            [target],
            arm,  # type: ignore[arg-type]
            lambda: _release("0.6.1"),
            lambda version: PINNED_IMAGE,
        )

    assert arm.resources[target.resource_id]["properties"]["template"]["containers"][0][
        "image"
    ] == f"{IMAGE_REPOSITORY}:0.5.0"
    stored = repository.get(UPDATE_EXECUTION_KEY)[0]
    assert stored["status"] == "failed"
    assert stored["error_code"] == "ReleaseChangedSinceApproval"


@pytest.mark.parametrize(
    "manifest",
    [
        {"version": "0.6.0", "image": f"{IMAGE_REPOSITORY}:0.6.0"},
        {"version": "0.6.0", "image": f"ghcr.io/attacker/image@sha256:{'a' * 64}"},
        {"version": "0.6.1", "image": PINNED_IMAGE},
        {"version": "0.6.0", "image": f"{PINNED_IMAGE}\n"},
        ["not", "an", "object"],
    ],
)
def test_release_image_manifest_requires_digest_pinned_release_image(manifest: Any) -> None:
    with pytest.raises(ReleaseCheckError, match="InvalidReleaseImageManifest"):
        validate_release_image_manifest(manifest, "0.6.0")
    assert (
        validate_release_image_manifest({"version": "0.6.0", "image": PINNED_IMAGE}, "0.6.0")
        == PINNED_IMAGE
    )


class FakeJobStarter:
    def __init__(self) -> None:
        self.calls = 0

    def start(self) -> dict[str, str]:
        self.calls += 1
        return {"execution_id": "/jobs/updater/executions/run-1", "execution_name": "run-1"}


def _new_admin_client(
    client: TestClient,
    update_job_resource_id: str | None,
    starter: FakeJobStarter,
) -> TestClient:
    settings = replace(
        client.app.state.settings,
        update_job_resource_id=update_job_resource_id,
    )
    app = create_app(
        settings,
        client.app.state.repository,
        client.app.state.monitoring_store,
        job_start_client_factory=lambda: starter,
    )
    return TestClient(app)


def test_platform_admin_can_start_one_update_job(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    starter = FakeJobStarter()
    with _new_admin_client(
        client, "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/jobs/updater", starter
    ) as admin_client:
        assert admin_client.get("/api/admin/application-update").status_code == 401
        csrf = admin_client.get("/api/auth/csrf").json()["csrf_token"]
        bootstrap = admin_client.post(
            "/api/auth/bootstrap",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "admin@example.test",
                "display_name": "Platform Admin",
                "password": "Correct Horse Battery 42!",
                "bootstrap_token": "test-bootstrap-token-with-32-characters",
            },
        )
        assert bootstrap.status_code == 200
        csrf = admin_client.cookies["ops_csrf"]
        assert admin_client.get("/api/auth/csrf").json()["csrf_token"] == csrf
        assert admin_client.get("/api/auth/session").status_code == 200
        repository = admin_client.app.state.repository
        monkeypatch.setattr("app.release_updates._fetch_release", lambda _url: _release("0.6.2"))
        write_state(
            repository,
            RELEASE_STATUS_KEY,
            {
                "current_version": "0.6.1",
                "latest_version": "0.6.2",
                "release_url": _release("0.6.2")["url"],
                "release_published_at": _release("0.6.2")["published_at"],
                "checked_at": isoformat(datetime.now(UTC)),
                "last_successful_check_at": isoformat(datetime.now(UTC)),
                "check_status": "available",
                "update_available": True,
            },
        )
        assert admin_client.post("/api/admin/application-update/check").status_code == 403
        checked = admin_client.post(
            "/api/admin/application-update/check", headers={"X-CSRF-Token": csrf}
        )
        assert checked.status_code == 200
        assert checked.json()["latest_version"] == "0.6.2"
        response = admin_client.post(
            "/api/admin/application-update/start",
            headers={"X-CSRF-Token": csrf},
        )
        second_response = admin_client.post(
            "/api/admin/application-update/start",
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 202, response.text
        assert response.json()["target_version"] == "0.6.2"
        assert response.json()["execution"]["status"] == "queued"
        assert second_response.status_code == 409
        assert starter.calls == 1
        assert (
            admin_client.get("/api/admin/application-update").json()["execution"]["status"]
            == "queued"
        )


def test_application_update_endpoint_is_platform_admin_only(client: TestClient) -> None:
    starter = FakeJobStarter()
    with _new_admin_client(
        client, "/subscriptions/one/resourceGroups/rg/providers/Microsoft.App/jobs/updater", starter
    ) as update_client:
        csrf = update_client.get("/api/auth/csrf").json()["csrf_token"]
        bootstrap = update_client.post(
            "/api/auth/bootstrap",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "admin@example.test",
                "display_name": "Platform Admin",
                "password": "Correct Horse Battery 42!",
                "bootstrap_token": "test-bootstrap-token-with-32-characters",
            },
        )
        assert bootstrap.status_code == 200
        csrf = update_client.cookies["ops_csrf"]
        created = update_client.post(
            "/api/admin/users",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "ops@example.test",
                "display_name": "Operations Admin",
                "password": "Another Safe Password 44!",
                "role": "Operations Admin",
                "cluster_permissions": [],
            },
        )
        assert created.status_code == 201
        csrf = update_client.cookies["ops_csrf"]
        update_client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        csrf = update_client.get("/api/auth/csrf").json()["csrf_token"]
        login = update_client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf},
            json={"email": "ops@example.test", "password": "Another Safe Password 44!"},
        )
        assert login.status_code == 200

        assert update_client.get("/api/admin/application-update").status_code == 403
        assert update_client.post(
            "/api/admin/application-update/check",
            headers={"X-CSRF-Token": update_client.cookies["ops_csrf"]},
        ).status_code == 403
        assert starter.calls == 0
