"""Read-only pyodbc adapter for the Innova historical catalog and verified runner.

Catalog lookups run only the fixed statements below, and ``execute_readonly``
executes bounded parameterized queries prepared from verified templates.
Windows authentication is used, so no credential is stored here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Sequence

from .catalog import Node
from .sql_catalog import (
    SqlColumn,
    SqlRowCount,
    SqlTable,
    escape_like,
    parse_table_target,
    parse_tables_request,
)

DATABASE = "historico_magallanes"
DEFAULT_DRIVER = "ODBC Driver 17 for SQL Server"
CONNECTION_TIMEOUT = 15
QUERY_TIMEOUT = 30


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    truncated: bool


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


def _column_names(
    description: Sequence[Any] | None, sample_row: Sequence[Any] | None
) -> tuple[str, ...]:
    if description:
        raw_names = [
            entry[0] if entry else None for entry in description
        ]
    elif sample_row is not None:
        raw_names = [None] * len(sample_row)
    else:
        raw_names = []
    seen: set[str] = set()
    columns: list[str] = []
    for index, raw in enumerate(raw_names):
        base = str(raw) if raw else f"col_{index}"
        name = base
        if name in seen:
            suffix = 2
            while f"{base}_{suffix}" in seen:
                suffix += 1
            name = f"{base}_{suffix}"
        seen.add(name)
        columns.append(name)
    return tuple(columns)

_SELECT = (
    "SELECT n.guinode, n.parent, n.gui, n.sequence, n.active, n.displayname,"
    " n.guiitem, i.controllerextclass, i.xmldata"
    " FROM dbo.base_guinodes AS n"
    " LEFT JOIN dbo.base_guiitems AS i ON i.guiitem = n.guiitem"
)
_SELECT_INDEX = (
    "SELECT n.guinode, n.parent, n.gui, n.sequence, n.active, n.displayname,"
    " n.guiitem, i.controllerextclass"
    " FROM dbo.base_guinodes AS n"
    " LEFT JOIN dbo.base_guiitems AS i ON i.guiitem = n.guiitem"
)
_ORDER = " ORDER BY n.parent, n.sequence, n.guinode"
_MENU = _SELECT + " WHERE n.gui = 1" + _ORDER
_MENU_INDEX = _SELECT_INDEX + " WHERE n.gui = 1" + _ORDER
_FORM = _SELECT + " WHERE n.guiitem = ? AND n.guiitem IS NOT NULL" + _ORDER
_XML_CHUNK_SIZE = 200


class CatalogUnavailable(RuntimeError):
    """Raised when the read-only catalog cannot be reached or queried."""


def connection_string() -> str | None:
    """Return the connection string only when the operator opted in."""
    server = (os.environ.get("INNOVA_SERVER") or "").strip()
    if not server:
        return None
    driver = (os.environ.get("INNOVA_ODBC_DRIVER") or DEFAULT_DRIVER).strip()
    return (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={DATABASE};"
        "Trusted_Connection=yes;ApplicationIntent=ReadOnly"
    )


def _node(row: Sequence[Any]) -> Node:
    return Node(
        guinode=int(row[0]),
        parent=int(row[1]) if row[1] is not None else None,
        gui=int(row[2]) if row[2] is not None else None,
        sequence=int(row[3] or 0),
        active=bool(row[4]),
        displayname=(row[5] or "").strip(),
        guiitem=int(row[6]) if row[6] is not None else None,
        controllerextclass=row[7] or None,
        xmldata=row[8] if len(row) > 8 else None,
    )


class SqlCatalog:
    """Fixed, parameterized reads against the historical catalog."""

    def __init__(self, connection: str) -> None:
        self._connection_string = connection

    @classmethod
    def from_env(cls) -> "SqlCatalog | None":
        connection = connection_string()
        return cls(connection) if connection else None

    def _fetch(self, statement: str, params: Sequence[Any] = ()) -> list[Node]:
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with connection:
                cursor = connection.cursor()
                if params:
                    cursor.execute(statement, list(params))
                else:
                    cursor.execute(statement)
                return [_node(row) for row in cursor.fetchall()]
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server name.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def menu(self) -> list[Node]:
        """Every main menu row, inactive ones included and flagged.

        ``gui`` is the category column (``1`` for the whole main menu), so it
        selects the menu rows; the listing hides inactive rows, but the flag
        stays honest instead of being filtered away in SQL.

        ponytail: one fixed statement plus in-memory filtering; add a
        parameterized LIKE query when the tree outgrows a single read.
        """
        return self._fetch(_MENU)

    def menu_index(self) -> list[Node]:
        """Menu rows without XML payloads for narrow navigation reads."""
        return self._fetch(_MENU_INDEX)

    def item_xml(self, guiitems: Sequence[int | None]) -> dict[int, str | None]:
        """Fetch stored XML only for the requested form item ids."""
        ordered: list[int] = []
        for item in guiitems:
            if item is None:
                continue
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError("guiitems must contain integer ids or None")
            ordered.append(item)
        unique = list(dict.fromkeys(ordered))
        if not unique:
            return {}
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        result: dict[int, str | None] = {}
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with connection:
                cursor = connection.cursor()
                for start in range(0, len(unique), _XML_CHUNK_SIZE):
                    chunk = unique[start : start + _XML_CHUNK_SIZE]
                    placeholders = ", ".join("?" for _ in chunk)
                    statement = (
                        "SELECT i.guiitem, i.xmldata FROM dbo.base_guiitems AS i"
                        f" WHERE i.guiitem IN ({placeholders})"
                    )
                    cursor.execute(statement, list(chunk))
                    for row in cursor.fetchall():
                        result[int(row[0])] = row[1]
            return result
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server name.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def form(self, guiitem: int | None) -> list[Node]:
        """Every menu node sharing one form item; folders have no ``guiitem``."""
        if guiitem is None:
            return []
        return self._fetch(_FORM, (int(guiitem),))

    def _metadata(
        self,
        statement: str,
        params: Sequence[Any],
        fetch: Callable[[Any], Any],
    ) -> Any:
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with connection:
                cursor = connection.cursor()
                cursor.execute(statement, list(params))
                return fetch(cursor)
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server name.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]:
        """Page read-only table metadata without touching ``sys.partitions``."""
        request = parse_tables_request(
            schema=schema, query=query, page=page, page_size=page_size
        )
        clauses = ["t.is_ms_shipped = 0"]
        params: list[Any] = []
        if request.schema is not None:
            clauses.append("s.name = ?")
            params.append(request.schema)
        if request.query is not None:
            clauses.append("t.name LIKE ? ESCAPE '\\'")
            params.append(f"%{escape_like(request.query)}%")
        offset = (request.page - 1) * request.page_size
        params.extend((offset, request.page_size + 1))
        statement = (
            "SELECT s.name, t.name"
            " FROM sys.tables AS t"
            " INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id"
            f" WHERE {' AND '.join(clauses)}"
            " ORDER BY s.name, t.name OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        )

        rows = self._metadata(
            statement, params, lambda cursor: cursor.fetchmany(request.page_size + 1)
        )
        has_more = len(rows) > request.page_size
        selected = rows[: request.page_size]
        tables = [SqlTable(schema=str(row[0]), table=str(row[1])) for row in selected]
        return (tables, has_more)

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]:
        """Read bounded column metadata for one table."""
        target = parse_table_target(schema=schema, table=table)
        statement = (
            "SELECT c.column_id, c.name, ty.name, c.max_length, c.precision,"
            " c.scale, c.is_nullable, c.is_identity"
            " FROM sys.columns AS c"
            " INNER JOIN sys.tables AS t ON t.object_id = c.object_id"
            " INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id"
            " INNER JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id"
            " WHERE s.name = ? AND t.name = ? AND t.is_ms_shipped = 0"
            " ORDER BY c.column_id"
        )
        rows = self._metadata(
            statement,
            [target.schema, target.table],
            lambda cursor: cursor.fetchmany(1025),
        )
        return [
            SqlColumn(
                position=int(row[0]),
                name=str(row[1]),
                data_type=str(row[2]),
                max_length=int(row[3]) if row[3] is not None else None,
                precision=int(row[4]) if row[4] is not None else None,
                scale=int(row[5]) if row[5] is not None else None,
                nullable=bool(row[6]),
                is_identity=bool(row[7]),
            )
            for row in rows
        ]

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None:
        """Read an approximate partition row count without ``COUNT(*)``."""
        target = parse_table_target(schema=schema, table=table)
        statement = (
            "SELECT s.name, t.name, CAST(ISNULL(SUM(p.rows), 0) AS BIGINT)"
            " FROM sys.tables AS t"
            " INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id"
            " LEFT JOIN sys.partitions AS p ON p.object_id = t.object_id"
            " AND p.index_id IN (0, 1)"
            " WHERE s.name = ? AND t.name = ? AND t.is_ms_shipped = 0"
            " GROUP BY s.name, t.name"
        )
        row = self._metadata(
            statement, [target.schema, target.table], lambda cursor: cursor.fetchone()
        )
        if row is None:
            return None
        return SqlRowCount(
            schema=str(row[0]), table=str(row[1]), approx_rows=int(row[2])
        )

    def execute_readonly(
        self,
        statement: str,
        params: Sequence[Any] = (),
        *,
        max_rows: int = 100,
    ) -> QueryResult:
        """Run one verified parameterized SELECT with bounded fetching."""
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
            raise ValueError("max_rows must be an integer greater than or equal to 1")
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with connection:
                cursor = connection.cursor()
                cursor.execute(statement, list(params))
                fetched = cursor.fetchmany(max_rows + 1)
                truncated = len(fetched) > max_rows
                selected = fetched[:max_rows]
                sample = selected[0] if selected else None
                columns = _column_names(cursor.description, sample)
                rows = tuple(
                    {
                        column: _json_value(value)
                        for column, value in zip(columns, row)
                    }
                    for row in selected
                )
                return QueryResult(
                    columns=columns, rows=rows, truncated=truncated
                )
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server or SQL.
            raise CatalogUnavailable(
                f"Innova query failed ({type(exc).__name__})"
            ) from None
