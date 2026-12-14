from __future__ import annotations


def kql_string(value: str) -> str:
    """Return a Kusto verbatim string literal; backslashes are not escape characters."""
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise ValueError("KQL string literals must not contain control characters")
    return "@'" + value.replace("'", "''") + "'"


def kql_string_list(values: list[str] | tuple[str, ...]) -> str:
    return ", ".join(kql_string(value) for value in values)
