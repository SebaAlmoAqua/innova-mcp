"""Pure domain search for bounded scale script-error evidence.

No database, network, or filesystem access lives here. Callers supply a
callable source of typed events; this module validates the request before
reading, filters by plant-local window, classifies script errors without
echoing raw messages, and reports bounded structured evidence only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import islice
from typing import Any, Mapping

PLANT_TIMEZONE = timezone(timedelta(hours=-3))
PLANT_OFFSET = "-03:00"
MAX_WINDOW = timedelta(hours=6)
DEFAULT_MAX_ROWS = 50
MAX_ROWS_LIMIT = 100
SCRIPT_ERROR = "script_error"
SCRIPTING_ERROR_MESSAGE = (
    "Failed executing operation set, result is ScriptingError"
)
EVIDENCE_SQL_DATETIME_CONVERSION = "sql_datetime_conversion"
SAFE_EVIDENCE_CODES = frozenset({EVIDENCE_SQL_DATETIME_CONVERSION})
UNKNOWN_CAUSE = "unknown"
_MAX_MESSAGE_SCAN = 4096
_MAX_REF_LENGTH = 256
_MAX_ASSET_LENGTH = 100

_ISO_PLANT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?-03:00\Z"
)

_SCRIPT_ERROR_PATTERN = re.compile(
    r"(?:"
    r"script\s+(?:error|failure|failed|exception)|"
    r"(?:error|exception)\s+(?:in|running)\s+(?:the\s+)?script|"
    r"(?:failed|unable|could\s+not|cannot)\s+(?:to\s+)?"
    r"(?:run|start|open|execute|load|launch)\s+(?:the\s+)?script|"
    r"(?:fall[oó]|falla|error)\s+(?:de|en|del|al\s+ejecutar)\s+"
    r"(?:el\s+)?script|"
    r"script\s+(?:con\s+error|fall[oó]|falla(?:d[oó])?)|"
    r"no\s+se\s+pudo\s+(?:ejecutar|iniciar|abrir|cargar)\s+"
    r"(?:el\s+)?script|"
    r"script\s+no\s+encontrado|"
    r"excepci[oó]n\s+(?:de|en|del)\s+script|"
    r"result\s+is\s+scriptingerror"
    r")",
    re.IGNORECASE,
)


class IncidentQueryError(ValueError):
    """Typed rejection for caller-supplied incident search parameters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class ScaleEvent:
    """Typed event accepted from a source before classification."""

    time: datetime | str
    event_ref: str
    message: str
    asset_code: str | None = None
    evidence_code: str | None = None


class SourceUnavailable(RuntimeError):
    """Raised by a source that is not enabled or available for this read."""


class _MalformedEvent(Exception):
    """Internal typed rejection carrying no event content."""


def _parse_plant_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _ISO_PLANT.match(value):
        raise IncidentQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with {PLANT_OFFSET} offset",
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise IncidentQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with {PLANT_OFFSET} offset",
        ) from None
    if parsed.utcoffset() != timedelta(hours=-3):
        raise IncidentQueryError(
            "invalid_datetime",
            f"{field} requires the plant offset {PLANT_OFFSET}",
        )
    return parsed.astimezone(PLANT_TIMEZONE)


def _validate_request(
    source: Any, start: Any, end: Any, max_rows: Any
) -> tuple[datetime, datetime]:
    parsed_start = _parse_plant_datetime(start, "start")
    parsed_end = _parse_plant_datetime(end, "end")
    if parsed_start >= parsed_end:
        raise IncidentQueryError("invalid_range", "start must be earlier than end")
    if parsed_end - parsed_start > MAX_WINDOW:
        raise IncidentQueryError(
            "invalid_range", "search window must not exceed 6 hours"
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise IncidentQueryError(
            "invalid_limit", f"max_rows must be an integer between 1 and {MAX_ROWS_LIMIT}"
        )
    if source is not None and not callable(source):
        raise IncidentQueryError(
            "invalid_source", "source must be None or a callable(start, end, limit)"
        )
    return parsed_start, parsed_end


def _event_field(raw: Any, name: str) -> Any:
    if isinstance(raw, Mapping):
        return raw.get(name)
    return getattr(raw, name, None)


def _coerce_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise _MalformedEvent()
        return value.astimezone(PLANT_TIMEZONE)
    if isinstance(value, str) and _ISO_PLANT.match(value):
        try:
            return datetime.fromisoformat(value).astimezone(PLANT_TIMEZONE)
        except ValueError:
            raise _MalformedEvent() from None
    raise _MalformedEvent()


def _coerce_event(
    raw: Any,
) -> tuple[datetime, str, str, str | None, str | None]:
    event_time = _coerce_time(_event_field(raw, "time"))
    event_ref = _event_field(raw, "event_ref")
    if (
        not isinstance(event_ref, str)
        or not event_ref.strip()
        or len(event_ref) > _MAX_REF_LENGTH
    ):
        raise _MalformedEvent()
    message = _event_field(raw, "message")
    if message is None:
        message = ""
    if not isinstance(message, str):
        raise _MalformedEvent()
    asset = _event_field(raw, "asset_code")
    if asset is not None:
        if not isinstance(asset, str):
            raise _MalformedEvent()
        asset = asset.strip() or None
        if asset is not None and len(asset) > _MAX_ASSET_LENGTH:
            raise _MalformedEvent()
    evidence = _event_field(raw, "evidence_code")
    if evidence is not None:
        if not isinstance(evidence, str):
            raise _MalformedEvent()
        evidence = evidence.strip() or None
        if evidence is not None and evidence not in SAFE_EVIDENCE_CODES:
            raise _MalformedEvent()
    return event_time, event_ref.strip(), message, asset, evidence


def _classify(message: str) -> str | None:
    if _SCRIPT_ERROR_PATTERN.search(message[:_MAX_MESSAGE_SCAN]):
        return SCRIPT_ERROR
    return None


def _empty_result(
    status: str,
    parsed_start: datetime,
    parsed_end: datetime,
    max_rows: int,
) -> dict:
    return {
        "status": status,
        "start": parsed_start.isoformat(),
        "end": parsed_end.isoformat(),
        "max_rows": max_rows,
        "half_open": True,
        "events": [],
        "evidence_count": 0,
        "truncated": False,
        "multiple_devices": False,
        "asset_codes": [],
        "unknown_asset_events": 0,
    }


def _collect_events(
    source,
    parsed_start: datetime,
    parsed_end: datetime,
    max_rows: int,
) -> list[tuple[datetime, str, str, str | None, str | None]]:
    limit = max_rows + 1
    raw = source(parsed_start, parsed_end, limit)
    if raw is None:
        raise _MalformedEvent()
    if isinstance(raw, (str, bytes, Mapping)):
        raise _MalformedEvent()
    events = []
    for item in islice(iter(raw), limit):
        events.append(_coerce_event(item))
    return events


def search_incidents(
    source,
    start: str,
    end: str,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> dict:
    """Search typed scale events for script-error evidence in a bounded window.

    ``source`` is ``None`` or a callable invoked as
    ``source(start_datetime, end_datetime, max_rows + 1)`` returning an
    iterable of :class:`ScaleEvent` or mapping events with ``time``,
    ``event_ref``, optional ``message`` and optional ``asset_code``. The
    window is half-open ``[start, end)``. Raw messages are matched for English
    and Spanish script-error wording and never echoed; results contain only
    bounded structured fields and distinguish unavailable, timeout, error,
    truncated, no-matching-evidence and multiple-device outcomes.
    """
    parsed_start, parsed_end = _validate_request(source, start, end, max_rows)
    if source is None:
        return _empty_result("source_unavailable", parsed_start, parsed_end, max_rows)
    try:
        raw_events = _collect_events(source, parsed_start, parsed_end, max_rows)
    except TimeoutError:
        return _empty_result("source_timeout", parsed_start, parsed_end, max_rows)
    except SourceUnavailable:
        return _empty_result(
            "source_unavailable", parsed_start, parsed_end, max_rows
        )
    except _MalformedEvent:
        return _empty_result("source_error", parsed_start, parsed_end, max_rows)
    except Exception:
        return _empty_result("source_error", parsed_start, parsed_end, max_rows)

    truncated = len(raw_events) > max_rows
    matched = []
    for event_time, event_ref, message, asset, evidence_code in raw_events:
        if not parsed_start <= event_time < parsed_end:
            continue
        classification = _classify(message)
        if classification is None:
            continue
        matched.append(
            (event_time, event_ref, asset, classification, evidence_code)
        )
    matched.sort(key=lambda item: (item[0], item[1]))
    if len(matched) > max_rows:
        truncated = True
        matched = matched[:max_rows]

    if truncated:
        status = "truncated"
    elif not matched:
        status = "no_matching_evidence"
    else:
        status = "ok"

    events = [
        {
            "time": event_time.isoformat(),
            "event_ref": event_ref,
            "asset_code": asset,
            "classification": classification,
            "evidence_code": evidence_code,
            "cause": UNKNOWN_CAUSE,
        }
        for event_time, event_ref, asset, classification, evidence_code in matched
    ]
    asset_codes = sorted(
        {asset for _, _, asset, _, _ in matched if asset is not None}
    )
    unknown_asset_events = sum(
        1 for _, _, asset, _, _ in matched if asset is None
    )
    return {
        "status": status,
        "start": parsed_start.isoformat(),
        "end": parsed_end.isoformat(),
        "max_rows": max_rows,
        "half_open": True,
        "events": events,
        "evidence_count": len(events),
        "truncated": truncated,
        "multiple_devices": len(asset_codes) > 1,
        "asset_codes": asset_codes,
        "unknown_asset_events": unknown_asset_events,
    }
