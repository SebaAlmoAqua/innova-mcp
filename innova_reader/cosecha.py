"""Verified Cosecha definition parsing and disclosure controls.

Only the approved historical form item 285 definition is accepted. The
embedded SQL is verified against the pinned SHA-256 over its exact decoded,
untrimmed UTF-8 text before any metadata or statement text is exposed.
Nothing here executes SQL or logs the statement.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Iterable, Mapping

from . import catalog
from .catalog import Node

COSECHA_GUIITEM = 285
COSECHA_SQL_SHA256 = (
    "5d4144897aacb4d8e5bdfb0e7be4df5354c3ebe33cd371f81b3689b608de7799"
)
SQL_DISCLOSURE_ENV = "INNOVA_COSECHA_REVEAL_SQL"

_EXPECTED_FILTERS = (
    ("lot", "l", "lot"),
    ("regtime", "r", "Fecha"),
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
    digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()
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
    payloads = [
        node.xmldata
        for node in nodes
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


def definition_metadata(
    definition: CosechaDefinition,
    *,
    include_sql: bool = False,
    exposure_allowed: bool = False,
) -> dict:
    """Return safe metadata, revealing SQL only with both local controls."""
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
        "sql_included": False,
    }
    if include_sql:
        if exposure_allowed:
            payload["sql"] = definition.sql
            payload["sql_included"] = True
        else:
            payload["sql_omitted"] = "env_opt_in_required"
    return payload
