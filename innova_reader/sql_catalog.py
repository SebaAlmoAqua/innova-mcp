"""Pure validation and views for read-only SQL Server schema metadata.

This module performs no I/O. It validates caller filters and pagination before
any catalog read and shapes bounded metadata responses. Approximate row counts
come from ``sys.partitions``, never from a transactional ``COUNT(*)``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

DEFAULT_SCHEMA = "dbo"
DEFAULT_TABLES_PAGE_SIZE = 25
DEFAULT_COLUMNS_PAGE_SIZE = 100
MAX_PAGE_SIZE = 200
MAX_IDENTIFIER_LENGTH = 128
MAX_QUERY_LENGTH = 128
APPROX_COUNT_WARNING = (
    "Approximate row count from sys.partitions (index_id IN (0, 1)); "
    "not a transactional exact COUNT(*)."
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")


class SqlCatalogError(ValueError):
    """Typed rejection for invalid SQL catalog metadata requests."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class TablesRequest:
    query: str | None
    schema: str | None
    page: int
    page_size: int


@dataclass(frozen=True)
class ColumnsRequest:
    schema: str
    table: str
    page: int
    page_size: int


@dataclass(frozen=True)
class TableTarget:
    schema: str
    table: str


@dataclass(frozen=True)
class SqlTable:
    schema: str
    table: str

    @property
    def full_name(self) -> str:
        return f"{self.schema}.{self.table}"


@dataclass(frozen=True)
class SqlColumn:
    position: int
    name: str
    data_type: str
    max_length: int | None
    precision: int | None
    scale: int | None
    nullable: bool
    is_identity: bool


@dataclass(frozen=True)
class SqlRowCount:
    schema: str
    table: str
    approx_rows: int


def validate_identifier(value: object, *, field: str) -> str:
    """Return a valid SQL identifier or raise ``invalid_identifier``."""
    if not isinstance(value, str):
        raise SqlCatalogError("invalid_identifier", f"{field} must be a string")
    if not value or len(value) > MAX_IDENTIFIER_LENGTH or not _IDENTIFIER.match(value):
        raise SqlCatalogError(
            "invalid_identifier", f"{field} must be a valid SQL identifier"
        )
    return value


def _validate_pagination(page: object, page_size: object) -> tuple[int, int]:
    if (
        isinstance(page, bool)
        or not isinstance(page, int)
        or page < 1
    ):
        raise SqlCatalogError(
            "invalid_pagination", "page must be an integer greater than or equal to 1"
        )
    if (
        isinstance(page_size, bool)
        or not isinstance(page_size, int)
        or not 1 <= page_size <= MAX_PAGE_SIZE
    ):
        raise SqlCatalogError(
            "invalid_pagination",
            f"page_size must be between 1 and {MAX_PAGE_SIZE}",
        )
    return page, page_size


def _parse_query(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SqlCatalogError("invalid_query", "query must be a string")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SqlCatalogError(
            "invalid_query", "query must not contain control characters"
        )
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_QUERY_LENGTH:
        raise SqlCatalogError(
            "invalid_query",
            f"query must not exceed {MAX_QUERY_LENGTH} characters",
        )
    return stripped


def parse_tables_request(
    *,
    query: str | None = None,
    schema: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_TABLES_PAGE_SIZE,
) -> TablesRequest:
    """Validate table listing filters and pagination."""
    parsed_schema = (
        validate_identifier(schema, field="schema") if schema is not None else None
    )
    parsed_query = _parse_query(query)
    parsed_page, parsed_page_size = _validate_pagination(page, page_size)
    return TablesRequest(
        query=parsed_query,
        schema=parsed_schema,
        page=parsed_page,
        page_size=parsed_page_size,
    )


def parse_columns_request(
    *,
    table: str,
    schema: str = DEFAULT_SCHEMA,
    page: int = 1,
    page_size: int = DEFAULT_COLUMNS_PAGE_SIZE,
) -> ColumnsRequest:
    """Validate a table column listing request."""
    parsed_schema = validate_identifier(schema, field="schema")
    parsed_table = validate_identifier(table, field="table")
    parsed_page, parsed_page_size = _validate_pagination(page, page_size)
    return ColumnsRequest(
        schema=parsed_schema,
        table=parsed_table,
        page=parsed_page,
        page_size=parsed_page_size,
    )


def parse_table_target(*, table: str, schema: str = DEFAULT_SCHEMA) -> TableTarget:
    """Validate a single table target."""
    return TableTarget(
        schema=validate_identifier(schema, field="schema"),
        table=validate_identifier(table, field="table"),
    )


def escape_like(value: str) -> str:
    """Escape SQL Server ``LIKE`` wildcards using ``ESCAPE '\\'``."""
    escaped = value.replace("\\", "\\\\")
    for wildcard in ("%", "_", "["):
        escaped = escaped.replace(wildcard, f"\\{wildcard}")
    return escaped


def tables_view(
    tables: Sequence[SqlTable],
    request: TablesRequest,
    *,
    has_more: bool,
) -> dict:
    """Shape a table listing page."""
    return {
        "page": request.page,
        "page_size": request.page_size,
        "schema": request.schema,
        "query": request.query,
        "items": [
            {
                "schema": table.schema,
                "table": table.table,
                "full_name": table.full_name,
            }
            for table in tables
        ],
        "returned": len(tables),
        "has_more": has_more,
    }


def _column_payload(column: SqlColumn) -> dict:
    return {
        "position": column.position,
        "name": column.name,
        "data_type": column.data_type,
        "max_length": column.max_length,
        "precision": column.precision,
        "scale": column.scale,
        "nullable": column.nullable,
        "is_identity": column.is_identity,
    }


def columns_view(columns: Sequence[SqlColumn], request: ColumnsRequest) -> dict:
    """Shape a paginated column listing, rejecting missing tables."""
    if not columns:
        raise SqlCatalogError(
            "table_not_found",
            f"Table {request.schema}.{request.table} was not found",
        )
    start = (request.page - 1) * request.page_size
    visible = columns[start : start + request.page_size]
    has_more = start + len(visible) < len(columns)
    return {
        "schema": request.schema,
        "table": request.table,
        "full_name": f"{request.schema}.{request.table}",
        "page": request.page,
        "page_size": request.page_size,
        "total": len(columns),
        "columns": [_column_payload(column) for column in visible],
        "has_more": has_more,
    }


def count_view(row_count: SqlRowCount | None, target: TableTarget) -> dict:
    """Shape an approximate partition count, rejecting missing tables."""
    if row_count is None:
        raise SqlCatalogError(
            "table_not_found",
            f"Table {target.schema}.{target.table} was not found",
        )
    return {
        "schema": row_count.schema,
        "table": row_count.table,
        "full_name": f"{row_count.schema}.{row_count.table}",
        "approx_rows": row_count.approx_rows,
        "approximate": True,
        "source": "sys.partitions",
        "warning": APPROX_COUNT_WARNING,
    }
