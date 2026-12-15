"""Fixed parameterized SQL reader for bounded SAP packing integration evidence.

The caller owns the read-only connection and supplies its cursor. Only one
fixed, index-backed query on ``dbo.proc_packs`` is executed. Raw status text,
SOAP XML, barcodes, usernames and IP addresses are never selected or returned:
a SQL CASE allowlists reason codes and Python normalizes them again.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .incidents import PLANT_TIMEZONE
from .sap_packing import (
    MAX_ROWS_LIMIT,
    MAX_WINDOW,
    PackingIntegrationRecord,
    SapPackingError,
    normalize_reason_code,
)

_SAP_PACKING_QUERY = (
    "SELECT TOP (?)"
    " p.id, p.regtime, p.station, s.name,"
    " p.lot, l.code, p.material, m.code,"
    " p.rtype, p.custom_itgrstatus,"
    " CASE"
    " WHEN p.custom_itgrstatusinfo IS NULL"
    " OR LTRIM(RTRIM(p.custom_itgrstatusinfo)) = '' THEN 'empty'"
    " WHEN LTRIM(RTRIM(p.custom_itgrstatusinfo)) = 'OK' THEN 'ok'"
    " WHEN LTRIM(RTRIM(p.custom_itgrstatusinfo)) ="
    " 'Error de programa o inconsistencia'"
    " THEN 'sap_program_or_inconsistency'"
    " WHEN LTRIM(RTRIM(p.custom_itgrstatusinfo)) LIKE 'Peso%fuera de rango%'"
    " THEN 'weight_out_of_range'"
    " WHEN LTRIM(RTRIM(p.custom_itgrstatusinfo))"
    " LIKE '%unidades no corresponden a caja%' THEN 'units_mismatch'"
    " ELSE 'other_sap_rejection'"
    " END"
    " FROM dbo.proc_packs AS p"
    " LEFT JOIN dbo.proc_stations AS s ON s.station = p.station"
    " LEFT JOIN dbo.proc_lots AS l ON l.lot = p.lot"
    " LEFT JOIN dbo.proc_materials AS m ON m.material = p.material"
    " WHERE p.regtime >= ? AND p.regtime < ?"
    " ORDER BY p.regtime, p.id"
)


def _plant_aware(value: Any, label: str) -> datetime:
    if not isinstance(value, datetime):
        raise SapPackingError("invalid_window", f"{label} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(PLANT_TIMEZONE)


def validate_sap_packing_read(
    start: Any, end: Any, max_rows: Any
) -> tuple[datetime, datetime, int]:
    """Validate reader arguments and return naive plant-local bounds."""
    parsed_start = _plant_aware(start, "start")
    parsed_end = _plant_aware(end, "end")
    if parsed_start >= parsed_end:
        raise SapPackingError(
            "invalid_window", "start must be earlier than end"
        )
    if parsed_end - parsed_start > MAX_WINDOW:
        raise SapPackingError(
            "invalid_window", "search window must not exceed 6 hours"
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise SapPackingError(
            "invalid_limit",
            f"max_rows must be an integer between 1 and {MAX_ROWS_LIMIT}",
        )
    return (
        parsed_start.astimezone(PLANT_TIMEZONE).replace(tzinfo=None),
        parsed_end.astimezone(PLANT_TIMEZONE).replace(tzinfo=None),
        max_rows,
    )


def _optional_int(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer or None")
    return value


def _optional_str(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string or None")
    return value


def _coerce_regtime(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("regtime must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(PLANT_TIMEZONE)


def _record_from_row(row: Any) -> PackingIntegrationRecord:
    if len(row) != 11:
        raise ValueError("packing integration row is incomplete")
    pack_id = _optional_int(row[0], "pack id")
    if pack_id is None:
        raise ValueError("packing integration row is incomplete")
    return PackingIntegrationRecord(
        pack_id=pack_id,
        regtime=_coerce_regtime(row[1]),
        station_id=_optional_int(row[2], "station id"),
        station_name=_optional_str(row[3], "station name"),
        lot_id=_optional_int(row[4], "lot id"),
        lot_code=_optional_str(row[5], "lot code"),
        material_id=_optional_int(row[6], "material id"),
        material_code=_optional_str(row[7], "material code"),
        rtype=_optional_int(row[8], "rtype"),
        itgr_status=_optional_int(row[9], "itgr status"),
        reason_code=normalize_reason_code(row[10]),
    )


def read_sap_packing_records(
    cursor: Any,
    start: datetime,
    end: datetime,
    max_rows: int,
) -> tuple[tuple[PackingIntegrationRecord, ...], bool]:
    """Read bounded indexed packing integration records and a truncation flag."""
    start_naive, end_naive, limit = validate_sap_packing_read(
        start, end, max_rows
    )
    cursor.execute(
        _SAP_PACKING_QUERY, [limit + 1, start_naive, end_naive]
    )
    fetchmany = getattr(cursor, "fetchmany", None)
    if callable(fetchmany):
        rows = list(fetchmany(limit + 1))
    else:
        rows = list(cursor.fetchall())[: limit + 1]
    truncated = len(rows) > limit
    selected = rows[:limit]
    records = tuple(_record_from_row(row) for row in selected)
    return records, truncated
