"""Tests for the pure Knowledge Graph domain and SQLite transport."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from innova_reader import incident_memory, kg_model, kg_query, kg_sqlite
from innova_reader.demo import demo_graph_data, demo_graph_status
from innova_reader.kg_model import (
    ATTRIBUTES_MAX_UTF8_BYTES,
    BUILDER_VERSION,
    DEFAULT_HUB_DEGREE_THRESHOLD,
    EDGE_CLASSES,
    EDGE_CONFIDENCES,
    ENRICHED_SCHEMA_VERSION,
    GRAPH_DB_ENV,
    GRAPH_STALE_WARNING,
    GRAPH_WARNING,
    HUB_KINDS,
    NODE_ID_MAX_LENGTH,
    NODE_KINDS,
    NODE_TIERS,
    REPORT_FIELDS_SCHEMA_VERSION,
    SCHEMA_VERSION,
    SCRIPT_KINDS,
    GraphEdge,
    GraphNode,
    GraphSnapshot,
    KnowledgeGraphError,
    KnowledgeGraphSchemaError,
    KnowledgeGraphValidationError,
    build_snapshot_metadata,
    compute_source_hash,
    normalize_search_text,
    resolve_graph_path,
    to_incident_evidence_ref,
    validate_attributes,
    validate_node_id,
    validate_safe_text,
)

BUILT_AT = "2026-12-15T12:00:00+00:00"


def sample_node(node_id: str = "form:285", **overrides) -> GraphNode:
    values = {
        "node_id": node_id,
        "kind": "form",
        "subsystem": "cosecha",
        "name": "Guías de Despacho",
        "source_table": "dbo.base_guiitems",
    }
    values.update(overrides)
    return GraphNode(**values)


def sample_edge(**overrides) -> GraphEdge:
    values = {
        "src_id": "form:285",
        "dst_id": "table:dbo.proc_packs",
        "rel_type": "reads",
        "confidence": "config_join",
        "edge_class": "reference",
        "evidence_ref": "demo_form285_proc_packs",
    }
    values.update(overrides)
    return GraphEdge(**values)


def sample_graph():
    nodes = (
        GraphNode(
            "gui:1",
            "gui",
            "menu",
            "Menú principal",
            "dbo.base_guinodes",
        ),
        GraphNode(
            "menu_node:751",
            "menu_node",
            "menu",
            "Órdenes de Producción",
            "dbo.base_guinodes",
            code="TFrmProductionOrders",
        ),
        GraphNode(
            "form:285",
            "form",
            "cosecha",
            "Guías de Despacho",
            "dbo.base_guiitems",
            code="TFrmDispatchNotes",
            attributes={
                "incident_hints": {
                    "component": "Scale-Terminal",
                    "operation": "record_unit",
                    "error_code": "sql_datetime_conversion",
                }
            },
        ),
        GraphNode(
            "table:dbo.proc_packs",
            "table",
            "sap_packing",
            "dbo.proc_packs",
            "sys.tables",
        ),
        GraphNode(
            "table:dbo.proc_lots",
            "table",
            "cosecha",
            "dbo.proc_lots",
            "sys.tables",
        ),
        GraphNode(
            "script:21",
            "script",
            "cosecha",
            "Script 21",
            "dbo.base_guiitems",
            attributes={"script_kind": "ironpython_unitop"},
        ),
        GraphNode(
            "layout:412",
            "layout",
            "cosecha",
            "Diseño 412",
            "dbo.base_guiitems",
            tier="layout",
        ),
        GraphNode(
            "column:dbo.proc_packs.custom_itgrstatus",
            "column",
            "sap_packing",
            "custom_itgrstatus",
            "dbo.proc_packs",
            tier="column",
        ),
    )
    edges = (
        sample_edge(
            src_id="gui:1",
            dst_id="menu_node:751",
            rel_type="contains",
            confidence="explicit_fk",
            edge_class="hierarchy",
            evidence_ref="demo_gui_menu",
        ),
        sample_edge(
            src_id="menu_node:751",
            dst_id="form:285",
            rel_type="opens",
            confidence="explicit_fk",
            edge_class="hierarchy",
            evidence_ref="demo_menu_form",
        ),
        sample_edge(
            src_id="form:285",
            dst_id="table:dbo.proc_lots",
            rel_type="reads",
            confidence="config_join",
            edge_class="reference",
            evidence_ref="demo_form_lots",
        ),
        sample_edge(
            src_id="form:285",
            dst_id="table:dbo.proc_packs",
            rel_type="reads",
            confidence="config_join",
            edge_class="reference",
            evidence_ref="demo_form_packs",
        ),
        sample_edge(
            src_id="script:21",
            dst_id="form:285",
            rel_type="analyzes",
            confidence="static_parse",
            edge_class="dependency",
            evidence_ref="demo_script_form",
            impact_forward=True,
        ),
        sample_edge(
            src_id="form:285",
            dst_id="layout:412",
            rel_type="uses_layout",
            confidence="explicit_fk",
            edge_class="membership",
            evidence_ref="demo_form_layout",
            impact_reverse=True,
        ),
        sample_edge(
            src_id="table:dbo.proc_packs",
            dst_id="column:dbo.proc_packs.custom_itgrstatus",
            rel_type="has_column",
            confidence="explicit_fk",
            edge_class="hierarchy",
            evidence_ref="demo_packs_column",
        ),
    )
    source_hash = compute_source_hash(
        {
            "pillars": ["cosecha", "sap_packing"],
            "nodes": [node.node_id for node in nodes],
            "edges": [edge.evidence_ref for edge in edges],
        }
    )
    snapshot = build_snapshot_metadata(
        nodes,
        edges,
        built_at=BUILT_AT,
        source_hash=source_hash,
        pillars=("cosecha", "sap_packing"),
        demo=False,
    )
    return snapshot, nodes, edges


def test_model_constants_are_frozen_allowlists():
    assert SCHEMA_VERSION == "1.0.0"
    assert BUILDER_VERSION == "0.1.0"
    assert GRAPH_DB_ENV == "INNOVA_GRAPH_DB"
    assert NODE_ID_MAX_LENGTH == 125
    assert ATTRIBUTES_MAX_UTF8_BYTES == 2048
    assert DEFAULT_HUB_DEGREE_THRESHOLD == 50
    assert isinstance(NODE_KINDS, frozenset)
    assert isinstance(HUB_KINDS, frozenset)
    assert HUB_KINDS == frozenset({"department", "application", "assembly"})
    assert NODE_TIERS == ("core", "layout", "column")
    assert EDGE_CONFIDENCES == ("explicit_fk", "config_join", "static_parse")
    assert EDGE_CLASSES == (
        "hierarchy",
        "membership",
        "dependency",
        "reference",
        "data_flow",
    )
    assert SCRIPT_KINDS == (
        "ironpython_unitop",
        "label_expression",
        "xslt",
        "other",
    )
    expected_kinds = {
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
    assert expected_kinds <= NODE_KINDS
    lowered = GRAPH_WARNING.lower()
    assert "derived" in lowered
    assert "structural index" in lowered
    assert "stale" in lowered
    assert "never proves live" in lowered
    assert "root cause" in lowered
    assert "stale" in GRAPH_STALE_WARNING.lower()


def test_normalize_search_text_folds_spanish_diacritics():
    assert (
        normalize_search_text("Producción", "Órdenes", "Guías", "ñ")
        == "produccion ordenes guias n"
    )
    assert (
        normalize_search_text(None, "  Órdenes   de  Producción ", None)
        == "ordenes de produccion"
    )
    assert normalize_search_text() == ""


def test_validate_node_id_accepts_bounded_ascii_ids():
    assert validate_node_id("gui:1") == "gui:1"
    assert validate_node_id("form:285") == "form:285"
    assert (
        validate_node_id("column:dbo.proc_packs.custom_itgrstatus")
        == "column:dbo.proc_packs.custom_itgrstatus"
    )
    longest = "s:" + "a" * (NODE_ID_MAX_LENGTH - 2)
    assert len(longest) == NODE_ID_MAX_LENGTH
    assert validate_node_id(longest) == longest
    reference = to_incident_evidence_ref(longest)
    assert reference == f"kg:{longest}"
    assert len(reference) == 128
    assert incident_memory._EVIDENCE_RE.fullmatch(reference) is not None


@pytest.mark.parametrize(
    "value",
    [
        "",
        "gui",
        ":1",
        "gui:",
        "-bad:1",
        "gui:1 extra",
        "gui :1",
        "gui:1\n",
        "gü:1",
        "s:" + "a" * (NODE_ID_MAX_LENGTH - 1),
        None,
        7,
    ],
)
def test_validate_node_id_rejects_invalid_values(value):
    with pytest.raises(KnowledgeGraphValidationError):
        validate_node_id(value)


def test_incident_evidence_reference_roundtrips_with_s9_domain():
    node = sample_node(
        attributes={
            "incident_hints": {
                "component": "Scale-Terminal",
                "operation": "record_unit",
                "error_code": "sql_datetime_conversion",
            }
        }
    )
    hints = json.loads(node.attributes_json)["incident_hints"]
    request = incident_memory.parse_record_request(
        case_id="case_001",
        evidence_ref=to_incident_evidence_ref(node.node_id),
        **hints,
    )
    assert request.evidence_ref == "kg:form:285"
    assert request.signature == incident_memory.SymptomSignature(
        "scale_terminal", "record_unit", "sql_datetime_conversion"
    )


@pytest.mark.parametrize(
    "value",
    [
        "DatabaseConnectionString=server",
        "EncryptionPassword=secret",
        "password=hunter2",
        "PWD=secret",
        "dbpassword=abc",
        "secret=abc",
        "ApiKey123",
        "Authorization: Bearer token",
        "host 10.0.0.1",
        "\\\\server\\share\\file",
        "C:\\Users\\name\\file",
        "<Sql>SELECT 1</Sql>",
        "select * from secret_table",
        "<!DOCTYPE foo>",
        "<!ENTITY xxe>",
        "user@example.com",
        "line1\nline2",
        "line\x00line2",
        "line\x7fdel",
        "x" * 21,
        "",
        "   ",
    ],
)
def test_validate_safe_text_rejects_unsafe_content_fail_closed(value):
    with pytest.raises(KnowledgeGraphValidationError):
        validate_safe_text("field", value, max_length=20)


def test_validate_safe_text_accepts_normalized_safe_content():
    assert (
        validate_safe_text("name", "Órdenes de Producción", max_length=40)
        == "Órdenes de Producción"
    )
    assert validate_safe_text("table", "dbo.proc_packs", max_length=40) == "dbo.proc_packs"
    assert validate_safe_text("empty", "", max_length=10, allow_empty=True) == ""
    with pytest.raises(KnowledgeGraphValidationError):
        validate_safe_text("field", 7, max_length=10)


def test_validate_attributes_accepts_primitives_lists_and_incident_hints():
    validated = validate_attributes(
        {
            "script_kind": "ironpython_unitop",
            "count": 3,
            "active": True,
            "weight": 1.5,
            "note": None,
            "tags": ["alpha", "beta"],
            "incident_hints": {
                "component": "Scale-Terminal",
                "operation": "record_unit",
                "error_code": "sql_datetime_conversion",
            },
        }
    )
    assert validated["script_kind"] == "ironpython_unitop"
    assert validated["incident_hints"] == {
        "component": "scale_terminal",
        "operation": "record_unit",
        "error_code": "sql_datetime_conversion",
    }
    assert validated["tags"] == ["alpha", "beta"]
    assert validate_attributes(None) == {}
    assert validate_attributes({}) == {}


@pytest.mark.parametrize(
    "attributes",
    [
        {"script_kind": "unknown_script"},
        {"script_kind": 3},
        {"incident_hints": {"component": "scale", "extra": "x"}},
        {"incident_hints": {"component": "free text"}},
        {"incident_hints": {"component": "x" * 41}},
        {"incident_hints": {"component": 4}},
        {"incident_hints": "scale_terminal"},
        {"bad key": "x"},
        {"1bad": "x"},
        {"<sql>": "x"},
        {"nested": {"a": 1}},
        {"nested": [[1]]},
        {"tuple": (1, 2)},
        {"object": object()},
        {"nan": float("nan")},
        {"inf": float("inf")},
        {"value": "password=hunter2"},
        {"value": "10.1.2.3"},
        {"value": "\\\\server\\share"},
        {"value": "C:\\secret\\file"},
        {"value": "user@example.com"},
        {"value": "select a from b"},
        {"items": ["safe", "secret=oops"]},
        {"value": "a" * 2041},
        {"value": "é" * 1020 + "a"},
    ],
)
def test_validate_attributes_rejects_unsafe_or_unbounded_values(attributes):
    with pytest.raises(KnowledgeGraphValidationError):
        validate_attributes(attributes)


def test_assembly_version_is_strict_verified_dotnet_version_on_forms_only():
    form = sample_node(attributes={"assembly_version": "5.9.4.0"})
    assert json.loads(form.attributes_json)["assembly_version"] == "5.9.4.0"
    for bad_version in (
        "apikey",
        "x-192.0.2.1",
        "1.2.3",
        "1.2.3.4.5",
        "65536.0.0.0",
        "5.9.4.0.1",
    ):
        with pytest.raises(KnowledgeGraphValidationError):
            sample_node(attributes={"assembly_version": bad_version})
    with pytest.raises(KnowledgeGraphValidationError):
        sample_node(kind="table", attributes={"assembly_version": "5.9.4.0"})
    with pytest.raises(KnowledgeGraphValidationError):
        sample_node(attributes={"assembly_version": "5.9.4.0", "other": "192.0.2.1"})


def test_validate_attributes_enforces_utf8_byte_budget_canonically():
    # JSON envelope {"a":""} is 8 bytes; 2048 total bytes is the ceiling.
    assert validate_attributes({"a": "a" * 2040}) == {"a": "a" * 2040}
    assert validate_attributes({"a": "é" * 1020}) == {"a": "é" * 1020}
    with pytest.raises(KnowledgeGraphValidationError):
        validate_attributes({"a": "a" * 2041})
    with pytest.raises(KnowledgeGraphValidationError):
        validate_attributes({"a": "é" * 1020 + "a"})


def test_graph_node_validates_fields_and_computes_search_text():
    node = sample_node(
        node_id="menu_node:751",
        kind="menu_node",
        subsystem="menu",
        name="Órdenes de Producción",
        source_table="dbo.base_guinodes",
        code="TFrmProductionOrders",
        attributes={"b": "x", "a": 1, "label": "Producción"},
    )
    assert node.search_text == normalize_search_text(
        node.node_id, node.code, node.name, node.kind, node.subsystem
    )
    assert "ordenes de produccion" in node.search_text
    assert "tfrmproductionorders" in node.search_text
    assert node.attributes_json == '{"a":1,"b":"x","label":"Producción"}'
    assert json.loads(node.attributes_json) == node.attributes

    explicit = sample_node(search_text="custom search")
    assert explicit.search_text == "custom search"


@pytest.mark.parametrize(
    "overrides",
    [
        {"node_id": "bad"},
        {"kind": "unknown_kind"},
        {"tier": "unknown_tier"},
        {"active": 1},
        {"name": "password=secret"},
        {"name": ""},
        {"source_table": "C:\\secret\\file"},
        {"code": "user@example.com"},
        {"search_text": "    "},
        {"attributes": {"value": "select a from b"}},
    ],
)
def test_graph_node_rejects_invalid_fields(overrides):
    with pytest.raises(KnowledgeGraphValidationError):
        sample_node(**overrides)


def test_graph_edge_validates_enums_ids_and_strict_booleans():
    edge = sample_edge(
        impact_reverse=True, impact_forward=False, path_allowed=False
    )
    assert edge.impact_reverse is True
    assert edge.impact_forward is False
    assert edge.path_allowed is False

    for overrides in (
        {"src_id": "bad"},
        {"dst_id": "table:dbo/proc"},
        {"confidence": "guess"},
        {"edge_class": "unknown"},
        {"evidence_ref": "password=secret"},
        {"evidence_ref": ""},
        {"impact_reverse": 1},
        {"impact_forward": "true"},
        {"path_allowed": 0},
        {"rel_type": "not an identifier"},
    ):
        with pytest.raises(KnowledgeGraphValidationError):
            sample_edge(**overrides)


def test_build_snapshot_metadata_computes_deterministic_counts():
    snapshot, nodes, edges = sample_graph()
    assert snapshot.schema_version == SCHEMA_VERSION
    assert snapshot.builder_version == BUILDER_VERSION
    assert snapshot.built_at == BUILT_AT
    assert snapshot.demo is False
    assert snapshot.pillars == ("cosecha", "sap_packing")
    assert snapshot.node_count == len(nodes) == 8
    assert snapshot.edge_count == len(edges) == 7
    assert snapshot.counts_by_kind == {
        "column": 1,
        "form": 1,
        "gui": 1,
        "layout": 1,
        "menu_node": 1,
        "script": 1,
        "table": 2,
    }
    assert snapshot.counts_by_subsystem == {
        "cosecha": 4,
        "menu": 2,
        "sap_packing": 2,
    }
    again, _, _ = sample_graph()
    assert again == snapshot


def test_build_snapshot_metadata_rejects_duplicates_and_dangling_edges():
    node = sample_node()
    with pytest.raises(KnowledgeGraphValidationError):
        build_snapshot_metadata(
            (node, node),
            (),
            built_at=BUILT_AT,
            source_hash=compute_source_hash({}),
            pillars=(),
        )
    with pytest.raises(KnowledgeGraphValidationError):
        build_snapshot_metadata(
            (node,),
            (sample_edge(src_id="form:285", dst_id="table:dbo.proc_packs"),),
            built_at=BUILT_AT,
            source_hash=compute_source_hash({}),
            pillars=(),
        )


def test_compute_source_hash_is_deterministic_sha256():
    first = compute_source_hash({"b": 2, "a": [1, "x"]})
    second = compute_source_hash({"a": [1, "x"], "b": 2})
    other = compute_source_hash({"b": 3, "a": [1, "x"]})
    assert first == second
    assert first != other
    assert len(first) == 64
    assert all(character in "0123456789abcdef" for character in first)


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema_version": ""},
        {"builder_version": ""},
        {"built_at": "2026-12-15\n12:00:00"},
        {"source_hash": "not-a-sha"},
        {"source_hash": "A" * 64},
        {"demo": 1},
        {"node_count": -1},
        {"edge_count": True},
        {"pillars": ("",)},
        {"counts_by_kind": {"form": -1}},
        {"counts_by_subsystem": {"menu": True}},
    ],
)
def test_graph_snapshot_rejects_invalid_metadata(overrides):
    snapshot, _, _ = sample_graph()
    with pytest.raises(KnowledgeGraphValidationError):
        GraphSnapshot(
            schema_version=overrides.get("schema_version", snapshot.schema_version),
            builder_version=overrides.get(
                "builder_version", snapshot.builder_version
            ),
            built_at=overrides.get("built_at", snapshot.built_at),
            source_hash=overrides.get("source_hash", snapshot.source_hash),
            demo=overrides.get("demo", snapshot.demo),
            pillars=overrides.get("pillars", snapshot.pillars),
            node_count=overrides.get("node_count", snapshot.node_count),
            edge_count=overrides.get("edge_count", snapshot.edge_count),
            counts_by_kind=overrides.get(
                "counts_by_kind", snapshot.counts_by_kind
            ),
            counts_by_subsystem=overrides.get(
                "counts_by_subsystem", snapshot.counts_by_subsystem
            ),
        )


def test_resolve_graph_path_handles_unset_blank_and_invalid_values(tmp_path):
    assert resolve_graph_path({}) is None
    assert resolve_graph_path({GRAPH_DB_ENV: ""}) is None
    assert resolve_graph_path({GRAPH_DB_ENV: "   "}) is None
    valid = tmp_path / "graph.sqlite"
    assert resolve_graph_path({GRAPH_DB_ENV: str(valid)}) == valid
    assert resolve_graph_path({GRAPH_DB_ENV: f"  {valid}  "}) == valid

    for invalid in (
        ":memory:",
        "file:graph.sqlite",
        "relative/graph.sqlite",
        "\\\\server\\share\\graph.sqlite",
        "//server/share/graph.sqlite",
        "C:\\bad\npath.sqlite",
        7,
    ):
        with pytest.raises(KnowledgeGraphValidationError):
            resolve_graph_path({GRAPH_DB_ENV: invalid})


def test_demo_graph_data_and_status_are_deterministic_and_safe():
    snapshot, nodes, edges = demo_graph_data()
    assert snapshot.demo is True
    assert snapshot.pillars
    assert snapshot.node_count == len(nodes)
    assert snapshot.edge_count == len(edges)
    by_id = {node.node_id: node for node in nodes}
    for node_id in (
        "gui:1",
        "menu_node:751",
        "form:285",
        "table:dbo.proc_packs",
        "table:dbo.proc_lots",
        "script:21",
        "station:3",
        "prunit:15",
        "prunit:16",
        "xactpath:1",
        "device:101",
        "sysprogram:20",
        "import_handler:7",
        "layout:412",
        "column:dbo.proc_packs.custom_itgrstatus",
    ):
        assert node_id in by_id
    assert json.loads(by_id["script:21"].attributes_json)["script_kind"] == (
        "ironpython_unitop"
    )
    assert by_id["layout:412"].tier == "layout"
    assert by_id["column:dbo.proc_packs.custom_itgrstatus"].tier == "column"
    hints = json.loads(by_id["form:285"].attributes_json).get("incident_hints")
    if hints:
        incident_memory.SymptomSignature(**hints)
    assert incident_memory._EVIDENCE_RE.fullmatch(
        to_incident_evidence_ref("form:285")
    )
    for edge in edges:
        assert edge.src_id in by_id
        assert edge.dst_id in by_id
    wf_edges = [
        edge
        for edge in edges
        if edge.rel_type in ("primary_table", "detail_table", "lookup_table")
    ]
    assert wf_edges
    for edge in wf_edges:
        assert re.fullmatch(r"wf:[0-9a-f]{24}", edge.evidence_ref)

    first = demo_graph_status()
    second = demo_graph_status()
    assert first == second
    assert first["status"] == "ok"
    assert first["demo"] is True
    assert first["snapshot_id"] == 1
    assert first["schema_version"] == REPORT_FIELDS_SCHEMA_VERSION
    assert first["report_field_count"] == snapshot.report_field_count
    assert first["report_field_count"] > 0
    assert first["builder_version"] == BUILDER_VERSION
    assert first["source_hash"] == snapshot.source_hash
    assert first["node_count"] == snapshot.node_count
    assert first["edge_count"] == snapshot.edge_count
    assert first["counts_by_kind"] == snapshot.counts_by_kind
    assert first["counts_by_subsystem"] == snapshot.counts_by_subsystem
    assert first["pillars"] == list(snapshot.pillars)
    assert first["warning"] == GRAPH_WARNING
    assert first["stale_warning"] == GRAPH_STALE_WARNING
    assert isinstance(first["fts5_available"], bool)


def test_demo_graph_uses_verified_innova_tables_and_topology():
    _, nodes, edges = demo_graph_data()
    forbidden_tables = {
        "dbo.base_stations",
        "dbo.base_prunits",
        "dbo.base_unitops",
        "dbo.base_xactpaths",
        "dbo.base_import_handlers",
    }
    by_id = {node.node_id: node for node in nodes}
    for node in nodes:
        assert node.source_table not in forbidden_tables
    assert by_id["gui:1"].source_table == "dbo.base_guis"
    assert by_id["script:21"].source_table == "dbo.base_scripts"
    assert by_id["unitop:104"].source_table == "dbo.proc_unitops"
    assert by_id["station:3"].source_table == "dbo.proc_stations"
    assert by_id["prunit:15"].source_table == "dbo.proc_prunits"
    assert by_id["xactpath:1"].source_table == "dbo.proc_xactpaths"
    assert by_id["import_handler:7"].source_table == "dbo.itgr_importhandlers"
    assert by_id["layout:412"].source_table == "dbo.proc_layouts"

    edge_pairs = {(edge.src_id, edge.dst_id) for edge in edges}
    # Never fabricate static station->unitop or prunit->device bridges.
    assert ("station:3", "unitop:104") not in edge_pairs
    assert ("prunit:16", "device:101") not in edge_pairs
    # Real verified bridges in Innova:
    assert ("device:101", "sysprogram:20") in edge_pairs
    assert ("xactpath:1", "prunit:16") in edge_pairs
    assert ("import_handler:7", "unitop:104") in edge_pairs
    assert ("layout:412", "script:21") in edge_pairs


def test_publish_generation_rejects_windows_junction_directory(
    tmp_path, monkeypatch
):
    snapshot, nodes, edges = sample_graph()
    monkeypatch.setattr(kg_sqlite, "_is_link_or_junction", lambda path: True)
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.publish_generation(tmp_path, snapshot, nodes, edges)


def test_write_snapshot_publishes_clean_delete_journal_database(tmp_path):
    snapshot, nodes, edges = sample_graph()
    target = tmp_path / "graph.sqlite"
    result = kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    assert result == target
    assert target.is_file()
    assert list(tmp_path.iterdir()) == [target]
    for suffix in ("-wal", "-shm", "-journal"):
        assert not Path(str(target) + suffix).exists()

    uri = target.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"kg_snapshots", "kg_nodes", "kg_edges"} <= tables
        assert connection.execute(
            "SELECT COUNT(*) FROM kg_snapshots"
        ).fetchone()[0] == 1
        row = connection.execute(
            "SELECT schema_version, builder_version, built_at, source_hash, "
            "demo, node_count, edge_count, pillars_json, counts_by_kind_json, "
            "counts_by_subsystem_json FROM kg_snapshots WHERE snapshot_id = 1"
        ).fetchone()
        assert row[0] == snapshot.schema_version
        assert row[1] == snapshot.builder_version
        assert row[2] == snapshot.built_at
        assert row[3] == snapshot.source_hash
        assert row[4] == 0
        assert row[5] == snapshot.node_count
        assert row[6] == snapshot.edge_count
        assert json.loads(row[7]) == list(snapshot.pillars)
        assert json.loads(row[8]) == snapshot.counts_by_kind
        assert json.loads(row[9]) == snapshot.counts_by_subsystem
        assert connection.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0] == 8
        assert connection.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0] == 7
        flags = connection.execute(
            "SELECT impact_reverse, impact_forward, path_allowed FROM kg_edges "
            "WHERE rel_type = 'uses_layout'"
        ).fetchone()
        assert tuple(flags) == (1, 0, 1)
        if kg_sqlite.fts5_supported():
            assert "kg_nodes_fts" in tables
            matches = connection.execute(
                "SELECT node_id FROM kg_nodes_fts WHERE kg_nodes_fts MATCH 'produccion'"
            ).fetchall()
            assert any(match[0] == "menu_node:751" for match in matches)
    finally:
        connection.close()


def test_write_snapshot_rejects_invalid_targets_and_inconsistent_metadata(tmp_path):
    snapshot, nodes, edges = sample_graph()
    for invalid in (
        ":memory:",
        "file:graph.sqlite?mode=memory",
        "relative/graph.sqlite",
        "\\\\server\\share\\graph.sqlite",
        "//server/share/graph.sqlite",
        "C:\\bad\npath.sqlite",
        tmp_path,
    ):
        with pytest.raises(KnowledgeGraphError):
            kg_sqlite.write_snapshot(invalid, snapshot, nodes, edges)
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.write_snapshot(
            tmp_path / "mismatch.sqlite", snapshot, nodes[:-1], edges
        )
    assert not (tmp_path / "mismatch.sqlite").exists()


def test_publish_generation_writes_manifest_and_reads_readonly_on_windows_paths(
    tmp_path,
):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graph dir #1"
    directory.mkdir()
    generation_path, pointer_path = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    assert generation_path == (
        directory
        / f"innova_graph-{snapshot.schema_version}-{snapshot.source_hash[:16]}.sqlite"
    )
    assert pointer_path == directory / "current.json"
    assert generation_path.is_file()
    assert pointer_path.is_file()
    assert sorted(path.name for path in directory.iterdir()) == sorted(
        [generation_path.name, "current.json"]
    )
    assert json.loads(pointer_path.read_text(encoding="utf-8")) == {
        "schema_version": snapshot.schema_version,
        "builder_version": snapshot.builder_version,
        "source_hash": snapshot.source_hash,
        "built_at": snapshot.built_at,
        "file": generation_path.name,
    }
    for suffix in ("-wal", "-shm", "-journal"):
        assert not Path(str(generation_path) + suffix).exists()

    before_bytes = generation_path.read_bytes()
    driver = kg_sqlite.read_graph_status(generation_path)
    manifest = kg_sqlite.read_graph_status(pointer_path)
    assert driver == manifest
    status = manifest
    assert status["snapshot_id"] == 1
    assert status["schema_version"] == snapshot.schema_version
    assert status["builder_version"] == snapshot.builder_version
    assert status["built_at"] == snapshot.built_at
    assert status["source_hash"] == snapshot.source_hash
    assert status["demo"] is False
    assert status["node_count"] == 8
    assert status["edge_count"] == 7
    assert status["counts_by_kind"] == snapshot.counts_by_kind
    assert status["counts_by_subsystem"] == snapshot.counts_by_subsystem
    assert status["pillars"] == ["cosecha", "sap_packing"]
    assert status["fts5_available"] is kg_sqlite.fts5_supported()
    serialized = json.dumps(status)
    assert str(directory) not in serialized
    assert generation_path.name not in serialized
    assert "sqlite" not in serialized.lower()
    assert generation_path.read_bytes() == before_bytes
    assert sorted(path.name for path in directory.iterdir()) == sorted(
        [generation_path.name, "current.json"]
    )

    custom_generation, custom_pointer = kg_sqlite.publish_generation(
        directory,
        snapshot,
        nodes,
        edges,
        pointer_name="active.json",
    )
    assert custom_generation == generation_path
    assert custom_pointer == directory / "active.json"
    assert kg_sqlite.read_graph_status(custom_pointer) == status


@pytest.mark.parametrize("pointer_name", ["../current.json", "sub/current.json", "..", ""])
def test_publish_generation_rejects_unsafe_pointer_names(tmp_path, pointer_name):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.publish_generation(
            directory, snapshot, nodes, edges, pointer_name=pointer_name
        )


def test_read_graph_status_missing_file_returns_none_without_creating(tmp_path):
    target = tmp_path / "missing.sqlite"
    manifest = tmp_path / "current.json"
    assert kg_sqlite.read_graph_status(target) is None
    assert kg_sqlite.read_graph_status(manifest) is None
    assert not target.exists()
    assert not manifest.exists()
    assert list(tmp_path.iterdir()) == []


def test_read_graph_status_rejects_directories_corruption_and_bad_manifests(tmp_path):
    directory = tmp_path / "folder"
    directory.mkdir()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(directory)

    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database secret detail")
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(corrupt)

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not json", encoding="utf-8")
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(malformed)

    missing_key = tmp_path / "missing_key.json"
    missing_key.write_text('{"schema_version":"1.0.0"}', encoding="utf-8")
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(missing_key)

    for unsafe in ("../evil.sqlite", "..", "sub/file.sqlite", "C:\\evil.sqlite"):
        unsafe_manifest = tmp_path / "unsafe.json"
        unsafe_manifest.write_text(
            json.dumps({"file": unsafe}), encoding="utf-8"
        )
        with pytest.raises(KnowledgeGraphError):
            kg_sqlite.read_graph_status(unsafe_manifest)

    dangling = tmp_path / "dangling.json"
    dangling.write_text(
        json.dumps({"file": "missing.sqlite"}), encoding="utf-8"
    )
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(dangling)


def test_manifest_tampering_fails_closed_without_leaking_paths(tmp_path):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graph dir #1"
    directory.mkdir()
    generation, pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    original_manifest = json.loads(pointer.read_text(encoding="utf-8"))
    original_bytes = pointer.read_bytes()
    generation_bytes = generation.read_bytes()

    status = kg_sqlite.read_graph_status(pointer)
    assert status["schema_version"] == snapshot.schema_version
    assert status["source_hash"] == snapshot.source_hash

    cases = (
        ({"source_hash": "0" * 64}, KnowledgeGraphError, False),
        ({"source_hash": "not-a-hash"}, KnowledgeGraphError, False),
        ({"schema_version": "9.9.9"}, KnowledgeGraphSchemaError, True),
        (
            {"schema_version": ENRICHED_SCHEMA_VERSION},
            KnowledgeGraphSchemaError,
            True,
        ),
    )
    for updates, error_type, schema_error in cases:
        mutated = dict(original_manifest)
        mutated.update(updates)
        pointer.write_text(json.dumps(mutated), encoding="utf-8")
        with pytest.raises(error_type) as excinfo:
            kg_sqlite.read_graph_status(pointer)
        assert isinstance(excinfo.value, KnowledgeGraphSchemaError) is schema_error
        message = str(excinfo.value)
        assert str(directory) not in message
        assert generation.name not in message
        assert "0" * 64 not in message
        assert "not-a-hash" not in message
        with pytest.raises(error_type):
            kg_sqlite.search_graph(
                pointer, kg_query.parse_search_request(query="form")
            )
        assert generation.read_bytes() == generation_bytes
        assert pointer.read_text(encoding="utf-8") == json.dumps(mutated)

    pointer.write_bytes(original_bytes)
    assert (
        kg_sqlite.read_graph_status(pointer)["source_hash"]
        == snapshot.source_hash
    )


def _snapshot_with_hash(snapshot, nodes, edges, source_hash):
    return build_snapshot_metadata(
        nodes,
        edges,
        built_at=BUILT_AT,
        source_hash=source_hash,
        pillars=snapshot.pillars,
        demo=False,
        schema_version=snapshot.schema_version,
    )


def test_publish_generation_prunes_only_stale_generation_files(tmp_path):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    old_generation, pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    keep_files = {
        "notes.txt": "keep",
        "unrelated.sqlite": "keep",
        "innova_graph-1.0.0-zzzzzzzzzzzzzzzz.sqlite": "keep",
        "innova_graph-custom.sqlite": "keep",
    }
    for name, content in keep_files.items():
        (directory / name).write_text(content, encoding="utf-8")
    kept_dir = directory / "innova_graph-1.0.0-0123456789abcdef.sqlite"
    kept_dir.mkdir()
    (kept_dir / "inner.txt").write_text("keep", encoding="utf-8")

    new_snapshot = _snapshot_with_hash(snapshot, nodes, edges, "a" * 64)
    new_generation, _ = kg_sqlite.publish_generation(
        directory, new_snapshot, nodes, edges
    )
    assert new_generation != old_generation
    assert not old_generation.exists()
    assert new_generation.is_file()
    for name, content in keep_files.items():
        assert (directory / name).read_text(encoding="utf-8") == content
    assert (kept_dir / "inner.txt").read_text(encoding="utf-8") == "keep"
    manifest = json.loads(pointer.read_text(encoding="utf-8"))
    assert manifest["file"] == new_generation.name
    assert manifest["source_hash"] == new_snapshot.source_hash
    assert (
        kg_sqlite.read_graph_status(pointer)["source_hash"]
        == new_snapshot.source_hash
    )


def test_publish_generation_preserves_direct_graph_path_generation(tmp_path, monkeypatch):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    old_generation, _ = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    monkeypatch.setenv(GRAPH_DB_ENV, str(old_generation))
    new_snapshot = _snapshot_with_hash(snapshot, nodes, edges, "c" * 64)
    new_generation, pointer = kg_sqlite.publish_generation(
        directory, new_snapshot, nodes, edges
    )
    assert new_generation != old_generation
    assert old_generation.exists()
    assert new_generation.exists()
    manifest = json.loads(pointer.read_text(encoding="utf-8"))
    assert manifest["file"] == new_generation.name


def test_publish_generation_preserves_generations_referenced_by_other_manifests(tmp_path):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    first_generation, first_pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges, pointer_name="first.json"
    )
    new_snapshot = _snapshot_with_hash(snapshot, nodes, edges, "d" * 64)
    second_generation, second_pointer = kg_sqlite.publish_generation(
        directory, new_snapshot, nodes, edges, pointer_name="second.json"
    )
    assert second_generation != first_generation
    assert first_generation.exists()
    assert second_generation.exists()
    assert json.loads(first_pointer.read_text(encoding="utf-8"))["file"] == first_generation.name
    assert json.loads(second_pointer.read_text(encoding="utf-8"))["file"] == second_generation.name
    kg_sqlite.read_graph_status(first_pointer)
    kg_sqlite.read_graph_status(second_pointer)


def test_publish_generation_serializes_overlapping_publishes(tmp_path, monkeypatch):
    import threading
    import time as time_module

    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    real_write = kg_sqlite.write_snapshot
    guard = threading.Lock()
    active = 0
    max_active = 0

    def slow_write(*args, **kwargs):
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        try:
            time_module.sleep(0.2)
            return real_write(*args, **kwargs)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(kg_sqlite, "write_snapshot", slow_write)
    barrier = threading.Barrier(2)
    errors = []

    def run(source_hash):
        try:
            barrier.wait(timeout=5)
            candidate = _snapshot_with_hash(snapshot, nodes, edges, source_hash)
            kg_sqlite.publish_generation(directory, candidate, nodes, edges)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(char * 64,)) for char in ("e", "f")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors
    assert max_active == 1
    manifest_path = directory / "current.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert (directory / manifest["file"]).is_file()
    kg_sqlite.read_graph_status(manifest_path)


def test_publish_generation_survives_pruning_failure(tmp_path, monkeypatch):
    snapshot, nodes, edges = sample_graph()
    directory = tmp_path / "graphs"
    directory.mkdir()
    old_generation, pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    new_snapshot = _snapshot_with_hash(snapshot, nodes, edges, "b" * 64)
    original_unlink = Path.unlink

    def refuse_old(self, *args, **kwargs):
        if self.name == old_generation.name:
            raise PermissionError("stale generation is locked")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_old)
    new_generation, _ = kg_sqlite.publish_generation(
        directory, new_snapshot, nodes, edges
    )
    assert new_generation.is_file()
    assert old_generation.exists()
    assert (
        kg_sqlite.read_graph_status(pointer)["source_hash"]
        == new_snapshot.source_hash
    )


def test_read_graph_status_rejects_symlink(tmp_path):
    snapshot, nodes, edges = sample_graph()
    target = tmp_path / "graph.sqlite"
    kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    link = tmp_path / "link.sqlite"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(link)


def test_read_graph_status_rejects_schema_mismatch(tmp_path):
    snapshot, nodes, edges = sample_graph()
    target = tmp_path / "graph.sqlite"
    kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    connection = sqlite3.connect(str(target))
    try:
        connection.execute(
            "UPDATE kg_snapshots SET schema_version = '9.9.9' WHERE snapshot_id = 1"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphSchemaError):
        kg_sqlite.read_graph_status(target)
    assert issubclass(KnowledgeGraphSchemaError, KnowledgeGraphError)


def test_read_graph_status_rejects_empty_or_multiple_snapshot_rows(tmp_path):
    snapshot, nodes, edges = sample_graph()
    empty_target = tmp_path / "empty.sqlite"
    kg_sqlite.write_snapshot(empty_target, snapshot, nodes, edges)
    connection = sqlite3.connect(str(empty_target))
    try:
        connection.execute("DELETE FROM kg_snapshots")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(empty_target)

    multiple = tmp_path / "multiple.sqlite"
    connection = sqlite3.connect(str(multiple))
    try:
        connection.executescript(
            """
            CREATE TABLE kg_snapshots (
                snapshot_id INTEGER,
                schema_version TEXT NOT NULL,
                builder_version TEXT NOT NULL,
                built_at TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                demo INTEGER NOT NULL,
                node_count INTEGER NOT NULL,
                edge_count INTEGER NOT NULL,
                pillars_json TEXT NOT NULL,
                counts_by_kind_json TEXT NOT NULL,
                counts_by_subsystem_json TEXT NOT NULL
            );
            CREATE TABLE kg_nodes (node_pk INTEGER PRIMARY KEY, node_id TEXT UNIQUE);
            CREATE TABLE kg_edges (edge_pk INTEGER PRIMARY KEY);
            INSERT INTO kg_snapshots VALUES
                (1, '1.0.0', '0.1.0', '2026-12-15T12:00:00+00:00', 'x', 0, 0, 0, '[]', '{}', '{}'),
                (2, '1.0.0', '0.1.0', '2026-12-15T12:00:00+00:00', 'x', 0, 0, 0, '[]', '{}', '{}');
            """
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(multiple)


def test_read_graph_status_rejects_count_drift_and_missing_tables(tmp_path):
    snapshot, nodes, edges = sample_graph()
    target = tmp_path / "graph.sqlite"
    kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    connection = sqlite3.connect(str(target))
    try:
        connection.execute(
            "UPDATE kg_snapshots SET node_count = 999 WHERE snapshot_id = 1"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(target)

    incomplete = tmp_path / "incomplete.sqlite"
    connection = sqlite3.connect(str(incomplete))
    try:
        connection.execute("CREATE TABLE kg_snapshots (snapshot_id INTEGER)")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.read_graph_status(incomplete)


def test_full_sqlite_bytes_sentinel_scan_excludes_forbidden_patterns(tmp_path):
    sentinels = (
        "DatabaseConnectionString",
        "EncryptionPassword",
        "password=",
        "secret=sentinel",
        "10.99.88.77",
        "\\\\server\\share",
        "C:\\sentinel\\secret",
        "<Sql>",
        "<!DOCTYPE",
        "<!ENTITY",
        "sentinel@example.com",
        "select x from sentinel",
    )
    for sentinel in sentinels:
        with pytest.raises(KnowledgeGraphValidationError):
            sample_node(name=sentinel)
        with pytest.raises(KnowledgeGraphValidationError):
            sample_node(attributes={"value": sentinel})

    snapshot, nodes, edges = sample_graph()
    target = tmp_path / "scan.sqlite"
    kg_sqlite.write_snapshot(target, snapshot, nodes, edges)
    raw = target.read_bytes()
    for sentinel in sentinels:
        assert sentinel.encode("utf-8") not in raw
    assert "Órdenes de Producción".encode("utf-8") in raw
    for suffix in ("-wal", "-shm", "-journal"):
        assert not Path(str(target) + suffix).exists()
