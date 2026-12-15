"""Hardened, pure core Knowledge Graph builder and offline CLI.

The builder consumes structured configuration rows, never touches live I/O in
``build_core_graph``, stores only allowlisted metadata and hashes, and omits
sensitive columns and unsafe text fail-closed. The CLI is opt-in only
(``INNOVA_GRAPH_BUILD=1``) and publishes immutable SQLite snapshots through
``kg_sqlite.publish_generation``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import kg_model, kg_sqlite
from .kg_model import (
    CoreGraphInputs,
    GraphEdge,
    GraphNode,
    GraphSnapshot,
    KnowledgeGraphError,
    KnowledgeGraphValidationError,
    SCHEMA_VERSION,
    build_snapshot_metadata,
    compute_source_hash,
    validate_safe_text,
)

GRAPH_BUILD_ENV = "INNOVA_GRAPH_BUILD"
GRAPH_OUT_DIR_ENV = "INNOVA_GRAPH_OUT_DIR"
VALID_PILLARS = ("core",)
_TRUTHY = {"1", "true", "yes", "on"}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_KNOWN_TABLE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$#@]*")
_SQL_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$#@]*")
_SQL_KEYWORDS = frozenset(
    {
        "select",
        "values",
        "openrowset",
        "openjson",
        "openxml",
        "changetable",
        "containstable",
        "freetexttable",
        "where",
        "join",
        "inner",
        "left",
        "right",
        "full",
        "cross",
        "outer",
        "on",
        "group",
        "order",
        "having",
        "union",
        "all",
        "top",
        "distinct",
        "case",
        "when",
        "then",
        "else",
        "end",
        "and",
        "or",
        "not",
        "is",
        "null",
        "as",
        "with",
        "insert",
        "update",
        "delete",
        "merge",
        "exec",
        "execute",
        "declare",
        "set",
        "if",
        "begin",
        "return",
        "table",
        "only",
    }
)

_SUBSYSTEMS = {
    "gui": "ui",
    "menu_node": "ui",
    "form": "ui",
    "assembly": "ui",
    "application": "ui",
    "dashboard": "ui",
    "dashboard_component": "ui",
    "criteria": "ui",
    "table": "schema",
    "column": "schema",
    "external_table": "external",
    "unresolved_object": "schema",
    "department": "plant",
    "section": "plant",
    "prunit": "plant",
    "station": "plant",
    "xactpath": "plant",
    "configtable": "plant",
    "device": "device",
    "device_type": "device",
    "device_family": "device",
    "alarm": "device",
    "sysprogram": "program",
    "schprogram": "program",
    "sp_interface": "program",
    "unitop": "unitop",
    "unitopset": "unitop",
    "script": "script",
}


def graph_build_allowed(environ: Mapping[str, str] | None = None) -> bool:
    source = os.environ if environ is None else environ
    return (source.get(GRAPH_BUILD_ENV) or "").strip().lower() in _TRUTHY


def safe_parse_xml(
    xml_text: str,
    *,
    max_bytes: int = 2_000_000,
    max_depth: int = 32,
    max_elements: int = 50_000,
) -> ET.Element | None:
    """Parse bounded XML without DTD/entity declarations or raw error text."""
    if not isinstance(xml_text, str):
        raise KnowledgeGraphValidationError("XML input must be a string")
    if not xml_text.strip():
        return None
    encoded = xml_text.encode("utf-8")
    if len(encoded) > max_bytes:
        raise KnowledgeGraphValidationError(
            "XML exceeds the maximum UTF-8 byte budget"
        )
    lowered = xml_text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise KnowledgeGraphValidationError(
            "XML contains a forbidden declaration"
        )
    try:
        root = ET.fromstring(xml_text)
    except (ET.ParseError, ValueError):
        return None
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > max_elements:
            raise KnowledgeGraphValidationError(
                "XML exceeds the maximum element count"
            )
        if depth > max_depth:
            raise KnowledgeGraphValidationError(
                "XML exceeds the maximum nesting depth"
            )
        for child in list(element):
            stack.append((child, depth + 1))
    return root


def _mask_sql(sql_text: str) -> str:
    chars = list(sql_text.replace("\u00a0", " "))
    out: list[str] = []
    index = 0
    length = len(chars)
    while index < length:
        char = chars[index]
        if char == "'":
            out.append(" ")
            index += 1
            while index < length:
                if chars[index] == "'":
                    if index + 1 < length and chars[index + 1] == "'":
                        out.append(" ")
                        out.append(" ")
                        index += 2
                        continue
                    out.append(" ")
                    index += 1
                    break
                out.append("\n" if chars[index] == "\n" else " ")
                index += 1
            continue
        if char == "-" and index + 1 < length and chars[index + 1] == "-":
            out.append(" ")
            out.append(" ")
            index += 2
            while index < length and chars[index] not in "\r\n":
                out.append(" ")
                index += 1
            continue
        if char == "/" and index + 1 < length and chars[index + 1] == "*":
            out.append(" ")
            out.append(" ")
            index += 2
            while index < length:
                if (
                    chars[index] == "*"
                    and index + 1 < length
                    and chars[index + 1] == "/"
                ):
                    out.append(" ")
                    out.append(" ")
                    index += 2
                    break
                out.append("\n" if chars[index] == "\n" else " ")
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _skip_spaces(text: str, index: int) -> int:
    while index < len(text) and text[index].isspace():
        index += 1
    return index


def _read_ident_part(text: str, index: int) -> tuple[str | None, int]:
    if index >= len(text):
        return None, index
    if text[index] == "[":
        end = text.find("]", index + 1)
        if end == -1:
            return None, index
        return text[index + 1 : end].strip(), end + 1
    match = _SQL_IDENT_RE.match(text, index)
    if match is None:
        return None, index
    return match.group(0), match.end()


def _parse_table_chain(text: str, index: int) -> list[str] | None:
    index = _skip_spaces(text, index)
    if index >= len(text) or text[index] in "(@#":
        return None
    part, index = _read_ident_part(text, index)
    if part is None or not part:
        return None
    if part.startswith("#") or part.startswith("@"):
        return None
    parts = [part]
    while True:
        probe = _skip_spaces(text, index)
        if probe >= len(text) or text[probe] != ".":
            break
        index = probe + 1
        probe = _skip_spaces(text, index)
        if probe < len(text) and text[probe] == ".":
            parts.append("")
            index = probe + 1
            probe = _skip_spaces(text, index)
            if probe >= len(text) or text[probe] in "(@#":
                break
            part, index = _read_ident_part(text, probe)
            if part is None or not part:
                break
            parts.append(part)
            continue
        if probe >= len(text) or text[probe] in "(@#":
            break
        part, index = _read_ident_part(text, probe)
        if part is None or not part:
            break
        parts.append(part)
    return parts


def extract_sql_table_refs(
    sql_text: str, known_local_tables: set[str]
) -> tuple[set[str], set[str], set[str]]:
    """Extract local, external and unresolved table refs from SQL text."""
    if not isinstance(sql_text, str) or not sql_text.strip():
        return set(), set(), set()
    masked = _mask_sql(sql_text)
    cte_names: set[str] = set()
    for match in re.finditer(
        r"(?:\bWITH\b|,)\s*(\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_]*)"
        r"(?:\s*\([^)]*\))?\s+AS\s*\(",
        masked,
        re.IGNORECASE,
    ):
        name = match.group(1).strip("[]").strip().lower()
        if name:
            cte_names.add(name)

    known = {table.lower() for table in known_local_tables}
    local: set[str] = set()
    external: set[str] = set()
    unresolved: set[str] = set()
    for match in re.finditer(r"\b(?:FROM|JOIN)\b", masked, re.IGNORECASE):
        parts = _parse_table_chain(masked, match.end())
        if not parts:
            continue
        lowered = [part.lower() for part in parts]
        if any(not part for part in lowered[:1]):
            continue
        if len(lowered) == 1:
            table = lowered[0]
            if table in _SQL_KEYWORDS or table in cte_names:
                continue
            if table.startswith("#") or table.startswith("@"):
                continue
            if table in known:
                local.add(f"dbo.{table}")
            else:
                unresolved.add(table)
        elif len(lowered) == 2:
            table = lowered[1]
            if not table or table in _SQL_KEYWORDS:
                continue
            if table.startswith("#") or table.startswith("@"):
                continue
            if table in known:
                local.add(f"dbo.{table}")
            else:
                unresolved.add(table)
        else:
            table = lowered[-1]
            if not table or table in _SQL_KEYWORDS:
                continue
            table = table.lstrip("#@")
            if not table:
                continue
            schema = lowered[-2] or "dbo"
            database = lowered[-3]
            if not database:
                continue
            if database == "historico_magallanes":
                if table in known:
                    local.add(f"dbo.{table}")
                else:
                    unresolved.add(table)
            else:
                external.add(f"{database}.{schema}.{table}")
    return local, external, unresolved


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if not isinstance(value, (str, int, float)):
        return None
    text = str(value).replace("\x00", "").strip()
    return text or None


def _safe_pk(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip()
    if not raw:
        return None
    sanitized = re.sub(r"[^A-Za-z0-9_.-]", "_", raw)
    sanitized = sanitized.lstrip("_")
    if not sanitized:
        return None
    return sanitized[:80]


def _row_pk(row: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        if key in row:
            pk = _safe_pk(row.get(key))
            if pk is not None:
                return pk
    return None


def _truthy_bool(value: Any, *, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
    return bool(value)


def _safe_name(
    kind: str, pk: str, *candidates: Any, max_length: int = 200
) -> str:
    for candidate in candidates:
        text = _clean_text(candidate)
        if text is None:
            continue
        text = text[:max_length]
        try:
            return validate_safe_text("name", text, max_length=max_length)
        except KnowledgeGraphValidationError:
            continue
    return f"{kind} {pk}"


def _safe_code(value: Any, *, max_length: int = 120) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    text = text[:max_length]
    try:
        return validate_safe_text("code", text, max_length=max_length)
    except KnowledgeGraphValidationError:
        return None


def _safe_attr_text(value: Any, *, max_length: int = 120) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    text = text[:max_length]
    try:
        return validate_safe_text("attribute", text, max_length=max_length)
    except KnowledgeGraphValidationError:
        return None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _split_table_name(value: Any) -> tuple[str, str] | None:
    text = _clean_text(value)
    if text is None:
        return None
    text = text.replace("[", "").replace("]", "")
    parts = [part.strip().lower() for part in text.split(".")]
    if len(parts) >= 3:
        schema, table = parts[-2] or "dbo", parts[-1]
    elif len(parts) == 2:
        schema, table = parts[0] or "dbo", parts[1]
    else:
        schema, table = "dbo", parts[0]
    if not table or not re.fullmatch(r"[a-z0-9_#@$]+", table):
        return None
    if not re.fullmatch(r"[a-z0-9_#@$]+", schema):
        schema = "dbo"
    return schema, table


def _attr_token(pk: str) -> int | str:
    return int(pk) if pk.isdigit() else pk


def _local_tag(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].casefold()


def _xml_attr(element: ET.Element, *names: str) -> str | None:
    wanted = {name.casefold() for name in names}
    for key, value in element.attrib.items():
        if key.rsplit("}", 1)[-1].casefold() in wanted:
            return value
    return None


class _GraphAssembler:
    def __init__(self, inputs: CoreGraphInputs) -> None:
        self.inputs = inputs
        self.nodes: dict[str, GraphNode] = {}
        self.edges: list[GraphEdge] = []
        self.table_nodes: dict[str, str] = {}
        self.table_nodes_by_name: dict[str, str] = {}
        self.known_local_tables: set[str] = set()

    def add_node(
        self,
        node_id: str,
        kind: str,
        name: str,
        source_table: str,
        *,
        code: str | None = None,
        tier: str = "core",
        active: bool = True,
        attributes: Mapping[str, Any] | None = None,
    ) -> str | None:
        if node_id in self.nodes:
            if attributes:
                self._merge_attributes(node_id, attributes)
            return node_id
        subsystem = _SUBSYSTEMS.get(kind, "core")
        try:
            node = GraphNode(
                node_id,
                kind,
                subsystem,
                name,
                source_table,
                code=code,
                tier=tier,
                active=active,
                attributes=dict(attributes or {}),
            )
        except KnowledgeGraphValidationError:
            pk = node_id.split(":", 1)[-1]
            synthetic_name = _safe_name(kind, pk)
            safe_code = None
            if code is not None:
                safe_code = _safe_code(code)
            try:
                node = GraphNode(
                    node_id,
                    kind,
                    subsystem,
                    synthetic_name,
                    source_table,
                    code=safe_code,
                    tier=tier,
                    active=active,
                    attributes={},
                )
            except KnowledgeGraphValidationError:
                return None
        self.nodes[node_id] = node
        return node_id

    def _merge_attributes(
        self, node_id: str, extra: Mapping[str, Any]
    ) -> None:
        node = self.nodes.get(node_id)
        if node is None:
            return
        merged = dict(node.attributes or {})
        merged.update(extra)
        try:
            updated = GraphNode(
                node.node_id,
                node.kind,
                node.subsystem,
                node.name,
                node.source_table,
                code=node.code,
                tier=node.tier,
                active=node.active,
                attributes=merged,
                search_text=node.search_text,
            )
        except KnowledgeGraphValidationError:
            return
        self.nodes[node_id] = updated

    def add_edge(
        self,
        src_id: str,
        dst_id: str,
        rel_type: str,
        confidence: str,
        edge_class: str,
        *,
        impact_reverse: bool = False,
        impact_forward: bool = False,
        path_allowed: bool = True,
    ) -> None:
        if src_id not in self.nodes or dst_id not in self.nodes:
            return
        digest = hashlib.sha256(
            f"{src_id}|{rel_type}|{dst_id}".encode("utf-8")
        ).hexdigest()[:20]
        evidence = f"{rel_type}_{digest}"
        try:
            edge = GraphEdge(
                src_id,
                dst_id,
                rel_type,
                confidence,
                edge_class,
                evidence,
                impact_reverse=impact_reverse,
                impact_forward=impact_forward,
                path_allowed=path_allowed,
            )
        except KnowledgeGraphValidationError:
            return
        self.edges.append(edge)

    def resolve_table(self, full_name: str) -> str | None:
        lowered = full_name.lower()
        if lowered in self.table_nodes:
            return self.table_nodes[lowered]
        if "." in lowered:
            schema, _, table = lowered.rpartition(".")
            key = f"{schema}.{table}"
            if key in self.table_nodes:
                return self.table_nodes[key]
            if table in self.table_nodes_by_name:
                return self.table_nodes_by_name[table]
        return self.table_nodes_by_name.get(lowered)

    def _ensure_local_table(self, full_name: str) -> str | None:
        existing = self.resolve_table(full_name)
        if existing is not None:
            return existing
        split = _split_table_name(full_name)
        if split is None:
            return None
        schema, table = split
        node_id = f"table:{schema}.{table}"
        self.add_node(
            node_id,
            "table",
            f"{schema}.{table}",
            "sys.tables",
            code=f"{schema}.{table}",
            attributes={"approx_rows": None, "is_transactional": False},
        )
        self.table_nodes[f"{schema}.{table}"] = node_id
        self.table_nodes_by_name.setdefault(table, node_id)
        return node_id

    def _ensure_external_table(self, ref: str) -> str | None:
        node_id = f"external_table:{ref}"
        if node_id not in self.nodes:
            self.add_node(
                node_id,
                "external_table",
                ref,
                "sql",
                code=ref,
            )
        return node_id if node_id in self.nodes else None

    def _ensure_unresolved(self, ref: str) -> str | None:
        node_id = f"unresolved_object:{ref}"
        if node_id not in self.nodes:
            self.add_node(
                node_id,
                "unresolved_object",
                ref,
                "sql",
                code=ref,
            )
        return node_id if node_id in self.nodes else None

    def emit_sql_refs(self, src_id: str, sql_text: str) -> dict[str, Any]:
        if not isinstance(sql_text, str) or not sql_text.strip():
            return {}
        local, external, unresolved = extract_sql_table_refs(
            sql_text, self.known_local_tables
        )
        for ref in sorted(local):
            target = self._ensure_local_table(ref)
            if target is not None:
                self.add_edge(
                    src_id,
                    target,
                    "reads",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                )
        for ref in sorted(external):
            target = self._ensure_external_table(ref)
            if target is not None:
                self.add_edge(
                    src_id,
                    target,
                    "reads",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                )
        for ref in sorted(unresolved):
            target = self._ensure_unresolved(ref)
            if target is not None:
                self.add_edge(
                    src_id,
                    target,
                    "reads",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                )
        digest = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()[:64]
        return {
            "has_sql": True,
            "sql_sha256": digest,
            "sql_table_count": len(local) + len(external) + len(unresolved),
        }

    def create_tables(self) -> None:
        table_rows: dict[tuple[str, str], Mapping[str, Any]] = {}
        for row in self.inputs.tables:
            if not isinstance(row, Mapping):
                continue
            split = _split_table_name(row.get("table") or row.get("name"))
            if split is None:
                continue
            schema, table = split
            table_rows.setdefault((schema, table), row)
            self.known_local_tables.add(table)

        base_objects: dict[str, Mapping[str, Any]] = {}
        for row in self.inputs.base_objects:
            if not isinstance(row, Mapping):
                continue
            split = _split_table_name(row.get("tablename"))
            if split is None:
                continue
            _, table = split
            base_objects[table] = row
            self.known_local_tables.add(table)

        referenced: set[tuple[str, str]] = set()
        for row in self.inputs.excolumns:
            if isinstance(row, Mapping):
                split = _split_table_name(
                    row.get("tablename") or row.get("table")
                )
                if split:
                    referenced.add(split)
                    self.known_local_tables.add(split[1])
        for row in self.inputs.custom_columns:
            if isinstance(row, Mapping):
                split = _split_table_name(
                    f"{row.get('schema') or 'dbo'}.{row.get('table')}"
                    if row.get("table") is not None
                    else None
                )
                if split:
                    referenced.add(split)
                    self.known_local_tables.add(split[1])
        for row in self.inputs.configtables:
            if isinstance(row, Mapping):
                split = _split_table_name(
                    row.get("tablename") or row.get("table")
                )
                if split:
                    referenced.add(split)
                    self.known_local_tables.add(split[1])

        all_tables = set(table_rows) | {
            ("dbo", table) for table in base_objects
        } | referenced
        for schema, table in sorted(all_tables):
            row = table_rows.get((schema, table))
            approx_rows = (
                _safe_int(row.get("approx_rows")) if row is not None else None
            )
            attributes: dict[str, Any] = {
                "approx_rows": approx_rows,
                "is_transactional": bool(
                    approx_rows is not None and approx_rows > 50_000
                ),
            }
            base_object = base_objects.get(table)
            if base_object is not None:
                idcolumn = _safe_attr_text(
                    base_object.get("idcolumn"), max_length=120
                )
                prefix = _safe_attr_text(
                    base_object.get("prefix"), max_length=120
                )
                if idcolumn is not None:
                    attributes["idcolumn"] = idcolumn
                if prefix is not None:
                    attributes["prefix"] = prefix
                attributes["base_object_stale"] = row is None
            node_id = f"table:{schema}.{table}"
            full_name = f"{schema}.{table}"
            self.add_node(
                node_id,
                "table",
                full_name,
                "sys.tables",
                code=full_name,
                attributes=attributes,
            )
            self.table_nodes[f"{schema}.{table}"] = node_id
            self.table_nodes.setdefault(full_name, node_id)
            self.table_nodes_by_name.setdefault(table, node_id)

    def create_columns(self) -> None:
        excolumns: dict[tuple[str, str], Mapping[str, Any]] = {}
        for row in self.inputs.excolumns:
            if not isinstance(row, Mapping):
                continue
            split = _split_table_name(
                row.get("tablename") or row.get("table")
            )
            column = _clean_text(
                row.get("columnname") or row.get("column")
            )
            if split is None or column is None:
                continue
            table_id = self.resolve_table(f"{split[0]}.{split[1]}")
            if table_id is None:
                table_id = self._ensure_local_table(f"{split[0]}.{split[1]}")
            if table_id is None:
                continue
            excolumns[(table_id, column.lower())] = row

        live: dict[tuple[str, str], Mapping[str, Any]] = {}
        for row in self.inputs.custom_columns:
            if not isinstance(row, Mapping):
                continue
            split = _split_table_name(
                f"{row.get('schema') or 'dbo'}.{row.get('table')}"
                if row.get("table") is not None
                else None
            )
            column = _clean_text(
                row.get("column") or row.get("columnname")
            )
            if split is None or column is None:
                continue
            table_id = self.resolve_table(f"{split[0]}.{split[1]}")
            if table_id is None:
                table_id = self._ensure_local_table(f"{split[0]}.{split[1]}")
            if table_id is None:
                continue
            live[(table_id, column.lower())] = row

        for table_id, column in sorted(set(excolumns) | set(live)):
            ex_row = excolumns.get((table_id, column))
            live_row = live.get((table_id, column))
            if ex_row is not None and live_row is not None:
                drift = "aligned"
            elif ex_row is not None:
                drift = "stale_registry"
            else:
                drift = "unregistered"
            table_full = table_id.split(":", 1)[1]
            node_id = f"column:{table_full}.{column}"
            attributes: dict[str, Any] = {"registry_drift": drift}
            if live_row is not None:
                data_type = _safe_attr_text(
                    live_row.get("data_type") or live_row.get("datatype"),
                    max_length=64,
                )
                if data_type is not None:
                    attributes["data_type"] = data_type
            display_name = _clean_text(
                (ex_row.get("columnname") if ex_row else None)
                or (live_row.get("column") if live_row else None)
                or column
            )
            self.add_node(
                node_id,
                "column",
                _safe_name("column", column, display_name),
                "sys.columns",
                code=column,
                tier="column",
                attributes=attributes,
            )
            if node_id not in self.nodes:
                continue
            self.add_edge(
                table_id,
                node_id,
                "has_column",
                "config_join",
                "hierarchy",
            )
            if ex_row is not None:
                lookupquery = ex_row.get("lookupquery")
                if isinstance(lookupquery, str) and lookupquery.strip():
                    analysis = self.emit_sql_refs(node_id, lookupquery)
                    if analysis:
                        self._merge_attributes(node_id, analysis)

    def create_ui(self) -> None:
        gui_ids: set[str] = set()
        for row in self.inputs.guis:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "gui", "id", "guipk")
            if pk is None:
                continue
            node_id = f"gui:{pk}"
            name = _safe_name(
                "gui",
                pk,
                row.get("displayname"),
                row.get("name"),
                row.get("description"),
                row.get("title"),
            )
            self.add_node(
                node_id,
                "gui",
                name,
                "dbo.base_guis",
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                gui_ids.add(node_id)

        assembly_maps: dict[str, str] = {}
        for row in self.inputs.assemblies:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "assembly", "id", "assemblyid")
            if pk is None:
                continue
            node_id = f"assembly:{pk}"
            partialname = _safe_attr_text(
                row.get("partialname"), max_length=120
            )
            name = _safe_name(
                "assembly",
                pk,
                row.get("assemblyname"),
                row.get("name"),
                row.get("description"),
                partialname,
            )
            self.add_node(
                node_id,
                "assembly",
                name,
                "dbo.base_assemblies",
                code=_safe_code(partialname),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                if partialname:
                    assembly_maps.setdefault(partialname.lower(), node_id)
                lowered_name = name.lower()
                assembly_maps.setdefault(lowered_name, node_id)
                code_value = _safe_code(partialname)
                if code_value:
                    assembly_maps.setdefault(code_value.lower(), node_id)
                assembly_name = _safe_attr_text(
                    row.get("assemblyname"), max_length=120
                )
                if assembly_name:
                    assembly_maps.setdefault(assembly_name.lower(), node_id)

        form_assembly: dict[str, str] = {}
        form_ids: set[str] = set()
        for row in self.inputs.guiitems:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "guiitem", "id")
            if pk is None:
                continue
            node_id = f"form:{pk}"
            code_value = _safe_code(
                row.get("controllerextclass")
                or row.get("class")
                or row.get("formclass")
            )
            name = _safe_name(
                "form",
                pk,
                row.get("name"),
                row.get("description"),
                row.get("displayname"),
                code_value,
            )
            sql_pieces: list[str] = []
            xmldata = row.get("xmldata")
            if isinstance(xmldata, str) and xmldata.strip():
                try:
                    root = safe_parse_xml(xmldata)
                except KnowledgeGraphValidationError:
                    root = None
                if root is not None:
                    for element in root.iter():
                        if _local_tag(element.tag) == "sql":
                            text = "".join(element.itertext()).strip()
                            if text:
                                sql_pieces.append(text)
            self.add_node(
                node_id,
                "form",
                name,
                "dbo.base_guiitems",
                code=code_value,
                active=_truthy_bool(
                    row.get("active"), default=True
                ),
            )
            if node_id not in self.nodes:
                continue
            if sql_pieces:
                analysis = self.emit_sql_refs(
                    node_id, "\n".join(sql_pieces)
                )
                if analysis:
                    self._merge_attributes(node_id, analysis)
            form_ids.add(node_id)
            assembly_ref = _row_pk(
                row,
                "controllerassemblyid",
                "assembly",
                "assemblyid",
                "assembly_id",
            )
            if assembly_ref is not None:
                form_assembly[node_id] = f"assembly:{assembly_ref}"
            elif code_value:
                matched = assembly_maps.get(code_value.lower())
                if matched:
                    form_assembly[node_id] = matched

        app_ids: set[str] = set()
        for row in self.inputs.applications:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "application", "app", "id")
            if pk is None:
                continue
            node_id = f"application:{pk}"
            name = _safe_name(
                "application",
                pk,
                row.get("name"),
                row.get("description"),
            )
            self.add_node(
                node_id,
                "application",
                name,
                "dbo.base_applications",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                app_ids.add(node_id)

        menu_parent_links: list[tuple[str, str]] = []
        menu_gui_links: list[tuple[str, str]] = []
        menu_form_links: list[tuple[str, str]] = []
        menu_app_links: list[tuple[str, str]] = []
        for row in self.inputs.guinodes:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "guinode", "id")
            if pk is None:
                continue
            node_id = f"menu_node:{pk}"
            name = _safe_name(
                "menu_node",
                pk,
                row.get("displayname"),
                row.get("name"),
                row.get("title"),
            )
            self.add_node(
                node_id,
                "menu_node",
                name,
                "dbo.base_guinodes",
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            gui_pk = _safe_pk(row.get("gui"))
            if gui_pk is not None and f"gui:{gui_pk}" in self.nodes:
                menu_gui_links.append((f"gui:{gui_pk}", node_id))
            parent_pk = _safe_pk(row.get("parent"))
            if parent_pk is not None and parent_pk != pk:
                parent_id = f"menu_node:{parent_pk}"
                menu_parent_links.append((parent_id, node_id))
            guiitem_pk = _safe_pk(row.get("guiitem"))
            if guiitem_pk is not None:
                form_id = f"form:{guiitem_pk}"
                if form_id not in self.nodes:
                    self.add_node(
                        form_id,
                        "form",
                        _safe_name("form", guiitem_pk),
                        "dbo.base_guiitems",
                    )
                if form_id in self.nodes:
                    menu_form_links.append((node_id, form_id))
            app_pk = _safe_pk(row.get("application") or row.get("app"))
            if app_pk is not None:
                app_id = f"application:{app_pk}"
                if app_id in self.nodes:
                    menu_app_links.append((node_id, app_id))

        for src, dst in menu_gui_links:
            self.add_edge(src, dst, "contains", "config_join", "hierarchy")
        for src, dst in menu_parent_links:
            self.add_edge(src, dst, "child_of", "explicit_fk", "hierarchy")
        for src, dst in menu_form_links:
            self.add_edge(src, dst, "opens", "config_join", "hierarchy")
        for src, dst in menu_app_links:
            self.add_edge(src, dst, "belongs_to_app", "config_join", "membership")
        for form_id in sorted(form_ids):
            assembly_id = form_assembly.get(form_id)
            if assembly_id and assembly_id in self.nodes:
                self.add_edge(
                    form_id,
                    assembly_id,
                    "controlled_by",
                    "config_join",
                    "dependency",
                )

        dashboard_ids: set[str] = set()
        for row in self.inputs.dashboards:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "dashboard", "id")
            if pk is None:
                continue
            node_id = f"dashboard:{pk}"
            name = _safe_name(
                "dashboard",
                pk,
                row.get("name"),
                row.get("description"),
                row.get("title"),
            )
            self.add_node(
                node_id,
                "dashboard",
                name,
                "dbo.base_dashboards",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                dashboard_ids.add(node_id)
        for row in self.inputs.dashcomponents:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "dashcomponent", "component")
            if pk is None:
                continue
            node_id = f"dashboard_component:{pk}"
            name = _safe_name(
                "dashboard_component",
                pk,
                row.get("name"),
                row.get("title"),
                row.get("component"),
            )
            self.add_node(
                node_id,
                "dashboard_component",
                name,
                "dbo.base_dashcomponents",
            )
            dashboard_pk = _safe_pk(
                row.get("dashboard") or row.get("page")
            )
            if dashboard_pk is not None:
                dashboard_id = f"dashboard:{dashboard_pk}"
                if dashboard_id in dashboard_ids:
                    self.add_edge(
                        dashboard_id,
                        node_id,
                        "contains",
                        "config_join",
                        "hierarchy",
                    )

        deps_by_criteria: dict[str, list[Mapping[str, Any]]] = {}
        for row in self.inputs.criteriadeps:
            if not isinstance(row, Mapping):
                continue
            criteria_pk = _row_pk(
                row,
                "parentcriteria",
                "criteria",
                "criteriaid",
                "criteria_id",
            )
            if criteria_pk is not None:
                deps_by_criteria.setdefault(criteria_pk, []).append(row)
        for row in self.inputs.criterias:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "criteria", "id")
            if pk is None:
                continue
            pieces: list[str] = []
            sqltext = row.get("sqltext")
            if isinstance(sqltext, str) and sqltext.strip():
                pieces.append(sqltext.strip())
            for dep in deps_by_criteria.get(pk, ()):
                for key in ("sqlfromaddition", "sqlwhereaddition"):
                    addition = dep.get(key)
                    if isinstance(addition, str) and addition.strip():
                        pieces.append(addition.strip())
            node_id = f"criteria:{pk}"
            name = _safe_name(
                "criteria",
                pk,
                row.get("name"),
                row.get("description"),
                row.get("title"),
            )
            self.add_node(
                node_id,
                "criteria",
                name,
                "dbo.base_criterias",
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes and pieces:
                analysis = self.emit_sql_refs(node_id, "\n".join(pieces))
                if analysis:
                    self._merge_attributes(node_id, analysis)

    def create_topology_and_services(self) -> None:
        department_ids: set[str] = set()
        section_ids: set[str] = set()
        prunit_ids: set[str] = set()
        prunit_configtables: list[tuple[str, str]] = []

        for row in self.inputs.departments:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "department", "id")
            if pk is None:
                continue
            node_id = f"department:{pk}"
            self.add_node(
                node_id,
                "department",
                _safe_name(
                    "department", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_departments",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                department_ids.add(node_id)

        for row in self.inputs.sections:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "section", "id")
            if pk is None:
                continue
            node_id = f"section:{pk}"
            self.add_node(
                node_id,
                "section",
                _safe_name(
                    "section", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_sections",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            section_ids.add(node_id)
            dep_pk = _safe_pk(row.get("department"))
            if dep_pk is not None:
                dep_id = f"department:{dep_pk}"
                if dep_id in department_ids:
                    self.add_edge(
                        dep_id, node_id, "contains", "config_join", "hierarchy"
                    )

        for row in self.inputs.prunits:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "prunit", "id")
            if pk is None:
                continue
            node_id = f"prunit:{pk}"
            self.add_node(
                node_id,
                "prunit",
                _safe_name(
                    "prunit", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_prunits",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            prunit_ids.add(node_id)
            configtable_pk = _safe_pk(row.get("configtable"))
            if configtable_pk is not None:
                prunit_configtables.append(
                    (node_id, f"configtable:{configtable_pk}")
                )
            section_pk = _safe_pk(row.get("section"))
            if section_pk is not None:
                section_id = f"section:{section_pk}"
                if section_id in section_ids:
                    self.add_edge(
                        section_id,
                        node_id,
                        "contains",
                        "config_join",
                        "hierarchy",
                    )

        for row in self.inputs.stations:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "station", "id")
            if pk is None:
                continue
            node_id = f"station:{pk}"
            self.add_node(
                node_id,
                "station",
                _safe_name(
                    "station", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_stations",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = f"prunit:{prunit_pk}"
                if prunit_id in prunit_ids:
                    self.add_edge(
                        prunit_id,
                        node_id,
                        "contains",
                        "config_join",
                        "hierarchy",
                    )

        for row in self.inputs.xactpaths:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "xactpath", "id")
            if pk is None:
                continue
            node_id = f"xactpath:{pk}"
            self.add_node(
                node_id,
                "xactpath",
                _safe_name(
                    "xactpath", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_xactpaths",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            src_pk = _safe_pk(
                row.get("srcprunit")
                or row.get("sourceprunit")
                or row.get("fromprunit")
                or row.get("prunit")
            )
            dst_pk = _safe_pk(
                row.get("dstprunit")
                or row.get("targetprunit")
                or row.get("toprunit")
            )
            if src_pk is not None:
                src_id = f"prunit:{src_pk}"
                if src_id in prunit_ids:
                    self.add_edge(
                        src_id,
                        node_id,
                        "flows_via",
                        "config_join",
                        "data_flow",
                        impact_forward=True,
                    )
            if dst_pk is not None:
                dst_id = f"prunit:{dst_pk}"
                if dst_id in prunit_ids:
                    self.add_edge(
                        node_id,
                        dst_id,
                        "flows_to",
                        "config_join",
                        "data_flow",
                        impact_forward=True,
                    )

        for row in self.inputs.appprunits:
            if not isinstance(row, Mapping):
                continue
            app_pk = _safe_pk(row.get("application") or row.get("app"))
            prunit_pk = _safe_pk(row.get("prunit"))
            if app_pk is None or prunit_pk is None:
                continue
            app_id = f"application:{app_pk}"
            prunit_id = f"prunit:{prunit_pk}"
            if app_id in self.nodes and prunit_id in self.nodes:
                self.add_edge(
                    app_id,
                    prunit_id,
                    "app_prunit",
                    "config_join",
                    "membership",
                )

        configtable_edges: set[tuple[str, str]] = set()
        for row in self.inputs.configtables:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "configtable", "id")
            split = _split_table_name(row.get("tablename") or row.get("table"))
            if pk is None:
                if split is None:
                    continue
                prunit_hint = _safe_pk(row.get("prunit")) or "0"
                pk = f"{prunit_hint}_{split[1]}"
            node_id = f"configtable:{pk}"
            name = _safe_name(
                "configtable",
                pk,
                row.get("name"),
                split[1] if split else None,
            )
            self.add_node(
                node_id,
                "configtable",
                name,
                "dbo.base_configtables",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = f"prunit:{prunit_pk}"
                if prunit_id in prunit_ids:
                    edge_key = (prunit_id, node_id)
                    if edge_key not in configtable_edges:
                        configtable_edges.add(edge_key)
                        self.add_edge(
                            prunit_id,
                            node_id,
                            "uses_configtable",
                            "config_join",
                            "reference",
                        )
            if split is not None:
                table_id = self._ensure_local_table(
                    f"{split[0]}.{split[1]}"
                )
                if table_id is not None:
                    self.add_edge(
                        node_id,
                        table_id,
                        "reads",
                        "config_join",
                        "reference",
                    )

        for prunit_id, configtable_id in prunit_configtables:
            if (
                prunit_id in self.nodes
                and configtable_id in self.nodes
                and (prunit_id, configtable_id) not in configtable_edges
            ):
                configtable_edges.add((prunit_id, configtable_id))
                self.add_edge(
                    prunit_id,
                    configtable_id,
                    "uses_configtable",
                    "config_join",
                    "reference",
                )

        family_ids: set[str] = set()
        type_ids: set[str] = set()
        sysprogram_ids: set[str] = set()
        device_ids: set[str] = set()

        for row in self.inputs.devicefamilies:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "devicefamily", "device_family", "id")
            if pk is None:
                continue
            node_id = f"device_family:{pk}"
            self.add_node(
                node_id,
                "device_family",
                _safe_name(
                    "device_family", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_devicefamilies",
            )
            if node_id in self.nodes:
                family_ids.add(node_id)

        for row in self.inputs.devicetypes:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "devicetype", "device_type", "id")
            if pk is None:
                continue
            node_id = f"device_type:{pk}"
            self.add_node(
                node_id,
                "device_type",
                _safe_name(
                    "device_type", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_devicetypes",
            )
            if node_id not in self.nodes:
                continue
            type_ids.add(node_id)
            family_pk = _safe_pk(
                row.get("devicefamily")
                or row.get("device_family")
                or row.get("family")
            )
            if family_pk is not None:
                family_id = f"device_family:{family_pk}"
                if family_id in family_ids:
                    self.add_edge(
                        node_id,
                        family_id,
                        "belongs_to_family",
                        "config_join",
                        "reference",
                    )

        for row in self.inputs.sysprograms:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "sysprogram", "id", "program")
            if pk is None:
                continue
            node_id = f"sysprogram:{pk}"
            self.add_node(
                node_id,
                "sysprogram",
                _safe_name(
                    "sysprogram", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_sysprograms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                sysprogram_ids.add(node_id)

        for row in self.inputs.spinterfaces:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "spinterface", "interface", "id")
            if pk is None:
                continue
            node_id = f"sp_interface:{pk}"
            interface_code = _safe_code(
                row.get("interfacename") or row.get("name")
            )
            interface_active = (
                row.get("active")
                if "active" in row
                else row.get("enabled")
            )
            self.add_node(
                node_id,
                "sp_interface",
                _safe_name(
                    "sp_interface",
                    pk,
                    row.get("displayname"),
                    row.get("name"),
                    row.get("interfacename"),
                    row.get("description"),
                ),
                "dbo.base_spinterfaces",
                code=interface_code,
                active=_truthy_bool(interface_active, default=True),
            )
            if node_id not in self.nodes:
                continue
            program_pk = _safe_pk(
                row.get("sysprogram") or row.get("program")
            )
            if program_pk is not None:
                program_id = f"sysprogram:{program_pk}"
                if program_id in sysprogram_ids:
                    self.add_edge(
                        program_id,
                        node_id,
                        "exposes_interface",
                        "config_join",
                        "reference",
                    )

        for row in self.inputs.schprograms:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "schprogram", "id", "program")
            if pk is None:
                continue
            node_id = f"schprogram:{pk}"
            if "hascron" in row:
                has_cron = _truthy_bool(row.get("hascron"), default=False)
            else:
                cron_value = None
                for key in (
                    "cronstring",
                    "cron",
                    "cronexpr",
                    "cronexpression",
                    "schedule",
                ):
                    if key in row:
                        cron_value = row.get(key)
                        break
                has_cron = bool(
                    isinstance(cron_value, str) and cron_value.strip()
                )
            self.add_node(
                node_id,
                "schprogram",
                _safe_name(
                    "schprogram", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_schprograms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes={"has_cron": has_cron},
            )

        for row in self.inputs.devices:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "device", "id", "deviceid")
            if pk is None:
                continue
            node_id = f"device:{pk}"
            code_value = _safe_code(row.get("code"))
            self.add_node(
                node_id,
                "device",
                _safe_name(
                    "device",
                    pk,
                    row.get("name"),
                    row.get("displayname"),
                    code_value,
                ),
                "dbo.base_devices",
                code=code_value,
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            device_ids.add(node_id)
            type_pk = _safe_pk(
                row.get("devicetype") or row.get("device_type")
            )
            if type_pk is not None:
                type_id = f"device_type:{type_pk}"
                if type_id in type_ids:
                    self.add_edge(
                        node_id,
                        type_id,
                        "has_type",
                        "config_join",
                        "reference",
                    )
            assembly_pk = _safe_pk(
                row.get("assembly")
                or row.get("driverassembly")
                or row.get("driver_assembly")
            )
            if assembly_pk is not None:
                assembly_id = f"assembly:{assembly_pk}"
                if assembly_id in self.nodes:
                    self.add_edge(
                        node_id,
                        assembly_id,
                        "driver_assembly",
                        "config_join",
                        "reference",
                    )
            router_pk = _safe_pk(row.get("router"))
            if router_pk is not None:
                program_id = f"sysprogram:{router_pk}"
                if program_id in sysprogram_ids:
                    self.add_edge(
                        node_id,
                        program_id,
                        "routes_via",
                        "config_join",
                        "dependency",
                        impact_reverse=True,
                    )

        for row in self.inputs.appdevices:
            if not isinstance(row, Mapping):
                continue
            app_pk = _safe_pk(row.get("application") or row.get("app"))
            device_pk = _safe_pk(row.get("device"))
            if app_pk is None or device_pk is None:
                continue
            app_id = f"application:{app_pk}"
            device_id = f"device:{device_pk}"
            if app_id in self.nodes and device_id in device_ids:
                self.add_edge(
                    app_id,
                    device_id,
                    "app_device",
                    "config_join",
                    "membership",
                )

        for row in self.inputs.alarms:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "alarm", "id")
            if pk is None:
                continue
            node_id = f"alarm:{pk}"
            self.add_node(
                node_id,
                "alarm",
                _safe_name(
                    "alarm", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_alarms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            device_pk = _safe_pk(row.get("device"))
            program_pk = _safe_pk(
                row.get("sysprogram") or row.get("program")
            )
            owner_type = _safe_int(row.get("ownertype"))
            owner_pk = _safe_pk(row.get("owner"))
            if owner_pk is not None:
                if owner_type == 1 and device_pk is None:
                    device_pk = owner_pk
                elif owner_type in (2, 8) and program_pk is None:
                    program_pk = owner_pk
            if device_pk is not None:
                device_id = f"device:{device_pk}"
                if device_id in device_ids:
                    self.add_edge(
                        node_id,
                        device_id,
                        "monitors",
                        "config_join",
                        "dependency",
                    )
            if program_pk is not None:
                program_id = f"sysprogram:{program_pk}"
                if program_id in sysprogram_ids:
                    self.add_edge(
                        node_id,
                        program_id,
                        "monitors",
                        "config_join",
                        "dependency",
                    )

    def _ensure_script(self, pk: str) -> str:
        node_id = f"script:{pk}"
        if node_id not in self.nodes:
            self.add_node(
                node_id,
                "script",
                _safe_name("script", pk),
                "dbo.base_scripts",
                attributes={
                    "script_kind": "other",
                    "body_empty": True,
                },
            )
        return node_id

    def create_scripts(self) -> None:
        for row in self.inputs.scripts:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "script", "scriptid", "id")
            if pk is None:
                continue
            node_id = self._ensure_script(pk)
            script_type = row.get("scripttype")
            kind = "other"
            if not isinstance(script_type, bool):
                number: int | None = None
                if isinstance(script_type, int):
                    number = script_type
                elif isinstance(script_type, str) and script_type.strip().isdigit():
                    number = int(script_type.strip())
                if number == 2:
                    kind = "ironpython_unitop"
                elif number == 4:
                    kind = "label_expression"
                elif number == 5:
                    kind = "xslt"
            body: str | None = None
            for key in ("scripttext", "scriptbody", "scriptcontent", "body"):
                if key in row:
                    value = row.get(key)
                    body = value if isinstance(value, str) else None
                    break
            body_empty = body is None or not body.strip()
            self._merge_attributes(
                node_id,
                {"script_kind": kind, "body_empty": body_empty},
            )
            name = _safe_name(
                "script",
                pk,
                row.get("name"),
                row.get("description"),
            )
            existing = self.nodes.get(node_id)
            if existing is not None:
                script_code = _safe_code(row.get("code")) or existing.code
                try:
                    updated = GraphNode(
                        existing.node_id,
                        existing.kind,
                        existing.subsystem,
                        name,
                        existing.source_table,
                        code=script_code,
                        tier=existing.tier,
                        active=_truthy_bool(
                            row.get("active"), default=True
                        ),
                        attributes=dict(existing.attributes or {}),
                        search_text=None,
                    )
                except KnowledgeGraphValidationError:
                    updated = existing
                self.nodes[node_id] = updated
            if kind != "ironpython_unitop" or body_empty or body is None:
                continue
            for table in sorted(self.known_local_tables):
                pattern = (
                    r"(?<![A-Za-z0-9_])"
                    + re.escape(table)
                    + r"(?![A-Za-z0-9_])"
                )
                if re.search(pattern, body, re.IGNORECASE) is None:
                    continue
                table_id = self._ensure_local_table(f"dbo.{table}")
                if table_id is not None:
                    self.add_edge(
                        node_id,
                        table_id,
                        "references_table",
                        "static_parse",
                        "dependency",
                        impact_reverse=True,
                    )

    def create_unitops(self) -> None:
        assembly_maps: dict[str, str] = {}
        for node_id, node in self.nodes.items():
            if node.kind != "assembly":
                continue
            assembly_maps.setdefault(node.name.lower(), node_id)
            if node.code:
                assembly_maps.setdefault(node.code.lower(), node_id)

        unitop_ids: set[str] = set()
        for row in self.inputs.unitops:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "unitop", "id")
            if pk is None:
                continue
            node_id = f"unitop:{pk}"
            opdef = row.get("opdef")
            has_opdef = isinstance(opdef, str) and bool(opdef.strip())
            attributes: dict[str, Any] = {
                "has_opdef": has_opdef,
                "has_print_op": False,
                "has_custom_query": False,
                "custom_query_table_count": 0,
            }
            script_refs: list[str] = []
            assembly_refs: set[str] = set()
            custom_tables: list[str] = []
            has_custom_query = False
            has_print_op = False
            root = None
            if has_opdef:
                try:
                    root = safe_parse_xml(opdef)
                except KnowledgeGraphValidationError:
                    root = None
            if root is not None:
                for element in root.iter():
                    tag = _local_tag(element.tag)
                    if "print" in tag:
                        has_print_op = True
                    if tag == "executescript":
                        script_ref = _xml_attr(element, "ScriptId", "script")
                        if script_ref is not None:
                            script_pk = _safe_pk(script_ref)
                            if script_pk is not None:
                                script_refs.append(script_pk)
                    elif tag == "executecustomquery":
                        query = _xml_attr(element, "Query") or (
                            element.text or ""
                        )
                        if isinstance(query, str) and query.strip():
                            has_custom_query = True
                            local, external, unresolved = (
                                extract_sql_table_refs(
                                    query, self.known_local_tables
                                )
                            )
                            for ref in sorted(local):
                                target = self._ensure_local_table(ref)
                                if target is not None:
                                    custom_tables.append(target)
                            for ref in sorted(external):
                                target = self._ensure_external_table(ref)
                                if target is not None:
                                    custom_tables.append(target)
                            for ref in sorted(unresolved):
                                target = self._ensure_unresolved(ref)
                                if target is not None:
                                    custom_tables.append(target)
                    elif tag == "customoperation":
                        candidates = [
                            _xml_attr(
                                element,
                                "PartialName",
                                "Assembly",
                                "Name",
                                "Type",
                            ),
                            element.text,
                        ]
                        for key, value in element.attrib.items():
                            if key.rsplit("}", 1)[-1].casefold() in {
                                "partialname",
                                "assembly",
                                "name",
                                "type",
                            }:
                                candidates.append(value)
                        for candidate in candidates:
                            if not isinstance(candidate, str):
                                continue
                            matched = assembly_maps.get(candidate.strip().lower())
                            if matched:
                                assembly_refs.add(matched)
            attributes["has_print_op"] = has_print_op
            attributes["has_custom_query"] = has_custom_query
            attributes["custom_query_table_count"] = len(
                set(custom_tables)
            )
            name = _safe_name(
                "unitop",
                pk,
                row.get("name"),
                row.get("description"),
            )
            self.add_node(
                node_id,
                "unitop",
                name,
                "dbo.proc_unitops",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes=attributes,
            )
            if node_id not in self.nodes:
                continue
            unitop_ids.add(node_id)
            for script_pk in script_refs:
                script_id = self._ensure_script(script_pk)
                self.add_edge(
                    node_id,
                    script_id,
                    "executes_script",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                    impact_forward=True,
                )
            for target in sorted(set(custom_tables)):
                self.add_edge(
                    node_id,
                    target,
                    "reads",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                )
            for assembly_id in sorted(assembly_refs):
                self.add_edge(
                    node_id,
                    assembly_id,
                    "uses_assembly",
                    "static_parse",
                    "dependency",
                    impact_reverse=True,
                )

        set_ids: set[str] = set()
        for row in self.inputs.unitopsets:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "unitopset", "id")
            if pk is None:
                continue
            node_id = f"unitopset:{pk}"
            self.add_node(
                node_id,
                "unitopset",
                _safe_name(
                    "unitopset", pk, row.get("name"), row.get("description")
                ),
                "dbo.proc_unitopsets",
            )
            if node_id in self.nodes:
                set_ids.add(node_id)

        orphan_sets_by_unitop: dict[str, set[int | str]] = {}
        for row in self.inputs.unitopsetl:
            if not isinstance(row, Mapping):
                continue
            set_pk = _safe_pk(row.get("unitopset") or row.get("set"))
            unitop_pk = _safe_pk(row.get("unitop"))
            if unitop_pk is None:
                continue
            unitop_id = f"unitop:{unitop_pk}"
            if set_pk is None:
                continue
            set_id = f"unitopset:{set_pk}"
            if set_id in set_ids and unitop_id in unitop_ids:
                self.add_edge(
                    set_id,
                    unitop_id,
                    "contains_unitop",
                    "config_join",
                    "hierarchy",
                )
            elif set_id not in set_ids and unitop_id in unitop_ids:
                orphan_sets_by_unitop.setdefault(unitop_id, set()).add(
                    _attr_token(set_pk)
                )
        for unitop_id, orphan_sets in sorted(orphan_sets_by_unitop.items()):
            self._merge_attributes(
                unitop_id,
                {"orphan_unitopsets": sorted(orphan_sets, key=str)},
            )

    def finalize(self, built_at: str) -> tuple[
        GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]
    ]:
        sorted_nodes = tuple(
            sorted(self.nodes.values(), key=lambda node: node.node_id)
        )
        unique_edges: dict[
            tuple[str, str, str, str, str, str], GraphEdge
        ] = {}
        for edge in sorted(
            self.edges,
            key=lambda edge: (
                edge.src_id,
                edge.dst_id,
                edge.rel_type,
                edge.evidence_ref,
            ),
        ):
            key = (
                edge.src_id,
                edge.dst_id,
                edge.rel_type,
                edge.confidence,
                edge.edge_class,
                edge.evidence_ref,
            )
            unique_edges.setdefault(key, edge)
        sorted_edges = tuple(
            sorted(
                unique_edges.values(),
                key=lambda edge: (
                    edge.src_id,
                    edge.dst_id,
                    edge.rel_type,
                    edge.evidence_ref,
                ),
            )
        )
        payload = {
            "pillars": list(VALID_PILLARS),
            "nodes": [
                [
                    node.node_id,
                    node.kind,
                    node.subsystem,
                    node.name,
                    node.source_table,
                    node.code,
                    node.tier,
                    node.active,
                    node.attributes_json,
                ]
                for node in sorted_nodes
            ],
            "edges": [
                [
                    edge.src_id,
                    edge.dst_id,
                    edge.rel_type,
                    edge.confidence,
                    edge.edge_class,
                    edge.evidence_ref,
                    edge.impact_reverse,
                    edge.impact_forward,
                    edge.path_allowed,
                ]
                for edge in sorted_edges
            ],
        }
        source_hash = compute_source_hash(payload)
        snapshot = build_snapshot_metadata(
            sorted_nodes,
            sorted_edges,
            built_at=built_at,
            source_hash=source_hash,
            pillars=VALID_PILLARS,
            demo=False,
        )
        return snapshot, sorted_nodes, sorted_edges


def build_core_graph(
    inputs: CoreGraphInputs, *, built_at: str
) -> tuple[GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
    """Build the deterministic core graph without any I/O."""
    if not isinstance(inputs, CoreGraphInputs):
        raise KnowledgeGraphValidationError(
            "inputs must be CoreGraphInputs"
        )
    assembler = _GraphAssembler(inputs)
    assembler.create_tables()
    assembler.create_columns()
    assembler.create_scripts()
    assembler.create_ui()
    assembler.create_topology_and_services()
    assembler.create_unitops()
    return assembler.finalize(built_at)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="innova_reader.kg_build")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--pillars", default="core")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args(argv)

    if args.demo:
        print(
            "The knowledge graph builder never writes demo data.",
            file=sys.stderr,
        )
        return 2
    if not graph_build_allowed():
        print(
            f"Set {GRAPH_BUILD_ENV}=1 to enable the offline knowledge graph builder.",
            file=sys.stderr,
        )
        return 2
    pillars = [
        part.strip()
        for part in str(args.pillars).split(",")
        if part.strip()
    ]
    if not pillars or any(pillar not in VALID_PILLARS for pillar in pillars):
        print("Unsupported pillars requested.", file=sys.stderr)
        return 2
    raw_out_dir = args.out_dir or os.environ.get(GRAPH_OUT_DIR_ENV)
    if not raw_out_dir or not str(raw_out_dir).strip():
        print(
            f"Provide --out-dir or set {GRAPH_OUT_DIR_ENV}.",
            file=sys.stderr,
        )
        return 2
    out_dir = Path(str(raw_out_dir).strip())
    if not out_dir.is_absolute() or not out_dir.is_dir():
        print(
            "Graph output directory must be an existing absolute directory.",
            file=sys.stderr,
        )
        return 2
    try:
        from . import kg_sql_loader

        inputs = kg_sql_loader.load_core_graph_inputs_from_env()
        built_at = (
            datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        snapshot, nodes, edges = build_core_graph(inputs, built_at=built_at)
        kg_sqlite.publish_generation(out_dir, snapshot, nodes, edges)
    except Exception as exc:
        print(
            f"Knowledge graph build failed: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1

    summary = {
        "status": "ok",
        "schema_version": snapshot.schema_version,
        "builder_version": snapshot.builder_version,
        "built_at": snapshot.built_at,
        "source_hash": snapshot.source_hash,
        "pillars": list(snapshot.pillars),
        "node_count": snapshot.node_count,
        "edge_count": snapshot.edge_count,
        "counts_by_kind": dict(snapshot.counts_by_kind or {}),
        "counts_by_subsystem": dict(snapshot.counts_by_subsystem or {}),
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
