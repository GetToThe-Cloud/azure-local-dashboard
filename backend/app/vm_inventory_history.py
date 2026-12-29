from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.security import isoformat, parse_datetime

VM_HISTORY_RETENTION = timedelta(days=30)
TRACKED_FIELDS = ("cpu_count", "memory_mb", "data_disk_count")


def record_vm_inventory(
    previous: dict[str, Any] | None,
    machines: list[dict[str, Any]],
    checked_at: datetime,
) -> dict[str, Any]:
    timestamp = isoformat(checked_at)
    observed = {
        vm["id"].casefold(): {
            "name": vm["name"],
            **{field: vm.get(field) for field in TRACKED_FIELDS},
        }
        for vm in machines
    }
    if previous is None:
        return {"started_at": timestamp, "machines": observed, "missing_once": {}, "changes": []}

    known = dict(previous["machines"])
    missing = dict(previous["missing_once"])
    cutoff = checked_at - VM_HISTORY_RETENTION
    changes = [
        change for change in previous["changes"] if parse_datetime(change["observed_at"]) >= cutoff
    ]

    def add_change(vm_id: str, name: str, kind: str, **fields: Any) -> None:
        changes.append(
            {
                "vm_id": vm_id,
                "name": name,
                "kind": kind,
                "observed_at": timestamp,
                **fields,
            }
        )

    for vm_id, machine in observed.items():
        missing.pop(vm_id, None)
        old = known.get(vm_id)
        if old is None:
            add_change(vm_id, machine["name"], "newly_seen")
        else:
            differences = {
                field: {"before": old[field], "after": machine[field]}
                for field in TRACKED_FIELDS
                if old[field] is not None
                and machine[field] is not None
                and old[field] != machine[field]
            }
            if differences:
                add_change(vm_id, machine["name"], "configuration_changed", fields=differences)
            for field in TRACKED_FIELDS:
                if machine[field] is None:
                    machine[field] = old[field]
        known[vm_id] = machine

    for vm_id in known.keys() - observed.keys():
        first_missing = missing.setdefault(vm_id, timestamp)
        if parse_datetime(first_missing) < checked_at:
            add_change(vm_id, known.pop(vm_id)["name"], "not_seen")
            missing.pop(vm_id)

    return {**previous, "machines": known, "missing_once": missing, "changes": changes}
