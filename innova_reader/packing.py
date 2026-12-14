"""Pure bounded preparation for the historical Packing report (guiitem 463).

Only the approved decoded SQL digest and the exact approved filter mapping are
accepted. Preparation inserts one parameterized registration window at the
verified placeholder and optionally swaps only the top-level projection list.
Nothing here executes SQL, touches I/O, or includes statement text in errors.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

from .catalog import Node
from .report_engine import (
    ReportEngineError,
    _scan_sql,
    extract_report_from_nodes,
)

PACKING_GUIITEM = 463
PACKING_SQL_SHA256 = (
    "67111db7a45e9927f169bad846642cb605874a87c4f67ded8911b1ea9d0325df"
)
DEFAULT_MAX_ROWS = 50
MAX_ROWS_LIMIT = 100
MAX_WINDOW_HOURS = 1

OPTIMIZED_SELECT_LIST = (
    "ot.code AS Lote, sum(1) as cajas, "
    "sum(round(p.nominal,2)) as [Peso Etiqueta], "
    "sum(round(p.weight,2)) as [Peso Real], sum(p.pieces) AS Piezas"
)

_EXPECTED_FILTER = ("regtime", "p", "regtime")
_LOCAL_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\Z"
)
_PLACEHOLDER_PATTERN = re.compile(r"\{\d+\}")
_RTYPE_PATTERN = re.compile(
    r"\bp\s*\.\s*rtype\s+not\s+in\s*\(\s*4\s*\)", re.IGNORECASE
)
_GROUP_BY_PATTERN = re.compile(r"\bgroup\s+by\b", re.IGNORECASE)
_ANCHOR_PATTERN = re.compile(
    r"\bfrom\s+proc_packs\s+p\s+with\s*\(\s*nolock\s*\)", re.IGNORECASE
)
_SELECT_PATTERN = re.compile(r"\bselect\b", re.IGNORECASE)
_FROM_PATTERN = re.compile(r"\bfrom\b", re.IGNORECASE)
_UNION_PATTERN = re.compile(r"\bunion\b", re.IGNORECASE)


def _parse_local_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _LOCAL_DATETIME.match(value):
        raise ReportEngineError(
            "invalid_filter",
            f"{field} requires a server-local ISO-8601 datetime without timezone offset",
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ReportEngineError(
            "invalid_filter",
            f"{field} requires a server-local ISO-8601 datetime without timezone offset",
        ) from None
    if parsed.tzinfo is not None:
        raise ReportEngineError(
            "invalid_filter",
            f"{field} requires a server-local ISO-8601 datetime without timezone offset",
        )
    return parsed


def _validate_request(
    start: Any, end: Any, max_rows: Any
) -> tuple[datetime, datetime]:
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise ReportEngineError(
            "invalid_limit", f"max_rows must be between 1 and {MAX_ROWS_LIMIT}"
        )
    parsed_start = _parse_local_datetime(start, "start")
    parsed_end = _parse_local_datetime(end, "end")
    if parsed_start >= parsed_end:
        raise ReportEngineError("invalid_filter", "start must be earlier than end")
    if parsed_end - parsed_start > timedelta(hours=MAX_WINDOW_HOURS):
        raise ReportEngineError(
            "invalid_filter",
            f"registration window must not exceed {MAX_WINDOW_HOURS} hour",
        )
    return parsed_start, parsed_end


def _verify_definition(nodes: Iterable[Node]) -> str:
    extracted = extract_report_from_nodes(nodes, guiitem=PACKING_GUIITEM)
    raw_digest = hashlib.sha256(extracted.sql.encode("utf-8")).hexdigest()
    if (
        extracted.sql_sha256 != PACKING_SQL_SHA256
        or raw_digest != PACKING_SQL_SHA256
    ):
        raise ReportEngineError(
            "definition_drift",
            "Packing Sql SHA-256 does not match the approved digest",
        )
    observed = tuple(
        (item.param_name, item.table_name, item.column_name)
        for item in extracted.filters
    )
    if observed != (_EXPECTED_FILTER,):
        raise ReportEngineError(
            "definition_drift", "Packing filter mapping does not match approval"
        )
    return extracted.sql


def _depth_before(code: str) -> list[int]:
    depths = [0] * len(code)
    depth = 0
    for index, char in enumerate(code):
        if char == ")":
            depth = max(0, depth - 1)
        depths[index] = depth
        if char == "(":
            depth += 1
    return depths


def _top_level_matches(
    pattern: re.Pattern[str], code: str, depths: list[int]
) -> list[re.Match[str]]:
    return [
        match
        for match in pattern.finditer(code)
        if depths[match.start()] == 0
    ]


def _locate_plan(code: str, *, optimized: bool) -> dict[str, int]:
    scanned = _scan_sql(code)
    if scanned.unclosed_comment or scanned.unclosed_string:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition contains an unterminated comment or literal",
        )
    active_code = scanned.code

    placeholders = list(_PLACEHOLDER_PATTERN.finditer(active_code))
    if not placeholders:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition has no active filter placeholder",
        )
    if len(placeholders) > 1:
        raise ReportEngineError(
            "ambiguous_definition",
            "Packing definition has multiple active filter placeholders",
        )
    placeholder = placeholders[0]
    if placeholder.group(0) != "{0}":
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition has an unsupported filter placeholder",
        )

    rtype_matches = list(_RTYPE_PATTERN.finditer(active_code))
    if len(rtype_matches) != 1:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition is missing a unique approved type predicate",
        )
    rtype = rtype_matches[0]

    group_matches = [
        match
        for match in _GROUP_BY_PATTERN.finditer(active_code)
        if match.start() > rtype.end()
    ]
    if not group_matches:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition is missing its grouping clause",
        )
    if not rtype.end() <= placeholder.start() < group_matches[0].start():
        raise ReportEngineError(
            "malformed_definition",
            "Packing filter placeholder is outside the approved predicate range",
        )

    depths = _depth_before(active_code)
    anchors = list(_ANCHOR_PATTERN.finditer(active_code))
    if len(anchors) != 1:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition requires one unique table anchor",
        )
    anchor = anchors[0]
    if depths[anchor.start()] != 0:
        raise ReportEngineError(
            "malformed_definition",
            "Packing table anchor is not at the top level",
        )
    top_from = _top_level_matches(_FROM_PATTERN, active_code, depths)
    if len(top_from) != 1 or top_from[0].start() != anchor.start():
        raise ReportEngineError(
            "malformed_definition",
            "Packing table anchor is not the top-level source clause",
        )
    if anchor.start() >= placeholder.start():
        raise ReportEngineError(
            "malformed_definition",
            "Packing table anchor is not before the filter placeholder",
        )

    top_union = _top_level_matches(_UNION_PATTERN, active_code, depths)
    if top_union:
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition has unsupported top-level set operations",
        )

    top_select = _top_level_matches(_SELECT_PATTERN, active_code, depths)
    if len(top_select) != 1 or top_select[0].start() > anchor.start():
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition requires one top-level projection",
        )
    select = top_select[0]
    if not active_code[select.end() : anchor.start()].strip():
        raise ReportEngineError(
            "malformed_definition",
            "Packing definition has an empty projection list",
        )

    plan = {
        "placeholder_start": placeholder.start(),
        "placeholder_end": placeholder.end(),
    }
    if optimized:
        plan["select_end"] = select.end()
        plan["anchor_start"] = anchor.start()
    return plan


def prepare_packing(
    nodes: Iterable[Node],
    start: str,
    end: str,
    max_rows: int = DEFAULT_MAX_ROWS,
    *,
    optimized: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    """Prepare the verified packing statement and its bounded parameters.

    ``max_rows`` is validated here for the caller-owned execution bound and must
    still be passed to the read-only executor. The original baseline is kept
    for internal differential comparison; no statement text is returned in
    errors or exposed by helper views.
    """
    parsed_start, parsed_end = _validate_request(start, end, max_rows)
    sql = _verify_definition(nodes)
    normalized = sql.replace("\u00a0", " ")
    plan = _locate_plan(normalized, optimized=optimized)

    replacements: list[tuple[int, int, str]] = [
        (
            plan["placeholder_start"],
            plan["placeholder_end"],
            " AND p.regtime >= ? AND p.regtime < ? ",
        )
    ]
    if optimized:
        replacements.append(
            (
                plan["select_end"],
                plan["anchor_start"],
                " " + OPTIMIZED_SELECT_LIST + " ",
            )
        )
    replacements.sort(key=lambda item: item[0])

    pieces: list[str] = []
    cursor = 0
    for start_offset, end_offset, replacement in replacements:
        if start_offset < cursor:
            raise ReportEngineError(
                "malformed_definition",
                "Packing definition has overlapping replacement ranges",
            )
        pieces.append(normalized[cursor:start_offset])
        pieces.append(replacement)
        cursor = end_offset
    pieces.append(normalized[cursor:])
    return "".join(pieces), (parsed_start, parsed_end)


__all__ = [
    "DEFAULT_MAX_ROWS",
    "MAX_ROWS_LIMIT",
    "MAX_WINDOW_HOURS",
    "OPTIMIZED_SELECT_LIST",
    "PACKING_GUIITEM",
    "PACKING_SQL_SHA256",
    "prepare_packing",
]
