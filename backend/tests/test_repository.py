from __future__ import annotations

from app.repository import SQLiteRepository, retry_update


def test_bootstrap_and_entity_updates_are_atomic(tmp_path) -> None:
    repository = SQLiteRepository(str(tmp_path / "state.db"))
    user = {"id": "admin", "role": "Platform Admin"}

    assert repository.bootstrap_admin("admin", user)
    assert not repository.bootstrap_admin("another-admin", {"id": "other"})
    assert repository.get("user:admin")[0] == user

    value, version = repository.get("user:admin")
    assert repository.compare_and_swap("user:admin", {**value, "enabled": False}, version)
    assert not repository.compare_and_swap("user:admin", user, version)


def test_login_rate_limit_is_windowed_and_atomic(tmp_path) -> None:
    from app.main import consume_login_limit

    repository = SQLiteRepository(str(tmp_path / "rate.db"))
    assert all(consume_login_limit(repository, "hashed-ip") for _ in range(10))
    assert not consume_login_limit(repository, "hashed-ip")


def test_azure_table_compare_and_swap_uses_sdk_match_conditions() -> None:
    from unittest.mock import Mock

    from azure.core import MatchConditions
    from azure.data.tables import UpdateMode

    from app.repository import AzureTableRepository

    repository = AzureTableRepository.__new__(AzureTableRepository)
    repository.state = Mock()

    assert repository.compare_and_swap("user:admin", {"id": "admin"}, "etag")
    repository.state.update_entity.assert_called_once()
    call = repository.state.update_entity.call_args.kwargs
    assert call["etag"] == "etag"
    assert call["match_condition"] == MatchConditions.IfNotModified
    assert call["mode"] == UpdateMode.REPLACE


def test_retry_update_reads_latest_entity_version(tmp_path) -> None:
    repository = SQLiteRepository(str(tmp_path / "retry.db"))
    repository.create("counter", {"value": 0})

    updated = retry_update(
        repository,
        "counter",
        lambda value: {**value, "value": value["value"] + 1},
    )
    assert updated == {"value": 1}
