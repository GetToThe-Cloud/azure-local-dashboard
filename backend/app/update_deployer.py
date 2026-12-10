from __future__ import annotations

import copy
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from azure.core.exceptions import AzureError
from azure.identity import ManagedIdentityCredential

from app.release_updates import (
    UPDATE_EXECUTION_KEY,
    ReleaseCheckError,
    fetch_release,
    update_execution_if_request,
    version_tuple,
)
from app.repository import StateRepository, create_repository
from app.security import isoformat
from app.settings import Settings

logger = logging.getLogger("azure_local_updater")
ARM_API_VERSION = "2024-03-01"
ARM_BASE_URL = "https://management.azure.com"
ARM_TOKEN_SCOPE = "https://management.azure.com/.default"
IMAGE_REPOSITORY = "ghcr.io/buzzict/azure-local-dashboard"
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 600


class UpdateDeploymentError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ArmClient:
    def __init__(self, credential: Any) -> None:
        self._credential = credential

    def get_resource(self, resource_id: str) -> dict[str, Any]:
        return self._request("GET", self._resource_url(resource_id))

    def patch_resource(
        self,
        resource_id: str,
        body: dict[str, Any],
        target: UpdateTarget,
        expected_image: str,
        expected_version: str | None,
    ) -> None:
        self._request("PATCH", self._resource_url(resource_id), body)
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        while True:
            resource = self.get_resource(resource_id)
            properties = resource.get("properties")
            state = properties.get("provisioningState") if isinstance(properties, dict) else None
            if isinstance(state, str) and state.casefold() in {"failed", "canceled"}:
                raise UpdateDeploymentError("AzureResourceUpdateFailed")
            if (
                state is None or (isinstance(state, str) and state.casefold() == "succeeded")
            ) and resource_matches(
                resource,
                target.container_name,
                expected_image,
                expected_version,
            ):
                return
            if time.monotonic() >= deadline:
                raise UpdateDeploymentError("AzureResourceUpdateTimedOut")
            time.sleep(POLL_INTERVAL_SECONDS)

    @staticmethod
    def _resource_url(resource_id: str) -> str:
        parts = [part for part in resource_id.strip("/").split("/") if part]
        if (
            len(parts) != 8
            or parts[0].casefold() != "subscriptions"
            or parts[2].casefold() != "resourcegroups"
            or parts[4].casefold() != "providers"
            or parts[5].casefold() != "microsoft.app"
            or parts[6].casefold() not in {"containerapps", "jobs"}
        ):
            raise UpdateDeploymentError("InvalidTargetResource")
        normalized = "/" + "/".join(parts)
        return f"{ARM_BASE_URL}{normalized}?api-version={ARM_API_VERSION}"

    def _request(
        self,
        method: str,
        url: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = self._credential.get_token(ARM_TOKEN_SCOPE)
        request = Request(
            url,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": f"Bearer {token.token}",
                "Content-Type": "application/json",
            },
            method=method,
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = response.read(1_048_577)
        except HTTPError as error:
            logger.error("Azure Container Apps request failed with HTTP %d", error.code)
            raise UpdateDeploymentError("AzureResourceRequestFailed") from error
        except (TimeoutError, URLError, OSError) as error:
            raise UpdateDeploymentError("AzureResourceRequestFailed") from error
        if len(payload) > 1_048_576:
            raise UpdateDeploymentError("AzureResponseTooLarge")
        try:
            result = json.loads(payload) if payload else {}
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise UpdateDeploymentError("InvalidAzureResponse") from error
        if not isinstance(result, dict):
            raise UpdateDeploymentError("InvalidAzureResponse")
        return result


class UpdateTarget:
    def __init__(self, resource_id: str, container_name: str) -> None:
        self.resource_id = resource_id
        self.container_name = container_name


def resource_matches(
    resource: dict[str, Any],
    container_name: str,
    expected_image: str,
    expected_version: str | None,
) -> bool:
    properties = resource.get("properties")
    template = properties.get("template") if isinstance(properties, dict) else None
    containers = template.get("containers") if isinstance(template, dict) else None
    if not isinstance(containers, list):
        return False
    container = next(
        (
            item
            for item in containers
            if isinstance(item, dict) and item.get("name") == container_name
        ),
        None,
    )
    if container is None or container.get("image") != expected_image:
        return False
    if expected_version is None:
        return True
    environment = container.get("env")
    if not isinstance(environment, list):
        return False
    return any(
        isinstance(item, dict)
        and item.get("name") == "APP_VERSION"
        and item.get("value") == expected_version
        for item in environment
    )


def update_container_template(
    resource: dict[str, Any],
    container_name: str,
    image: str,
    version: str,
    published_at: str,
) -> dict[str, Any]:
    properties = resource.get("properties")
    template = properties.get("template") if isinstance(properties, dict) else None
    if not isinstance(template, dict) or not isinstance(template.get("containers"), list):
        raise UpdateDeploymentError("InvalidTargetTemplate")
    updated = copy.deepcopy(template)
    container = next(
        (
            item
            for item in updated["containers"]
            if isinstance(item, dict) and item.get("name") == container_name
        ),
        None,
    )
    if container is None:
        raise UpdateDeploymentError("TargetContainerNotFound")

    container["image"] = image
    env = container.get("env")
    if not isinstance(env, list):
        env = []
        container["env"] = env
    values = {
        "APP_VERSION": version,
        "GIT_SHA": "unknown",
        "BUILD_TIMESTAMP": published_at,
    }
    for name, value in values.items():
        existing = next(
            (item for item in env if isinstance(item, dict) and item.get("name") == name),
            None,
        )
        if existing is None:
            env.append({"name": name, "value": value})
        else:
            existing.pop("secretRef", None)
            existing["value"] = value
    return updated


def template_version(resource: dict[str, Any], container_name: str) -> str | None:
    properties = resource.get("properties")
    template = properties.get("template") if isinstance(properties, dict) else None
    containers = template.get("containers") if isinstance(template, dict) else None
    if not isinstance(containers, list):
        return None
    container = next(
        (
            item
            for item in containers
            if isinstance(item, dict) and item.get("name") == container_name
        ),
        None,
    )
    environment = container.get("env") if isinstance(container, dict) else None
    if not isinstance(environment, list):
        return None
    value = next(
        (
            item.get("value")
            for item in environment
            if isinstance(item, dict)
            and item.get("name") == "APP_VERSION"
            and isinstance(item.get("value"), str)
        ),
        None,
    )
    return value


def update_resource_body(
    resource: dict[str, Any], template: dict[str, Any], resource_id: str
) -> dict[str, Any]:
    body: dict[str, Any] = {"properties": {"template": template}}
    parts = [part for part in resource_id.strip("/").split("/") if part]
    if len(parts) == 8 and parts[6].casefold() == "containerapps":
        location = resource.get("location")
        if not isinstance(location, str) or not location:
            raise UpdateDeploymentError("InvalidTargetResource")
        body["location"] = location
    return body


def apply_release_update(
    repository: StateRepository,
    current_version: str,
    targets: list[UpdateTarget],
    arm_client: ArmClient,
    release_fetcher: Callable[[], dict[str, str]] | None = None,
) -> dict[str, Any]:
    started_at = isoformat(datetime.now(UTC))
    stored = repository.get(UPDATE_EXECUTION_KEY)
    if stored is None or not isinstance(stored[0].get("request_id"), str):
        raise UpdateDeploymentError("UpdateRequestNotFound")
    request_id = stored[0]["request_id"]
    execution = update_execution_if_request(
        repository,
        request_id,
        {
            "status": "running",
            "started_at": started_at,
            "error_code": None,
        },
    )
    if execution is None:
        raise UpdateDeploymentError("UpdateRequestChanged")

    try:
        target_version = execution.get("target_version")
        if not isinstance(target_version, str):
            raise UpdateDeploymentError("UpdateTargetVersionMissing")
        release = (
            release_fetcher() if release_fetcher is not None else fetch_release(target_version)
        )
        version = release["version"]
        if version != target_version:
            raise UpdateDeploymentError("ReleaseVersionMismatch")
        if version_tuple(version) <= version_tuple(current_version):
            completed = update_execution_if_request(
                repository,
                request_id,
                {
                    "status": "up_to_date",
                    "target_version": version,
                    "completed_at": isoformat(datetime.now(UTC)),
                    "error_code": None,
                },
            )
            if completed is None:
                raise UpdateDeploymentError("UpdateRequestChanged")
            return completed
        if not targets:
            raise UpdateDeploymentError("NoUpdateTargetsConfigured")

        image = f"{IMAGE_REPOSITORY}:{version}"
        snapshots: list[tuple[UpdateTarget, dict[str, Any]]] = []
        updated_targets: list[tuple[UpdateTarget, dict[str, Any]]] = []
        for target in targets:
            snapshot = arm_client.get_resource(target.resource_id)
            properties = snapshot.get("properties")
            template = properties.get("template") if isinstance(properties, dict) else None
            if not isinstance(template, dict):
                raise UpdateDeploymentError("InvalidTargetTemplate")
            snapshots.append((target, snapshot))

        try:
            for target, snapshot in snapshots:
                updated_template = update_container_template(
                    snapshot,
                    target.container_name,
                    image,
                    version,
                    release["published_at"],
                )
                body = update_resource_body(snapshot, updated_template, target.resource_id)
                updated_targets.append((target, snapshot))
                arm_client.patch_resource(
                    target.resource_id,
                    body,
                    target,
                    image,
                    version,
                )
        except (AzureError, OSError, RuntimeError, ValueError) as update_error:
            rollback_failed = False
            for target, snapshot in reversed(updated_targets):
                original_template = snapshot["properties"]["template"]
                original_image = next(
                    (
                        item.get("image")
                        for item in original_template["containers"]
                        if isinstance(item, dict) and item.get("name") == target.container_name
                    ),
                    None,
                )
                try:
                    if not isinstance(original_image, str):
                        raise UpdateDeploymentError("InvalidTargetTemplate")
                    arm_client.patch_resource(
                        target.resource_id,
                        update_resource_body(snapshot, original_template, target.resource_id),
                        target,
                        original_image,
                        template_version(snapshot, target.container_name),
                    )
                except (AzureError, OSError, RuntimeError, ValueError):
                    rollback_failed = True
                    logger.exception(
                        "Application update rollback failed for %s", target.resource_id
                    )
            raise UpdateDeploymentError(
                "UpdateAndRollbackFailed" if rollback_failed else "UpdateFailedAndRolledBack"
            ) from update_error

        completed = update_execution_if_request(
            repository,
            request_id,
            {
                "status": "succeeded",
                "target_version": version,
                "completed_at": isoformat(datetime.now(UTC)),
                "release_url": release["url"],
                "error_code": None,
            },
        )
        if completed is None:
            raise UpdateDeploymentError("UpdateRequestChanged")
        return completed
    except (AzureError, OSError, ReleaseCheckError, RuntimeError, ValueError) as error:
        code = (
            error.code
            if isinstance(error, (ReleaseCheckError, UpdateDeploymentError))
            else "UpdateFailed"
        )
        update_execution_if_request(
            repository,
            request_id,
            {
                "status": "failed",
                "completed_at": isoformat(datetime.now(UTC)),
                "error_code": code,
            },
        )
        raise


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = Settings.from_env()
    config.validate_runtime()
    updater_client_id = os.getenv("UPDATER_IDENTITY_CLIENT_ID", "")
    target_values = (
        (os.getenv("UPDATE_TARGET_APP_RESOURCE_ID", ""), "dashboard"),
        (os.getenv("UPDATE_TARGET_COLLECTOR_JOB_RESOURCE_ID", ""), "collector"),
        (os.getenv("UPDATE_TARGET_UPDATE_JOB_RESOURCE_ID", ""), "updater"),
    )
    if not updater_client_id or any(not resource_id for resource_id, _ in target_values):
        logger.error("Update job is missing its managed identity or target resource configuration")
        return 1

    repository = create_repository(config.database_path, config.table_endpoint)
    credential = ManagedIdentityCredential(client_id=updater_client_id)
    arm_client = ArmClient(credential)
    targets = [
        UpdateTarget(resource_id, container_name) for resource_id, container_name in target_values
    ]
    try:
        result = apply_release_update(repository, config.app_version, targets, arm_client)
    except (AzureError, OSError, ReleaseCheckError, RuntimeError, ValueError) as error:
        logger.error(
            "Application update failed: %s",
            error.code if isinstance(error, UpdateDeploymentError) else error.__class__.__name__,
        )
        return 1
    logger.info("Application update job finished with status %s", result["status"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
