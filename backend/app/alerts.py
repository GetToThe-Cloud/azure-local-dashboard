from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from azure.identity import DefaultAzureCredential
from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest

from app.security import isoformat, parse_datetime

AlertCondition = Literal["Fired", "Resolved", "all"]
AlertSeverity = Literal["Sev0", "Sev1", "Sev2", "Sev3", "Sev4", "all"]
ALERT_LIMIT = 250


def query_cluster_alerts(
    subscriptions: tuple[str, ...],
    clusters: dict[str, str],
    start: datetime,
    end: datetime,
    condition: AlertCondition,
    severity: AlertSeverity,
) -> tuple[list[dict[str, Any]], bool]:
    cluster_names = {resource_id.casefold(): name for resource_id, name in clusters.items()}
    targets = list(cluster_names)
    alerts = []
    with (
        DefaultAzureCredential(exclude_interactive_browser_credential=True) as credential,
        ResourceGraphClient(credential) as graph,
    ):
        for offset in range(0, len(targets), 100):
            batch = targets[offset : offset + 100]
            literals = ", ".join(json.dumps(target) for target in batch)
            query = f"""
                AlertsManagementResources
                | where type =~ 'microsoft.alertsmanagement/alerts'
                | extend e = properties.essentials
                | extend alert_targets = array_concat(
                    pack_array(tostring(e.targetResource)),
                    coalesce(todynamic(e.alertTargetIDs), dynamic([]))
                )
                | mv-expand target = alert_targets to typeof(string)
                | extend vm_parent = extract(
                    @"(?i)^(.+)/providers/microsoft\\.azurestackhci/virtualmachineinstances/[^/]+$",
                    1, target
                )
                | extend matched_target = iff(isnotempty(vm_parent), vm_parent, target)
                | project id, name, target, matched_target,
                    severity = tostring(e.severity), condition = tostring(e.monitorCondition),
                    fired_at = todatetime(e.startDateTime)
                | where matched_target in~ ({literals})
                | where fired_at between (
                    datetime({isoformat(start)}) .. datetime({isoformat(end)})
                )
            """
            if condition != "all":
                query += f"| where condition =~ {json.dumps(condition)}\n"
            if severity != "all":
                query += f"| where severity =~ {json.dumps(severity)}\n"
            query += (
                "| distinct id, name, target, matched_target, severity, condition, fired_at "
                f"| order by fired_at desc, id asc | take {ALERT_LIMIT + 1}"
            )
            response = graph.resources(QueryRequest(subscriptions=list(subscriptions), query=query))
            for row in response.data:
                target = row["matched_target"].casefold()
                if target in batch:
                    alerts.append({
                        "id": row["id"],
                        "name": row["name"],
                        "cluster_name": cluster_names[target],
                        "target_resource_id": row["target"],
                        "severity": row["severity"],
                        "condition": row["condition"],
                        "fired_at": row["fired_at"],
                    })
    alerts.sort(key=lambda alert: parse_datetime(alert["fired_at"]), reverse=True)
    return alerts[:ALERT_LIMIT], len(alerts) > ALERT_LIMIT
