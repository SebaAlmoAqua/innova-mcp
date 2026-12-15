"""Bounded read-only SQL Server loader for core Knowledge Graph inputs.

Every statement is a fixed ``SELECT ... WITH (NOLOCK)`` on small
configuration tables or SQL Server metadata views. No user table is counted
with ``COUNT(*)`` and no sensitive column is selected. The loader never writes
and accepts an injected connection factory for offline tests.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any, Callable

from .adapter import DATABASE, DEFAULT_DRIVER
from .kg_model import CoreGraphInputs

CONNECTION_TIMEOUT = 15


class GraphLoaderError(RuntimeError):
    """Raised when the read-only SQL graph input load cannot run."""


_TABLES_SQL = (
    "SELECT s.name AS [schema], t.name AS [table], SUM(p.rows) AS approx_rows "
    "FROM sys.tables AS t WITH (NOLOCK) "
    "JOIN sys.schemas AS s WITH (NOLOCK) "
    "ON s.schema_id = t.schema_id "
    "JOIN sys.partitions AS p WITH (NOLOCK) "
    "ON p.object_id = t.object_id AND p.index_id IN (0, 1) "
    "WHERE t.is_ms_shipped = 0 "
    "GROUP BY s.name, t.name"
)

_CUSTOM_COLUMNS_SQL = (
    "SELECT s.name AS [schema], t.name AS [table], c.name AS [column], "
    "ty.name AS data_type "
    "FROM sys.columns AS c WITH (NOLOCK) "
    "JOIN sys.tables AS t WITH (NOLOCK) "
    "ON t.object_id = c.object_id "
    "JOIN sys.schemas AS s WITH (NOLOCK) "
    "ON s.schema_id = t.schema_id "
    "JOIN sys.types AS ty WITH (NOLOCK) "
    "ON ty.user_type_id = c.user_type_id "
    "WHERE t.is_ms_shipped = 0 "
    "AND (c.name LIKE 'custom[_]%' OR c.name LIKE 'cus[_]%' "
    "OR c.name LIKE 'cuaq[_]%')"
)

_SELECTS: tuple[tuple[str, str], ...] = (
    (
        "guis",
        "SELECT gui, systemid, description FROM dbo.base_guis WITH (NOLOCK)",
    ),
    (
        "guinodes",
        "SELECT guinode, parent, gui, sequence, active, displayname, "
        "guiitem, application FROM dbo.base_guinodes WITH (NOLOCK)",
    ),
    (
        "guiitems",
        "SELECT guiitem, displayname, controllerassemblyid, "
        "controllerextclass, xmldata FROM dbo.base_guiitems WITH (NOLOCK)",
    ),
    (
        "assemblies",
        "SELECT id, assemblyname, partialname, description "
        "FROM dbo.base_assemblies WITH (NOLOCK)",
    ),
    (
        "applications",
        "SELECT application, code, name, active "
        "FROM dbo.base_applications WITH (NOLOCK)",
    ),
    (
        "dashboards",
        "SELECT dashboard, code, name, active "
        "FROM dbo.base_dashboards WITH (NOLOCK)",
    ),
    (
        "dashcomponents",
        "SELECT component, page, type "
        "FROM dbo.base_dashcomponents WITH (NOLOCK)",
    ),
    (
        "criterias",
        "SELECT id, code, name, active, sqltext "
        "FROM dbo.base_criterias WITH (NOLOCK)",
    ),
    (
        "criteriadeps",
        "SELECT id, parentcriteria, dependson, sqlfromaddition, "
        "sqlwhereaddition FROM dbo.base_criteriadeps WITH (NOLOCK)",
    ),
    ("tables", _TABLES_SQL),
    (
        "base_objects",
        "SELECT tablename, idcolumn, prefix "
        "FROM dbo.base_objects WITH (NOLOCK)",
    ),
    (
        "excolumns",
        "SELECT id, tablename, columnname, lookupquery "
        "FROM dbo.base_excolumns WITH (NOLOCK)",
    ),
    ("custom_columns", _CUSTOM_COLUMNS_SQL),
    (
        "departments",
        "SELECT department, code, name, active "
        "FROM dbo.proc_departments WITH (NOLOCK)",
    ),
    (
        "sections",
        "SELECT section, department, code, name, active "
        "FROM dbo.proc_sections WITH (NOLOCK)",
    ),
    (
        "prunits",
        "SELECT prunit, section, code, name, active, configtable "
        "FROM dbo.proc_prunits WITH (NOLOCK)",
    ),
    (
        "stations",
        "SELECT station, prunit, code, name, active "
        "FROM dbo.proc_stations WITH (NOLOCK)",
    ),
    (
        "xactpaths",
        "SELECT xactpath, code, srcprunit, dstprunit, name, active "
        "FROM dbo.proc_xactpaths WITH (NOLOCK)",
    ),
    (
        "configtables",
        "SELECT configtable, code, name, active, tablename "
        "FROM dbo.base_configtables WITH (NOLOCK)",
    ),
    (
        "appprunits",
        "SELECT id, application, prunit "
        "FROM dbo.proc_appprunits WITH (NOLOCK)",
    ),
    (
        "appdevices",
        "SELECT id, application, device "
        "FROM dbo.base_appdevices WITH (NOLOCK)",
    ),
    (
        "devices",
        "SELECT device, code, name, active, devicetype, router, driverassembly "
        "FROM dbo.base_devices WITH (NOLOCK)",
    ),
    (
        "devicetypes",
        "SELECT devicetype, code, name, active, devicefamily "
        "FROM dbo.base_devicetypes WITH (NOLOCK)",
    ),
    (
        "devicefamilies",
        "SELECT devicefamily, code, name, active "
        "FROM dbo.base_devicefamilies WITH (NOLOCK)",
    ),
    (
        "sysprograms",
        "SELECT sysprogram, code, name, active, programtype "
        "FROM dbo.base_sysprograms WITH (NOLOCK)",
    ),
    (
        "schprograms",
        "SELECT schprogram, code, name, active, cronstring "
        "FROM dbo.base_schprograms WITH (NOLOCK)",
    ),
    (
        "spinterfaces",
        "SELECT id, sysprogram, interfacename, displayname, protocoltype, "
        "enabled FROM dbo.base_spinterfaces WITH (NOLOCK)",
    ),
    (
        "alarms",
        "SELECT alarm, code, name, ownertype, owner, active "
        "FROM dbo.base_alarms WITH (NOLOCK)",
    ),
    (
        "unitops",
        "SELECT unitop, code, name, active, opdef "
        "FROM dbo.proc_unitops WITH (NOLOCK)",
    ),
    (
        "unitopsets",
        "SELECT unitopset, code, name, active "
        "FROM dbo.proc_unitopsets WITH (NOLOCK)",
    ),
    (
        "unitopsetl",
        "SELECT id, unitopset, unitop "
        "FROM dbo.proc_unitopsetl WITH (NOLOCK)",
    ),
    (
        "scripts",
        "SELECT script, code, name, active, scripttype, scripttext "
        "FROM dbo.base_scripts WITH (NOLOCK)",
    ),
)

LOADER_STATEMENTS: tuple[str, ...] = tuple(sql for _, sql in _SELECTS)


def connection_string(environ: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if environ is None else environ
    server = (env.get("INNOVA_SERVER") or "").strip()
    if not server:
        return None
    database = (env.get("INNOVA_DATABASE") or DATABASE).strip() or DATABASE
    driver = (env.get("INNOVA_ODBC_DRIVER") or DEFAULT_DRIVER).strip()
    return (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
        "Trusted_Connection=yes;ApplicationIntent=ReadOnly"
    )


def _fetch_rows(cursor: Any) -> list[dict[str, Any]]:
    description = getattr(cursor, "description", None) or []
    rows = cursor.fetchall() or []
    if not rows:
        return []
    columns = [
        entry[0] if entry and entry[0] is not None else f"col_{index}"
        for index, entry in enumerate(description)
    ]
    records: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, Mapping):
            records.append(dict(row))
        elif columns:
            records.append(dict(zip(columns, row)))
    return records


def load_core_graph_inputs_from_env(
    connect: Callable[..., Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> CoreGraphInputs:
    """Load bounded read-only configuration rows into ``CoreGraphInputs``."""
    env = os.environ if environ is None else environ
    dsn = connection_string(env)
    if dsn is None:
        raise GraphLoaderError(
            "INNOVA_SERVER is not set; set it to load graph configuration"
        )
    if connect is None:
        try:
            import pyodbc
        except ImportError:
            raise GraphLoaderError("pyodbc is not installed") from None
        connect = pyodbc.connect
    try:
        connection = connect(dsn, readonly=True, timeout=CONNECTION_TIMEOUT)
        connection.timeout = CONNECTION_TIMEOUT
    except Exception as exc:
        raise GraphLoaderError(
            f"Graph snapshot load failed ({type(exc).__name__})"
        ) from None
    results: dict[str, tuple[dict[str, Any], ...]] = {}
    try:
        cursor = connection.cursor()
        for name, statement in _SELECTS:
            cursor.execute(statement)
            results[name] = tuple(_fetch_rows(cursor))
    except Exception as exc:
        raise GraphLoaderError(
            f"Graph snapshot load failed ({type(exc).__name__})"
        ) from None
    finally:
        try:
            connection.close()
        except Exception:
            pass
    return CoreGraphInputs(**results)
