from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from azure.identity import DefaultAzureCredential


class ContainerAppsJobStartError(RuntimeError):
    pass


class ContainerAppsJobStarter:
    def __init__(self, job_resource_id: str) -> None:
        parts = [part for part in job_resource_id.strip("/").split("/") if part]
        if (
            len(parts) != 8
            or parts[0].casefold() != "subscriptions"
            or parts[2].casefold() != "resourcegroups"
            or parts[4].casefold() != "providers"
            or parts[5].casefold() != "microsoft.app"
            or parts[6].casefold() != "jobs"
        ):
            raise ValueError("Update job resource ID must identify a Microsoft.App/jobs resource")
        self._resource_id = "/" + "/".join(parts)
        self._credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)

    def start(self) -> dict[str, Any]:
        token = self._credential.get_token("https://management.azure.com/.default")
        request = Request(
            f"https://management.azure.com{self._resource_id}/start?api-version=2024-03-01",
            data=b"{}",
            headers={
                "Authorization": f"Bearer {token.token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = response.read(1_048_577)
                if len(payload) > 1_048_576:
                    raise ContainerAppsJobStartError(
                        "Container Apps returned an oversized response"
                    )
                try:
                    result = json.loads(payload) if payload else {}
                except (JSONDecodeError, UnicodeDecodeError) as error:
                    raise ContainerAppsJobStartError(
                        "Container Apps returned an invalid response"
                    ) from error
                if not isinstance(result, dict):
                    raise ContainerAppsJobStartError("Container Apps returned an invalid response")
                return {
                    "execution_id": result.get("id") or response.headers.get("Location"),
                    "execution_name": result.get("name"),
                }
        except HTTPError as error:
            raise ContainerAppsJobStartError(
                f"Container Apps rejected the job start request (HTTP {error.code})"
            ) from error
        except (TimeoutError, URLError, OSError) as error:
            raise ContainerAppsJobStartError("Container Apps job start request failed") from error
