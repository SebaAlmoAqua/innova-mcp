"""Fixed parameterized SQL reader for bounded historical scale context.

The caller owns the read-only connection and supplies its cursor. Only one
exact scale controller event, prior initialization rows from the same full
object and application, and active scale/printer device candidates are read.
Raw object, application, message, info and log text never leave this module.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .device_status import SQL_INT_MAX
from .incidents import PLANT_TIMEZONE

MAX_INITIALIZATION_ROWS = 20
MAX_DEVICE_ROWS = 100
MAX_LOOKBACK_HOURS = 24
CONTROLLER_PREFIX = (
    "Marel.Mp5.OptiPack.Services.Stations.M2200TerminalController."
)
_DEVICE_TYPES = (177, 156)

_PREFIX_LEN = f"LEN('{CONTROLLER_PREFIX}')"
_OBJ_SUFFIX = (
    f"SUBSTRING(b.obj, {_PREFIX_LEN} + 1, LEN(b.obj))"
)
_TOOK_INDEX = "CHARINDEX(' took ', i.message)"
_DURATION_TEXT = (
    "SUBSTRING(i.message, 22,"
    f" CASE WHEN {_TOOK_INDEX} >= 23 THEN {_TOOK_INDEX} - 22 ELSE 1 END)"
)

_TARGET_QUERY = (
    "SELECT TOP (2) b.id, b.regtime,"
    f" TRY_CONVERT(BIGINT, {_OBJ_SUFFIX})"
    " FROM dbo.base_log AS b"
    " WHERE b.id = ?"
    " AND b.message LIKE '%ScriptingError%'"
    f" AND b.obj LIKE '{CONTROLLER_PREFIX}[1-9]%'"
    f" AND LEN(b.obj) > {_PREFIX_LEN}"
    f" AND LEN(b.obj) - {_PREFIX_LEN} <= 10"
    f" AND {_OBJ_SUFFIX} NOT LIKE '%[^0-9]%'"
)

_INITIALIZATIONS_QUERY = (
    "SELECT TOP (21) i.id, i.regtime,"
    " CASE"
    " WHEN i.message LIKE 'Initializing Empaque [1-9]% took _%'"
    f" AND {_TOOK_INDEX} >= 23"
    f" AND {_DURATION_TEXT} NOT LIKE '%[^0-9]%'"
    f" AND LEN({_DURATION_TEXT}) <= 9"
    f" THEN TRY_CONVERT(INT, {_DURATION_TEXT})"
    " ELSE NULL END"
    " FROM dbo.base_log AS i"
    " INNER JOIN dbo.base_log AS e ON e.id = ?"
    " AND e.obj = i.obj"
    " AND e.application = i.application"
    " WHERE i.id <> e.id"
    " AND i.message LIKE 'Initializing %'"
    " AND i.regtime >= ? AND i.regtime < ?"
    " ORDER BY i.regtime, i.id"
)

_DEVICES_QUERY = (
    "SELECT TOP (101) d.device, d.name, d.active, d.devicetype"
    " FROM dbo.base_devices AS d"
    " WHERE d.active = 1 AND d.devicetype IN (177, 156)"
    " ORDER BY d.device"
)


def validate_scale_context(
    event_id: Any, lookback_hours: Any
) -> tuple[int, int]:
    """Validate bounded scale context request arguments before any read."""
    if (
        isinstance(event_id, bool)
        or not isinstance(event_id, int)
        or not 1 <= event_id <= SQL_INT_MAX
    ):
        raise ValueError("event_id must be a positive SQL int")
    if (
        isinstance(lookback_hours, bool)
        or not isinstance(lookback_hours, int)
        or not 1 <= lookback_hours <= MAX_LOOKBACK_HOURS
    ):
        raise ValueError(
            "lookback_hours must be an integer between 1 and "
            f"{MAX_LOOKBACK_HOURS}"
        )
    return event_id, lookback_hours


def _positive_sql_int(value: Any, label: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= SQL_INT_MAX
    ):
        raise ValueError(f"{label} must be a positive SQL int")
    return value


def _plant_aware_time(value: Any, label: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{label} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(PLANT_TIMEZONE)


def _boolean_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError("invalid device row")


def read_scale_context(
    cursor: Any, event_id: int, lookback_hours: int
) -> dict[str, Any] | None:
    """Read bounded historical context for one exact scale script error."""
    event_id, lookback_hours = validate_scale_context(
        event_id, lookback_hours
    )
    cursor.execute(_TARGET_QUERY, [event_id])
    target_rows = cursor.fetchmany(2)
    if not target_rows:
        return None
    if len(target_rows) > 1:
        raise ValueError("duplicate scale context target rows")
    target = target_rows[0]
    if len(target) != 3:
        raise ValueError("scale context target row is incomplete")
    actual_event_id = _positive_sql_int(target[0], "event id")
    if actual_event_id != event_id:
        raise ValueError("scale context event id mismatch")
    event_time = _plant_aware_time(target[1], "event time")
    controller_id = _positive_sql_int(target[2], "controller id")

    event_naive = event_time.astimezone(PLANT_TIMEZONE).replace(tzinfo=None)
    start_naive = event_naive - timedelta(hours=lookback_hours)
    cursor.execute(
        _INITIALIZATIONS_QUERY,
        [event_id, start_naive, event_naive],
    )
    initialization_rows = cursor.fetchmany(MAX_INITIALIZATION_ROWS + 1)
    truncated = len(initialization_rows) > MAX_INITIALIZATION_ROWS
    initializations: list[dict[str, Any]] = []
    for row in initialization_rows[:MAX_INITIALIZATION_ROWS]:
        if len(row) != 3:
            raise ValueError("initialization row is incomplete")
        event_ref = _positive_sql_int(row[0], "initialization event ref")
        init_time = _plant_aware_time(row[1], "initialization time")
        init_naive = init_time.astimezone(PLANT_TIMEZONE).replace(tzinfo=None)
        if not start_naive <= init_naive < event_naive:
            continue
        station = row[2]
        if station is None:
            truncated = True
            continue
        station_number = _positive_sql_int(station, "station number")
        initializations.append(
            {
                "controller_id": controller_id,
                "time": init_time,
                "station_number": station_number,
                "event_ref": event_ref,
            }
        )

    cursor.execute(_DEVICES_QUERY)
    device_rows = cursor.fetchmany(MAX_DEVICE_ROWS + 1)
    if len(device_rows) > MAX_DEVICE_ROWS:
        truncated = True
    devices: list[dict[str, Any]] = []
    for row in device_rows[:MAX_DEVICE_ROWS]:
        if len(row) != 4:
            raise ValueError("device row is incomplete")
        device_id = _positive_sql_int(row[0], "device")
        name = row[1]
        if not isinstance(name, str):
            raise ValueError("invalid device row")
        active = _boolean_flag(row[2])
        devicetype = _positive_sql_int(row[3], "device type")
        if not active or devicetype not in _DEVICE_TYPES:
            continue
        devices.append(
            {
                "device": device_id,
                "name": name,
                "active": active,
                "devicetype": devicetype,
            }
        )

    return {
        "controller_id": controller_id,
        "event_time": event_time,
        "initializations": initializations,
        "devices": devices,
        "truncated": truncated,
    }
