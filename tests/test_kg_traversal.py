"""Tests for the pure Knowledge Graph traversal domain and SQLite parity."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from innova_reader import kg_model, kg_sqlite, kg_traversal
from innova_reader.kg_model import (
    GraphEdge,
    GraphNode,
    KnowledgeGraphValidationError,
    build_snapshot_metadata,
    compute_source_hash,
)

BUILT_AT = "2026-12-15T12:00:00+00:00"


def make_node(
    node_id: str,
    kind: str = "form",
    *,
    name: str | None = None,
    code: str | None = None,
    subsystem: str = "cosecha",
    tier: str = "core",
    active: bool = True,
    attributes: dict | None = None,
    source_table: str = "dbo.base_guiitems",
) -> GraphNode:
    return GraphNode(
        node_id,
        kind,
        subsystem,
        name if name is not None else f"Node {node_id}",
        source_table,
        code=code,
        tier=tier,
        active=active,
        attributes=attributes,
    )


def make_edge(
    src_id: str,
    dst_id: str,
    rel_type: str = "reads",
    *,
    confidence: str = "explicit_fk",
    edge_class: str = "dependency",
    evidence_ref: str | None = None,
    impact_reverse: bool = False,
    impact_forward: bool = False,
    path_allowed: bool = True,
) -> GraphEdge:
    return GraphEdge(
        src_id,
        dst_id,
        rel_type,
        confidence,
        edge_class,
        evidence_ref or f"ev_{src_id}_{dst_id}_{rel_type}".replace(":", "_").replace(".", "_"),
        impact_reverse=impact_reverse,
        impact_forward=impact_forward,
        path_allowed=path_allowed,
    )


def publish_graph(
    directory: Path,
    nodes: tuple[GraphNode, ...],
    edges: tuple[GraphEdge, ...],
    *,
    manifest: bool = False,
):
    nodes = tuple(sorted(nodes, key=lambda node: node.node_id))
    edges = tuple(sorted(edges, key=lambda edge: edge.evidence_ref))
    source_hash = compute_source_hash(
        {
            "nodes": [node.node_id for node in nodes],
            "edges": [edge.evidence_ref for edge in edges],
        }
    )
    snapshot = build_snapshot_metadata(
        nodes,
        edges,
        built_at=BUILT_AT,
        source_hash=source_hash,
        pillars=("core",),
        demo=False,
    )
    if manifest:
        generation, pointer = kg_sqlite.publish_generation(
            directory, snapshot, nodes, edges
        )
        return snapshot, generation, pointer
    target = directory / "direct.sqlite"
    kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    return snapshot, target, target


SNAPSHOT_KEYS = (
    "snapshot_id",
    "schema_version",
    "builder_version",
    "built_at",
    "source_hash",
    "demo",
)


def strip_snapshot(payload: dict) -> dict:
    return {
        key: value
        for key, value in payload.items()
        if key not in SNAPSHOT_KEYS
    }


def assert_sqlite_snapshot_context(payload: dict, snapshot) -> None:
    assert payload["snapshot_id"] == 1
    assert payload["schema_version"] == snapshot.schema_version
    assert payload["builder_version"] == snapshot.builder_version
    assert payload["built_at"] == snapshot.built_at
    assert payload["source_hash"] == snapshot.source_hash
    assert payload["demo"] is False


def test_traversal_constants_and_request_defaults():
    assert kg_traversal.NEIGHBOR_DIRECTIONS == ("out", "in", "both")
    assert kg_traversal.IMPACT_DIRECTIONS == ("reverse", "forward")
    assert kg_traversal.DEFAULT_MAX_EDGES == 50
    assert kg_traversal.MAX_NEIGHBOR_EDGES == 200
    assert kg_traversal.DEFAULT_IMPACT_DEPTH == 2
    assert kg_traversal.MAX_IMPACT_DEPTH == 4
    assert kg_traversal.DEFAULT_IMPACT_NODES == 100
    assert kg_traversal.MAX_IMPACT_NODES == 200
    assert kg_traversal.MAX_PER_NODE_FANOUT == 100
    assert kg_traversal.MAX_EXAMINED_EDGES == 5000
    assert kg_traversal.MAX_REL_TYPES == 20
    assert kg_traversal.CONFIDENCE_RANK == {
        "explicit_fk": 0,
        "config_join": 1,
        "static_parse": 2,
    }
    assert kg_traversal.EDGE_CLASS_PRIORITY == {
        "dependency": 0,
        "data_flow": 1,
        "hierarchy": 2,
        "reference": 3,
        "membership": 4,
    }
    assert "rebuild" in kg_traversal.REBUILD_HINT.lower()

    neighbors = kg_traversal.parse_neighbors_request(node_id="form:1")
    assert neighbors == kg_traversal.GraphNeighborsRequest(
        node_id="form:1",
        direction="both",
        rel_types=(),
        include_inactive=False,
        max_edges=50,
    )
    impact = kg_traversal.parse_impact_request(node_id="form:1")
    assert impact == kg_traversal.GraphImpactRequest(
        node_id="form:1",
        direction="reverse",
        target_node_id=None,
        max_depth=2,
        max_nodes=100,
        rel_types=(),
        allow_hubs=False,
        include_inactive=False,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"node_id": "bad node"},
        {"node_id": ""},
        {"node_id": "form:"},
        {"node_id": ":"},
        {"node_id": "form:1", "direction": "sideways"},
        {"node_id": "form:1", "direction": None},
        {"node_id": "form:1", "rel_types": "reads"},
        {"node_id": "form:1", "rel_types": b"reads"},
        {"node_id": "form:1", "rel_types": 5},
        {"node_id": "form:1", "rel_types": [""]},
        {"node_id": "form:1", "rel_types": ["1bad"]},
        {"node_id": "form:1", "rel_types": ["bad-name"]},
        {"node_id": "form:1", "rel_types": [f"rel_{i}" for i in range(21)]},
        {"node_id": "form:1", "include_inactive": 1},
        {"node_id": "form:1", "include_inactive": "yes"},
        {"node_id": "form:1", "max_edges": True},
        {"node_id": "form:1", "max_edges": 0},
        {"node_id": "form:1", "max_edges": 201},
        {"node_id": "form:1", "max_edges": "50"},
    ],
)
def test_parse_neighbors_request_rejects_invalid_values(kwargs):
    with pytest.raises(KnowledgeGraphValidationError):
        kg_traversal.parse_neighbors_request(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"node_id": "bad node"},
        {"node_id": "form:1", "target_node_id": "bad target"},
        {"node_id": "form:1", "direction": "both"},
        {"node_id": "form:1", "direction": "out"},
        {"node_id": "form:1", "direction": None},
        {"node_id": "form:1", "max_depth": True},
        {"node_id": "form:1", "max_depth": 0},
        {"node_id": "form:1", "max_depth": 5},
        {"node_id": "form:1", "max_depth": "2"},
        {"node_id": "form:1", "max_nodes": True},
        {"node_id": "form:1", "max_nodes": 0},
        {"node_id": "form:1", "max_nodes": 201},
        {"node_id": "form:1", "max_nodes": "100"},
        {"node_id": "form:1", "allow_hubs": 1},
        {"node_id": "form:1", "allow_hubs": "yes"},
        {"node_id": "form:1", "include_inactive": 0},
        {"node_id": "form:1", "rel_types": "reads"},
        {"node_id": "form:1", "rel_types": ["bad rel"]},
        {"node_id": "form:1", "rel_types": [f"rel_{i}" for i in range(21)]},
    ],
)
def test_parse_impact_request_rejects_invalid_values(kwargs):
    with pytest.raises(KnowledgeGraphValidationError):
        kg_traversal.parse_impact_request(**kwargs)


def test_parse_rel_types_deduplicates_preserving_order():
    parsed = kg_traversal.parse_neighbors_request(
        node_id="form:1", rel_types=["reads", "opens", "reads"]
    )

    assert parsed.rel_types == ("reads", "opens")


def test_is_hub_node_and_edge_to_dict_contract():
    assert kg_traversal.is_hub_node("department", 1) is True
    assert kg_traversal.is_hub_node("application", 1) is True
    assert kg_traversal.is_hub_node("assembly", 1) is True
    assert kg_traversal.is_hub_node("form", 49) is False
    assert kg_traversal.is_hub_node("form", 50) is True
    assert kg_traversal.is_hub_node("form", 1, degree_threshold=1) is True

    edge = make_edge(
        "form:1",
        "form:1",
        "self_ref",
        impact_reverse=True,
        path_allowed=False,
    )
    payload = kg_traversal.edge_to_dict(
        edge, direction_from_focus="self", evidence_count=2
    )
    assert payload == {
        "src_id": "form:1",
        "dst_id": "form:1",
        "rel_type": "self_ref",
        "confidence": "explicit_fk",
        "edge_class": "dependency",
        "impact_reverse": True,
        "impact_forward": False,
        "path_allowed": False,
        "evidence_ref": edge.evidence_ref,
        "self_loop": True,
        "direction": "self",
        "evidence_count": 2,
    }
    plain = kg_traversal.edge_to_dict(edge)
    assert "direction" not in plain
    assert "evidence_count" not in plain


def neighbors_graph():
    nodes = (
        make_node("form:focus", "form", name="Focus"),
        make_node("form:b", "form", name="B"),
        make_node("menu:m", "menu_node", name="Menu"),
        make_node("form:inactive", "form", name="Inactive", active=False),
        make_node("form:other", "form", name="Other"),
    )
    edges = (
        make_edge(
            "form:focus",
            "form:b",
            "reads",
            confidence="static_parse",
            edge_class="dependency",
            evidence_ref="ev_out_b_2",
        ),
        make_edge(
            "form:focus",
            "form:b",
            "reads",
            confidence="explicit_fk",
            edge_class="reference",
            evidence_ref="ev_out_b_1",
        ),
        make_edge(
            "menu:m",
            "form:focus",
            "opens",
            confidence="config_join",
            edge_class="hierarchy",
            evidence_ref="ev_in_m",
        ),
        make_edge(
            "form:focus",
            "form:focus",
            "self_ref",
            confidence="explicit_fk",
            edge_class="membership",
            evidence_ref="ev_self",
        ),
        make_edge(
            "form:focus",
            "form:inactive",
            "references",
            confidence="explicit_fk",
            edge_class="reference",
            evidence_ref="ev_inactive",
        ),
        make_edge(
            "form:focus",
            "form:other",
            "references",
            confidence="config_join",
            edge_class="data_flow",
            evidence_ref="ev_other",
        ),
    )
    return nodes, edges


def test_compute_neighbors_directions_dedup_self_loop_and_ordering():
    nodes, edges = neighbors_graph()

    both = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(
            node_id="form:focus", include_inactive=True
        ),
    )
    assert both["status"] == "ok"
    assert both["node"]["node_id"] == "form:focus"
    assert both["node"]["degree"] == 6
    assert both["node"]["hub"] is False
    assert both["total_edges"] == 5
    assert both["truncated"] is False
    by_rel = [(edge["src_id"], edge["dst_id"], edge["rel_type"]) for edge in both["edges"]]
    assert by_rel == [
        ("form:focus", "form:b", "reads"),
        ("form:focus", "form:other", "references"),
        ("menu:m", "form:focus", "opens"),
        ("form:focus", "form:inactive", "references"),
        ("form:focus", "form:focus", "self_ref"),
    ]
    by_dst = {edge["dst_id"]: edge for edge in both["edges"] if edge["dst_id"] != "form:focus"}
    # Multi-edge dedup keeps deterministic first and records evidence_count.
    assert by_dst["form:b"]["evidence_count"] == 2
    assert by_dst["form:b"]["evidence_ref"] == "ev_out_b_2"
    assert by_dst["form:b"]["confidence"] == "static_parse"
    assert by_dst["form:b"]["edge_class"] == "dependency"
    self_edges = [
        edge for edge in both["edges"] if edge["src_id"] == edge["dst_id"]
    ]
    assert len(self_edges) == 1
    assert self_edges[0]["self_loop"] is True
    assert self_edges[0]["direction"] == "self"
    assert [n["node_id"] for n in both["neighbors"]] == [
        "form:b",
        "form:focus",
        "form:inactive",
        "form:other",
        "menu:m",
    ]

    out = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="form:focus", direction="out"),
    )
    assert {edge["dst_id"] for edge in out["edges"]} == {
        "form:b",
        "form:other",
        "form:focus",
    }
    assert all(edge["direction"] in {"out", "self"} for edge in out["edges"])

    incoming = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="form:focus", direction="in"),
    )
    assert {edge["src_id"] for edge in incoming["edges"]} == {"menu:m", "form:focus"}
    assert all(edge["direction"] in {"in", "self"} for edge in incoming["edges"])


def test_compute_neighbors_inactive_rel_types_max_edges_and_not_found():
    nodes, edges = neighbors_graph()

    without_inactive = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="form:focus"),
    )
    assert "form:inactive" not in [
        n["node_id"] for n in without_inactive["neighbors"]
    ]

    with_inactive = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(
            node_id="form:focus", include_inactive=True
        ),
    )
    assert "form:inactive" in [n["node_id"] for n in with_inactive["neighbors"]]
    assert with_inactive["node"]["active"] is True

    filtered = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(
            node_id="form:focus", rel_types=("opens", "reads")
        ),
    )
    assert [edge["rel_type"] for edge in filtered["edges"]] == ["reads", "opens"]
    assert filtered["total_edges"] == 2

    capped = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="form:focus", max_edges=2),
    )
    assert capped["status"] == "ok"
    assert len(capped["edges"]) == 2
    assert capped["total_edges"] == 4
    assert capped["truncated"] is True

    missing = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="form:missing"),
    )
    assert missing == {
        "status": "not_found",
        "node": None,
        "edges": [],
        "neighbors": [],
        "total_edges": 0,
        "truncated": False,
        "rebuild_hint": kg_traversal.REBUILD_HINT,
    }

    inactive_nodes = (
        make_node("form:old", "form", active=False),
        make_node("form:x", "form"),
    )
    inactive_edges = (make_edge("form:old", "form:x", "reads"),)
    inactive_focus = kg_traversal.compute_neighbors(
        inactive_nodes,
        inactive_edges,
        kg_traversal.parse_neighbors_request(node_id="form:old"),
    )
    assert inactive_focus["status"] == "ok"
    assert inactive_focus["node"]["active"] is False


def test_compute_neighbors_marks_kind_and_degree_hubs():
    nodes = (
        make_node("department:1", "department"),
        make_node("form:a", "form"),
    )
    edges = (make_edge("department:1", "form:a", "contains"),)
    result = kg_traversal.compute_neighbors(
        nodes,
        edges,
        kg_traversal.parse_neighbors_request(node_id="department:1"),
    )
    assert result["node"]["hub"] is True

    high_degree_nodes = [make_node("form:hub", "form")] + [
        make_node(f"form:leaf{i}", "form") for i in range(49)
    ]
    high_degree_edges = [
        make_edge("form:hub", f"form:leaf{i}", "reads") for i in range(49)
    ]
    high_degree = kg_traversal.compute_neighbors(
        high_degree_nodes,
        high_degree_edges,
        kg_traversal.parse_neighbors_request(node_id="form:hub"),
    )
    assert high_degree["node"]["degree"] == 49
    assert high_degree["node"]["hub"] is False
    extra_edges = high_degree_edges + [make_edge("form:leaf0", "form:hub", "reads")]
    at_threshold = kg_traversal.compute_neighbors(
        high_degree_nodes,
        extra_edges,
        kg_traversal.parse_neighbors_request(node_id="form:hub"),
    )
    assert at_threshold["node"]["degree"] == 50
    assert at_threshold["node"]["hub"] is True


def test_compute_impact_reverse_forward_cycle_and_self_loop():
    nodes = (
        make_node("table:t", "table"),
        make_node("form:b", "form"),
        make_node("form:c", "form"),
        make_node("form:leaf", "form"),
    )
    edges = (
        make_edge(
            "form:b", "table:t", "reads", impact_reverse=True
        ),
        make_edge(
            "form:c", "form:b", "uses", impact_reverse=True
        ),
        make_edge(
            "form:b", "form:c", "cycles", impact_reverse=True
        ),
        make_edge(
            "form:b", "form:b", "self_ref", impact_reverse=True, impact_forward=True
        ),
        make_edge(
            "form:b", "form:leaf", "writes", impact_forward=True
        ),
        make_edge(
            "form:leaf", "form:c", "no_impact"
        ),
    )

    reverse = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t", direction="reverse", max_depth=3
        ),
    )
    assert reverse["status"] == "ok"
    assert reverse["mode"] == "impact"
    assert reverse["direction"] == "reverse"
    assert reverse["start_node"]["node_id"] == "table:t"
    assert [item["node_id"] for item in reverse["impacted_nodes"]] == [
        "form:b",
        "form:c",
    ]
    assert [item["depth"] for item in reverse["impacted_nodes"]] == [1, 2]
    first = reverse["impacted_nodes"][0]
    assert first["via_rel_type"] == "reads"
    assert first["via_confidence"] == "explicit_fk"
    assert first["via_evidence_ref"] == "ev_form_b_table_t_reads"
    assert first["hub"] is False
    assert reverse["hub_skipped"] == []
    assert reverse["nodes_omitted"] == 0
    assert reverse["truncated"] is False
    assert reverse["counts_by_kind"] == {"form": 2}
    assert all(edge["self_loop"] is False for edge in reverse["traversed_edges"])

    forward = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:b", direction="forward", max_depth=1
        ),
    )
    assert [item["node_id"] for item in forward["impacted_nodes"]] == [
        "form:leaf"
    ]
    assert forward["impacted_nodes"][0]["via_rel_type"] == "writes"
    assert "table:t" not in [
        item["node_id"] for item in forward["impacted_nodes"]
    ]


def test_compute_impact_hub_gating_for_kind_and_degree():
    nodes = (
        make_node("table:start", "table"),
        make_node("department:1", "department"),
        make_node("form:upstream", "form"),
    )
    edges = (
        make_edge(
            "department:1", "table:start", "contains", impact_reverse=True
        ),
        make_edge(
            "form:upstream", "department:1", "uses", impact_reverse=True
        ),
    )
    blocked = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:start", direction="reverse", max_depth=3
        ),
    )
    assert [item["node_id"] for item in blocked["impacted_nodes"]] == [
        "department:1"
    ]
    assert blocked["impacted_nodes"][0]["hub"] is True
    assert blocked["impacted_nodes"][0]["depth"] == 1
    assert blocked["hub_skipped"] == ["department:1"]

    allowed = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:start",
            direction="reverse",
            max_depth=3,
            allow_hubs=True,
        ),
    )
    assert [item["node_id"] for item in allowed["impacted_nodes"]] == [
        "department:1",
        "form:upstream",
    ]
    assert allowed["hub_skipped"] == []

    star_nodes = (
        make_node("table:start", "table"),
        make_node("form:hub", "form"),
        make_node("form:upstream", "form"),
    ) + tuple(make_node(f"form:noise{i}", "form") for i in range(48))
    star_edges = (
        make_edge(
            "form:hub", "table:start", "reads", impact_reverse=True
        ),
        make_edge(
            "form:upstream", "form:hub", "uses", impact_reverse=True
        ),
    ) + tuple(
        make_edge(f"form:noise{i}", "form:hub", "noise")
        for i in range(48)
    )
    degree_blocked = kg_traversal.compute_impact(
        star_nodes,
        star_edges,
        kg_traversal.parse_impact_request(
            node_id="table:start", direction="reverse", max_depth=3
        ),
    )
    assert [item["node_id"] for item in degree_blocked["impacted_nodes"]] == [
        "form:hub"
    ]
    assert degree_blocked["impacted_nodes"][0]["hub"] is True
    assert degree_blocked["hub_skipped"] == ["form:hub"]

    start_hub_nodes = (
        make_node("application:1", "application"),
        make_node("form:a", "form"),
        make_node("form:b", "form"),
    )
    start_hub_edges = (
        make_edge(
            "form:a", "application:1", "uses", impact_reverse=True
        ),
        make_edge("form:b", "form:a", "uses", impact_reverse=True),
    )
    start_hub = kg_traversal.compute_impact(
        start_hub_nodes,
        start_hub_edges,
        kg_traversal.parse_impact_request(
            node_id="application:1", direction="reverse", max_depth=2
        ),
    )
    assert [item["node_id"] for item in start_hub["impacted_nodes"]] == [
        "form:a",
        "form:b",
    ]
    assert start_hub["hub_skipped"] == []


def test_compute_impact_inactive_depth_nodes_cap_and_fanout_cap():
    nodes = (
        make_node("form:a", "form"),
        make_node("form:b", "form"),
        make_node("form:old", "form", active=False),
        make_node("table:t", "table"),
    )
    edges = (
        make_edge("form:a", "table:t", "reads", impact_reverse=True),
        make_edge("form:b", "form:a", "uses", impact_reverse=True),
        make_edge("form:old", "form:a", "uses", impact_reverse=True),
    )
    default_depth = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t", direction="reverse", max_depth=1
        ),
    )
    assert [item["node_id"] for item in default_depth["impacted_nodes"]] == [
        "form:a"
    ]

    depth_two = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t", direction="reverse", max_depth=2
        ),
    )
    assert [item["node_id"] for item in depth_two["impacted_nodes"]] == [
        "form:a",
        "form:b",
    ]

    with_inactive = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t",
            direction="reverse",
            max_depth=2,
            include_inactive=True,
        ),
    )
    assert [item["node_id"] for item in with_inactive["impacted_nodes"]] == [
        "form:a",
        "form:b",
        "form:old",
    ]

    capped = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t",
            direction="reverse",
            max_depth=2,
            max_nodes=1,
        ),
    )
    assert [item["node_id"] for item in capped["impacted_nodes"]] == ["form:a"]
    assert capped["nodes_omitted"] == 1
    assert capped["truncated"] is True
    assert capped["counts_by_kind"] == {"form": 1}

    fanout_nodes = (
        (make_node("form:focus", "form"),)
        + tuple(make_node(f"form:leaf{i:03d}", "form") for i in range(105))
    )
    fanout_edges = tuple(
        make_edge(
            "form:focus",
            f"form:leaf{i:03d}",
            "reads",
            impact_forward=True,
            evidence_ref=f"ev_leaf_{i:03d}",
        )
        for i in range(105)
    )
    fanout = kg_traversal.compute_impact(
        fanout_nodes,
        fanout_edges,
        kg_traversal.parse_impact_request(
            node_id="form:focus", direction="forward", max_depth=1, max_nodes=200
        ),
    )
    assert len(fanout["impacted_nodes"]) == 100
    assert fanout["truncated"] is True
    assert fanout["edges_examined"] == 100


def test_compute_impact_bounds_traversed_edges_and_expansion_at_max_nodes():
    nodes = (
        make_node("table:t", "table"),
        make_node("form:a", "form"),
        make_node("form:b", "form"),
        make_node("form:c", "form"),
        make_node("form:deep", "form"),
    )
    edges = (
        make_edge("form:a", "table:t", "reads", impact_reverse=True),
        make_edge("form:b", "table:t", "reads", impact_reverse=True),
        make_edge("form:c", "table:t", "reads", impact_reverse=True),
        make_edge("form:deep", "form:b", "uses", impact_reverse=True),
    )
    capped = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t", direction="reverse", max_depth=3, max_nodes=1
        ),
    )
    assert [item["node_id"] for item in capped["impacted_nodes"]] == ["form:a"]
    assert len(capped["traversed_edges"]) == 1
    assert capped["nodes_omitted"] == 2
    assert capped["truncated"] is True
    assert all(
        edge["src_id"] != "form:deep" for edge in capped["traversed_edges"]
    )


def test_compute_impact_shortest_path_modes():
    nodes = (
        make_node("menu_node:1", "menu_node"),
        make_node("form:1", "form"),
        make_node("table:t", "table"),
        make_node("form:a", "form"),
        make_node("form:b", "form"),
        make_node("department:1", "department"),
        make_node("form:target", "form"),
        make_node("form:inactive", "form", active=False),
        make_node("table:target2", "table"),
    )
    edges = (
        make_edge("menu_node:1", "form:1", "opens"),
        make_edge("form:1", "table:t", "reads"),
        make_edge("form:a", "table:t", "reads"),
        make_edge("form:b", "table:t", "reads"),
        make_edge("form:a", "department:1", "uses"),
        make_edge("department:1", "form:target", "uses"),
        make_edge("form:a", "form:inactive", "uses"),
        make_edge("form:inactive", "table:target2", "uses"),
        make_edge("menu_node:1", "table:blocked", "direct"),
    )

    zero = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:1", target_node_id="form:1"
        ),
    )
    assert zero["status"] == "ok"
    assert zero["mode"] == "shortest_path"
    assert zero["path_found"] is True
    assert zero["hop_count"] == 0
    assert [node["node_id"] for node in zero["path_nodes"]] == ["form:1"]
    assert zero["path_edges"] == []
    assert zero["edges_examined"] == 0
    assert zero["hub_skipped"] == []
    assert zero["truncated"] is False

    forward = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="menu_node:1",
            target_node_id="table:t",
            direction="forward",
            max_depth=3,
        ),
    )
    assert forward["status"] == "ok"
    assert forward["path_found"] is True
    assert forward["hop_count"] == 2
    assert [node["node_id"] for node in forward["path_nodes"]] == [
        "menu_node:1",
        "form:1",
        "table:t",
    ]
    assert [(edge["src_id"], edge["dst_id"]) for edge in forward["path_edges"]] == [
        ("menu_node:1", "form:1"),
        ("form:1", "table:t"),
    ]
    assert forward["target_node"]["node_id"] == "table:t"

    reverse = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="table:t",
            target_node_id="menu_node:1",
            direction="reverse",
            max_depth=3,
        ),
    )
    assert reverse["path_found"] is True
    assert reverse["hop_count"] == 2
    assert [node["node_id"] for node in reverse["path_nodes"]] == [
        "table:t",
        "form:1",
        "menu_node:1",
    ]

    undirected = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="form:b",
            direction="forward",
            max_depth=3,
        ),
    )
    assert undirected["status"] == "no_matching_evidence"
    assert undirected["path_found"] is False
    assert undirected["hop_count"] is None
    assert undirected["path_nodes"] == []
    assert undirected["path_edges"] == []

    blocked_by_hub = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="form:target",
            direction="forward",
            max_depth=3,
        ),
    )
    assert blocked_by_hub["status"] == "no_matching_evidence"
    assert blocked_by_hub["path_found"] is False
    assert blocked_by_hub["hub_skipped"] == ["department:1"]

    allowed_hub = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="form:target",
            direction="forward",
            max_depth=3,
            allow_hubs=True,
        ),
    )
    assert allowed_hub["path_found"] is True
    assert allowed_hub["hop_count"] == 2
    assert allowed_hub["hub_skipped"] == []

    inactive_blocked = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="table:target2",
            direction="forward",
            max_depth=3,
        ),
    )
    assert inactive_blocked["path_found"] is False

    inactive_allowed = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="table:target2",
            direction="forward",
            max_depth=3,
            include_inactive=True,
        ),
    )
    assert inactive_allowed["path_found"] is True
    assert inactive_allowed["path_nodes"][1]["active"] is False

    inactive_target = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:a",
            target_node_id="form:inactive",
            direction="forward",
            max_depth=2,
        ),
    )
    assert inactive_target["path_found"] is True
    assert inactive_target["target_node"]["active"] is False

    path_disallowed_nodes = (
        make_node("form:a", "form"),
        make_node("form:b", "form"),
    )
    path_disallowed_edges = (
        make_edge("form:a", "form:b", "reads", path_allowed=False),
    )
    disallowed = kg_traversal.compute_impact(
        path_disallowed_nodes,
        path_disallowed_edges,
        kg_traversal.parse_impact_request(
            node_id="form:a", target_node_id="form:b", direction="forward"
        ),
    )
    assert disallowed["path_found"] is False


def test_compute_impact_not_found_lists_missing_nodes():
    nodes = (make_node("form:a", "form"),)
    edges = ()
    missing_start = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(node_id="form:missing"),
    )
    assert missing_start["status"] == "not_found"
    assert missing_start["missing_node_ids"] == ["form:missing"]
    assert missing_start["rebuild_hint"] == kg_traversal.REBUILD_HINT

    missing_both = kg_traversal.compute_impact(
        nodes,
        edges,
        kg_traversal.parse_impact_request(
            node_id="form:missing", target_node_id="table:missing"
        ),
    )
    assert missing_both["status"] == "not_found"
    assert missing_both["missing_node_ids"] == [
        "form:missing",
        "table:missing",
    ]


def parity_graph():
    nodes = (
        make_node("table:t0", "table", name="T0"),
        make_node("form:a", "form", name="A"),
        make_node("form:b", "form", name="B"),
        make_node("form:inactive", "form", name="Inactive", active=False),
        make_node("department:1", "department", name="Hub"),
        make_node("form:up", "form", name="Up"),
        make_node("menu:m", "menu_node", name="Menu"),
    )
    edges = (
        make_edge(
            "form:a", "table:t0", "reads", impact_reverse=True
        ),
        make_edge(
            "form:b", "table:t0", "reads", impact_reverse=True
        ),
        make_edge(
            "form:b", "table:t0", "reads",
            evidence_ref="ev_b_t0_second",
            confidence="config_join",
        ),
        make_edge(
            "form:inactive", "table:t0", "reads", impact_reverse=True
        ),
        make_edge(
            "department:1", "table:t0", "contains", impact_reverse=True
        ),
        make_edge(
            "form:up", "department:1", "uses", impact_reverse=True
        ),
        make_edge(
            "menu:m", "form:a", "opens", path_allowed=True
        ),
        make_edge(
            "form:a", "form:b", "calls", path_allowed=True
        ),
        make_edge(
            "form:b", "form:a", "cycles", path_allowed=True
        ),
        make_edge(
            "form:a", "form:a", "self_ref", impact_forward=True
        ),
        make_edge(
            "form:a", "table:t0", "forward_read", impact_forward=True
        ),
    )
    return nodes, edges


def test_sqlite_neighbors_parity_direct_and_manifest(tmp_path):
    nodes, edges = parity_graph()
    scenarios = (
        {"node_id": "form:a"},
        {"node_id": "form:a", "direction": "out"},
        {"node_id": "form:a", "direction": "in"},
        {"node_id": "form:a", "include_inactive": True},
        {"node_id": "form:a", "rel_types": ["reads", "opens"]},
        {"node_id": "form:a", "max_edges": 2},
        {"node_id": "form:missing"},
    )
    for manifest in (False, True):
        case_dir = tmp_path / ("manifest dir #1" if manifest else "direct")
        case_dir.mkdir()
        snapshot, generation, target = publish_graph(
            case_dir, nodes, edges, manifest=manifest
        )
        before = generation.read_bytes()
        for kwargs in scenarios:
            request = kg_traversal.parse_neighbors_request(**kwargs)
            pure = kg_traversal.compute_neighbors(nodes, edges, request)
            stored = kg_sqlite.read_graph_neighbors(target, request)
            assert stored is not None
            assert_sqlite_snapshot_context(stored, snapshot)
            assert strip_snapshot(stored) == pure
        assert generation.read_bytes() == before
        blob = json.dumps(stored)
        assert str(case_dir) not in blob
        if manifest:
            assert generation.name not in blob


def test_sqlite_impact_parity_bloat_hub_and_caps(tmp_path):
    nodes, edges = parity_graph()
    scenarios = (
        {"node_id": "table:t0", "direction": "reverse", "max_depth": 3},
        {
            "node_id": "table:t0",
            "direction": "reverse",
            "max_depth": 3,
            "allow_hubs": True,
        },
        {
            "node_id": "table:t0",
            "direction": "reverse",
            "max_depth": 1,
            "include_inactive": True,
        },
        {
            "node_id": "table:t0",
            "direction": "reverse",
            "max_depth": 3,
            "max_nodes": 1,
        },
        {"node_id": "form:a", "direction": "forward", "max_depth": 2},
        {"node_id": "form:a", "direction": "forward", "rel_types": ["forward_read"]},
    )
    for manifest in (False, True):
        case_dir = tmp_path / ("manifest dir #2" if manifest else "direct")
        case_dir.mkdir()
        snapshot, generation, target = publish_graph(
            case_dir, nodes, edges, manifest=manifest
        )
        before = generation.read_bytes()
        for kwargs in scenarios:
            request = kg_traversal.parse_impact_request(**kwargs)
            pure = kg_traversal.compute_impact(nodes, edges, request)
            stored = kg_sqlite.read_graph_impact(target, request)
            assert stored is not None
            assert_sqlite_snapshot_context(stored, snapshot)
            assert strip_snapshot(stored) == pure
        assert generation.read_bytes() == before
        blob = json.dumps(stored)
        assert str(case_dir) not in blob


def test_sqlite_shortest_path_parity_and_missing_nodes(tmp_path):
    nodes, edges = parity_graph()
    scenarios = (
        {"node_id": "menu:m", "target_node_id": "table:t0", "direction": "forward", "max_depth": 4},
        {"node_id": "table:t0", "target_node_id": "menu:m", "direction": "reverse", "max_depth": 4},
        {"node_id": "menu:m", "target_node_id": "form:a", "direction": "forward", "max_depth": 2},
        {"node_id": "menu:m", "target_node_id": "menu:m", "direction": "forward"},
        {"node_id": "form:a", "target_node_id": "form:inactive", "direction": "forward"},
        {"node_id": "menu:m", "target_node_id": "form:missing", "direction": "forward"},
    )
    for manifest in (False, True):
        case_dir = tmp_path / ("manifest dir #3" if manifest else "direct")
        case_dir.mkdir()
        snapshot, generation, target = publish_graph(
            case_dir, nodes, edges, manifest=manifest
        )
        before = generation.read_bytes()
        for kwargs in scenarios:
            request = kg_traversal.parse_impact_request(**kwargs)
            pure = kg_traversal.compute_impact(nodes, edges, request)
            stored = kg_sqlite.read_graph_impact(target, request)
            assert stored is not None
            assert_sqlite_snapshot_context(stored, snapshot)
            assert strip_snapshot(stored) == pure
        assert generation.read_bytes() == before


def test_sqlite_traversal_missing_path_does_not_create_file(tmp_path):
    missing = tmp_path / "missing.sqlite"
    neighbors_request = kg_traversal.parse_neighbors_request(node_id="form:1")
    impact_request = kg_traversal.parse_impact_request(node_id="form:1")
    assert kg_sqlite.read_graph_neighbors(missing, neighbors_request) is None
    assert kg_sqlite.read_graph_impact(missing, impact_request) is None
    assert not missing.exists()
    assert list(tmp_path.iterdir()) == []
