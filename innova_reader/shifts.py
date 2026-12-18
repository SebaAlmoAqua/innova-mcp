"""Bounded read-only reader and pure domain model for Innova shift schedules.

Shift and day-profile tables are historical configuration metadata. Reads are
opt-in and require a caller-supplied read-only cursor; only the four fixed
statements below are executed through the bounded SQL transport. Sanitized
payload building derives contiguous 24-hour shift windows without claiming
live runtime state.
"""

from __future__ import annotations

import os
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any

from .bounded_sql import execute_bounded_cursor
from .kg_model import (
    KnowledgeGraphValidationError,
    validate_safe_text,
)

SHIFTS_OPT_IN_ENV = "INNOVA_SHIFTS"
MAX_SHIFTS_ROWS = 100
MAX_DAYPROFILES_ROWS = 100
MAX_DAYPROFILE_LINES_ROWS = 500
MAX_SECTIONS_ROWS = 200
MAX_TEXT_LENGTH = 80
MAX_DB_TEXT_LENGTH = 200
REDACTED_TEXT = "[redacted]"
SHIFTS_WARNING = (
    "Shift and day-profile schedules come from historical configuration "
    "metadata and must be verified in live Innova before operational "
    "decisions."
)

_TRUTHY = {"1", "true", "yes", "on"}
_SHIFTS_MAX_BYTES = 64 * 1024
_DAYPROFILES_MAX_BYTES = 64 * 1024
_DAYPROFILE_LINES_MAX_BYTES = 256 * 1024
_SECTIONS_MAX_BYTES = 128 * 1024

SHIFT_COLUMNS = ("shift", "code", "name", "shname", "active")
DAYPROFILE_COLUMNS = ("dayprofile", "code", "name", "shname", "active")
DAYPROFILE_LINE_COLUMNS = (
    "id",
    "dayprofile",
    "description",
    "starttime",
    "shift",
    "isstart",
    "isstop",
    "iswork",
    "ismanhour",
    "isbreak",
    "allowrec",
)
SECTION_COLUMNS = (
    "section",
    "code",
    "name",
    "active",
    "department",
    "dayprofile1",
    "dayprofile2",
    "dayprofile3",
    "dayprofile4",
    "dayprofile5",
    "dayprofile6",
    "dayprofile7",
)

SHIFTS_SQL = (
    "SELECT shift, code, name, shname, active"
    " FROM dbo.proc_shifts WITH (NOLOCK)"
    " ORDER BY shift"
)
DAYPROFILES_SQL = (
    "SELECT dayprofile, code, name, shname, active"
    " FROM dbo.proc_dayprofiles WITH (NOLOCK)"
    " ORDER BY dayprofile"
)
DAYPROFILE_LINES_SQL = (
    "SELECT id, dayprofile, description, starttime, shift,"
    " isstart, isstop, iswork, ismanhour, isbreak, allowrec"
    " FROM dbo.proc_dayprofilel WITH (NOLOCK)"
    " ORDER BY dayprofile, starttime, id"
)
SECTIONS_SQL = (
    "SELECT section, code, name, active, department,"
    " dayprofile1, dayprofile2, dayprofile3, dayprofile4,"
    " dayprofile5, dayprofile6, dayprofile7"
    " FROM dbo.proc_sections WITH (NOLOCK)"
    " ORDER BY section"
)

_WEEKDAYS = (
    ("monday", "dayprofile1"),
    ("tuesday", "dayprofile2"),
    ("wednesday", "dayprofile3"),
    ("thursday", "dayprofile4"),
    ("friday", "dayprofile5"),
    ("saturday", "dayprofile6"),
    ("sunday", "dayprofile7"),
)


class ShiftScheduleValidationError(ValueError):
    """Typed rejection for invalid shift schedule requests or sources."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class ShiftScheduleRequest:
    """Validated filters for one bounded shift schedule read."""

    section: str | None
    dayprofile: str | None
    include_inactive: bool


def shifts_read_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to shift schedule reads."""
    source = os.environ if environ is None else environ
    raw = source.get(SHIFTS_OPT_IN_ENV)
    return isinstance(raw, str) and raw.strip().lower() in _TRUTHY


def _parse_filter(value: object, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ShiftScheduleValidationError(
            "invalid_filter", f"{field} must be a string"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ShiftScheduleValidationError(
            "invalid_filter", f"{field} must not contain control characters"
        )
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_TEXT_LENGTH:
        raise ShiftScheduleValidationError(
            "invalid_filter",
            f"{field} must not exceed {MAX_TEXT_LENGTH} characters",
        )
    return stripped


def parse_shift_schedule_request(
    *,
    section: str | None = None,
    dayprofile: str | None = None,
    include_inactive: bool = False,
) -> ShiftScheduleRequest:
    """Validate shift schedule filters before any source read."""
    parsed_section = _parse_filter(section, field="section")
    parsed_dayprofile = _parse_filter(dayprofile, field="dayprofile")
    if not isinstance(include_inactive, bool):
        raise ShiftScheduleValidationError(
            "invalid_filter", "include_inactive must be a boolean"
        )
    return ShiftScheduleRequest(
        section=parsed_section,
        dayprofile=parsed_dayprofile,
        include_inactive=include_inactive,
    )


def format_time_of_day(value: Any) -> str | None:
    """Format a SQL datetime/time or ISO string as ``HH:MM:SS``.

    The dummy date component of SQL Server ``datetime`` values is ignored.
    Null and unparseable values return ``None``.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%H:%M:%S")
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    parsed: time | None = None
    try:
        parsed = datetime.fromisoformat(text).time()
    except ValueError:
        try:
            parsed = time.fromisoformat(text)
        except ValueError:
            parts = text.split(":")
            if len(parts) not in (2, 3):
                return None
            try:
                hour = int(parts[0])
                minute = int(parts[1])
                second = int(parts[2]) if len(parts) == 3 else 0
                parsed = time(hour, minute, second)
            except ValueError:
                return None
    return parsed.strftime("%H:%M:%S")


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in _TRUTHY
    return False


def _coerce_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and text.lstrip("+-").isdigit():
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _line_value(line: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in line:
            return line[key]
    return None


def derive_shift_windows(
    lines: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Derive contiguous 24-hour shift windows from one day profile.

    Only shift-bearing start or work lines open a window; pure break and stop
    boundaries never start one unless the line is also marked as work. Windows
    end at the next window start, wrapping across midnight when the computed
    end is not later than the start.
    """
    candidates: list[dict[str, Any]] = []
    for line in lines:
        if not isinstance(line, Mapping):
            continue
        start_time = format_time_of_day(
            _line_value(line, "start_time", "starttime")
        )
        if start_time is None:
            continue
        shift_id = _coerce_optional_int(
            _line_value(line, "shift_id", "shift")
        )
        is_work = _coerce_bool(_line_value(line, "is_work", "iswork"))
        is_start = _coerce_bool(_line_value(line, "is_start", "isstart"))
        is_stop = _coerce_bool(_line_value(line, "is_stop", "isstop"))
        is_break = _coerce_bool(_line_value(line, "is_break", "isbreak"))
        if shift_id is None:
            continue
        if not (is_work or is_start):
            continue
        if not is_work and (is_stop or is_break):
            continue
        line_id = _coerce_optional_int(_line_value(line, "line_id", "id"))
        shift_code = _line_value(line, "shift_code")
        shift_name = _line_value(line, "shift_name")
        candidates.append(
            {
                "shift_id": shift_id,
                "shift_code": (
                    shift_code if isinstance(shift_code, str) else None
                ),
                "shift_name": (
                    shift_name if isinstance(shift_name, str) else None
                ),
                "start_time": start_time,
                "_sort_id": line_id if line_id is not None else 0,
            }
        )
    candidates.sort(key=lambda item: (item["start_time"], item["_sort_id"]))
    seen: set[tuple[int, str]] = set()
    unique_candidates: list[dict[str, Any]] = []
    for item in candidates:
        key = (item["shift_id"], item["start_time"])
        if key in seen:
            continue
        seen.add(key)
        unique_candidates.append(item)
    distinct_starts = sorted(
        {item["start_time"] for item in unique_candidates}
    )
    windows: list[dict[str, Any]] = []
    for item in unique_candidates:
        start_time = item["start_time"]
        next_index = bisect_right(distinct_starts, start_time)
        if next_index < len(distinct_starts):
            end_time = distinct_starts[next_index]
            crosses_midnight = False
        else:
            end_time = distinct_starts[0]
            crosses_midnight = True
        windows.append(
            {
                "shift_id": item["shift_id"],
                "shift_code": item["shift_code"],
                "shift_name": item["shift_name"],
                "start_time": start_time,
                "end_time": end_time,
                "crosses_midnight": crosses_midnight,
            }
        )
    return windows


def _sanitize_text(value: Any, *, field: str) -> str | None:
    if value is None or not isinstance(value, str):
        return None
    try:
        return validate_safe_text(
            field,
            value,
            max_length=MAX_DB_TEXT_LENGTH,
            allow_empty=True,
        )
    except KnowledgeGraphValidationError:
        return REDACTED_TEXT


def _source_rows(raw_data: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = raw_data.get(key, ())
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        raise ShiftScheduleValidationError(
            "invalid_source", f"{key} must be a sequence of row mappings"
        )
    try:
        rows = list(value)
    except TypeError:
        raise ShiftScheduleValidationError(
            "invalid_source", f"{key} must be a sequence of row mappings"
        ) from None
    return [row for row in rows if isinstance(row, Mapping)]


def _is_truncated(raw_data: Mapping[str, Any]) -> bool:
    value = raw_data.get("truncated", False)
    if isinstance(value, Mapping):
        return any(bool(flag) for flag in value.values())
    return bool(value)


def _matches_filter(
    needle: str,
    *,
    id_value: int | None,
    code: str | None,
    name: str | None,
) -> bool:
    lowered = needle.casefold()
    if id_value is not None and str(id_value) == needle:
        return True
    for text in (code, name):
        if isinstance(text, str) and lowered in text.casefold():
            return True
    return False


def build_shift_schedule_payload(
    raw_data: Mapping[str, Any],
    *,
    request: ShiftScheduleRequest,
    demo: bool = False,
) -> dict[str, Any]:
    """Sanitize, filter and structure raw shift schedule rows for output."""
    if not isinstance(raw_data, Mapping):
        raise ShiftScheduleValidationError(
            "invalid_source", "raw_data must be a mapping"
        )
    if not isinstance(request, ShiftScheduleRequest):
        raise ShiftScheduleValidationError(
            "invalid_filter", "request must be a ShiftScheduleRequest"
        )

    includes_inactive = request.include_inactive

    shift_lookup: dict[int, dict[str, Any]] = {}
    shift_items: list[dict[str, Any]] = []
    for row in _source_rows(raw_data, "shifts"):
        shift_id = _coerce_optional_int(row.get("shift"))
        if shift_id is None:
            continue
        active = _coerce_bool(row.get("active"))
        record = {
            "shift_id": shift_id,
            "code": _sanitize_text(row.get("code"), field="code"),
            "name": _sanitize_text(row.get("name"), field="name"),
            "short_name": _sanitize_text(row.get("shname"), field="shname"),
            "active": active,
        }
        shift_lookup[shift_id] = record
        if includes_inactive or active:
            shift_items.append(record)
    shift_items.sort(key=lambda item: item["shift_id"])

    lines_by_dayprofile: dict[int, list[Mapping[str, Any]]] = {}
    for row in _source_rows(raw_data, "dayprofilel"):
        dayprofile_id = _coerce_optional_int(row.get("dayprofile"))
        if dayprofile_id is not None:
            lines_by_dayprofile.setdefault(dayprofile_id, []).append(row)

    profile_map: dict[int, dict[str, Any]] = {}
    profile_items: list[dict[str, Any]] = []
    for row in _source_rows(raw_data, "dayprofiles"):
        dayprofile_id = _coerce_optional_int(row.get("dayprofile"))
        if dayprofile_id is None:
            continue
        active = _coerce_bool(row.get("active"))
        code = _sanitize_text(row.get("code"), field="code")
        name = _sanitize_text(row.get("name"), field="name")
        if not includes_inactive and not active:
            continue
        if request.dayprofile is not None and not _matches_filter(
            request.dayprofile,
            id_value=dayprofile_id,
            code=code,
            name=name,
        ):
            continue
        lines: list[dict[str, Any]] = []
        for line_row in lines_by_dayprofile.get(dayprofile_id, ()):
            shift_id = _coerce_optional_int(line_row.get("shift"))
            shift_meta = shift_lookup.get(shift_id) if shift_id else None
            lines.append(
                {
                    "line_id": _coerce_optional_int(line_row.get("id")),
                    "description": _sanitize_text(
                        line_row.get("description"), field="description"
                    ),
                    "start_time": format_time_of_day(
                        line_row.get("starttime")
                    ),
                    "shift_id": shift_id,
                    "shift_code": (
                        shift_meta["code"] if shift_meta else None
                    ),
                    "shift_name": (
                        shift_meta["name"] if shift_meta else None
                    ),
                    "is_start": _coerce_bool(line_row.get("isstart")),
                    "is_stop": _coerce_bool(line_row.get("isstop")),
                    "is_work": _coerce_bool(line_row.get("iswork")),
                    "is_manhour": _coerce_bool(line_row.get("ismanhour")),
                    "is_break": _coerce_bool(line_row.get("isbreak")),
                    "allow_rec": _coerce_bool(line_row.get("allowrec")),
                }
            )
        lines.sort(
            key=lambda line: (
                line["start_time"] is None,
                line["start_time"] or "",
                line["line_id"] if line["line_id"] is not None else 0,
            )
        )
        profile = {
            "dayprofile_id": dayprofile_id,
            "code": code,
            "name": name,
            "short_name": _sanitize_text(row.get("shname"), field="shname"),
            "active": active,
            "lines": lines,
            "shift_windows": derive_shift_windows(lines),
        }
        profile_map[dayprofile_id] = profile
        profile_items.append(profile)
    profile_items.sort(key=lambda item: item["dayprofile_id"])

    def weekday_profile(value: Any) -> dict[str, Any] | None:
        profile_id = _coerce_optional_int(value)
        if profile_id is None:
            return None
        profile = profile_map.get(profile_id)
        if profile is None:
            return None
        return {
            "dayprofile_id": profile["dayprofile_id"],
            "code": profile["code"],
            "name": profile["name"],
        }

    section_items: list[dict[str, Any]] = []
    for row in _source_rows(raw_data, "sections"):
        section_id = _coerce_optional_int(row.get("section"))
        if section_id is None:
            continue
        active = _coerce_bool(row.get("active"))
        if not includes_inactive and not active:
            continue
        code = _sanitize_text(row.get("code"), field="code")
        name = _sanitize_text(row.get("name"), field="name")
        if request.section is not None and not _matches_filter(
            request.section,
            id_value=section_id,
            code=code,
            name=name,
        ):
            continue
        section_items.append(
            {
                "section_id": section_id,
                "code": code,
                "name": name,
                "active": active,
                "department_id": _coerce_optional_int(
                    row.get("department")
                ),
                "weekday_profiles": {
                    weekday: weekday_profile(row.get(column))
                    for weekday, column in _WEEKDAYS
                },
            }
        )
    section_items.sort(key=lambda item: item["section_id"])

    return {
        "status": "ok",
        "demo": bool(demo),
        "shifts": shift_items,
        "day_profiles": profile_items,
        "sections": section_items,
        "truncated": _is_truncated(raw_data),
        "warning": SHIFTS_WARNING,
    }


def fetch_shift_schedule_raw(cursor: Any) -> dict[str, Any]:
    """Execute the four fixed bounded queries through a read-only cursor."""
    specifications = (
        (
            "shifts",
            SHIFTS_SQL,
            SHIFT_COLUMNS,
            MAX_SHIFTS_ROWS,
            _SHIFTS_MAX_BYTES,
        ),
        (
            "dayprofiles",
            DAYPROFILES_SQL,
            DAYPROFILE_COLUMNS,
            MAX_DAYPROFILES_ROWS,
            _DAYPROFILES_MAX_BYTES,
        ),
        (
            "dayprofilel",
            DAYPROFILE_LINES_SQL,
            DAYPROFILE_LINE_COLUMNS,
            MAX_DAYPROFILE_LINES_ROWS,
            _DAYPROFILE_LINES_MAX_BYTES,
        ),
        (
            "sections",
            SECTIONS_SQL,
            SECTION_COLUMNS,
            MAX_SECTIONS_ROWS,
            _SECTIONS_MAX_BYTES,
        ),
    )
    raw: dict[str, Any] = {}
    truncated: dict[str, bool] = {}
    for key, statement, columns, max_rows, max_bytes in specifications:
        result = execute_bounded_cursor(
            cursor,
            statement,
            max_rows=max_rows,
            max_bytes=max_bytes,
            expected_columns=columns,
        )
        keys = [column.strip().lower() for column in result.columns]
        raw[key] = [dict(zip(keys, row)) for row in result.rows]
        truncated[key] = bool(result.truncated)
    raw["truncated"] = truncated
    return raw


def _demo_line(
    line_id: int,
    dayprofile: int,
    start_time: str,
    *,
    shift: int | None,
    description: str,
    is_start: bool = False,
    is_work: bool = False,
    is_break: bool = False,
    allow_rec: bool = True,
) -> dict[str, Any]:
    return {
        "id": line_id,
        "dayprofile": dayprofile,
        "description": description,
        "starttime": f"1900-01-01T{start_time}",
        "shift": shift,
        "isstart": is_start,
        "isstop": False,
        "iswork": is_work,
        "ismanhour": False,
        "isbreak": is_break,
        "allowrec": allow_rec,
    }


def demo_shift_schedule_raw() -> dict[str, Any]:
    """Return realistic synthetic shift schedule rows strictly in memory."""
    lines = [
        _demo_line(
            1,
            1,
            "07:00:00",
            shift=1,
            description="Day shift start",
            is_start=True,
            is_work=True,
        ),
        _demo_line(
            2,
            1,
            "12:00:00",
            shift=1,
            description="Lunch break",
            is_break=True,
            allow_rec=False,
        ),
        _demo_line(
            3,
            1,
            "19:00:00",
            shift=2,
            description="Night shift start",
            is_start=True,
            is_work=True,
        ),
        _demo_line(
            4,
            2,
            "07:00:00",
            shift=1,
            description="Weekend day shift start",
            is_start=True,
            is_work=True,
        ),
        _demo_line(
            5,
            2,
            "12:00:00",
            shift=1,
            description="Lunch break",
            is_break=True,
            allow_rec=False,
        ),
        _demo_line(
            6,
            2,
            "19:00:00",
            shift=2,
            description="Weekend night shift start",
            is_start=True,
            is_work=True,
        ),
    ]
    return {
        "shifts": [
            {
                "shift": 1,
                "code": "DIA",
                "name": "Turno Dia",
                "shname": "Dia",
                "active": True,
            },
            {
                "shift": 2,
                "code": "NOCHE",
                "name": "Turno Noche",
                "shname": "Noche",
                "active": True,
            },
        ],
        "dayprofiles": [
            {
                "dayprofile": 1,
                "code": "LV",
                "name": "Lunes a Viernes",
                "shname": "LV",
                "active": True,
            },
            {
                "dayprofile": 2,
                "code": "FS",
                "name": "Fin de Semana",
                "shname": "FS",
                "active": True,
            },
        ],
        "dayprofilel": lines,
        "sections": [
            {
                "section": 10,
                "code": "EMP",
                "name": "Empaque",
                "active": True,
                "department": 5,
                "dayprofile1": 1,
                "dayprofile2": 1,
                "dayprofile3": 1,
                "dayprofile4": 1,
                "dayprofile5": 1,
                "dayprofile6": 2,
                "dayprofile7": 2,
            },
            {
                "section": 20,
                "code": "FIL",
                "name": "Filete",
                "active": True,
                "department": 6,
                "dayprofile1": 1,
                "dayprofile2": 1,
                "dayprofile3": 1,
                "dayprofile4": 1,
                "dayprofile5": 1,
                "dayprofile6": 2,
                "dayprofile7": 2,
            },
        ],
        "truncated": {
            "shifts": False,
            "dayprofiles": False,
            "dayprofilel": False,
            "sections": False,
        },
    }
