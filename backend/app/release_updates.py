from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from json import JSONDecodeError
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from app.repository import StateRepository
from app.security import isoformat, parse_datetime

logger = logging.getLogger(__name__)

RELEASE_REPOSITORY = "GetToThe-Cloud/azure-local-dashboard"
RELEASE_STATUS_KEY = "application:release-status"
UPDATE_EXECUTION_KEY = "application:update-execution"
RELEASE_CHECK_INTERVAL = timedelta(hours=1)
UPDATE_START_TIMEOUT = timedelta(hours=1)
GITHUB_RELEASES_API = f"https://api.github.com/repos/{RELEASE_REPOSITORY}/releases/latest"
RELEASE_IMAGE_REPOSITORY = "ghcr.io/buzzict/azure-local-dashboard"
RELEASE_IMAGE_ASSET = "image.json"
_STABLE_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_PINNED_RELEASE_IMAGE = re.compile(
    "^" + re.escape(RELEASE_IMAGE_REPOSITORY) + r"@sha256:[0-9a-f]{64}$"
)


class ReleaseCheckError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def version_tuple(version: str) -> tuple[int, int, int]:
    match = _STABLE_VERSION.fullmatch(version)
    if match is None:
        raise ReleaseCheckError("InvalidReleaseVersion")
    return tuple(int(component) for component in match.groups())


def fetch_latest_release() -> dict[str, str]:
    return _fetch_release(GITHUB_RELEASES_API)


def fetch_release_image(version: str) -> str:
    """Return the digest-pinned image published as an asset of the given GitHub release."""
    version_tuple(version)
    url = (
        f"https://github.com/{RELEASE_REPOSITORY}/releases/download/"
        f"{version}/{RELEASE_IMAGE_ASSET}"
    )
    request = Request(url, headers={"User-Agent": "azure-local-operations-monitor"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = response.read(65_537)
    except HTTPError as error:
        logger.warning("GitHub release image manifest returned HTTP %d", error.code)
        raise ReleaseCheckError("ReleaseImageManifestUnavailable") from error
    except (TimeoutError, URLError, OSError) as error:
        raise ReleaseCheckError("ReleaseImageManifestUnavailable") from error
    if len(payload) > 65_536:
        raise ReleaseCheckError("InvalidReleaseImageManifest")
    try:
        manifest = json.loads(payload)
    except (JSONDecodeError, UnicodeDecodeError) as error:
        raise ReleaseCheckError("InvalidReleaseImageManifest") from error
    return validate_release_image_manifest(manifest, version)


def validate_release_image_manifest(manifest: Any, version: str) -> str:
    if not isinstance(manifest, dict) or manifest.get("version") != version:
        raise ReleaseCheckError("InvalidReleaseImageManifest")
    image = manifest.get("image")
    if not isinstance(image, str) or _PINNED_RELEASE_IMAGE.fullmatch(image) is None:
        raise ReleaseCheckError("InvalidReleaseImageManifest")
    return image


def _fetch_release(url: str) -> dict[str, str]:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "azure-local-operations-monitor",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = response.read(1_048_577)
    except HTTPError as error:
        logger.warning("GitHub release check returned HTTP %d", error.code)
        raise ReleaseCheckError("GitHubHttpError") from error
    except (TimeoutError, URLError, OSError) as error:
        logger.warning("GitHub release check could not reach GitHub")
        raise ReleaseCheckError("GitHubUnavailable") from error

    if len(payload) > 1_048_576:
        raise ReleaseCheckError("GitHubResponseTooLarge")
    try:
        release = json.loads(payload)
    except (JSONDecodeError, UnicodeDecodeError) as error:
        raise ReleaseCheckError("InvalidGitHubResponse") from error
    if not isinstance(release, dict):
        raise ReleaseCheckError("InvalidGitHubResponse")

    version = release.get("tag_name")
    release_url = release.get("html_url")
    published_at = release.get("published_at")
    if not all(isinstance(value, str) and value for value in (version, release_url, published_at)):
        raise ReleaseCheckError("InvalidGitHubResponse")
    version_tuple(version)

    parsed_url = urlparse(release_url)
    if parsed_url.scheme != "https" or parsed_url.netloc.casefold() != "github.com":
        raise ReleaseCheckError("InvalidGitHubResponse")
    if not parsed_url.path.startswith(f"/{RELEASE_REPOSITORY}/releases/"):
        raise ReleaseCheckError("InvalidGitHubResponse")
    if release.get("draft") is not False or release.get("prerelease") is not False:
        raise ReleaseCheckError("InvalidGitHubResponse")
    try:
        parse_datetime(published_at)
    except (TypeError, ValueError) as error:
        raise ReleaseCheckError("InvalidGitHubResponse") from error

    return {
        "version": version,
        "url": release_url,
        "published_at": published_at,
    }


def application_update_status(
    repository: StateRepository,
    current_version: str,
) -> dict[str, Any]:
    stored = repository.get(RELEASE_STATUS_KEY)
    if stored is None:
        return {
            "current_version": current_version,
            "latest_version": None,
            "release_url": None,
            "release_published_at": None,
            "checked_at": None,
            "last_successful_check_at": None,
            "check_status": "not_checked",
            "update_available": False,
        }

    status = dict(stored[0])
    latest_version = status.get("latest_version")
    update_available = False
    if isinstance(latest_version, str):
        try:
            update_available = version_tuple(latest_version) > version_tuple(current_version)
        except ReleaseCheckError:
            status["check_status"] = "check_failed"
            status["error_code"] = "InvalidReleaseVersion"

    if status.get("check_status") != "check_failed":
        status["check_status"] = "available" if update_available else "up_to_date"
    else:
        update_available = False
    status["current_version"] = current_version
    status["update_available"] = update_available
    return status


def refresh_release_status(
    repository: StateRepository,
    current_version: str,
    now: datetime | None = None,
    fetcher: Callable[[], dict[str, str]] = fetch_latest_release,
    *,
    force: bool = False,
) -> dict[str, Any]:
    checked_at = (now or datetime.now(UTC)).astimezone(UTC)
    stored = repository.get(RELEASE_STATUS_KEY)
    previous = stored[0] if stored is not None else {}
    previous_checked_at = previous.get("checked_at")
    if not force and isinstance(previous_checked_at, str):
        try:
            if checked_at - parse_datetime(previous_checked_at) < RELEASE_CHECK_INTERVAL:
                return application_update_status(repository, current_version)
        except ValueError:
            pass

    try:
        release = fetcher()
        latest_version = release["version"]
        if version_tuple(latest_version) <= version_tuple(current_version):
            check_status = "up_to_date"
        else:
            check_status = "available"
        status = {
            "current_version": current_version,
            "latest_version": latest_version,
            "release_url": release["url"],
            "release_published_at": release["published_at"],
            "checked_at": isoformat(checked_at),
            "last_successful_check_at": isoformat(checked_at),
            "check_status": check_status,
            "update_available": check_status == "available",
        }
    except (KeyError, ReleaseCheckError, TypeError) as error:
        error_code = error.code if isinstance(error, ReleaseCheckError) else "InvalidGitHubResponse"
        logger.warning("GitHub release check failed: %s", error_code)
        status = {
            "current_version": current_version,
            "latest_version": previous.get("latest_version"),
            "release_url": previous.get("release_url"),
            "release_published_at": previous.get("release_published_at"),
            "checked_at": isoformat(checked_at),
            "last_successful_check_at": previous.get("last_successful_check_at"),
            "check_status": "check_failed",
            "update_available": False,
            "error_code": error_code,
        }

    write_state(repository, RELEASE_STATUS_KEY, status)
    return status


def write_state(repository: StateRepository, key: str, value: dict[str, Any]) -> None:
    for _attempt in range(5):
        stored = repository.get(key)
        if stored is None:
            if repository.create(key, value):
                return
        elif repository.compare_and_swap(key, value, stored[1]):
            return
    raise RuntimeError(f"Unable to update state for {key} after concurrent changes")


def claim_update_execution(
    repository: StateRepository,
    request_id: str,
    requested_by: str,
    target_version: str,
    now: datetime,
) -> bool:
    value = {
        "request_id": request_id,
        "status": "starting",
        "target_version": target_version,
        "requested_at": isoformat(now),
        "requested_by": requested_by,
    }
    for _attempt in range(5):
        stored = repository.get(UPDATE_EXECUTION_KEY)
        if stored is not None:
            previous, version = stored
            if previous.get("status") in {"starting", "queued", "running"}:
                requested_at = previous.get("requested_at")
                if isinstance(requested_at, str):
                    try:
                        if now - parse_datetime(requested_at) < UPDATE_START_TIMEOUT:
                            return False
                    except ValueError:
                        pass
            if repository.compare_and_swap(UPDATE_EXECUTION_KEY, value, version):
                return True
        elif repository.create(UPDATE_EXECUTION_KEY, value):
            return True
    raise RuntimeError("Unable to claim the application update after concurrent changes")


def update_execution_if_request(
    repository: StateRepository,
    request_id: str,
    updates: dict[str, Any],
    only_if_status: str | None = None,
) -> dict[str, Any] | None:
    for _attempt in range(5):
        stored = repository.get(UPDATE_EXECUTION_KEY)
        if stored is None:
            return None
        current, version = stored
        if current.get("request_id") != request_id:
            return None
        if only_if_status is not None and current.get("status") != only_if_status:
            return current
        updated = {**current, **updates}
        if (
            current.get("status") == "starting"
            and "status" not in updates
            and ("execution_id" in updates or "execution_name" in updates)
        ):
            updated["status"] = "queued"
        if repository.compare_and_swap(UPDATE_EXECUTION_KEY, updated, version):
            return updated
    raise RuntimeError("Unable to update the application update status after concurrent changes")
