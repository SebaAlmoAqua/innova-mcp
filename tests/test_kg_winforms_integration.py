"""Tests for KG-5C WinForms Knowledge Graph integration."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
from dataclasses import replace
from pathlib import Path

import pytest

from innova_reader import (
    kg_build,
    kg_forms,
    kg_gac,
    kg_model,
    kg_pe,
    kg_query,
    kg_sql_loader,
    kg_sqlite,
    kg_traversal,
)
from innova_reader.kg_forms import (
    AssemblyIdentity,
    ControllerFactSet,
    DescriptorFact,
    FormBinding,
    FormResolution,
)
from innova_reader.kg_model import (
    GraphEdge,
    GraphNode,
    KnowledgeGraphError,
    KnowledgeGraphSchemaError,
    build_snapshot_metadata,
    compute_source_hash,
    normalize_search_text,
)
from test_kg_pe import (
    SIG_CTOR,
    SIG_SETTER_1,
    PeBuilder,
)

BUILT_AT = "2026-12-16T12:00:00+00:00"
WINFORMS_REL_TYPES = {
    "primary_table",
    "detail_table",
    "info_join",
    "one_to_one_join",
    "lookup_table",
}

IDENTITY = AssemblyIdentity(
    name="Synthetic.Forms",
    version="5.9.4.0",
    public_key_token="abcdef0123456789",
    architecture="msil",
    sha256="a" * 64,
)


def evidence_ref(seed: str) -> str:
    return f"wf:{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:24]}"


def binding(
    table_id: str,
    role: str,
    *,
    origin: str = "direct",
    parent_table_id: str | None = None,
    form_id: str = "form:274",
) -> FormBinding:
    return FormBinding(
        form_id=form_id,
        table_id=table_id,
        role=role,
        origin=origin,
        parent_table_id=parent_table_id,
        record_type=None,
        evidence_ref=evidence_ref(f"{form_id}|{role}|{table_id}"),
    )


def resolution(
    *,
    form_id: str = "form:274",
    status: str = "resolved",
    bindings: tuple[FormBinding, ...] | None = None,
    reason_codes: tuple[str, ...] = (),
    identity: AssemblyIdentity | None = IDENTITY,
    primary_table: str | None = "dbo.proc_orders",
    detail_count: int | None = None,
    lookup_count: int | None = None,
) -> FormResolution:
    if bindings is None:
        bindings = (
            binding("dbo.proc_orders", "primary", form_id=form_id),
            binding(
                "dbo.proc_orderl",
                "detail",
                parent_table_id="dbo.proc_orders",
                form_id=form_id,
            ),
            binding("dbo.base_partners", "info_join", form_id=form_id),
            binding("dbo.base_companies", "one_to_one", form_id=form_id),
            binding("dbo.proc_lookup", "lookup", form_id=form_id),
        )
    if detail_count is None:
        detail_count = sum(1 for item in bindings if item.role == "detail")
    if lookup_count is None:
        lookup_count = sum(1 for item in bindings if item.role == "lookup")
    return FormResolution(
        form_id=form_id,
        controller_type="TFrmOrders",
        status=status,
        bindings=bindings,
        reason_codes=reason_codes,
        assembly_identity=identity,
        primary_table=primary_table,
        detail_count=detail_count,
        lookup_count=lookup_count,
    )


def base_inputs(**overrides):
    values = {
        "guiitems": (
            {
                "guiitem": 274,
                "displayname": "Gestión de órdenes",
                "controllerextclass": "TFrmOrders",
                "controllerassemblyid": 7,
                "xmldata": "<DataRoot/>",
            },
        ),
        "assemblies": (
            {
                "id": 7,
                "assemblyname": "Synthetic.Forms",
                "partialname": "Synthetic.Forms",
            },
        ),
        "tables": (
            {"schema": "dbo", "table": "proc_orders"},
            {"schema": "dbo", "table": "proc_orderl"},
            {"schema": "dbo", "table": "base_partners"},
            {"schema": "dbo", "table": "base_companies"},
            {"schema": "dbo", "table": "proc_lookup"},
            {"schema": "dbo", "table": "base_employees"},
            {"schema": "dbo", "table": "base_groupmembers"},
        ),
    }
    values.update(overrides)
    return kg_model.CoreGraphInputs(**values)


def enriched_inputs(**overrides):
    values = {
        "winforms_resolutions": (resolution(),),
        "winforms_assemblies": (IDENTITY,),
    }
    values.update(overrides)
    return replace(base_inputs(), **values)


def attrs_of(node: GraphNode) -> dict:
    return json.loads(node.attributes_json)


def node_map(nodes):
    return {node.node_id: node for node in nodes}


def make_node(node_id: str, kind: str = "form", **overrides) -> GraphNode:
    values = {
        "node_id": node_id,
        "kind": kind,
        "subsystem": "ui",
        "name": f"Node {node_id}",
        "source_table": "sys.tables" if kind == "table" else "dbo.base_guiitems",
    }
    if kind == "table":
        values["source_table"] = "sys.tables"
        values["code"] = node_id.split(":", 1)[-1]
    values.update(overrides)
    return GraphNode(**values)


def make_edge(
    src_id: str,
    dst_id: str,
    rel_type: str = "reads",
    *,
    confidence: str = "static_parse",
    edge_class: str = "dependency",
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
        evidence_ref(f"{src_id}|{dst_id}|{rel_type}"),
        impact_reverse=impact_reverse,
        impact_forward=impact_forward,
        path_allowed=path_allowed,
    )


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


def write_direct(path: Path, snapshot, nodes, edges) -> Path:
    return kg_sqlite.write_snapshot(path, snapshot, nodes, edges)


def test_schema_versions_one_dot_zero_and_one_dot_one_roundtrip():
    assert kg_model.READABLE_SCHEMA_VERSIONS == frozenset(
        {"1.0.0", "1.1.0", "1.2.0"}
    )
    assert kg_model.REPORT_FIELDS_SCHEMA_VERSION == "1.2.0"
    assert kg_model.ENRICHED_SCHEMA_VERSION == "1.1.0"
    assert kg_model.SCHEMA_VERSION == "1.0.0"

    base_snapshot, base_nodes, base_edges = kg_build.build_core_graph(
        base_inputs(), built_at=BUILT_AT
    )
    assert base_snapshot.schema_version == "1.0.0"
    assert "winforms" not in base_snapshot.pillars
    assert "binding_status" not in attrs_of(node_map(base_nodes)["form:274"])

    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    assert snapshot.schema_version == "1.1.0"
    assert "winforms" in snapshot.pillars

    form = node_map(nodes)["form:274"]
    attributes = attrs_of(form)
    assert attributes["binding_status"] == "resolved"
    assert attributes["binding_origin"] == "direct"
    assert attributes["primary_table"] == "dbo.proc_orders"
    assert attributes["detail_count"] == 1
    assert attributes["lookup_count"] == 1
    assert attributes["assembly_version"] == "5.9.4.0"
    assert attributes["binding_reasons"] == []

    edges_by_type = {edge.rel_type: edge for edge in edges if edge.src_id == "form:274"}
    assert edges_by_type["primary_table"].dst_id == "table:dbo.proc_orders"
    assert edges_by_type["primary_table"].edge_class == "dependency"
    assert edges_by_type["primary_table"].confidence == "static_parse"
    assert edges_by_type["primary_table"].impact_reverse is True
    assert edges_by_type["primary_table"].impact_forward is True
    assert edges_by_type["primary_table"].path_allowed is True
    assert edges_by_type["detail_table"].dst_id == "table:dbo.proc_orderl"
    assert edges_by_type["detail_table"].edge_class == "dependency"
    assert edges_by_type["detail_table"].impact_reverse is True
    assert edges_by_type["detail_table"].impact_forward is True
    assert edges_by_type["detail_table"].path_allowed is True
    for rel_type, dst_id in (
        ("info_join", "table:dbo.base_partners"),
        ("one_to_one_join", "table:dbo.base_companies"),
        ("lookup_table", "table:dbo.proc_lookup"),
    ):
        edge = edges_by_type[rel_type]
        assert edge.dst_id == dst_id
        assert edge.edge_class == "reference"
        assert edge.confidence == "static_parse"
        assert edge.impact_reverse is False
        assert edge.impact_forward is False
        assert edge.path_allowed is False
    expected_refs = {item.role: item.evidence_ref for item in resolution().bindings}
    role_to_rel = {
        "primary": "primary_table",
        "detail": "detail_table",
        "info_join": "info_join",
        "one_to_one": "one_to_one_join",
        "lookup": "lookup_table",
    }
    for role, rel_type in role_to_rel.items():
        assert edges_by_type[rel_type].evidence_ref == expected_refs[role]


def test_sqlite_reads_one_dot_zero_and_one_dot_one_and_rejects_unknown(tmp_path):
    base_snapshot, base_nodes, base_edges = kg_build.build_core_graph(
        base_inputs(), built_at=BUILT_AT
    )
    base_target = write_direct(
        tmp_path / "base.sqlite", base_snapshot, base_nodes, base_edges
    )
    base_status = kg_sqlite.read_graph_status(base_target)
    assert base_status["schema_version"] == "1.0.0"
    assert base_status["edge_count"] == base_snapshot.edge_count

    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    directory = tmp_path / "graphs"
    directory.mkdir()
    generation, pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    status = kg_sqlite.read_graph_status(pointer)
    assert status["schema_version"] == "1.1.0"
    assert status["source_hash"] == snapshot.source_hash
    assert generation.name.startswith("innova_graph-1.1.0-")

    search = kg_sqlite.search_graph(
        pointer, kg_query.parse_search_request(query="form:274")
    )
    assert search["status"] == "ok"
    assert search["items"][0]["node_id"] == "form:274"

    connection = sqlite3.connect(str(generation))
    try:
        connection.execute(
            "UPDATE kg_snapshots SET schema_version = '9.9.9' WHERE snapshot_id = 1"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(KnowledgeGraphSchemaError):
        kg_sqlite.read_graph_status(pointer)


def test_assembly_digest_drift_changes_source_hash_deterministically():
    changed_identity = replace(IDENTITY, sha256="b" * 64)
    first_snapshot, _, _ = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    second_snapshot, _, _ = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    assert first_snapshot.source_hash == second_snapshot.source_hash

    drifted_snapshot, _, _ = kg_build.build_core_graph(
        enriched_inputs(winforms_assemblies=(changed_identity,)),
        built_at=BUILT_AT,
    )
    assert drifted_snapshot.source_hash != first_snapshot.source_hash

    other_identity = replace(IDENTITY, name="Other.Forms", sha256="c" * 64)
    ordered, _, _ = kg_build.build_core_graph(
        enriched_inputs(winforms_assemblies=(IDENTITY, other_identity)),
        built_at=BUILT_AT,
    )
    reordered, _, _ = kg_build.build_core_graph(
        enriched_inputs(winforms_assemblies=(other_identity, IDENTITY)),
        built_at=BUILT_AT,
    )
    assert ordered.source_hash == reordered.source_hash


def test_sql_bearing_forms_never_receive_winforms_edges():
    inputs = base_inputs(
        guiitems=(
            {
                "guiitem": 463,
                "displayname": "SQL report",
                "controllerextclass": "TFrmSqlReport",
                "controllerassemblyid": 7,
                "xmldata": (
                    "<DataRoot><Sql>SELECT * FROM dbo.proc_orders</Sql></DataRoot>"
                ),
            },
        ),
        winforms_resolutions=(resolution(form_id="form:463"),),
        winforms_assemblies=(IDENTITY,),
    )
    snapshot, nodes, edges = kg_build.build_core_graph(
        inputs, built_at=BUILT_AT
    )
    assert snapshot.schema_version == "1.1.0"
    form = node_map(nodes)["form:463"]
    attributes = attrs_of(form)
    assert attributes["has_sql"] is True
    assert "binding_status" not in attributes
    form_edges = [edge for edge in edges if edge.src_id == "form:463"]
    assert [edge.rel_type for edge in form_edges if edge.rel_type == "reads"] == [
        "reads"
    ]
    assert not any(
        edge.rel_type in WINFORMS_REL_TYPES for edge in form_edges
    )


def test_privacy_defense_in_depth_suppresses_denied_tables():
    denied_bindings = (
        binding("dbo.base_employees", "primary"),
        binding("dbo.base_groupmembers", "detail"),
        binding("dbo.base_employees", "lookup"),
    )
    denied_resolution = resolution(
        bindings=denied_bindings,
        primary_table="dbo.base_employees",
        detail_count=1,
        lookup_count=1,
    )
    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(denied_resolution,)),
        built_at=BUILT_AT,
    )
    form_edges = [
        edge
        for edge in edges
        if edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
    ]
    assert form_edges == []
    denied_targets = {
        edge.dst_id
        for edge in edges
        if edge.dst_id in {"table:dbo.base_employees", "table:dbo.base_groupmembers"}
    }
    assert denied_targets == set()
    attributes_json = node_map(nodes)["form:274"].attributes_json
    assert "base_employees" not in attributes_json
    assert "base_groupmembers" not in attributes_json
    assert json.loads(attributes_json)["binding_status"] == "resolved"

    mixed_resolution = resolution(
        bindings=(
            binding("dbo.proc_orders", "primary"),
            binding("dbo.base_employees", "info_join"),
            binding("dbo.base_groupmembers", "lookup"),
        ),
        primary_table="dbo.proc_orders",
        detail_count=0,
        lookup_count=1,
    )
    _, mixed_nodes, mixed_edges = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(mixed_resolution,)),
        built_at=BUILT_AT,
    )
    targets = {
        (edge.dst_id, edge.rel_type)
        for edge in mixed_edges
        if edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
    }
    assert targets == {("table:dbo.proc_orders", "primary_table")}
    mixed_json = node_map(mixed_nodes)["form:274"].attributes_json
    assert "base_employees" not in mixed_json
    assert "base_groupmembers" not in mixed_json


def test_hub_gating_uses_traversal_degree_for_lookup_edges(tmp_path):
    nodes = (
        make_node("table:dbo.proc_orders", "table"),
        make_node("form:reader"),
        make_node("form:leaf"),
        *tuple(make_node(f"form:lookup{i}") for i in range(60)),
    )
    edges = (
        make_edge(
            "form:reader",
            "table:dbo.proc_orders",
            "reads",
            impact_reverse=True,
            impact_forward=True,
        ),
        make_edge(
            "table:dbo.proc_orders",
            "form:leaf",
            "writes",
            impact_reverse=True,
            impact_forward=True,
        ),
        *tuple(
            make_edge(
                f"form:lookup{i}",
                "table:dbo.proc_orders",
                "lookup_table",
                confidence="static_parse",
                edge_class="reference",
                impact_reverse=False,
                impact_forward=False,
                path_allowed=False,
            )
            for i in range(60)
        ),
    )
    impact_request = kg_traversal.parse_impact_request(
        node_id="form:leaf", direction="reverse", max_depth=2
    )
    pure_impact = kg_traversal.compute_impact(nodes, edges, impact_request)
    assert [item["node_id"] for item in pure_impact["impacted_nodes"]] == [
        "table:dbo.proc_orders",
        "form:reader",
    ]
    table_entry = pure_impact["impacted_nodes"][0]
    assert table_entry["hub"] is False
    assert table_entry["degree"] == 62
    assert table_entry["traversal_degree"] == 2
    assert pure_impact["hub_skipped"] == []

    neighbors_request = kg_traversal.parse_neighbors_request(
        node_id="table:dbo.proc_orders", max_edges=200
    )
    pure_neighbors = kg_traversal.compute_neighbors(
        nodes, edges, neighbors_request
    )
    assert pure_neighbors["node"]["degree"] == 62
    assert pure_neighbors["node"]["traversal_degree"] == 2
    assert pure_neighbors["node"]["hub"] is False

    source_hash = compute_source_hash({"nodes": [n.node_id for n in nodes]})
    snapshot = build_snapshot_metadata(
        nodes,
        edges,
        built_at=BUILT_AT,
        source_hash=source_hash,
        pillars=("core",),
    )
    target = write_direct(tmp_path / "hub.sqlite", snapshot, nodes, edges)
    stored_impact = kg_sqlite.read_graph_impact(target, impact_request)
    stored_neighbors = kg_sqlite.read_graph_neighbors(target, neighbors_request)
    assert strip_snapshot(stored_impact) == pure_impact
    assert strip_snapshot(stored_neighbors) == pure_neighbors


def test_pure_and_sqlite_parity_with_winforms_edges(tmp_path):
    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    target = write_direct(tmp_path / "parity.sqlite", snapshot, nodes, edges)
    neighbor_scenarios = (
        {"node_id": "form:274"},
        {"node_id": "form:274", "direction": "out"},
        {"node_id": "form:274", "direction": "in"},
        {"node_id": "table:dbo.proc_orders", "max_edges": 200},
    )
    for kwargs in neighbor_scenarios:
        request = kg_traversal.parse_neighbors_request(**kwargs)
        pure = kg_traversal.compute_neighbors(nodes, edges, request)
        stored = kg_sqlite.read_graph_neighbors(target, request)
        assert strip_snapshot(stored) == pure

    impact_scenarios = (
        {
            "node_id": "table:dbo.proc_orders",
            "direction": "reverse",
            "max_depth": 2,
        },
        {
            "node_id": "table:dbo.proc_orderl",
            "direction": "reverse",
            "max_depth": 2,
        },
        {"node_id": "form:274", "direction": "forward", "max_depth": 2},
        {
            "node_id": "form:274",
            "target_node_id": "table:dbo.proc_orderl",
            "direction": "forward",
            "max_depth": 2,
        },
        {
            "node_id": "table:dbo.proc_orderl",
            "target_node_id": "form:274",
            "direction": "reverse",
            "max_depth": 2,
        },
        {
            "node_id": "form:274",
            "target_node_id": "table:dbo.proc_lookup",
            "direction": "forward",
            "max_depth": 2,
        },
        {
            "node_id": "form:274",
            "target_node_id": "table:dbo.base_partners",
            "direction": "forward",
            "max_depth": 2,
        },
    )
    for kwargs in impact_scenarios:
        request = kg_traversal.parse_impact_request(**kwargs)
        pure = kg_traversal.compute_impact(nodes, edges, request)
        stored = kg_sqlite.read_graph_impact(target, request)
        assert strip_snapshot(stored) == pure


def test_fts5_search_is_not_polluted_by_form_attributes(tmp_path):
    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(), built_at=BUILT_AT
    )
    form = node_map(nodes)["form:274"]
    assert "resolved" in form.attributes_json
    assert "5.9.4.0" in form.attributes_json
    assert form.search_text == normalize_search_text(
        form.node_id, form.code, form.name, form.kind, form.subsystem
    )
    assert "resolved" not in form.search_text
    assert "5.9.4.0" not in form.search_text

    target = write_direct(tmp_path / "fts.sqlite", snapshot, nodes, edges)
    resolved = kg_sqlite.search_graph(
        target, kg_query.parse_search_request(query="resolved")
    )
    assert resolved["items"] == []
    assert resolved["status"] == "no_matching_evidence"
    version = kg_sqlite.search_graph(
        target, kg_query.parse_search_request(query="5.9.4.0")
    )
    assert "form:274" not in {
        item["node_id"] for item in version["items"]
    }


def test_failed_candidate_generation_preserves_current_pointer(
    tmp_path, monkeypatch
):
    snapshot, nodes, edges = kg_build.build_core_graph(
        base_inputs(), built_at=BUILT_AT
    )
    directory = tmp_path / "graphs"
    directory.mkdir()
    kg_sqlite.publish_generation(directory, snapshot, nodes, edges)
    pointer = directory / "current.json"
    pointer_bytes = pointer.read_bytes()
    good_status = kg_sqlite.read_graph_status(pointer)

    candidate_snapshot, candidate_nodes, candidate_edges = (
        kg_build.build_core_graph(enriched_inputs(), built_at=BUILT_AT)
    )

    def fail_write(*args, **kwargs):
        raise KnowledgeGraphError("simulated candidate generation failure")

    monkeypatch.setattr(kg_sqlite, "write_snapshot", fail_write)
    with pytest.raises(KnowledgeGraphError):
        kg_sqlite.publish_generation(
            directory, candidate_snapshot, candidate_nodes, candidate_edges
        )
    assert pointer.read_bytes() == pointer_bytes
    assert kg_sqlite.read_graph_status(pointer) == good_status


def build_synthetic_winforms_assembly(
    *,
    assembly_name: str = "Synthetic.Forms",
    controller_name: str = "OrderForm",
    namespace: str = "Synthetic",
    table_name: str = "proc_orders",
) -> bytes:
    builder = PeBuilder(assembly_name)
    controller = builder.add_type_def(controller_name, namespace)
    desc_field = builder.add_field(controller, "descriptor")
    grid_field = builder.add_field(controller, "grid")
    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    grid_ref = builder.add_type_ref("GridControl", "Marel.Mp5.Base.UI")
    set_table = builder.add_member_ref(
        "type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1
    )
    set_grid = builder.add_member_ref(
        "type_ref", grid_ref, "set_DataTableName", SIG_SETTER_1
    )
    code = bytearray()
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr(table_name)
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_table))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", grid_field))
    code += builder.ldstr(table_name)
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_grid))
    code += b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code))
    return builder.build()


def make_fake_gac(tmp_path: Path) -> tuple[Path, bytes]:
    msil = tmp_path / "GAC_MSIL"
    version_dir = msil / "Synthetic.Forms" / "v4.0_5.9.4.0__abcdef0123456789"
    version_dir.mkdir(parents=True)
    data = build_synthetic_winforms_assembly()
    (version_dir / "Synthetic.Forms.dll").write_bytes(data)
    return msil, data


def test_enrich_inputs_with_winforms_gac_uses_fake_gac_and_parses_once(
    tmp_path, monkeypatch
):
    msil, data = make_fake_gac(tmp_path)
    inputs = base_inputs(
        guiitems=(
            {
                "guiitem": 274,
                "displayname": "Órdenes",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 7,
                "xmldata": "<DataRoot/>",
            },
        ),
    )
    counters = {"discover": 0, "extract": 0}
    original_discover = kg_gac.discover_gac_assemblies
    original_extract = kg_pe.extract_assembly_facts

    def counted_discover(*args, **kwargs):
        counters["discover"] += 1
        return original_discover(*args, **kwargs)

    def counted_extract(*args, **kwargs):
        counters["extract"] += 1
        return original_extract(*args, **kwargs)

    monkeypatch.setattr(kg_gac, "discover_gac_assemblies", counted_discover)
    monkeypatch.setattr(kg_pe, "extract_assembly_facts", counted_extract)

    enriched = kg_build.enrich_inputs_with_winforms_gac(
        inputs, version="5.9.4.0", gac_roots=(msil,)
    )
    assert counters == {"discover": 1, "extract": 1}
    assert len(enriched.winforms_resolutions) == 1
    form_resolution = enriched.winforms_resolutions[0]
    assert form_resolution.status == "resolved"
    assert form_resolution.primary_table == "dbo.proc_orders"
    assert form_resolution.bindings[0].table_id == "dbo.proc_orders"
    assert form_resolution.bindings[0].role == "primary"
    assert form_resolution.assembly_identity.name == "Synthetic.Forms"
    assert form_resolution.assembly_identity.version == "5.9.4.0"
    assert (
        form_resolution.assembly_identity.sha256
        == hashlib.sha256(data).hexdigest()
    )
    assert len(enriched.winforms_assemblies) == 1
    assert enriched.winforms_assemblies[0].sha256 == hashlib.sha256(data).hexdigest()

    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched, built_at=BUILT_AT
    )
    assert snapshot.schema_version == "1.1.0"
    assert "winforms" in snapshot.pillars
    assert attrs_of(node_map(nodes)["form:274"])["binding_status"] == "resolved"
    assert any(
        edge.src_id == "form:274"
        and edge.dst_id == "table:dbo.proc_orders"
        and edge.rel_type == "primary_table"
        for edge in edges
    )


def test_enrich_inputs_with_winforms_gac_missing_gac_is_source_unavailable(
    tmp_path,
):
    missing = tmp_path / "missing-gac"
    enriched = kg_build.enrich_inputs_with_winforms_gac(
        base_inputs(), version="5.9.4.0", gac_roots=(missing,)
    )
    assert enriched.winforms_resolutions
    assert all(
        item.status == "source_unavailable"
        for item in enriched.winforms_resolutions
    )
    assert enriched.winforms_assemblies == ()
    snapshot, nodes, edges = kg_build.build_core_graph(
        enriched, built_at=BUILT_AT
    )
    assert snapshot.schema_version == "1.1.0"
    assert attrs_of(node_map(nodes)["form:274"])["binding_status"] == (
        "source_unavailable"
    )
    assert not any(
        edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
        for edge in edges
    )


def test_cli_accepts_optional_winforms_gac_version(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    monkeypatch.setattr(
        kg_sql_loader,
        "load_core_graph_inputs_from_env",
        lambda: base_inputs(),
    )
    calls = {}

    def fake_enrich(inputs, *, version, gac_roots=None):
        calls["version"] = version
        return replace(
            inputs,
            winforms_resolutions=(resolution(),),
            winforms_assemblies=(IDENTITY,),
        )

    monkeypatch.setattr(kg_build, "enrich_inputs_with_winforms_gac", fake_enrich)
    code = kg_build.main(
        [
            "--out-dir",
            str(tmp_path),
            "--pillars",
            "core",
            "--winforms-gac-version",
            "5.9.4.0",
        ]
    )
    assert code == 0
    assert calls["version"] == "5.9.4.0"
    summary = json.loads(capsys.readouterr().out)
    assert summary["schema_version"] == "1.1.0"
    assert "winforms" in summary["pillars"]


def write_gac_assembly(
    root: Path,
    name: str,
    data: bytes,
    *,
    version: str = "5.9.4.0",
    token: str = "abcdef0123456789",
) -> None:
    version_dir = root / name / f"v4.0_{version}__{token}"
    version_dir.mkdir(parents=True, exist_ok=True)
    (version_dir / f"{name}.dll").write_bytes(data)


def test_privacy_defense_in_depth_suppresses_denied_parents_and_reasons():
    resolution_with_denied_parent = resolution(
        bindings=(
            binding("dbo.proc_orders", "primary"),
            binding(
                "dbo.proc_orderl",
                "detail",
                parent_table_id="dbo.base_employees",
            ),
            binding("dbo.base_groupmembers", "lookup"),
        ),
        reason_codes=(
            "dbo.base_employees",
            "password=leak",
            "unresolved_lookup",
        ),
    )
    _, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(resolution_with_denied_parent,)),
        built_at=BUILT_AT,
    )
    assert {
        (edge.dst_id, edge.rel_type)
        for edge in edges
        if edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
    } == {("table:dbo.proc_orders", "primary_table")}
    attributes_json = node_map(nodes)["form:274"].attributes_json
    attributes = json.loads(attributes_json)
    assert attributes["detail_count"] == 0
    assert attributes["lookup_count"] == 0
    assert attributes["binding_reasons"] == ["unresolved_lookup"]
    for forbidden in (
        "base_employees",
        "base_groupmembers",
        "password=leak",
    ):
        assert forbidden not in attributes_json

    suppressed_primary = resolution(
        bindings=(
            binding("dbo.base_employees", "primary"),
            binding(
                "dbo.proc_other",
                "detail",
                parent_table_id="dbo.base_employees",
            ),
        ),
        primary_table="dbo.base_employees",
    )
    _, nodes2, edges2 = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(suppressed_primary,)),
        built_at=BUILT_AT,
    )
    assert [
        edge
        for edge in edges2
        if edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
    ] == []
    attributes2 = json.loads(node_map(nodes2)["form:274"].attributes_json)
    assert "base_employees" not in json.dumps(attributes2)
    assert "primary_table" not in attributes2
    assert attributes2["detail_count"] == 0
    assert attributes2["lookup_count"] == 0


def test_assembly_version_only_populated_from_verified_identity():
    from types import SimpleNamespace

    fake_identity = SimpleNamespace(
        name="Synthetic.Forms",
        version="5.9.4.0",
        public_key_token=None,
        architecture="msil",
        sha256="b" * 64,
    )
    _, nodes, _ = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(resolution(identity=fake_identity),)),
        built_at=BUILT_AT,
    )
    assert "assembly_version" not in attrs_of(node_map(nodes)["form:274"])
    for bad_version in ("apikey", "x-192.0.2.1"):
        _, bad_nodes, _ = kg_build.build_core_graph(
            enriched_inputs(
                winforms_resolutions=(
                    resolution(identity=replace(IDENTITY, version=bad_version)),
                )
            ),
            built_at=BUILT_AT,
        )
        assert "assembly_version" not in attrs_of(node_map(bad_nodes)["form:274"])


def test_malformed_declared_assembly_never_falls_back_to_other_assembly(tmp_path):
    msil = tmp_path / "GAC_MSIL"
    write_gac_assembly(msil, "Synthetic.Bad", b"not a pe file")
    write_gac_assembly(
        msil,
        "Synthetic.Forms",
        build_synthetic_winforms_assembly(assembly_name="Synthetic.Forms"),
    )
    inputs = base_inputs(
        guiitems=(
            {
                "guiitem": 500,
                "displayname": "Malformed declared",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 7,
            },
            {
                "guiitem": 501,
                "displayname": "Valid declared",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 8,
            },
        ),
        assemblies=(
            {"id": 7, "assemblyname": "Synthetic.Bad", "partialname": "Synthetic.Bad"},
            {
                "id": 8,
                "assemblyname": "Synthetic.Forms",
                "partialname": "Synthetic.Forms",
            },
        ),
        tables=({"schema": "dbo", "table": "proc_orders"},),
    )
    enriched = kg_build.enrich_inputs_with_winforms_gac(
        inputs, version="5.9.4.0", gac_roots=(msil,)
    )
    by_form = {item.form_id: item for item in enriched.winforms_resolutions}
    assert by_form["form:500"].status == "source_unavailable"
    assert by_form["form:500"].bindings == ()
    assert by_form["form:500"].primary_table is None
    assert by_form["form:501"].status == "resolved"
    assert by_form["form:501"].primary_table == "dbo.proc_orders"
    assert [item.name for item in enriched.winforms_assemblies] == [
        "Synthetic.Forms"
    ]


def test_missing_assembly_only_marks_its_own_forms_unavailable(tmp_path):
    msil = tmp_path / "GAC_MSIL"
    write_gac_assembly(
        msil,
        "Synthetic.Forms",
        build_synthetic_winforms_assembly(assembly_name="Synthetic.Forms"),
    )
    inputs = base_inputs(
        guiitems=(
            {
                "guiitem": 510,
                "displayname": "Present assembly",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 7,
            },
            {
                "guiitem": 511,
                "displayname": "Missing assembly",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 8,
            },
        ),
        assemblies=(
            {
                "id": 7,
                "assemblyname": "Synthetic.Forms",
                "partialname": "Synthetic.Forms",
            },
            {
                "id": 8,
                "assemblyname": "Synthetic.Missing",
                "partialname": "Synthetic.Missing",
            },
        ),
        tables=({"schema": "dbo", "table": "proc_orders"},),
    )
    enriched = kg_build.enrich_inputs_with_winforms_gac(
        inputs, version="5.9.4.0", gac_roots=(msil,)
    )
    by_form = {item.form_id: item for item in enriched.winforms_resolutions}
    assert by_form["form:510"].status == "resolved"
    assert by_form["form:510"].primary_table == "dbo.proc_orders"
    assert by_form["form:511"].status == "source_unavailable"
    assert by_form["form:511"].bindings == ()


def test_build_defense_in_depth_suppresses_transitive_privacy_orphans():
    chain_resolution = resolution(
        bindings=(
            binding("dbo.proc_orders", "primary"),
            binding(
                "dbo.base_employees",
                "detail",
                parent_table_id="dbo.proc_orders",
            ),
            binding(
                "dbo.proc_orderl",
                "detail",
                parent_table_id="dbo.base_employees",
            ),
            binding(
                "dbo.proc_other",
                "detail",
                parent_table_id="dbo.proc_orderl",
            ),
        ),
        primary_table="dbo.proc_orders",
        detail_count=3,
    )
    _, nodes, edges = kg_build.build_core_graph(
        enriched_inputs(winforms_resolutions=(chain_resolution,)),
        built_at=BUILT_AT,
    )
    assert {
        (edge.dst_id, edge.rel_type)
        for edge in edges
        if edge.src_id == "form:274" and edge.rel_type in WINFORMS_REL_TYPES
    } == {("table:dbo.proc_orders", "primary_table")}
    attributes = attrs_of(node_map(nodes)["form:274"])
    assert attributes["detail_count"] == 0


def test_unresolved_or_malformed_declared_assembly_id_fails_closed(tmp_path):
    msil = tmp_path / "GAC_MSIL"
    write_gac_assembly(
        msil,
        "Synthetic.Forms",
        build_synthetic_winforms_assembly(assembly_name="Synthetic.Forms"),
    )
    inputs = base_inputs(
        guiitems=(
            {
                "guiitem": 520,
                "displayname": "Nonexistent assembly id",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 999999,
            },
            {
                "guiitem": 521,
                "displayname": "Malformed assembly id",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": "not-an-id",
            },
            {
                "guiitem": 522,
                "displayname": "Malformed assembly row",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 9,
            },
            {
                "guiitem": 523,
                "displayname": "Valid assembly id",
                "controllerextclass": "OrderForm",
                "controllerassemblyid": 7,
            },
        ),
        assemblies=(
            {
                "id": 7,
                "assemblyname": "Synthetic.Forms",
                "partialname": "Synthetic.Forms",
            },
            {
                "id": 9,
                "assemblyname": "",
                "partialname": "",
            },
        ),
        tables=({"schema": "dbo", "table": "proc_orders"},),
    )
    enriched = kg_build.enrich_inputs_with_winforms_gac(
        inputs, version="5.9.4.0", gac_roots=(msil,)
    )
    by_form = {item.form_id: item for item in enriched.winforms_resolutions}
    for form_id in ("form:520", "form:521", "form:522"):
        assert by_form[form_id].status == "source_unavailable"
        assert by_form[form_id].bindings == ()
        assert by_form[form_id].primary_table is None
    assert by_form["form:523"].status == "resolved"
    assert by_form["form:523"].primary_table == "dbo.proc_orders"


