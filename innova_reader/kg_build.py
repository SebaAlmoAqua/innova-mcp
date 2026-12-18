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
from dataclasses import dataclass, fields, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import (
    kg_forms,
    kg_gac,
    kg_model,
    kg_pe,
    kg_sqlite,
    pivot_diagnostics,
    report_engine,
)
from .kg_model import (
    CoreGraphInputs,
    ENRICHED_SCHEMA_VERSION,
    GraphEdge,
    GraphNode,
    GraphSnapshot,
    KnowledgeGraphError,
    KnowledgeGraphValidationError,
    REPORT_FIELDS_SCHEMA_VERSION,
    ReportField,
    SCHEMA_VERSION,
    build_snapshot_metadata,
    compute_source_hash,
    validate_safe_text,
)

GRAPH_BUILD_ENV = "INNOVA_GRAPH_BUILD"
GRAPH_OUT_DIR_ENV = "INNOVA_GRAPH_OUT_DIR"
VALID_PILLARS = ("core", "layouts", "integrations", "operations")
ALL_PILLARS = VALID_PILLARS
_TRUTHY = {"1", "true", "yes", "on"}
_LAYOUT_SCRIPT_RE = re.compile(r"process\.script\.(\d+)\b", re.IGNORECASE)
_LAYOUT_MACRO_RE = re.compile(r"process\.macro\.(\d+)\b", re.IGNORECASE)
_LAYOUT_GS1_RE = re.compile(r"process\.gs1macro\.(\d+)\b", re.IGNORECASE)
_SAFE_REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_SAFE_CODE_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_ASSEMBLY_VERSION_RE = re.compile(
    r"([0-9]{1,5})\.([0-9]{1,5})\.([0-9]{1,5})\.([0-9]{1,5})"
)
_WINFORMS_EDGE_SPECS = {
    "primary": ("primary_table", "dependency", True, True, True),
    "detail": ("detail_table", "dependency", True, True, True),
    "info_join": ("info_join", "reference", False, False, False),
    "one_to_one": ("one_to_one_join", "reference", False, False, False),
    "lookup": ("lookup_table", "reference", False, False, False),
}
_MAX_BINDING_REASONS = 16
_PRIVACY_DENY_TABLE_NAMES = frozenset(
    table.rsplit(".", 1)[-1].lower() for table in kg_forms.PRIVACY_DENY_TABLES
)


def parse_pillars(raw: str | Sequence[str]) -> tuple[str, ...]:
    """Normalize requested pillars in canonical order, rejecting unknown ones."""
    if isinstance(raw, str):
        parts = [part.strip().lower() for part in raw.split(",")]
        parts = [part for part in parts if part]
    elif isinstance(raw, (bytes, bytearray)) or not isinstance(raw, Sequence):
        raise KnowledgeGraphValidationError(
            "Unsupported pillars requested."
        )
    else:
        parts = []
        for item in raw:
            if not isinstance(item, str):
                raise KnowledgeGraphValidationError(
                    "Unsupported pillars requested."
                )
            for piece in item.split(","):
                piece = piece.strip().lower()
                if piece:
                    parts.append(piece)
    if not parts:
        raise KnowledgeGraphValidationError("Unsupported pillars requested.")
    if any(part == "all" for part in parts):
        if len(parts) != 1:
            raise KnowledgeGraphValidationError(
                "Unsupported pillars requested."
            )
        return ALL_PILLARS
    if any(part not in VALID_PILLARS for part in parts):
        raise KnowledgeGraphValidationError("Unsupported pillars requested.")
    selected = set(parts)
    return tuple(pillar for pillar in VALID_PILLARS if pillar in selected)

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
    "layout": "layout",
    "label_macro": "layout",
    "gs1_macro": "layout",
    "media_type": "layout",
    "external_system": "integration",
    "import_process": "integration",
    "import_handler": "integration",
    "import_detail": "integration",
    "sync_profile": "integration",
    "sync_datapoint": "integration",
    "service_endpoint": "integration",
    "grader_system": "grader",
    "grader": "grader",
    "grader_program": "grader",
    "grader_gate": "grader",
    "grader_grade": "grader",
    "grader_algorithm": "grader",
    "product_list": "packing",
    "yieldpoint_config": "plant",
    "inventory": "plant",
    "inventory_location": "plant",
    "dayprofile": "plant",
    "material_type": "master",
    "bom": "master",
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
    for parts in report_engine.extract_sql_table_chains(masked):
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


def _normalize_table_id(value: Any) -> str | None:
    split = _split_table_name(value)
    if split is None:
        return None
    return f"{split[0]}.{split[1]}"


def _safe_version_text(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    match = _ASSEMBLY_VERSION_RE.fullmatch(text)
    if match is None:
        return None
    if not all(0 <= int(part) <= 65535 for part in match.groups()):
        return None
    return text


def _safe_binding_code(value: Any, *, max_length: int = 64) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    normalized = text.strip().lower().replace("-", "_")
    if len(normalized) > max_length or not _SAFE_CODE_RE.fullmatch(normalized):
        return None
    return normalized


def _safe_binding_reasons(values: Any) -> list[str]:
    if isinstance(values, (str, bytes)) or values is None:
        return []
    reasons: set[str] = set()
    try:
        iterator = iter(values)
    except TypeError:
        return []
    for value in iterator:
        code = _safe_binding_code(value)
        if code is not None and code in kg_forms.ALLOWED_REASON_CODES:
            reasons.add(code)
    return sorted(reasons)[:_MAX_BINDING_REASONS]


def _normalize_winforms_assemblies(
    assemblies: Sequence[Any],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []

    def field_value(item: Any, key: str) -> Any:
        if isinstance(item, Mapping):
            return item.get(key)
        return getattr(item, key, None)

    for item in assemblies or ():
        name = _safe_attr_text(field_value(item, "name"), max_length=120) or ""
        version = _safe_version_text(field_value(item, "version")) or ""
        architecture = (
            _safe_attr_text(field_value(item, "architecture"), max_length=32)
            or "unknown"
        )
        public_key_token = _safe_attr_text(
            field_value(item, "public_key_token"), max_length=64
        )
        sha256 = field_value(item, "sha256")
        if not isinstance(sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", sha256
        ):
            sha256 = ""
        entries.append(
            {
                "name": name,
                "version": version,
                "architecture": architecture,
                "public_key_token": public_key_token,
                "sha256": sha256,
            }
        )
    entries.sort(
        key=lambda entry: (
            entry["name"],
            entry["version"],
            entry["architecture"],
            entry["public_key_token"] or "",
            entry["sha256"],
        )
    )
    return entries


def extract_layout_refs(xml_text: str | None) -> dict[str, Any]:
    """Extract bounded layout references without retaining XML or label text."""
    empty: dict[str, Any] = {
        "layoutdata_missing": False,
        "script_ids": (),
        "macro_ids": (),
        "gs1_macro_ids": (),
        "stored_proc_count": 0,
    }
    if xml_text is None or not isinstance(xml_text, str) or not xml_text.strip():
        result = dict(empty)
        result["layoutdata_missing"] = True
        return result
    try:
        root = safe_parse_xml(xml_text)
    except KnowledgeGraphValidationError:
        return empty
    if root is None:
        return empty

    scripts: set[str] = set()
    macros: set[str] = set()
    gs1_macros: set[str] = set()
    stored_proc_count = 0
    for element in root.iter():
        if _local_tag(element.tag) == "storedprocedurename":
            stored_proc_count += 1
        for key, value in element.attrib.items():
            if _local_tag(key) == "storedprocedurename":
                stored_proc_count += 1
            if isinstance(value, str):
                scripts.update(_LAYOUT_SCRIPT_RE.findall(value))
                macros.update(_LAYOUT_MACRO_RE.findall(value))
                gs1_macros.update(_LAYOUT_GS1_RE.findall(value))
        if isinstance(element.text, str) and element.text:
            scripts.update(_LAYOUT_SCRIPT_RE.findall(element.text))
            macros.update(_LAYOUT_MACRO_RE.findall(element.text))
            gs1_macros.update(_LAYOUT_GS1_RE.findall(element.text))
    return {
        "layoutdata_missing": False,
        "script_ids": tuple(sorted(scripts)),
        "macro_ids": tuple(sorted(macros)),
        "gs1_macro_ids": tuple(sorted(gs1_macros)),
        "stored_proc_count": stored_proc_count,
    }


def _safe_xml_ref(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip()
    if not raw or not _SAFE_REF_RE.fullmatch(raw):
        return None
    return raw


def extract_integration_refs(xml_text: str | None) -> dict[str, Any]:
    """Extract strictly allowlisted integration references from XML."""
    empty: dict[str, Any] = {
        "script_ids": (),
        "unitop_ids": (),
        "prunit_ids": (),
        "table_names": (),
    }
    if xml_text is None or not isinstance(xml_text, str) or not xml_text.strip():
        return empty
    try:
        root = safe_parse_xml(xml_text)
    except KnowledgeGraphValidationError:
        return empty
    if root is None:
        return empty

    scripts: set[str] = set()
    unitops: set[str] = set()
    prunits: set[str] = set()
    tables: set[str] = set()
    for element in root.iter():
        tag = _local_tag(element.tag)
        candidates: list[tuple[str, Any]] = []
        if tag:
            candidates.append((tag, element.text))
        for key, value in element.attrib.items():
            candidates.append((_local_tag(key), value))
        for name, value in candidates:
            if name == "scriptid":
                ref = _safe_xml_ref(value)
                if ref is not None:
                    scripts.add(ref)
            elif name == "unitoperationtorun":
                ref = _safe_xml_ref(value)
                if ref is not None:
                    unitops.add(ref)
            elif name in ("defaultprocessunit", "defaultdestinationprocessunit"):
                ref = _safe_xml_ref(value)
                if ref is not None:
                    prunits.add(ref)
            elif name == "tablename":
                split = _split_table_name(value)
                if split is not None:
                    tables.add(f"{split[0]}.{split[1]}")
    return {
        "script_ids": tuple(sorted(scripts)),
        "unitop_ids": tuple(sorted(unitops)),
        "prunit_ids": tuple(sorted(prunits)),
        "table_names": tuple(sorted(tables)),
    }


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
        self.winforms_enabled = bool(
            inputs.winforms_resolutions or inputs.winforms_assemblies
        )
        self._applied_winforms_forms: set[str] = set()
        self._report_fields: dict[tuple[str, str, str], ReportField] = {}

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
        evidence_ref: str | None = None,
    ) -> None:
        if src_id not in self.nodes or dst_id not in self.nodes:
            return
        if evidence_ref is not None:
            evidence = evidence_ref
        else:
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
        digest = report_engine.sql_sha256(sql_text)
        return {
            "has_sql": True,
            "sql_sha256": digest,
            "sql_table_count": len(local) + len(external) + len(unresolved),
        }

    def _references_privacy_deny_table(self, sql_text: str) -> bool:
        if not isinstance(sql_text, str) or not sql_text.strip():
            return False
        local, external, unresolved = extract_sql_table_refs(
            sql_text, self.known_local_tables
        )
        for ref in local | external | unresolved:
            if report_engine.is_privacy_deny_table(ref):
                return True
        return False

    def _add_report_field(
        self,
        form_node_id: str,
        raw_name: Any,
        source: str,
        raw_caption: Any = None,
    ) -> None:
        if not isinstance(raw_name, str):
            return
        cleaned_name = raw_name.replace("\u00a0", " ").strip()
        if not cleaned_name:
            return
        try:
            field_name = validate_safe_text(
                "field_name", cleaned_name, max_length=200
            )
        except KnowledgeGraphValidationError:
            return

        caption: str | None = None
        if isinstance(raw_caption, str):
            cleaned_caption = raw_caption.replace("\u00a0", " ").strip()
            if cleaned_caption:
                try:
                    caption = validate_safe_text(
                        "caption", cleaned_caption, max_length=200
                    )
                except KnowledgeGraphValidationError:
                    caption = None

        merged_tokens: list[str] = []
        seen_tokens: set[str] = set()
        for piece in (field_name, caption):
            if not piece:
                continue
            for token in report_engine.tokenize_search_field(piece).split():
                if token not in seen_tokens:
                    seen_tokens.add(token)
                    merged_tokens.append(token)
        search_tokens = " ".join(merged_tokens)[:512]
        try:
            rf = ReportField(
                form_node_id,
                field_name,
                source,
                search_tokens,
                caption=caption,
            )
        except KnowledgeGraphValidationError:
            return

        key = (form_node_id, source, field_name.casefold())
        existing = self._report_fields.get(key)
        if existing is None or (existing.caption is None and rf.caption is not None):
            self._report_fields[key] = rf

    def _index_form_report_fields(
        self, form_node_id: str, xml_meta: Mapping[str, Any]
    ) -> None:
        sql_statements = xml_meta.get("sql_statements") or ()
        if sql_statements and self._references_privacy_deny_table(
            "\n".join(sql_statements)
        ):
            return
        for sql in sql_statements:
            extraction = report_engine.extract_select_columns(sql)
            for col_name in extraction.column_names:
                self._add_report_field(form_node_id, col_name, "sql_select")
        for col_name in xml_meta.get("pivot_columns") or ():
            self._add_report_field(form_node_id, col_name, "pivot_grid")
        for field_name, caption in xml_meta.get("layout_fields") or ():
            self._add_report_field(
                form_node_id, field_name, "layout_field", caption
            )
        for filt in xml_meta.get("filters") or ():
            if not isinstance(filt, Mapping):
                continue
            param = filt.get("param_name")
            table = filt.get("table_name")
            col = filt.get("column_name")
            if not (
                isinstance(param, str)
                and isinstance(table, str)
                and isinstance(col, str)
            ):
                continue
            if report_engine.is_privacy_deny_table(table):
                continue
            self._add_report_field(
                form_node_id,
                f"{param}:{table}.{col}",
                "report_filter",
            )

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
            xmldata = row.get("xmldata")
            xml_meta = (
                pivot_diagnostics.extract_report_xml_fields(xmldata)
                if isinstance(xmldata, str) and xmldata.strip()
                else {
                    "sql_statements": [],
                    "pivot_columns": [],
                    "layout_fields": [],
                    "filters": [],
                }
            )
            sql_pieces = list(xml_meta["sql_statements"])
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
            self._index_form_report_fields(node_id, xml_meta)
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

    def apply_winforms_bindings(self) -> None:
        deny_tables = {
            normalized
            for normalized in (
                _normalize_table_id(table)
                for table in kg_forms.PRIVACY_DENY_TABLES
            )
            if normalized is not None
        }
        for form_resolution in self.inputs.winforms_resolutions:
            form_id = getattr(form_resolution, "form_id", None)
            if not isinstance(form_id, str) or form_id not in self.nodes:
                continue
            if form_id in self._applied_winforms_forms:
                continue
            node = self.nodes[form_id]
            if node.kind != "form":
                continue
            if bool((node.attributes or {}).get("has_sql")):
                continue
            bindings = tuple(getattr(form_resolution, "bindings", ()) or ())
            primary_table_declared = _normalize_table_id(
                getattr(form_resolution, "primary_table", None)
            )
            primary_denied = (
                primary_table_declared is not None
                and primary_table_declared in deny_tables
            )
            for item in bindings:
                if getattr(item, "role", None) != "primary":
                    continue
                raw_primary = _normalize_table_id(
                    getattr(item, "table_id", None)
                )
                if raw_primary is None or raw_primary in deny_tables:
                    primary_denied = True
            effective_bindings: list[tuple[Any, str]] = []
            if not primary_denied:
                non_denied_bindings: list[tuple[Any, str, str | None]] = []
                for item in bindings:
                    table_id = _normalize_table_id(
                        getattr(item, "table_id", None)
                    )
                    if table_id is None or table_id in deny_tables:
                        continue
                    parent_table_id = _normalize_table_id(
                        getattr(item, "parent_table_id", None)
                    )
                    if (
                        parent_table_id is not None
                        and parent_table_id in deny_tables
                    ):
                        continue
                    non_denied_bindings.append(
                        (item, table_id, parent_table_id)
                    )
                reachable_tables: set[str] = {
                    table_id
                    for item, table_id, _parent_id in non_denied_bindings
                    if getattr(item, "role", None) == "primary"
                }
                if (
                    not reachable_tables
                    and primary_table_declared is not None
                    and primary_table_declared not in deny_tables
                ):
                    reachable_tables.add(primary_table_declared)
                changed = True
                while changed:
                    changed = False
                    for item, table_id, parent_table_id in non_denied_bindings:
                        if (
                            table_id in reachable_tables
                            or getattr(item, "role", None) != "detail"
                        ):
                            continue
                        if parent_table_id in reachable_tables:
                            reachable_tables.add(table_id)
                            changed = True
                for item, table_id, parent_table_id in non_denied_bindings:
                    role = getattr(item, "role", None)
                    if role == "primary":
                        effective_bindings.append((item, table_id))
                    elif role == "detail":
                        if table_id in reachable_tables:
                            effective_bindings.append((item, table_id))
                    elif (
                        parent_table_id is None
                        or parent_table_id in reachable_tables
                    ):
                        effective_bindings.append((item, table_id))
            attributes: dict[str, Any] = {}
            status = _safe_binding_code(
                getattr(form_resolution, "status", None)
            )
            if status is not None:
                attributes["binding_status"] = status
            origin = None
            for item, _table_id in effective_bindings:
                if getattr(item, "role", None) == "primary":
                    origin = _safe_binding_code(getattr(item, "origin", None))
                    break
            if origin is None and effective_bindings:
                origin = _safe_binding_code(
                    getattr(effective_bindings[0][0], "origin", None)
                )
            if origin is not None:
                attributes["binding_origin"] = origin
            published_primary = None
            for item, table_id in effective_bindings:
                if getattr(item, "role", None) == "primary":
                    published_primary = table_id
                    break
            if published_primary is not None:
                safe_primary = _safe_attr_text(published_primary, max_length=120)
                if safe_primary is not None:
                    attributes["primary_table"] = safe_primary
            detail_count = sum(
                1
                for item, _table_id in effective_bindings
                if getattr(item, "role", None) == "detail"
            )
            lookup_count = sum(
                1
                for item, _table_id in effective_bindings
                if getattr(item, "role", None) == "lookup"
            )
            attributes["detail_count"] = detail_count
            attributes["lookup_count"] = lookup_count
            identity = getattr(form_resolution, "assembly_identity", None)
            if isinstance(identity, kg_forms.AssemblyIdentity):
                assembly_version = _safe_version_text(
                    getattr(identity, "version", None)
                )
                if assembly_version is not None:
                    attributes["assembly_version"] = assembly_version
            attributes["binding_reasons"] = _safe_binding_reasons(
                getattr(form_resolution, "reason_codes", ())
            )
            self._merge_attributes(form_id, attributes)
            for item, table_id in effective_bindings:
                role = getattr(item, "role", None)
                spec = _WINFORMS_EDGE_SPECS.get(role)
                if spec is None:
                    continue
                target_id = f"table:{table_id}"
                target_node = self.nodes.get(target_id)
                if target_node is None or target_node.kind != "table":
                    continue
                rel_type, edge_class, impact_reverse, impact_forward, path_allowed = spec
                evidence_ref = getattr(item, "evidence_ref", None)
                self.add_edge(
                    form_id,
                    target_id,
                    rel_type,
                    "static_parse",
                    edge_class,
                    impact_reverse=impact_reverse,
                    impact_forward=impact_forward,
                    path_allowed=path_allowed,
                    evidence_ref=(
                        evidence_ref
                        if isinstance(evidence_ref, str)
                        else None
                    ),
                )
            self._applied_winforms_forms.add(form_id)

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
            program_attributes: dict[str, Any] = {}
            program_type = _safe_int(row.get("programtype"))
            if program_type is not None:
                program_attributes["programtype"] = program_type
            self.add_node(
                node_id,
                "sysprogram",
                _safe_name(
                    "sysprogram", pk, row.get("name"), row.get("description")
                ),
                "dbo.base_sysprograms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes=program_attributes or None,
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

    _REF_SOURCES = {
        "unitop": "dbo.proc_unitops",
        "prunit": "dbo.proc_prunits",
        "sysprogram": "dbo.base_sysprograms",
        "device": "dbo.base_devices",
        "assembly": "dbo.base_assemblies",
        "application": "dbo.base_applications",
        "xactpath": "dbo.proc_xactpaths",
        "label_macro": "dbo.proc_labelmacros",
        "gs1_macro": "dbo.proc_gs1macros",
        "media_type": "dbo.proc_mediatypes",
        "external_system": "dbo.itgr_extsystems",
        "import_process": "dbo.itgr_importprocesses",
        "import_handler": "dbo.itgr_importhandlers",
        "import_detail": "dbo.itgr_importprocessd",
        "sync_profile": "dbo.itgr_syncprofiles",
        "sync_datapoint": "dbo.itgr_syncdatapoints",
        "service_endpoint": "dbo.base_servicerepository",
        "grader": "dbo.grd_graders",
        "grader_system": "dbo.grd_systems",
        "grader_program": "dbo.grd_programs",
        "grader_gate": "dbo.grd_gates",
        "grader_grade": "dbo.grd_grades",
        "grader_algorithm": "dbo.grd_algorithms",
        "product_list": "dbo.pack_productlists",
        "bom": "dbo.proc_boms",
        "inventory": "dbo.proc_inventories",
        "inventory_location": "dbo.proc_invlocations",
        "dayprofile": "dbo.proc_dayprofiles",
        "material_type": "dbo.proc_materialtypes",
    }

    def _ensure_ref(self, kind: str, pk: str) -> str:
        if kind == "script":
            return self._ensure_script(pk)
        node_id = f"{kind}:{pk}"
        if node_id not in self.nodes:
            self.add_node(
                node_id,
                kind,
                _safe_name(kind, pk),
                self._REF_SOURCES.get(kind, "config"),
            )
        return node_id

    def _counts_by_pk(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        pk_key: str,
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            pk = _safe_pk(row.get(pk_key))
            if pk is None:
                continue
            explicit = _safe_int(row.get("line_count"))
            if explicit is not None and "id" not in row:
                counts[pk] = counts.get(pk, 0) + explicit
            else:
                counts[pk] = counts.get(pk, 0) + 1
        return counts

    def create_layouts(self) -> None:
        mediatype_ids: set[str] = set()
        for row in self.inputs.mediatypes:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "mediatype", "id")
            if pk is None:
                continue
            node_id = f"media_type:{pk}"
            self.add_node(
                node_id,
                "media_type",
                _safe_name("media_type", pk, row.get("name")),
                "dbo.proc_mediatypes",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id in self.nodes:
                mediatype_ids.add(node_id)

        label_counts = self._counts_by_pk(
            self.inputs.labelmacrol, pk_key="labelmacro"
        )
        for row in self.inputs.labelmacros:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "labelmacro", "id")
            if pk is None:
                continue
            self.add_node(
                f"label_macro:{pk}",
                "label_macro",
                _safe_name("label_macro", pk, row.get("name")),
                "dbo.proc_labelmacros",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes={"line_count": label_counts.get(pk, 0)},
            )

        gs1_counts = self._counts_by_pk(
            self.inputs.gs1macrol, pk_key="gs1macro"
        )
        for row in self.inputs.gs1macros:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "gs1macro", "id")
            if pk is None:
                continue
            self.add_node(
                f"gs1_macro:{pk}",
                "gs1_macro",
                _safe_name("gs1_macro", pk, row.get("name")),
                "dbo.proc_gs1macros",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes={"line_count": gs1_counts.get(pk, 0)},
            )

        layout_edges: list[tuple[str, str, str, str, str, bool]] = []
        for row in self.inputs.layouts:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "layout", "id")
            if pk is None:
                continue
            node_id = f"layout:{pk}"
            if (
                "script_ids" in row
                or "layoutdata_missing" in row
                or "macro_ids" in row
                or "gs1_macro_ids" in row
            ):
                refs = {
                    "layoutdata_missing": _truthy_bool(
                        row.get("layoutdata_missing"), default=False
                    ),
                    "script_ids": tuple(row.get("script_ids") or ()),
                    "macro_ids": tuple(row.get("macro_ids") or ()),
                    "gs1_macro_ids": tuple(row.get("gs1_macro_ids") or ()),
                    "stored_proc_count": _safe_int(
                        row.get("stored_proc_count")
                    )
                    or 0,
                }
            elif "layoutdata" in row:
                refs = extract_layout_refs(row.get("layoutdata"))
            else:
                refs = extract_layout_refs(None)

            attributes = {
                "layouttype": _safe_int(row.get("layouttype")),
                "unittype": _safe_int(row.get("unittype")),
                "layoutdata_missing": bool(refs["layoutdata_missing"]),
                "stored_proc_count": max(0, refs["stored_proc_count"]),
            }
            self.add_node(
                node_id,
                "layout",
                _safe_name("layout", pk, row.get("name")),
                "dbo.proc_layouts",
                code=_safe_code(row.get("code")),
                tier="layout",
                active=_truthy_bool(row.get("active"), default=True),
                attributes=attributes,
            )
            if node_id not in self.nodes:
                continue
            media_pk = _safe_pk(row.get("mediatype"))
            if (
                media_pk is not None
                and _safe_int(row.get("mediatype")) not in (None, 0)
            ):
                media_id = self._ensure_ref("media_type", media_pk)
                layout_edges.append(
                    (
                        node_id,
                        media_id,
                        "uses_mediatype",
                        "config_join",
                        "reference",
                        False,
                    )
                )
            next_pk = _safe_pk(row.get("nextlayout"))
            if next_pk is not None:
                layout_edges.append(
                    (
                        node_id,
                        f"layout:{next_pk}",
                        "next_layout",
                        "config_join",
                        "hierarchy",
                        True,
                    )
                )
            for script_pk in refs["script_ids"]:
                script_pk = _safe_pk(script_pk)
                if script_pk is None:
                    continue
                script_id = self._ensure_script(script_pk)
                layout_edges.append(
                    (
                        node_id,
                        script_id,
                        "uses_script",
                        "static_parse",
                        "dependency",
                        False,
                    )
                )
            for macro_pk in refs["macro_ids"]:
                macro_pk = _safe_pk(macro_pk)
                if macro_pk is None:
                    continue
                macro_id = self._ensure_ref("label_macro", macro_pk)
                layout_edges.append(
                    (
                        node_id,
                        macro_id,
                        "uses_label_macro",
                        "static_parse",
                        "dependency",
                        False,
                    )
                )
            for gs1_pk in refs["gs1_macro_ids"]:
                gs1_pk = _safe_pk(gs1_pk)
                if gs1_pk is None:
                    continue
                gs1_id = self._ensure_ref("gs1_macro", gs1_pk)
                layout_edges.append(
                    (
                        node_id,
                        gs1_id,
                        "uses_gs1_macro",
                        "static_parse",
                        "dependency",
                        False,
                    )
                )

        for row in self.inputs.printerstatus:
            if not isinstance(row, Mapping):
                continue
            media_pk = _safe_pk(row.get("mediatype"))
            media_number = _safe_int(row.get("mediatype"))
            if media_pk is None or media_number is None or media_number <= 0:
                continue
            device_pk = _safe_pk(row.get("device"))
            if device_pk is None:
                continue
            device_id = self._ensure_ref("device", device_pk)
            media_id = self._ensure_ref("media_type", media_pk)
            layout_edges.append(
                (
                    device_id,
                    media_id,
                    "uses_mediatype",
                    "config_join",
                    "reference",
                    False,
                )
            )

        for (
            src_id,
            dst_id,
            rel_type,
            confidence,
            edge_class,
            impact_forward,
        ) in layout_edges:
            if rel_type == "next_layout" and dst_id not in self.nodes:
                continue
            self.add_edge(
                src_id,
                dst_id,
                rel_type,
                confidence,
                edge_class,
                impact_reverse=rel_type
                in {"uses_script", "uses_label_macro", "uses_gs1_macro"},
                impact_forward=impact_forward,
            )

    def create_integrations(self) -> None:
        integration_edges: list[
            tuple[str, str, str, str, str, bool, bool]
        ] = []

        for row in self.inputs.extsystems:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "extsystem")
            if pk is None:
                continue
            self.add_node(
                f"external_system:{pk}",
                "external_system",
                _safe_name("external_system", pk, row.get("name")),
                "dbo.itgr_extsystems",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )

        for row in self.inputs.importprocesses:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "importprocess", "id")
            if pk is None:
                continue
            self.add_node(
                f"import_process:{pk}",
                "import_process",
                _safe_name("import_process", pk, row.get("name")),
                "dbo.itgr_importprocesses",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )

        for row in self.inputs.importhandlers:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "importhandler", "id")
            if pk is None:
                continue
            node_id = f"import_handler:{pk}"
            self.add_node(
                node_id,
                "import_handler",
                _safe_name("import_handler", pk, row.get("name")),
                "dbo.itgr_importhandlers",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            process_pk = _safe_pk(
                row.get("importprocess") or row.get("import_process")
            )
            if process_pk is not None:
                process_id = self._ensure_ref("import_process", process_pk)
                integration_edges.append(
                    (
                        process_id,
                        node_id,
                        "has_handler",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )
            assembly_pk = _safe_pk(
                row.get("assemblyid") or row.get("assembly")
            )
            if assembly_pk is not None:
                assembly_id = self._ensure_ref("assembly", assembly_pk)
                integration_edges.append(
                    (
                        node_id,
                        assembly_id,
                        "uses_assembly",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )
            refs = extract_integration_refs(row.get("xmldata"))
            for script_pk in refs["script_ids"]:
                script_pk = _safe_pk(script_pk)
                if script_pk is None:
                    continue
                script_id = self._ensure_script(script_pk)
                integration_edges.append(
                    (
                        node_id,
                        script_id,
                        "runs_script",
                        "static_parse",
                        "dependency",
                        True,
                        True,
                    )
                )
            for unitop_pk in refs["unitop_ids"]:
                unitop_pk = _safe_pk(unitop_pk)
                if unitop_pk is None:
                    continue
                unitop_id = self._ensure_ref("unitop", unitop_pk)
                integration_edges.append(
                    (
                        node_id,
                        unitop_id,
                        "runs_unitop",
                        "static_parse",
                        "dependency",
                        True,
                        True,
                    )
                )
            for prunit_pk in refs["prunit_ids"]:
                prunit_pk = _safe_pk(prunit_pk)
                if prunit_pk is None:
                    continue
                prunit_id = self._ensure_ref("prunit", prunit_pk)
                integration_edges.append(
                    (
                        node_id,
                        prunit_id,
                        "targets_prunit",
                        "static_parse",
                        "reference",
                        False,
                        False,
                    )
                )
            for table_name in refs["table_names"]:
                table_id = self._ensure_local_table(table_name)
                if table_id is None:
                    continue
                integration_edges.append(
                    (
                        node_id,
                        table_id,
                        "maps_table",
                        "static_parse",
                        "data_flow",
                        True,
                        True,
                    )
                )

        for row in self.inputs.importprocessd:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "importprocessdetail", "id")
            if pk is None:
                continue
            node_id = f"import_detail:{pk}"
            record_class = row.get("recordclassname")
            self.add_node(
                node_id,
                "import_detail",
                _safe_name(
                    "import_detail",
                    pk,
                    row.get("description"),
                    record_class,
                ),
                "dbo.itgr_importprocessd",
                code=_safe_code(record_class),
                active=True,
            )
            if node_id not in self.nodes:
                continue
            process_pk = _safe_pk(
                row.get("importprocess") or row.get("import_process")
            )
            if process_pk is not None:
                process_id = self._ensure_ref("import_process", process_pk)
                integration_edges.append(
                    (
                        process_id,
                        node_id,
                        "has_detail",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )
            assembly_pk = _safe_pk(
                row.get("assemblyid") or row.get("assembly")
            )
            if assembly_pk is not None:
                assembly_id = self._ensure_ref("assembly", assembly_pk)
                integration_edges.append(
                    (
                        node_id,
                        assembly_id,
                        "uses_assembly",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )
            refs = extract_integration_refs(row.get("xmldata"))
            for table_name in refs["table_names"]:
                table_id = self._ensure_local_table(table_name)
                if table_id is None:
                    continue
                integration_edges.append(
                    (
                        node_id,
                        table_id,
                        "maps_table",
                        "static_parse",
                        "data_flow",
                        True,
                        True,
                    )
                )

        for row in self.inputs.syncprofiles:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "syncprofile")
            if pk is None:
                continue
            self.add_node(
                f"sync_profile:{pk}",
                "sync_profile",
                _safe_name("sync_profile", pk, row.get("name")),
                "dbo.itgr_syncprofiles",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )

        for row in self.inputs.syncdatapoints:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "syncdatapoint")
            if pk is None:
                continue
            node_id = f"sync_datapoint:{pk}"
            self.add_node(
                node_id,
                "sync_datapoint",
                _safe_name("sync_datapoint", pk, row.get("name")),
                "dbo.itgr_syncdatapoints",
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            profile_pk = _safe_pk(row.get("profile") or row.get("syncprofile"))
            if profile_pk is not None:
                profile_id = self._ensure_ref("sync_profile", profile_pk)
                integration_edges.append(
                    (
                        profile_id,
                        node_id,
                        "has_datapoint",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )
            refs = extract_integration_refs(row.get("xmldata"))
            for table_name in refs["table_names"]:
                table_id = self._ensure_local_table(table_name)
                if table_id is None:
                    continue
                integration_edges.append(
                    (
                        node_id,
                        table_id,
                        "maps_table",
                        "static_parse",
                        "data_flow",
                        True,
                        True,
                    )
                )

        for row in self.inputs.servicerepository:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "service", "id")
            if pk is None:
                continue
            node_id = f"service_endpoint:{pk}"
            self.add_node(
                node_id,
                "service_endpoint",
                _safe_name("service_endpoint", pk, row.get("name")),
                "dbo.base_servicerepository",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            assembly_pk = _safe_pk(
                row.get("classassemblyid") or row.get("assemblyid")
            )
            if assembly_pk is not None:
                assembly_id = self._ensure_ref("assembly", assembly_pk)
                integration_edges.append(
                    (
                        node_id,
                        assembly_id,
                        "uses_assembly",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )

        for (
            src_id,
            dst_id,
            rel_type,
            confidence,
            edge_class,
            impact_reverse,
            impact_forward,
        ) in integration_edges:
            self.add_edge(
                src_id,
                dst_id,
                rel_type,
                confidence,
                edge_class,
                impact_reverse=impact_reverse,
                impact_forward=impact_forward,
            )

    def create_operations(self) -> None:
        operation_edges: list[
            tuple[str, str, str, str, str, bool, bool]
        ] = []

        for row in self.inputs.grader_systems:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "system", "id")
            if pk is None:
                continue
            node_id = f"grader_system:{pk}"
            self.add_node(
                node_id,
                "grader_system",
                _safe_name("grader_system", pk, row.get("systype")),
                "dbo.grd_systems",
            )
            if node_id not in self.nodes:
                continue
            program_pk = _safe_pk(
                row.get("sysprogram") or row.get("program")
            )
            if program_pk is not None:
                program_id = self._ensure_ref("sysprogram", program_pk)
                operation_edges.append(
                    (
                        node_id,
                        program_id,
                        "uses_sysprogram",
                        "config_join",
                        "dependency",
                        True,
                        False,
                    )
                )
            unitop_pk = _safe_pk(row.get("unitop"))
            if unitop_pk is not None:
                unitop_id = self._ensure_ref("unitop", unitop_pk)
                operation_edges.append(
                    (
                        node_id,
                        unitop_id,
                        "executes_unitop",
                        "config_join",
                        "dependency",
                        True,
                        True,
                    )
                )

        for row in self.inputs.graders:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "grader")
            if pk is None:
                continue
            node_id = f"grader:{pk}"
            self.add_node(
                node_id,
                "grader",
                _safe_name("grader", pk, row.get("classname")),
                "dbo.grd_graders",
            )
            if node_id not in self.nodes:
                continue
            system_pk = _safe_pk(row.get("system"))
            if system_pk is not None:
                system_id = self._ensure_ref("grader_system", system_pk)
                operation_edges.append(
                    (
                        node_id,
                        system_id,
                        "belongs_to_system",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )
            device_pk = _safe_pk(row.get("device"))
            if device_pk is not None:
                device_id = self._ensure_ref("device", device_pk)
                operation_edges.append(
                    (
                        node_id,
                        device_id,
                        "uses_device",
                        "config_join",
                        "dependency",
                        True,
                        False,
                    )
                )
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = self._ensure_ref("prunit", prunit_pk)
                operation_edges.append(
                    (
                        node_id,
                        prunit_id,
                        "runs_on_prunit",
                        "config_join",
                        "dependency",
                        True,
                        False,
                    )
                )

        for row in self.inputs.grader_programs:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "program", "id")
            if pk is None:
                continue
            node_id = f"grader_program:{pk}"
            self.add_node(
                node_id,
                "grader_program",
                _safe_name("grader_program", pk, row.get("name")),
                "dbo.grd_programs",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = self._ensure_ref("prunit", prunit_pk)
                operation_edges.append(
                    (
                        node_id,
                        prunit_id,
                        "runs_on_prunit",
                        "config_join",
                        "dependency",
                        True,
                        False,
                    )
                )
            app_pk = _safe_pk(row.get("application") or row.get("app"))
            if app_pk is not None:
                app_id = self._ensure_ref("application", app_pk)
                operation_edges.append(
                    (
                        node_id,
                        app_id,
                        "belongs_to_app",
                        "config_join",
                        "membership",
                        False,
                        False,
                    )
                )

        for row in self.inputs.grader_gates:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "gradergate")
            if pk is None:
                continue
            node_id = f"grader_gate:{pk}"
            self.add_node(
                node_id,
                "grader_gate",
                _safe_name(
                    "grader_gate",
                    pk,
                    row.get("shname"),
                    row.get("gatenumber"),
                ),
                "dbo.grd_gates",
            )
            if node_id not in self.nodes:
                continue
            grader_pk = _safe_pk(row.get("grader"))
            if grader_pk is not None:
                grader_id = self._ensure_ref("grader", grader_pk)
                operation_edges.append(
                    (
                        grader_id,
                        node_id,
                        "has_gate",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )
            system_pk = _safe_pk(row.get("system"))
            if system_pk is not None:
                system_id = self._ensure_ref("grader_system", system_pk)
                operation_edges.append(
                    (
                        node_id,
                        system_id,
                        "belongs_to_system",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )

        for row in self.inputs.grader_grades:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "gradergrade")
            if pk is None:
                continue
            node_id = f"grader_grade:{pk}"
            self.add_node(
                node_id,
                "grader_grade",
                _safe_name("grader_grade", pk, row.get("gateseq")),
                "dbo.grd_grades",
            )
            if node_id not in self.nodes:
                continue
            program_pk = _safe_pk(row.get("program"))
            if program_pk is not None:
                program_id = self._ensure_ref("grader_program", program_pk)
                operation_edges.append(
                    (
                        program_id,
                        node_id,
                        "has_grade",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )

        for row in self.inputs.grader_algorithms:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "algorithm", "id")
            if pk is None:
                continue
            self.add_node(
                f"grader_algorithm:{pk}",
                "grader_algorithm",
                _safe_name("grader_algorithm", pk, row.get("name")),
                "dbo.grd_algorithms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )

        for row in self.inputs.grader_algorithm_links:
            if not isinstance(row, Mapping):
                continue
            algorithm_pk = _safe_pk(row.get("algorithm"))
            grader_pk = _safe_pk(row.get("grader"))
            if algorithm_pk is None or grader_pk is None:
                continue
            algorithm_id = self._ensure_ref("grader_algorithm", algorithm_pk)
            grader_id = self._ensure_ref("grader", grader_pk)
            operation_edges.append(
                (
                    grader_id,
                    algorithm_id,
                    "uses_algorithm",
                    "config_join",
                    "dependency",
                    True,
                    False,
                )
            )

        for row in self.inputs.productlists:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "productlist", "id")
            if pk is None:
                continue
            node_id = f"product_list:{pk}"
            self.add_node(
                node_id,
                "product_list",
                _safe_name("product_list", pk, row.get("name")),
                "dbo.pack_productlists",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )
            if node_id not in self.nodes:
                continue
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = self._ensure_ref("prunit", prunit_pk)
                operation_edges.append(
                    (
                        node_id,
                        prunit_id,
                        "configured_for_prunit",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )
            bom_pk = _safe_pk(row.get("bom"))
            if bom_pk is not None:
                bom_id = self._ensure_ref("bom", bom_pk)
                operation_edges.append(
                    (
                        node_id,
                        bom_id,
                        "uses_bom",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )

        for row in self.inputs.yieldpointp:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "yieldpointconfig")
            if pk is None:
                continue
            node_id = f"yieldpoint_config:{pk}"
            raw_yieldpoint = row.get("yieldpoint")
            yieldpoint_value = _safe_int(raw_yieldpoint)
            if yieldpoint_value is None:
                yieldpoint_value = _safe_attr_text(raw_yieldpoint)
            attributes = {
                "yieldpoint": yieldpoint_value,
                "pathnumber": _safe_int(row.get("pathnumber")),
                "isinput": _truthy_bool(row.get("isinput"), default=False),
                "orphan_yieldpoint_header": True,
            }
            self.add_node(
                node_id,
                "yieldpoint_config",
                _safe_name(
                    "yieldpoint_config",
                    pk,
                    raw_yieldpoint,
                    f"path {row.get('pathnumber')}",
                ),
                "dbo.proc_yieldpointp",
                attributes=attributes,
            )
            if node_id not in self.nodes:
                continue
            xactpath_pk = _safe_pk(row.get("xactpath"))
            if xactpath_pk is not None:
                xactpath_id = self._ensure_ref("xactpath", xactpath_pk)
                operation_edges.append(
                    (
                        node_id,
                        xactpath_id,
                        "measures_path",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )

        for row in self.inputs.inventories:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "inventory", "id")
            if pk is None:
                continue
            self.add_node(
                f"inventory:{pk}",
                "inventory",
                _safe_name("inventory", pk, row.get("inventorytype")),
                "dbo.proc_inventories",
            )

        for row in self.inputs.invlocations:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "id", "inventorylocation")
            if pk is None:
                continue
            node_id = f"inventory_location:{pk}"
            self.add_node(
                node_id,
                "inventory_location",
                _safe_name("inventory_location", pk, row.get("description")),
                "dbo.proc_invlocations",
                code=_safe_code(row.get("code")),
            )
            if node_id not in self.nodes:
                continue
            inventory_pk = _safe_pk(row.get("inventory"))
            if inventory_pk is not None:
                inventory_id = self._ensure_ref(
                    "inventory", inventory_pk
                )
                operation_edges.append(
                    (
                        inventory_id,
                        node_id,
                        "contains",
                        "config_join",
                        "hierarchy",
                        False,
                        False,
                    )
                )

        dayprofile_counts = self._counts_by_pk(
            self.inputs.dayprofilel, pk_key="dayprofile"
        )
        for row in self.inputs.dayprofiles:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "dayprofile", "id")
            if pk is None:
                continue
            self.add_node(
                f"dayprofile:{pk}",
                "dayprofile",
                _safe_name("dayprofile", pk, row.get("name")),
                "dbo.proc_dayprofiles",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes={"line_count": dayprofile_counts.get(pk, 0)},
            )

        for row in self.inputs.materialtypes:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "materialtype", "id")
            if pk is None:
                continue
            self.add_node(
                f"material_type:{pk}",
                "material_type",
                _safe_name("material_type", pk, row.get("name")),
                "dbo.proc_materialtypes",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
            )

        for row in self.inputs.boms:
            if not isinstance(row, Mapping):
                continue
            pk = _row_pk(row, "bom", "id")
            if pk is None:
                continue
            node_id = f"bom:{pk}"
            self.add_node(
                node_id,
                "bom",
                _safe_name("bom", pk, row.get("name")),
                "dbo.proc_boms",
                code=_safe_code(row.get("code")),
                active=_truthy_bool(row.get("active"), default=True),
                attributes={
                    "ispack": _truthy_bool(row.get("ispack"), default=False)
                },
            )
            if node_id not in self.nodes:
                continue
            prunit_pk = _safe_pk(row.get("prunit"))
            if prunit_pk is not None:
                prunit_id = self._ensure_ref("prunit", prunit_pk)
                operation_edges.append(
                    (
                        node_id,
                        prunit_id,
                        "configured_for_prunit",
                        "config_join",
                        "reference",
                        False,
                        False,
                    )
                )

        for (
            src_id,
            dst_id,
            rel_type,
            confidence,
            edge_class,
            impact_reverse,
            impact_forward,
        ) in operation_edges:
            self.add_edge(
                src_id,
                dst_id,
                rel_type,
                confidence,
                edge_class,
                impact_reverse=impact_reverse,
                impact_forward=impact_forward,
            )

    def apply_incident_hints(self) -> None:
        """Attach deterministic advisory S9 incident hints to graph nodes."""
        for node_id, node in list(self.nodes.items()):
            hint: dict[str, str] | None = None
            if node_id == "table:dbo.proc_packs" or node.kind == "import_handler":
                hint = {
                    "component": "sap_packing",
                    "operation": "send_pack",
                }
            elif node.kind in {"script", "unitop"}:
                text = f"{node.name or ''} {node.code or ''}".lower()
                if any(
                    token in text for token in ("packing", "wsmessage", "sap")
                ):
                    hint = {
                        "component": "sap_packing",
                        "operation": "send_pack",
                    }
            elif node.kind == "device":
                text = f"{node.name or ''} {node.code or ''}".lower()
                is_scale = any(
                    token in text
                    for token in ("m2200", "balanza", "scale")
                )
                is_printer = any(
                    token in text
                    for token in (
                        "printer",
                        "impresora",
                        "zebra",
                        "sato",
                        "print",
                    )
                )
                if is_scale or not is_printer:
                    hint = {
                        "component": "scale_terminal",
                        "operation": "record_unit",
                    }
            elif node.kind == "sysprogram":
                attributes = node.attributes or {}
                if _safe_int(attributes.get("programtype")) == 2:
                    hint = {
                        "component": "scale_terminal",
                        "operation": "record_unit",
                    }
            elif node.kind in {"grader", "grader_system"}:
                hint = {"component": "grader", "operation": "grade_piece"}
            elif node.kind == "layout":
                hint = {
                    "component": "label_printer",
                    "operation": "print_label",
                }
            if hint is not None:
                self._merge_attributes(node_id, {"incident_hints": hint})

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

    def finalize(
        self,
        built_at: str,
        pillars: Sequence[str] = ("core",),
        *,
        schema_version: str | None = None,
    ) -> tuple[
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
        normalized_pillars = tuple(pillars)
        payload = {
            "pillars": list(normalized_pillars),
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
        sorted_report_fields = tuple(
            sorted(
                self._report_fields.values(),
                key=lambda rf: (
                    rf.form_node_id,
                    rf.source,
                    rf.field_name.casefold(),
                    rf.field_name,
                ),
            )
        )
        if sorted_report_fields:
            payload["report_fields"] = [
                [
                    rf.form_node_id,
                    rf.field_name,
                    rf.caption,
                    rf.source,
                    rf.search_tokens,
                ]
                for rf in sorted_report_fields
            ]
        if self.winforms_enabled:
            payload["winforms_assemblies"] = _normalize_winforms_assemblies(
                self.inputs.winforms_assemblies
            )
        source_hash = compute_source_hash(payload)
        if schema_version is None:
            if sorted_report_fields:
                schema_version = REPORT_FIELDS_SCHEMA_VERSION
            elif self.winforms_enabled:
                schema_version = ENRICHED_SCHEMA_VERSION
            else:
                schema_version = SCHEMA_VERSION
        snapshot = build_snapshot_metadata(
            sorted_nodes,
            sorted_edges,
            built_at=built_at,
            source_hash=source_hash,
            pillars=normalized_pillars,
            demo=False,
            schema_version=schema_version,
            report_fields=sorted_report_fields,
        )
        return snapshot, sorted_nodes, sorted_edges


_PILLAR_INPUT_FIELDS = {
    "layouts": (
        "layouts",
        "mediatypes",
        "labelmacros",
        "labelmacrol",
        "gs1macros",
        "gs1macrol",
        "printerstatus",
    ),
    "integrations": (
        "extsystems",
        "importprocesses",
        "importhandlers",
        "importprocessd",
        "syncprofiles",
        "syncdatapoints",
        "servicerepository",
    ),
    "operations": (
        "grader_systems",
        "graders",
        "grader_programs",
        "grader_programl",
        "grader_gates",
        "grader_gateseq",
        "grader_grades",
        "grader_algorithms",
        "grader_algorithm_links",
        "productlists",
        "yieldpointp",
        "inventories",
        "invlocations",
        "dayprofiles",
        "dayprofilel",
        "materialtypes",
        "boms",
    ),
}


def _detect_pillars(inputs: CoreGraphInputs) -> tuple[str, ...]:
    selected = ["core"]
    for pillar in ("layouts", "integrations", "operations"):
        if any(
            getattr(inputs, name) for name in _PILLAR_INPUT_FIELDS[pillar]
        ):
            selected.append(pillar)
    return tuple(selected)


def build_core_graph(
    inputs: CoreGraphInputs,
    *,
    built_at: str,
    pillars: str | Sequence[str] | None = None,
) -> tuple[GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
    """Build the deterministic graph for the selected pillars without I/O."""
    if not isinstance(inputs, CoreGraphInputs):
        raise KnowledgeGraphValidationError(
            "inputs must be CoreGraphInputs"
        )
    selected = (
        _detect_pillars(inputs) if pillars is None else parse_pillars(pillars)
    )
    has_winforms = bool(
        inputs.winforms_resolutions or inputs.winforms_assemblies
    )
    if has_winforms and "winforms" not in selected:
        selected = (*selected, "winforms")
    assembler = _GraphAssembler(inputs)
    if "core" in selected:
        assembler.create_tables()
        assembler.create_columns()
        assembler.create_scripts()
        assembler.create_ui()
        assembler.create_topology_and_services()
        assembler.create_unitops()
    if has_winforms:
        assembler.apply_winforms_bindings()
    if "layouts" in selected:
        assembler.create_layouts()
    if "integrations" in selected:
        assembler.create_integrations()
    if "operations" in selected:
        assembler.create_operations()
    assembler.apply_incident_hints()
    return assembler.finalize(built_at, selected)


def build_graph(
    inputs: CoreGraphInputs,
    *,
    built_at: str,
    pillars: str | Sequence[str] | None = None,
) -> tuple[GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
    """Compatibility alias for the multi-pillar deterministic graph builder."""
    return build_core_graph(inputs, built_at=built_at, pillars=pillars)


def _form_row_has_sql(row: Mapping[str, Any]) -> bool:
    xmldata = row.get("xmldata")
    if not isinstance(xmldata, str) or not xmldata.strip():
        return False
    try:
        root = safe_parse_xml(xmldata)
    except KnowledgeGraphValidationError:
        return False
    if root is None:
        return False
    for element in root.iter():
        if _local_tag(element.tag) == "sql":
            text = "".join(element.itertext()).strip()
            if text:
                return True
    return False


def _catalog_tables_from_inputs(inputs: CoreGraphInputs) -> frozenset[str]:
    tables: set[str] = set()

    def add_table(schema: Any, table: Any) -> None:
        schema_text = _clean_text(schema)
        table_text = _clean_text(table)
        if table_text is None:
            return
        if schema_text and "." not in table_text:
            value = _normalize_table_id(f"{schema_text}.{table_text}")
        else:
            value = _normalize_table_id(table_text)
        if value is not None:
            tables.add(value)

    for row in inputs.tables:
        if isinstance(row, Mapping):
            add_table(
                row.get("schema"),
                row.get("table") or row.get("name"),
            )
    for row in inputs.base_objects:
        if isinstance(row, Mapping):
            add_table("dbo", row.get("tablename"))
    for row in inputs.excolumns:
        if isinstance(row, Mapping):
            add_table(None, row.get("tablename") or row.get("table"))
    for row in inputs.custom_columns:
        if isinstance(row, Mapping):
            add_table(
                row.get("schema") or "dbo",
                row.get("table") or row.get("column_table"),
            )
    for row in inputs.configtables:
        if isinstance(row, Mapping):
            add_table(None, row.get("tablename") or row.get("table"))
    return frozenset(tables)


def _assembly_name_from_row(row: Mapping[str, Any]) -> str | None:
    for key in ("partialname", "assemblyname", "name"):
        text = _clean_text(row.get(key))
        if text is None:
            continue
        text = text.split(",", 1)[0].strip()
        if text.lower().endswith(".dll"):
            text = text[:-4]
        if not text or "\\" in text or "/" in text or ":" in text:
            continue
        try:
            validate_safe_text("assembly_name", text, max_length=120)
        except KnowledgeGraphValidationError:
            continue
        return text
    return None


def _non_sql_form_specs(
    inputs: CoreGraphInputs,
) -> tuple[list[dict[str, Any]], list[str]]:
    assembly_names: list[str] = []
    assembly_by_id: dict[str, str] = {}
    for row in inputs.assemblies:
        if not isinstance(row, Mapping):
            continue
        name = _assembly_name_from_row(row)
        if name is None:
            continue
        if name not in assembly_names:
            assembly_names.append(name)
        pk = _row_pk(row, "id", "assembly", "assemblyid")
        if pk is not None:
            assembly_by_id[pk] = name

    specs: list[dict[str, Any]] = []
    for row in inputs.guiitems:
        if not isinstance(row, Mapping):
            continue
        if _form_row_has_sql(row):
            continue
        pk = _row_pk(row, "guiitem", "id")
        if pk is None:
            continue
        controller_type = _clean_text(
            row.get("controllerextclass")
            or row.get("class")
            or row.get("formclass")
        )
        assembly_keys = (
            "controllerassemblyid",
            "assembly",
            "assemblyid",
            "assembly_id",
        )
        has_explicit_assembly = any(
            key in row
            and row[key] is not None
            and (
                not isinstance(row[key], str)
                or bool(row[key].strip())
            )
            for key in assembly_keys
        )
        declared_pk = _row_pk(row, *assembly_keys)
        declared_name = (
            assembly_by_id.get(declared_pk) if declared_pk is not None else None
        )
        unresolved_assembly = has_explicit_assembly and declared_name is None
        if not has_explicit_assembly:
            if (
                declared_name is None
                and controller_type
                and "." in controller_type
            ):
                namespace = controller_type.rsplit(".", 1)[0]
                for name in assembly_names:
                    if name.lower() == namespace.lower():
                        declared_name = name
                        break
            if declared_name is None and len(assembly_names) == 1:
                declared_name = assembly_names[0]
        specs.append(
            {
                "form_id": f"form:{pk}",
                "controller_type": controller_type,
                "declared_name": declared_name,
                "unresolved_assembly": unresolved_assembly,
            }
        )
    return specs, assembly_names


def enrich_inputs_with_winforms_gac(
    inputs: CoreGraphInputs,
    *,
    version: str,
    gac_roots: Sequence[Path] | None = None,
) -> CoreGraphInputs:
    """Attach static WinForms bindings from trusted local GAC assemblies."""
    if not isinstance(inputs, CoreGraphInputs):
        raise KnowledgeGraphValidationError("inputs must be CoreGraphInputs")
    specs, assembly_names = _non_sql_form_specs(inputs)
    if not specs:
        return inputs
    required_names: set[str] = set()
    unmapped = False
    for spec in specs:
        if spec["unresolved_assembly"]:
            continue
        declared_name = spec["declared_name"]
        if declared_name:
            required_names.add(declared_name)
        else:
            unmapped = True
            controller_type = spec["controller_type"] or ""
            if "." in controller_type:
                required_names.add(controller_type.rsplit(".", 1)[0])
    if unmapped and assembly_names:
        required_names.update(assembly_names)
    catalog_tables = _catalog_tables_from_inputs(inputs)

    def source_unavailable_inputs() -> CoreGraphInputs:
        resolutions = tuple(
            kg_forms.resolve_form_bindings(
                form_id=spec["form_id"],
                declared_assembly=spec["declared_name"],
                controller_type=spec["controller_type"] or "",
                controller_facts_by_type={},
                catalog_tables=catalog_tables,
                assembly_identity=None,
            )
            for spec in specs
        )
        return replace(
            inputs,
            winforms_resolutions=resolutions,
            winforms_assemblies=(),
        )

    if not required_names:
        return source_unavailable_inputs()

    discovered: dict[str, tuple[kg_forms.AssemblyIdentity, bytes]] = {}
    unavailable: set[str] = set()
    for name in sorted(required_names):
        try:
            result = kg_gac.discover_gac_assemblies(
                assembly_names=(name,),
                version=version,
                gac_roots=(
                    tuple(gac_roots) if gac_roots is not None else None
                ),
            )
        except kg_gac.GacInventoryError as exc:
            if exc.code == "ambiguous_version":
                return source_unavailable_inputs()
            unavailable.add(name)
            continue
        discovered.update(result)
    if not discovered:
        return source_unavailable_inputs()

    any_unmapped = any(
        not spec["declared_name"] and not spec["unresolved_assembly"]
        for spec in specs
    )
    controllers_by_assembly: dict[str, set[str]] = {
        name: set() for name in discovered
    }
    for spec in specs:
        name = spec["declared_name"]
        controller_type = spec["controller_type"]
        if (
            name in controllers_by_assembly
            and isinstance(controller_type, str)
            and controller_type
        ):
            controllers_by_assembly[name].add(controller_type)

    factsets_by_assembly: dict[
        str, tuple[dict[str, kg_forms.ControllerFactSet], dict[str, str]]
    ] = {}
    for name in sorted(discovered):
        _identity, data = discovered[name]
        targets = (
            None
            if any_unmapped
            else (frozenset(controllers_by_assembly.get(name, ())) or None)
        )
        try:
            factsets, record_tables = kg_pe.extract_assembly_facts(
                data,
                assembly_name=name,
                target_controllers=targets,
            )
        except kg_pe.PeMetadataError:
            unavailable.add(name)
            continue
        factsets_by_assembly[name] = (factsets, record_tables)

    resolutions = []
    for spec in specs:
        declared_name = spec["declared_name"]
        entry = (
            factsets_by_assembly.get(declared_name)
            if declared_name is not None
            else None
        )
        if entry is None:
            identity = None
            factsets_for_form: dict[str, kg_forms.ControllerFactSet] = {}
            record_tables_for_form: dict[str, str] = {}
        else:
            identity = discovered[declared_name][0]
            factsets_for_form = dict(entry[0])
            record_tables_for_form = dict(entry[1])
        resolutions.append(
            kg_forms.resolve_form_bindings(
                form_id=spec["form_id"],
                declared_assembly=declared_name,
                controller_type=spec["controller_type"] or "",
                controller_facts_by_type=factsets_for_form,
                catalog_tables=catalog_tables,
                assembly_identity=identity,
                record_type_tables=record_tables_for_form,
            )
        )
    assemblies = tuple(
        discovered[name][0]
        for name in sorted(discovered)
        if name not in unavailable
    )
    return replace(
        inputs,
        winforms_resolutions=tuple(resolutions),
        winforms_assemblies=assemblies,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="innova_reader.kg_build")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--pillars", default="core")
    parser.add_argument("--winforms-gac-version", default=None)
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
    try:
        requested_pillars = parse_pillars(str(args.pillars))
    except KnowledgeGraphValidationError:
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

        if requested_pillars == ("core",):
            inputs = kg_sql_loader.load_core_graph_inputs_from_env()
        else:
            inputs = kg_sql_loader.load_graph_inputs_from_env(
                pillars=requested_pillars
            )
        winforms_version = (
            str(args.winforms_gac_version).strip()
            if args.winforms_gac_version is not None
            else ""
        )
        if winforms_version:
            inputs = enrich_inputs_with_winforms_gac(
                inputs, version=winforms_version
            )
        built_at = (
            datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        snapshot, nodes, edges = build_core_graph(
            inputs, built_at=built_at, pillars=requested_pillars
        )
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
        "report_field_count": snapshot.report_field_count,
        "counts_by_kind": dict(snapshot.counts_by_kind or {}),
        "counts_by_subsystem": dict(snapshot.counts_by_subsystem or {}),
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
