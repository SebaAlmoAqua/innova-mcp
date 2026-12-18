"""Pure search request validation, FTS5 tokenization and ranking.

Zero SQLite, network or filesystem I/O: this module validates search
requests, tokenizes user text into literal FTS5 tokens, and ranks graph nodes
deterministically. It never passes raw user text into an FTS5 expression.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .kg_model import (
    GraphNode,
    KnowledgeGraphValidationError,
    NODE_KINDS,
    NODE_TIERS,
    ReportField,
    normalize_search_text,
    to_incident_evidence_ref,
)

DEFAULT_SEARCH_PAGE_SIZE = 25
MAX_SEARCH_PAGE_SIZE = 100
MAX_QUERY_LENGTH = 128
MAX_QUERY_TOKENS = 12
MAX_MATCHED_FIELDS = 10
TIER_RANK = {"core": 0, "layout": 1, "column": 2}
_FIELD_SOURCE_RANK = {
    "sql_select": 0,
    "pivot_grid": 1,
    "layout_field": 2,
    "report_filter": 3,
}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SUBSYSTEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class GraphSearchRequest:
    query: str | None = None
    kind: str | None = None
    subsystem: str | None = None
    tier: str | None = None
    active_only: bool = True
    page: int = 1
    page_size: int = DEFAULT_SEARCH_PAGE_SIZE


def _validate_optional_text(field: str, value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise KnowledgeGraphValidationError(f"{field} must be a string")
    stripped = value.strip()
    if not stripped:
        return None
    if _CONTROL_RE.search(stripped):
        raise KnowledgeGraphValidationError(
            f"{field} contains control characters"
        )
    if len(stripped) > MAX_QUERY_LENGTH:
        raise KnowledgeGraphValidationError(
            f"{field} exceeds maximum length"
        )
    return stripped


def _validate_optional_subsystem(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise KnowledgeGraphValidationError("subsystem must be a string")
    if _CONTROL_RE.search(value):
        raise KnowledgeGraphValidationError(
            "subsystem contains control characters"
        )
    stripped = value.strip()
    if not stripped:
        raise KnowledgeGraphValidationError("subsystem must not be empty")
    if len(stripped) > 64 or not _SUBSYSTEM_RE.fullmatch(stripped):
        raise KnowledgeGraphValidationError(
            "subsystem must be a safe bounded identifier"
        )
    return stripped.lower()


def _validate_optional_kind(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in NODE_KINDS:
        raise KnowledgeGraphValidationError("kind is not an allowed node kind")
    return value


def _validate_optional_tier(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in NODE_TIERS:
        raise KnowledgeGraphValidationError("tier is not an allowed node tier")
    return value


def _validate_page(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise KnowledgeGraphValidationError(
            "page must be an integer greater than or equal to 1"
        )
    return value


def _validate_page_size(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_SEARCH_PAGE_SIZE
    ):
        raise KnowledgeGraphValidationError(
            f"page_size must be an integer between 1 and {MAX_SEARCH_PAGE_SIZE}"
        )
    return value


def parse_search_request(
    *,
    query: str | None = None,
    kind: str | None = None,
    subsystem: str | None = None,
    tier: str | None = None,
    active_only: bool = True,
    page: int = 1,
    page_size: int = DEFAULT_SEARCH_PAGE_SIZE,
) -> GraphSearchRequest:
    """Validate and normalize caller search inputs."""
    normalized_query = _validate_optional_text("query", query)
    normalized_kind = _validate_optional_kind(kind)
    normalized_subsystem = _validate_optional_subsystem(subsystem)
    normalized_tier = _validate_optional_tier(tier)
    if not isinstance(active_only, bool):
        raise KnowledgeGraphValidationError("active_only must be a boolean")
    normalized_page = _validate_page(page)
    normalized_page_size = _validate_page_size(page_size)
    return GraphSearchRequest(
        query=normalized_query,
        kind=normalized_kind,
        subsystem=normalized_subsystem,
        tier=normalized_tier,
        active_only=active_only,
        page=normalized_page,
        page_size=normalized_page_size,
    )


def tokenize_search_query(query: str) -> tuple[str, ...]:
    """Fold diacritics and extract bounded literal alphanumeric tokens."""
    if not isinstance(query, str):
        raise KnowledgeGraphValidationError("query must be a string")
    normalized = normalize_search_text(query)
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN_RE.finditer(normalized):
        token = match.group(0)
        if token in seen:
            continue
        seen.add(token)
        tokens.append(token)
        if len(tokens) >= MAX_QUERY_TOKENS:
            break
    return tuple(tokens)


def build_fts5_match_expression(tokens: Sequence[str]) -> str | None:
    """Build a quoted literal FTS5 AND expression, or None without tokens."""
    quoted: list[str] = []
    for token in tokens:
        if not isinstance(token, str) or not token:
            raise KnowledgeGraphValidationError(
                "FTS5 tokens must be non-empty strings"
            )
        escaped = token.replace('"', '""')
        quoted.append(f'"{escaped}"')
    if not quoted:
        return None
    return " AND ".join(quoted)


def escape_like_token(token: str) -> str:
    """Escape ``LIKE`` wildcards for ``LIKE ... ESCAPE '\\'``."""
    if not isinstance(token, str):
        raise KnowledgeGraphValidationError("like token must be a string")
    return (
        token.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def node_to_summary(node: GraphNode) -> dict[str, Any]:
    """Project one graph node into a JSON-safe search summary."""
    if not isinstance(node, GraphNode):
        raise KnowledgeGraphValidationError(
            "node must be a GraphNode instance"
        )
    return {
        "node_id": node.node_id,
        "kind": node.kind,
        "subsystem": node.subsystem,
        "tier": node.tier,
        "active": node.active,
        "code": node.code,
        "name": node.name,
        "source_table": node.source_table,
        "attributes": dict(node.attributes or {}),
        "incident_evidence_ref": to_incident_evidence_ref(node.node_id),
    }


def row_to_summary(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project one SQLite ``kg_nodes`` row into a search summary."""
    if not isinstance(row, Mapping):
        raise KnowledgeGraphValidationError(
            "row must be a mapping of node columns"
        )
    raw_attributes = row["attributes_json"]
    try:
        attributes = json.loads(raw_attributes) if raw_attributes else {}
    except (TypeError, ValueError) as exc:
        raise KnowledgeGraphValidationError(
            "stored node attributes are invalid"
        ) from exc
    if not isinstance(attributes, dict):
        raise KnowledgeGraphValidationError(
            "stored node attributes are invalid"
        )
    active_raw = row["active"]
    return {
        "node_id": row["node_id"],
        "kind": row["kind"],
        "subsystem": row["subsystem"],
        "tier": row["tier"],
        "active": bool(active_raw),
        "code": row["code"],
        "name": row["name"],
        "source_table": row["source_table"],
        "attributes": attributes,
        "incident_evidence_ref": to_incident_evidence_ref(row["node_id"]),
    }


def _filtered_nodes(
    nodes: Sequence[GraphNode], request: GraphSearchRequest
) -> list[GraphNode]:
    filtered: list[GraphNode] = []
    for node in nodes:
        if not isinstance(node, GraphNode):
            raise KnowledgeGraphValidationError(
                "nodes must contain GraphNode instances"
            )
        if request.kind is not None and node.kind != request.kind:
            continue
        if (
            request.subsystem is not None
            and node.subsystem.lower() != request.subsystem.lower()
        ):
            continue
        if request.tier is not None and node.tier != request.tier:
            continue
        if request.active_only and not node.active:
            continue
        filtered.append(node)
    return filtered


def format_matched_fields(
    entries: Sequence[Mapping[str, Any]],
    *,
    limit: int = MAX_MATCHED_FIELDS,
) -> list[dict[str, Any]]:
    """Deduplicate, sort and bound matched report field summaries per hit."""
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in entries:
        name = entry.get("name") or entry.get("field_name")
        source = entry.get("source")
        caption = entry.get("caption")
        if not isinstance(name, str) or not name or not isinstance(source, str):
            continue
        key = (name.casefold(), source)
        record: dict[str, Any] = {"name": name, "source": source}
        if isinstance(caption, str) and caption and caption != name:
            record["caption"] = caption
        existing = deduped.get(key)
        if existing is None or (
            "caption" not in existing and "caption" in record
        ):
            deduped[key] = record
    ordered = sorted(
        deduped.values(),
        key=lambda item: (
            _FIELD_SOURCE_RANK.get(item["source"], 99),
            item["name"].casefold(),
            item["name"],
        ),
    )
    return ordered[:limit]


def _paginate(
    matches: list[GraphNode],
    request: GraphSearchRequest,
    *,
    matched_fields_by_node: Mapping[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    start = (request.page - 1) * request.page_size
    visible = matches[start : start + request.page_size]
    items: list[dict[str, Any]] = []
    for node in visible:
        summary = node_to_summary(node)
        if matched_fields_by_node:
            fields = matched_fields_by_node.get(node.node_id)
            if fields:
                summary["matched_fields"] = format_matched_fields(fields)
        items.append(summary)
    return {
        "status": "ok" if items else "no_matching_evidence",
        "items": items,
        "total_count": len(matches),
        "has_more": start + len(visible) < len(matches),
        "page": request.page,
        "page_size": request.page_size,
        "fts5_used": False,
    }


def search_graph_nodes(
    nodes: Sequence[GraphNode],
    request: GraphSearchRequest,
    *,
    report_fields: Sequence[ReportField] = (),
) -> dict[str, Any]:
    """Search in-memory graph nodes and optional report fields deterministically."""
    if not isinstance(request, GraphSearchRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphSearchRequest"
        )
    filtered = _filtered_nodes(nodes, request)
    if request.query is None:
        ranked = sorted(
            filtered,
            key=lambda node: (
                TIER_RANK[node.tier],
                0 if node.active else 1,
                node.kind,
                node.node_id,
            ),
        )
        return _paginate(ranked, request)

    fields_by_form: dict[str, list[ReportField]] = {}
    for rf in report_fields:
        if isinstance(rf, ReportField):
            fields_by_form.setdefault(rf.form_node_id, []).append(rf)

    q_lower = request.query.lower()
    tokens = tokenize_search_query(request.query)
    scored: list[tuple[tuple[Any, ...], GraphNode]] = []
    matched_fields_by_node: dict[str, list[dict[str, Any]]] = {}
    for node in filtered:
        exact = node.node_id.lower() == q_lower or (
            node.code is not None
            and node.code.strip().lower() == q_lower
        )
        search_text = node.search_text or ""
        token_match = bool(tokens) and all(
            token in search_text for token in tokens
        )
        field_matches: list[dict[str, Any]] = []
        if tokens and node.node_id in fields_by_form:
            for rf in fields_by_form[node.node_id]:
                rf_tokens = set(rf.search_tokens.split())
                if all(token in rf_tokens for token in tokens):
                    entry: dict[str, Any] = {
                        "name": rf.field_name,
                        "source": rf.source,
                    }
                    if rf.caption is not None:
                        entry["caption"] = rf.caption
                    field_matches.append(entry)
        if not exact and not token_match and not field_matches:
            continue
        if field_matches:
            matched_fields_by_node[node.node_id] = field_matches
        key = (
            0 if exact else 1,
            TIER_RANK[node.tier],
            0 if node.active else 1,
            node.kind,
            node.node_id,
        )
        scored.append((key, node))
    scored.sort(key=lambda item: item[0])
    ranked = [node for _, node in scored]
    return _paginate(
        ranked, request, matched_fields_by_node=matched_fields_by_node
    )
