"""Fixed parameterized SQL reader for passive device status evidence.

The caller owns the read-only connection and supplies its cursor. Only the
verified device master, printer snapshot and latest event fields are selected.
Printer text is allowlisted by SQL CASE and masked again here, so raw text,
event info, addresses and XML never leave this module.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .device_status import SQL_INT_MAX, DeviceStatusError

_DEVICE_STATUS_QUERY = (
    "SELECT TOP (2)"
    " d.device, d.code, d.name, d.shname, d.extcode, d.active,"
    " p.statusok,"
    " CASE"
    " WHEN LOWER(LTRIM(RTRIM(p.statustext))) = 'ok' THEN 'OK'"
    " WHEN LOWER(LTRIM(RTRIM(p.statustext))) = 'offline' THEN 'Offline'"
    " WHEN LOWER(LTRIM(RTRIM(p.statustext))) = 'online printer not responding'"
    " THEN 'Online printer not responding'"
    " WHEN LOWER(LTRIM(RTRIM(p.statustext))) = 'online, printer not responding.'"
    " THEN 'Online printer not responding'"
    " ELSE NULL"
    " END,"
    " l.id, l.regtime, l.status"
    " FROM dbo.base_devices d"
    " LEFT JOIN dbo.proc_printerstatus p ON p.device = d.device"
    " OUTER APPLY ("
    " SELECT TOP (1) e.id, e.regtime, e.status"
    " FROM dbo.base_devicelog e"
    " WHERE e.device = d.device"
    " ORDER BY e.regtime DESC, e.id DESC"
    " ) l"
    " WHERE d.device = ?"
)

_ALLOWED_PRINTER_TEXT = {
    "ok": "OK",
    "offline": "Offline",
    "online printer not responding": "Online printer not responding",
    "online, printer not responding.": "Online printer not responding",
}


def _invalid(detail: str) -> DeviceStatusError:
    return DeviceStatusError("invalid_source_payload", detail)


def _positive_sql_int(value: Any, label: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= SQL_INT_MAX
    ):
        raise _invalid(f"{label} must be a positive SQL int")
    return value


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(f"{label} must be an integer")
    return value


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(f"{label} must be a boolean")
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{label} must be a string")
    return value


def _optional_string(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _string(value, label)


def _masked_printer_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid("printer text must be a string or None")
    normalized = " ".join(value.split()).casefold()
    return _ALLOWED_PRINTER_TEXT.get(normalized)


def read_device_status(cursor: Any, device_id: int) -> dict[str, Any] | None:
    """Read one device's allowlisted historical evidence or ``None``.

    The query is fixed and parameterized. More than one returned row means the
    join produced duplicates, which is rejected instead of guessed.
    """
    if (
        isinstance(device_id, bool)
        or not isinstance(device_id, int)
        or not 1 <= device_id <= SQL_INT_MAX
    ):
        raise DeviceStatusError(
            "invalid_device_id", "device_id must be a positive SQL int"
        )
    cursor.execute(_DEVICE_STATUS_QUERY, [device_id])
    rows = cursor.fetchmany(2)
    if not rows:
        return None
    if len(rows) > 1:
        raise _invalid("duplicate device status rows")
    row = rows[0]
    if len(row) != 11:
        raise _invalid("device status row is incomplete")

    actual_id = _positive_sql_int(row[0], "device")
    if actual_id != device_id:
        raise DeviceStatusError(
            "device_identity_mismatch", "device identity mismatch"
        )
    device = {
        "device": actual_id,
        "code": _string(row[1], "code"),
        "name": _string(row[2], "name"),
        "shname": _string(row[3], "shname"),
        "extcode": _optional_string(row[4], "extcode"),
        "active": _boolean(row[5], "active"),
    }

    status_ok = row[6]
    statustext = row[7]
    if status_ok is None:
        if statustext is not None:
            raise _invalid("printer status row is incomplete")
        printer = None
    else:
        printer = {
            "statusok": _boolean(status_ok, "statusok"),
            "statustext": _masked_printer_text(statustext),
        }

    event_id = row[8]
    event_regtime = row[9]
    event_status = row[10]
    if event_id is None:
        if event_regtime is not None or event_status is not None:
            raise _invalid("event row is incomplete")
        events: list[dict[str, Any]] = []
    else:
        if event_regtime is not None and not isinstance(
            event_regtime, (datetime, str)
        ):
            raise _invalid("regtime must be a datetime, string or None")
        events = [
            {
                "id": _positive_sql_int(event_id, "event id"),
                "regtime": event_regtime,
                "status": _integer(event_status, "event status"),
            }
        ]

    return {"device": device, "printer": printer, "events": events}
