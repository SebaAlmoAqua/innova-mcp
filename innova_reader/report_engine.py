"""Pure generic report analysis, equivalence and grain-safe join engine.

Nothing here touches a database, the network or the filesystem. The server and
the adapter hand in plain catalog nodes and plain result rows. Raw SQL text is
hashed and analyzed but is never included in views, findings or errors.

The engine is node-agnostic: extraction and static analysis work for any
``guiitem``, not only the verified Reporte Cosecha form item 285. Optimization
approval is keyed by exact raw SQL SHA-256 so any source change surfaces as
drift before an approved variant could be reused.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

from . import catalog, cosecha
from .catalog import Node


class ReportEngineError(ValueError):
    """Typed rejection whose detail never includes raw SQL text."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class ReportFilter:
    """One generic ``Mp5PivotGridGridFilter`` mapping."""

    param_name: str
    table_name: str
    column_name: str


@dataclass(frozen=True)
class ExtractedReport:
    """Raw SQL plus safe metadata extracted from catalog node payloads."""

    guiitem: int
    sql: str = field(repr=False)
    sql_sha256: str
    sql_length: int
    filters: tuple[ReportFilter, ...]
    node_count: int


@dataclass(frozen=True)
class AnalysisFinding:
    """One static-analysis observation with a stable machine code."""

    code: str
    severity: str
    summary: str
    recommendation: str


@dataclass(frozen=True)
class ApprovedVariant:
    """Pinned optimization approval tied to one exact source SQL digest."""

    guiitem: int
    variant_id: str
    approved_source_sha256: str
    description: str
    expected_filters: tuple[tuple[str, str, str], ...] | None = None


DEFAULT_APPROVED_VARIANTS: dict[int, ApprovedVariant] = {
    285: ApprovedVariant(
        guiitem=285,
        variant_id="cosecha_verified_template_v1",
        approved_source_sha256=cosecha.COSECHA_SQL_SHA256,
        description="Pinned read-only parameterized Cosecha template (guiitem 285)",
        expected_filters=tuple(cosecha._EXPECTED_FILTERS),
    )
}

_WRITE_KEYWORD_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE)\b",
    re.IGNORECASE,
)
_SELECT_INTO_PATTERN = re.compile(r"\bSELECT\b[\s\S]*?\bINTO\b", re.IGNORECASE)
_PLACEHOLDER_PATTERN = re.compile(r"\{(\d+)\}")
_IDENTIFIER_TOKEN = r"(?:\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_]*)"
_TABLE_PATTERN = re.compile(
    rf"\b(?:FROM|JOIN)\s+({_IDENTIFIER_TOKEN}(?:\.{_IDENTIFIER_TOKEN})?)",
    re.IGNORECASE,
)
_CLAUSE_PATTERN = re.compile(
    r"\b(?:WHERE|ON)\b(.*?)(?=\b(?:WHERE|ON|JOIN|INNER|LEFT|RIGHT|FULL|CROSS"
    r"|GROUP\s+BY|ORDER\s+BY|HAVING|UNION|OPTION)\b|$)",
    re.IGNORECASE | re.DOTALL,
)
_NON_SARGABLE_PATTERN = re.compile(
    r"\b(?:CONVERT|CAST|YEAR|MONTH|DAY|DATEPART|ISNULL|COALESCE)\s*\(",
    re.IGNORECASE,
)
_LEADING_WILDCARD_PATTERN = re.compile(r"\bLIKE\s+N?'%", re.IGNORECASE)
_SELECT_STAR_PATTERN = re.compile(
    r"\bSELECT\s+(?:TOP\s+\d+\s+)?(?:\w+\.)?\*",
    re.IGNORECASE,
)
_NOLOCK_PATTERN = re.compile(r"\bNOLOCK\b", re.IGNORECASE)
_UNION_PATTERN = re.compile(r"\bUNION\b", re.IGNORECASE)
_GROUP_BY_PATTERN = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_ORDER_BY_PATTERN = re.compile(r"\bORDER\s+BY\b", re.IGNORECASE)


@dataclass(frozen=True)
class _ScannedSql:
    code: str
    uncommented: str
    comments: tuple[str, ...]
    unclosed_comment: bool
    unclosed_string: bool


def _scan_sql(sql: str) -> _ScannedSql:
    """Build code-only and comment-free views without altering offsets."""
    code_chars = list(sql)
    uncomment_chars = list(sql)
    comments: list[str] = []
    unclosed_comment = False
    unclosed_string = False
    index = 0
    length = len(sql)

    def blank_comments(start: int, end: int) -> None:
        for position in range(start, end):
            if sql[position] == "\n":
                continue
            code_chars[position] = " "
            uncomment_chars[position] = " "

    def blank_literal(start: int, end: int) -> None:
        for position in range(start, end):
            if sql[position] == "\n":
                continue
            code_chars[position] = " "

    while index < length:
        char = sql[index]
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            newline = sql.find("\n", index + 2)
            end = length if newline < 0 else newline
            comments.append(sql[index:end])
            blank_comments(index, end)
            index = end
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            depth = 1
            cursor = index + 2
            while cursor < length and depth > 0:
                if (
                    sql[cursor] == "/"
                    and cursor + 1 < length
                    and sql[cursor + 1] == "*"
                ):
                    depth += 1
                    cursor += 2
                    continue
                if (
                    sql[cursor] == "*"
                    and cursor + 1 < length
                    and sql[cursor + 1] == "/"
                ):
                    depth -= 1
                    cursor += 2
                    continue
                cursor += 1
            if depth > 0:
                unclosed_comment = True
                comments.append(sql[index:])
                blank_comments(index, length)
                break
            comments.append(sql[index:cursor])
            blank_comments(index, cursor)
            index = cursor
            continue
        if char in ("'", "["):
            delimiter = "]" if char == "[" else "'"
            cursor = index + 1
            while cursor < length:
                if sql[cursor] == delimiter:
                    if cursor + 1 < length and sql[cursor + 1] == delimiter:
                        cursor += 2
                        continue
                    break
                cursor += 1
            if cursor >= length:
                unclosed_string = True
                blank_literal(index, length)
                break
            end = cursor + 1
            # Preserve identifiers for dependency extraction, but skip their contents.
            if char == "'":
                blank_literal(index, end)
            index = end
            continue
        index += 1

    return _ScannedSql(
        code="".join(code_chars),
        uncommented="".join(uncomment_chars),
        comments=tuple(comments),
        unclosed_comment=unclosed_comment,
        unclosed_string=unclosed_string,
    )


def _parse_filter_element(element) -> ReportFilter | None:
    fields = {
        "paramname": "param_name",
        "tablename": "table_name",
        "columnname": "column_name",
    }
    values: dict[str, str] = {}
    for child in element:
        field_name = fields.get(catalog._name(child).lower())
        if field_name is None:
            continue
        value = (child.text or "").strip()
        if not value:
            return None
        values[field_name] = value
    if len(values) != len(fields):
        return None
    return ReportFilter(
        param_name=values["param_name"],
        table_name=values["table_name"],
        column_name=values["column_name"],
    )


def extract_report_from_nodes(
    nodes: Iterable[Node], *, guiitem: int
) -> ExtractedReport:
    """Extract the raw SQL and generic filters for any shared form item."""
    materialized = list(nodes)
    for item in materialized:
        if item.guiitem != guiitem:
            raise ReportEngineError(
                "malformed_definition",
                "report definition nodes must share the requested guiitem",
            )

    active_nodes = [item for item in materialized if item.active]
    if materialized and not active_nodes:
        raise ReportEngineError(
            "not_found", "no active report definition nodes found"
        )

    statements: list[str] = []
    filters: list[ReportFilter] = []
    seen_filters: set[tuple[str, str, str]] = set()
    payload_nodes = 0
    for item in active_nodes:
        if not item.xmldata or not item.xmldata.strip():
            continue
        payload_nodes += 1
        documents = catalog._documents(item.xmldata)
        for document in documents:
            for element in document.iter():
                name = catalog._name(element).lower()
                if name == "sql":
                    text = element.text or ""
                    if text.strip():
                        statements.append(text)
                elif name == "mp5pivotgridgridfilter":
                    parsed = _parse_filter_element(element)
                    if parsed is None:
                        continue
                    key = (
                        parsed.param_name,
                        parsed.table_name,
                        parsed.column_name,
                    )
                    if key in seen_filters:
                        continue
                    seen_filters.add(key)
                    filters.append(parsed)

    unique_statements = list(dict.fromkeys(statements))
    if not unique_statements:
        raise ReportEngineError(
            "no_sql_found", "report definition contains no non-empty SQL element"
        )
    if len(unique_statements) > 1:
        raise ReportEngineError(
            "ambiguous_definition",
            "conflicting SQL definitions across shared report nodes",
        )
    sql = unique_statements[0]
    return ExtractedReport(
        guiitem=guiitem,
        sql=sql,
        sql_sha256=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
        sql_length=len(sql),
        filters=tuple(filters),
        node_count=payload_nodes,
    )


def _cte_names(code: str) -> set[str]:
    match = re.search(r"\bWITH\b", code, re.IGNORECASE)
    if match is None:
        return set()
    names: set[str] = set()
    index = match.end()
    length = len(code)
    while index < length:
        while index < length and (code[index].isspace() or code[index] == ","):
            index += 1
        declaration = re.match(
            r"([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", code[index:], re.IGNORECASE
        )
        if declaration is None:
            break
        names.add(declaration.group(1).lower())
        index += declaration.end()
        depth = 1
        while index < length and depth > 0:
            if code[index] == "(":
                depth += 1
            elif code[index] == ")":
                depth -= 1
            index += 1
    return names


def _extract_tables(code: str) -> tuple[str, ...]:
    ctes = _cte_names(code)
    tables: set[str] = set()
    for match in _TABLE_PATTERN.finditer(code):
        normalized = match.group(1).replace("[", "").replace("]", "")
        if normalized.lower() in ctes:
            continue
        tables.add(normalized)
    return tuple(sorted(tables))


def _has_non_sargable_where(code: str) -> bool:
    for match in _CLAUSE_PATTERN.finditer(code):
        if _NON_SARGABLE_PATTERN.search(match.group(1)):
            return True
    return False


def _sorted_placeholders(tokens: set[str]) -> tuple[str, ...]:
    return tuple(sorted(tokens, key=lambda token: (int(token[1:-1]), token)))


def analyze_report_sql(
    sql: str,
    *,
    guiitem: int,
    filters: Sequence[ReportFilter] = (),
    registry: Mapping[int, ApprovedVariant] | None = None,
) -> "ReportAnalysis":
    """Statically analyze one raw SQL definition without executing it."""
    scanned = _scan_sql(sql)
    code = scanned.code
    raw_digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()

    token_match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)", code)
    first_token = token_match.group(1).upper() if token_match else ""
    statement_kind = "select" if first_token in {"SELECT", "WITH"} else "other"

    semicolon_count = code.count(";")
    write_keywords: set[str] = set()
    for match in _WRITE_KEYWORD_PATTERN.finditer(code):
        write_keywords.add(match.group(1).upper())
    if _SELECT_INTO_PATTERN.search(code):
        write_keywords.add("INTO")
    sorted_write_keywords = tuple(sorted(write_keywords))

    active_placeholders = _sorted_placeholders(
        {f"{{{value}}}" for value in _PLACEHOLDER_PATTERN.findall(code)}
    )
    commented_placeholders = sum(
        len(_PLACEHOLDER_PATTERN.findall(comment)) for comment in scanned.comments
    )

    nbsp_count = sql.count("\u00a0")
    union_count = len(_UNION_PATTERN.findall(code))
    has_nolock = bool(_NOLOCK_PATTERN.search(code))
    has_select_star = bool(_SELECT_STAR_PATTERN.search(code))
    has_group_by = bool(_GROUP_BY_PATTERN.search(code))
    has_order_by = bool(_ORDER_BY_PATTERN.search(code))
    has_non_sargable_where = _has_non_sargable_where(code)
    has_leading_wildcard_like = bool(
        _LEADING_WILDCARD_PATTERN.search(scanned.uncommented)
    )
    tables = _extract_tables(code)

    readonly_eligible = (
        statement_kind == "select"
        and semicolon_count == 0
        and not sorted_write_keywords
        and not scanned.unclosed_comment
        and not scanned.unclosed_string
    )

    findings: list[AnalysisFinding] = []
    if nbsp_count:
        findings.append(
            AnalysisFinding(
                code="nbsp_characters",
                severity="warning",
                summary=f"Definition contains {nbsp_count} non-breaking space character(s).",
                recommendation="Normalize non-breaking spaces before comparing or executing the text.",
            )
        )
    if statement_kind != "select":
        findings.append(
            AnalysisFinding(
                code="non_select_statement",
                severity="high",
                summary="Definition does not start with a read-only query keyword.",
                recommendation="Review the definition before any execution; it is not a read-only query.",
            )
        )
    if semicolon_count:
        findings.append(
            AnalysisFinding(
                code="multiple_statements",
                severity="high",
                summary=f"Definition contains {semicolon_count} statement separator(s).",
                recommendation="Keep a single read-only statement; reject multi-statement definitions.",
            )
        )
    if sorted_write_keywords:
        findings.append(
            AnalysisFinding(
                code="write_keyword_detected",
                severity="high",
                summary=(
                    "Write or administrative keyword detected: "
                    + ", ".join(sorted_write_keywords)
                ),
                recommendation="Review the definition; it is not eligible for read-only optimization.",
            )
        )
    if has_non_sargable_where:
        findings.append(
            AnalysisFinding(
                code="non_sargable_predicate",
                severity="warning",
                summary="A function is applied to a column inside a predicate clause.",
                recommendation="Keep predicates sargable by comparing raw columns to computed bounds.",
            )
        )
    if has_leading_wildcard_like:
        findings.append(
            AnalysisFinding(
                code="leading_wildcard_like",
                severity="warning",
                summary="A prefix-wildcard pattern prevents index seeks.",
                recommendation="Review the filter for a bounded prefix or range predicate.",
            )
        )
    if has_select_star:
        findings.append(
            AnalysisFinding(
                code="select_star",
                severity="warning",
                summary="Wildcard column projection detected.",
                recommendation="List explicit columns instead of a wildcard projection.",
            )
        )
    if union_count:
        findings.append(
            AnalysisFinding(
                code="union_branches",
                severity="info",
                summary=f"Definition combines result sets with {union_count} union branch(es).",
                recommendation="Verify result grain across every branch before joining or comparing.",
            )
        )
    if has_nolock:
        findings.append(
            AnalysisFinding(
                code="nolock_hint",
                severity="info",
                summary="Table hint NOLOCK detected; results are not a transactional snapshot.",
                recommendation="Verify against live Innova before operational decisions.",
            )
        )
    if commented_placeholders:
        findings.append(
            AnalysisFinding(
                code="commented_placeholder",
                severity="info",
                summary=(
                    f"{commented_placeholders} placeholder token(s) appear inside comments."
                ),
                recommendation="Treat commented placeholders as inactive; verify active placeholders before parameterization.",
            )
        )

    registry_map = DEFAULT_APPROVED_VARIANTS if registry is None else registry
    variant = registry_map.get(guiitem)
    if variant is not None and variant.guiitem == guiitem:
        observed_filters = tuple(
            (item.param_name, item.table_name, item.column_name)
            for item in filters
        )
        if not readonly_eligible:
            variant = None
            drift_detected = False
            optimization_status = "not_eligible"
        elif variant.approved_source_sha256 != raw_digest:
            optimization_status = "drift_detected"
            drift_detected = True
        elif (
            variant.expected_filters is not None
            and observed_filters != tuple(variant.expected_filters)
        ):
            optimization_status = "drift_detected"
            drift_detected = True
        else:
            optimization_status = "verified_available"
            drift_detected = False
    else:
        variant = None
        drift_detected = False
        optimization_status = (
            "original_only" if readonly_eligible else "not_eligible"
        )

    return ReportAnalysis(
        guiitem=guiitem,
        sql_sha256=raw_digest,
        sql_length=len(sql),
        nbsp_count=nbsp_count,
        statement_kind=statement_kind,
        semicolon_count=semicolon_count,
        write_keywords=sorted_write_keywords,
        readonly_eligible=readonly_eligible,
        active_placeholders=active_placeholders,
        commented_placeholders=commented_placeholders,
        tables=tables,
        union_count=union_count,
        has_nolock=has_nolock,
        has_select_star=has_select_star,
        has_group_by=has_group_by,
        has_order_by=has_order_by,
        has_non_sargable_where=has_non_sargable_where,
        has_leading_wildcard_like=has_leading_wildcard_like,
        findings=tuple(findings),
        filters=tuple(filters),
        optimization_status=optimization_status,
        drift_detected=drift_detected,
        approved_variant=variant,
    )


@dataclass(frozen=True)
class ReportAnalysis:
    """Safe, JSON-projectable result of static report analysis."""

    guiitem: int
    sql_sha256: str
    sql_length: int
    nbsp_count: int
    statement_kind: str
    semicolon_count: int
    write_keywords: tuple[str, ...]
    readonly_eligible: bool
    active_placeholders: tuple[str, ...]
    commented_placeholders: int
    tables: tuple[str, ...]
    union_count: int
    has_nolock: bool
    has_select_star: bool
    has_group_by: bool
    has_order_by: bool
    has_non_sargable_where: bool
    has_leading_wildcard_like: bool
    findings: tuple[AnalysisFinding, ...]
    filters: tuple[ReportFilter, ...]
    optimization_status: str
    drift_detected: bool
    approved_variant: ApprovedVariant | None

    @property
    def metrics(self) -> dict[str, Any]:
        return {
            "union_count": self.union_count,
            "has_nolock": self.has_nolock,
            "has_select_star": self.has_select_star,
            "has_group_by": self.has_group_by,
            "has_order_by": self.has_order_by,
            "has_non_sargable_where": self.has_non_sargable_where,
            "has_leading_wildcard_like": self.has_leading_wildcard_like,
        }


def analysis_view(
    analysis: ReportAnalysis, *, nodes: Sequence[int] = ()
) -> dict[str, Any]:
    """Project an analysis to a JSON-safe dict that never carries raw SQL."""
    variant = analysis.approved_variant
    return {
        "guiitem": analysis.guiitem,
        "sql_sha256": analysis.sql_sha256,
        "sql_length": analysis.sql_length,
        "nbsp_count": analysis.nbsp_count,
        "statement_kind": analysis.statement_kind,
        "semicolon_count": analysis.semicolon_count,
        "write_keywords": list(analysis.write_keywords),
        "readonly_eligible": analysis.readonly_eligible,
        "active_placeholders": list(analysis.active_placeholders),
        "commented_placeholders": analysis.commented_placeholders,
        "tables": list(analysis.tables),
        "filters": [
            {
                "param_name": item.param_name,
                "table_name": item.table_name,
                "column_name": item.column_name,
            }
            for item in analysis.filters
        ],
        "metrics": analysis.metrics,
        "findings": [
            {
                "code": item.code,
                "severity": item.severity,
                "summary": item.summary,
                "recommendation": item.recommendation,
            }
            for item in analysis.findings
        ],
        "optimization_status": analysis.optimization_status,
        "equivalence_verified": False,
        "performance_verified": False,
        "drift_detected": analysis.drift_detected,
        "approved_variant": (
            None
            if variant is None
            else {
                "guiitem": variant.guiitem,
                "variant_id": variant.variant_id,
                "approved_source_sha256": variant.approved_source_sha256,
                "description": variant.description,
            }
        ),
        "nodes": list(nodes),
        "sql_included": False,
    }


class _MissingValue:
    """Sentinel distinguishing an absent row key from an explicit None."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<missing>"


_MISSING = _MissingValue()
_NAN_KEY = object()


def _freeze_key_value(value: Any) -> Any:
    if value is _MISSING or value is _NAN_KEY:
        return value
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float) and math.isnan(value):
        return _NAN_KEY
    if isinstance(value, (int, float, str, bytes)):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_key_value(item) for item in value)
    if isinstance(value, Mapping):
        return tuple(
            (str(key), _freeze_key_value(item))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        )
    if isinstance(value, (set, frozenset)):
        return tuple(sorted((_freeze_key_value(item) for item in value), key=repr))
    return repr(value)


def _json_safe(value: Any) -> Any:
    if value is _MISSING:
        return "<missing>"
    if value is _NAN_KEY:
        return "NaN"
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return str(value)


def _numbers_equal(baseline: Any, candidate: Any, tolerance: float) -> bool:
    if isinstance(baseline, float) and not math.isfinite(baseline):
        return isinstance(candidate, float) and baseline == candidate
    if isinstance(candidate, float) and not math.isfinite(candidate):
        return False
    if math.isinf(tolerance):
        return True
    return abs(Fraction(baseline) - Fraction(candidate)) <= Fraction(tolerance)


def _values_equal(baseline: Any, candidate: Any, tolerance: float) -> bool:
    if baseline is _MISSING or candidate is _MISSING:
        return baseline is candidate
    if isinstance(baseline, bool) or isinstance(candidate, bool):
        return (
            isinstance(baseline, bool)
            and isinstance(candidate, bool)
            and baseline == candidate
        )
    if baseline is None or candidate is None:
        return baseline is None and candidate is None
    if isinstance(baseline, (int, float)) and isinstance(candidate, (int, float)):
        return _numbers_equal(baseline, candidate, tolerance)
    if isinstance(baseline, str) and isinstance(candidate, str):
        return baseline == candidate
    return baseline == candidate


def _row_value(row: Mapping[str, Any], column: str) -> Any:
    return row[column] if column in row else _MISSING


def _row_key(row: Mapping[str, Any], columns: Sequence[str]) -> tuple[Any, ...]:
    return tuple(_freeze_key_value(_row_value(row, column)) for column in columns)


def _key_dict(columns: Sequence[str], key: tuple[Any, ...]) -> dict[str, Any]:
    return {
        column: _json_safe(value)
        for column, value in zip(columns, key)
    }


def _columns(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for column in row:
            if column in seen:
                continue
            seen.add(column)
            ordered.append(column)
    return ordered


@dataclass(frozen=True)
class EquivalenceReport:
    """Differential equivalence report over two keyed result sets."""

    equivalent: bool
    key_columns: tuple[str, ...]
    float_tolerance: float
    baseline_row_count: int
    candidate_row_count: int
    matched_key_count: int
    baseline_duplicate_keys: int
    candidate_duplicate_keys: int
    missing_columns: tuple[str, ...]
    extra_columns: tuple[str, ...]
    missing_keys: tuple[tuple[Any, ...], ...]
    extra_keys: tuple[tuple[Any, ...], ...]
    mismatched_cells: tuple[dict[str, Any], ...]
    numeric_totals: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "equivalent": self.equivalent,
            "key_columns": list(self.key_columns),
            "float_tolerance": self.float_tolerance,
            "baseline_row_count": self.baseline_row_count,
            "candidate_row_count": self.candidate_row_count,
            "matched_key_count": self.matched_key_count,
            "baseline_duplicate_keys": self.baseline_duplicate_keys,
            "candidate_duplicate_keys": self.candidate_duplicate_keys,
            "missing_columns": list(self.missing_columns),
            "extra_columns": list(self.extra_columns),
            "missing_keys": [
                _key_dict(self.key_columns, key) for key in self.missing_keys
            ],
            "extra_keys": [
                _key_dict(self.key_columns, key) for key in self.extra_keys
            ],
            "mismatched_cells": [
                {
                    "key": (
                        dict(cell["key"])
                        if isinstance(cell["key"], Mapping)
                        else _key_dict(self.key_columns, cell["key"])
                    ),
                    "column": cell["column"],
                    "baseline": _json_safe(cell["baseline"]),
                    "candidate": _json_safe(cell["candidate"]),
                }
                for cell in self.mismatched_cells
            ],
            "numeric_totals": {
                column: dict(values)
                for column, values in self.numeric_totals.items()
            },
        }


def compare_result_sets(
    baseline_rows: Sequence[Mapping[str, Any]],
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    key_columns: Sequence[str],
    float_tolerance: float = 1e-6,
) -> EquivalenceReport:
    """Compare two result sets by key, columns, cells and numeric totals."""
    key_columns = tuple(key_columns)
    if not key_columns or any(
        not isinstance(column, str) or not column for column in key_columns
    ):
        raise ReportEngineError(
            "invalid_comparison", "key_columns must be a non-empty sequence of column names"
        )
    if (
        isinstance(float_tolerance, bool)
        or not isinstance(float_tolerance, (int, float))
        or not float_tolerance >= 0
    ):
        raise ReportEngineError(
            "invalid_comparison",
            "float_tolerance must be a non-negative number",
        )
    tolerance = float(float_tolerance)

    baseline = [dict(row) for row in baseline_rows]
    candidate = [dict(row) for row in candidate_rows]
    baseline_columns = _columns(baseline)
    candidate_columns = _columns(candidate)
    for rows, columns in ((baseline, baseline_columns), (candidate, candidate_columns)):
        if rows and not set(key_columns).issubset(columns):
            raise ReportEngineError("invalid_comparison", "Result set is missing key columns")
    baseline_set = set(baseline_columns)
    candidate_set = set(candidate_columns)
    missing_columns = tuple(sorted(baseline_set - candidate_set))
    extra_columns = tuple(sorted(candidate_set - baseline_set))
    common_columns = [column for column in baseline_columns if column in candidate_set]

    def index(rows: list[dict[str, Any]]) -> dict[tuple[Any, ...], list[dict[str, Any]]]:
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(_row_key(row, key_columns), []).append(row)
        return grouped

    baseline_index = index(baseline)
    candidate_index = index(candidate)
    baseline_duplicates = sum(
        1 for rows in baseline_index.values() if len(rows) > 1
    )
    candidate_duplicates = sum(
        1 for rows in candidate_index.values() if len(rows) > 1
    )
    missing_keys = tuple(
        key for key in baseline_index if key not in candidate_index
    )
    extra_keys = tuple(key for key in candidate_index if key not in baseline_index)

    mismatched: list[dict[str, Any]] = []
    matched_count = 0
    for key, base_rows in baseline_index.items():
        candidate_matches = candidate_index.get(key)
        if candidate_matches is None:
            continue
        if len(base_rows) != 1 or len(candidate_matches) != 1:
            continue
        matched_count += 1
        base_row = base_rows[0]
        candidate_row = candidate_matches[0]
        for column in common_columns:
            base_value = _row_value(base_row, column)
            candidate_value = _row_value(candidate_row, column)
            if not _values_equal(base_value, candidate_value, tolerance):
                mismatched.append(
                    {
                        "key": _key_dict(key_columns, key),
                        "column": column,
                        "baseline": base_value,
                        "candidate": candidate_value,
                    }
                )

    numeric_totals: dict[str, dict[str, Any]] = {}
    for column in sorted(baseline_set | candidate_set):
        values = [
            row.get(column)
            for row in (*baseline, *candidate)
            if row.get(column) is not None
        ]
        if not values:
            continue
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in values
        ):
            continue
        baseline_total = sum(
            (
                row[column]
                for row in baseline
                if isinstance(row.get(column), (int, float))
                and not isinstance(row.get(column), bool)
            ),
            0,
        )
        candidate_total = sum(
            (
                row[column]
                for row in candidate
                if isinstance(row.get(column), (int, float))
                and not isinstance(row.get(column), bool)
            ),
            0,
        )
        numeric_totals[column] = {
            "baseline": baseline_total,
            "candidate": candidate_total,
            "delta": candidate_total - baseline_total,
        }

    equivalent = (
        all(column in row for rows in (baseline, candidate) for row in rows for column in key_columns)
        and baseline_duplicates == 0
        and candidate_duplicates == 0
        and not missing_columns
        and not extra_columns
        and not missing_keys
        and not extra_keys
        and not mismatched
    )
    return EquivalenceReport(
        equivalent=equivalent,
        key_columns=key_columns,
        float_tolerance=tolerance,
        baseline_row_count=len(baseline),
        candidate_row_count=len(candidate),
        matched_key_count=matched_count,
        baseline_duplicate_keys=baseline_duplicates,
        candidate_duplicate_keys=candidate_duplicates,
        missing_columns=missing_columns,
        extra_columns=extra_columns,
        missing_keys=missing_keys,
        extra_keys=extra_keys,
        mismatched_cells=tuple(mismatched),
        numeric_totals=numeric_totals,
    )


@dataclass(frozen=True)
class GrainJoinResult:
    """Deterministic fan-out-safe join result keyed by one grain column."""

    key_column: str
    join_type: str
    rows: tuple[dict[str, Any], ...]
    matched_count: int
    left_only_count: int
    right_only_count: int


def join_by_grain(
    left_rows: Sequence[Mapping[str, Any]],
    right_rows: Sequence[Mapping[str, Any]],
    *,
    key_column: str,
    right_key_column: str | None = None,
    join_type: str = "full",
    left_name: str = "left",
    right_name: str = "right",
) -> GrainJoinResult:
    """Join two row sets only when non-null grain keys are unique on both sides."""
    if join_type not in {"full", "left", "inner"}:
        raise ReportEngineError(
            "invalid_join", "join_type must be one of full, left or inner"
        )
    if not isinstance(key_column, str) or not key_column:
        raise ReportEngineError("invalid_join", "key_column must be a non-empty string")
    right_key = key_column if right_key_column is None else right_key_column
    if not isinstance(right_key, str) or not right_key:
        raise ReportEngineError(
            "invalid_join", "right_key_column must be a non-empty string"
        )

    left = [dict(row) for row in left_rows]
    right = [dict(row) for row in right_rows]

    left_index: dict[Any, dict[str, Any]] = {}
    right_index: dict[Any, dict[str, Any]] = {}
    left_duplicates = False
    right_duplicates = False
    for row in left:
        raw_key = row.get(key_column)
        if raw_key is None:
            continue
        frozen = _freeze_key_value(raw_key)
        if frozen in left_index:
            left_duplicates = True
        else:
            left_index[frozen] = row
    for row in right:
        raw_key = row.get(right_key)
        if raw_key is None:
            continue
        frozen = _freeze_key_value(raw_key)
        if frozen in right_index:
            right_duplicates = True
        else:
            right_index[frozen] = row

    if left_duplicates or right_duplicates:
        sides = []
        if left_duplicates:
            sides.append("left")
        if right_duplicates:
            sides.append("right")
        side_text = " and ".join(sides)
        raise ReportEngineError(
            "grain_fanout_risk",
            (
                "duplicate non-null join keys detected on the "
                f"{side_text} side would cause grain fan-out"
            ),
        )

    rows: list[dict[str, Any]] = []
    matched_count = 0
    left_only_count = 0
    left_seen_keys: set[Any] = set()
    for left_row in left:
        raw_key = left_row.get(key_column)
        frozen = None if raw_key is None else _freeze_key_value(raw_key)
        right_row = None if frozen is None else right_index.get(frozen)
        if frozen is not None:
            left_seen_keys.add(frozen)
        if right_row is not None:
            matched_count += 1
        else:
            left_only_count += 1
        if join_type == "inner" and right_row is None:
            continue
        rows.append(
            {
                key_column: raw_key,
                f"has_{left_name}": True,
                f"has_{right_name}": right_row is not None,
                left_name: left_row,
                right_name: None if right_row is None else dict(right_row),
            }
        )

    right_only_count = 0
    for right_row in right:
        raw_key = right_row.get(right_key)
        frozen = None if raw_key is None else _freeze_key_value(raw_key)
        if frozen is not None and frozen in left_seen_keys:
            continue
        right_only_count += 1
        if join_type != "full":
            continue
        rows.append(
            {
                key_column: raw_key,
                f"has_{left_name}": False,
                f"has_{right_name}": True,
                left_name: None,
                right_name: dict(right_row),
            }
        )

    return GrainJoinResult(
        key_column=key_column,
        join_type=join_type,
        rows=tuple(rows),
        matched_count=matched_count,
        left_only_count=left_only_count,
        right_only_count=right_only_count,
    )


def _lot_sort_key(value: Any) -> tuple[str, str]:
    return (type(value).__name__, str(value))


def aggregate_orders_by_lot(
    order_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Pre-aggregate flat order-line rows into one fan-out-safe row per lot."""
    from decimal import Decimal

    grouped: dict[Any, dict[str, Any]] = {}
    for row in order_rows:
        raw_lot = row.get("sourcelot")
        if raw_lot is None:
            continue
        lot_key = _freeze_key_value(raw_lot)
        group = grouped.get(lot_key)
        if group is None:
            group = {
                "lot": raw_lot,
                "line_count": 0,
                "orders": set(),
                "order_codes": set(),
                "total_amount": Decimal(0),
                "total_curamount": Decimal(0),
                "total_pndamount": Decimal(0),
            }
            grouped[lot_key] = group
        group["line_count"] += 1
        order_id = row.get("order")
        if order_id is not None:
            group["orders"].add(_freeze_key_value(order_id))
        code = row.get("order_code")
        if code is not None:
            code_text = str(code).strip()
            if code_text:
                group["order_codes"].add(code_text)
        for field_name in ("amount", "curamount", "pndamount"):
            value = row.get(field_name)
            if isinstance(value, bool):
                continue
            if not isinstance(value, (int, float, Decimal)):
                continue
            amount = Decimal(str(value))
            if not amount.is_finite():
                continue
            group[f"total_{field_name}"] += amount

    def json_number(amount: Decimal) -> int | float:
        if amount == amount.to_integral_value():
            return int(amount)
        return float(amount)

    aggregated: list[dict[str, Any]] = []
    for group in sorted(grouped.values(), key=lambda item: _lot_sort_key(item["lot"])):
        codes = sorted(group["order_codes"])
        aggregated.append(
            {
                "lot": group["lot"],
                "order_count": len(group["orders"]),
                "line_count": group["line_count"],
                "order_codes": codes[:20],
                "order_codes_truncated": len(codes) > 20,
                "total_amount": json_number(group["total_amount"]),
                "total_curamount": json_number(group["total_curamount"]),
                "total_pndamount": json_number(group["total_pndamount"]),
            }
        )
    return aggregated
