"""Tests for the pure Knowledge Graph search domain and SQLite search."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from innova_reader import kg_build, kg_model, kg_query, kg_sqlite
from innova_reader.kg_model import (
    GraphEdge,
    GraphNode,
    KnowledgeGraphValidationError,
    SCHEMA_VERSION,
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


def publish_nodes(tmp_path: Path, nodes: tuple[GraphNode, ...]):
    nodes = tuple(sorted(nodes, key=lambda node: node.node_id))
    source_hash = compute_source_hash(
        {"nodes": [node.node_id for node in nodes], "edges": []}
    )
    snapshot = build_snapshot_metadata(
        nodes,
        (),
        built_at=BUILT_AT,
        source_hash=source_hash,
        pillars=("core",),
        demo=False,
    )
    generation, pointer = kg_sqlite.publish_generation(
        tmp_path, snapshot, nodes, ()
    )
    return snapshot, generation, pointer


def test_search_constants_and_request_defaults():
    assert kg_query.DEFAULT_SEARCH_PAGE_SIZE == 25
    assert kg_query.MAX_SEARCH_PAGE_SIZE == 100
    assert kg_query.MAX_QUERY_LENGTH == 128
    assert kg_query.MAX_QUERY_TOKENS == 12
    assert kg_query.TIER_RANK == {"core": 0, "layout": 1, "column": 2}

    request = kg_query.parse_search_request()

    assert request == kg_query.GraphSearchRequest(
        query=None,
        kind=None,
        subsystem=None,
        tier=None,
        active_only=True,
        page=1,
        page_size=25,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"query": "x" * 129},
        {"query": "bad\x00query"},
        {"query": "bad\nquery"},
        {"query": 123},
        {"kind": "unknown"},
        {"kind": ""},
        {"subsystem": ""},
        {"subsystem": "  "},
        {"subsystem": "bad subsystem"},
        {"subsystem": "x" * 65},
        {"subsystem": "bad\x00id"},
        {"tier": "gold"},
        {"active_only": 1},
        {"active_only": "yes"},
        {"page": True},
        {"page": 0},
        {"page": "1"},
        {"page_size": True},
        {"page_size": 0},
        {"page_size": 101},
        {"page_size": "25"},
    ],
)
def test_parse_search_request_rejects_invalid_values(kwargs):
    with pytest.raises(KnowledgeGraphValidationError):
        kg_query.parse_search_request(**kwargs)


def test_parse_search_request_normalizes_text_filters():
    request = kg_query.parse_search_request(
        query="  Guías de Despacho  ",
        kind="form",
        subsystem="  SAP_PACKING ",
        tier="core",
        active_only=False,
        page=2,
        page_size=100,
    )

    assert request.query == "Guías de Despacho"
    assert request.kind == "form"
    assert request.subsystem == "sap_packing"
    assert request.tier == "core"
    assert request.active_only is False
    assert request.page == 2
    assert request.page_size == 100

    blank = kg_query.parse_search_request(query="   \t  ")
    assert blank.query is None


def test_tokenize_search_query_handles_identifiers_diacritics_and_injection():
    assert kg_query.tokenize_search_query("dbo.proc_packs") == (
        "dbo",
        "proc",
        "packs",
    )
    assert kg_query.tokenize_search_query("M2400-P03-PACKING") == (
        "m2400",
        "p03",
        "packing",
    )
    assert kg_query.tokenize_search_query("Custom.Packing.Ipc.WsMessage") == (
        "custom",
        "packing",
        "ipc",
        "wsmessage",
    )
    assert kg_query.tokenize_search_query("Producción") == ("produccion",)
    assert kg_query.tokenize_search_query("Órdenes") == ("ordenes",)
    assert kg_query.tokenize_search_query("Guías") == ("guias",)
    assert kg_query.tokenize_search_query("niño") == ("nino",)
    assert kg_query.tokenize_search_query("***") == ()
    assert kg_query.tokenize_search_query("---") == ()
    assert kg_query.tokenize_search_query('OR NOT * : ^ ( ) " --') == (
        "or",
        "not",
    )
    assert kg_query.tokenize_search_query("alpha alpha beta") == (
        "alpha",
        "beta",
    )
    many = " ".join(f"token{index}" for index in range(20))
    assert len(kg_query.tokenize_search_query(many)) == 12


def test_build_fts5_match_expression_and_like_escaping():
    assert kg_query.build_fts5_match_expression(()) is None
    assert (
        kg_query.build_fts5_match_expression(("dbo", "proc", "packs"))
        == '"dbo" AND "proc" AND "packs"'
    )
    assert (
        kg_query.build_fts5_match_expression(('a"b',))
        == '"a""b"'
    )
    assert kg_query.escape_like_token("50%_a\\b") == "50\\%\\_a\\\\b"


def test_node_to_summary_projects_safe_fields_and_evidence_ref():
    node = make_node(
        "form:285",
        name="Guías de Despacho",
        code="TFrmDispatchNotes",
        attributes={"has_sql": True, "sql_table_count": 2},
    )

    summary = kg_query.node_to_summary(node)

    assert summary == {
        "node_id": "form:285",
        "kind": "form",
        "subsystem": "cosecha",
        "tier": "core",
        "active": True,
        "code": "TFrmDispatchNotes",
        "name": "Guías de Despacho",
        "source_table": "dbo.base_guiitems",
        "attributes": {"has_sql": True, "sql_table_count": 2},
        "incident_evidence_ref": "kg:form:285",
    }
    assert summary is not node.attributes


def test_search_graph_nodes_exact_matches_rank_first():
    nodes = (
        make_node(
            "form:285",
            name="Guías de Despacho",
            code="TFrmDispatchNotes",
        ),
        make_node(
            "form:999",
            name="form 285 duplicate",
            code="Other",
        ),
        make_node(
            "table:dbo.proc_packs",
            "table",
            name="dbo.proc_packs",
            code="dbo.proc_packs",
            subsystem="sap_packing",
            source_table="sys.tables",
        ),
        make_node(
            "layout:dbo.proc_packs",
            "layout",
            name="dbo proc packs layout",
            tier="layout",
            subsystem="sap_packing",
        ),
    )

    for query, expected_first in (
        ("form:285", "form:285"),
        ("TFrmDispatchNotes", "form:285"),
        ("dbo.proc_packs", "table:dbo.proc_packs"),
    ):
        result = kg_query.search_graph_nodes(
            nodes, kg_query.parse_search_request(query=query)
        )
        assert result["status"] == "ok"
        assert result["items"][0]["node_id"] == expected_first
        assert result["fts5_used"] is False


def test_search_graph_nodes_folds_diacritics_and_ignores_injection_syntax():
    nodes = (
        make_node("form:1", name="Producción", code="TFrmProduction"),
        make_node("form:2", name="Órdenes de Producción"),
        make_node("form:3", name="Guías de Despacho"),
        make_node("form:4", name="Niño"),
    )

    def ids(query):
        result = kg_query.search_graph_nodes(
            nodes, kg_query.parse_search_request(query=query)
        )
        return [item["node_id"] for item in result["items"]]

    assert "form:1" in ids("produccion")
    assert "form:1" in ids("Producción")
    assert "form:2" in ids("ordenes")
    assert "form:3" in ids("guias")
    assert "form:4" in ids("nino")

    injection = kg_query.search_graph_nodes(
        nodes,
        kg_query.parse_search_request(query='OR NOT * : ^ ( ) " --'),
    )
    assert injection["status"] == "no_matching_evidence"
    assert injection["items"] == []

    no_tokens = kg_query.search_graph_nodes(
        nodes, kg_query.parse_search_request(query="***")
    )
    assert no_tokens["status"] == "no_matching_evidence"
    assert no_tokens["items"] == []


def test_search_graph_nodes_tier_active_filters_and_pagination():
    nodes = (
        make_node("form:1", name="Shared alpha", tier="core", subsystem="A"),
        make_node(
            "layout:2",
            "layout",
            name="Shared beta",
            tier="layout",
            subsystem="a",
        ),
        make_node(
            "column:3",
            "column",
            name="Shared gamma",
            tier="column",
            subsystem="a",
        ),
        make_node(
            "form:4",
            name="Shared inactive",
            tier="core",
            active=False,
            subsystem="a",
        ),
    )

    all_matches = kg_query.search_graph_nodes(
        nodes,
        kg_query.parse_search_request(
            query="shared", active_only=False, page=1, page_size=2
        ),
    )
    assert [item["node_id"] for item in all_matches["items"]] == [
        "form:1",
        "form:4",
    ]
    assert all_matches["total_count"] == 4
    assert all_matches["has_more"] is True
    assert all_matches["page"] == 1
    assert all_matches["page_size"] == 2

    second_page = kg_query.search_graph_nodes(
        nodes,
        kg_query.parse_search_request(
            query="shared", active_only=False, page=2, page_size=2
        ),
    )
    assert [item["node_id"] for item in second_page["items"]] == [
        "layout:2",
        "column:3",
    ]
    assert second_page["has_more"] is False

    active_only = kg_query.search_graph_nodes(
        nodes, kg_query.parse_search_request(query="shared")
    )
    assert [item["node_id"] for item in active_only["items"]] == [
        "form:1",
        "layout:2",
        "column:3",
    ]

    filtered = kg_query.search_graph_nodes(
        nodes,
        kg_query.parse_search_request(
            query="shared", kind="form", subsystem="A", tier="core"
        ),
    )
    assert [item["node_id"] for item in filtered["items"]] == ["form:1"]


def test_sqlite_search_ranks_exact_first_and_returns_metadata(tmp_path):
    nodes = (
        make_node(
            "form:285",
            name="Guías de Despacho",
            code="TFrmDispatchNotes",
        ),
        make_node(
            "form:286",
            name="form 285 helper",
            code="TFrmHelper",
        ),
        make_node(
            "table:dbo.proc_packs",
            "table",
            name="dbo.proc_packs",
            code="dbo.proc_packs",
            subsystem="sap_packing",
            source_table="sys.tables",
        ),
        make_node(
            "layout:dbo.proc_packs",
            "layout",
            name="dbo proc packs layout",
            tier="layout",
            subsystem="sap_packing",
        ),
    )
    snapshot, generation, _ = publish_nodes(tmp_path, nodes)

    for query, expected_first in (
        ("form:285", "form:285"),
        ("TFrmDispatchNotes", "form:285"),
        ("dbo.proc_packs", "table:dbo.proc_packs"),
    ):
        result = kg_sqlite.search_graph(
            generation, kg_query.parse_search_request(query=query)
        )
        assert result is not None
        assert result["status"] == "ok"
        assert result["items"][0]["node_id"] == expected_first
        assert result["snapshot_id"] == 1
        assert result["schema_version"] == snapshot.schema_version
        assert result["builder_version"] == snapshot.builder_version
        assert result["built_at"] == snapshot.built_at
        assert result["source_hash"] == snapshot.source_hash
        assert result["demo"] is False
        assert result["page"] == 1
        assert result["page_size"] == 25
        assert result["fts5_used"] is kg_sqlite.fts5_supported()


def test_sqlite_search_diacritics_injection_and_no_tokens(tmp_path):
    nodes = (
        make_node("form:1", name="Producción", code="TFrmProd"),
        make_node("form:2", name="Órdenes de Producción"),
        make_node("form:3", name="Guías de Despacho"),
    )
    _, generation, _ = publish_nodes(tmp_path, nodes)

    for query, expected in (
        ("produccion", "form:1"),
        ("Producción", "form:1"),
        ("ordenes", "form:2"),
        ("guias", "form:3"),
    ):
        result = kg_sqlite.search_graph(
            generation, kg_query.parse_search_request(query=query)
        )
        assert result is not None
        assert expected in [item["node_id"] for item in result["items"]]

    injection = kg_sqlite.search_graph(
        generation,
        kg_query.parse_search_request(query='OR NOT * : ^ ( ) " --'),
    )
    assert injection is not None
    assert injection["status"] == "no_matching_evidence"
    assert injection["items"] == []

    no_tokens = kg_sqlite.search_graph(
        generation, kg_query.parse_search_request(query="***")
    )
    assert no_tokens is not None
    assert no_tokens["status"] == "no_matching_evidence"
    assert no_tokens["fts5_used"] is False


def test_sqlite_search_tiers_active_filters_and_pagination(tmp_path):
    nodes = (
        make_node("form:1", name="Shared alpha", tier="core", subsystem="A"),
        make_node(
            "layout:2",
            "layout",
            name="Shared beta",
            tier="layout",
            subsystem="a",
        ),
        make_node(
            "column:3",
            "column",
            name="Shared gamma",
            tier="column",
            subsystem="a",
        ),
        make_node(
            "form:4",
            name="Shared inactive",
            tier="core",
            active=False,
            subsystem="a",
        ),
    )
    _, generation, _ = publish_nodes(tmp_path, nodes)

    first = kg_sqlite.search_graph(
        generation,
        kg_query.parse_search_request(
            query="shared", active_only=False, page=1, page_size=2
        ),
    )
    assert first is not None
    assert [item["node_id"] for item in first["items"]] == ["form:1", "form:4"]
    assert first["total_count"] == 4
    assert first["has_more"] is True

    second = kg_sqlite.search_graph(
        generation,
        kg_query.parse_search_request(
            query="shared", active_only=False, page=2, page_size=2
        ),
    )
    assert second is not None
    assert [item["node_id"] for item in second["items"]] == [
        "layout:2",
        "column:3",
    ]
    assert second["has_more"] is False

    filtered = kg_sqlite.search_graph(
        generation,
        kg_query.parse_search_request(
            query="shared", kind="form", subsystem="A", tier="core"
        ),
    )
    assert filtered is not None
    assert [item["node_id"] for item in filtered["items"]] == ["form:1"]

    listed = kg_sqlite.search_graph(
        generation,
        kg_query.parse_search_request(
            query=None, kind="column", active_only=False
        ),
    )
    assert listed is not None
    assert [item["node_id"] for item in listed["items"]] == ["column:3"]


def test_sqlite_search_falls_back_to_escaped_like_without_fts(tmp_path):
    nodes = (
        make_node("form:1", name="100% lot_proc", code="TFrmA"),
        make_node("form:2", name="backslash path", code="TFrmB\\C"),
    )
    _, generation, _ = publish_nodes(tmp_path, nodes)

    connection = sqlite3.connect(str(generation))
    try:
        connection.execute("DROP TABLE kg_nodes_fts")
        connection.commit()
    finally:
        connection.close()

    result = kg_sqlite.search_graph(
        generation, kg_query.parse_search_request(query="100%")
    )
    assert result is not None
    assert result["fts5_used"] is False
    assert [item["node_id"] for item in result["items"]] == ["form:1"]

    underscore = kg_sqlite.search_graph(
        generation, kg_query.parse_search_request(query="lot_proc")
    )
    assert underscore is not None
    assert [item["node_id"] for item in underscore["items"]] == ["form:1"]

    backslash = kg_sqlite.search_graph(
        generation, kg_query.parse_search_request(query="frmb")
    )
    assert backslash is not None
    assert [item["node_id"] for item in backslash["items"]] == ["form:2"]


def test_sqlite_search_missing_and_invalid_paths(tmp_path):
    missing = tmp_path / "missing.sqlite"
    request = kg_query.parse_search_request(query="form")
    assert kg_sqlite.search_graph(missing, request) is None
    assert not missing.exists()

    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(kg_model.KnowledgeGraphError):
        kg_sqlite.search_graph(directory, request)


def test_sqlite_search_manifest_metadata_and_read_only(tmp_path):
    directory = tmp_path / "graph dir #1"
    directory.mkdir()
    nodes = (make_node("form:285", code="TFrmDispatchNotes"),)
    snapshot, generation, pointer = publish_nodes(directory, nodes)
    before = generation.read_bytes()

    result = kg_sqlite.search_graph(
        pointer, kg_query.parse_search_request(query="form:285")
    )
    assert result is not None
    assert result["status"] == "ok"
    assert result["snapshot_id"] == 1
    assert result["source_hash"] == snapshot.source_hash
    assert generation.read_bytes() == before
    assert str(directory) not in json.dumps(result)


def test_built_script_is_searchable_by_name_and_code(tmp_path):
    snapshot, nodes, edges = kg_build.build_core_graph(
        kg_build.CoreGraphInputs(
            scripts=(
                {
                    "script": 1,
                    "scripttype": 5,
                    "name": "Custom.Packing.Ipc.WsMessage",
                    "code": "SCR_WS",
                    "scripttext": "<xsl:stylesheet/>",
                },
            ),
        ),
        built_at=BUILT_AT,
    )
    generation, pointer = kg_sqlite.publish_generation(
        tmp_path, snapshot, nodes, edges
    )

    for query in ("Custom.Packing.Ipc.WsMessage", "SCR_WS"):
        result = kg_sqlite.search_graph(
            pointer or generation,
            kg_query.parse_search_request(query=query),
        )
        assert result is not None
        assert result["status"] == "ok"
        assert "script:1" in [item["node_id"] for item in result["items"]], query
