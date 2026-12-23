"""Read-only pyodbc adapter for the Innova historical catalog and verified runner.

Catalog lookups run only the fixed statements below, and ``execute_readonly``
executes bounded parameterized queries prepared from verified templates.
Windows authentication is used, so no credential is stored here.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from .bounded_sql import (
    BoundedQueryResult,
    BoundedSqlError,
    encoded_rows_byte_size,
    execute_bounded_cursor,
)
from .catalog import Node
from .device_status import SQL_INT_MAX, DeviceStatusError
from .device_status_sql import read_device_status
from .devices import (
    DEVICES_ENV,
    DeviceInventoryRequest,
    DeviceRecord,
    SourceUnavailable as DeviceSourceUnavailable,
    devices_allowed,
    parse_device_request,
    validated_ipv4,
)
from .incidents import (
    PLANT_TIMEZONE,
    SAFE_EVIDENCE_CODES,
    SCRIPTING_ERROR_MESSAGE,
    ScaleEvent,
    SourceUnavailable,
)
from . import observability, pivot_diagnostics, report_runner, shifts
from .observability import (
    AlarmEventRecord,
    DeviceAlarmErrorsRequest,
    DeviceLogRecord,
    ExportLogRecord,
    ImportLogRecord,
    IntegrationErrorsRequest,
    ObservabilityQueryError,
    WsStagingRecord,
    WsStagingSummaryRow,
)
from .pivot_diagnostics import SystemLogRecord
from .scale_context_sql import read_scale_context, validate_scale_context
from .sap_packing import PackingIntegrationRecord, sap_packing_allowed
from .sap_packing_sql import (
    read_sap_packing_records,
    validate_sap_packing_read,
)
from .plant_lookups import (
    MAX_LINES_PER_ORDER,
    LotLookupRequest,
    LotRecord,
    MaterialLookupRequest,
    MaterialRecord,
    OrderLineRecord,
    OrderLookupRequest,
    OrderRecord,
    PackagingLine,
)
from .product_360 import (
    ChildFetchOutcome,
    ContentSpecRecord,
    CustomerOverrideRecord,
    LayoutSummaryRecord,
    MaterialCandidate,
    Product360Request,
    assemble_product_360,
)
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
SYSTEM_LOG_ERRORS_TIMEOUT = 15
OBSERVABILITY_TIMEOUT = 15
PRODUCT_360_QUERY_TIMEOUT = 3
PRODUCT_360_MAX_CANDIDATES = 20
PRODUCT_360_CANDIDATE_LIMIT = PRODUCT_360_MAX_CANDIDATES + 1
_PRODUCT_360_CANDIDATE_READ_ROWS = PRODUCT_360_CANDIDATE_LIMIT + 1
_PRODUCT_360_FIELD_PRECEDENCE = {
    "code": 0,
    "extcode": 1,
    "custom_sapdescription1": 2,
    "customer_extcode": 3,
}
PRODUCT_360_CHILD_MAX_BYTES = 64 * 1024
_REGTIME_ID_TABLES = {
    "dbo.base_log": ("id", "regtime"),
    "dbo.itgr_wsstaging": ("id", "regtime"),
    "dbo.itgr_importlogs": ("id", "regtime"),
    "dbo.itgr_exportlogs": ("id", "regtime"),
    "dbo.base_devicelog": ("id", "regtime"),
    "dbo.base_alarmevents": ("id", "regtime"),
}
SCALE_LOGS_ENV = "INNOVA_SCALE_LOGS"
MAX_SCALE_EVENT_LIMIT = 101
_TRUTHY = {"1", "true", "yes", "on"}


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
MAX_REPORT_DEFINITION_NODES = 50
_FORM_DEFINITION_BOUNDED = _FORM.replace(
    "SELECT n.guinode",
    f"SELECT TOP ({MAX_REPORT_DEFINITION_NODES + 1}) n.guinode",
    1,
)
_XML_CHUNK_SIZE = 200
_LOOKUP_CHUNK_SIZE = 200
MAX_ORDER_LINE_ROWS = 2000

_MATERIAL_SELECT = (
    "SELECT m.material, m.code, m.name, m.shname, m.extcode, m.active,"
    " m.systemtype, m.materialtype, mt.name, m.bom, b.code, b.name,"
    " m.pkweight, m.pieceweight, m.packsize, m.stacksize, m.palletpsize,"
    " m.palletssize, m.pklength, m.pkwidth, m.pkheight, m.barcode,"
    " m.itlabels, m.pklabels, m.stlabels, m.palabels, m.expire1, m.expire2,"
    " m.expire3, m.modified"
    " FROM dbo.proc_materials AS m"
    " LEFT JOIN dbo.proc_materialtypes AS mt ON mt.materialtype = m.materialtype"
    " LEFT JOIN dbo.proc_boms AS b ON b.bom = m.bom"
)
_MATERIAL_ORDER = (
    " ORDER BY m.code, m.material OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
)
_PACKAGING_SELECT = (
    "SELECT pl.parent, pl.sequence, pl.packaging, pm.code, pm.name,"
    " pl.[count], pl.custom_pkweight, pl.custom_istare, pm.pkweight"
    " FROM dbo.proc_packagingl AS pl"
    " LEFT JOIN dbo.proc_materials AS pm ON pm.material = pl.packaging"
)
_PACKAGING_ORDER = " ORDER BY pl.parent, pl.sequence, pl.id"
_PRODUCT_360_MATERIAL_COLUMNS = (
    " m.material, m.code, m.name, m.shname, m.extcode, m.active,"
    " m.systemtype, m.materialtype, mt.name AS materialtype_name, m.bom,"
    " b.code AS bom_code, b.name AS bom_name,"
    " m.pkweight, m.pieceweight, m.packsize, m.stacksize, m.palletpsize,"
    " m.palletssize, m.pklength, m.pkwidth, m.pkheight, m.barcode,"
    " m.itlabels, m.pklabels, m.stlabels, m.palabels, m.expire1, m.expire2,"
    " m.expire3, m.modified,"
    " m.itcontentspecs, m.pkcontentspecs,"
    " m.itlayout, m.itlayout2, m.itlayout3, m.itlayout4, m.itlayout5,"
    " m.itlayout6, m.itlayout7, m.itlayout8,"
    " m.pklayout, m.pklayout2, m.pklayout3, m.pklayout4, m.pklayout5,"
    " m.pklayout6, m.pklayout7, m.pklayout8,"
    " m.stlayout, m.palayout"
)
_PRODUCT_360_MATERIAL_COLUMN_NAMES = (
    "material",
    "code",
    "name",
    "shname",
    "extcode",
    "active",
    "systemtype",
    "materialtype",
    "materialtype_name",
    "bom",
    "bom_code",
    "bom_name",
    "pkweight",
    "pieceweight",
    "packsize",
    "stacksize",
    "palletpsize",
    "palletssize",
    "pklength",
    "pkwidth",
    "pkheight",
    "barcode",
    "itlabels",
    "pklabels",
    "stlabels",
    "palabels",
    "expire1",
    "expire2",
    "expire3",
    "modified",
    "itcontentspecs",
    "pkcontentspecs",
    "itlayout",
    "itlayout2",
    "itlayout3",
    "itlayout4",
    "itlayout5",
    "itlayout6",
    "itlayout7",
    "itlayout8",
    "pklayout",
    "pklayout2",
    "pklayout3",
    "pklayout4",
    "pklayout5",
    "pklayout6",
    "pklayout7",
    "pklayout8",
    "stlayout",
    "palayout",
)
_PRODUCT_360_MATERIAL_FROM = (
    " FROM dbo.proc_materials AS m WITH (NOLOCK)"
    " LEFT JOIN dbo.proc_materialtypes AS mt WITH (NOLOCK)"
    " ON mt.materialtype = m.materialtype"
    " LEFT JOIN dbo.proc_boms AS b WITH (NOLOCK) ON b.bom = m.bom"
)
_PRODUCT_360_SAP_COLUMN_NAMES = _PRODUCT_360_MATERIAL_COLUMN_NAMES + (
    "custom_sapdescription1",
    "customer_extcode",
)
_PRODUCT_360_LAYOUT_FIELDS = (
    ("itlayout", "item_layout"),
    ("itlayout2", "item_layout"),
    ("itlayout3", "item_layout"),
    ("itlayout4", "item_layout"),
    ("itlayout5", "item_layout"),
    ("itlayout6", "item_layout"),
    ("itlayout7", "item_layout"),
    ("itlayout8", "item_layout"),
    ("pklayout", "pack_layout"),
    ("pklayout2", "pack_layout"),
    ("pklayout3", "pack_layout"),
    ("pklayout4", "pack_layout"),
    ("pklayout5", "pack_layout"),
    ("pklayout6", "pack_layout"),
    ("pklayout7", "pack_layout"),
    ("pklayout8", "pack_layout"),
    ("stlayout", "stack_layout"),
    ("palayout", "pallet_layout"),
)
_PRODUCT_360_CUSTOMER_LAYOUT_FIELDS = tuple(
    (name, f"customer_{role}")
    for name, role in _PRODUCT_360_LAYOUT_FIELDS
)
_PRODUCT_360_PACKAGING_COLUMNS = (
    "pl.parent, pl.sequence, pl.packaging, pm.code, pm.name,"
    " pl.[count], pl.custom_pkweight, pl.custom_istare, pm.pkweight"
)
_PRODUCT_360_PACKAGING_COLUMN_NAMES = (
    "parent",
    "sequence",
    "packaging",
    "code",
    "name",
    "count",
    "custom_pkweight",
    "custom_istare",
    "pkweight",
)
_PRODUCT_360_PACKAGING_ORDER = " ORDER BY pl.parent, pl.sequence, pl.id"
_PRODUCT_360_OVERRIDE_COLUMNS = (
    "mc.id, mc.material, mc.customer, bc.code AS customer_code,"
    " bc.name AS customer_name, mc.name, mc.active, mc.bom,"
    " mc.custom_sapdescription1, mc.itcontentspecs, mc.pkcontentspecs,"
    " mc.itlayout, mc.itlayout2, mc.itlayout3, mc.itlayout4, mc.itlayout5,"
    " mc.itlayout6, mc.itlayout7, mc.itlayout8,"
    " mc.pklayout, mc.pklayout2, mc.pklayout3, mc.pklayout4, mc.pklayout5,"
    " mc.pklayout6, mc.pklayout7, mc.pklayout8,"
    " mc.stlayout, mc.palayout"
)
_PRODUCT_360_OVERRIDE_COLUMN_NAMES = (
    "id",
    "material",
    "customer",
    "customer_code",
    "customer_name",
    "name",
    "active",
    "bom",
    "custom_sapdescription1",
    "itcontentspecs",
    "pkcontentspecs",
    "itlayout",
    "itlayout2",
    "itlayout3",
    "itlayout4",
    "itlayout5",
    "itlayout6",
    "itlayout7",
    "itlayout8",
    "pklayout",
    "pklayout2",
    "pklayout3",
    "pklayout4",
    "pklayout5",
    "pklayout6",
    "pklayout7",
    "pklayout8",
    "stlayout",
    "palayout",
)
_PRODUCT_360_SPEC_COLUMNS = (
    "cs.contentspec, cs.code, cs.name, cs.active, cs.nominalmin,"
    " cs.nominalmax, cs.nominalfix, cs.nomunit, cs.cntmin, cs.cntmax,"
    " cs.tare"
)
_PRODUCT_360_SPEC_COLUMN_NAMES = (
    "contentspec",
    "code",
    "name",
    "active",
    "nominalmin",
    "nominalmax",
    "nominalfix",
    "nomunit",
    "cntmin",
    "cntmax",
    "tare",
)
_PRODUCT_360_LAYOUT_COLUMNS = "l.layout, l.code, l.name, l.active, l.mediatype"
_PRODUCT_360_LAYOUT_COLUMN_NAMES = (
    "layout",
    "code",
    "name",
    "active",
    "mediatype",
)
_ORDER_SELECT = (
    "SELECT o.[order], o.code, o.name, o.extcode, o.active, o.orderstatus,"
    " o.ordertype, o.priority, o.validfrom, o.validto, o.begtime, o.endtime,"
    " o.dispatchtime, o.amount, o.curamount, o.pndamount,"
    " o.completepercentage, o.modified"
    " FROM dbo.proc_orders AS o"
)
_ORDER_SORT = (
    " ORDER BY o.modified DESC, o.[order] DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
)
_ORDER_LINE_SELECT = (
    "SELECT ol.[order], ol.sequence, ol.material, pm.code, pm.name,"
    " ol.olstatus, ol.amount, ol.curamount, ol.pndamount,"
    " ol.completepercentage, ol.sourcelot, ol.bom, ol.prdaymin,"
    " ol.prdaymax, ol.expire1, ol.packsize"
    " FROM dbo.proc_orderl AS ol"
    " LEFT JOIN dbo.proc_materials AS pm ON pm.material = ol.material"
)
_ORDER_LINE_ORDER = " ORDER BY ol.[order], ol.sequence, ol.id"
_LOT_SELECT = (
    "SELECT l.lot, l.code, l.name, l.shname, l.extcode, l.active,"
    " l.lotstatus, l.lottype, l.created, l.modified, l.begtime, l.endtime,"
    " l.validfrom, l.validto, l.bom, l.expectedcount, l.currentcount,"
    " l.cus_ncert, l.plot"
    " FROM dbo.proc_lots AS l"
)
_LOT_ORDER = (
    " ORDER BY l.created DESC, l.lot DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
)
def _source_lot_orders_select(limit: int) -> str:
    return (
        f"SELECT TOP ({limit}) ol.sourcelot, ol.[order], o.code,"
        " ol.amount, ol.curamount, ol.pndamount"
        " FROM dbo.proc_orderl AS ol"
        " INNER JOIN dbo.proc_orders AS o ON o.[order] = ol.[order]"
    )


_SOURCE_LOT_ORDERS_ORDER = " ORDER BY ol.sourcelot, o.[order], ol.sequence"

_SCALE_EVENTS_STATEMENT = (
    "SELECT TOP (?) b.id, b.regtime,"
    " CASE WHEN b.info LIKE"
    " '%Conversion failed when converting date and/or time from character string%'"
    " THEN 'sql_datetime_conversion' ELSE NULL END"
    " FROM dbo.base_log AS b"
    " WHERE b.id BETWEEN ? AND ? AND b.regtime >= ? AND b.regtime < ?"
    " AND b.obj LIKE '%M2200TerminalController.%'"
    " AND b.message LIKE '%ScriptingError%'"
    " ORDER BY b.regtime, b.id"
)

_DEVICES_SELECT = (
    "SELECT TOP (?) d.device, d.name, d.active, d.devicetype, d.address"
    " FROM dbo.base_devices AS d"
)
_DEVICES_ORDER = " ORDER BY d.device"


class CatalogUnavailable(RuntimeError):
    """Raised when the read-only catalog cannot be reached or queried."""


class ScaleLogsDisabled(CatalogUnavailable, SourceUnavailable):
    """Raised when historical scale log reads were not opted in."""


class DevicesDisabled(CatalogUnavailable, DeviceSourceUnavailable):
    """Raised when historical device inventory reads were not opted in."""


class ScaleContextDisabled(CatalogUnavailable, SourceUnavailable):
    """Raised when historical scale context reads were not opted in."""


class OrderLineLimitError(RuntimeError):
    """Raised when source-lot order lines exceed the bounded row cap."""

    code = "order_line_limit"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(
            detail
            or (
                f"Order lines for source lots exceed the {MAX_ORDER_LINE_ROWS}-row"
                " cap; narrow the date or lot filters and retry."
            )
        )


@contextmanager
def _managed_connection(connection: Any):
    try:
        yield connection
    finally:
        close = getattr(connection, "close", None)
        if callable(close):
            close()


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


def scale_logs_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to historical scale logs."""
    source = os.environ if environ is None else environ
    return (source.get(SCALE_LOGS_ENV) or "").strip().lower() in _TRUTHY


def _plant_naive(value: datetime) -> datetime:
    if value.tzinfo is not None and value.utcoffset() is not None:
        return value.astimezone(PLANT_TIMEZONE).replace(tzinfo=None)
    return value


def _plant_aware(value: Any) -> Any:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(PLANT_TIMEZONE)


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


def _where_clause(clauses: Sequence[str]) -> str:
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


def _chunks(values: Sequence[Any], size: int) -> list[list[Any]]:
    return [
        list(values[start : start + size])
        for start in range(0, len(values), size)
    ]


def _unique_positive_ids(values: Sequence[int]) -> list[int]:
    ordered: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("lot ids must contain integers")
        if value > 0:
            ordered.append(value)
    return list(dict.fromkeys(ordered))


def _packaging_line(row: Sequence[Any]) -> PackagingLine:
    return PackagingLine(
        sequence=_json_value(row[1]),
        packaging_material=_json_value(row[2]),
        packaging_code=_json_value(row[3]),
        packaging_name=_json_value(row[4]),
        count=_json_value(row[5]),
        custom_pkweight=_json_value(row[6]),
        custom_istare=_json_value(row[7]),
        packaging_pkweight=_json_value(row[8]),
    )


def _material_record(
    row: Sequence[Any], packaging: tuple[PackagingLine, ...] = ()
) -> MaterialRecord:
    return MaterialRecord(
        material=_json_value(row[0]),
        code=_json_value(row[1]),
        name=_json_value(row[2]),
        shname=_json_value(row[3]),
        extcode=_json_value(row[4]),
        active=bool(row[5]),
        systemtype=_json_value(row[6]),
        materialtype=_json_value(row[7]),
        materialtype_name=_json_value(row[8]),
        bom=_json_value(row[9]),
        bom_code=_json_value(row[10]),
        bom_name=_json_value(row[11]),
        pkweight=_json_value(row[12]),
        pieceweight=_json_value(row[13]),
        packsize=_json_value(row[14]),
        stacksize=_json_value(row[15]),
        palletpsize=_json_value(row[16]),
        palletssize=_json_value(row[17]),
        pklength=_json_value(row[18]),
        pkwidth=_json_value(row[19]),
        pkheight=_json_value(row[20]),
        barcode=_json_value(row[21]),
        itlabels=_json_value(row[22]),
        pklabels=_json_value(row[23]),
        stlabels=_json_value(row[24]),
        palabels=_json_value(row[25]),
        expire1=_json_value(row[26]),
        expire2=_json_value(row[27]),
        expire3=_json_value(row[28]),
        modified=_json_value(row[29]),
        packaging=packaging,
    )


def _product_360_row_dicts(
    columns: Sequence[str], rows: Sequence[Sequence[Any]]
) -> list[dict[str, Any]]:
    names = [str(column).strip().lower() for column in columns]
    return [dict(zip(names, row)) for row in rows]


def _product_360_matches(value: Any, code: str | None) -> bool:
    return (
        isinstance(value, str)
        and isinstance(code, str)
        and value.casefold() == code.casefold()
    )


def _product_360_positive_id(value: Any) -> int | None:
    parsed = _optional_cell_int(value)
    if parsed is None or parsed < 1:
        return None
    return parsed


def _product_360_optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _product_360_collect_spec_ids(
    values: Mapping[str, Any], target: list[int]
) -> None:
    for field_name in ("itcontentspecs", "pkcontentspecs"):
        spec_id = _product_360_positive_id(values.get(field_name))
        if spec_id is not None and spec_id not in target:
            target.append(spec_id)


def _product_360_collect_layout_roles(
    values: Mapping[str, Any],
    fields: Sequence[tuple[str, str]],
    target: dict[int, list[str]],
) -> None:
    for field_name, role in fields:
        layout_id = _product_360_positive_id(values.get(field_name))
        if layout_id is None:
            continue
        roles = target.setdefault(layout_id, [])
        if role not in roles:
            roles.append(role)


def _product_360_candidate(
    values: Mapping[str, Any], matched_field: str
) -> MaterialCandidate:
    return MaterialCandidate(
        material=_cell_int(values.get("material")),
        code=_optional_cell_text(values.get("code")),
        extcode=_optional_cell_text(values.get("extcode")),
        name=_optional_cell_text(values.get("name")),
        active=bool(values.get("active")),
        matched_field=matched_field,
    )


def _product_360_material_record(values: Mapping[str, Any]) -> MaterialRecord:
    row = tuple(
        values.get(name) for name in _PRODUCT_360_MATERIAL_COLUMN_NAMES
    )
    return _material_record(row)


def _product_360_query_by_ids(
    cursor: Any,
    build_statement: Callable[[str], str],
    ids: Sequence[int],
    *,
    expected_columns: Sequence[str],
    max_rows: int,
    max_bytes: int,
) -> BoundedQueryResult:
    collected: list[tuple[Any, ...]] = []
    columns: tuple[str, ...] = ()
    truncated = False
    reason: str | None = None
    for chunk in _chunks(ids, _LOOKUP_CHUNK_SIZE):
        remaining = max_rows + 1 - len(collected)
        if remaining < 1:
            truncated = True
            reason = reason or "row_limit"
            break
        if collected:
            remaining_bytes = (
                max_bytes - encoded_rows_byte_size(collected) + 1
            )
        else:
            remaining_bytes = max_bytes
        if remaining_bytes < 1:
            truncated = True
            reason = reason or "byte_limit"
            break
        placeholders = ", ".join("?" for _ in chunk)
        result = execute_bounded_cursor(
            cursor,
            build_statement(placeholders),
            [remaining + 1, *chunk],
            max_rows=remaining,
            max_bytes=remaining_bytes,
            expected_columns=expected_columns,
        )
        columns = result.columns
        collected.extend(result.rows)
        if result.truncated:
            truncated = True
            reason = result.truncation_reason
            break
    if len(collected) > max_rows:
        collected = collected[:max_rows]
        truncated = True
        reason = reason or "row_limit"
    return BoundedQueryResult(
        columns=columns,
        rows=tuple(collected),
        returned_count=len(collected),
        truncated=truncated,
        truncation_reason=reason,
        byte_size=encoded_rows_byte_size(collected),
    )


def _order_record(row: Sequence[Any]) -> OrderRecord:
    return OrderRecord(
        order=_json_value(row[0]),
        code=_json_value(row[1]),
        name=_json_value(row[2]),
        extcode=_json_value(row[3]),
        active=bool(row[4]),
        orderstatus=_json_value(row[5]),
        ordertype=_json_value(row[6]),
        priority=_json_value(row[7]),
        validfrom=_json_value(row[8]),
        validto=_json_value(row[9]),
        begtime=_json_value(row[10]),
        endtime=_json_value(row[11]),
        dispatchtime=_json_value(row[12]),
        amount=_json_value(row[13]),
        curamount=_json_value(row[14]),
        pndamount=_json_value(row[15]),
        completepercentage=_json_value(row[16]),
        modified=_json_value(row[17]),
    )


def _order_line_record(row: Sequence[Any]) -> OrderLineRecord:
    return OrderLineRecord(
        sequence=_json_value(row[1]),
        material=_json_value(row[2]),
        material_code=_json_value(row[3]),
        material_name=_json_value(row[4]),
        olstatus=_json_value(row[5]),
        amount=_json_value(row[6]),
        curamount=_json_value(row[7]),
        pndamount=_json_value(row[8]),
        completepercentage=_json_value(row[9]),
        sourcelot=_json_value(row[10]),
        bom=_json_value(row[11]),
        prdaymin=_json_value(row[12]),
        prdaymax=_json_value(row[13]),
        expire1=_json_value(row[14]),
        packsize=_json_value(row[15]),
    )


def _lot_record(row: Sequence[Any]) -> LotRecord:
    return LotRecord(
        lot=_json_value(row[0]),
        code=_json_value(row[1]),
        name=_json_value(row[2]),
        shname=_json_value(row[3]),
        extcode=_json_value(row[4]),
        active=bool(row[5]),
        lotstatus=_json_value(row[6]),
        lottype=_json_value(row[7]),
        created=_json_value(row[8]),
        modified=_json_value(row[9]),
        begtime=_json_value(row[10]),
        endtime=_json_value(row[11]),
        validfrom=_json_value(row[12]),
        validto=_json_value(row[13]),
        bom=_json_value(row[14]),
        expectedcount=_json_value(row[15]),
        currentcount=_json_value(row[16]),
        cus_ncert=_json_value(row[17]),
        plot=_json_value(row[18]),
    )


def _device_record(row: Sequence[Any]) -> DeviceRecord:
    return DeviceRecord(
        device_id=int(row[0]),
        name=_json_value(row[1]),
        active=bool(row[2]),
        devicetype=_json_value(row[3]),
        address=validated_ipv4(row[4]),
    )


def _fetch_one(cursor: Any) -> Any:
    fetchone = getattr(cursor, "fetchone", None)
    if callable(fetchone):
        return fetchone()
    fetchmany = getattr(cursor, "fetchmany", None)
    if callable(fetchmany):
        rows = fetchmany(1)
        return rows[0] if rows else None
    fetchall = getattr(cursor, "fetchall", None)
    if callable(fetchall):
        rows = fetchall()
        return rows[0] if rows else None
    return None


def _canonical_regtime_table(table: Any) -> str:
    if not isinstance(table, str):
        raise ValueError("table must be an allowlisted Innova log table")
    lowered = table.strip().lower()
    for allowed in _REGTIME_ID_TABLES:
        if lowered == allowed:
            return allowed
    raise ValueError("table must be an allowlisted Innova log table")


def _regtime_naive(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("regtime must be a datetime")
    return _plant_naive(value)


def find_regtime_id_bounds(
    cursor: Any,
    table: str,
    start_dt: datetime,
    end_dt: datetime,
    *,
    margin: int = 500,
) -> tuple[int, int] | None:
    """Find a bounded clustered-PK ``id`` window covering a time range.

    The allowlisted Innova log tables have only a clustered primary key on
    ``id`` and no index on ``regtime``. One ``MIN/MAX(id)`` aggregate plus an
    ``O(log N)`` binary search over the clustered key yields a narrow ``id``
    range without scanning ``regtime`` or reading the whole table.
    """
    canonical = _canonical_regtime_table(table)
    if not isinstance(start_dt, datetime) or not isinstance(end_dt, datetime):
        raise ValueError("start_dt and end_dt must be datetimes")
    if (
        isinstance(margin, bool)
        or not isinstance(margin, int)
        or margin < 0
    ):
        raise ValueError("margin must be a non-negative integer")
    target_start = _plant_naive(start_dt)
    target_end = _plant_naive(end_dt)
    if target_start >= target_end:
        raise ValueError("start_dt must be earlier than end_dt")

    cursor.execute(
        f"SELECT MIN(id), MAX(id) FROM {canonical} WITH (NOLOCK)"
    )
    row = _fetch_one(cursor)
    if row is None or len(row) < 2 or row[0] is None or row[1] is None:
        return None
    min_id = int(row[0])
    max_id = int(row[1])
    if min_id > max_id:
        return None

    lo, hi = min_id, max_id
    id_start: int | None = None
    while lo <= hi:
        mid = (lo + hi) // 2
        cursor.execute(
            f"SELECT TOP (1) id, regtime FROM {canonical} WITH (NOLOCK)"
            " WHERE id >= ? ORDER BY id ASC",
            [mid],
        )
        probe = _fetch_one(cursor)
        if probe is None or len(probe) < 2 or probe[0] is None:
            hi = mid - 1
            continue
        row_id = int(probe[0])
        observed = _regtime_naive(probe[1])
        if observed >= target_start:
            id_start = row_id
            hi = mid - 1
        else:
            lo = row_id + 1

    lo, hi = min_id, max_id
    id_end: int | None = None
    while lo <= hi:
        mid = (lo + hi) // 2
        cursor.execute(
            f"SELECT TOP (1) id, regtime FROM {canonical} WITH (NOLOCK)"
            " WHERE id <= ? ORDER BY id DESC",
            [mid],
        )
        probe = _fetch_one(cursor)
        if probe is None or len(probe) < 2 or probe[0] is None:
            lo = mid + 1
            continue
        row_id = int(probe[0])
        observed = _regtime_naive(probe[1])
        if observed < target_end:
            id_end = row_id
            lo = mid + 1
        else:
            hi = row_id - 1

    if id_start is None or id_end is None or id_start > id_end:
        return None
    lower = max(min_id, id_start - margin)
    upper = min(max_id, id_end + margin)
    if lower > upper:
        return None
    return lower, upper


def _system_log_record(row: Sequence[Any]) -> SystemLogRecord:
    if len(row) < 7:
        raise ValueError("system log row is incomplete")
    log_id = row[0]
    if log_id is None or isinstance(log_id, bool):
        raise ValueError("system log row id is invalid")
    log_id_value = int(log_id)
    regtime = _plant_aware(row[1])
    if not isinstance(regtime, datetime):
        raise ValueError("system log row time must be a datetime")
    logtype_value: int | None
    if row[2] is None or isinstance(row[2], bool):
        logtype_value = None
    else:
        logtype_value = int(row[2])

    def optional_text(value: Any) -> str | None:
        if value is None:
            return None
        return value if isinstance(value, str) else str(value)

    return SystemLogRecord(
        log_id=log_id_value,
        time=regtime,
        logtype=logtype_value,
        application=optional_text(row[3]),
        obj=optional_text(row[4]),
        message=optional_text(row[5]),
        info=optional_text(row[6]),
    )


def _optional_cell_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _cell_int(value: Any, default: int = 0) -> int:
    parsed = _optional_cell_int(value)
    return default if parsed is None else parsed


def _optional_cell_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _required_plant_time(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("observability row time must be a datetime")
    return _plant_aware(value)


def _optional_plant_time(value: Any) -> datetime | str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _plant_aware(value)
    return str(value)


def _ws_summary_record(row: Sequence[Any]) -> WsStagingSummaryRow:
    if len(row) < 9:
        raise ValueError("ws staging summary row is incomplete")
    return WsStagingSummaryRow(
        exporttype=_cell_int(row[0]),
        status=_cell_int(row[1]),
        responsestatus=_optional_cell_text(row[2]),
        count=_cell_int(row[3]),
        retried_count=_cell_int(row[4]),
        max_retry=_cell_int(row[5]),
        with_error_count=_cell_int(row[6]),
        avg_transfer_ms=_optional_cell_int(row[7]),
        max_transfer_ms=_optional_cell_int(row[8]),
    )


def _ws_staging_record(row: Sequence[Any]) -> WsStagingRecord:
    if len(row) < 9:
        raise ValueError("ws staging row is incomplete")
    return WsStagingRecord(
        record_id=_cell_int(row[0]),
        exporttype=_cell_int(row[1]),
        time=_required_plant_time(row[2]),
        status=_cell_int(row[3]),
        retrycount=_cell_int(row[4]),
        lastretry=_optional_plant_time(row[5]),
        transfertime_ms=_optional_cell_int(row[6]),
        responsestatus=_optional_cell_text(row[7]),
        lasterror=_optional_cell_text(row[8]),
    )


def _import_log_record(row: Sequence[Any]) -> ImportLogRecord:
    if len(row) < 10:
        raise ValueError("import log row is incomplete")
    return ImportLogRecord(
        log_id=_cell_int(row[0]),
        time=_required_plant_time(row[1]),
        logtype=_optional_cell_int(row[2]),
        importtype=_optional_cell_int(row[3]),
        importhandler=_optional_cell_int(row[4]),
        importprocess=_optional_cell_int(row[5]),
        importprocessdetail=_optional_cell_int(row[6]),
        destname=_optional_cell_text(row[7]),
        fieldname=_optional_cell_text(row[8]),
        errortext=_optional_cell_text(row[9]),
    )


def _export_log_record(row: Sequence[Any]) -> ExportLogRecord:
    if len(row) < 6:
        raise ValueError("export log row is incomplete")
    return ExportLogRecord(
        log_id=_cell_int(row[0]),
        time=_required_plant_time(row[1]),
        logtype=_optional_cell_int(row[2]),
        exporthandler=_optional_cell_int(row[3]),
        destname=_optional_cell_text(row[4]),
        errortext=_optional_cell_text(row[5]),
    )


def _alarm_event_record(row: Sequence[Any]) -> AlarmEventRecord:
    if len(row) < 9:
        raise ValueError("alarm event row is incomplete")
    return AlarmEventRecord(
        event_id=_cell_int(row[0]),
        time=_required_plant_time(row[1]),
        alarm_id=_cell_int(row[2]),
        alarm_code=_optional_cell_text(row[3]),
        alarm_name=_optional_cell_text(row[4]),
        alarm_level=_optional_cell_int(row[5]),
        alarm_on=bool(row[6]) if row[6] is not None else False,
        state=_optional_cell_int(row[7]),
        state_short_description=_optional_cell_text(row[8]),
    )


def _device_log_record(row: Sequence[Any]) -> DeviceLogRecord:
    if len(row) < 6:
        raise ValueError("device log row is incomplete")
    return DeviceLogRecord(
        log_id=_cell_int(row[0]),
        time=_required_plant_time(row[1]),
        device_id=_cell_int(row[2]),
        device_name=_optional_cell_text(row[3]),
        device_type=_optional_cell_int(row[4]),
        status=_cell_int(row[5]),
    )


def _fetch_bounded_rows(cursor: Any, limit: int) -> list[Any]:
    fetchmany = getattr(cursor, "fetchmany", None)
    if callable(fetchmany):
        return list(fetchmany(limit))
    return list(cursor.fetchall())[:limit]


def _fetch_all_rows(cursor: Any) -> list[Any]:
    fetchall = getattr(cursor, "fetchall", None)
    if callable(fetchall):
        return list(fetchall())
    fetchmany = getattr(cursor, "fetchmany", None)
    if callable(fetchmany):
        return list(fetchmany(10000))
    return []


def _pyodbc_error_summary(exc: Any) -> str:
    return " ".join(
        str(arg) for arg in getattr(exc, "args", ())
    ).lower()


def _raise_redacted_observability_error(
    pyodbc_module: Any, exc: Any, timeout_message: str
) -> None:
    operational = getattr(pyodbc_module, "OperationalError", None)
    detail = _pyodbc_error_summary(exc)
    if (
        operational is not None
        and isinstance(exc, operational)
        and (
            "hyt00" in detail
            or "timeout" in detail
            or "timed out" in detail
        )
    ):
        raise TimeoutError(timeout_message) from None
    # Deliberately drops the message: it can echo the server or SQL.
    raise CatalogUnavailable(
        f"Innova catalog query failed ({type(exc).__name__})"
    ) from None


_WS_SUMMARY_STATEMENT = (
    "SELECT exporttype, status, LEFT(responsestatus, 64), COUNT(*),"
    " SUM(CASE WHEN retrycount > 0 THEN 1 ELSE 0 END), MAX(retrycount),"
    " SUM(CASE WHEN lasterror IS NOT NULL"
    " AND LTRIM(RTRIM(lasterror)) <> '' THEN 1 ELSE 0 END),"
    " AVG(CAST(transfertime AS bigint)), MAX(transfertime)"
    " FROM dbo.itgr_wsstaging WITH (NOLOCK)"
    " WHERE id BETWEEN ? AND ? AND regtime >= ? AND regtime < ?"
)
_WS_EVENT_STATEMENT = (
    "SELECT TOP (?) id, exporttype, regtime, status, retrycount, lastretry,"
    " transfertime, LEFT(responsestatus, 64), LEFT(lasterror, 512)"
    " FROM dbo.itgr_wsstaging WITH (NOLOCK)"
    " WHERE id BETWEEN ? AND ? AND regtime >= ? AND regtime < ?"
)
_WS_FAILED_PREDICATE = (
    " AND (status <> 3 OR retrycount > 0"
    " OR (lasterror IS NOT NULL AND LTRIM(RTRIM(lasterror)) <> ''))"
)
_IMPORT_LOG_STATEMENT = (
    "SELECT TOP (?) id, regtime, logtype, importtype, importhandler,"
    " importprocess, importprocessdetail, destname, fieldname,"
    " LEFT(errortext, 256)"
    " FROM dbo.itgr_importlogs WITH (NOLOCK)"
    " WHERE id BETWEEN ? AND ? AND regtime >= ? AND regtime < ?"
)
_EXPORT_LOG_STATEMENT = (
    "SELECT TOP (?) id, regtime, logtype, exporthandler, destname,"
    " LEFT(errortext, 256)"
    " FROM dbo.itgr_exportlogs WITH (NOLOCK)"
    " WHERE id BETWEEN ? AND ? AND regtime >= ? AND regtime < ?"
)
_ALARM_EVENT_STATEMENT = (
    "SELECT TOP (?) e.id, e.regtime, e.alarm, a.code, a.name, a.alarmlevel,"
    " e.alarmon, e.state, LEFT(e.stateshortdescription, 160)"
    " FROM dbo.base_alarmevents e WITH (NOLOCK)"
    " LEFT JOIN dbo.base_alarms a WITH (NOLOCK) ON a.alarm = e.alarm"
    " WHERE e.id BETWEEN ? AND ? AND e.regtime >= ? AND e.regtime < ?"
)
_DEVICE_LOG_STATEMENT = (
    "SELECT TOP (?) l.id, l.regtime, l.device, d.name, d.devicetype,"
    " l.status"
    " FROM dbo.base_devicelog l WITH (NOLOCK)"
    " LEFT JOIN dbo.base_devices d WITH (NOLOCK) ON d.device = l.device"
    " WHERE l.id BETWEEN ? AND ? AND l.regtime >= ? AND l.regtime < ?"
)


def _fetch_packaging(
    cursor: Any, material_ids: Sequence[Any]
) -> dict[Any, tuple[PackagingLine, ...]]:
    grouped: dict[Any, list[PackagingLine]] = {}
    for chunk in _chunks(material_ids, _LOOKUP_CHUNK_SIZE):
        placeholders = ", ".join("?" for _ in chunk)
        statement = (
            _PACKAGING_SELECT
            + f" WHERE pl.parent IN ({placeholders})"
            + _PACKAGING_ORDER
        )
        cursor.execute(statement, chunk)
        for row in cursor.fetchall():
            grouped.setdefault(row[0], []).append(_packaging_line(row))
    return {
        parent: tuple(lines) for parent, lines in grouped.items()
    }


def _fetch_order_lines(
    cursor: Any, order_ids: Sequence[Any]
) -> dict[Any, tuple[tuple[OrderLineRecord, ...], bool]]:
    grouped: dict[Any, list[OrderLineRecord]] = {}
    counts: dict[Any, int] = {}
    for chunk in _chunks(order_ids, _LOOKUP_CHUNK_SIZE):
        placeholders = ", ".join("?" for _ in chunk)
        statement = (
            _ORDER_LINE_SELECT
            + f" WHERE ol.[order] IN ({placeholders})"
            + _ORDER_LINE_ORDER
        )
        cursor.execute(statement, chunk)
        for row in cursor.fetchall():
            order_id = row[0]
            counts[order_id] = counts.get(order_id, 0) + 1
            if counts[order_id] <= MAX_LINES_PER_ORDER:
                grouped.setdefault(order_id, []).append(_order_line_record(row))
    return {
        order_id: (
            tuple(lines),
            counts[order_id] > MAX_LINES_PER_ORDER,
        )
        for order_id, lines in grouped.items()
    }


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
            with _managed_connection(connection):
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

    def _read(self, action: Callable[[Any], Any]) -> Any:
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                return action(cursor)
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
            with _managed_connection(connection):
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

    def form_definition_bounded(self, guiitem: int) -> list[Node]:
        """Fetch at most 50 shared form definition rows for one guiitem, failing on overflow."""
        if isinstance(guiitem, bool) or not isinstance(guiitem, int) or guiitem < 1:
            raise ValueError("guiitem must be a positive integer")

        def action(cursor: Any) -> list[Node]:
            cursor.execute(_FORM_DEFINITION_BOUNDED, [guiitem])
            rows = cursor.fetchmany(MAX_REPORT_DEFINITION_NODES + 1)
            if len(rows) > MAX_REPORT_DEFINITION_NODES:
                raise report_runner.ReportRunnerError(
                    "definition_drift",
                    "report definition exceeded bounded node limit",
                )
            return [_node(row) for row in rows]

        return self._read(action)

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
            with _managed_connection(connection):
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

    def material_lookup(
        self, request: MaterialLookupRequest
    ) -> tuple[list[MaterialRecord], bool]:
        """Page material rows with optional packaging lines."""
        clauses: list[str] = []
        params: list[Any] = []
        if request.active_only:
            clauses.append("m.active = 1")
        if request.material is not None:
            clauses.append("m.material = ?")
            params.append(request.material)
        if request.code is not None:
            clauses.append("(m.code = ? OR m.extcode = ?)")
            params.extend((request.code, request.code))
        if request.query is not None:
            pattern = f"%{escape_like(request.query)}%"
            clauses.append(
                "(m.code LIKE ? ESCAPE '\\' OR m.name LIKE ? ESCAPE '\\'"
                " OR m.shname LIKE ? ESCAPE '\\' OR m.extcode LIKE ? ESCAPE '\\')"
            )
            params.extend((pattern, pattern, pattern, pattern))
        offset = (request.page - 1) * request.page_size
        params.extend((offset, request.page_size + 1))
        statement = (
            _MATERIAL_SELECT
            + _where_clause(clauses)
            + _MATERIAL_ORDER
        )

        def action(cursor: Any) -> tuple[list[MaterialRecord], bool]:
            cursor.execute(statement, params)
            rows = cursor.fetchmany(request.page_size + 1)
            has_more = len(rows) > request.page_size
            selected = rows[: request.page_size]
            records = [_material_record(row) for row in selected]
            if request.include_packaging and records:
                packaging = _fetch_packaging(
                    cursor, [record.material for record in records]
                )
                records = [
                    replace(
                        record,
                        packaging=packaging.get(record.material, ()),
                    )
                    for record in records
                ]
            return records, has_more

        return self._read(action)

    def product_360(self, request: Product360Request) -> dict[str, Any]:
        """Assemble one bounded Product 360 view with a 3-second timeout."""
        if not isinstance(request, Product360Request):
            raise ValueError("request must be a Product360Request")
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string,
                readonly=True,
                timeout=CONNECTION_TIMEOUT,
            )
            connection.timeout = PRODUCT_360_QUERY_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                return self._product_360_with_cursor(cursor, request)
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server or SQL.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def _product_360_with_cursor(
        self, cursor: Any, request: Product360Request
    ) -> dict[str, Any]:
        def material_query(
            statement: str,
            params: Sequence[Any],
            expected_columns: Sequence[str],
            max_rows: int,
        ) -> BoundedQueryResult:
            try:
                return execute_bounded_cursor(
                    cursor,
                    statement,
                    params,
                    max_rows=max_rows,
                    max_bytes=PRODUCT_360_CHILD_MAX_BYTES,
                    expected_columns=expected_columns,
                )
            except BoundedSqlError as exc:
                raise CatalogUnavailable(
                    f"Innova catalog query failed ({exc.code})"
                ) from None

        candidates: list[MaterialCandidate] = []
        resolved_values: dict[str, Any] | None = None
        candidates_truncated = False

        if request.material_id is not None:
            statement = (
                "SELECT TOP (?)"
                + _PRODUCT_360_MATERIAL_COLUMNS
                + _PRODUCT_360_MATERIAL_FROM
                + " WHERE m.material = ?"
                + " ORDER BY m.material"
            )
            result = material_query(
                statement,
                [2, request.material_id],
                _PRODUCT_360_MATERIAL_COLUMN_NAMES,
                1,
            )
            if (
                result.returned_count == 0
                and result.truncated
                and result.truncation_reason == "byte_limit"
            ):
                raise CatalogUnavailable(
                    "Product 360 root row exceeded payload byte limit"
                )
            for values in _product_360_row_dicts(result.columns, result.rows):
                resolved_values = values
                candidates = [
                    _product_360_candidate(values, "material")
                ]
                break
        else:
            direct_statement = (
                "SELECT TOP (?)"
                + _PRODUCT_360_MATERIAL_COLUMNS
                + _PRODUCT_360_MATERIAL_FROM
                + " WHERE (m.code = ? OR m.extcode = ?)"
                + " ORDER BY m.material"
            )
            direct_result = material_query(
                direct_statement,
                [
                    PRODUCT_360_CANDIDATE_LIMIT,
                    request.code,
                    request.code,
                ],
                _PRODUCT_360_MATERIAL_COLUMN_NAMES,
                _PRODUCT_360_CANDIDATE_READ_ROWS,
            )
            if (
                direct_result.returned_count == 0
                and direct_result.truncated
                and direct_result.truncation_reason == "byte_limit"
            ):
                raise CatalogUnavailable(
                    "Product 360 root row exceeded payload byte limit"
                )

            sap_statement = (
                "SELECT TOP (?)"
                + _PRODUCT_360_MATERIAL_COLUMNS
                + ", ranked.custom_sapdescription1, ranked.customer_extcode"
                + " FROM ("
                + " SELECT mc.material,"
                + " MIN(CASE WHEN mc.custom_sapdescription1 = ?"
                + " THEN mc.custom_sapdescription1 END)"
                + " AS custom_sapdescription1,"
                + " MIN(CASE WHEN mc.extcode = ? THEN mc.extcode END)"
                + " AS customer_extcode"
                + " FROM dbo.proc_materialc AS mc WITH (NOLOCK)"
                + " WHERE mc.custom_sapdescription1 = ? OR mc.extcode = ?"
                + " GROUP BY mc.material"
                + ") AS ranked"
                + " INNER JOIN dbo.proc_materials AS m WITH (NOLOCK)"
                + " ON m.material = ranked.material"
                + " LEFT JOIN dbo.proc_materialtypes AS mt WITH (NOLOCK)"
                + " ON mt.materialtype = m.materialtype"
                + " LEFT JOIN dbo.proc_boms AS b WITH (NOLOCK)"
                + " ON b.bom = m.bom"
                + " ORDER BY m.material"
            )
            sap_result = material_query(
                sap_statement,
                [
                    PRODUCT_360_CANDIDATE_LIMIT,
                    request.code,
                    request.code,
                    request.code,
                    request.code,
                ],
                _PRODUCT_360_SAP_COLUMN_NAMES,
                _PRODUCT_360_CANDIDATE_READ_ROWS,
            )
            if (
                sap_result.returned_count == 0
                and sap_result.truncated
                and sap_result.truncation_reason == "byte_limit"
            ):
                raise CatalogUnavailable(
                    "Product 360 root row exceeded payload byte limit"
                )

            entries: dict[
                int, tuple[MaterialCandidate, dict[str, Any]]
            ] = {}

            def add_entry(
                values: Mapping[str, Any], matched_field: str
            ) -> None:
                material_key = _cell_int(
                    values.get("material"), default=-1
                )
                candidate = _product_360_candidate(values, matched_field)
                existing = entries.get(material_key)
                if existing is None or _PRODUCT_360_FIELD_PRECEDENCE[
                    matched_field
                ] < _PRODUCT_360_FIELD_PRECEDENCE[
                    existing[0].matched_field
                ]:
                    entries[material_key] = (candidate, dict(values))

            for values in _product_360_row_dicts(
                direct_result.columns, direct_result.rows
            ):
                matched_field = (
                    "code"
                    if _product_360_matches(values.get("code"), request.code)
                    else "extcode"
                )
                add_entry(values, matched_field)

            for values in _product_360_row_dicts(
                sap_result.columns, sap_result.rows
            ):
                matched_field = (
                    "custom_sapdescription1"
                    if _product_360_matches(
                        values.get("custom_sapdescription1"), request.code
                    )
                    else "customer_extcode"
                )
                add_entry(values, matched_field)

            ordered_keys = sorted(entries)
            candidates = [entries[key][0] for key in ordered_keys]
            candidates_truncated = (
                direct_result.truncated
                or sap_result.truncated
                or len(candidates) > PRODUCT_360_MAX_CANDIDATES
            )
            if len(candidates) > PRODUCT_360_MAX_CANDIDATES:
                candidates = candidates[:PRODUCT_360_MAX_CANDIDATES]
            if len(candidates) == 1 and not candidates_truncated:
                resolved_values = entries[ordered_keys[0]][1]

        if (
            len(candidates) != 1
            or resolved_values is None
            or candidates_truncated
        ):
            return assemble_product_360(
                request=request,
                candidates=candidates,
                candidates_truncated=candidates_truncated,
                material=None,
            )

        material = _product_360_material_record(resolved_values)
        spec_ids: list[int] = []
        layout_roles: dict[int, list[str]] = {}
        _product_360_collect_spec_ids(resolved_values, spec_ids)
        _product_360_collect_layout_roles(
            resolved_values,
            _PRODUCT_360_LAYOUT_FIELDS,
            layout_roles,
        )

        def run_child(
            statement: str,
            params: Sequence[Any],
            expected_columns: Sequence[str],
        ) -> BoundedQueryResult | None:
            try:
                return execute_bounded_cursor(
                    cursor,
                    statement,
                    params,
                    max_rows=request.max_children,
                    max_bytes=PRODUCT_360_CHILD_MAX_BYTES,
                    expected_columns=expected_columns,
                )
            except BoundedSqlError:
                return None

        def outcome(
            result: BoundedQueryResult | None,
            items: Sequence[Any],
        ) -> ChildFetchOutcome:
            if result is None:
                return ChildFetchOutcome(status="unavailable")
            item_tuple = tuple(items)
            return ChildFetchOutcome(
                status="available" if item_tuple else "empty",
                items=item_tuple,
                truncated=result.truncated,
                truncation_reason=result.truncation_reason,
                narrow_by=("max_children",) if result.truncated else (),
            )

        def fetch_packaging(
            _material: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            statement = (
                "SELECT TOP (?) "
                + _PRODUCT_360_PACKAGING_COLUMNS
                + " FROM dbo.proc_packagingl AS pl WITH (NOLOCK)"
                + " LEFT JOIN dbo.proc_materials AS pm WITH (NOLOCK)"
                + " ON pm.material = pl.packaging"
                + " WHERE pl.parent = ?"
                + _PRODUCT_360_PACKAGING_ORDER
            )
            result = run_child(
                statement,
                [request.max_children + 1, material.material],
                _PRODUCT_360_PACKAGING_COLUMN_NAMES,
            )
            if result is None:
                return ChildFetchOutcome(status="unavailable")
            return outcome(
                result,
                [_packaging_line(row) for row in result.rows],
            )

        def fetch_customer_overrides(
            _material: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            statement = (
                "SELECT TOP (?) "
                + _PRODUCT_360_OVERRIDE_COLUMNS
                + " FROM dbo.proc_materialc AS mc WITH (NOLOCK)"
                + " LEFT JOIN dbo.base_companies AS bc WITH (NOLOCK)"
                + " ON bc.company = mc.customer"
                + " WHERE mc.material = ?"
            )
            params: list[Any] = [
                request.max_children + 1,
                material.material,
            ]
            if request.customer_id is not None:
                statement += " AND mc.customer = ?"
                params.append(request.customer_id)
            statement += " ORDER BY mc.customer, mc.id"
            result = run_child(
                statement, params, _PRODUCT_360_OVERRIDE_COLUMN_NAMES
            )
            if result is None:
                return ChildFetchOutcome(status="unavailable")
            records: list[CustomerOverrideRecord] = []
            for values in _product_360_row_dicts(
                result.columns, result.rows
            ):
                _product_360_collect_spec_ids(values, spec_ids)
                _product_360_collect_layout_roles(
                    values,
                    _PRODUCT_360_CUSTOMER_LAYOUT_FIELDS,
                    layout_roles,
                )
                records.append(
                    CustomerOverrideRecord(
                        record_id=_optional_cell_int(values.get("id")),
                        material=_optional_cell_int(
                            values.get("material")
                        ),
                        customer=_optional_cell_int(
                            values.get("customer")
                        ),
                        customer_code=_optional_cell_text(
                            values.get("customer_code")
                        ),
                        customer_name=_optional_cell_text(
                            values.get("customer_name")
                        ),
                        name=_optional_cell_text(values.get("name")),
                        active=_product_360_optional_bool(
                            values.get("active")
                        ),
                        custom_sapdescription1=_optional_cell_text(
                            values.get("custom_sapdescription1")
                        ),
                        item_content_spec=_optional_cell_int(
                            values.get("itcontentspecs")
                        ),
                        pack_content_spec=_optional_cell_int(
                            values.get("pkcontentspecs")
                        ),
                        layout_id=_optional_cell_int(
                            values.get("itlayout")
                        ),
                        bom=_optional_cell_int(values.get("bom")),
                    )
                )
            return outcome(result, records)

        def fetch_content_specs(
            _material: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            ids = sorted(spec_ids)
            if not ids:
                return ChildFetchOutcome(status="empty")

            def build(placeholders: str) -> str:
                return (
                    "SELECT TOP (?) "
                    + _PRODUCT_360_SPEC_COLUMNS
                    + " FROM dbo.proc_contentspecs AS cs WITH (NOLOCK)"
                    + f" WHERE cs.contentspec IN ({placeholders})"
                    + " ORDER BY cs.contentspec"
                )

            try:
                result = _product_360_query_by_ids(
                    cursor,
                    build,
                    ids,
                    expected_columns=_PRODUCT_360_SPEC_COLUMN_NAMES,
                    max_rows=request.max_children,
                    max_bytes=PRODUCT_360_CHILD_MAX_BYTES,
                )
            except BoundedSqlError:
                return ChildFetchOutcome(status="unavailable")
            records: list[ContentSpecRecord] = []
            for values in _product_360_row_dicts(
                result.columns, result.rows
            ):
                records.append(
                    ContentSpecRecord(
                        contentspec=_optional_cell_int(
                            values.get("contentspec")
                        ),
                        code=_optional_cell_text(values.get("code")),
                        name=_optional_cell_text(values.get("name")),
                        active=_product_360_optional_bool(
                            values.get("active")
                        ),
                        nominal_min=_optional_cell_text(
                            values.get("nominalmin")
                        ),
                        nominal_max=_optional_cell_text(
                            values.get("nominalmax")
                        ),
                        nominal_fix=_optional_cell_text(
                            values.get("nominalfix")
                        ),
                        unit=_optional_cell_text(values.get("nomunit")),
                        count_min=_optional_cell_int(
                            values.get("cntmin")
                        ),
                        count_max=_optional_cell_int(
                            values.get("cntmax")
                        ),
                        tare=_optional_cell_text(values.get("tare")),
                    )
                )
            return outcome(result, records)

        def fetch_layouts(
            _material: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            ids = sorted(layout_roles)
            if not ids:
                return ChildFetchOutcome(status="empty")

            def build(placeholders: str) -> str:
                return (
                    "SELECT TOP (?) "
                    + _PRODUCT_360_LAYOUT_COLUMNS
                    + " FROM dbo.proc_layouts AS l WITH (NOLOCK)"
                    + f" WHERE l.layout IN ({placeholders})"
                    + " ORDER BY l.layout"
                )

            try:
                result = _product_360_query_by_ids(
                    cursor,
                    build,
                    ids,
                    expected_columns=_PRODUCT_360_LAYOUT_COLUMN_NAMES,
                    max_rows=request.max_children,
                    max_bytes=PRODUCT_360_CHILD_MAX_BYTES,
                )
            except BoundedSqlError:
                return ChildFetchOutcome(status="unavailable")
            records: list[LayoutSummaryRecord] = []
            for values in _product_360_row_dicts(
                result.columns, result.rows
            ):
                layout_id = _optional_cell_int(values.get("layout"))
                roles = (
                    layout_roles.get(layout_id, ())
                    if layout_id is not None
                    else ()
                )
                records.append(
                    LayoutSummaryRecord(
                        layout=layout_id,
                        code=_optional_cell_text(values.get("code")),
                        name=_optional_cell_text(values.get("name")),
                        active=_product_360_optional_bool(
                            values.get("active")
                        ),
                        media_type=_optional_cell_int(
                            values.get("mediatype")
                        ),
                        role=(
                            ",".join(dict.fromkeys(roles))
                            if roles
                            else None
                        ),
                    )
                )
            return outcome(result, records)

        return assemble_product_360(
            request=request,
            candidates=candidates,
            material=material,
            fetch_packaging=fetch_packaging,
            fetch_customer_overrides=fetch_customer_overrides,
            fetch_content_specs=fetch_content_specs,
            fetch_layouts=fetch_layouts,
        )

    def order_lookup(
        self, request: OrderLookupRequest
    ) -> tuple[list[OrderRecord], bool]:
        """Page order rows with optional bounded order lines."""
        clauses: list[str] = []
        params: list[Any] = []
        if request.active_only:
            clauses.append("o.active = 1")
        if request.order is not None:
            clauses.append("o.[order] = ?")
            params.append(request.order)
        if request.code is not None:
            clauses.append("(o.code = ? OR o.extcode = ?)")
            params.extend((request.code, request.code))
        if request.query is not None:
            pattern = f"%{escape_like(request.query)}%"
            clauses.append(
                "(o.code LIKE ? ESCAPE '\\' OR o.name LIKE ? ESCAPE '\\'"
                " OR o.extcode LIKE ? ESCAPE '\\')"
            )
            params.extend((pattern, pattern, pattern))
        if request.material is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM dbo.proc_orderl AS ol"
                " WHERE ol.[order] = o.[order] AND ol.material = ?)"
            )
            params.append(request.material)
        if request.material_code is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM dbo.proc_orderl AS ol"
                " INNER JOIN dbo.proc_materials AS pm ON pm.material = ol.material"
                " WHERE ol.[order] = o.[order]"
                " AND (pm.code = ? OR pm.extcode = ?))"
            )
            params.extend((request.material_code, request.material_code))
        offset = (request.page - 1) * request.page_size
        params.extend((offset, request.page_size + 1))
        statement = _ORDER_SELECT + _where_clause(clauses) + _ORDER_SORT

        def action(cursor: Any) -> tuple[list[OrderRecord], bool]:
            cursor.execute(statement, params)
            rows = cursor.fetchmany(request.page_size + 1)
            has_more = len(rows) > request.page_size
            selected = rows[: request.page_size]
            records = [_order_record(row) for row in selected]
            if request.include_lines and records:
                line_map = _fetch_order_lines(
                    cursor, [record.order for record in records]
                )
                attached: list[OrderRecord] = []
                for record in records:
                    lines, truncated = line_map.get(record.order, ((), False))
                    attached.append(
                        replace(record, lines=lines, lines_truncated=truncated)
                    )
                records = attached
            return records, has_more

        return self._read(action)

    def lot_lookup(
        self, request: LotLookupRequest
    ) -> tuple[list[LotRecord], bool]:
        """Page lot rows, newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if request.active_only:
            clauses.append("l.active = 1")
        if request.lot is not None:
            clauses.append("l.lot = ?")
            params.append(request.lot)
        if request.code is not None:
            clauses.append("(l.code = ? OR l.extcode = ?)")
            params.extend((request.code, request.code))
        if request.query is not None:
            pattern = f"%{escape_like(request.query)}%"
            clauses.append(
                "(l.code LIKE ? ESCAPE '\\' OR l.name LIKE ? ESCAPE '\\'"
                " OR l.extcode LIKE ? ESCAPE '\\' OR l.cus_ncert LIKE ? ESCAPE '\\')"
            )
            params.extend((pattern, pattern, pattern, pattern))
        offset = (request.page - 1) * request.page_size
        params.extend((offset, request.page_size + 1))
        statement = _LOT_SELECT + _where_clause(clauses) + _LOT_ORDER

        def action(cursor: Any) -> tuple[list[LotRecord], bool]:
            cursor.execute(statement, params)
            rows = cursor.fetchmany(request.page_size + 1)
            has_more = len(rows) > request.page_size
            selected = rows[: request.page_size]
            return [_lot_record(row) for row in selected], has_more

        return self._read(action)

    def lots_by_ids(self, lot_ids: Sequence[int]) -> list[LotRecord]:
        """Fetch matching lot master rows for unique positive lot ids."""
        ids = _unique_positive_ids(lot_ids)
        if not ids:
            return []

        def action(cursor: Any) -> list[LotRecord]:
            records: list[LotRecord] = []
            for chunk in _chunks(ids, _LOOKUP_CHUNK_SIZE):
                placeholders = ", ".join("?" for _ in chunk)
                cursor.execute(
                    _LOT_SELECT
                    + f" WHERE l.lot IN ({placeholders})"
                    + " ORDER BY l.lot",
                    chunk,
                )
                records.extend(_lot_record(row) for row in cursor.fetchall())
            return records

        return self._read(action)

    def orders_by_source_lots(
        self, lot_ids: Sequence[int]
    ) -> list[dict[str, Any]]:
        """Fetch bounded order lines for unique positive source lot ids."""
        ids = _unique_positive_ids(lot_ids)
        if not ids:
            return []

        def action(cursor: Any) -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for chunk in _chunks(ids, _LOOKUP_CHUNK_SIZE):
                limit = MAX_ORDER_LINE_ROWS + 1 - len(rows)
                if limit < 1:
                    raise OrderLineLimitError()
                placeholders = ", ".join("?" for _ in chunk)
                cursor.execute(
                    _source_lot_orders_select(limit)
                    + f" WHERE ol.sourcelot IN ({placeholders})"
                    + _SOURCE_LOT_ORDERS_ORDER,
                    chunk,
                )
                for row in cursor.fetchmany(limit):
                    rows.append(
                        {
                            "sourcelot": _json_value(row[0]),
                            "order": _json_value(row[1]),
                            "order_code": _json_value(row[2]),
                            "amount": _json_value(row[3]),
                            "curamount": _json_value(row[4]),
                            "pndamount": _json_value(row[5]),
                        }
                    )
                if len(rows) > MAX_ORDER_LINE_ROWS:
                    raise OrderLineLimitError()
            return rows

        return self._read(action)

    def device_inventory_available(self) -> bool:
        """True only when historical device inventory reads are opted in."""
        return devices_allowed()

    def device_inventory(
        self, request: DeviceInventoryRequest
    ) -> tuple[list[DeviceRecord], bool]:
        """Read one bounded keyset page of passive device configuration."""
        if not isinstance(request, DeviceInventoryRequest):
            raise ValueError("request must be a DeviceInventoryRequest")
        request = parse_device_request(
            query=request.query,
            device_id=request.device_id,
            include_inactive=request.include_inactive,
            after_id=request.after_id,
            max_rows=request.max_rows,
        )
        if not devices_allowed():
            raise DevicesDisabled(
                "Device inventory is disabled; set INNOVA_DEVICES=1 to "
                "enable the bounded historical base_devices read."
            )
        clauses = ["d.device > ?"]
        params: list[Any] = [request.after_id]
        if request.device_id is not None:
            clauses.append("d.device = ?")
            params.append(request.device_id)
        if not request.include_inactive:
            clauses.append("d.active = 1")
        if request.query is not None:
            clauses.append("CHARINDEX(?, d.name) > 0")
            params.append(request.query)
        limit = request.max_rows + 1
        params = [limit, *params]
        statement = (
            _DEVICES_SELECT + _where_clause(clauses) + _DEVICES_ORDER
        )

        def action(cursor: Any) -> tuple[list[DeviceRecord], bool]:
            cursor.execute(statement, params)
            rows = cursor.fetchmany(limit)
            has_more = len(rows) > request.max_rows
            selected = rows[: request.max_rows]
            return [_device_record(row) for row in selected], has_more

        return self._read(action)

    def device_status_available(self) -> bool:
        """True only when historical device evidence reads are opted in."""
        return devices_allowed()

    def device_status(self, device_id: int) -> dict[str, Any] | None:
        """Read allowlisted historical evidence for one device id."""
        if (
            isinstance(device_id, bool)
            or not isinstance(device_id, int)
            or not 1 <= device_id <= SQL_INT_MAX
        ):
            raise DeviceStatusError(
                "invalid_device_id", "device_id must be a positive SQL int"
            )
        if not devices_allowed():
            raise DeviceStatusError(
                "source_unavailable",
                "Device status is disabled; set INNOVA_DEVICES=1 to enable "
                "the bounded historical read.",
            )
        return self._read(
            lambda cursor: read_device_status(cursor, device_id)
        )

    def shift_schedule(self) -> dict[str, Any]:
        """Read bounded historical shift and day-profile configuration metadata."""
        if not shifts.shifts_read_allowed():
            raise CatalogUnavailable(
                "Shift schedule reads require INNOVA_SHIFTS opt-in"
            )
        return self._read(shifts.fetch_shift_schedule_raw)

    def sap_packing_available(self) -> bool:
        """True only when historical SAP packing reads are opted in."""
        return sap_packing_allowed()

    def sap_packing_records(
        self,
        start: datetime,
        end: datetime,
        max_rows: int,
    ) -> tuple[tuple[PackingIntegrationRecord, ...], bool]:
        """Read bounded indexed SAP packing integration evidence."""
        if not sap_packing_allowed():
            raise CatalogUnavailable(
                "SAP packing integration reads require INNOVA_SAP_PACKING opt-in"
            )
        validate_sap_packing_read(start, end, max_rows)
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string, readonly=True, timeout=CONNECTION_TIMEOUT
            )
            connection.timeout = QUERY_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                return read_sap_packing_records(
                    cursor, start, end, max_rows
                )
        except pyodbc.Error as exc:
            operational = getattr(pyodbc, "OperationalError", None)
            detail = " ".join(
                str(arg) for arg in getattr(exc, "args", ())
            ).lower()
            if (
                operational is not None
                and isinstance(exc, operational)
                and (
                    "hyt00" in detail
                    or "timeout" in detail
                    or "timed out" in detail
                )
            ):
                raise TimeoutError(
                    "SAP packing integration read timed out"
                ) from None
            # Deliberately drops the message: it can echo the server or SQL.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def system_log_errors_available(self) -> bool:
        """True only when historical system log reads are opted in."""
        return pivot_diagnostics.system_logs_allowed()

    def system_log_errors(
        self,
        start: datetime,
        end: datetime,
        max_rows: int,
        *,
        logtype: str = "all",
        obj_contains: str | None = None,
    ) -> tuple[list[SystemLogRecord], bool]:
        """Read bounded historical ``dbo.base_log`` rows in an ``id`` window.

        Requires the explicit ``INNOVA_SYSTEM_LOGS`` opt-in. Uses an
        ``O(log N)`` clustered-PK ``id`` bound search so no full-table
        ``regtime`` scan runs. Selects only
        ``id, regtime, logtype, application, obj, message, info`` and never
        selects ``computer`` or ``username``.
        """
        if not self.system_log_errors_available():
            raise SourceUnavailable(
                "System log reads require INNOVA_SYSTEM_LOGS opt-in"
            )
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            raise pivot_diagnostics.PivotDiagnosticsQueryError(
                "invalid_window", "start and end must be datetimes"
            )
        parsed_start = _plant_naive(_plant_aware(start))
        parsed_end = _plant_naive(_plant_aware(end))
        if parsed_start >= parsed_end:
            raise pivot_diagnostics.PivotDiagnosticsQueryError(
                "invalid_window", "start must be earlier than end"
            )
        if parsed_end - parsed_start > pivot_diagnostics.MAX_WINDOW:
            raise pivot_diagnostics.PivotDiagnosticsQueryError(
                "invalid_window", "search window must not exceed 6 hours"
            )
        if (
            isinstance(max_rows, bool)
            or not isinstance(max_rows, int)
            or not 1 <= max_rows <= pivot_diagnostics.MAX_ERROR_ROWS
        ):
            raise pivot_diagnostics.PivotDiagnosticsQueryError(
                "invalid_limit",
                "max_rows must be an integer between 1 and"
                f" {pivot_diagnostics.MAX_ERROR_ROWS}",
            )
        if (
            not isinstance(logtype, str)
            or logtype not in pivot_diagnostics.SYSTEM_LOG_TYPES
        ):
            raise pivot_diagnostics.PivotDiagnosticsQueryError(
                "invalid_logtype", "logtype is not allowlisted"
            )
        normalized_obj: str | None = None
        if obj_contains is not None:
            if not isinstance(obj_contains, str):
                raise pivot_diagnostics.PivotDiagnosticsQueryError(
                    "invalid_obj_contains",
                    "obj_contains must be None or a non-empty string",
                )
            stripped = obj_contains.strip()
            if not stripped or len(stripped) > 120:
                raise pivot_diagnostics.PivotDiagnosticsQueryError(
                    "invalid_obj_contains",
                    "obj_contains must be 1-120 characters",
                )
            normalized_obj = stripped

        # ponytail: fixed 4x scan lookahead capped at 500; adjust only with measured query evidence
        scan_limit = min(max(max_rows * 4, max_rows + 1), 500)
        logtype_value = pivot_diagnostics.logtype_code(logtype)
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string,
                readonly=True,
                timeout=CONNECTION_TIMEOUT,
            )
            connection.timeout = SYSTEM_LOG_ERRORS_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                bounds = find_regtime_id_bounds(
                    cursor, "dbo.base_log", parsed_start, parsed_end
                )
                if bounds is None:
                    return [], False
                lower_id, upper_id = bounds
                statement = (
                    "SELECT TOP (?) id, regtime, logtype, application, obj,"
                    " message, info FROM dbo.base_log WITH (NOLOCK)"
                    " WHERE id BETWEEN ? AND ?"
                    " AND regtime >= ? AND regtime < ?"
                )
                params: list[Any] = [
                    scan_limit + 1,
                    lower_id,
                    upper_id,
                    parsed_start,
                    parsed_end,
                ]
                if logtype_value is not None:
                    statement += " AND logtype = ?"
                    params.append(logtype_value)
                if normalized_obj is not None:
                    statement += " AND obj LIKE ? ESCAPE '\\'"
                    params.append(f"%{escape_like(normalized_obj)}%")
                statement += " ORDER BY id DESC"
                cursor.execute(statement, params)
                fetchmany = getattr(cursor, "fetchmany", None)
                if callable(fetchmany):
                    rows = list(fetchmany(scan_limit + 1))
                else:
                    rows = list(cursor.fetchall())[: scan_limit + 1]
                truncated = len(rows) > scan_limit
                rows = rows[:scan_limit]
                return [
                    _system_log_record(row) for row in rows
                ], truncated
        except pyodbc.Error as exc:
            operational = getattr(pyodbc, "OperationalError", None)
            detail = " ".join(
                str(arg) for arg in getattr(exc, "args", ())
            ).lower()
            if (
                operational is not None
                and isinstance(exc, operational)
                and (
                    "hyt00" in detail
                    or "timeout" in detail
                    or "timed out" in detail
                )
            ):
                raise TimeoutError("System log read timed out") from None
            # Deliberately drops the message: it can echo the server or SQL.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

    def scale_events_available(self) -> bool:
        """True only when historical scale log reads are locally opted in."""
        return scale_logs_allowed()

    def scale_events(
        self,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> tuple[ScaleEvent, ...]:
        """Read bounded historical scale script-error evidence.

        Requires the explicit ``INNOVA_SCALE_LOGS`` opt-in. Returns only safe
        typed evidence: ``event_ref`` from ``base_log.id``, plant-local time,
        unknown asset, and an allowlisted evidence code. Raw message and info
        text are never selected or returned.
        """
        if not scale_logs_allowed():
            raise ScaleLogsDisabled(
                "Scale logs are disabled; set INNOVA_SCALE_LOGS=1 to enable "
                "the bounded historical base_log read."
            )
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            raise ValueError("start and end must be datetimes")
        if start >= end:
            raise ValueError("start must be earlier than end")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_SCALE_EVENT_LIMIT
        ):
            raise ValueError(
                f"limit must be an integer between 1 and {MAX_SCALE_EVENT_LIMIT}"
            )
        start_naive = _plant_naive(start)
        end_naive = _plant_naive(end)

        def action(cursor: Any) -> tuple[ScaleEvent, ...]:
            bounds = find_regtime_id_bounds(
                cursor, "dbo.base_log", start_naive, end_naive
            )
            if bounds is None:
                return ()
            lower_id, upper_id = bounds
            cursor.execute(
                _SCALE_EVENTS_STATEMENT,
                [limit, lower_id, upper_id, start_naive, end_naive],
            )
            rows = cursor.fetchmany(limit)
            events: list[ScaleEvent] = []
            for row in rows:
                raw_evidence = row[2] if len(row) > 2 else None
                evidence_code = (
                    raw_evidence
                    if isinstance(raw_evidence, str)
                    and raw_evidence in SAFE_EVIDENCE_CODES
                    else None
                )
                events.append(
                    ScaleEvent(
                        time=_plant_aware(row[1]),
                        event_ref="" if row[0] is None else str(row[0]),
                        message=SCRIPTING_ERROR_MESSAGE,
                        asset_code=None,
                        evidence_code=evidence_code,
                    )
                )
            return tuple(events)

        return self._read(action)

    def scale_context(
        self, event_id: int, lookback_hours: int
    ) -> dict[str, Any] | None:
        """Read bounded historical context for one scale script error."""
        event_id, lookback_hours = validate_scale_context(
            event_id, lookback_hours
        )
        if not (
            self.scale_events_available() and self.device_status_available()
        ):
            raise ScaleContextDisabled(
                "Scale context is disabled; set INNOVA_SCALE_LOGS=1 and "
                "INNOVA_DEVICES=1 to enable the bounded historical read."
            )
        return self._read(
            lambda cursor: read_scale_context(
                cursor, event_id, lookback_hours
            )
        )

    def integration_logs_available(self) -> bool:
        """True only when historical integration log reads are opted in."""
        return observability.integration_logs_allowed()

    def integration_errors(
        self, request: IntegrationErrorsRequest
    ) -> dict[str, Any]:
        """Read bounded integration log rows in an indexed ``id`` window.

        Requires the explicit ``INNOVA_INTEGRATION_LOGS`` opt-in. Each
        requested sub-source starts with ``find_regtime_id_bounds`` so no
        full-table ``regtime`` scan runs. Payload, response body, query
        parameters and raw internal columns are never selected.
        """
        if not self.integration_logs_available():
            raise SourceUnavailable(
                "Integration log reads require INNOVA_INTEGRATION_LOGS opt-in"
            )
        if not isinstance(request, IntegrationErrorsRequest):
            raise ObservabilityQueryError(
                "invalid_request",
                "request must be an IntegrationErrorsRequest",
            )
        parsed_start = _plant_naive(_plant_aware(request.start))
        parsed_end = _plant_naive(_plant_aware(request.end))
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None

        ws_summary: list[WsStagingSummaryRow] = []
        ws_records: list[WsStagingRecord] = []
        import_records: list[ImportLogRecord] = []
        export_records: list[ExportLogRecord] = []
        truncated = False
        try:
            connection = pyodbc.connect(
                self._connection_string,
                readonly=True,
                timeout=CONNECTION_TIMEOUT,
            )
            connection.timeout = OBSERVABILITY_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                if request.source in ("all", "ws_staging"):
                    bounds = find_regtime_id_bounds(
                        cursor,
                        "dbo.itgr_wsstaging",
                        parsed_start,
                        parsed_end,
                    )
                    if bounds is not None:
                        lower_id, upper_id = bounds
                        summary_statement = _WS_SUMMARY_STATEMENT
                        summary_params: list[Any] = [
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.export_type is not None:
                            summary_statement += " AND exporttype = ?"
                            summary_params.append(request.export_type)
                        summary_statement += (
                            " GROUP BY exporttype, status,"
                            " LEFT(responsestatus, 64)"
                        )
                        cursor.execute(
                            summary_statement, summary_params
                        )
                        ws_summary = [
                            _ws_summary_record(row)
                            for row in _fetch_all_rows(cursor)
                        ]

                        top_limit = request.max_rows + 1
                        event_statement = _WS_EVENT_STATEMENT
                        event_params: list[Any] = [
                            top_limit,
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.export_type is not None:
                            event_statement += " AND exporttype = ?"
                            event_params.append(request.export_type)
                        if request.only_failures:
                            event_statement += _WS_FAILED_PREDICATE
                        event_statement += " ORDER BY id DESC"
                        cursor.execute(event_statement, event_params)
                        rows = _fetch_bounded_rows(cursor, top_limit)
                        if len(rows) > request.max_rows:
                            truncated = True
                        ws_records = [
                            _ws_staging_record(row)
                            for row in rows[: request.max_rows]
                        ]

                if request.source in ("all", "import_logs"):
                    bounds = find_regtime_id_bounds(
                        cursor,
                        "dbo.itgr_importlogs",
                        parsed_start,
                        parsed_end,
                    )
                    if bounds is not None:
                        lower_id, upper_id = bounds
                        top_limit = request.max_rows + 1
                        statement = _IMPORT_LOG_STATEMENT
                        params: list[Any] = [
                            top_limit,
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.handler_id is not None:
                            statement += " AND importhandler = ?"
                            params.append(request.handler_id)
                        statement += " ORDER BY id DESC"
                        cursor.execute(statement, params)
                        rows = _fetch_bounded_rows(cursor, top_limit)
                        if len(rows) > request.max_rows:
                            truncated = True
                        import_records = [
                            _import_log_record(row)
                            for row in rows[: request.max_rows]
                        ]

                if request.source in ("all", "export_logs"):
                    bounds = find_regtime_id_bounds(
                        cursor,
                        "dbo.itgr_exportlogs",
                        parsed_start,
                        parsed_end,
                    )
                    if bounds is not None:
                        lower_id, upper_id = bounds
                        top_limit = request.max_rows + 1
                        statement = _EXPORT_LOG_STATEMENT
                        params: list[Any] = [
                            top_limit,
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.handler_id is not None:
                            statement += " AND exporthandler = ?"
                            params.append(request.handler_id)
                        statement += " ORDER BY id DESC"
                        cursor.execute(statement, params)
                        rows = _fetch_bounded_rows(cursor, top_limit)
                        if len(rows) > request.max_rows:
                            truncated = True
                        export_records = [
                            _export_log_record(row)
                            for row in rows[: request.max_rows]
                        ]
        except pyodbc.Error as exc:
            _raise_redacted_observability_error(
                pyodbc, exc, "Integration log read timed out"
            )
        return {
            "ws_summary": ws_summary,
            "ws_records": ws_records,
            "import_records": import_records,
            "export_records": export_records,
            "truncated": truncated,
        }

    def alarm_logs_available(self) -> bool:
        """True only when historical device alarm log reads are opted in."""
        return observability.alarm_logs_allowed()

    def device_alarm_errors(
        self, request: DeviceAlarmErrorsRequest
    ) -> dict[str, Any]:
        """Read bounded alarm and device log rows in indexed ``id`` windows.

        Requires the explicit ``INNOVA_ALARM_LOGS`` opt-in. Raw alarm state
        descriptions, parameter values, comments, device log info and
        device addresses are never selected.
        """
        if not self.alarm_logs_available():
            raise SourceUnavailable(
                "Device alarm log reads require INNOVA_ALARM_LOGS opt-in"
            )
        if not isinstance(request, DeviceAlarmErrorsRequest):
            raise ObservabilityQueryError(
                "invalid_request",
                "request must be a DeviceAlarmErrorsRequest",
            )
        parsed_start = _plant_naive(_plant_aware(request.start))
        parsed_end = _plant_naive(_plant_aware(request.end))
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None

        alarm_records: list[AlarmEventRecord] = []
        device_records: list[DeviceLogRecord] = []
        truncated = False
        # ponytail: fixed 4x scan lookahead capped at 500; adjust only with measured query evidence
        scan_limit = min(
            max(request.max_rows * 4, request.max_rows + 1), 500
        )
        try:
            connection = pyodbc.connect(
                self._connection_string,
                readonly=True,
                timeout=CONNECTION_TIMEOUT,
            )
            connection.timeout = OBSERVABILITY_TIMEOUT
            with _managed_connection(connection):
                cursor = connection.cursor()
                if request.source in ("all", "alarms"):
                    bounds = find_regtime_id_bounds(
                        cursor,
                        "dbo.base_alarmevents",
                        parsed_start,
                        parsed_end,
                    )
                    if bounds is not None:
                        lower_id, upper_id = bounds
                        statement = _ALARM_EVENT_STATEMENT
                        params: list[Any] = [
                            scan_limit + 1,
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.only_active_alarms:
                            statement += " AND e.alarmon = 1"
                        if request.alarm_id is not None:
                            statement += " AND e.alarm = ?"
                            params.append(request.alarm_id)
                        statement += " ORDER BY e.id DESC"
                        cursor.execute(statement, params)
                        rows = _fetch_bounded_rows(cursor, scan_limit + 1)
                        if len(rows) > scan_limit:
                            truncated = True
                        rows = rows[:scan_limit]
                        alarm_records = [
                            _alarm_event_record(row) for row in rows
                        ]

                if request.source in ("all", "device_log"):
                    bounds = find_regtime_id_bounds(
                        cursor,
                        "dbo.base_devicelog",
                        parsed_start,
                        parsed_end,
                    )
                    if bounds is not None:
                        lower_id, upper_id = bounds
                        statement = _DEVICE_LOG_STATEMENT
                        params = [
                            scan_limit + 1,
                            lower_id,
                            upper_id,
                            parsed_start,
                            parsed_end,
                        ]
                        if request.device_id is not None:
                            statement += " AND l.device = ?"
                            params.append(request.device_id)
                        statement += " ORDER BY l.id DESC"
                        cursor.execute(statement, params)
                        rows = _fetch_bounded_rows(cursor, scan_limit + 1)
                        if len(rows) > scan_limit:
                            truncated = True
                        rows = rows[:scan_limit]
                        device_records = [
                            _device_log_record(row) for row in rows
                        ]
        except pyodbc.Error as exc:
            _raise_redacted_observability_error(
                pyodbc, exc, "Device alarm log read timed out"
            )
        return {
            "alarm_records": alarm_records,
            "device_records": device_records,
            "truncated": truncated,
        }

    def execute_approved_report(
        self, prepared: report_runner.PreparedReportRun
    ) -> BoundedQueryResult:
        """Run one prepared approved report variant with strict containment."""
        if not isinstance(prepared, report_runner.PreparedReportRun):
            raise ValueError("prepared must be a PreparedReportRun")
        try:
            import pyodbc
        except ImportError:
            raise CatalogUnavailable("pyodbc is not installed") from None
        try:
            connection = pyodbc.connect(
                self._connection_string,
                readonly=True,
                timeout=CONNECTION_TIMEOUT,
            )
            connection.timeout = prepared.spec.query_timeout_seconds
            with _managed_connection(connection):
                cursor = connection.cursor()
                return execute_bounded_cursor(
                    cursor,
                    prepared.sql,
                    prepared.params,
                    max_rows=prepared.request.max_rows,
                    max_bytes=prepared.spec.max_payload_bytes,
                    expected_columns=prepared.spec.approved_output_columns,
                )
        except BoundedSqlError as exc:
            if exc.code == "schema_mismatch":
                raise report_runner.ReportRunnerError(
                    "schema_mismatch",
                    "query columns do not match the approved report schema",
                ) from None
            raise CatalogUnavailable(
                f"Innova report query failed ({exc.code})"
            ) from None
        except pyodbc.Error as exc:
            # Deliberately drops the message: it can echo the server or SQL.
            raise CatalogUnavailable(
                f"Innova catalog query failed ({type(exc).__name__})"
            ) from None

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
            with _managed_connection(connection):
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
