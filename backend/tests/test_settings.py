from __future__ import annotations

import pytest

from app.settings import Settings, parse_log_analytics_workspaces


def test_log_analytics_workspace_configuration_is_parsed_and_normalized() -> None:
    workspaces = parse_log_analytics_workspaces(
        '[{"workspace_id":"00000000-0000-0000-0000-000000000001",'
        '"resource_id":"/subscriptions/00000000-0000-0000-0000-000000000002/'
        'resourceGroups/monitoring/providers/Microsoft.OperationalInsights/'
        'workspaces/ops-logs"}]'
    )
    assert workspaces[0].workspace_id == "00000000-0000-0000-0000-000000000001"
    assert workspaces[0].subscription_id == "00000000-0000-0000-0000-000000000002"
    assert workspaces[0].resource_group == "monitoring"
    assert workspaces[0].name == "ops-logs"


@pytest.mark.parametrize(
    "raw",
    [
        "not-json",
        "{}",
        '[{"workspace_id":"not-a-guid","resource_id":"/wrong/resource"}]',
        (
            '[{"workspace_id":"00000000-0000-0000-0000-000000000001",'
            '"resource_id":"/subscriptions/not-a-guid/resourceGroups/rg/providers/'
            'Microsoft.OperationalInsights/workspaces/logs"}]'
        ),
    ],
)
def test_invalid_log_analytics_workspace_configuration_is_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_log_analytics_workspaces(raw)


def test_duplicate_log_analytics_workspace_resource_ids_are_rejected() -> None:
    workspace = (
        '{"workspace_id":"00000000-0000-0000-0000-000000000001",'
        '"resource_id":"/subscriptions/00000000-0000-0000-0000-000000000002/'
        'resourceGroups/monitoring/providers/Microsoft.OperationalInsights/'
        'workspaces/ops-logs"}'
    )
    with pytest.raises(ValueError, match="duplicate"):
        parse_log_analytics_workspaces(f"[{workspace},{workspace}]")


def test_duplicate_log_analytics_workspace_ids_are_rejected() -> None:
    resource_template = (
        '"/subscriptions/00000000-0000-0000-0000-000000000002/'
        'resourceGroups/monitoring/providers/Microsoft.OperationalInsights/'
        'workspaces/{}"'
    )
    raw = (
        '[{"workspace_id":"00000000-0000-0000-0000-000000000001","resource_id":'
        + resource_template.format("ops-logs-a")
        + '},{"workspace_id":"00000000-0000-0000-0000-000000000001","resource_id":'
        + resource_template.format("ops-logs-b")
        + "}]"
    )
    with pytest.raises(ValueError, match="duplicate"):
        parse_log_analytics_workspaces(raw)


def test_update_collection_interval_is_configurable_and_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UPDATE_COLLECTION_INTERVAL_HOURS", "12")
    assert Settings.from_env().update_collection_interval_hours == 12

    monkeypatch.setenv("UPDATE_COLLECTION_INTERVAL_HOURS", "0")
    with pytest.raises(ValueError, match="between 1 and 168"):
        Settings.from_env()
