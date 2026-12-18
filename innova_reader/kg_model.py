"""Pure domain model for the derived Innova Knowledge Graph.

Zero SQLite, network and filesystem I/O: only identifier validation, fail-closed
safe-text checks, canonical serialization and snapshot metadata. Every field is
validated against strict allowlists so no secrets, IPv4 addresses, UNC/drive
paths, raw SQL/XML or employee PII can enter the graph.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import KW_ONLY, dataclass, field, fields
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
ENRICHED_SCHEMA_VERSION = "1.1.0"
REPORT_FIELDS_SCHEMA_VERSION = "1.2.0"
READABLE_SCHEMA_VERSIONS = frozenset(
    {SCHEMA_VERSION, ENRICHED_SCHEMA_VERSION, REPORT_FIELDS_SCHEMA_VERSION}
)
REPORT_FIELD_SOURCES = frozenset(
    {"sql_select", "pivot_grid", "layout_field", "report_filter"}
)
BUILDER_VERSION = "0.1.0"
GRAPH_DB_ENV = "INNOVA_GRAPH_DB"
GRAPH_WARNING = (
    "The Innova Knowledge Graph is a derived historical structural index that "
    "may be stale relative to live Innova; it never proves live runtime state "
    "or root cause."
)
GRAPH_STALE_WARNING = (
    "Graph metadata is a point-in-time structural snapshot built from "
    "historical metadata and may be stale relative to live Innova; verify "
    "live Innova before operational changes."
)
NODE_ID_MAX_LENGTH = 125
ATTRIBUTES_MAX_UTF8_BYTES = 2048
NODE_KINDS = frozenset(
    {
        "gui",
        "menu_node",
        "form",
        "dashboard",
        "dashboard_component",
        "table",
        "external_table",
        "unresolved_object",
        "column",
        "script",
        "department",
        "section",
        "prunit",
        "station",
        "xactpath",
        "yieldpoint_config",
        "inventory",
        "inventory_location",
        "dayprofile",
        "unitop",
        "unitopset",
        "device",
        "device_type",
        "device_family",
        "application",
        "module",
        "assembly",
        "sysprogram",
        "schprogram",
        "sp_interface",
        "alarm",
        "configtable",
        "criteria",
        "layout",
        "label_macro",
        "gs1_macro",
        "media_type",
        "external_system",
        "import_process",
        "import_handler",
        "import_detail",
        "sync_profile",
        "sync_datapoint",
        "service_endpoint",
        "grader_system",
        "grader",
        "grader_program",
        "grader_gate",
        "grader_grade",
        "grader_algorithm",
        "product_list",
        "material_type",
        "bom",
    }
)
NODE_TIERS = ("core", "layout", "column")
EDGE_CONFIDENCES = ("explicit_fk", "config_join", "static_parse")
EDGE_CLASSES = ("hierarchy", "membership", "dependency", "reference", "data_flow")
HUB_KINDS = frozenset({"department", "application", "assembly"})
NON_TRAVERSABLE_HUB_REL_TYPES = frozenset(
    {"lookup_table", "info_join", "one_to_one_join"}
)
DEFAULT_HUB_DEGREE_THRESHOLD = 50
SCRIPT_KINDS = ("ironpython_unitop", "label_expression", "xslt", "other")

_NODE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,124}")
_EVIDENCE_REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_ATTR_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_QUALITY_IDENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
_DOTNET_VERSION_RE = re.compile(
    r"([0-9]{1,5})\.([0-9]{1,5})\.([0-9]{1,5})\.([0-9]{1,5})"
)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CODE_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_HINT_KEYS = frozenset({"component", "operation", "error_code"})
_HINT_MAX_LENGTH = 40

_DENY_KEYWORDS = (
    "password=",
    "pwd=",
    "dbpassword",
    "encryptionpassword",
    "databaseconnectionstring",
    "secret=",
    "apikey",
    "bearer ",
)
_DENY_PATTERNS = (
    re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", re.IGNORECASE),
    re.compile(r"[A-Za-z]:\\", re.IGNORECASE),
    re.compile(r"<!doctype", re.IGNORECASE),
    re.compile(r"<!entity", re.IGNORECASE),
    re.compile(r"<sql>", re.IGNORECASE),
    re.compile(r"</sql>", re.IGNORECASE),
    re.compile(r"\bselect\b.+\bfrom\b", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)


class KnowledgeGraphError(Exception):
    """Base error for Knowledge Graph operations."""


class KnowledgeGraphValidationError(KnowledgeGraphError, ValueError):
    """Raised when a Knowledge Graph input is invalid."""


class KnowledgeGraphSchemaError(KnowledgeGraphError):
    """Raised when a stored graph schema version is incompatible."""


def _clean_parts(parts: Sequence[str | None]) -> list[str]:
    cleaned: list[str] = []
    for part in parts:
        if part is None:
            continue
        if not isinstance(part, str):
            raise KnowledgeGraphValidationError(
                "search text parts must be strings or None"
            )
        cleaned.append(part)
    return cleaned


def normalize_search_text(*parts: str | None) -> str:
    """Fold diacritics, lowercase and collapse whitespace for search matching."""
    joined = " ".join(_clean_parts(parts))
    decomposed = unicodedata.normalize("NFKD", joined)
    stripped = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    return " ".join(stripped.lower().split())


def validate_node_id(value: object) -> str:
    if not isinstance(value, str):
        raise KnowledgeGraphValidationError("node_id must be a string identifier")
    if (
        len(value) > NODE_ID_MAX_LENGTH
        or not _NODE_ID_RE.fullmatch(value)
        or ":" not in value
    ):
        raise KnowledgeGraphValidationError(
            "node_id must be a bounded ASCII identifier with a prefix"
        )
    prefix, key = value.split(":", 1)
    if not prefix or not key:
        raise KnowledgeGraphValidationError(
            "node_id must contain non-empty prefix and key"
        )
    return value


def to_incident_evidence_ref(node_id: str) -> str:
    validated = validate_node_id(node_id)
    return f"kg:{validated}"


def validate_safe_text(
    field: str,
    value: object,
    *,
    max_length: int,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise KnowledgeGraphValidationError(f"{field} must be a string")
    if _CONTROL_RE.search(value):
        raise KnowledgeGraphValidationError(f"{field} contains control characters")
    if not allow_empty and not value.strip():
        raise KnowledgeGraphValidationError(f"{field} must not be empty")
    if len(value) > max_length:
        raise KnowledgeGraphValidationError(f"{field} exceeds maximum length")
    lowered = value.lower()
    for keyword in _DENY_KEYWORDS:
        if keyword in lowered:
            raise KnowledgeGraphValidationError(f"{field} contains unsafe content")
    if "\\\\" in value:
        raise KnowledgeGraphValidationError(f"{field} contains an unsafe path")
    for pattern in _DENY_PATTERNS:
        if pattern.search(value) is not None:
            raise KnowledgeGraphValidationError(f"{field} contains unsafe content")
    return value


def canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise KnowledgeGraphValidationError(
            "value cannot be serialized canonically"
        ) from exc


def _normalize_hint_code(field: str, value: object) -> str:
    if not isinstance(value, str):
        raise KnowledgeGraphValidationError(f"{field} must be a string code")
    normalized = re.sub(r"_+", "_", value.strip().lower().replace("-", "_"))
    normalized = normalized.strip("_")
    if (
        not normalized
        or len(normalized) > _HINT_MAX_LENGTH
        or not _CODE_RE.fullmatch(normalized)
    ):
        raise KnowledgeGraphValidationError(
            f"{field} must be a normalized structured code"
        )
    return normalized


def _validate_primitive(field: str, value: object, *, allow_none: bool) -> Any:
    if value is None:
        if allow_none:
            return None
        raise KnowledgeGraphValidationError(f"{field} must not be null")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise KnowledgeGraphValidationError(f"{field} must be finite")
        return value
    if isinstance(value, str):
        return validate_safe_text(
            field,
            value,
            max_length=ATTRIBUTES_MAX_UTF8_BYTES,
            allow_empty=True,
        )
    raise KnowledgeGraphValidationError(f"{field} has an unsupported value type")


def _is_dotnet_version(value: object) -> bool:
    if not isinstance(value, str):
        return False
    match = _DOTNET_VERSION_RE.fullmatch(value)
    if match is None:
        return False
    return all(0 <= int(part) <= 65535 for part in match.groups())


def validate_attributes(
    attributes: Mapping[str, Any] | None,
    *,
    node_kind: str | None = None,
) -> dict[str, Any]:
    if attributes is None:
        validated: dict[str, Any] = {}
    else:
        if not isinstance(attributes, Mapping):
            raise KnowledgeGraphValidationError("attributes must be a mapping")
        validated = {}
        for key, value in attributes.items():
            if not isinstance(key, str) or not _ATTR_KEY_RE.fullmatch(key):
                raise KnowledgeGraphValidationError(
                    "attribute keys must be safe identifiers"
                )
            if key == "incident_hints":
                if not isinstance(value, Mapping):
                    raise KnowledgeGraphValidationError(
                        "incident_hints must be a mapping"
                    )
                hints: dict[str, str] = {}
                for hint_key, hint_value in value.items():
                    if (
                        not isinstance(hint_key, str)
                        or hint_key not in _HINT_KEYS
                    ):
                        raise KnowledgeGraphValidationError(
                            "incident_hints has an unsupported key"
                        )
                    hints[hint_key] = _normalize_hint_code(
                        f"incident_hints.{hint_key}", hint_value
                    )
                validated[key] = hints
            elif key == "script_kind":
                if not isinstance(value, str) or value not in SCRIPT_KINDS:
                    raise KnowledgeGraphValidationError(
                        "script_kind is not an allowed script kind"
                    )
                validated[key] = value
            elif key == "assembly_version":
                if node_kind != "form" or not _is_dotnet_version(value):
                    raise KnowledgeGraphValidationError(
                        "assembly_version must be a four-part .NET version on form nodes"
                    )
                validated[key] = value
            elif isinstance(value, list):
                validated[key] = [
                    _validate_primitive(
                        f"attributes.{key}", item, allow_none=True
                    )
                    for item in value
                ]
            else:
                validated[key] = _validate_primitive(
                    f"attributes.{key}", value, allow_none=True
                )
    serialized = canonical_json(validated)
    if len(serialized.encode("utf-8")) > ATTRIBUTES_MAX_UTF8_BYTES:
        raise KnowledgeGraphValidationError(
            "attributes exceed the maximum UTF-8 byte budget"
        )
    return validated


def _validate_optional_code(
    field: str,
    value: object,
    *,
    max_length: int,
    allow_none: bool,
) -> str | None:
    if value is None:
        if allow_none:
            return None
        raise KnowledgeGraphValidationError(f"{field} must not be null")
    return validate_safe_text(field, value, max_length=max_length)


def _validate_count_map(
    field: str, value: object
) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise KnowledgeGraphValidationError(f"{field} must be a mapping")
    validated: dict[str, int] = {}
    for key, count in value.items():
        if not isinstance(key, str):
            raise KnowledgeGraphValidationError(f"{field} keys must be strings")
        validate_safe_text(field, key, max_length=64)
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
        ):
            raise KnowledgeGraphValidationError(
                f"{field} values must be non-negative integers"
            )
        validated[key] = count
    return dict(sorted(validated.items()))


def _require_bool(field: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise KnowledgeGraphValidationError(f"{field} must be a boolean")
    return value


def _require_non_negative_int(field: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise KnowledgeGraphValidationError(
            f"{field} must be a non-negative integer"
        )
    return value


@dataclass(frozen=True)
class GraphNode:
    node_id: str
    kind: str
    subsystem: str
    name: str
    source_table: str
    _: KW_ONLY
    code: str | None = None
    tier: str = "core"
    active: bool = True
    attributes: Mapping[str, Any] | None = None
    search_text: str | None = None
    attributes_json: str = field(init=False, default="{}", repr=False)

    def __post_init__(self) -> None:
        node_id = validate_node_id(self.node_id)
        if not isinstance(self.kind, str) or self.kind not in NODE_KINDS:
            raise KnowledgeGraphValidationError("kind is not an allowed node kind")
        subsystem = validate_safe_text(
            "subsystem", self.subsystem, max_length=64
        )
        name = validate_safe_text("name", self.name, max_length=200)
        source_table = validate_safe_text(
            "source_table", self.source_table, max_length=120
        )
        code = _validate_optional_code(
            "code", self.code, max_length=120, allow_none=True
        )
        if not isinstance(self.tier, str) or self.tier not in NODE_TIERS:
            raise KnowledgeGraphValidationError("tier is not an allowed node tier")
        active = _require_bool("active", self.active)
        validated_attributes = validate_attributes(
            self.attributes, node_kind=self.kind
        )
        attributes_json = canonical_json(validated_attributes)
        if self.search_text is None:
            search_text = normalize_search_text(
                node_id, code, name, self.kind, subsystem
            )
        else:
            search_text = validate_safe_text(
                "search_text", self.search_text, max_length=1024
            )
        object.__setattr__(self, "node_id", node_id)
        object.__setattr__(self, "subsystem", subsystem)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "source_table", source_table)
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "active", active)
        object.__setattr__(self, "attributes", validated_attributes)
        object.__setattr__(self, "search_text", search_text)
        object.__setattr__(self, "attributes_json", attributes_json)


@dataclass(frozen=True)
class GraphEdge:
    src_id: str
    dst_id: str
    rel_type: str
    confidence: str
    edge_class: str
    evidence_ref: str
    _: KW_ONLY
    impact_reverse: bool = False
    impact_forward: bool = False
    path_allowed: bool = True

    def __post_init__(self) -> None:
        src_id = validate_node_id(self.src_id)
        dst_id = validate_node_id(self.dst_id)
        if (
            not isinstance(self.rel_type, str)
            or not _QUALITY_IDENT_RE.fullmatch(self.rel_type)
        ):
            raise KnowledgeGraphValidationError(
                "rel_type must be a safe identifier"
            )
        if (
            not isinstance(self.confidence, str)
            or self.confidence not in EDGE_CONFIDENCES
        ):
            raise KnowledgeGraphValidationError(
                "confidence is not an allowed edge confidence"
            )
        if (
            not isinstance(self.edge_class, str)
            or self.edge_class not in EDGE_CLASSES
        ):
            raise KnowledgeGraphValidationError(
                "edge_class is not an allowed edge class"
            )
        evidence_ref = validate_safe_text(
            "evidence_ref", self.evidence_ref, max_length=128
        )
        if not _EVIDENCE_REF_RE.fullmatch(evidence_ref):
            raise KnowledgeGraphValidationError(
                "evidence_ref must be an opaque reference token"
            )
        impact_reverse = _require_bool("impact_reverse", self.impact_reverse)
        impact_forward = _require_bool("impact_forward", self.impact_forward)
        path_allowed = _require_bool("path_allowed", self.path_allowed)
        object.__setattr__(self, "src_id", src_id)
        object.__setattr__(self, "dst_id", dst_id)
        object.__setattr__(self, "rel_type", self.rel_type)
        object.__setattr__(self, "evidence_ref", evidence_ref)
        object.__setattr__(self, "impact_reverse", impact_reverse)
        object.__setattr__(self, "impact_forward", impact_forward)
        object.__setattr__(self, "path_allowed", path_allowed)


@dataclass(frozen=True)
class ReportField:
    """One sanitized report field/column indexed for form discovery."""

    form_node_id: str
    field_name: str
    source: str
    search_tokens: str
    _: KW_ONLY
    caption: str | None = None

    def __post_init__(self) -> None:
        form_node_id = validate_node_id(self.form_node_id)
        if not form_node_id.startswith("form:"):
            raise KnowledgeGraphValidationError(
                "form_node_id must reference a form node"
            )
        field_name = validate_safe_text(
            "field_name", self.field_name, max_length=200
        )
        if (
            not isinstance(self.source, str)
            or self.source not in REPORT_FIELD_SOURCES
        ):
            raise KnowledgeGraphValidationError(
                "source is not an allowed report field source"
            )
        caption = _validate_optional_code(
            "caption", self.caption, max_length=200, allow_none=True
        )
        search_tokens = validate_safe_text(
            "search_tokens",
            self.search_tokens,
            max_length=512,
            allow_empty=True,
        )
        object.__setattr__(self, "form_node_id", form_node_id)
        object.__setattr__(self, "field_name", field_name)
        object.__setattr__(self, "caption", caption)
        object.__setattr__(self, "search_tokens", search_tokens)


@dataclass(frozen=True)
class GraphSnapshot:
    schema_version: str
    builder_version: str
    built_at: str
    source_hash: str
    _: KW_ONLY
    demo: bool = False
    pillars: Sequence[str] = ()
    node_count: int = 0
    edge_count: int = 0
    counts_by_kind: Mapping[str, int] | None = None
    counts_by_subsystem: Mapping[str, int] | None = None
    report_fields: Sequence[ReportField] = field(default=(), repr=False)
    report_field_count: int | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("schema_version", self.schema_version),
            ("builder_version", self.builder_version),
        ):
            if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
                raise KnowledgeGraphValidationError(
                    f"{field_name} must be a bounded version string"
                )
        built_at = validate_safe_text(
            "built_at", self.built_at, max_length=64
        )
        if (
            not isinstance(self.source_hash, str)
            or not _SHA256_RE.fullmatch(self.source_hash)
        ):
            raise KnowledgeGraphValidationError(
                "source_hash must be a lowercase SHA-256 hex digest"
            )
        demo = _require_bool("demo", self.demo)
        if isinstance(self.pillars, (str, bytes)) or not isinstance(
            self.pillars, Sequence
        ):
            raise KnowledgeGraphValidationError(
                "pillars must be a sequence of strings"
            )
        pillars = tuple(
            validate_safe_text("pillar", pillar, max_length=64)
            for pillar in self.pillars
        )
        node_count = _require_non_negative_int("node_count", self.node_count)
        edge_count = _require_non_negative_int("edge_count", self.edge_count)
        counts_by_kind = _validate_count_map(
            "counts_by_kind", self.counts_by_kind
        )
        counts_by_subsystem = _validate_count_map(
            "counts_by_subsystem", self.counts_by_subsystem
        )
        if isinstance(self.report_fields, (str, bytes)) or not isinstance(
            self.report_fields, Sequence
        ):
            raise KnowledgeGraphValidationError(
                "report_fields must be a sequence of ReportField instances"
            )
        report_fields = tuple(self.report_fields)
        for rf in report_fields:
            if not isinstance(rf, ReportField):
                raise KnowledgeGraphValidationError(
                    "report_fields must contain ReportField instances"
                )
        if self.report_field_count is None:
            report_field_count = len(report_fields)
        else:
            report_field_count = _require_non_negative_int(
                "report_field_count", self.report_field_count
            )
            if report_fields and report_field_count != len(report_fields):
                raise KnowledgeGraphValidationError(
                    "report_field_count does not match report_fields length"
                )
        object.__setattr__(self, "built_at", built_at)
        object.__setattr__(self, "demo", demo)
        object.__setattr__(self, "pillars", pillars)
        object.__setattr__(self, "node_count", node_count)
        object.__setattr__(self, "edge_count", edge_count)
        object.__setattr__(self, "counts_by_kind", counts_by_kind)
        object.__setattr__(self, "counts_by_subsystem", counts_by_subsystem)
        object.__setattr__(self, "report_fields", report_fields)
        object.__setattr__(self, "report_field_count", report_field_count)


def compute_source_hash(snapshot_inputs: Mapping[str, Any]) -> str:
    serialized = canonical_json(snapshot_inputs)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_snapshot_metadata(
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge],
    *,
    built_at: str,
    source_hash: str,
    pillars: Sequence[str],
    demo: bool = False,
    schema_version: str = SCHEMA_VERSION,
    builder_version: str = BUILDER_VERSION,
    report_fields: Sequence[ReportField] = (),
) -> GraphSnapshot:
    node_tuple = tuple(nodes)
    edge_tuple = tuple(edges)
    report_field_tuple = tuple(report_fields)
    node_ids: set[str] = set()
    counts_by_kind: dict[str, int] = {}
    counts_by_subsystem: dict[str, int] = {}
    for node in node_tuple:
        if not isinstance(node, GraphNode):
            raise KnowledgeGraphValidationError(
                "nodes must contain GraphNode instances"
            )
        if node.node_id in node_ids:
            raise KnowledgeGraphValidationError("duplicate node_id in graph")
        node_ids.add(node.node_id)
        counts_by_kind[node.kind] = counts_by_kind.get(node.kind, 0) + 1
        counts_by_subsystem[node.subsystem] = (
            counts_by_subsystem.get(node.subsystem, 0) + 1
        )
    for edge in edge_tuple:
        if not isinstance(edge, GraphEdge):
            raise KnowledgeGraphValidationError(
                "edges must contain GraphEdge instances"
            )
        if edge.src_id not in node_ids or edge.dst_id not in node_ids:
            raise KnowledgeGraphValidationError(
                "edge endpoints must exist in the node set"
            )
    for rf in report_field_tuple:
        if not isinstance(rf, ReportField):
            raise KnowledgeGraphValidationError(
                "report_fields must contain ReportField instances"
            )
        if rf.form_node_id not in node_ids:
            raise KnowledgeGraphValidationError(
                "report field form_node_id must exist in the node set"
            )
    return GraphSnapshot(
        schema_version=schema_version,
        builder_version=builder_version,
        built_at=built_at,
        source_hash=source_hash,
        demo=demo,
        pillars=tuple(pillars),
        node_count=len(node_tuple),
        edge_count=len(edge_tuple),
        counts_by_kind=dict(sorted(counts_by_kind.items())),
        counts_by_subsystem=dict(sorted(counts_by_subsystem.items())),
        report_fields=report_field_tuple,
        report_field_count=len(report_field_tuple),
    )


@dataclass(frozen=True)
class CoreGraphInputs:
    """Typed container for bounded core Innova configuration rows."""

    guis: Sequence[Mapping[str, Any]] = ()
    guinodes: Sequence[Mapping[str, Any]] = ()
    guiitems: Sequence[Mapping[str, Any]] = ()
    assemblies: Sequence[Mapping[str, Any]] = ()
    applications: Sequence[Mapping[str, Any]] = ()
    dashboards: Sequence[Mapping[str, Any]] = ()
    dashcomponents: Sequence[Mapping[str, Any]] = ()
    criterias: Sequence[Mapping[str, Any]] = ()
    criteriadeps: Sequence[Mapping[str, Any]] = ()
    tables: Sequence[Mapping[str, Any]] = ()
    base_objects: Sequence[Mapping[str, Any]] = ()
    excolumns: Sequence[Mapping[str, Any]] = ()
    custom_columns: Sequence[Mapping[str, Any]] = ()
    departments: Sequence[Mapping[str, Any]] = ()
    sections: Sequence[Mapping[str, Any]] = ()
    prunits: Sequence[Mapping[str, Any]] = ()
    stations: Sequence[Mapping[str, Any]] = ()
    xactpaths: Sequence[Mapping[str, Any]] = ()
    configtables: Sequence[Mapping[str, Any]] = ()
    appprunits: Sequence[Mapping[str, Any]] = ()
    appdevices: Sequence[Mapping[str, Any]] = ()
    devices: Sequence[Mapping[str, Any]] = ()
    devicetypes: Sequence[Mapping[str, Any]] = ()
    devicefamilies: Sequence[Mapping[str, Any]] = ()
    sysprograms: Sequence[Mapping[str, Any]] = ()
    schprograms: Sequence[Mapping[str, Any]] = ()
    spinterfaces: Sequence[Mapping[str, Any]] = ()
    alarms: Sequence[Mapping[str, Any]] = ()
    unitops: Sequence[Mapping[str, Any]] = ()
    unitopsets: Sequence[Mapping[str, Any]] = ()
    unitopsetl: Sequence[Mapping[str, Any]] = ()
    scripts: Sequence[Mapping[str, Any]] = ()
    # Pillar 4: layouts
    layouts: Sequence[Mapping[str, Any]] = ()
    mediatypes: Sequence[Mapping[str, Any]] = ()
    labelmacros: Sequence[Mapping[str, Any]] = ()
    labelmacrol: Sequence[Mapping[str, Any]] = ()
    gs1macros: Sequence[Mapping[str, Any]] = ()
    gs1macrol: Sequence[Mapping[str, Any]] = ()
    printerstatus: Sequence[Mapping[str, Any]] = ()
    # Pillar 5: integrations
    extsystems: Sequence[Mapping[str, Any]] = ()
    importprocesses: Sequence[Mapping[str, Any]] = ()
    importhandlers: Sequence[Mapping[str, Any]] = ()
    importprocessd: Sequence[Mapping[str, Any]] = ()
    syncprofiles: Sequence[Mapping[str, Any]] = ()
    syncdatapoints: Sequence[Mapping[str, Any]] = ()
    servicerepository: Sequence[Mapping[str, Any]] = ()
    # Pillar 6: operations
    grader_systems: Sequence[Mapping[str, Any]] = ()
    graders: Sequence[Mapping[str, Any]] = ()
    grader_programs: Sequence[Mapping[str, Any]] = ()
    grader_programl: Sequence[Mapping[str, Any]] = ()
    grader_gates: Sequence[Mapping[str, Any]] = ()
    grader_gateseq: Sequence[Mapping[str, Any]] = ()
    grader_grades: Sequence[Mapping[str, Any]] = ()
    grader_algorithms: Sequence[Mapping[str, Any]] = ()
    grader_algorithm_links: Sequence[Mapping[str, Any]] = ()
    productlists: Sequence[Mapping[str, Any]] = ()
    yieldpointp: Sequence[Mapping[str, Any]] = ()
    inventories: Sequence[Mapping[str, Any]] = ()
    invlocations: Sequence[Mapping[str, Any]] = ()
    dayprofiles: Sequence[Mapping[str, Any]] = ()
    dayprofilel: Sequence[Mapping[str, Any]] = ()
    materialtypes: Sequence[Mapping[str, Any]] = ()
    boms: Sequence[Mapping[str, Any]] = ()
    # KG-5: optional static WinForms resolution metadata.
    winforms_resolutions: Sequence[Any] = ()
    winforms_assemblies: Sequence[Any] = ()

    def __post_init__(self) -> None:
        for field_info in fields(self):
            value = getattr(self, field_info.name)
            if value is None:
                value = ()
            elif isinstance(value, (str, bytes, Mapping)):
                value = (value,)
            else:
                value = tuple(value)
            object.__setattr__(self, field_info.name, value)


def resolve_graph_path(
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    env = os.environ if environ is None else environ
    raw = env.get(GRAPH_DB_ENV)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local file path"
        )
    if not raw.strip():
        return None
    raw = raw.strip()
    if _CONTROL_RE.search(raw):
        raise KnowledgeGraphValidationError(
            "graph path contains control characters"
        )
    lowered = raw.lower()
    if lowered == ":memory:" or lowered.startswith("file:"):
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local file path"
        )
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise KnowledgeGraphValidationError(
            "graph path must not be a UNC path"
        )
    path = Path(raw)
    if not path.is_absolute():
        raise KnowledgeGraphValidationError(
            "graph path must be an absolute local path"
        )
    return path
