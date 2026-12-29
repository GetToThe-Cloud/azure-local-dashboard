"""Standalone installer downloaded from the Entra setup page."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import NAMESPACE_URL, UUID, uuid5

GRAPH = "https://graph.microsoft.com/v1.0"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provision(config: dict[str, Any]) -> None:
    az = shutil.which("az")
    if not az:
        raise RuntimeError("Azure CLI is required. Use Azure Cloud Shell or install az locally.")
    tenant = str(UUID(config["tenant_id"]))
    origin = config["origin"]

    def submit_to_dashboard(action: str, data: dict[str, Any]) -> None:
        request = Request(
            f"{origin}/api/entra/setup/{action}", method="POST",
            data=json.dumps(data).encode(),
            headers={
                "Authorization": f"Bearer {config['ticket']}", "Content-Type": "application/json",
            },
        )
        try:
            with build_opener(NoRedirect()).open(request, timeout=30):
                return
        except HTTPError as error:
            raise RuntimeError(
                f"Dashboard setup {action} failed (HTTP {error.code}). "
                "Check the dashboard before downloading a new installer."
            ) from error
        except URLError as error:
            raise RuntimeError(f"Unable to reach the dashboard during setup {action}.") from error

    def run(*args: str) -> str:
        result = subprocess.run([az, *args], check=False, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"Azure CLI failed ({result.returncode})")
        return result.stdout.strip()

    def graph(
        path: str, method: str = "get", body: dict[str, Any] | None = None,
        *, upsert: bool = False,
    ) -> dict[str, Any]:
        url = f"{GRAPH}/{path}"
        args = ["rest", "--url", url, "--method", method, "--output", "json"]
        if upsert:
            args.extend(["--headers", "Prefer=create-if-missing"])
        if body is None:
            output = run(*args)
        else:
            with TemporaryDirectory() as directory:
                body_file = Path(directory) / "graph.json"
                body_file.write_text(json.dumps(body), encoding="utf-8")
                output = run(*args, "--body", f"@{body_file}")
        return json.loads(output) if output else {}

    submit_to_dashboard("verify", {})
    account = subprocess.run(
        [az, "account", "show", "--query", "tenantId", "--output", "tsv"],
        check=False, capture_output=True, text=True,
    )
    if account.returncode or account.stdout.strip().lower() != tenant:
        subprocess.run(
            [az, "login", "--tenant", tenant, "--allow-no-subscriptions", "--output", "none"],
            check=True,
        )
    organizations = graph("organization?$select=id")["value"]
    if [org["id"] for org in organizations] != [tenant]:
        raise RuntimeError("The Azure CLI is not authenticated in the dashboard's Entra tenant.")
    installer_id = str(UUID(graph("me?$select=id")["id"]))

    key = UUID(config["resource_key"]).hex
    name = f"Azure Local Dashboard ({key})"
    roles = [
        {
            "id": str(uuid5(NAMESPACE_URL, f"localops/{key}/{value}")),
            "value": value,
            "displayName": label,
            "description": f"Azure Local Dashboard: {label}",
            "allowedMemberTypes": ["User"],
            "isEnabled": True,
        }
        for value, label in config["roles"].items()
    ]
    app_path = f"applications(uniqueName='localops-{key}')"
    graph(
        app_path, "patch",
        {
            "displayName": name,
            "signInAudience": "AzureADMyOrg",
            "spa": {"redirectUris": [f"{origin}/entra/callback"]},
            "appRoles": roles,
        },
        upsert=True,
    )
    client_id = str(UUID(graph(f"{app_path}?$select=appId")["appId"]))
    sp_path = f"servicePrincipals(appId='{client_id}')"
    graph(sp_path, "patch", {"displayName": name, "appRoleAssignmentRequired": True}, upsert=True)
    sp_id = str(UUID(graph(f"{sp_path}?$select=id")["id"]))

    groups = {}
    for role in roles:
        value = role["value"]
        alias = f"localops-{key}-{value.lower()}"
        group_path = f"groups(uniqueName='{alias}')"
        graph(
            group_path, "patch",
            {
                "displayName": f"{name} - {role['displayName']}",
                "mailNickname": alias,
                "mailEnabled": False,
                "securityEnabled": True,
                "groupTypes": [],
            },
            upsert=True,
        )
        group_id = str(UUID(graph(f"{group_path}?$select=id")["id"]))
        groups[value] = group_id
        assignments = graph(
            f"groups/{group_id}/appRoleAssignments?"
            f"$filter={quote(f'resourceId eq {sp_id}', safe='')}"
        )["value"]
        if not any(
            item["appRoleId"] == role["id"] and item["resourceId"] == sp_id for item in assignments
        ):
            graph(f"servicePrincipals/{sp_id}/appRoleAssignedTo", "post", {
                "principalId": group_id, "resourceId": sp_id, "appRoleId": role["id"],
            })

    admin_group = groups["PlatformAdmin"]
    members = graph(f"groups/{admin_group}/members?$select=id&$top=999")["value"]
    if not any(member["id"] == installer_id for member in members):
        graph(f"groups/{admin_group}/members/$ref", "post", {
            "@odata.id": f"{GRAPH}/directoryObjects/{installer_id}",
        })

    submit_to_dashboard("complete", {"client_id": client_id, "group_ids": groups})
    print("Entra configuration activated. Return to the dashboard.")


def run_installer(config: dict[str, Any]) -> None:
    try:
        provision(config)
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Entra setup could not finish: {error}") from None
