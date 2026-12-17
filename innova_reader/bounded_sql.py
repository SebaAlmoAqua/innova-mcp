"""Transport containment for bounded read-only SQL cursor execution.

This module owns no authorization, query policy, or workload selection. It
executes one caller-provided parameterized statement, reads at most
``max_rows + 1`` rows using ``fetchmany`` only, verifies raw cursor column
metadata when requested, serializes cells safely for JSON, and enforces a
UTF-8 byte ceiling. Errors are redacted and never echo SQL, parameters,
server names, or raw driver messages.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Sequence

MAX_ROWS_LIMIT = 500
_ERROR_CODES = frozenset(
    {"invalid_bounds", "schema_mismatch", "execution_failed", "unsupported_cursor"}
)


class BoundedSqlError(RuntimeError):
    """Typed transport failure with a redacted, bounded message."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code if code in _ERROR_CODES else "execution_failed"
        super().__init__(detail)


@dataclass(frozen=True)
class BoundedQueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    returned_count: int
    truncated: bool
    truncation_reason: str | None
    byte_size: int


def serialize_safe_cell(value: Any) -> Any:
    """Convert one SQL cell into a JSON-safe value without driver leakage.

    Unknown objects, binary values, and non-finite numbers are redacted to
    ``None`` rather than invoking arbitrary string conversion.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return str(value) if value.is_finite() else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return None


def _validate_bounds(max_rows: object, max_bytes: object) -> tuple[int, int]:
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise BoundedSqlError(
            "invalid_bounds",
            f"max_rows must be an integer between 1 and {MAX_ROWS_LIMIT}",
        )
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 2:
        raise BoundedSqlError(
            "invalid_bounds", "max_bytes must be an integer of at least 2"
        )
    return max_rows, max_bytes


def _validate_description(
    description: Any, expected_columns: Sequence[str] | None
) -> tuple[str, ...]:
    if not description:
        raise BoundedSqlError(
            "schema_mismatch", "query returned no column metadata"
        )

    raw_names: list[str] = []
    normalised: list[str] = []
    seen: set[str] = set()
    for entry in description:
        raw = entry[0] if entry else None
        if not isinstance(raw, str) or not raw.strip():
            raise BoundedSqlError(
                "schema_mismatch", "query returned an invalid column name"
            )
        key = raw.strip().lower()
        if key in seen:
            raise BoundedSqlError(
                "schema_mismatch", "query returned duplicate column names"
            )
        seen.add(key)
        raw_names.append(raw)
        normalised.append(key)

    if expected_columns is not None:
        expected: list[str] = []
        expected_seen: set[str] = set()
        for value in expected_columns:
            if not isinstance(value, str) or not value.strip():
                raise BoundedSqlError(
                    "schema_mismatch", "expected column metadata is invalid"
                )
            key = value.strip().lower()
            if key in expected_seen:
                raise BoundedSqlError(
                    "schema_mismatch", "expected column metadata is invalid"
                )
            expected_seen.add(key)
            expected.append(key)
        if tuple(expected) != tuple(normalised):
            raise BoundedSqlError(
                "schema_mismatch", "query columns do not match expected schema"
            )
    return tuple(raw_names)


def _encoded_row_bytes(values: tuple[Any, ...]) -> int:
    encoded = json.dumps(
        list(values),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return len(encoded)


def encoded_rows_byte_size(rows: Sequence[Sequence[Any]]) -> int:
    """Return the compact UTF-8 JSON byte size of a bounded row array."""
    total = 2
    for index, row in enumerate(rows):
        if index:
            total += 1
        total += _encoded_row_bytes(tuple(row))
    return total


def execute_bounded_cursor(
    cursor: Any,
    statement: str,
    params: Sequence[Any] = (),
    *,
    max_rows: int,
    max_bytes: int,
    expected_columns: Sequence[str] | None = None,
) -> BoundedQueryResult:
    """Execute one statement through an existing cursor with strict bounds.

    The cursor must provide ``execute`` and ``fetchmany``. ``fetchall`` is
    never used, even as a fallback. Raw ``cursor.description`` is validated
    before fetching any row, including when the result is empty.
    """
    bounded_rows, bounded_bytes = _validate_bounds(max_rows, max_bytes)

    execute = getattr(cursor, "execute", None)
    fetchmany = getattr(cursor, "fetchmany", None)
    if not callable(execute) or not callable(fetchmany):
        raise BoundedSqlError(
            "unsupported_cursor",
            "cursor must provide callable execute and fetchmany methods",
        )

    try:
        execute(statement, list(params))
    except Exception as exc:  # noqa: BLE001 - redact all driver failures
        raise BoundedSqlError(
            "execution_failed",
            f"query execution failed ({type(exc).__name__})",
        ) from None

    try:
        columns = _validate_description(
            getattr(cursor, "description", None), expected_columns
        )
    except BoundedSqlError:
        raise
    except Exception as exc:  # noqa: BLE001 - redact driver metadata failures
        raise BoundedSqlError(
            "execution_failed",
            f"query metadata inspection failed ({type(exc).__name__})",
        ) from None

    try:
        fetched = fetchmany(bounded_rows + 1)
        fetched_rows = list(fetched) if fetched is not None else []
    except Exception as exc:  # noqa: BLE001 - redact all driver failures
        raise BoundedSqlError(
            "execution_failed",
            f"query fetch failed ({type(exc).__name__})",
        ) from None

    serialized_rows: list[tuple[Any, ...]] = []
    byte_size = 2
    truncated = False
    truncation_reason: str | None = None

    try:
        for row in fetched_rows:
            if len(serialized_rows) == bounded_rows:
                truncated = True
                truncation_reason = "row_limit"
                break
            values = tuple(row)
            if len(values) != len(columns):
                raise BoundedSqlError(
                    "schema_mismatch",
                    "query row width does not match column metadata",
                )
            serialized = tuple(serialize_safe_cell(value) for value in values)
            row_bytes = _encoded_row_bytes(serialized)
            increment = row_bytes + (1 if serialized_rows else 0)
            if byte_size + increment > bounded_bytes:
                truncated = True
                truncation_reason = "byte_limit"
                break
            serialized_rows.append(serialized)
            byte_size += increment
    except BoundedSqlError:
        raise
    except Exception as exc:  # noqa: BLE001 - redact serialization failures
        raise BoundedSqlError(
            "execution_failed",
            f"query row serialization failed ({type(exc).__name__})",
        ) from None

    return BoundedQueryResult(
        columns=columns,
        rows=tuple(serialized_rows),
        returned_count=len(serialized_rows),
        truncated=truncated,
        truncation_reason=truncation_reason,
        byte_size=byte_size,
    )
