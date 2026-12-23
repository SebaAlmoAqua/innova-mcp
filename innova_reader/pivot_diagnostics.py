"""Pure PivotGrid report metadata and Innova system log diagnostics.

No database, network, or filesystem access lives here. Callers hand in plain
catalog nodes or typed log records; this module validates requests, parses
report XML with hardened limits, summarizes PivotGrid configuration, runs
deterministic static findings, and classifies runtime system errors and
warnings without ever echoing raw SQL, raw scripts, raw log text, computers,
usernames, or workstation hostnames.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from . import catalog, report_engine
from .catalog import Node

REPORT_REVEAL_SOURCE_ENV = "INNOVA_REPORT_REVEAL_SOURCE"
SYSTEM_LOGS_ENV = "INNOVA_SYSTEM_LOGS"
PIVOT_DIAGNOSTICS_WARNING = (
    "Historical read-only PivotGrid/report metadata and system log"
    " diagnostics from the replica; verify live Innova before editing or"
    " sharing/unsharing reports."
)
SYSTEM_LOG_WARNING = (
    "Historical read-only Innova system log evidence from the replica; only"
    " structured safe fields are returned, never raw messages, stack traces,"
    " computers, usernames or workstation hostnames, and it does not prove a"
    " live root cause."
)

DEFAULT_ERROR_MAX_ROWS = 50
MAX_ERROR_ROWS = 100
MAX_WINDOW = timedelta(hours=6)
PLANT_TIMEZONE = timezone(timedelta(hours=-3))
PLANT_OFFSET = "-03:00"

SYSTEM_LOG_CATEGORIES = (
    "all",
    "pivot_script",
    "ws_export",
    "query",
    "ui_criteria",
    "ui_plugin",
    "server_internal",
    "scale_script",
    "other",
)
SYSTEM_LOG_TYPES = ("all", "error", "warning", "info")
_LOG_TYPE_CODES = {"error": 3, "warning": 2, "info": 1}
_LOG_TYPE_SEVERITIES = {3: "error", 2: "warning", 1: "info"}

MAX_SQL_INT = 2_147_483_647
_MAX_XML_BYTES = 2_000_000
_MAX_XML_DEPTH = 32
_MAX_XML_ELEMENTS = 50_000
_MAX_ESCAPE_LAYERS = 4
_MAX_LOG_SCAN = 8192
_MAX_APP_LENGTH = 80
_MAX_OBJ_CONTAINS = 120
_TRUTHY = {"1", "true", "yes", "on"}
_ISO_PLANT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?-03:00\Z"
)
_EXCEPTION_TYPE_PATTERN = re.compile(r"Exception type is ([A-Za-z0-9_.]+)")
_QUALIFIED_EXCEPTION_PATTERN = re.compile(
    r"\b((?:System|Microsoft)(?:\.[A-Za-z0-9_]+)+)\b"
)
_KNOWN_EXCEPTION_PATTERN = re.compile(
    r"\b(MissingMemberException|AttributeError|SyntaxError|NameError|TypeError"
    r"|KeyError|ZeroDivisionError|ValueError|IndexError|WebException"
    r"|ReflectionTypeLoadException|SqlException|ArgumentException)\b"
)
_EVENT_ARGS_PATTERN = re.compile(
    r"['\"]([A-Za-z0-9_]{1,120}EventArgs)['\"]\s+object"
)
_EVENT_ARGS_FALLBACK = re.compile(r"\b([A-Za-z0-9_]{1,120}EventArgs)\b")
_MISSING_ATTRIBUTE_PATTERN = re.compile(
    r"has no attribute ['\"]?([A-Za-z0-9_]{1,64})['\"]?", re.IGNORECASE
)
_STAGING_RECORD_PATTERN = re.compile(
    r"Staging\s+Record\s+Id\s*[:=#]?\s*(\d{1,18})", re.IGNORECASE
)
_SAFE_CLASS_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,119}")
_SAFE_COMPONENT_PATTERN = re.compile(r"[A-Za-z0-9_]{1,120}")
_DISPLAY_TEXT_ATTR = re.compile(r"\.DisplayText\b")
_CUSTOM_VALUE_ATTR = re.compile(r"\.CustomValue\b")

_REMEDIATION_HINTS = {
    "pivot_totals_missing_display_text": (
        "TotalsCalculation receives PivotGridCustomSummaryEventArgs and must"
        " assign e.CustomValue; it must not use e.DisplayText."
    ),
    "pivot_script_missing_member": (
        "Verify the event args type and member name used by the report script"
        " before editing Innova."
    ),
    "pivot_script_exception": (
        "Review the structured report script exception signature and reproduce"
        " after a scoped change."
    ),
    "ws_export_web_exception": (
        "Check web service availability and connectivity before retrying the"
        " staging export; verify live Innova before operational changes."
    ),
    "query_execution_exception": (
        "Review the report query definition and its filters; verify live Innova"
        " before operational changes."
    ),
    "ui_missing_criteria": (
        "Review the form filter criteria configuration and re-save the report"
        " criteria mapping."
    ),
    "ui_assembly_loader_exception": (
        "Verify the installed Innova client plugins and assemblies match the"
        " expected deployment."
    ),
    "server_internal_error": (
        "Inspect the server-side configuration and service health; this"
        " signature does not prove a specific root cause."
    ),
    "scale_scripting_error": (
        "Review the scale terminal script configuration and reproduce after a"
        " scoped change."
    ),
    "generic_error": (
        "Review the structured error signature and surrounding events before"
        " taking action."
    ),
    "generic_warning": (
        "Review the structured warning signature and surrounding events before"
        " taking action."
    ),
    "generic_info": (
        "Informational historical log signature only; no action is inferred."
    ),
}


class PivotDiagnosticsError(ValueError):
    """Typed rejection for caller-supplied PivotGrid diagnostics parameters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


class PivotDiagnosticsQueryError(ValueError):
    """Typed rejection for caller-supplied system log query parameters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


class _InvalidXml(Exception):
    """Internal typed rejection that never carries raw XML content."""


@dataclass(frozen=True)
class SystemLogRecord:
    """Typed ``dbo.base_log`` row before safe classification."""

    log_id: int
    time: datetime | str
    logtype: int | None
    application: str | None = None
    obj: str | None = None
    message: str | None = None
    info: str | None = None


@dataclass(frozen=True)
class SystemLogErrorsRequest:
    """Validated half-open plant-local window and bounded filters."""

    start: datetime
    end: datetime
    category: str = "all"
    logtype: str = "all"
    obj_contains: str | None = None
    max_rows: int = DEFAULT_ERROR_MAX_ROWS


def _truthy_env(
    name: str, environ: Mapping[str, str] | None = None
) -> bool:
    source = os.environ if environ is None else environ
    raw = source.get(name)
    return isinstance(raw, str) and raw.strip().lower() in _TRUTHY


def report_source_reveal_allowed(
    environ: Mapping[str, str] | None = None,
) -> bool:
    """True only when the local operator opted in to source reveal."""
    return _truthy_env(REPORT_REVEAL_SOURCE_ENV, environ)


def system_logs_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to system log reads."""
    return _truthy_env(SYSTEM_LOGS_ENV, environ)


def logtype_code(logtype: str) -> int | None:
    """Map an allowlisted log type name to Innova ``logtype`` code."""
    return _LOG_TYPE_CODES.get(logtype)


def validate_inspect_arguments(
    *,
    guiitem: object,
    include_source: object = False,
    reveal_source: object = False,
) -> tuple[int, bool, bool]:
    """Validate report inspection arguments before any source access."""
    if (
        isinstance(guiitem, bool)
        or not isinstance(guiitem, int)
        or not 1 <= guiitem <= MAX_SQL_INT
    ):
        raise PivotDiagnosticsError(
            "invalid_guiitem", "guiitem must be a positive SQL integer"
        )
    if not isinstance(include_source, bool):
        raise PivotDiagnosticsError(
            "invalid_request", "include_source must be a boolean"
        )
    if not isinstance(reveal_source, bool):
        raise PivotDiagnosticsError(
            "invalid_request", "reveal_source must be a boolean"
        )
    return guiitem, include_source, reveal_source


# --- hardened XML parsing ----------------------------------------------


def _check_forbidden_declarations(candidate: str) -> None:
    lowered = candidate.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise _InvalidXml()


def _strict_parse_xml(candidate: str) -> ET.Element:
    if len(candidate.encode("utf-8")) > _MAX_XML_BYTES:
        raise _InvalidXml()
    _check_forbidden_declarations(candidate)
    try:
        root = ET.fromstring(candidate)
    except (ET.ParseError, ValueError):
        raise _InvalidXml() from None
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > _MAX_XML_ELEMENTS or depth > _MAX_XML_DEPTH:
            raise _InvalidXml()
        for child in list(element):
            stack.append((child, depth + 1))
    return root


def _parse_escaped_documents(text: str, depth: int) -> list[ET.Element]:
    if depth <= 0:
        return []
    candidate = text.strip()
    if not candidate.startswith("<"):
        return []
    last_error: _InvalidXml | None = None
    for _ in range(_MAX_ESCAPE_LAYERS):
        try:
            root = _strict_parse_xml(candidate)
        except _InvalidXml as exc:
            last_error = exc
            unescaped = html.unescape(candidate)
            if unescaped == candidate:
                raise
            candidate = unescaped
            continue
        documents = [root]
        for element in root.iter():
            child_text = (element.text or "").strip()
            if child_text.startswith("<"):
                documents.extend(
                    _parse_escaped_documents(child_text, depth - 1)
                )
        return documents
    if last_error is not None:
        raise last_error
    return []


def _parse_xml_documents(xmldata: object) -> list[ET.Element]:
    if not isinstance(xmldata, str) or not xmldata.strip():
        return []
    root = _strict_parse_xml(xmldata.strip())
    documents = [root]
    for element in root.iter():
        child_text = (element.text or "").strip()
        if child_text.startswith("<"):
            documents.extend(
                _parse_escaped_documents(child_text, _MAX_ESCAPE_LAYERS - 1)
            )
    return documents


def _name(element: ET.Element) -> str:
    return catalog._name(element)


def _direct_child(scope: ET.Element, name: str) -> ET.Element | None:
    target = name.lower()
    for child in scope:
        if _name(child).lower() == target:
            return child
    return None


def _descendant_first(scope: ET.Element, name: str) -> ET.Element | None:
    target = name.lower()
    for element in scope.iter():
        if element is scope:
            continue
        if _name(element).lower() == target:
            return element
    return None


def _scope_raw_text(scope: ET.Element, name: str) -> str | None:
    child = _direct_child(scope, name)
    if child is None:
        child = _descendant_first(scope, name)
    if child is None:
        return None
    return child.text or ""


def _scope_text(scope: ET.Element, name: str) -> str | None:
    raw = _scope_raw_text(scope, name)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _iter_named(documents: Sequence[ET.Element], name: str):
    target = name.lower()
    for root in documents:
        for element in root.iter():
            if _name(element).lower() == target:
                yield element


def _has_named(documents: Sequence[ET.Element], name: str) -> bool:
    for _ in _iter_named(documents, name):
        return True
    return False


def _first_text(documents: Sequence[ET.Element], name: str) -> str | None:
    for element in _iter_named(documents, name):
        text = (element.text or "").strip()
        if text:
            return text
    return None


def _parse_optional_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    value = raw.strip().lower()
    if not value:
        return None
    if value in {"true", "1", "yes", "on"}:
        return True
    if value in {"false", "0", "no", "off"}:
        return False
    return None


def _parse_number(raw: str | None) -> int | float | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return None


def _parse_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


# --- PivotGrid extraction ----------------------------------------------


def _extract_sql_raw(documents: Sequence[ET.Element]) -> str | None:
    for element in _iter_named(documents, "Sql"):
        raw = element.text or ""
        if raw.strip():
            return raw
    return None


def extract_report_xml_fields(xmldata: object) -> dict[str, Any]:
    """Extract SQL statements and PivotGrid/layout/filter field names safely.

    Uses hardened XML parsing that rejects DTD/ENTITY declarations and bounded
    nesting/element limits. Never returns raw scripts or raw XML payloads;
    returns empty collections on invalid XML so offline indexing stays resilient.
    """
    empty: dict[str, Any] = {
        "sql_statements": [],
        "pivot_columns": [],
        "layout_fields": [],
        "filters": [],
    }
    if not isinstance(xmldata, str) or not xmldata.strip():
        return empty
    try:
        documents = _parse_xml_documents(xmldata)
    except _InvalidXml:
        return empty
    if not documents:
        return empty

    sql_statements: list[str] = []
    seen_sql: set[str] = set()
    for element in _iter_named(documents, "Sql"):
        raw = "".join(element.itertext())
        if raw.strip() and raw not in seen_sql:
            seen_sql.add(raw)
            sql_statements.append(raw)

    pivot_columns: list[str] = []
    seen_pivot: set[str] = set()
    for setup in _iter_named(documents, "PivotGridFieldSetup"):
        col = _scope_text(setup, "PivotGridColumnName")
        if col and col.casefold() not in seen_pivot:
            seen_pivot.add(col.casefold())
            pivot_columns.append(col)

    layout_fields = [
        (item["field_name"], item["caption"])
        for item in _extract_layout_fields(documents)
        if isinstance(item.get("field_name"), str) and item["field_name"]
    ]
    filters = _extract_filters(documents)
    return {
        "sql_statements": sql_statements,
        "pivot_columns": pivot_columns,
        "layout_fields": layout_fields,
        "filters": filters,
    }


def _extract_filters(documents: Sequence[ET.Element]) -> list[dict[str, str]]:
    filters: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for element in _iter_named(documents, "Mp5PivotGridGridFilter"):
        parsed = report_engine._parse_filter_element(element)
        if parsed is None:
            continue
        key = (parsed.param_name, parsed.table_name, parsed.column_name)
        if key in seen:
            continue
        seen.add(key)
        filters.append(
            {
                "param_name": parsed.param_name,
                "table_name": parsed.table_name,
                "column_name": parsed.column_name,
            }
        )
    return filters


def _filter_strings(filters: Sequence[Mapping[str, str]]) -> list[str]:
    return [
        f"{item['param_name']}:{item['table_name']}.{item['column_name']}"
        for item in filters
    ]


def _extract_tables(sql: str | None) -> list[str]:
    if not sql:
        return []
    scanned = report_engine._scan_sql(sql)
    return list(report_engine._extract_tables(scanned.code))


def _extract_layout_fields(
    documents: Sequence[ET.Element],
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for root in documents:
        for control in root.iter():
            if not any(
                _name(child).lower() == "fieldname" for child in control
            ):
                continue
            field_name = _scope_text(control, "FieldName")
            if not field_name:
                continue
            item_name = _name(control)
            name = _scope_text(control, "Name")
            caption = _scope_text(control, "Caption")
            area_child = _direct_child(control, "Area")
            area_text = (
                (area_child.text or "").strip()
                if area_child is not None
                else ""
            )
            if area_text:
                area = area_text
                area_explicit = True
            else:
                area = "FilterArea"
                area_explicit = False
            area_index = _parse_int(_scope_text(control, "AreaIndex"))
            visible_text = _scope_text(control, "Visible")
            if visible_text is None:
                visible = True
            else:
                parsed_visible = _parse_optional_bool(visible_text)
                visible = True if parsed_visible is None else parsed_visible
            summary_type = _scope_text(control, "SummaryType")
            format_string = None
            format_type = None
            cell_format = _direct_child(control, "CellFormat")
            if cell_format is not None:
                format_string = _scope_text(cell_format, "FormatString")
                format_type = _scope_text(cell_format, "FormatType")
            key = (
                item_name,
                name,
                field_name,
                caption,
                area,
                area_explicit,
                area_index,
                visible,
                summary_type,
                format_string,
                format_type,
            )
            if key in seen:
                continue
            seen.add(key)
            fields.append(
                {
                    "item_name": item_name,
                    "name": name,
                    "field_name": field_name,
                    "caption": caption,
                    "area": area,
                    "area_explicit": area_explicit,
                    "area_index": area_index,
                    "visible": visible,
                    "summary_type": summary_type,
                    "format_string": format_string,
                    "format_type": format_type,
                }
            )
    return fields


def _script_summary(
    element: ET.Element | None, *, source_revealed: bool
) -> tuple[dict[str, Any], str, bool]:
    if element is None:
        raw_script = ""
        is_active = False
    else:
        raw_script = _scope_raw_text(element, "Script") or ""
        is_active = (
            _parse_optional_bool(_scope_text(element, "IsActive")) is True
        )
    has_script = bool(raw_script.strip())
    summary: dict[str, Any] = {
        "is_active": is_active,
        "has_script": has_script,
        "script_length": len(raw_script),
        "script_sha256": (
            hashlib.sha256(raw_script.encode("utf-8")).hexdigest()
            if has_script
            else None
        ),
    }
    if source_revealed:
        summary["script_text"] = raw_script
    return summary, raw_script, is_active


def _extract_grid_columns(
    documents: Sequence[ET.Element], *, source_revealed: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    columns: list[dict[str, Any]] = []
    script_details: list[dict[str, Any]] = []
    for setup in _iter_named(documents, "PivotGridFieldSetup"):
        column_name = _scope_text(setup, "PivotGridColumnName")
        yield_scope = _descendant_first(setup, "YieldColumnCalculations")
        if yield_scope is None:
            yield_scope = setup
        total_yield_column = _scope_text(yield_scope, "TotalYieldColumn")
        divider_column = _scope_text(yield_scope, "DividerColumn")
        yield_calculations = {
            "total_yield_column": total_yield_column,
            "divider_column": divider_column,
            "multiplication_factor": _parse_number(
                _scope_text(yield_scope, "MultiplicationFactor")
            ),
            "addition_constant": _parse_number(
                _scope_text(yield_scope, "AdditionConstant")
            ),
            "summarize_divider": _parse_optional_bool(
                _scope_text(yield_scope, "SummarizeDivider")
            ),
            "summarize_yield": _parse_optional_bool(
                _scope_text(yield_scope, "SummarizeYield")
            ),
            "configured": bool(total_yield_column or divider_column),
        }
        cell_element = _descendant_first(setup, "CellCalculation")
        totals_element = _descendant_first(setup, "TotalsCalculation")
        cell_summary, cell_raw, cell_active = _script_summary(
            cell_element, source_revealed=source_revealed
        )
        totals_summary, totals_raw, totals_active = _script_summary(
            totals_element, source_revealed=source_revealed
        )
        columns.append(
            {
                "column_name": column_name,
                "summary_type": _scope_text(setup, "SummaryType"),
                "summary_display_type": _scope_text(
                    setup, "SummaryDisplayType"
                ),
                "format_string": _scope_text(
                    setup, "CellFormatFormatString"
                ),
                "format_type": _scope_text(setup, "CellFormatFormatType"),
                "allowed_areas": _scope_text(setup, "AllowedAreas"),
                "totals_visibility": _scope_text(setup, "TotalsVisibility"),
                "running_total": _parse_optional_bool(
                    _scope_text(setup, "RunningTotal")
                ),
                "show_values": _parse_optional_bool(
                    _scope_text(setup, "ShowValues")
                ),
                "show_totals": _parse_optional_bool(
                    _scope_text(setup, "ShowTotals")
                ),
                "show_grand_total": _parse_optional_bool(
                    _scope_text(setup, "ShowGrandTotal")
                ),
                "show_custom_totals": _parse_optional_bool(
                    _scope_text(setup, "ShowCustomTotals")
                ),
                "yield_calculations": yield_calculations,
                "cell_calculation": cell_summary,
                "totals_calculation": totals_summary,
            }
        )
        script_details.append(
            {
                "column_name": column_name,
                "cell_raw": cell_raw,
                "cell_active": cell_active,
                "cell_has_script": cell_summary["has_script"],
                "totals_raw": totals_raw,
                "totals_active": totals_active,
                "totals_has_script": totals_summary["has_script"],
            }
        )
    return columns, script_details


def _finding(
    code: str, severity: str, field: str | None, detail: str
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "field": field,
        "detail": detail,
    }


def _build_findings(
    *,
    shared: bool,
    has_layout: bool,
    has_columns: bool,
    layout_fields: Sequence[dict[str, Any]],
    script_details: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if shared:
        findings.append(
            _finding(
                "shared_guiitem",
                "warning",
                None,
                "Form item is shared by multiple menu nodes; edits affect"
                " every listed menu path.",
            )
        )
    if not has_layout and not has_columns:
        findings.append(
            _finding(
                "empty_guiitem",
                "warning",
                None,
                "Report XML is missing or has neither GridLayout nor"
                " GridColumns definitions.",
            )
        )

    for detail in script_details:
        column_name = detail["column_name"]
        if _DISPLAY_TEXT_ATTR.search(detail["totals_raw"]):
            findings.append(
                _finding(
                    "totals_script_uses_display_text",
                    "error",
                    column_name,
                    "TotalsCalculation receives PivotGridCustomSummaryEventArgs"
                    " and must assign e.CustomValue, not e.DisplayText.",
                )
            )
        if _CUSTOM_VALUE_ATTR.search(detail["cell_raw"]):
            findings.append(
                _finding(
                    "cell_script_uses_custom_value",
                    "error",
                    column_name,
                    "CellCalculation receives cell display event args and must"
                    " assign e.DisplayText, not e.CustomValue.",
                )
            )
        if detail["cell_active"] and not detail["cell_has_script"]:
            findings.append(
                _finding(
                    "active_script_empty",
                    "warning",
                    column_name,
                    "CellCalculation is active but has an empty script body.",
                )
            )
        if detail["totals_active"] and not detail["totals_has_script"]:
            findings.append(
                _finding(
                    "active_script_empty",
                    "warning",
                    column_name,
                    "TotalsCalculation is active but has an empty script body.",
                )
            )

    layout_by_field = {
        item["field_name"].casefold(): item
        for item in layout_fields
        if isinstance(item.get("field_name"), str)
    }
    column_names = {
        item["column_name"].casefold()
        for item in script_details
        if isinstance(item.get("column_name"), str)
    }
    flagged_filter_area: set[str] = set()
    for item in script_details:
        column_name = item["column_name"]
        if not column_name:
            continue
        key = column_name.casefold()
        layout_item = layout_by_field.get(key)
        if layout_item is None:
            findings.append(
                _finding(
                    "grid_column_missing_from_layout",
                    "warning",
                    column_name,
                    f"Grid column '{column_name}' is not present in GridLayout"
                    " fields.",
                )
            )
        elif layout_item["area"] == "FilterArea":
            findings.append(
                _finding(
                    "grid_column_in_filter_area",
                    "warning",
                    column_name,
                    f"Grid column '{column_name}' is in FilterArea.",
                )
            )
            flagged_filter_area.add(key)

    for item in layout_fields:
        field_name = item["field_name"]
        key = field_name.casefold()
        if (
            item["area"] == "FilterArea"
            and key not in flagged_filter_area
            and (key in column_names or bool(item.get("summary_type")))
        ):
            findings.append(
                _finding(
                    "grid_column_in_filter_area",
                    "warning",
                    field_name,
                    f"Summary or grid column '{field_name}' is in FilterArea.",
                )
            )
            flagged_filter_area.add(key)
        if item["area"] != "DataArea":
            continue
        if key not in column_names:
            findings.append(
                _finding(
                    "data_field_missing_grid_column",
                    "info",
                    field_name,
                    f"DataArea field '{field_name}' has no GridColumns entry.",
                )
            )
    return findings


def _menu_paths(
    matching: Sequence[Node], all_nodes: Sequence[Node]
) -> list[dict[str, Any]]:
    by_node = {node.guinode: node for node in all_nodes}
    paths: list[dict[str, Any]] = []
    for node in matching:
        trail: list[str] = []
        seen: set[int] = set()
        current: Node | None = node
        while current is not None and current.guinode not in seen:
            seen.add(current.guinode)
            trail.append(current.displayname)
            current = (
                by_node.get(current.parent)
                if current.parent is not None
                else None
            )
        trail.reverse()
        paths.append(
            {
                "guinode": node.guinode,
                "code": node.controllerextclass,
                "name": node.displayname,
                "path": trail,
            }
        )
    return paths


def inspect_pivot_report(
    nodes: Sequence[Node],
    *,
    guiitem: int,
    include_source: bool = False,
    reveal_source: bool = False,
) -> dict[str, Any]:
    """Inspect PivotGrid metadata and deterministic static findings.

    Raw SQL and IronPython script text are returned only when BOTH
    ``include_source`` and ``reveal_source`` are true. Static findings still
    analyze the raw script text in memory without echoing it. XML containing
    DTD or ENTITY declarations is rejected with ``status: invalid_xml`` before
    parsing and without echoing raw XML.
    """
    guiitem, include_source, reveal_source = validate_inspect_arguments(
        guiitem=guiitem,
        include_source=include_source,
        reveal_source=reveal_source,
    )
    all_nodes = list(nodes)
    matching = sorted(
        (node for node in all_nodes if node.guiitem == guiitem),
        key=lambda node: (node.sequence, node.guinode),
    )
    if not matching:
        raise PivotDiagnosticsError(
            "not_found", f"No form item found for guiitem {guiitem}"
        )
    source_revealed = bool(include_source and reveal_source)
    paths = _menu_paths(matching, all_nodes)
    shared = len(matching) > 1

    def invalid_result() -> dict[str, Any]:
        return {
            "status": "invalid_xml",
            "guiitem": guiitem,
            "shared": shared,
            "menu_paths": paths,
            "source_revealed": False,
            "sql_detected": False,
            "sql_length": 0,
            "sql_sha256": None,
            "tables": [],
            "filters": [],
            "layout_fields": [],
            "grid_columns": [],
            "findings": [],
            "detail": "report XML is malformed or contains a forbidden declaration",
            "warning": PIVOT_DIAGNOSTICS_WARNING,
        }

    best_documents: list[ET.Element] | None = None
    best_score = (False, False)
    try:
        for node in matching:
            if not node.xmldata or not node.xmldata.strip():
                continue
            documents = _parse_xml_documents(node.xmldata)
            if best_documents is None:
                best_documents = documents
                best_score = (
                    _extract_sql_raw(documents) is not None,
                    bool(documents),
                )
                continue
            score = (
                _extract_sql_raw(documents) is not None,
                bool(documents),
            )
            if score > best_score or (
                score == best_score
                and documents
                and len(documents) > len(best_documents)
            ):
                best_documents = documents
                best_score = score
    except _InvalidXml:
        return invalid_result()

    documents = best_documents or []
    raw_sql = _extract_sql_raw(documents)
    sql_detected = raw_sql is not None
    filter_details = _extract_filters(documents)
    filter_strings = _filter_strings(filter_details)
    tables = _extract_tables(raw_sql)
    sql_length = len(raw_sql) if raw_sql is not None else 0
    sql_sha256 = (
        report_engine.sql_sha256(raw_sql)
        if raw_sql is not None
        else None
    )

    layout_fields = _extract_layout_fields(documents)
    grid_columns, script_details = _extract_grid_columns(
        documents, source_revealed=source_revealed
    )
    has_layout = _has_named(documents, "GridLayout")
    has_columns = _has_named(documents, "GridColumns")
    findings = _build_findings(
        shared=shared,
        has_layout=has_layout,
        has_columns=has_columns,
        layout_fields=layout_fields,
        script_details=script_details,
    )

    sql_section: dict[str, Any] = {
        "sql_detected": sql_detected,
        "sql_length": sql_length,
        "sql_sha256": sql_sha256,
        "tables": tables,
        "filters": filter_strings,
        "is_stored_procedure_report": _parse_optional_bool(
            _first_text(documents, "IsStoredProcedureReport")
        ),
        "execute_sql_on_startup": _parse_optional_bool(
            _first_text(documents, "ExecuteSqlOnStartup")
        ),
        "source_revealed": source_revealed,
    }
    result: dict[str, Any] = {
        "status": "ok",
        "guiitem": guiitem,
        "shared": shared,
        "menu_paths": paths,
        "sql_detected": sql_detected,
        "sql_length": sql_length,
        "sql_sha256": sql_sha256,
        "tables": tables,
        "filters": filter_strings,
        "sql": sql_section,
        "layout_fields": layout_fields,
        "grid_columns": grid_columns,
        "findings": findings,
        "source_revealed": source_revealed,
        "warning": PIVOT_DIAGNOSTICS_WARNING,
    }
    if source_revealed:
        if raw_sql is not None:
            sql_section["sql_text"] = raw_sql
            result["sql_text"] = raw_sql
    elif include_source:
        result["source_redacted"] = True
        result["source_reveal_env"] = REPORT_REVEAL_SOURCE_ENV
        sql_section["source_redacted"] = True
        sql_section["source_reveal_env"] = REPORT_REVEAL_SOURCE_ENV
    return result


# --- system log request validation -------------------------------------


def _parse_plant_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _ISO_PLANT.match(value):
        raise PivotDiagnosticsQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise PivotDiagnosticsQueryError(
            "invalid_datetime",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        ) from None
    if parsed.utcoffset() != timedelta(hours=-3):
        raise PivotDiagnosticsQueryError(
            "invalid_datetime",
            f"{field} requires the plant offset {PLANT_OFFSET}",
        )
    return parsed.astimezone(PLANT_TIMEZONE)


def parse_system_log_errors_request(
    start: object,
    end: object,
    *,
    category: object = "all",
    logtype: object = "all",
    obj_contains: object = None,
    max_rows: object = DEFAULT_ERROR_MAX_ROWS,
) -> SystemLogErrorsRequest:
    """Validate the bounded system log window, allowlists and row limit."""
    parsed_start = _parse_plant_datetime(start, "start")
    parsed_end = _parse_plant_datetime(end, "end")
    if parsed_start >= parsed_end:
        raise PivotDiagnosticsQueryError(
            "invalid_window", "start must be earlier than end"
        )
    if parsed_end - parsed_start > MAX_WINDOW:
        raise PivotDiagnosticsQueryError(
            "invalid_window", "search window must not exceed 6 hours"
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ERROR_ROWS
    ):
        raise PivotDiagnosticsQueryError(
            "invalid_limit",
            f"max_rows must be an integer between 1 and {MAX_ERROR_ROWS}",
        )
    if not isinstance(category, str) or category not in SYSTEM_LOG_CATEGORIES:
        raise PivotDiagnosticsQueryError(
            "invalid_category",
            "category must be one of: " + ", ".join(SYSTEM_LOG_CATEGORIES),
        )
    if not isinstance(logtype, str) or logtype not in SYSTEM_LOG_TYPES:
        raise PivotDiagnosticsQueryError(
            "invalid_logtype",
            "logtype must be one of: " + ", ".join(SYSTEM_LOG_TYPES),
        )
    normalized_obj: str | None = None
    if obj_contains is not None:
        if not isinstance(obj_contains, str):
            raise PivotDiagnosticsQueryError(
                "invalid_obj_contains",
                "obj_contains must be None or a non-empty string",
            )
        stripped = obj_contains.strip()
        if not stripped or len(stripped) > _MAX_OBJ_CONTAINS:
            raise PivotDiagnosticsQueryError(
                "invalid_obj_contains",
                f"obj_contains must be 1-{_MAX_OBJ_CONTAINS} characters",
            )
        normalized_obj = stripped
    return SystemLogErrorsRequest(
        start=parsed_start,
        end=parsed_end,
        category=category,
        logtype=logtype,
        obj_contains=normalized_obj,
        max_rows=max_rows,
    )


# --- safe application/component/exception extraction -------------------


def _looks_like_host(prefix: str) -> bool:
    # ponytail: digit/uppercase host heuristic; replace with explicit hostname allowlist if real hostnames lack both
    return any(ch.isdigit() for ch in prefix) or prefix.isupper()


def sanitize_application_name(raw_app: str | None) -> str | None:
    """Strip workstation hostnames and instance ids from ``application``.

    Real Innova values look like ``HOST01-WinUI/0 5.9.4.0`` or
    ``HOST01-WsExportHandlerApplication/42 1.0``. A hostname prefix before the
    first ``-`` and the ``/<instance>`` suffix are removed so no hostname ever
    reaches output, while ordinary hyphenated application names such as
    ``Line-Controller`` are preserved. The result is bounded to 80 characters.
    """
    if not isinstance(raw_app, str):
        return None
    value = raw_app.strip()
    if not value:
        return None
    value = value[:512]
    tokens = value.split()
    if not tokens:
        return None
    first = tokens[0]
    if "/" in first:
        first = first.split("/", 1)[0]
    if "-" in first:
        prefix, remainder = first.rsplit("-", 1)
        if _looks_like_host(prefix) and remainder and remainder[0].isalnum():
            first = remainder
    pieces = [first] + tokens[1:]
    cleaned = " ".join(pieces)
    cleaned = re.sub(r"[^A-Za-z0-9_.\- ]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    return cleaned[:_MAX_APP_LENGTH]


def _component_from_obj(obj: Any) -> str:
    if not isinstance(obj, str):
        return "unknown"
    cleaned = obj.strip()
    if not cleaned or len(cleaned) > 512:
        return "unknown"
    if any(separator in cleaned for separator in ("/", "\\", ":", " ", "\t")):
        return "unknown"
    short = cleaned.split(".")[-1]
    if _SAFE_CLASS_PATTERN.fullmatch(short):
        return short[:120]
    if _SAFE_COMPONENT_PATTERN.fullmatch(short):
        return short[:120]
    return "unknown"


def _extract_exception_type(text: str) -> str | None:
    match = _EXCEPTION_TYPE_PATTERN.search(text)
    if match is not None:
        candidate = match.group(1).strip(".")
        if re.fullmatch(r"[A-Za-z0-9_.]{3,120}", candidate):
            return candidate
    qualified = _QUALIFIED_EXCEPTION_PATTERN.search(text)
    if qualified is not None:
        candidate = qualified.group(1)
        if candidate.endswith(("Exception", "Error")):
            return candidate[:120]
    known = _KNOWN_EXCEPTION_PATTERN.search(text)
    if known is not None:
        return known.group(1)
    return None


def _extract_event_args(text: str) -> str | None:
    match = _EVENT_ARGS_PATTERN.search(text)
    if match is not None:
        return match.group(1)
    fallback = _EVENT_ARGS_FALLBACK.search(text)
    if fallback is not None:
        return fallback.group(1)
    return None


def _extract_missing_attribute(text: str) -> str | None:
    match = _MISSING_ATTRIBUTE_PATTERN.search(text)
    if match is not None:
        return match.group(1)
    return None


def _extract_staging_record_id(text: str) -> int | None:
    match = _STAGING_RECORD_PATTERN.search(text)
    if match is None:
        return None
    value = int(match.group(1))
    if 1 <= value <= MAX_SQL_INT:
        return value
    return None


def _severity_for_logtype(value: Any) -> tuple[int | None, str]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None, "info"
    return value, _LOG_TYPE_SEVERITIES.get(value, "info")


def _classify_system_log(
    *,
    severity: str,
    obj_component: str,
    obj_text: str,
    exception_type: str | None,
    event_args_type: str | None,
    missing_attribute: str | None,
    text: str,
) -> tuple[str, str]:
    lowered = text.casefold()
    component = obj_component.casefold()
    obj_lower = obj_text.casefold()
    has_pivot_context = (
        "standardreport" in obj_lower
        or "pivot" in obj_lower
        or "customsummaryexecuter" in obj_lower
        or "pivotgrid" in lowered
    )
    if (
        missing_attribute == "DisplayText"
        and (
            event_args_type == "PivotGridCustomSummaryEventArgs"
            or "customsummaryexecuter" in component
            or "pivotgridcustomsummaryeventargs" in lowered
        )
    ):
        return "pivot_totals_missing_display_text", "pivot_script"
    if (
        "m2200terminalcontroller" in obj_lower
        or "optipack" in obj_lower
        or "scale" in obj_lower
    ):
        return "scale_scripting_error", "scale_script"
    if (
        "exporttowebservice" in obj_lower
        or "exporttowebservicehandler" in lowered
        or "webexception occurred while posting staging record to web service"
        in lowered
    ):
        return "ws_export_web_exception", "ws_export"
    if "querythread" in obj_lower or "query exception" in lowered:
        return "query_execution_exception", "query"
    if (
        "criteriahandler" in obj_lower
        or "form is trying to use a missing criteria" in lowered
    ):
        return "ui_missing_criteria", "ui_criteria"
    if (
        exception_type == "System.Reflection.ReflectionTypeLoadException"
        or exception_type == "ReflectionTypeLoadException"
        or "unable to load one or more of the requested types" in lowered
        or "loaderexceptions" in lowered
    ):
        return "ui_assembly_loader_exception", "ui_plugin"
    if (
        "extdataset" in obj_lower
        or "server encountered an internal error" in lowered
        or "customerrors" in lowered
    ):
        return "server_internal_error", "server_internal"
    if has_pivot_context:
        if missing_attribute is not None or exception_type in {
            "System.MissingMemberException",
            "MissingMemberException",
            "AttributeError",
        }:
            return "pivot_script_missing_member", "pivot_script"
        return "pivot_script_exception", "pivot_script"
    if "scriptingerror" in lowered:
        return "scale_scripting_error", "scale_script"
    if severity == "warning":
        return "generic_warning", "other"
    if severity == "info":
        return "generic_info", "other"
    return "generic_error", "other"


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


def _record_field(record: Any, name: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


def _safe_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value[:_MAX_LOG_SCAN]


def classify_system_log_errors(
    records: Sequence[SystemLogRecord],
    request: SystemLogErrorsRequest,
    *,
    truncated: bool = False,
) -> dict[str, Any]:
    """Classify bounded log rows into safe structured signatures.

    Raw ``message`` and ``info`` text, computers, usernames, and workstation
    hostnames are never echoed; events carry only allowlisted structured
    fields, safe identifiers, extracted tokens, and remediation hints.
    """
    if not isinstance(request, SystemLogErrorsRequest):
        raise PivotDiagnosticsQueryError(
            "invalid_request",
            "request must be a SystemLogErrorsRequest",
        )
    matched: list[tuple[datetime, dict[str, Any]]] = []
    obj_needle = (
        request.obj_contains.casefold()
        if isinstance(request.obj_contains, str)
        else None
    )
    for record in records:
        observed = _coerce_log_time(_record_field(record, "time"))
        if observed is None:
            continue
        if not request.start <= observed < request.end:
            continue
        raw_obj = _record_field(record, "obj")
        if obj_needle is not None:
            if not isinstance(raw_obj, str) or obj_needle not in raw_obj.casefold():
                continue
        log_id = _record_field(record, "log_id")
        if isinstance(log_id, bool) or not isinstance(log_id, int):
            try:
                log_id = int(log_id)
            except (TypeError, ValueError):
                log_id = 0
        logtype_value, severity = _severity_for_logtype(
            _record_field(record, "logtype")
        )
        if request.logtype != "all" and severity != request.logtype:
            continue
        message_text = _safe_text(_record_field(record, "message"))
        info_text = _safe_text(_record_field(record, "info"))
        text = f"{info_text}\n{message_text}"
        exception_type = _extract_exception_type(text)
        event_args_type = _extract_event_args(text)
        missing_attribute = _extract_missing_attribute(text)
        staging_record_id = _extract_staging_record_id(text)
        obj_component = _component_from_obj(raw_obj)
        error_code, category = _classify_system_log(
            severity=severity,
            obj_component=obj_component,
            obj_text=raw_obj if isinstance(raw_obj, str) else "",
            exception_type=exception_type,
            event_args_type=event_args_type,
            missing_attribute=missing_attribute,
            text=text,
        )
        if request.category != "all" and category != request.category:
            continue
        event = {
            "log_id": log_id,
            "time": observed.isoformat(),
            "logtype": logtype_value,
            "severity": severity,
            "category": category,
            "error_code": error_code,
            "application_name": sanitize_application_name(
                _record_field(record, "application")
            ),
            "obj_component": obj_component,
            "exception_type": exception_type,
            "event_args_type": event_args_type,
            "missing_attribute": missing_attribute,
            "staging_record_id": staging_record_id,
            "remediation_hint": _REMEDIATION_HINTS[error_code],
        }
        matched.append((observed, event))

    matched.sort(
        key=lambda item: (item[0], item[1]["log_id"]), reverse=True
    )
    total_matched = len(matched)
    was_truncated = bool(truncated or total_matched > request.max_rows)
    selected = [event for _, event in matched[: request.max_rows]]
    summary_by_category: dict[str, int] = {}
    summary_by_error_code: dict[str, int] = {}
    for event in selected:
        category = event["category"]
        code = event["error_code"]
        summary_by_category[category] = summary_by_category.get(category, 0) + 1
        summary_by_error_code[code] = summary_by_error_code.get(code, 0) + 1
    return {
        "status": "ok" if selected else "no_matching_evidence",
        "start": request.start.isoformat(),
        "end": request.end.isoformat(),
        "category": request.category,
        "logtype": request.logtype,
        "obj_contains": request.obj_contains,
        "max_rows": request.max_rows,
        "half_open": True,
        "event_count": len(selected),
        "truncated": was_truncated,
        "events": selected,
        "summary_by_category": dict(sorted(summary_by_category.items())),
        "summary_by_error_code": dict(sorted(summary_by_error_code.items())),
        "warning": SYSTEM_LOG_WARNING,
    }
