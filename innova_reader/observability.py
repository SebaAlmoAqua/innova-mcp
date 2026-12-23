"""Pure integration log and device alarm diagnostics.

No database, network, or filesystem access lives here. Callers hand in
typed historical rows; this module validates requests, classifies bounded
events, builds deterministic rollups, and never echoes raw error text,
response payloads, state descriptions, parameter values, URLs, IPs or
hostnames.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

INTEGRATION_LOGS_ENV = "INNOVA_INTEGRATION_LOGS"
ALARM_LOGS_ENV = "INNOVA_ALARM_LOGS"
INTEGRATION_SOURCES = ("all", "ws_staging", "import_logs", "export_logs")
DEVICE_ALARM_SOURCES = ("all", "alarms", "device_log")

DEFAULT_MAX_ROWS = 50
MAX_ROWS = 100
MAX_WINDOW = timedelta(hours=6)
PLANT_TIMEZONE = timezone(timedelta(hours=-3))
PLANT_OFFSET = "-03:00"
MAX_SQL_INT = 2_147_483_647
_TRUTHY = {"1", "true", "yes", "on"}

INTEGRATION_LOG_WARNING = (
    "Historical read-only Innova integration log evidence from the replica;"
    " only allowlisted structured fields and safe identifiers are returned,"
    " never raw error text, response payloads, URLs, IPs or hostnames, and"
    " it does not prove a live root cause."
)
ALARM_LOG_WARNING = (
    "Historical read-only Innova device and alarm log evidence from the"
    " replica; only allowlisted structured fields and state categories are"
    " returned, never raw descriptions, parameter values, device log info,"
    " IPs or hostnames, and it does not prove live connectivity or root"
    " cause."
)

_ISO_PLANT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?-03:00\Z"
)
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_LEADING_HTTP = re.compile(r"^\s*(\d{3})(?![0-9])")
_PAREN_HTTP = re.compile(r"\((\d{3})\)")
_PREFIX_HTTP = re.compile(r"\bhttp(?:/\d(?:\.\d)?)?\s+(\d{3})\b", re.I)
_STATUS_HTTP = re.compile(
    r"\bstatus(?:\s+code)?\s*[:=]?\s*(\d{3})\b", re.I
)
_MISSING_ELEMENT = re.compile(
    r"no\s+value\s+for\s+element\s+['\"]?([A-Za-z0-9_]{1,64})"
    r"(?![A-Za-z0-9_])",
    re.I,
)
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9_]{1,64}")
_SAFE_ALARM_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}(?:\.\d{1,10})?")
_SAFE_LABEL_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:[-./][A-Za-z0-9_]+)*")

_DEST_KIND_ALLOWLIST = {
    "operation": "Operation",
    "no record available": "No record available",
}

_INTEGRATION_REMEDIATION_HINTS = {
    "ws_http_server_error": (
        "Check remote web service health before retrying the staging export."
    ),
    "ws_http_client_error": (
        "Review the staging request or endpoint configuration; do not retry"
        " blindly."
    ),
    "ws_timeout": (
        "Check network latency or remote service availability before"
        " retrying."
    ),
    "ws_connection_error": (
        "Check network connectivity and name resolution to the web service"
        " before retrying."
    ),
    "ws_web_exception": (
        "Inspect web service connectivity and the returned error signature"
        " before retrying."
    ),
    "ws_retry_pending": (
        "Review pending staging retries and status transitions."
    ),
    "ws_ok": "No action required; transfer completed without retry.",
    "ws_unknown_error": (
        "Review staged record error metadata with a narrower time window."
    ),
    "sap_program_or_inconsistency": (
        "Review the SAP interface program state and data consistency for the"
        " handler."
    ),
    "missing_required_element": (
        "Verify the source payload provides the required element before"
        " retrying the import."
    ),
    "data_error_not_halted": (
        "Review the import data validation failure and whether processing"
        " halted."
    ),
    "import_validation_error": (
        "Review the import validation failure and required fields."
    ),
    "import_generic_error": (
        "Review the import handler logs for the referenced record."
    ),
    "ws_export_handler_failed": (
        "Check export web service availability and handler configuration"
        " before retrying."
    ),
    "export_generic_error": (
        "Review the export handler logs for the referenced record."
    ),
}


class ObservabilityQueryError(ValueError):
    """Typed rejection for caller-supplied observability parameters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class WsStagingSummaryRow:
    exporttype: int
    status: int
    responsestatus: str | None
    count: int
    retried_count: int
    max_retry: int
    with_error_count: int
    avg_transfer_ms: int | None
    max_transfer_ms: int | None


@dataclass(frozen=True)
class WsStagingRecord:
    record_id: int
    exporttype: int
    time: datetime | str
    status: int
    retrycount: int
    lastretry: datetime | str | None = None
    transfertime_ms: int | None = None
    responsestatus: str | None = None
    lasterror: str | None = None


@dataclass(frozen=True)
class ImportLogRecord:
    log_id: int
    time: datetime | str
    logtype: int | None
    importtype: int | None
    importhandler: int | None
    importprocess: int | None = None
    importprocessdetail: int | None = None
    destname: str | None = None
    fieldname: str | None = None
    errortext: str | None = None


@dataclass(frozen=True)
class ExportLogRecord:
    log_id: int
    time: datetime | str
    logtype: int | None
    exporthandler: int | None
    destname: str | None = None
    errortext: str | None = None


@dataclass(frozen=True)
class IntegrationErrorsRequest:
    start: datetime
    end: datetime
    source: str = "all"
    only_failures: bool = True
    export_type: int | None = None
    handler_id: int | None = None
    max_rows: int = DEFAULT_MAX_ROWS


@dataclass(frozen=True)
class AlarmEventRecord:
    event_id: int
    time: datetime | str
    alarm_id: int
    alarm_code: str | None
    alarm_name: str | None
    alarm_level: int | None
    alarm_on: bool
    state: int | None
    state_short_description: str | None = None


@dataclass(frozen=True)
class DeviceLogRecord:
    log_id: int
    time: datetime | str
    device_id: int
    device_name: str | None
    device_type: int | None
    status: int


@dataclass(frozen=True)
class DeviceAlarmErrorsRequest:
    start: datetime
    end: datetime
    source: str = "all"
    only_active_alarms: bool = False
    device_id: int | None = None
    alarm_id: int | None = None
    max_rows: int = DEFAULT_MAX_ROWS


def _truthy_env(
    name: str, environ: Mapping[str, str] | None = None
) -> bool:
    source = os.environ if environ is None else environ
    raw = source.get(name)
    return isinstance(raw, str) and raw.strip().lower() in _TRUTHY


def integration_logs_allowed(
    environ: Mapping[str, str] | None = None,
) -> bool:
    """True only when integration log reads are locally opted in."""
    return _truthy_env(INTEGRATION_LOGS_ENV, environ)


def alarm_logs_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when device alarm log reads are locally opted in."""
    return _truthy_env(ALARM_LOGS_ENV, environ)


def _parse_plant_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _ISO_PLANT.match(value):
        raise ObservabilityQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ObservabilityQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        ) from None
    if parsed.utcoffset() != timedelta(hours=-3):
        raise ObservabilityQueryError(
            "invalid_datetime",
            f"{field} requires the plant offset {PLANT_OFFSET}",
        )
    return parsed.astimezone(PLANT_TIMEZONE)


def _parse_window(start: Any, end: Any) -> tuple[datetime, datetime]:
    parsed_start = _parse_plant_datetime(start, "start")
    parsed_end = _parse_plant_datetime(end, "end")
    if parsed_start >= parsed_end:
        raise ObservabilityQueryError(
            "invalid_window", "start must be earlier than end"
        )
    if parsed_end - parsed_start > MAX_WINDOW:
        raise ObservabilityQueryError(
            "invalid_window", "search window must not exceed 6 hours"
        )
    return parsed_start, parsed_end


def _parse_max_rows(value: Any) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_ROWS
    ):
        raise ObservabilityQueryError(
            "invalid_limit",
            f"max_rows must be an integer between 1 and {MAX_ROWS}",
        )
    return value


def _parse_bool(value: Any, field: str, code: str) -> bool:
    if not isinstance(value, bool):
        raise ObservabilityQueryError(code, f"{field} must be a boolean")
    return value


def _parse_optional_sql_int(
    value: Any, field: str, code: str
) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_SQL_INT
    ):
        raise ObservabilityQueryError(
            code, f"{field} must be a positive SQL integer or None"
        )
    return value


def _parse_source(
    value: Any, allowed: Sequence[str], code: str
) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ObservabilityQueryError(
            code, "source must be one of: " + ", ".join(allowed)
        )
    return value


def parse_integration_errors_request(
    start: object,
    end: object,
    *,
    source: object = "all",
    only_failures: object = True,
    export_type: object = None,
    handler_id: object = None,
    max_rows: object = DEFAULT_MAX_ROWS,
) -> IntegrationErrorsRequest:
    """Validate bounded integration log query parameters."""
    parsed_start, parsed_end = _parse_window(start, end)
    parsed_source = _parse_source(
        source, INTEGRATION_SOURCES, "invalid_source"
    )
    parsed_only_failures = _parse_bool(
        only_failures, "only_failures", "invalid_only_failures"
    )
    parsed_export_type = _parse_optional_sql_int(
        export_type, "export_type", "invalid_export_type"
    )
    parsed_handler_id = _parse_optional_sql_int(
        handler_id, "handler_id", "invalid_handler_id"
    )
    parsed_max_rows = _parse_max_rows(max_rows)
    return IntegrationErrorsRequest(
        start=parsed_start,
        end=parsed_end,
        source=parsed_source,
        only_failures=parsed_only_failures,
        export_type=parsed_export_type,
        handler_id=parsed_handler_id,
        max_rows=parsed_max_rows,
    )


def parse_device_alarm_errors_request(
    start: object,
    end: object,
    *,
    source: object = "all",
    only_active_alarms: object = False,
    device_id: object = None,
    alarm_id: object = None,
    max_rows: object = DEFAULT_MAX_ROWS,
) -> DeviceAlarmErrorsRequest:
    """Validate bounded device and alarm log query parameters."""
    parsed_start, parsed_end = _parse_window(start, end)
    parsed_source = _parse_source(
        source, DEVICE_ALARM_SOURCES, "invalid_source"
    )
    parsed_only_active = _parse_bool(
        only_active_alarms,
        "only_active_alarms",
        "invalid_only_active_alarms",
    )
    parsed_device_id = _parse_optional_sql_int(
        device_id, "device_id", "invalid_device_id"
    )
    parsed_alarm_id = _parse_optional_sql_int(
        alarm_id, "alarm_id", "invalid_alarm_id"
    )
    parsed_max_rows = _parse_max_rows(max_rows)
    return DeviceAlarmErrorsRequest(
        start=parsed_start,
        end=parsed_end,
        source=parsed_source,
        only_active_alarms=parsed_only_active,
        device_id=parsed_device_id,
        alarm_id=parsed_alarm_id,
        max_rows=parsed_max_rows,
    )


# --- safe extraction helpers --------------------------------------------


def _record_value(record: Any, *names: str) -> Any:
    if isinstance(record, Mapping):
        for name in names:
            if name in record:
                return record.get(name)
        return None
    for name in names:
        if hasattr(record, name):
            return getattr(record, name)
    return None


def _coerce_log_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=PLANT_TIMEZONE)
        return value.astimezone(PLANT_TIMEZONE)
    if isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            return None
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return parsed.replace(tzinfo=PLANT_TIMEZONE)
        return parsed.astimezone(PLANT_TIMEZONE)
    return None


def _safe_timestamp(value: Any) -> str | None:
    observed = _coerce_log_time(value)
    return observed.isoformat() if observed is not None else None


def _optional_int_value(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _int_value(value: Any, default: int = 0) -> int:
    parsed = _optional_int_value(value)
    return default if parsed is None else parsed


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _safe_identifier(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or not _SAFE_IDENTIFIER.fullmatch(candidate):
        return None
    return candidate


def _safe_dest_kind(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    normalized = " ".join(text.split()).casefold()
    if normalized in _DEST_KIND_ALLOWLIST:
        return _DEST_KIND_ALLOWLIST[normalized]
    if "://" in text or "@" in text or _IPV4.search(text):
        return None
    parts = re.split(r"[\\/]+", text)
    candidate = parts[-1].strip() if parts else ""
    if not candidate or ":" in candidate:
        return None
    return _safe_identifier(candidate)


def _safe_label(value: Any, limit: int = 120) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.strip().split())
    if not text:
        return None
    if (
        "://" in text
        or "@" in text
        or ":" in text
        or "\\" in text
        or ".." in text
    ):
        return None
    if _IPV4.search(text):
        return None
    tokens: list[str] = []
    for raw in text.split(" "):
        token = raw.strip(".,;()[]{}'\"")
        if not token:
            continue
        if token.count(".") > 1:
            continue
        if not _SAFE_LABEL_TOKEN.fullmatch(token):
            continue
        tokens.append(token)
    if not tokens:
        return None
    return " ".join(tokens)[:limit]


def _extract_http_status_code(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    for pattern in (
        _LEADING_HTTP,
        _PAREN_HTTP,
        _PREFIX_HTTP,
        _STATUS_HTTP,
    ):
        match = pattern.search(text)
        if match is None:
            continue
        code = int(match.group(1))
        if 100 <= code <= 599:
            return code
    return None


def _ws_error_code(
    *,
    status: int,
    retrycount: int,
    responsestatus: str | None,
    lasterror: str | None,
) -> tuple[str, int | None]:
    code = _extract_http_status_code(responsestatus)
    if code is None:
        code = _extract_http_status_code(lasterror)
    combined = f"{responsestatus or ''} {lasterror or ''}".casefold()
    error_text = (lasterror or "").strip()
    if code is not None and 500 <= code <= 599:
        return "ws_http_server_error", code
    if code is not None and 400 <= code <= 499:
        return "ws_http_client_error", code
    if "timed out" in combined or "timeout" in combined:
        return "ws_timeout", code
    if any(
        token in combined
        for token in (
            "unable to connect",
            "connection",
            "socket",
            "name resolution",
        )
    ):
        return "ws_connection_error", code
    if "webexception" in combined or "remote server returned" in combined:
        return "ws_web_exception", code
    if not error_text and (status != 3 or retrycount > 0):
        return "ws_retry_pending", code
    if status == 3 and retrycount == 0 and not error_text:
        return "ws_ok", code
    return "ws_unknown_error", code


def _import_error_code(
    errortext: str,
) -> tuple[str, str | None]:
    lowered = errortext.casefold()
    if "error de programa o inconsistencia" in lowered:
        return "sap_program_or_inconsistency", None
    missing = _MISSING_ELEMENT.search(errortext)
    if missing is not None:
        return "missing_required_element", missing.group(1)
    if "error in data but not halted" in lowered:
        return "data_error_not_halted", None
    if any(
        token in lowered
        for token in ("invalid", "required", "missing", "not found")
    ):
        return "import_validation_error", None
    return "import_generic_error", None


def _export_error_code(errortext: str) -> str:
    lowered = errortext.casefold()
    if (
        "export to web service failed" in lowered
        or "wsexporthandler" in lowered
    ):
        return "ws_export_handler_failed"
    return "export_generic_error"


def _state_category(value: Any) -> str:
    if not isinstance(value, str):
        return "other_state"
    lowered = " ".join(value.casefold().split())
    if not lowered:
        return "other_state"
    if "offline" in lowered or "disconnected" in lowered:
        return "offline"
    if (
        "not responding" in lowered
        or "timeout" in lowered
        or "timed out" in lowered
        or "no response" in lowered
    ):
        return "not_responding"
    if lowered in {"ok", "online"}:
        return "ok_recovered"
    if any(
        token in lowered
        for token in ("error", "fault", "fail", "jam", "alarm")
    ):
        return "error_fault"
    if any(
        token in lowered
        for token in (
            "warning",
            "low",
            "paper",
            "ribbon",
            "head open",
        )
    ):
        return "warning_state"
    return "other_state"


# --- integration analysis -----------------------------------------------


def _ws_summary_view(
    row: Any, *, request: IntegrationErrorsRequest
) -> dict[str, Any] | None:
    export_type = _int_value(_record_value(row, "exporttype", "export_type"))
    if (
        request.export_type is not None
        and export_type != request.export_type
    ):
        return None
    response_text = _record_value(row, "responsestatus", "response_status")
    avg_transfer = _optional_int_value(
        _record_value(row, "avg_transfer_ms")
    )
    max_transfer = _optional_int_value(
        _record_value(row, "max_transfer_ms")
    )
    return {
        "export_type": export_type,
        "status": _int_value(_record_value(row, "status")),
        "count": _int_value(_record_value(row, "count")),
        "retried_count": _int_value(
            _record_value(row, "retried_count")
        ),
        "max_retry": _int_value(_record_value(row, "max_retry")),
        "with_error_count": _int_value(
            _record_value(row, "with_error_count")
        ),
        "avg_transfer_ms": avg_transfer,
        "max_transfer_ms": max_transfer,
        "http_status_code": _extract_http_status_code(response_text),
    }


def _ws_event_view(
    record: Any, observed: datetime, *, error_code: str,
    http_status_code: int | None,
) -> dict[str, Any]:
    return {
        "staging_record_id": _int_value(
            _record_value(record, "record_id", "staging_record_id")
        ),
        "export_type": _int_value(
            _record_value(record, "exporttype", "export_type")
        ),
        "time": observed.isoformat(),
        "status": _int_value(_record_value(record, "status")),
        "retry_count": _int_value(
            _record_value(record, "retrycount", "retry_count")
        ),
        "last_retry": _safe_timestamp(
            _record_value(record, "lastretry", "last_retry")
        ),
        "transfer_time_ms": _optional_int_value(
            _record_value(record, "transfertime_ms", "transfer_time_ms")
        ),
        "http_status_code": http_status_code,
        "error_code": error_code,
        "remediation_hint": _INTEGRATION_REMEDIATION_HINTS[error_code],
    }


def _import_event_view(
    record: Any,
    observed: datetime,
    *,
    error_code: str,
    missing_element: str | None,
) -> dict[str, Any]:
    return {
        "log_id": _int_value(_record_value(record, "log_id")),
        "time": observed.isoformat(),
        "logtype": _optional_int_value(_record_value(record, "logtype")),
        "import_type": _optional_int_value(
            _record_value(record, "importtype", "import_type")
        ),
        "handler_id": _optional_int_value(
            _record_value(record, "importhandler", "handler_id")
        ),
        "import_process": _optional_int_value(
            _record_value(record, "importprocess", "import_process")
        ),
        "import_process_detail": _optional_int_value(
            _record_value(
                record, "importprocessdetail", "import_process_detail"
            )
        ),
        "dest_kind": _safe_dest_kind(
            _record_value(record, "destname", "dest_kind")
        ),
        "field_name": _safe_identifier(
            _record_value(record, "fieldname", "field_name")
        ),
        "missing_element": missing_element,
        "error_code": error_code,
        "remediation_hint": _INTEGRATION_REMEDIATION_HINTS[error_code],
    }


def _export_event_view(
    record: Any, observed: datetime, *, error_code: str
) -> dict[str, Any]:
    return {
        "log_id": _int_value(_record_value(record, "log_id")),
        "time": observed.isoformat(),
        "logtype": _optional_int_value(_record_value(record, "logtype")),
        "handler_id": _optional_int_value(
            _record_value(record, "exporthandler", "handler_id")
        ),
        "dest_kind": _safe_dest_kind(
            _record_value(record, "destname", "dest_kind")
        ),
        "error_code": error_code,
        "remediation_hint": _INTEGRATION_REMEDIATION_HINTS[error_code],
    }


def analyze_integration_errors(
    *,
    ws_summary: Sequence[Any],
    ws_records: Sequence[Any],
    import_records: Sequence[Any],
    export_records: Sequence[Any],
    request: IntegrationErrorsRequest,
    truncated: bool = False,
) -> dict[str, Any]:
    """Classify bounded integration logs into safe structured events."""
    if not isinstance(request, IntegrationErrorsRequest):
        raise ObservabilityQueryError(
            "invalid_request",
            "request must be an IntegrationErrorsRequest",
        )

    include_ws = request.source in ("all", "ws_staging")
    include_import = request.source in ("all", "import_logs")
    include_export = request.source in ("all", "export_logs")

    ws_summary_views: list[dict[str, Any]] = []
    if include_ws:
        for row in ws_summary:
            view = _ws_summary_view(row, request=request)
            if view is not None:
                ws_summary_views.append(view)

    ws_matched: list[tuple[datetime, int, dict[str, Any]]] = []
    if include_ws:
        for record in ws_records:
            observed = _coerce_log_time(
                _record_value(record, "time")
            )
            if observed is None:
                continue
            if not request.start <= observed < request.end:
                continue
            export_type = _int_value(
                _record_value(record, "exporttype", "export_type")
            )
            if (
                request.export_type is not None
                and export_type != request.export_type
            ):
                continue
            status = _int_value(_record_value(record, "status"))
            retrycount = _int_value(
                _record_value(record, "retrycount", "retry_count")
            )
            responsestatus = _optional_text(
                _record_value(
                    record, "responsestatus", "response_status"
                )
            )
            lasterror = _optional_text(
                _record_value(record, "lasterror", "last_error")
            )
            error_code, http_status_code = _ws_error_code(
                status=status,
                retrycount=retrycount,
                responsestatus=responsestatus,
                lasterror=lasterror,
            )
            if request.only_failures and error_code == "ws_ok":
                continue
            event = _ws_event_view(
                record,
                observed,
                error_code=error_code,
                http_status_code=http_status_code,
            )
            ws_matched.append(
                (observed, event["staging_record_id"], event)
            )

    import_matched: list[tuple[datetime, int, dict[str, Any]]] = []
    if include_import:
        for record in import_records:
            observed = _coerce_log_time(
                _record_value(record, "time")
            )
            if observed is None:
                continue
            if not request.start <= observed < request.end:
                continue
            handler_id = _optional_int_value(
                _record_value(record, "importhandler", "handler_id")
            )
            if (
                request.handler_id is not None
                and handler_id != request.handler_id
            ):
                continue
            errortext = _optional_text(
                _record_value(record, "errortext", "error_text")
            ) or ""
            error_code, missing_element = _import_error_code(errortext)
            event = _import_event_view(
                record,
                observed,
                error_code=error_code,
                missing_element=missing_element,
            )
            import_matched.append(
                (observed, event["log_id"], event)
            )

    export_matched: list[tuple[datetime, int, dict[str, Any]]] = []
    if include_export:
        for record in export_records:
            observed = _coerce_log_time(
                _record_value(record, "time")
            )
            if observed is None:
                continue
            if not request.start <= observed < request.end:
                continue
            handler_id = _optional_int_value(
                _record_value(record, "exporthandler", "handler_id")
            )
            if (
                request.handler_id is not None
                and handler_id != request.handler_id
            ):
                continue
            errortext = _optional_text(
                _record_value(record, "errortext", "error_text")
            ) or ""
            error_code = _export_error_code(errortext)
            event = _export_event_view(
                record, observed, error_code=error_code
            )
            export_matched.append((observed, event["log_id"], event))

    ws_matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    import_matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    export_matched.sort(key=lambda item: (item[0], item[1]), reverse=True)

    max_rows = request.max_rows
    was_truncated = bool(
        truncated
        or len(ws_summary_views) > max_rows
        or len(ws_matched) > max_rows
        or len(import_matched) > max_rows
        or len(export_matched) > max_rows
    )
    selected_ws_summary = ws_summary_views[:max_rows]
    selected_ws = [item[2] for item in ws_matched[:max_rows]]
    selected_import = [item[2] for item in import_matched[:max_rows]]
    selected_export = [item[2] for item in export_matched[:max_rows]]

    import_summary_by_error_code: dict[str, int] = {}
    import_summary_by_handler: dict[str, int] = {}
    for event in selected_import:
        code = event["error_code"]
        import_summary_by_error_code[code] = (
            import_summary_by_error_code.get(code, 0) + 1
        )
        handler_key = (
            str(event["handler_id"])
            if event["handler_id"] is not None
            else "unknown"
        )
        import_summary_by_handler[handler_key] = (
            import_summary_by_handler.get(handler_key, 0) + 1
        )

    export_summary_by_error_code: dict[str, int] = {}
    for event in selected_export:
        code = event["error_code"]
        export_summary_by_error_code[code] = (
            export_summary_by_error_code.get(code, 0) + 1
        )

    has_evidence = bool(
        selected_ws_summary
        or selected_ws
        or selected_import
        or selected_export
    )
    return {
        "status": "ok" if has_evidence else "no_matching_evidence",
        "start": request.start.isoformat(),
        "end": request.end.isoformat(),
        "source": request.source,
        "only_failures": request.only_failures,
        "export_type": request.export_type,
        "handler_id": request.handler_id,
        "max_rows": request.max_rows,
        "half_open": True,
        "ws_staging_summary": selected_ws_summary,
        "ws_events": selected_ws,
        "import_events": selected_import,
        "export_events": selected_export,
        "import_summary_by_error_code": dict(
            sorted(import_summary_by_error_code.items())
        ),
        "import_summary_by_handler": dict(
            sorted(import_summary_by_handler.items())
        ),
        "export_summary_by_error_code": dict(
            sorted(export_summary_by_error_code.items())
        ),
        "totals": {
            "ws_summary_rows": len(selected_ws_summary),
            "ws_events": len(selected_ws),
            "import_events": len(selected_import),
            "export_events": len(selected_export),
            "events": (
                len(selected_ws)
                + len(selected_import)
                + len(selected_export)
            ),
        },
        "truncated": was_truncated,
        "warning": INTEGRATION_LOG_WARNING,
    }


# --- device and alarm analysis ------------------------------------------


def _safe_alarm_code(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if _SAFE_ALARM_CODE.fullmatch(candidate):
        return candidate
    return _safe_label(candidate)


def _alarm_event_view(
    record: Any,
    observed: datetime,
    *,
    event_id: int,
    alarm_id: int,
    category: str,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "time": observed.isoformat(),
        "alarm_id": alarm_id,
        "alarm_code": _safe_alarm_code(
            _record_value(record, "alarm_code")
        ),
        "alarm_name": _safe_label(
            _record_value(record, "alarm_name")
        ),
        "alarm_level": _optional_int_value(
            _record_value(record, "alarm_level")
        ),
        "alarm_on": bool(_record_value(record, "alarm_on")),
        "state": _optional_int_value(_record_value(record, "state")),
        "state_category": category,
    }


def _device_event_view(
    record: Any,
    observed: datetime,
    *,
    log_id: int,
    device_id: int,
) -> dict[str, Any]:
    return {
        "log_id": log_id,
        "time": observed.isoformat(),
        "device_id": device_id,
        "device_name": _safe_label(
            _record_value(record, "device_name", "name")
        ),
        "device_type": _optional_int_value(
            _record_value(record, "device_type", "devicetype")
        ),
        "status": _int_value(_record_value(record, "status")),
    }


def analyze_device_alarm_errors(
    *,
    alarm_records: Sequence[Any],
    device_records: Sequence[Any],
    request: DeviceAlarmErrorsRequest,
    truncated: bool = False,
) -> dict[str, Any]:
    """Classify bounded alarms and device log rows into safe rollups."""
    if not isinstance(request, DeviceAlarmErrorsRequest):
        raise ObservabilityQueryError(
            "invalid_request",
            "request must be a DeviceAlarmErrorsRequest",
        )

    include_alarms = request.source in ("all", "alarms")
    include_devices = request.source in ("all", "device_log")

    alarm_matched: list[
        tuple[datetime, int, dict[str, Any], Any, str]
    ] = []
    if include_alarms:
        for record in alarm_records:
            observed = _coerce_log_time(
                _record_value(record, "time")
            )
            if observed is None:
                continue
            if not request.start <= observed < request.end:
                continue
            alarm_on = bool(_record_value(record, "alarm_on"))
            if request.only_active_alarms and not alarm_on:
                continue
            alarm_id = _int_value(_record_value(record, "alarm_id"))
            if (
                request.alarm_id is not None
                and alarm_id != request.alarm_id
            ):
                continue
            event_id = _int_value(
                _record_value(record, "event_id")
            )
            category = _state_category(
                _record_value(
                    record,
                    "state_short_description",
                    "stateshortdescription",
                )
            )
            event = _alarm_event_view(
                record,
                observed,
                event_id=event_id,
                alarm_id=alarm_id,
                category=category,
            )
            alarm_matched.append(
                (observed, event_id, event, record, category)
            )

    device_matched: list[
        tuple[datetime, int, dict[str, Any], Any]
    ] = []
    if include_devices:
        for record in device_records:
            observed = _coerce_log_time(
                _record_value(record, "time")
            )
            if observed is None:
                continue
            if not request.start <= observed < request.end:
                continue
            device_id = _int_value(
                _record_value(record, "device_id")
            )
            if (
                request.device_id is not None
                and device_id != request.device_id
            ):
                continue
            log_id = _int_value(_record_value(record, "log_id"))
            event = _device_event_view(
                record,
                observed,
                log_id=log_id,
                device_id=device_id,
            )
            device_matched.append((observed, log_id, event, record))

    max_rows = request.max_rows
    was_truncated = bool(
        truncated
        or len(alarm_matched) > max_rows
        or len(device_matched) > max_rows
    )

    alarms_grouped: dict[int, list[tuple[datetime, int, dict[str, Any], Any, str]]] = {}
    for item in alarm_matched:
        alarms_grouped.setdefault(item[2]["alarm_id"], []).append(item)

    alarm_rollups: list[dict[str, Any]] = []
    for alarm_id, items in alarms_grouped.items():
        items.sort(key=lambda item: (item[0], item[1]))
        state_categories: dict[str, int] = {}
        alarm_on_count = 0
        latest_code: str | None = None
        latest_name: str | None = None
        latest_level: int | None = None
        for observed, event_id, event, record, category in items:
            state_categories[category] = (
                state_categories.get(category, 0) + 1
            )
            if event["alarm_on"]:
                alarm_on_count += 1
            if event["alarm_code"] is not None:
                latest_code = event["alarm_code"]
            if event["alarm_name"] is not None:
                latest_name = event["alarm_name"]
            if event["alarm_level"] is not None:
                latest_level = event["alarm_level"]
        latest = items[-1]
        latest_event = latest[2]
        clear_count = len(items) - alarm_on_count
        alarm_rollups.append(
            {
                "alarm_id": alarm_id,
                "alarm_code": latest_code,
                "alarm_name": latest_name,
                "alarm_level": latest_level,
                "alarm_on_count": alarm_on_count,
                "alarm_clear_count": clear_count,
                "total_events": len(items),
                "flapping_detected": (
                    alarm_on_count >= 3 and clear_count >= 3
                ),
                "state_categories": dict(sorted(state_categories.items())),
                "latest_state_category": latest_event["state_category"],
                "latest_alarm_on": latest_event["alarm_on"],
                "latest_time": latest_event["time"],
            }
        )
    alarm_rollups.sort(
        key=lambda item: (-item["total_events"], item["alarm_id"])
    )
    was_truncated = bool(was_truncated or len(alarm_rollups) > max_rows)
    # ponytail: rollups capped at max_rows; add separate rollup limit only if callers need more than event page size
    alarm_rollups = alarm_rollups[:max_rows]

    alarm_matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    alarm_events = [item[2] for item in alarm_matched[:max_rows]]

    devices_grouped: dict[int, list[tuple[datetime, int, dict[str, Any], Any]]] = {}
    for item in device_matched:
        devices_grouped.setdefault(item[2]["device_id"], []).append(item)

    device_rollups: list[dict[str, Any]] = []
    for device_id, items in devices_grouped.items():
        items.sort(key=lambda item: (item[0], item[1]))
        status_counts: dict[str, int] = {}
        latest_name: str | None = None
        latest_type: int | None = None
        for observed, log_id, event, record in items:
            status_key = str(event["status"])
            status_counts[status_key] = (
                status_counts.get(status_key, 0) + 1
            )
            if event["device_name"] is not None:
                latest_name = event["device_name"]
            if event["device_type"] is not None:
                latest_type = event["device_type"]
        latest_event = items[-1][2]
        device_rollups.append(
            {
                "device_id": device_id,
                "device_name": latest_name,
                "device_type": latest_type,
                "status_counts": dict(sorted(status_counts.items())),
                "total_events": len(items),
                "latest_status": latest_event["status"],
                "latest_time": latest_event["time"],
            }
        )
    device_rollups.sort(
        key=lambda item: (-item["total_events"], item["device_id"])
    )
    was_truncated = bool(was_truncated or len(device_rollups) > max_rows)
    device_rollups = device_rollups[:max_rows]

    device_matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    device_events = [item[2] for item in device_matched[:max_rows]]

    has_evidence = bool(
        alarm_rollups or alarm_events or device_rollups or device_events
    )
    return {
        "status": "ok" if has_evidence else "no_matching_evidence",
        "start": request.start.isoformat(),
        "end": request.end.isoformat(),
        "source": request.source,
        "only_active_alarms": request.only_active_alarms,
        "device_id": request.device_id,
        "alarm_id": request.alarm_id,
        "max_rows": request.max_rows,
        "half_open": True,
        "alarm_rollups": alarm_rollups,
        "alarm_events": alarm_events,
        "device_rollups": device_rollups,
        "device_events": device_events,
        "totals": {
            "alarms": len(alarm_rollups),
            "alarm_events": len(alarm_events),
            "devices": len(device_rollups),
            "device_events": len(device_events),
        },
        "truncated": was_truncated,
        "warning": ALARM_LOG_WARNING,
    }
