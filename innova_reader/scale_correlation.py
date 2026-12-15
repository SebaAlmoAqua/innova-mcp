"""Pure historical scale correlation domain logic.

No database, network, filesystem, or device probing lives here. Callers supply
typed initialization and device evidence; this module correlates them without
equating controller identifiers to device identifiers, exposing raw text, or
asserting a specific box, successful print, cable fault, or root cause.

Correlation contract
--------------------
``correlate_scale`` accepts a positive controller identifier or ``None``, an
aware event datetime, initialization mappings and device mappings. It returns
a JSON-safe dictionary with only typed identifiers, a station number, candidate
scale/printer device identifiers, a status of ``indirect``, ``ambiguous`` or
``insufficient``, a typed reason, missing-evidence codes, and fixed warnings.

Only strictly prior (before the event time) initialization records from the
same controller in the supplied evidence are considered. Equal, future and
other-controller records are ignored. Conflicting prior station numbers or
``truncated=True``
abstain without candidates. Device matches require exact active device types
and exact equipment names; substring matches and suffix-derived identifiers are
never accepted. Output never asserts a box, a successful print, a cable fault,
or an automatic root cause.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone

SCALE_DEVICETYPE = 177
PRINTER_DEVICETYPE = 156
SCALE_NAME_PREFIX = "M2200 Empaque "
PRINTER_NAME_PREFIX = "Impresora Empaque "

STATUS_INDIRECT = "indirect"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_INSUFFICIENT = "insufficient"

MISSING_CONTROLLER_ID = "controller_id"
MISSING_COMPLETE_EVIDENCE = "complete_initialization_evidence"
MISSING_PRIOR_INITIALIZATION = "prior_initialization"
MISSING_SCALE_DEVICE = "scale_device"
MISSING_PRINTER_DEVICE = "printer_device"

REASON_MATCHED_INDIRECTLY = "matched_indirectly"
REASON_AMBIGUOUS_DEVICES = "ambiguous_device_matches"
REASON_MISSING_DEVICE_EVIDENCE = "missing_device_evidence"
REASON_CONFLICTING_STATIONS = "conflicting_stations"
REASON_TRUNCATED_EVIDENCE = "evidence_truncated"
REASON_MISSING_CONTROLLER_ID = "missing_controller_id"
REASON_NO_PRIOR_INITIALIZATION = "no_prior_initialization"

WARNINGS = (
    "Historical scale correlation is indirect evidence only. It cannot identify "
    "a specific box, prove a successful print, diagnose a cable fault, or "
    "establish a root cause. Verify live Innova before operational changes.",
)


class ScaleCorrelationError(ValueError):
    """Typed rejection for invalid scale correlation inputs."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


def _invalid(code: str, detail: str) -> ScaleCorrelationError:
    return ScaleCorrelationError(code, detail)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_aware(
    value: object, *, code: str, field: str
) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise _invalid(code, f"{field} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _validate_controller_id(controller_id: object) -> int | None:
    if controller_id is None:
        return None
    if not _is_int(controller_id) or controller_id < 1:
        raise _invalid(
            "invalid_controller_id",
            "controller_id must be a positive integer or None",
        )
    return controller_id


def _iter_records(value: object, *, field: str, code: str) -> list:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        raise _invalid(code, f"{field} must be an iterable of mappings")
    try:
        return list(value)
    except TypeError:
        raise _invalid(
            code, f"{field} must be an iterable of mappings"
        ) from None


def _normalize_initialization(raw: object) -> tuple[int, datetime, int, int]:
    code = "invalid_initialization"
    if not isinstance(raw, Mapping):
        raise _invalid(code, "initialization records must be mappings")
    controller_id = raw.get("controller_id")
    if not _is_int(controller_id) or controller_id < 1:
        raise _invalid(
            code, "initialization controller_id must be a positive integer"
        )
    init_time = _normalize_aware(
        raw.get("time"), code=code, field="initialization time"
    )
    station_number = raw.get("station_number")
    if not _is_int(station_number):
        raise _invalid(code, "station_number must be an integer")
    event_ref = raw.get("event_ref")
    if not _is_int(event_ref):
        raise _invalid(code, "event_ref must be an integer")
    return controller_id, init_time, station_number, event_ref


def _normalize_device(raw: object) -> tuple[int, str, bool, int]:
    code = "invalid_device"
    if not isinstance(raw, Mapping):
        raise _invalid(code, "device records must be mappings")
    device_id = raw.get("device")
    if not _is_int(device_id) or device_id < 1:
        raise _invalid(code, "device must be a positive integer")
    name = raw.get("name")
    if not isinstance(name, str):
        raise _invalid(code, "device name must be a string")
    active = raw.get("active")
    if not isinstance(active, bool):
        raise _invalid(code, "device active must be a boolean")
    devicetype = raw.get("devicetype")
    if not _is_int(devicetype):
        raise _invalid(code, "device devicetype must be an integer")
    return device_id, name, active, devicetype


def _base_result(
    controller_id: int | None, event_time: datetime
) -> dict:
    return {
        "status": STATUS_INSUFFICIENT,
        "reason": "",
        "controller_id": controller_id,
        "event_time": event_time.isoformat(),
        "station_number": None,
        "evidence_event_refs": [],
        "candidate_scale_ids": [],
        "candidate_printer_ids": [],
        "missing_evidence": [],
        "box": "unknown",
        "print": "unknown",
        "root_cause": "unknown",
        "warnings": list(WARNINGS),
    }


def _match_devices(
    station_number: int, devices: list[tuple[int, str, bool, int]]
) -> tuple[list[int], list[int]]:
    expected_scale = f"{SCALE_NAME_PREFIX}{station_number}"
    expected_printer = f"{PRINTER_NAME_PREFIX}{station_number}"
    scale_ids: set[int] = set()
    printer_ids: set[int] = set()
    for device_id, name, active, devicetype in devices:
        if not active:
            continue
        if devicetype == SCALE_DEVICETYPE and name == expected_scale:
            scale_ids.add(device_id)
        elif devicetype == PRINTER_DEVICETYPE and name == expected_printer:
            printer_ids.add(device_id)
    return sorted(scale_ids), sorted(printer_ids)


def correlate_scale(
    controller_id: int | None,
    event_time: datetime,
    initializations,
    devices,
    *,
    truncated: bool = False,
) -> dict:
    """Correlate one scale event with prior station and device evidence.

    Returns a safe typed dictionary; raw evidence text is never accepted into
    output fields. Invalid caller inputs raise :class:`ScaleCorrelationError`.
    Missing, ambiguous, or truncated evidence returns an abstaining status.
    """
    parsed_controller_id = _validate_controller_id(controller_id)
    event_utc = _normalize_aware(
        event_time, code="invalid_event_time", field="event_time"
    )
    if not isinstance(truncated, bool):
        raise _invalid("invalid_truncated", "truncated must be a boolean")

    result = _base_result(parsed_controller_id, event_time)
    if parsed_controller_id is None:
        result["reason"] = REASON_MISSING_CONTROLLER_ID
        result["missing_evidence"] = [MISSING_CONTROLLER_ID]
        return result
    if truncated:
        result["reason"] = REASON_TRUNCATED_EVIDENCE
        result["missing_evidence"] = [MISSING_COMPLETE_EVIDENCE]
        return result

    raw_initializations = _iter_records(
        initializations,
        field="initializations",
        code="invalid_initialization",
    )
    parsed_initializations = [
        _normalize_initialization(raw) for raw in raw_initializations
    ]
    raw_devices = _iter_records(
        devices, field="devices", code="invalid_device"
    )
    parsed_devices = [_normalize_device(raw) for raw in raw_devices]

    prior = [
        (station_number, event_ref)
        for init_controller_id, init_time, station_number, event_ref in (
            parsed_initializations
        )
        if init_controller_id == parsed_controller_id and init_time < event_utc
    ]
    if not prior:
        result["reason"] = REASON_NO_PRIOR_INITIALIZATION
        result["missing_evidence"] = [MISSING_PRIOR_INITIALIZATION]
        return result

    result["evidence_event_refs"] = sorted(
        {event_ref for _, event_ref in prior}
    )
    stations = sorted({station_number for station_number, _ in prior})
    if len(stations) > 1:
        result["status"] = STATUS_AMBIGUOUS
        result["reason"] = REASON_CONFLICTING_STATIONS
        return result

    station_number = stations[0]
    result["station_number"] = station_number
    scale_ids, printer_ids = _match_devices(station_number, parsed_devices)
    result["candidate_scale_ids"] = scale_ids
    result["candidate_printer_ids"] = printer_ids

    missing: list[str] = []
    if not scale_ids:
        missing.append(MISSING_SCALE_DEVICE)
    if not printer_ids:
        missing.append(MISSING_PRINTER_DEVICE)
    result["missing_evidence"] = missing

    if len(scale_ids) > 1 or len(printer_ids) > 1:
        result["status"] = STATUS_AMBIGUOUS
        result["reason"] = REASON_AMBIGUOUS_DEVICES
    elif missing:
        result["status"] = STATUS_INSUFFICIENT
        result["reason"] = REASON_MISSING_DEVICE_EVIDENCE
    else:
        result["status"] = STATUS_INDIRECT
        result["reason"] = REASON_MATCHED_INDIRECTLY
    return result
