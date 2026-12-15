"""Pure device status view over historical replica evidence.

No I/O is performed here. The caller supplies a read-only adapter through
``source`` and receives a JSON-safe dictionary with safe failure codes.

Adapter contract
----------------
``source`` is ``None`` or ``callable(device_id) -> mapping | None``.
It must be read-only and is called exactly once for a valid request.

- ``None`` source means the evidence source is unavailable.
- Callable returning ``None`` means the device is not registered.
- Callable returning a mapping must contain:
  - ``device``: mapping with required ``device`` (positive SQL int matching
    the requested id), ``code``, ``name`` and ``shname`` strings; optional
    ``extcode`` string/None and ``active`` bool. Other keys are ignored.
  - optional ``printer``: None or mapping with required ``statusok`` bool and
    optional ``statustext`` string/None. Raw text is never returned.
  - optional ``events``: sequence of mappings with required positive integer
    ``id``, integer ``status`` and optional ``regtime``. ``regtime`` is a
    naive datetime, offset-aware datetime or ISO string whose naive/SQL value
    is local replica time UTC-03:00. Other event keys such as raw ``info`` are
    ignored.
- Adapter timeouts and failures may raise ``TimeoutError`` or
  ``DeviceStatusError`` with an allowlisted safe code. Other exceptions map to
  a generic safe error without exposing their message.

Limitations
-----------
Printer rows have no timestamp, so only allowlisted snapshot categories are
exposed. Event log status codes are never diagnosed. Monitor linkage is not
queried and remains unverified. No result proves live connectivity or diagnoses
cable or device faults.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

PRINTER_CATEGORIES = frozenset(
    {"ok", "offline", "online_printer_not_responding", "unknown"}
)
REPLICA_WARNING = (
    "Read-only historical replica data; verify live Innova before operational changes."
)
STALE_AFTER_SECONDS = 24 * 60 * 60
UTC_MINUS_3 = timezone(timedelta(hours=-3))
SQL_INT_MAX = 2_147_483_647

_PRINTER_TEXT_CATEGORIES = {
    "ok": "ok",
    "offline": "offline",
    "online printer not responding": "online_printer_not_responding",
    "online, printer not responding.": "online_printer_not_responding",
}
_SAFE_ERROR_MESSAGES = {
    "source_unavailable": "Device evidence source is not configured.",
    "source_timeout": "Device evidence source timed out.",
    "source_error": "Device evidence source failed safely.",
    "invalid_source_payload": "Device evidence source returned an invalid payload.",
    "device_identity_mismatch": (
        "Device evidence source returned a different device identity."
    ),
}
_WARNINGS = (
    REPLICA_WARNING,
    "Device status is historical evidence and does not prove live connectivity "
    "or diagnose cable or device faults.",
    "Printer status is an untimestamped snapshot category; event status codes "
    "are reported without diagnosis.",
)
_MONITOR_LINKAGE = {
    "available": False,
    "reason": "not queried; linkage unverified",
}


class DeviceStatusError(ValueError):
    """Typed safe rejection for invalid device status requests or adapters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


def _invalid(code: str, detail: str) -> DeviceStatusError:
    return DeviceStatusError(code, detail)


def _require_mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _invalid("invalid_source_payload", "expected a mapping")
    return value


def _require_positive_sql_int(value: Any) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= SQL_INT_MAX
    ):
        raise _invalid("invalid_source_payload", "expected a positive SQL int")
    return value


def _require_bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise _invalid("invalid_source_payload", "expected a boolean")
    return value


def _require_str(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid("invalid_source_payload", "expected a string")
    return value


def _unavailable(device_id: int, code: str) -> dict:
    safe_code = code if code in _SAFE_ERROR_MESSAGES else "source_error"
    return {
        "device_id": device_id,
        "status": "unavailable",
        "device": None,
        "printer": None,
        "events": [],
        "latest_event": None,
        "monitor_linkage": dict(_MONITOR_LINKAGE),
        "error": {"code": safe_code, "message": _SAFE_ERROR_MESSAGES[safe_code]},
        "warnings": list(_WARNINGS),
    }


def _normalize_device(payload: Mapping[str, Any], device_id: int) -> dict:
    device = _require_mapping(payload.get("device"))
    actual_id = _require_positive_sql_int(device.get("device"))
    if actual_id != device_id:
        raise _invalid("device_identity_mismatch", "device identity mismatch")
    extcode = device.get("extcode")
    if extcode is not None:
        extcode = _require_str(extcode)
    active = device.get("active")
    if "active" in device:
        active = _require_bool(active)
    else:
        active = None
    return {
        "device": actual_id,
        "code": _require_str(device.get("code")),
        "name": _require_str(device.get("name")),
        "shname": _require_str(device.get("shname")),
        "extcode": extcode,
        "active": active,
    }


def _normalize_printer(payload: Mapping[str, Any]) -> dict | None:
    printer = payload.get("printer")
    if printer is None:
        return None
    printer = _require_mapping(printer)
    status_ok = _require_bool(printer.get("statusok"))
    statustext = printer.get("statustext")
    if statustext is not None:
        statustext = _require_str(statustext)
        normalized = " ".join(statustext.split()).casefold()
        category = _PRINTER_TEXT_CATEGORIES.get(normalized, "unknown")
    else:
        category = "unknown"
    return {
        "category": category,
        "status_ok": status_ok,
        "timestamp_available": False,
        "note": (
            "Untimestamped allowlisted snapshot category; does not prove live "
            "connectivity."
        ),
    }


def _parse_regtime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise _invalid("invalid_source_payload", "invalid event timestamp")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise _invalid(
                "invalid_source_payload", "invalid event timestamp"
            ) from exc
    else:
        raise _invalid("invalid_source_payload", "invalid event timestamp")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC_MINUS_3)
    return parsed.astimezone(UTC_MINUS_3)


def _normalize_events(
    payload: Mapping[str, Any], now: datetime
) -> tuple[list[dict], dict | None]:
    raw_events = payload.get("events", ())
    if isinstance(raw_events, (str, bytes)) or not isinstance(
        raw_events, Sequence
    ):
        raise _invalid("invalid_source_payload", "events must be a sequence")
    now_utc = now.astimezone(timezone.utc)
    seen_events: dict[int, tuple[datetime | None, int]] = {}
    events: list[dict] = []
    latest_event: dict | None = None
    latest_dt: datetime | None = None
    for item in raw_events:
        item = _require_mapping(item)
        event_id = _require_positive_sql_int(item.get("id"))
        status_code = item.get("status")
        if isinstance(status_code, bool) or not isinstance(status_code, int):
            raise _invalid("invalid_source_payload", "status must be an integer")
        observed = _parse_regtime(item.get("regtime"))
        signature = (observed, status_code)
        if event_id in seen_events:
            if seen_events[event_id] != signature:
                raise _invalid(
                    "invalid_source_payload", "conflicting duplicate event id"
                )
            continue
        seen_events[event_id] = signature
        if observed is None:
            observed_at = None
            age_seconds = None
            age = "missing"
        else:
            observed_at = observed.isoformat()
            observed_utc = observed.astimezone(timezone.utc)
            age_seconds = int((now_utc - observed_utc).total_seconds())
            if observed_utc > now_utc:
                age = "future"
            elif age_seconds > STALE_AFTER_SECONDS:
                age = "old"
            else:
                age = "recent"
        event = {
            "id": event_id,
            "observed_at": observed_at,
            "age_seconds": age_seconds,
            "age": age,
            "status_code": status_code,
            "status_meaning": "unknown",
        }
        events.append(event)
        if observed is not None and (latest_dt is None or observed > latest_dt):
            latest_dt = observed
            latest_event = event
    return events, latest_event


def _validate_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise _invalid("invalid_now", "now must be a timezone-aware datetime")
    return now.astimezone(timezone.utc)


def get_device_status(source, device_id: int, *, now: datetime | None = None) -> dict:
    """Return safe historical device evidence for one positive SQL int id."""
    if (
        isinstance(device_id, bool)
        or not isinstance(device_id, int)
        or not 1 <= device_id <= SQL_INT_MAX
    ):
        raise _invalid("invalid_device_id", "device_id must be a positive SQL int")
    if source is not None and not callable(source):
        raise _invalid("invalid_source", "source must be None or callable")
    current = _validate_now(now)
    if source is None:
        return _unavailable(device_id, "source_unavailable")
    try:
        payload = source(device_id)
    except TimeoutError:
        return _unavailable(device_id, "source_timeout")
    except DeviceStatusError as exc:
        return _unavailable(device_id, exc.code)
    except Exception:
        return _unavailable(device_id, "source_error")
    if payload is None:
        return {
            "device_id": device_id,
            "status": "not_found",
            "device": None,
            "printer": None,
            "events": [],
            "latest_event": None,
            "monitor_linkage": dict(_MONITOR_LINKAGE),
            "error": None,
            "warnings": list(_WARNINGS),
        }
    try:
        payload = _require_mapping(payload)
        device = _normalize_device(payload, device_id)
        printer = _normalize_printer(payload)
        events, latest_event = _normalize_events(payload, current)
    except DeviceStatusError as exc:
        if exc.code in ("invalid_source_payload", "device_identity_mismatch"):
            return _unavailable(device_id, exc.code)
        return _unavailable(device_id, "invalid_source_payload")
    return {
        "device_id": device_id,
        "status": "found",
        "device": device,
        "printer": printer,
        "events": events,
        "latest_event": latest_event,
        "monitor_linkage": dict(_MONITOR_LINKAGE),
        "error": None,
        "warnings": list(_WARNINGS),
    }
