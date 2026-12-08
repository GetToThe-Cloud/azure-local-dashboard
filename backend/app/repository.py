from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol


class StateRepository(Protocol):
    def get(self, key: str) -> tuple[dict[str, Any], str | int] | None: ...

    def create(self, key: str, value: dict[str, Any]) -> bool: ...

    def compare_and_swap(self, key: str, value: dict[str, Any], version: str | int) -> bool: ...

    def delete(self, key: str) -> None: ...

    def bootstrap_admin(self, email_key: str, user: dict[str, Any]) -> bool: ...

    def list_users(self) -> list[dict[str, Any]]: ...

    def revoke_sessions_for_user(self, user_id: str) -> int: ...

    def append_audit(self, record: dict[str, Any]) -> None: ...

    def list_audit(self, limit: int) -> list[dict[str, Any]]: ...


class SQLiteRepository:
    """Local-development store. Production uses Azure Table Storage."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    version INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    value TEXT NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def get(self, key: str) -> tuple[dict[str, Any], int] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT value, version FROM state WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["value"]), row["version"]

    def create(self, key: str, value: dict[str, Any]) -> bool:
        with self._lock, self._connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO state (key, value, version) VALUES (?, ?, 1)",
                    (key, json.dumps(value, separators=(",", ":"))),
                )
            except sqlite3.IntegrityError:
                return False
        return True

    def compare_and_swap(self, key: str, value: dict[str, Any], version: str | int) -> bool:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE state SET value = ?, version = version + 1
                WHERE key = ? AND version = ?
                """,
                (json.dumps(value, separators=(",", ":")), key, int(version)),
            )
        return cursor.rowcount == 1

    def delete(self, key: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM state WHERE key = ?", (key,))

    def bootstrap_admin(self, email_key: str, user: dict[str, Any]) -> bool:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if connection.execute("SELECT 1 FROM state WHERE key = 'bootstrap'").fetchone():
                    connection.rollback()
                    return False
                connection.execute(
                    "INSERT INTO state (key, value, version) VALUES (?, ?, 1)",
                    (
                        f"user:{email_key}",
                        json.dumps(user, separators=(",", ":")),
                    ),
                )
                connection.execute(
                    "INSERT INTO state (key, value, version) VALUES ('bootstrap', '{}', 1)"
                )
                connection.commit()
            except sqlite3.IntegrityError:
                connection.rollback()
                return False
        return True

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT value FROM state WHERE key LIKE 'user:%' ORDER BY key"
            ).fetchall()
        return [json.loads(row["value"]) for row in rows]

    def revoke_sessions_for_user(self, user_id: str) -> int:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT key, value FROM state WHERE key LIKE 'session:%'"
            ).fetchall()
            keys = [
                row["key"] for row in rows if json.loads(row["value"]).get("user_id") == user_id
            ]
            connection.executemany("DELETE FROM state WHERE key = ?", [(key,) for key in keys])
            connection.commit()
        return len(keys)

    def append_audit(self, record: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO audit (timestamp, value) VALUES (?, ?)",
                (
                    record["timestamp"],
                    json.dumps(record, separators=(",", ":")),
                ),
            )

    def list_audit(self, limit: int) -> list[dict[str, Any]]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT value FROM audit ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [json.loads(row["value"]) for row in rows]


class AzureTableRepository:
    """Managed-identity backed Azure Tables repository with ETag concurrency checks."""

    def __init__(self, endpoint: str) -> None:
        from azure.data.tables import TableServiceClient
        from azure.identity import DefaultAzureCredential

        service = TableServiceClient(endpoint=endpoint, credential=DefaultAzureCredential())
        self.state = service.create_table_if_not_exists("OpsAuth")
        self.audit = service.create_table_if_not_exists("OpsAudit")

    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            entity = self.state.get_entity(partition_key="state", row_key=key)
        except ResourceNotFoundError:
            return None
        return json.loads(entity["value"]), entity.metadata["etag"]

    def create(self, key: str, value: dict[str, Any]) -> bool:
        from azure.core.exceptions import ResourceExistsError

        try:
            self.state.create_entity(
                {
                    "PartitionKey": "state",
                    "RowKey": key,
                    "value": json.dumps(value, separators=(",", ":")),
                }
            )
        except ResourceExistsError:
            return False
        return True

    def compare_and_swap(self, key: str, value: dict[str, Any], version: str | int) -> bool:
        from azure.core.exceptions import ResourceModifiedError
        from azure.data.tables import UpdateMode
        from azure.data.tables.models import MatchConditions

        entity = {
            "PartitionKey": "state",
            "RowKey": key,
            "value": json.dumps(value, separators=(",", ":")),
        }
        try:
            self.state.update_entity(
                entity=entity,
                mode=UpdateMode.REPLACE,
                etag=version,
                match_condition=MatchConditions.IfNotModified,
            )
        except ResourceModifiedError:
            return False
        return True

    def delete(self, key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.state.delete_entity(partition_key="state", row_key=key)
        except ResourceNotFoundError:
            pass

    def bootstrap_admin(self, email_key: str, user: dict[str, Any]) -> bool:
        from azure.core.exceptions import ResourceExistsError

        try:
            self.state.submit_transaction(
                [
                    (
                        "create",
                        {
                            "PartitionKey": "state",
                            "RowKey": "bootstrap",
                            "value": "{}",
                        },
                    ),
                    (
                        "create",
                        {
                            "PartitionKey": "state",
                            "RowKey": f"user:{email_key}",
                            "value": json.dumps(user, separators=(",", ":")),
                        },
                    ),
                ]
            )
        except ResourceExistsError:
            return False
        return True

    def list_users(self) -> list[dict[str, Any]]:
        entities = self.state.query_entities(
            query_filter="PartitionKey eq 'state' and RowKey ge 'user:' and RowKey lt 'user;'"
        )
        return [json.loads(entity["value"]) for entity in entities]

    def revoke_sessions_for_user(self, user_id: str) -> int:
        entities = self.state.query_entities(
            query_filter=(
                "PartitionKey eq 'state' and RowKey ge 'session:' and RowKey lt 'session;'"
            )
        )
        keys = [
            entity["RowKey"]
            for entity in entities
            if json.loads(entity["value"]).get("user_id") == user_id
        ]
        for key in keys:
            self.state.delete_entity(partition_key="state", row_key=key)
        return len(keys)

    def append_audit(self, record: dict[str, Any]) -> None:
        timestamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
        self.audit.create_entity(
            {
                "PartitionKey": timestamp.strftime("%Y%m%d"),
                "RowKey": f"{timestamp.strftime('%H%M%S%f')}-{record['id']}",
                "value": json.dumps(record, separators=(",", ":")),
            }
        )

    def list_audit(self, limit: int) -> list[dict[str, Any]]:
        from datetime import timedelta

        records: list[dict[str, Any]] = []
        today = datetime.now(UTC).date()
        for day_offset in range(30):
            day = (today - timedelta(days=day_offset)).strftime("%Y%m%d")
            entities = self.audit.query_entities(query_filter=f"PartitionKey eq '{day}'")
            records.extend(json.loads(entity["value"]) for entity in entities)
            if len(records) >= limit:
                break
        return sorted(records, key=lambda record: record["timestamp"], reverse=True)[:limit]


def create_repository(database_path: str, table_endpoint: str | None) -> StateRepository:
    if table_endpoint:
        return AzureTableRepository(table_endpoint)
    return SQLiteRepository(database_path)


def retry_update(
    repository: StateRepository,
    key: str,
    transform: Any,
    attempts: int = 5,
) -> dict[str, Any] | None:
    for _ in range(attempts):
        stored = repository.get(key)
        if stored is None:
            return None
        value, version = stored
        updated = transform(value)
        if repository.compare_and_swap(key, updated, version):
            return updated
    raise RuntimeError(f"Concurrent update retry limit exceeded for {key}")
