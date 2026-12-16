"""Pure bounded Knowledge Graph traversal domain.

Zero SQLite, network or filesystem I/O: strict request validation, deterministic
edge projection and ordering, bounded 1-hop adjacency, cycle-safe hub-gated
impact traversal and directed shortest-path search over immutable graph nodes
and edges. The same core functions are reused by the read-only SQLite transport
through lazy node, degree and frontier-edge accessors.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Callable

from .kg_model import (
    DEFAULT_HUB_DEGREE_THRESHOLD,
    EDGE_CLASSES,
    EDGE_CONFIDENCES,
    GraphEdge,
    GraphNode,
    HUB_KINDS,
    NON_TRAVERSABLE_HUB_REL_TYPES,
    KnowledgeGraphValidationError,
    validate_node_id,
)
from .kg_query import node_to_summary

NEIGHBOR_DIRECTIONS = ("out", "in", "both")
IMPACT_DIRECTIONS = ("reverse", "forward")
DEFAULT_MAX_EDGES = 50
MAX_NEIGHBOR_EDGES = 200
DEFAULT_IMPACT_DEPTH = 2
MAX_IMPACT_DEPTH = 4
DEFAULT_IMPACT_NODES = 100
MAX_IMPACT_NODES = 200
MAX_PER_NODE_FANOUT = 100
MAX_EXAMINED_EDGES = 5000
MAX_REL_TYPES = 20
CONFIDENCE_RANK = {"explicit_fk": 0, "config_join": 1, "static_parse": 2}
EDGE_CLASS_PRIORITY = {
    "dependency": 0,
    "data_flow": 1,
    "hierarchy": 2,
    "reference": 3,
    "membership": 4,
}
REBUILD_HINT = (
    "Node not present in this structural snapshot; rebuild the offline graph "
    "snapshot if it was added recently in Innova."
)

_REL_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


@dataclass(frozen=True)
class GraphNeighborsRequest:
    node_id: str
    direction: str = "both"
    rel_types: tuple[str, ...] = ()
    include_inactive: bool = False
    max_edges: int = DEFAULT_MAX_EDGES


@dataclass(frozen=True)
class GraphImpactRequest:
    node_id: str
    direction: str = "reverse"
    target_node_id: str | None = None
    max_depth: int = DEFAULT_IMPACT_DEPTH
    max_nodes: int = DEFAULT_IMPACT_NODES
    rel_types: tuple[str, ...] = ()
    allow_hubs: bool = False
    include_inactive: bool = False


def _require_bool(field: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise KnowledgeGraphValidationError(f"{field} must be a boolean")
    return value


def _require_int_range(
    field: str, value: object, *, minimum: int, maximum: int
) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise KnowledgeGraphValidationError(
            f"{field} must be an integer between {minimum} and {maximum}"
        )
    return value


def _parse_direction(
    field: str, value: object, allowed: tuple[str, ...]
) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise KnowledgeGraphValidationError(
            f"{field} must be one of {', '.join(allowed)}"
        )
    return value


def _parse_rel_types(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise KnowledgeGraphValidationError(
            "rel_types must be a sequence of relation type identifiers"
        )
    if len(value) > MAX_REL_TYPES:
        raise KnowledgeGraphValidationError(
            f"rel_types must contain at most {MAX_REL_TYPES} items"
        )
    parsed: list[str] = []
    seen: set[str] = set()
    for item in value:
        if (
            not isinstance(item, str)
            or not item
            or not _REL_TYPE_RE.fullmatch(item)
        ):
            raise KnowledgeGraphValidationError(
                "rel_types must contain safe relation type identifiers"
            )
        if item not in seen:
            seen.add(item)
            parsed.append(item)
    return tuple(parsed)


def parse_neighbors_request(
    *,
    node_id: object,
    direction: object = "both",
    rel_types: object = None,
    include_inactive: object = False,
    max_edges: object = DEFAULT_MAX_EDGES,
) -> GraphNeighborsRequest:
    """Validate and normalize bounded neighbor request inputs."""
    normalized_node_id = validate_node_id(node_id)
    normalized_direction = _parse_direction(
        "direction", direction, NEIGHBOR_DIRECTIONS
    )
    normalized_rel_types = _parse_rel_types(rel_types)
    normalized_inactive = _require_bool("include_inactive", include_inactive)
    normalized_max_edges = _require_int_range(
        "max_edges", max_edges, minimum=1, maximum=MAX_NEIGHBOR_EDGES
    )
    return GraphNeighborsRequest(
        node_id=normalized_node_id,
        direction=normalized_direction,
        rel_types=normalized_rel_types,
        include_inactive=normalized_inactive,
        max_edges=normalized_max_edges,
    )


def parse_impact_request(
    *,
    node_id: object,
    direction: object = "reverse",
    target_node_id: object = None,
    max_depth: object = DEFAULT_IMPACT_DEPTH,
    max_nodes: object = DEFAULT_IMPACT_NODES,
    rel_types: object = None,
    allow_hubs: object = False,
    include_inactive: object = False,
) -> GraphImpactRequest:
    """Validate and normalize bounded impact or shortest-path inputs."""
    normalized_node_id = validate_node_id(node_id)
    normalized_direction = _parse_direction(
        "direction", direction, IMPACT_DIRECTIONS
    )
    normalized_target = (
        None if target_node_id is None else validate_node_id(target_node_id)
    )
    normalized_rel_types = _parse_rel_types(rel_types)
    normalized_depth = _require_int_range(
        "max_depth", max_depth, minimum=1, maximum=MAX_IMPACT_DEPTH
    )
    normalized_nodes = _require_int_range(
        "max_nodes", max_nodes, minimum=1, maximum=MAX_IMPACT_NODES
    )
    normalized_allow_hubs = _require_bool("allow_hubs", allow_hubs)
    normalized_inactive = _require_bool("include_inactive", include_inactive)
    return GraphImpactRequest(
        node_id=normalized_node_id,
        direction=normalized_direction,
        target_node_id=normalized_target,
        max_depth=normalized_depth,
        max_nodes=normalized_nodes,
        rel_types=normalized_rel_types,
        allow_hubs=normalized_allow_hubs,
        include_inactive=normalized_inactive,
    )


def is_hub_node(
    kind: str,
    traversal_degree: int,
    *,
    degree_threshold: int = DEFAULT_HUB_DEGREE_THRESHOLD,
) -> bool:
    """Return whether a node is a hub kind or has high traversable degree."""
    return kind in HUB_KINDS or traversal_degree >= degree_threshold


def _as_bool(value: object) -> bool:
    return value if isinstance(value, bool) else bool(value)


def normalize_edge(edge: GraphEdge | Mapping[str, Any]) -> dict[str, Any]:
    """Return a plain normalized edge mapping from a GraphEdge or row."""
    if isinstance(edge, GraphEdge):
        return {
            "src_id": edge.src_id,
            "dst_id": edge.dst_id,
            "rel_type": edge.rel_type,
            "confidence": edge.confidence,
            "edge_class": edge.edge_class,
            "evidence_ref": edge.evidence_ref,
            "impact_reverse": edge.impact_reverse,
            "impact_forward": edge.impact_forward,
            "path_allowed": edge.path_allowed,
        }
    if isinstance(edge, Mapping):
        try:
            confidence = edge["confidence"]
            edge_class = edge["edge_class"]
            if confidence not in EDGE_CONFIDENCES:
                raise KnowledgeGraphValidationError(
                    "confidence is not an allowed edge confidence"
                )
            if edge_class not in EDGE_CLASSES:
                raise KnowledgeGraphValidationError(
                    "edge_class is not an allowed edge class"
                )
            return {
                "src_id": edge["src_id"],
                "dst_id": edge["dst_id"],
                "rel_type": edge["rel_type"],
                "confidence": confidence,
                "edge_class": edge_class,
                "evidence_ref": edge["evidence_ref"],
                "impact_reverse": _as_bool(edge["impact_reverse"]),
                "impact_forward": _as_bool(edge["impact_forward"]),
                "path_allowed": _as_bool(edge["path_allowed"]),
            }
        except KeyError as exc:
            raise KnowledgeGraphValidationError(
                "edge mapping is missing required fields"
            ) from exc
    raise KnowledgeGraphValidationError(
        "edge must be a GraphEdge or mapping"
    )


def edge_to_dict(
    edge: GraphEdge | Mapping[str, Any],
    *,
    direction_from_focus: str | None = None,
    evidence_count: int = 1,
) -> dict[str, Any]:
    """Project one edge into the public JSON-safe traversal shape."""
    view = normalize_edge(edge)
    payload: dict[str, Any] = {
        "src_id": view["src_id"],
        "dst_id": view["dst_id"],
        "rel_type": view["rel_type"],
        "confidence": view["confidence"],
        "edge_class": view["edge_class"],
        "impact_reverse": view["impact_reverse"],
        "impact_forward": view["impact_forward"],
        "path_allowed": view["path_allowed"],
        "evidence_ref": view["evidence_ref"],
        "self_loop": view["src_id"] == view["dst_id"],
    }
    if direction_from_focus is not None:
        payload["direction"] = direction_from_focus
    if evidence_count > 1:
        payload["evidence_count"] = evidence_count
    return payload


def _edge_sort_key(
    view: Mapping[str, Any], other_node_id: str
) -> tuple[int, int, str, str, str]:
    return (
        EDGE_CLASS_PRIORITY[view["edge_class"]],
        CONFIDENCE_RANK[view["confidence"]],
        view["rel_type"],
        other_node_id,
        view["evidence_ref"],
    )


def _focus_direction(
    view: Mapping[str, Any], focus_id: str
) -> tuple[str | None, str | None]:
    src_id = view["src_id"]
    dst_id = view["dst_id"]
    if src_id == focus_id and dst_id == focus_id:
        return "self", focus_id
    if src_id == focus_id:
        return "out", dst_id
    if dst_id == focus_id:
        return "in", src_id
    return None, None


def _direction_matches(requested: str, actual: str) -> bool:
    if requested == "both":
        return actual in {"out", "in", "self"}
    if actual == "self":
        return True
    return actual == requested


def _compute_neighbors_core(
    request: GraphNeighborsRequest,
    node_summaries: Mapping[str, dict[str, Any]],
    edge_views: Sequence[Mapping[str, Any]],
    total_degree: int,
    traversal_degree: int | None = None,
) -> dict[str, Any]:
    focus = node_summaries.get(request.node_id)
    if focus is None:
        return {
            "status": "not_found",
            "node": None,
            "edges": [],
            "neighbors": [],
            "total_edges": 0,
            "truncated": False,
            "rebuild_hint": REBUILD_HINT,
        }
    rel_filter = set(request.rel_types)
    candidates: list[tuple[Mapping[str, Any], str, str]] = []
    for view in edge_views:
        direction, other_id = _focus_direction(view, request.node_id)
        if direction is None or other_id is None:
            continue
        if not _direction_matches(request.direction, direction):
            continue
        if rel_filter and view["rel_type"] not in rel_filter:
            continue
        neighbor = node_summaries.get(other_id)
        if neighbor is None:
            continue
        if not request.include_inactive and not neighbor["active"]:
            continue
        candidates.append((view, direction, other_id))

    candidates.sort(key=lambda item: _edge_sort_key(item[0], item[2]))
    deduped: list[list[Any]] = []
    by_key: dict[tuple[str, str, str], int] = {}
    for view, direction, other_id in candidates:
        key = (view["src_id"], view["dst_id"], view["rel_type"])
        if key in by_key:
            deduped[by_key[key]][3] += 1
            continue
        by_key[key] = len(deduped)
        deduped.append([view, direction, other_id, 1])

    total_edges = len(deduped)
    truncated = total_edges > request.max_edges
    visible = deduped[: request.max_edges]
    edges = [
        edge_to_dict(
            view,
            direction_from_focus=direction,
            evidence_count=evidence_count,
        )
        for view, direction, _other_id, evidence_count in visible
    ]
    neighbor_ids = sorted({entry[2] for entry in visible})
    neighbors = [
        node_summaries[node_id]
        for node_id in neighbor_ids
        if node_id in node_summaries
    ]
    if traversal_degree is None:
        traversal_degree = total_degree
    hub = is_hub_node(focus["kind"], traversal_degree)
    return {
        "status": "ok" if edges else "no_matching_evidence",
        "node": {
            **focus,
            "degree": total_degree,
            "traversal_degree": traversal_degree,
            "hub": hub,
        },
        "edges": edges,
        "neighbors": neighbors,
        "total_edges": total_edges,
        "truncated": truncated,
    }


def compute_neighbors(
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge],
    request: GraphNeighborsRequest,
) -> dict[str, Any]:
    """Compute bounded 1-hop adjacency in memory."""
    if not isinstance(request, GraphNeighborsRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphNeighborsRequest"
        )
    node_summaries: dict[str, dict[str, Any]] = {}
    for node in nodes:
        summary = node_to_summary(node)
        node_summaries[summary["node_id"]] = summary
    if request.node_id not in node_summaries:
        return _compute_neighbors_core(request, node_summaries, (), 0)
    edge_views = [normalize_edge(edge) for edge in edges]
    incident = [
        view
        for view in edge_views
        if view["src_id"] == request.node_id
        or view["dst_id"] == request.node_id
    ]
    total_degree = len(incident)
    traversal_degree = sum(
        1
        for view in incident
        if view["rel_type"] not in NON_TRAVERSABLE_HUB_REL_TYPES
    )
    return _compute_neighbors_core(
        request,
        node_summaries,
        edge_views,
        total_degree,
        traversal_degree,
    )


def _filter_bfs_candidates(
    raw_edges: Sequence[Mapping[str, Any]],
    cur_id: str,
    request: GraphImpactRequest,
    *,
    shortest: bool,
) -> list[tuple[Mapping[str, Any], str, str]]:
    rel_filter = set(request.rel_types)
    direction_label = "out" if request.direction == "forward" else "in"
    candidates: list[tuple[Mapping[str, Any], str, str]] = []
    for view in raw_edges:
        if rel_filter and view["rel_type"] not in rel_filter:
            continue
        if shortest:
            if not view["path_allowed"]:
                continue
        elif request.direction == "reverse":
            if not view["impact_reverse"]:
                continue
        else:
            if not view["impact_forward"]:
                continue
        if request.direction == "forward":
            if view["src_id"] != cur_id or view["dst_id"] == cur_id:
                continue
            other_id = view["dst_id"]
        else:
            if view["dst_id"] != cur_id or view["src_id"] == cur_id:
                continue
            other_id = view["src_id"]
        candidates.append((view, other_id, direction_label))
    candidates.sort(key=lambda item: _edge_sort_key(item[0], item[1]))
    deduped: list[tuple[Mapping[str, Any], str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for view, other_id, label in candidates:
        key = (view["src_id"], view["dst_id"], view["rel_type"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append((view, other_id, label))
    return deduped


def _reconstruct_path(
    node_summaries: Mapping[str, dict[str, Any]],
    parents: Mapping[str, tuple[str, Mapping[str, Any], str] | None],
    start_id: str,
    target_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    node_ids: list[str] = []
    edges: list[dict[str, Any]] = []
    current = target_id
    while parents[current] is not None:
        parent_id, view, direction = parents[current]
        node_ids.append(current)
        edges.append(edge_to_dict(view, direction_from_focus=direction))
        current = parent_id
    node_ids.append(start_id)
    node_ids.reverse()
    edges.reverse()
    return [node_summaries[node_id] for node_id in node_ids], edges


def compute_impact_core(
    request: GraphImpactRequest,
    get_node: Callable[[str], dict[str, Any] | None],
    get_degree: Callable[[str], int],
    get_edges: Callable[[str], Sequence[Mapping[str, Any]]],
    get_traversal_degree: Callable[[str], int] | None = None,
) -> dict[str, Any]:
    """Run bounded impact or shortest-path traversal through injected accessors.

    ``get_edges`` returns raw normalized edge views incident to the node in the
    traversal's indexed direction (outgoing for ``forward``, incoming for
    ``reverse``); the core applies direction flags, dedup, ordering and caps.
    """
    if not isinstance(request, GraphImpactRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphImpactRequest"
        )
    start_node = get_node(request.node_id)
    target_node = (
        get_node(request.target_node_id)
        if request.target_node_id is not None
        else None
    )
    missing: list[str] = []
    if start_node is None:
        missing.append(request.node_id)
    if (
        request.target_node_id is not None
        and target_node is None
        and request.target_node_id not in missing
    ):
        missing.append(request.target_node_id)
    if missing:
        return {
            "status": "not_found",
            "missing_node_ids": missing,
            "rebuild_hint": REBUILD_HINT,
        }
    assert start_node is not None
    start_summary = dict(start_node)
    degree_cache: dict[str, int] = {}
    traversal_degree_cache: dict[str, int] = {}
    traversal_getter = (
        get_traversal_degree if get_traversal_degree is not None else get_degree
    )
    node_cache: dict[str, dict[str, Any] | None] = {
        request.node_id: start_summary
    }
    if request.target_node_id is not None:
        assert target_node is not None
        node_cache[request.target_node_id] = dict(target_node)

    def cached_node(node_id: str) -> dict[str, Any] | None:
        if node_id not in node_cache:
            node_cache[node_id] = get_node(node_id)
        return node_cache[node_id]

    def cached_degree(node_id: str) -> int:
        if node_id not in degree_cache:
            degree_cache[node_id] = get_degree(node_id)
        return degree_cache[node_id]

    def cached_traversal_degree(node_id: str) -> int:
        if node_id not in traversal_degree_cache:
            traversal_degree_cache[node_id] = traversal_getter(node_id)
        return traversal_degree_cache[node_id]

    if request.target_node_id is not None:
        target_summary = dict(target_node or {})
        if request.node_id == request.target_node_id:
            return {
                "status": "ok",
                "mode": "shortest_path",
                "direction": request.direction,
                "start_node": start_summary,
                "target_node": target_summary,
                "path_found": True,
                "hop_count": 0,
                "path_nodes": [start_summary],
                "path_edges": [],
                "hub_skipped": [],
                "truncated": False,
                "edges_examined": 0,
            }
        parents: dict[str, tuple[str, Mapping[str, Any], str] | None] = {
            request.node_id: None
        }
        discovered = {request.node_id}
        hub_skipped: set[str] = set()
        queue: deque[tuple[str, int]] = deque([(request.node_id, 0)])
        edges_examined = 0
        truncated = False
        exhausted = False
        found = False
        while queue and not exhausted and not found:
            cur_id, depth = queue.popleft()
            if depth >= request.max_depth:
                continue
            candidates = _filter_bfs_candidates(
                get_edges(cur_id), cur_id, request, shortest=True
            )
            if len(candidates) > MAX_PER_NODE_FANOUT:
                truncated = True
                candidates = candidates[:MAX_PER_NODE_FANOUT]
            for view, other_id, direction_label in candidates:
                if edges_examined >= MAX_EXAMINED_EDGES:
                    truncated = True
                    exhausted = True
                    break
                edges_examined += 1
                neighbor = cached_node(other_id)
                if neighbor is None:
                    continue
                if other_id == request.target_node_id:
                    parents[other_id] = (cur_id, view, direction_label)
                    found = True
                    break
                if other_id in discovered:
                    continue
                if not neighbor["active"] and not request.include_inactive:
                    discovered.add(other_id)
                    continue
                if not request.allow_hubs and is_hub_node(
                    neighbor["kind"], cached_traversal_degree(other_id)
                ):
                    discovered.add(other_id)
                    hub_skipped.add(other_id)
                    continue
                discovered.add(other_id)
                parents[other_id] = (cur_id, view, direction_label)
                queue.append((other_id, depth + 1))
        sorted_hubs = sorted(hub_skipped)
        if not found:
            return {
                "status": "no_matching_evidence",
                "mode": "shortest_path",
                "direction": request.direction,
                "start_node": start_summary,
                "target_node": target_summary,
                "path_found": False,
                "hop_count": None,
                "path_nodes": [],
                "path_edges": [],
                "hub_skipped": sorted_hubs,
                "truncated": truncated,
                "edges_examined": edges_examined,
            }
        known_summaries = {
            node_id: summary
            for node_id, summary in node_cache.items()
            if summary is not None
        }
        path_nodes, path_edges = _reconstruct_path(
            known_summaries,
            parents,
            request.node_id,
            request.target_node_id,
        )
        return {
            "status": "ok",
            "mode": "shortest_path",
            "direction": request.direction,
            "start_node": start_summary,
            "target_node": target_summary,
            "path_found": True,
            "hop_count": len(path_edges),
            "path_nodes": path_nodes,
            "path_edges": path_edges,
            "hub_skipped": sorted_hubs,
            "truncated": truncated,
            "edges_examined": edges_examined,
        }

    impacted_nodes: list[dict[str, Any]] = []
    counts_by_kind: dict[str, int] = {}
    traversed_edges: list[dict[str, Any]] = []
    hub_skipped_set: set[str] = set()
    discovered = {request.node_id}
    queue = deque([(request.node_id, 0)])
    edges_examined = 0
    nodes_omitted = 0
    truncated = False
    exhausted = False
    while queue and not exhausted:
        cur_id, depth = queue.popleft()
        if depth >= request.max_depth:
            continue
        candidates = _filter_bfs_candidates(
            get_edges(cur_id), cur_id, request, shortest=False
        )
        if len(candidates) > MAX_PER_NODE_FANOUT:
            truncated = True
            candidates = candidates[:MAX_PER_NODE_FANOUT]
        for view, other_id, direction_label in candidates:
            if edges_examined >= MAX_EXAMINED_EDGES:
                truncated = True
                exhausted = True
                break
            edges_examined += 1
            if other_id in discovered:
                continue
            neighbor = cached_node(other_id)
            if neighbor is None:
                continue
            if not neighbor["active"] and not request.include_inactive:
                discovered.add(other_id)
                continue
            discovered.add(other_id)
            new_depth = depth + 1
            neighbor_degree = cached_degree(other_id)
            neighbor_traversal_degree = cached_traversal_degree(other_id)
            hub = is_hub_node(neighbor["kind"], neighbor_traversal_degree)
            hub_blocked = (
                hub
                and not request.allow_hubs
                and new_depth < request.max_depth
            )
            if len(impacted_nodes) < request.max_nodes:
                if hub_blocked:
                    hub_skipped_set.add(other_id)
                traversed_edges.append(
                    edge_to_dict(view, direction_from_focus=direction_label)
                )
                impacted_nodes.append(
                    {
                        **neighbor,
                        "degree": neighbor_degree,
                        "traversal_degree": neighbor_traversal_degree,
                        "depth": new_depth,
                        "hub": hub,
                        "via_rel_type": view["rel_type"],
                        "via_confidence": view["confidence"],
                        "via_evidence_ref": view["evidence_ref"],
                    }
                )
                counts_by_kind[neighbor["kind"]] = (
                    counts_by_kind.get(neighbor["kind"], 0) + 1
                )
                if not hub_blocked and new_depth < request.max_depth:
                    queue.append((other_id, new_depth))
            else:
                nodes_omitted += 1
                truncated = True
    return {
        "status": "ok" if impacted_nodes else "no_matching_evidence",
        "mode": "impact",
        "direction": request.direction,
        "start_node": start_summary,
        "max_depth": request.max_depth,
        "max_nodes": request.max_nodes,
        "impacted_nodes": impacted_nodes,
        "counts_by_kind": dict(sorted(counts_by_kind.items())),
        "traversed_edges": traversed_edges,
        "hub_skipped": sorted(hub_skipped_set),
        "truncated": truncated,
        "nodes_omitted": nodes_omitted,
        "edges_examined": edges_examined,
    }


def compute_impact(
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge],
    request: GraphImpactRequest,
) -> dict[str, Any]:
    """Compute bounded directed impact or shortest path in memory."""
    if not isinstance(request, GraphImpactRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphImpactRequest"
        )
    node_summaries = {
        node.node_id: node_to_summary(node) for node in nodes
    }
    edge_views = [normalize_edge(edge) for edge in edges]
    outgoing: dict[str, list[Mapping[str, Any]]] = {}
    incoming: dict[str, list[Mapping[str, Any]]] = {}
    degrees: dict[str, int] = {}
    traversal_degrees: dict[str, int] = {}
    for view in edge_views:
        src_id = view["src_id"]
        dst_id = view["dst_id"]
        outgoing.setdefault(src_id, []).append(view)
        incoming.setdefault(dst_id, []).append(view)
        degrees[src_id] = degrees.get(src_id, 0) + 1
        if dst_id != src_id:
            degrees[dst_id] = degrees.get(dst_id, 0) + 1
        if view["rel_type"] not in NON_TRAVERSABLE_HUB_REL_TYPES:
            traversal_degrees[src_id] = traversal_degrees.get(src_id, 0) + 1
            if dst_id != src_id:
                traversal_degrees[dst_id] = (
                    traversal_degrees.get(dst_id, 0) + 1
                )

    def get_edges(node_id: str) -> Sequence[Mapping[str, Any]]:
        if request.direction == "forward":
            return outgoing.get(node_id, ())
        return incoming.get(node_id, ())

    return compute_impact_core(
        request,
        node_summaries.get,
        lambda node_id: degrees.get(node_id, 0),
        get_edges,
        lambda node_id: traversal_degrees.get(node_id, 0),
    )
