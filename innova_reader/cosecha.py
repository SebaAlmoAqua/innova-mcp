"""Verified Cosecha definition parsing and disclosure controls.

Only the approved historical form item 285 definition is accepted. The
embedded SQL is verified against the pinned SHA-256 over its exact decoded,
untrimmed UTF-8 text before any metadata or statement text is exposed.
Nothing here executes SQL or logs the statement.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from . import catalog
from .catalog import Node

COSECHA_GUIITEM = 285
COSECHA_SQL_SHA256 = (
    "5d4144897aacb4d8e5bdfb0e7be4df5354c3ebe33cd371f81b3689b608de7799"
)
SQL_DISCLOSURE_ENV = "INNOVA_COSECHA_REVEAL_SQL"
SQL_EXECUTION_ENV = "INNOVA_COSECHA_RUN"
DEFAULT_MAX_ROWS = 100
MAX_ROWS_LIMIT = 500
MAX_WINDOW_DAYS = 31

_LOCAL_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\Z"
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")

_EXPECTED_FILTERS = (
    ("lot", "l", "lot"),
    ("regtime", "r", "Fecha"),
)
APPROVED_COSECHA_OUTPUT_COLUMNS = (
    "FechaCreaciónLote",
    "Tipo MMPP",
    "TipoOrigen",
    "Origen",
    "Lote",
    "lot",
    "Centro",
    "Jaulas",
    "F5s",
    "Dueño MMPP",
    "Productor",
    "Especie",
    "PiezasPlanta",
    "KilosRW",
    "PPRW",
    "PiezasCalibrado",
    "Kilos_Calibrado",
    "Pp_Cali.",
    "Dif.Piezas",
    "%DifPiezas",
    "%R_Calibrado",
    "GuiasCentroCultivo",
)
_FILTER_FIELDS = {
    "paramname": "param_name",
    "tablename": "table_name",
    "columnname": "column_name",
}
_TRUTHY = {"1", "true", "yes", "on"}


class CosechaDefinitionError(ValueError):
    """Typed rejection that never carries the SQL text."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


class CosechaQueryError(ValueError):
    """Typed rejection for caller-supplied query filters or limits."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class CosechaQueryRequest:
    start: datetime | None
    end: datetime | None
    lot: int | None
    max_rows: int


@dataclass(frozen=True)
class PreparedCosechaQuery:
    sql: str
    params: tuple[Any, ...]
    sql_sha256: str
    request: CosechaQueryRequest


@dataclass(frozen=True)
class CosechaFilter:
    param_name: str
    table_name: str
    column_name: str


@dataclass(frozen=True)
class CosechaDefinition:
    sql: str
    sql_sha256: str
    filters: tuple[CosechaFilter, ...]


def sql_disclosure_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator explicitly opted in to SQL text."""
    source = os.environ if environ is None else environ
    return (source.get(SQL_DISCLOSURE_ENV) or "").strip().lower() in _TRUTHY


def sql_execution_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to Cosecha execution."""
    source = os.environ if environ is None else environ
    return (source.get(SQL_EXECUTION_ENV) or "").strip().lower() in _TRUTHY


def _parse_filter(element) -> CosechaFilter:
    values: dict[str, str] = {}
    for child in element:
        field = _FILTER_FIELDS.get(catalog._name(child).lower())
        if field is None:
            continue
        if field in values or list(child):
            raise CosechaDefinitionError(
                "malformed_definition", "malformed Cosecha filter field"
            )
        value = (child.text or "").strip()
        if not value:
            raise CosechaDefinitionError(
                "malformed_definition", "empty Cosecha filter field"
            )
        values[field] = value
    if len(values) != len(_FILTER_FIELDS):
        raise CosechaDefinitionError(
            "malformed_definition", "incomplete Cosecha filter mapping"
        )
    return CosechaFilter(
        param_name=values["param_name"],
        table_name=values["table_name"],
        column_name=values["column_name"],
    )


def parse_verified_definition(xmldata: str | None) -> CosechaDefinition:
    """Parse and verify the Cosecha definition payload.

    Rejects malformed XML, duplicate Sql/filter elements, unexpected filter
    mappings, and any SQL whose untrimmed decoded UTF-8 SHA-256 differs from
    the pinned approved digest. Error details never include the statement.
    """
    if not xmldata or not xmldata.strip():
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition payload is missing"
        )
    root = catalog._parse_document(xmldata)
    if root is None or root.tag.lower() != "dataroot":
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition root is not DataRoot"
        )

    sql_elements = [
        element
        for element in root.iter()
        if element is not root and catalog._name(element).lower() == "sql"
    ]
    if not sql_elements:
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition has no Sql element"
        )
    if len(sql_elements) > 1:
        raise CosechaDefinitionError(
            "ambiguous_definition", "Cosecha definition has multiple Sql elements"
        )
    sql_element = sql_elements[0]
    if list(sql_element):
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha Sql element is not plain text"
        )
    sql = sql_element.text or ""
    if not sql.strip():
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha Sql element is empty"
        )
    from .report_engine import sql_sha256

    digest = sql_sha256(sql)
    if digest != COSECHA_SQL_SHA256:
        raise CosechaDefinitionError(
            "definition_drift",
            "Cosecha Sql SHA-256 does not match the approved digest",
        )

    documents = catalog._documents(xmldata)
    filter_elements = [
        element
        for document in documents
        for element in document.iter()
        if catalog._name(element).lower() == "mp5pivotgridgridfilter"
    ]
    if len(filter_elements) < 2:
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition requires two filter elements"
        )
    if len(filter_elements) > 2:
        raise CosechaDefinitionError(
            "ambiguous_definition", "Cosecha definition has extra filter elements"
        )
    filters = tuple(_parse_filter(element) for element in filter_elements)
    observed = tuple(
        (item.param_name, item.table_name, item.column_name) for item in filters
    )
    if observed != _EXPECTED_FILTERS:
        raise CosechaDefinitionError(
            "definition_drift", "Cosecha filter mapping does not match approval"
        )
    return CosechaDefinition(sql=sql, sql_sha256=digest, filters=filters)


def resolve_verified_definition(nodes: Iterable[Node]) -> CosechaDefinition:
    """Resolve one verified definition across references sharing form item 285."""
    materialized = list(nodes)
    if any(node.guiitem != COSECHA_GUIITEM for node in materialized):
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition requires form item 285"
        )
    payloads = [
        node.xmldata
        for node in materialized
        if node.xmldata and node.xmldata.strip()
    ]
    if not payloads:
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha form has no definition payload"
        )
    definitions = [parse_verified_definition(payload) for payload in payloads]
    first = definitions[0]
    for item in definitions[1:]:
        if item != first:
            raise CosechaDefinitionError(
                "ambiguous_definition", "conflicting Cosecha definition references"
            )
    return first


def _parse_local_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _LOCAL_DATETIME.match(value):
        raise CosechaQueryError(
            "invalid_filter",
            f"{field} requires a server-local ISO-8601 datetime without timezone offset",
        )
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise CosechaQueryError(
            "invalid_filter",
            f"{field} requires a server-local ISO-8601 datetime without timezone offset",
        ) from None


def parse_query_request(
    *,
    start: str | None = None,
    end: str | None = None,
    lot: int | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> CosechaQueryRequest:
    """Validate caller filters and limits before any catalog read."""
    if (start is None) != (end is None):
        raise CosechaQueryError(
            "invalid_filter", "start and end must be provided together"
        )
    if start is None and lot is None:
        raise CosechaQueryError(
            "invalid_filter", "provide a registration window or a lot"
        )
    parsed_start = _parse_local_datetime(start, "start") if start is not None else None
    parsed_end = _parse_local_datetime(end, "end") if end is not None else None
    if parsed_start is not None and parsed_end is not None:
        if parsed_start >= parsed_end:
            raise CosechaQueryError(
                "invalid_filter", "start must be earlier than end"
            )
        if parsed_end - parsed_start > timedelta(days=MAX_WINDOW_DAYS):
            raise CosechaQueryError(
                "invalid_filter",
                f"registration window must not exceed {MAX_WINDOW_DAYS} days",
            )
    if lot is not None:
        if isinstance(lot, bool) or not isinstance(lot, int) or lot <= 0:
            raise CosechaQueryError(
                "invalid_filter", "lot must be a positive integer"
            )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise CosechaQueryError(
            "invalid_limit", f"max_rows must be between 1 and {MAX_ROWS_LIMIT}"
        )
    return CosechaQueryRequest(
        start=parsed_start,
        end=parsed_end,
        lot=lot,
        max_rows=max_rows,
    )


def _scan_template(sql: str) -> list[int]:
    """Return active ``{0}`` offsets, rejecting comments/strings safely."""
    offsets: list[int] = []
    first_word: str | None = None
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            newline = sql.find("\n", index + 2)
            index = length if newline < 0 else newline + 1
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            end = sql.find("*/", index + 2)
            if end < 0:
                raise CosechaDefinitionError(
                    "malformed_definition",
                    "Cosecha definition has an unterminated block comment",
                )
            index = end + 2
            continue
        if char == "'":
            cursor = index + 1
            while cursor < length:
                if sql[cursor] == "'":
                    if cursor + 1 < length and sql[cursor + 1] == "'":
                        cursor += 2
                        continue
                    break
                cursor += 1
            if cursor >= length:
                raise CosechaDefinitionError(
                    "malformed_definition",
                    "Cosecha definition has an unterminated string literal",
                )
            index = cursor + 1
            continue
        if char == ";":
            raise CosechaDefinitionError(
                "unsafe_statement",
                "Cosecha definition must contain a single read-only statement",
            )
        if first_word is None and not char.isspace():
            match = re.match(r"[A-Za-z_][A-Za-z0-9_]*", sql[index:])
            if match is None or match.group(0).upper() != "SELECT":
                raise CosechaDefinitionError(
                    "unsafe_statement",
                    "Cosecha definition must be a single read-only query",
                )
            first_word = match.group(0)
            index += len(first_word)
            continue
        if sql.startswith("{0}", index):
            offsets.append(index)
            index += 3
            continue
        index += 1
    if first_word is None:
        raise CosechaDefinitionError(
            "unsafe_statement", "Cosecha definition must be a single read-only query"
        )
    return offsets


def prepare_verified_query(
    definition: CosechaDefinition, request: CosechaQueryRequest
) -> PreparedCosechaQuery:
    """Bind validated filters into the verified template using placeholders."""
    from .report_engine import sql_sha256

    raw_digest = sql_sha256(definition.sql)
    if definition.sql_sha256 != COSECHA_SQL_SHA256 or raw_digest != COSECHA_SQL_SHA256:
        raise CosechaDefinitionError(
            "definition_drift",
            "Cosecha Sql SHA-256 does not match the approved digest",
        )
    observed = tuple(
        (item.param_name, item.table_name, item.column_name)
        for item in definition.filters
    )
    if observed != _EXPECTED_FILTERS:
        raise CosechaDefinitionError(
            "definition_drift", "Cosecha filter mapping does not match approval"
        )
    by_param = {item.param_name: item for item in definition.filters}
    for item in definition.filters:
        if not _IDENTIFIER.match(item.table_name) or not _IDENTIFIER.match(
            item.column_name
        ):
            raise CosechaDefinitionError(
                "malformed_definition", "Cosecha filter identifier is invalid"
            )

    normalized = definition.sql.replace("\u00a0", " ")
    offsets = _scan_template(normalized)
    if len(offsets) == 0:
        raise CosechaDefinitionError(
            "malformed_definition", "Cosecha definition has no filter placeholder"
        )
    if len(offsets) > 1:
        raise CosechaDefinitionError(
            "ambiguous_definition", "Cosecha definition has multiple filter placeholders"
        )

    clauses: list[str] = []
    params: list[Any] = []
    regtime = by_param["regtime"]
    lot_filter = by_param["lot"]
    if request.start is not None and request.end is not None:
        column = f"{regtime.table_name}.{regtime.column_name}"
        clauses.append(f"AND {column} >= ?")
        clauses.append(f"AND {column} < ?")
        params.extend((request.start, request.end))
    if request.lot is not None:
        clauses.append(f"AND {lot_filter.table_name}.{lot_filter.column_name} = ?")
        params.append(request.lot)
    if not clauses:
        raise CosechaQueryError(
            "invalid_filter", "provide a registration window or a lot"
        )

    offset = offsets[0]
    statement = (
        normalized[:offset]
        + " "
        + " ".join(clauses)
        + " "
        + normalized[offset + len("{0}") :]
    )
    return PreparedCosechaQuery(
        sql=statement,
        params=tuple(params),
        sql_sha256=raw_digest,
        request=request,
    )


def definition_metadata(
    definition: CosechaDefinition,
    *,
    include_sql: bool = False,
    exposure_allowed: bool = False,
    approved_output_columns: Iterable[str] | None = None,
) -> dict:
    """Return safe metadata, revealing SQL only with both local controls."""
    columns = (
        APPROVED_COSECHA_OUTPUT_COLUMNS
        if approved_output_columns is None
        else tuple(approved_output_columns)
    )
    payload = {
        "guiitem": COSECHA_GUIITEM,
        "sql_sha256": definition.sql_sha256,
        "sql_length": len(definition.sql),
        "filters": [
            {
                "param_name": item.param_name,
                "table_name": item.table_name,
                "column_name": item.column_name,
            }
            for item in definition.filters
        ],
        "approved_output_columns": list(columns),
        "sql_included": False,
    }
    if include_sql:
        if exposure_allowed:
            payload["sql"] = definition.sql
            payload["sql_included"] = True
        else:
            payload["sql_omitted"] = "env_opt_in_required"
    return payload
