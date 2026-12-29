from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any
from urllib.request import Request
from uuid import uuid4

import pytest

from app.entra import ENTRA_ROLES
from app.entra_installer import GRAPH, provision


@pytest.mark.parametrize("correct_tenant", [True, False])
def test_installer_provisions_roles_and_activates_only_in_target_tenant(
    monkeypatch: pytest.MonkeyPatch, correct_tenant: bool,
) -> None:
    tenant, client, principal, installer = (str(uuid4()) for _ in range(4))
    origin = "https://dashboard.example.test"
    groups: dict[str, str] = {}
    writes: list[tuple[str, dict[str, Any]]] = []
    callbacks: list[tuple[str, dict[str, Any]]] = []

    def run(args: list[str], **_: Any) -> CompletedProcess[str]:
        if args[1:3] == ["account", "show"]:
            return CompletedProcess(args, 0, tenant, "")
        url = args[args.index("--url") + 1]
        assert url.startswith(GRAPH)
        path = url.removeprefix(f"{GRAPH}/")
        body = json.loads(
            Path(args[args.index("--body") + 1].removeprefix("@")).read_text(encoding="utf-8")
        ) if "--body" in args else None
        if body is not None:
            writes.append((path, body))
            result = {}
        elif path == "organization?$select=id":
            result = {"value": [{"id": tenant if correct_tenant else str(uuid4())}]}
        elif path == "me?$select=id":
            result = {"id": installer}
        elif path.endswith("?$select=appId"):
            result = {"appId": client}
        elif path.startswith("servicePrincipals("):
            result = {"id": principal}
        elif path.startswith("groups(uniqueName="):
            result = {"id": groups.setdefault(path, str(uuid4()))}
        else:
            result = {"value": []}
        return CompletedProcess(args, 0, json.dumps(result), "")

    def open_callback(request: Request, **_: Any) -> Any:
        assert request.get_header("Authorization") == "Bearer test-ticket"
        callbacks.append((request.full_url, json.loads(request.data or b"{}")))
        return nullcontext()

    monkeypatch.setattr("app.entra_installer.shutil.which", lambda _: "/usr/bin/az")
    monkeypatch.setattr("app.entra_installer.subprocess.run", run)
    monkeypatch.setattr("app.entra_installer.build_opener", lambda _: type(
        "Opener", (), {"open": staticmethod(open_callback)},
    ))
    config = {
        "tenant_id": tenant, "resource_key": uuid4().hex, "origin": origin,
        "roles": ENTRA_ROLES, "ticket": "test-ticket",
    }

    if not correct_tenant:
        with pytest.raises(RuntimeError, match="not authenticated in the dashboard's Entra tenant"):
            provision(config)
        assert writes == []
        assert callbacks == [(f"{origin}/api/entra/setup/verify", {})]
        return

    provision(config)
    app = writes[0][1]
    assert app["spa"]["redirectUris"] == [f"{origin}/entra/callback"]
    assert {role["value"] for role in app["appRoles"]} == set(ENTRA_ROLES)
    assert writes[1][1]["appRoleAssignmentRequired"] is True
    assignments = [body for path, body in writes if path.endswith("/appRoleAssignedTo")]
    assert len(assignments) == len(groups) == 4
    assert {item["principalId"] for item in assignments} == set(groups.values())
    assert callbacks[-1][0] == f"{origin}/api/entra/setup/complete"
    assert callbacks[-1][1]["client_id"] == client
    admin_group = callbacks[-1][1]["group_ids"]["PlatformAdmin"]
    assert writes[-1] == (
        f"groups/{admin_group}/members/$ref",
        {"@odata.id": f"{GRAPH}/directoryObjects/{installer}"},
    )
