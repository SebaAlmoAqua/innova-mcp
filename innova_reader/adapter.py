"""Read-only pyodbc adapter for the Innova historical catalog.

Only the three statements below ever reach the server; callers can neither
compose SQL nor pass identifiers. Windows authentication is used, so no
credential is stored here.
"""

from __future__ import annotations

import os
from typing import Any, Sequence

from .catalog import Node

DATABASE = "historico_magallanes"
DEFAULT_DRIVER = "ODBC Driver 17 for SQL Server"
CONNECTION_TIMEOUT = 15
QUERY_TIMEOUT = 30

_SELECT = (
    "SELECT n.guinode, n.parent, n.gui, n.sequence, n.active, n.displayname,"
    " n.guiitem, i.controllerextclass, i.xmldata"
    " FROM dbo.base_guinodes AS n"
    " LEFT JOIN dbo.base_guiitems AS i ON i.guiitem = n.guiitem"
)
_ORDER = " ORDER BY n.parent, n.sequence, n.guinode"
_MENU = _SELECT + " WHERE n.gui = 1" + _ORDER
_FORM = _SELECT + " WHERE n.guiitem = ? AND n.guiitem IS NOT NULL" + _ORDER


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
        xmldata=row[8],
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

    def form(self, guiitem: int | None) -> list[Node]:
        """Every menu node sharing one form item; folders have no ``guiitem``."""
        if guiitem is None:
            return []
        return self._fetch(_FORM, (int(guiitem),))
