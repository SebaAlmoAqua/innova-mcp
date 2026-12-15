"""Tests for the hardened pure core graph builder, loader and CLI."""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from innova_reader import kg_build, kg_model, kg_sqlite, kg_sql_loader
from innova_reader.kg_build import (
    CoreGraphInputs,
    build_core_graph,
    extract_sql_table_refs,
    graph_build_allowed,
    safe_parse_xml,
)
from innova_reader.kg_model import (
    GraphEdge,
    GraphNode,
    KnowledgeGraphError,
    KnowledgeGraphValidationError,
)

BUILT_AT = "2026-12-15T12:00:00+00:00"


def node_map(nodes):
    return {node.node_id: node for node in nodes}


def edge_set(edges):
    return {(edge.src_id, edge.dst_id, edge.rel_type) for edge in edges}


def attrs_of(node):
    return json.loads(node.attributes_json)


def sample_core_inputs(**overrides):
    values = {
        "guis": ({"gui": 1, "name": "Menú principal", "active": True},),
        "guinodes": (
            {
                "guinode": 100,
                "parent": None,
                "gui": 1,
                "sequence": 10,
                "active": True,
                "displayname": "  Producción\u00a0 ",
                "guiitem": None,
            },
            {
                "guinode": 751,
                "parent": 100,
                "gui": 1,
                "sequence": 20,
                "active": True,
                "displayname": "Órdenes de Producción",
                "guiitem": 463,
                "application": 11,
            },
        ),
        "guiitems": (
            {
                "guiitem": 463,
                "controllerextclass": " TFrmProductionOrders ",
                "assembly": 7,
                "xmldata": (
                    "<DataRoot><Sql>SELECT * FROM dbo.proc_packs "
                    "JOIN view_ordenesredespachos v ON 1 = 1</Sql></DataRoot>"
                ),
            },
        ),
        "assemblies": (
            {"assembly": 7, "name": "Production assembly", "partialname": "DrvAssembly"},
        ),
        "applications": ({"application": 11, "name": "Production app"},),
        "dashboards": ({"dashboard": 21, "name": "Plant dashboard"},),
        "dashcomponents": (
            {"id": 1, "dashboard": 21, "name": "Production chart"},
        ),
        "criterias": (
            {
                "criteria": 31,
                "name": "Active lots",
                "sqltext": "SELECT * FROM dbo.proc_lots WHERE active = 1",
            },
        ),
        "criteriadeps": (
            {
                "id": 41,
                "criteria": 31,
                "sqlwhereaddition": "AND lot IN (SELECT lot FROM extdb.other.lots)",
            },
        ),
        "tables": (
            {"schema": "dbo", "table": "proc_packs", "approx_rows": 100000},
            {"schema": "dbo", "table": "proc_lots", "approx_rows": 500},
        ),
        "base_objects": (
            {"tablename": "proc_packs", "idcolumn": "pack_id", "prefix": "pack"},
            {"tablename": "stale_table", "idcolumn": "id", "prefix": "stale"},
        ),
        "excolumns": (
            {
                "id": 51,
                "tablename": "proc_packs",
                "columnname": "custom_flag",
                "lookupquery": "SELECT * FROM dbo.proc_lots",
            },
            {
                "id": 52,
                "tablename": "proc_packs",
                "columnname": "custom_stale",
                "lookupquery": None,
            },
        ),
        "custom_columns": (
            {
                "schema": "dbo",
                "table": "proc_packs",
                "column": "custom_flag",
                "data_type": "bit",
            },
            {
                "schema": "dbo",
                "table": "proc_packs",
                "column": "custom_extra",
                "data_type": "int",
            },
        ),
        "departments": ({"department": 1, "name": "Processing"},),
        "sections": (
            {"section": 2, "department": 1, "name": "Filleting section"},
        ),
        "prunits": (
            {"prunit": 15, "section": 2, "name": "Process unit 15"},
            {"prunit": 16, "section": 2, "name": "Process unit 16"},
        ),
        "stations": (
            {"station": 3, "prunit": 15, "name": "Station 3", "active": True},
        ),
        "xactpaths": (
            {
                "xactpath": 1,
                "srcprunit": 15,
                "dstprunit": 16,
                "name": "Main flow",
            },
            {
                "xactpath": 2,
                "srcprunit": 15,
                "dstprunit": 15,
                "name": "Loop flow",
            },
        ),
        "configtables": (
            {
                "configtable": 9,
                "prunit": 15,
                "tablename": "proc_lots",
                "name": "Unit config",
            },
        ),
        "appprunits": ({"id": 1, "application": 11, "prunit": 15},),
        "appdevices": ({"id": 2, "application": 11, "device": 101},),
        "devices": (
            {
                "device": 101,
                "name": "Balanza Recepción",
                "active": True,
                "devicetype": 177,
                "router": 20,
                "assembly": 7,
            },
        ),
        "devicetypes": (
            {"devicetype": 177, "name": "Scale type", "devicefamily": 5},
        ),
        "devicefamilies": ({"devicefamily": 5, "name": "Weighing"},),
        "sysprograms": (
            {"sysprogram": 20, "name": "Device router", "active": True},
        ),
        "schprograms": (
            {
                "schprogram": 22,
                "name": "Scheduled job",
                "cron": "0 0 * * *",
                "active": True,
            },
        ),
        "spinterfaces": (
            {"spinterface": 61, "sysprogram": 20, "name": "Router interface"},
        ),
        "alarms": (
            {"alarm": 71, "name": "Scale offline", "device": 101},
            {"alarm": 72, "name": "Router down", "sysprogram": 20},
        ),
        "unitops": (
            {
                "unitop": 104,
                "name": "Pack unit operation",
                "opdef": (
                    "<Operation>"
                    '<ExecuteScript ScriptId="21"/>'
                    '<ExecuteCustomQuery Query="SELECT * FROM dbo.proc_packs WHERE x = 1"/>'
                    '<CustomOperation PartialName="DrvAssembly"/>'
                    "<PrintOperation/>"
                    "</Operation>"
                ),
            },
        ),
        "unitopsets": ({"unitopset": 81, "name": "Packaging set"},),
        "unitopsetl": (
            {"id": 1, "unitopset": 81, "unitop": 104},
            {"id": 2, "unitopset": 999, "unitop": 104},
        ),
        "scripts": (
            {
                "script": 21,
                "scripttype": 2,
                "name": "Pack script",
                "scripttext": "conn.execute('SELECT * FROM dbo.proc_packs')",
            },
            {
                "script": 23,
                "scripttype": 4,
                "name": "Label empty",
                "scripttext": "",
            },
            {
                "script": 24,
                "scripttype": 5,
                "name": "Xslt script",
                "scripttext": "<xsl:stylesheet/>",
            },
            {
                "script": 25,
                "scripttype": 99,
                "name": "Other script",
                "scripttext": "print('x')",
            },
        ),
    }
    values.update(overrides)
    return CoreGraphInputs(**values)


def test_graph_build_allowed_uses_truthy_env():
    assert kg_build.GRAPH_BUILD_ENV == "INNOVA_GRAPH_BUILD"
    assert kg_build.GRAPH_OUT_DIR_ENV == "INNOVA_GRAPH_OUT_DIR"
    assert kg_build.VALID_PILLARS == (
        "core",
        "layouts",
        "integrations",
        "operations",
    )
    for value in ("1", "true", "TRUE", "yes", "on", " On "):
        assert graph_build_allowed({"INNOVA_GRAPH_BUILD": value}) is True
    for value in (None, "", "0", "false", "no", "off", "random"):
        environ = {} if value is None else {"INNOVA_GRAPH_BUILD": value}
        assert graph_build_allowed(environ) is False


def test_safe_parse_xml_rejects_dtd_and_entity_declarations():
    for payload in (
        '<!DOCTYPE root [<!ENTITY x "y">]><root>&x;</root>',
        '<root><!ENTITY x "y"></root>',
        '<!doctype root><root/>',
        '<root/><!entity x "y">',
    ):
        with pytest.raises(KnowledgeGraphValidationError):
            safe_parse_xml(payload)


def test_safe_parse_xml_enforces_caps_and_returns_none_for_malformed():
    with pytest.raises(KnowledgeGraphValidationError):
        safe_parse_xml("<root>" + ("x" * 100) + "</root>", max_bytes=20)

    nested = "<a><b><c><d/></c></b></a>"
    with pytest.raises(KnowledgeGraphValidationError):
        safe_parse_xml(nested, max_depth=2)

    wide = "<root><a/><b/><c/><d/></root>"
    with pytest.raises(KnowledgeGraphValidationError):
        safe_parse_xml(wide, max_elements=3)

    assert safe_parse_xml("") is None
    assert safe_parse_xml("   ") is None
    assert safe_parse_xml("<root><broken></root>") is None

    parsed = safe_parse_xml("<root><!-- ignored --><child/></root>")
    assert isinstance(parsed, ET.Element)
    assert parsed.tag == "root"
    assert [child.tag for child in parsed] == ["child"]

    try:
        safe_parse_xml("<root>" + ("x" * 100) + "</root>", max_bytes=20)
    except KnowledgeGraphValidationError as exc:
        assert "x" * 20 not in str(exc)


def test_extract_sql_table_refs_is_comment_and_string_aware():
    sql = """
    -- FROM fake_comment
    SELECT 'FROM fake_string', 'it''s FROM fake_quote'
    FROM dbo.proc_packs AS p
    JOIN [dbo].[proc_lots] AS l ON l.lot = p.lot
    JOIN #tmp temp ON 1 = 1
    JOIN @table_var v ON 1 = 1
    /* JOIN secret_block */
    JOIN extdb..proc_ext AS e ON 1 = 1
    """
    local, external, unresolved = extract_sql_table_refs(
        sql, {"proc_packs", "proc_lots"}
    )
    assert local == {"dbo.proc_packs", "dbo.proc_lots"}
    assert external == {"extdb.dbo.proc_ext"}
    assert unresolved == set()


def test_extract_sql_table_refs_excludes_ctes_handles_nbsp_and_external_dbs():
    sql = (
        "WITH recent AS (SELECT * FROM dbo.proc_packs),"
        " other AS (SELECT * FROM proc_lots)"
        " SELECT * FROM recent JOIN other ON 1 = 1"
        " JOIN view_ordenesredespachos v ON 1 = 1"
        " JOIN frigorifico.dbo.t f ON 1 = 1"
        " JOIN pdsnt.dbo.x x ON 1 = 1"
        " JOIN historico_magallanes.dbo.proc_materials m ON 1 = 1"
        " JOIN\u00a0proc_skills s ON 1 = 1"
    )
    local, external, unresolved = extract_sql_table_refs(
        sql, {"proc_packs", "proc_lots", "proc_materials"}
    )
    assert local == {
        "dbo.proc_packs",
        "dbo.proc_lots",
        "dbo.proc_materials",
    }
    assert external == {"frigorifico.dbo.t", "pdsnt.dbo.x"}
    assert unresolved == {"view_ordenesredespachos", "proc_skills"}
    assert "recent" not in unresolved
    assert "other" not in unresolved


def test_build_core_graph_pillar_one_ui_reports_and_criteria():
    snapshot, nodes, edges = build_core_graph(
        sample_core_inputs(), built_at=BUILT_AT
    )
    by_id = node_map(nodes)
    rels = edge_set(edges)

    assert snapshot.demo is False
    assert snapshot.pillars == ("core",)
    assert snapshot.built_at == BUILT_AT
    assert snapshot.node_count == len(nodes)
    assert snapshot.edge_count == len(edges)

    assert by_id["gui:1"].name == "Menú principal"
    assert by_id["menu_node:100"].name == "Producción"
    assert by_id["menu_node:751"].name == "Órdenes de Producción"
    assert by_id["form:463"].code == "TFrmProductionOrders"
    assert by_id["assembly:7"].kind == "assembly"
    assert by_id["application:11"].kind == "application"
    assert by_id["dashboard:21"].kind == "dashboard"
    assert by_id["dashboard_component:1"].name == "Production chart"
    assert by_id["criteria:31"].kind == "criteria"

    assert ("gui:1", "menu_node:100", "contains") in rels
    assert ("menu_node:100", "menu_node:751", "child_of") in rels
    assert ("menu_node:751", "form:463", "opens") in rels
    assert ("form:463", "assembly:7", "controlled_by") in rels
    assert ("menu_node:751", "application:11", "belongs_to_app") in rels
    assert ("dashboard:21", "dashboard_component:1", "contains") in rels

    sql_text = (
        "SELECT * FROM dbo.proc_packs "
        "JOIN view_ordenesredespachos v ON 1 = 1"
    )
    expected_sha = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()
    form_attrs = attrs_of(by_id["form:463"])
    assert form_attrs["has_sql"] is True
    assert form_attrs["sql_sha256"] == expected_sha
    assert form_attrs["sql_table_count"] == 2
    assert ("form:463", "table:dbo.proc_packs", "reads") in rels
    assert (
        "form:463",
        "unresolved_object:view_ordenesredespachos",
        "reads",
    ) in rels
    read_edges = [
        edge
        for edge in edges
        if edge.src_id == "form:463" and edge.rel_type == "reads"
    ]
    assert read_edges
    assert all(edge.confidence == "static_parse" for edge in read_edges)
    assert all(edge.edge_class == "dependency" for edge in read_edges)
    assert all(edge.impact_reverse is True for edge in read_edges)

    criteria_attrs = attrs_of(by_id["criteria:31"])
    assert criteria_attrs["has_sql"] is True
    assert "sql_sha256" in criteria_attrs
    assert ("criteria:31", "table:dbo.proc_lots", "reads") in rels
    assert ("criteria:31", "external_table:extdb.other.lots", "reads") in rels

    blob = json.dumps(
        [
            {"attributes": attrs_of(node)}
            for node in nodes
        ]
    )
    assert "SELECT" not in blob
    assert "Sql" not in blob


def test_build_core_graph_pillar_two_schema_drift_and_columns():
    _, nodes, edges = build_core_graph(sample_core_inputs(), built_at=BUILT_AT)
    by_id = node_map(nodes)
    rels = edge_set(edges)

    packs = by_id["table:dbo.proc_packs"]
    lots = by_id["table:dbo.proc_lots"]
    assert attrs_of(packs)["approx_rows"] == 100000
    assert attrs_of(packs)["is_transactional"] is True
    assert attrs_of(packs)["idcolumn"] == "pack_id"
    assert attrs_of(packs)["prefix"] == "pack"
    assert attrs_of(lots)["approx_rows"] == 500
    assert attrs_of(lots)["is_transactional"] is False

    stale = by_id["table:dbo.stale_table"]
    assert attrs_of(stale)["base_object_stale"] is True

    aligned = by_id["column:dbo.proc_packs.custom_flag"]
    stale_col = by_id["column:dbo.proc_packs.custom_stale"]
    unregistered = by_id["column:dbo.proc_packs.custom_extra"]

    assert aligned.tier == "column"
    assert stale_col.tier == "column"
    assert unregistered.tier == "column"
    assert attrs_of(aligned)["registry_drift"] == "aligned"
    assert attrs_of(aligned)["data_type"] == "bit"
    assert attrs_of(stale_col)["registry_drift"] == "stale_registry"
    assert attrs_of(unregistered)["registry_drift"] == "unregistered"
    assert attrs_of(unregistered)["data_type"] == "int"

    assert ("table:dbo.proc_packs", aligned.node_id, "has_column") in rels
    assert ("table:dbo.proc_packs", stale_col.node_id, "has_column") in rels
    assert ("table:dbo.proc_packs", unregistered.node_id, "has_column") in rels

    lookup_attrs = attrs_of(aligned)
    assert lookup_attrs["has_sql"] is True
    assert lookup_attrs["sql_table_count"] == 1
    assert ("column:dbo.proc_packs.custom_flag", "table:dbo.proc_lots", "reads") in rels

    blob = json.dumps([attrs_of(node) for node in nodes])
    assert "lookupquery" not in blob.lower()
    assert "SELECT * FROM" not in blob


def test_build_core_graph_pillar_three_topology_flow_devices_and_services():
    _, nodes, edges = build_core_graph(sample_core_inputs(), built_at=BUILT_AT)
    by_id = node_map(nodes)
    rels = edge_set(edges)

    assert ("department:1", "section:2", "contains") in rels
    assert ("section:2", "prunit:15", "contains") in rels
    assert ("prunit:15", "station:3", "contains") in rels

    assert ("prunit:15", "xactpath:1", "flows_via") in rels
    assert ("xactpath:1", "prunit:16", "flows_to") in rels
    assert ("prunit:15", "xactpath:2", "flows_via") in rels
    assert ("xactpath:2", "prunit:15", "flows_to") in rels
    flow_edges = [
        edge for edge in edges if edge.src_id == "xactpath:2" or edge.dst_id == "xactpath:2"
    ]
    assert all(edge.edge_class == "data_flow" for edge in flow_edges)

    assert any(
        edge.src_id == "prunit:15" and edge.dst_id == "configtable:9"
        for edge in edges
    )
    assert ("configtable:9", "table:dbo.proc_lots", "reads") in rels or any(
        edge.src_id == "configtable:9" and edge.dst_id == "table:dbo.proc_lots"
        for edge in edges
    )
    assert any(
        edge.src_id == "application:11" and edge.dst_id == "prunit:15"
        for edge in edges
    )
    assert any(
        edge.src_id == "application:11" and edge.dst_id == "device:101"
        for edge in edges
    )

    assert ("device:101", "device_type:177", "has_type") in rels
    assert ("device_type:177", "device_family:5", "belongs_to_family") in rels
    assert ("device:101", "assembly:7", "driver_assembly") in rels
    assert ("device:101", "sysprogram:20", "routes_via") in rels
    routes = [
        edge
        for edge in edges
        if edge.src_id == "device:101" and edge.rel_type == "routes_via"
    ]
    assert routes[0].confidence == "config_join"
    assert routes[0].edge_class == "dependency"
    assert routes[0].impact_reverse is True

    assert ("sysprogram:20", "sp_interface:61", "exposes_interface") in rels
    assert ("alarm:71", "device:101", "monitors") in rels
    assert ("alarm:72", "sysprogram:20", "monitors") in rels
    assert attrs_of(by_id["schprogram:22"])["has_cron"] is True

    assert not any(
        edge.src_id.startswith("station:") and edge.dst_id.startswith("unitop")
        for edge in edges
    )
    assert not any(
        edge.src_id.startswith("prunit:") and edge.dst_id.startswith("device:")
        for edge in edges
    )


def test_build_core_graph_unitops_sets_and_scripts():
    _, nodes, edges = build_core_graph(sample_core_inputs(), built_at=BUILT_AT)
    by_id = node_map(nodes)
    rels = edge_set(edges)

    unitop = by_id["unitop:104"]
    attrs = attrs_of(unitop)
    assert attrs["has_opdef"] is True
    assert attrs["has_print_op"] is True
    assert attrs["has_custom_query"] is True
    assert attrs["custom_query_table_count"] == 1
    assert 999 in attrs["orphan_unitopsets"]

    assert ("unitop:104", "script:21", "executes_script") in rels
    script_edges = [
        edge for edge in edges if edge.rel_type == "executes_script"
    ]
    assert len(script_edges) == 1
    assert script_edges[0].confidence == "static_parse"
    assert script_edges[0].edge_class == "dependency"
    assert script_edges[0].impact_reverse is True
    assert script_edges[0].impact_forward is True
    assert ("unitop:104", "table:dbo.proc_packs", "reads") in rels
    assert ("unitop:104", "assembly:7", "uses_assembly") in rels

    assert ("unitopset:81", "unitop:104", "contains_unitop") in rels
    assert not any(
        edge.src_id == "unitopset:999" for edge in edges
    )

    script21 = attrs_of(by_id["script:21"])
    assert script21["script_kind"] == "ironpython_unitop"
    assert script21["body_empty"] is False
    assert ("script:21", "table:dbo.proc_packs", "references_table") in rels
    refs = [
        edge for edge in edges if edge.rel_type == "references_table"
    ]
    assert len(refs) == 1
    assert refs[0].confidence == "static_parse"
    assert refs[0].edge_class == "dependency"
    assert refs[0].impact_reverse is True

    assert attrs_of(by_id["script:23"])["script_kind"] == "label_expression"
    assert attrs_of(by_id["script:23"])["body_empty"] is True
    assert attrs_of(by_id["script:24"])["script_kind"] == "xslt"
    assert attrs_of(by_id["script:24"])["body_empty"] is False
    assert attrs_of(by_id["script:25"])["script_kind"] == "other"
    assert attrs_of(by_id["script:25"])["body_empty"] is False

    blob = json.dumps([attrs_of(node) for node in nodes])
    assert "conn.execute" not in blob
    assert "<xsl:stylesheet" not in blob
    assert "print('x')" not in blob


def test_build_core_graph_trims_padding_tolerates_duplicates_and_unsafe_text():
    inputs = CoreGraphInputs(
        guiitems=(
            {
                "guiitem": 1,
                "controllerextclass": "  TFrmSame  ",
                "xmldata": None,
            },
            {
                "guiitem": 2,
                "controllerextclass": "TFrmSame",
                "xmldata": None,
            },
            {
                "guiitem": 77,
                "controllerextclass": "10.99.88.77",
                "name": "C:\\Users\\secret\\file.py",
                "xmldata": None,
            },
        ),
        devices=(
            {
                "device": 5,
                "name": "\\\\corp\\share\\secret",
                "active": True,
            },
        ),
        sysprograms=(
            {
                "sysprogram": 6,
                "name": "alice@corp.com",
                "dbpassword": "DBPASS-SENTINEL",
                "dbuser": "sa",
                "computer": "host",
                "directory": "C:\\Users\\secret",
                "parameters": "secret",
                "executable": "C:\\secret.exe",
            },
        ),
    )
    _, nodes, edges = build_core_graph(inputs, built_at=BUILT_AT)
    by_id = node_map(nodes)

    assert by_id["form:1"].code == "TFrmSame"
    assert by_id["form:2"].code == "TFrmSame"
    assert by_id["form:1"].node_id != by_id["form:2"].node_id
    assert by_id["form:1"].name == "TFrmSame"

    unsafe_form = by_id["form:77"]
    assert unsafe_form.code is None
    assert unsafe_form.name == "form 77"
    assert by_id["device:5"].name == "device 5"
    assert by_id["sysprogram:6"].name == "sysprogram 6"

    blob = json.dumps(
        [
            {
                "node_id": node.node_id,
                "name": node.name,
                "code": node.code,
                "attributes": attrs_of(node),
            }
            for node in nodes
        ]
    ) + json.dumps(
        [edge.evidence_ref for edge in edges]
    )
    for sentinel in (
        "10.99.88.77",
        "C:\\\\Users",
        "\\\\corp",
        "alice@corp.com",
        "DBPASS-SENTINEL",
        "dbpassword",
    ):
        assert sentinel not in blob


def test_build_core_graph_sqlite_bytes_contain_no_poisoned_sentinels(tmp_path):
    poisoned_xml = (
        "<DataRoot>"
        "<Sql>SELECT * FROM secret_table WHERE owner = 'alice@corp.com'</Sql>"
        "<DatabaseConnectionString>Server=10.99.88.77;Pwd=SECRETPWD</DatabaseConnectionString>"
        "<EncryptionPassword>SECRETENC</EncryptionPassword>"
        "</DataRoot>"
    )
    inputs = CoreGraphInputs(
        guiitems=(
            {
                "guiitem": 10,
                "controllerextclass": "dbpassword",
                "name": "10.99.88.77",
                "xmldata": poisoned_xml,
            },
        ),
        guinodes=(
            {
                "guinode": 11,
                "parent": None,
                "gui": 1,
                "sequence": 1,
                "active": True,
                "displayname": "\\\\corp\\share\\secret",
                "guiitem": 10,
            },
        ),
        devices=(
            {
                "device": 12,
                "name": "C:\\Users\\secret\\file.py",
                "active": True,
                "address": "10.99.88.77",
                "serial": "SERIAL-SENTINEL",
                "xmldata": "<DatabaseConnectionString>SECRET</DatabaseConnectionString>",
                "router": 13,
            },
        ),
        sysprograms=(
            {
                "sysprogram": 13,
                "name": "alice@corp.com",
                "dbpassword": "dbpassword-sentinel-value",
                "dbuser": "DBUSER-SENTINEL",
                "computer": "HOST-SENTINEL",
                "directory": "DIR-SENTINEL",
                "parameters": "PARAM-SENTINEL",
                "executable": "EXE-SENTINEL",
            },
        ),
        spinterfaces=(
            {
                "spinterface": 14,
                "sysprogram": 13,
                "name": "Interface 14",
                "port": "PORT-SENTINEL",
            },
        ),
        scripts=(
            {
                "script": 15,
                "scripttype": 2,
                "name": "Script 15",
                "scripttext": (
                    "SELECT * FROM secret_table WHERE email = 'alice@corp.com'"
                ),
                "scriptfile": "C:\\Users\\secret\\file.py",
            },
        ),
        unitops=(
            {
                "unitop": 16,
                "name": "Unit op 16",
                "opdef": (
                    '<!DOCTYPE Operation [<!ENTITY x "SECRETENTITY">]>'
                    "<Operation><ExecuteCustomQuery "
                    'Query="SELECT * FROM secret_table WHERE x = \'alice@corp.com\'"/>'
                    "</Operation>"
                ),
            },
        ),
        tables=(
            {"schema": "dbo", "table": "proc_packs", "approx_rows": 1},
        ),
        excolumns=(
            {
                "id": 17,
                "tablename": "proc_packs",
                "columnname": "custom_flag",
                "lookupquery": "SELECT * FROM secret_table WHERE x = 'alice@corp.com'",
            },
        ),
    )

    snapshot, nodes, edges = build_core_graph(inputs, built_at=BUILT_AT)
    payload_blob = json.dumps(
        [
            {
                "node_id": node.node_id,
                "name": node.name,
                "code": node.code,
                "attributes": attrs_of(node),
            }
            for node in nodes
        ]
        + [edge.evidence_ref for edge in edges]
    )

    generation, pointer = kg_sqlite.publish_generation(
        tmp_path, snapshot, nodes, edges
    )
    sqlite_bytes = generation.read_bytes()
    manifest_bytes = pointer.read_bytes()

    sentinels = (
        "<DatabaseConnectionString>",
        "<EncryptionPassword>",
        "SECRETPWD",
        "SECRETENC",
        "dbpassword",
        "DBUSER-SENTINEL",
        "HOST-SENTINEL",
        "DIR-SENTINEL",
        "PARAM-SENTINEL",
        "EXE-SENTINEL",
        "PORT-SENTINEL",
        "SERIAL-SENTINEL",
        "10.99.88.77",
        "\\\\corp\\share\\secret",
        "C:\\Users\\secret\\file.py",
        "SELECT * FROM secret_table",
        "<!DOCTYPE",
        "<!ENTITY",
        "alice@corp.com",
        "dbpassword-sentinel-value",
    )
    for sentinel in sentinels:
        assert sentinel not in payload_blob
        encoded = sentinel.encode("utf-8")
        assert encoded not in sqlite_bytes
        assert encoded not in manifest_bytes

    assert list(tmp_path.glob("*.wal")) == []
    assert list(tmp_path.glob("*-wal")) == []
    assert list(tmp_path.glob("*-shm")) == []
    assert list(tmp_path.glob("*-journal")) == []


def test_cli_requires_opt_in_gate_and_refuses_demo(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("INNOVA_GRAPH_BUILD", raising=False)
    args = ["--out-dir", str(tmp_path)]
    assert kg_build.main(args) != 0
    output = capsys.readouterr()
    assert "INNOVA_GRAPH_BUILD" in (output.out + output.err)
    assert list(tmp_path.iterdir()) == []

    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    assert kg_build.main(["--demo", "--out-dir", str(tmp_path)]) != 0
    output = capsys.readouterr()
    assert "demo" in (output.out + output.err).lower()
    assert list(tmp_path.iterdir()) == []


def test_cli_rejects_unknown_pillars_and_bad_out_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    assert kg_build.main(["--out-dir", str(tmp_path), "--pillars", "other"]) != 0
    output = capsys.readouterr()
    assert "pillar" in (output.out + output.err).lower()
    assert list(tmp_path.iterdir()) == []

    assert kg_build.main(["--pillars", "core"]) != 0
    output = capsys.readouterr()
    assert "out" in (output.out + output.err).lower()
    assert list(tmp_path.iterdir()) == []


def test_cli_publishes_mocked_inputs_and_prints_redacted_summary(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    monkeypatch.setattr(
        kg_sql_loader,
        "load_core_graph_inputs_from_env",
        lambda: sample_core_inputs(),
    )

    code = kg_build.main(
        ["--out-dir", str(tmp_path / "graph output"), "--pillars", "core"]
    )
    assert code != 0

    out_dir = tmp_path / "graph output"
    out_dir.mkdir()
    code = kg_build.main(["--out-dir", str(out_dir), "--pillars", "core"])
    assert code == 0
    output = capsys.readouterr()
    summary = json.loads(output.out)
    assert summary["status"] == "ok"
    assert summary["schema_version"] == kg_model.SCHEMA_VERSION
    assert summary["node_count"] > 0
    assert summary["edge_count"] > 0
    assert re.fullmatch(r"[0-9a-f]{64}", summary["source_hash"])
    assert str(out_dir) not in output.out
    assert "TFrmProductionOrders" not in output.out
    assert "dbo.proc_packs" not in output.out

    pointer = out_dir / "current.json"
    assert pointer.exists()
    status = kg_sqlite.read_graph_status(pointer)
    assert status is not None
    assert status["source_hash"] == summary["source_hash"]


class FakeCursor:
    def __init__(self, calls):
        self.calls = calls
        self.description = []
        self._closed = False

    def execute(self, statement, params=()):
        self.calls.append((statement, tuple(params)))
        self.description = []

    def fetchall(self):
        return []

    def fetchone(self):
        return None

    def close(self):
        self._closed = True


class FakeConnection:
    def __init__(self, calls):
        self.calls = calls
        self.timeout = None
        self.closed = False

    def cursor(self):
        return FakeCursor(self.calls)

    def close(self):
        self.closed = True


def test_sql_loader_env_gate_and_read_only_connection(monkeypatch):
    calls = []
    connect_calls = []

    def fake_connect(connection_string, **kwargs):
        connect_calls.append((connection_string, kwargs))
        return FakeConnection(calls)

    with pytest.raises(kg_sql_loader.GraphLoaderError):
        kg_sql_loader.load_core_graph_inputs_from_env(
            connect=fake_connect, environ={}
        )
    assert connect_calls == []

    inputs = kg_sql_loader.load_core_graph_inputs_from_env(
        connect=fake_connect,
        environ={
            "INNOVA_SERVER": "synthetic-server",
            "INNOVA_DATABASE": "historico_magallanes",
            "INNOVA_ODBC_DRIVER": "ODBC Driver 18 for SQL Server",
        },
    )
    assert isinstance(inputs, CoreGraphInputs)
    assert len(connect_calls) == 1
    connection_string, kwargs = connect_calls[0]
    assert "DRIVER={ODBC Driver 18 for SQL Server}" in connection_string
    assert "SERVER=synthetic-server" in connection_string
    assert "DATABASE=historico_magallanes" in connection_string
    assert "Trusted_Connection=yes" in connection_string
    assert "ApplicationIntent=ReadOnly" in connection_string
    assert kwargs.get("timeout") == 15
    assert calls


def test_sql_loader_queries_are_read_only_nolock_and_never_select_sensitive_columns():
    calls = []
    connect_calls = []

    def fake_connect(connection_string, **kwargs):
        connect_calls.append((connection_string, kwargs))
        return FakeConnection(calls)

    kg_sql_loader.load_core_graph_inputs_from_env(
        connect=fake_connect,
        environ={"INNOVA_SERVER": "synthetic-server"},
    )
    assert calls
    statements = [statement for statement, _ in calls]
    joined = "\n".join(statements)
    lowered = joined.lower()

    assert "sys.tables" in lowered
    assert "sys.partitions" in lowered
    assert "sys.columns" in lowered

    for statement in statements:
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith("SELECT ")
        assert "WITH (NOLOCK)" in normalized
        assert "SELECT *" not in normalized
        assert "COUNT(*)" not in normalized

    forbidden_patterns = (
        r"\bdbpassword\b",
        r"\bdbuser\b",
        r"\bcomputer\b",
        r"\bdirectory\b",
        r"\bparameters\b",
        r"\bexecutable\b",
        r"\bport\b",
        r"\bscriptfile\b",
        r"base_xmldatastore",
        r"base_persistentdata",
    )
    for pattern in forbidden_patterns:
        assert re.search(pattern, lowered) is None, pattern

    for statement in statements:
        lowered_statement = statement.lower()
        if "base_devices" in lowered_statement:
            assert re.search(r"\baddress\b", lowered_statement) is None
            assert re.search(r"\bserial\b", lowered_statement) is None
            assert re.search(r"\bxmldata\b", lowered_statement) is None
        if "base_spinterfaces" in lowered_statement:
            assert re.search(r"\bport\b", lowered_statement) is None

    # All statements must be parameterized-free fixed SELECTs except for the
    # bounded metadata queries.
    for statement, params in calls:
        assert isinstance(statement, str)
        assert isinstance(params, tuple)


def test_sql_loader_matches_real_historico_magallanes_schema():
    joined = "\n".join(kg_sql_loader.LOADER_STATEMENTS)
    lowered = joined.lower()

    assert "dbo.base_configtables" in lowered
    assert "dbo.proc_configtables" not in lowered
    assert "dbo.proc_appprunits" in lowered
    assert "dbo.base_appprunits" not in lowered

    assert "controllerassemblyid" in lowered
    assert "cronstring" in lowered
    assert "ownertype" in lowered
    assert "owner" in lowered
    assert "interfacename" in lowered
    assert "assemblyname" in lowered
    assert "page" in lowered
    assert "parentcriteria" in lowered
    assert "sqlfromaddition" in lowered

    assert "custom[_]%" in lowered
    assert "cus[_]%" in lowered
    assert "cuaq[_]%" in lowered

    for pattern in (
        r"\bdbpassword\b",
        r"\bdbuser\b",
        r"\bcomputer\b",
        r"\bdirectory\b",
        r"\bparameters\b",
        r"\bexecutable\b",
        r"\bport\b",
    ):
        assert re.search(pattern, lowered) is None, pattern


def test_build_core_graph_handles_out_of_order_guinodes_parent():
    _, nodes, edges = build_core_graph(
        CoreGraphInputs(
            guis=({"gui": 1, "description": "Main"},),
            guinodes=(
                {
                    "guinode": 100,
                    "parent": 200,
                    "gui": 1,
                    "active": True,
                    "displayname": "Child first",
                },
                {
                    "guinode": 200,
                    "parent": None,
                    "gui": 1,
                    "active": True,
                    "displayname": "Parent later",
                },
            ),
        ),
        built_at=BUILT_AT,
    )
    assert ("menu_node:200", "menu_node:100", "child_of") in edge_set(edges)


def test_build_core_graph_real_column_names_ui_criteria_topology_services():
    _, nodes, edges = build_core_graph(
        CoreGraphInputs(
            tables=(
                {"schema": "dbo", "table": "proc_cfg", "approx_rows": 10},
                {"schema": "dbo", "table": "proc_lots", "approx_rows": 10},
                {"schema": "dbo", "table": "proc_packs", "approx_rows": 10},
            ),
            assemblies=(
                {
                    "id": 7,
                    "assemblyname": "Custom Ops",
                    "partialname": "DrvCustom",
                    "description": "Custom assembly",
                },
            ),
            guiitems=(
                {
                    "guiitem": 500,
                    "displayname": "Custom form",
                    "controllerassemblyid": 7,
                    "controllerextclass": "TFrmCustom",
                },
            ),
            applications=(
                {"application": 11, "code": "APP_PROD", "name": "Prod", "active": True},
            ),
            dashboards=(
                {"dashboard": 21, "code": "DASH_PLANT", "name": "Plant", "active": True},
            ),
            dashcomponents=({"component": 3, "page": 21, "type": 1},),
            criteriadeps=(
                {
                    "id": 41,
                    "parentcriteria": 31,
                    "sqlfromaddition": "FROM dbo.proc_packs",
                },
            ),
            criterias=(
                {
                    "id": 31,
                    "code": "CRIT_ACTIVE",
                    "name": "Active lots",
                    "active": True,
                    "sqltext": "SELECT * FROM dbo.proc_lots",
                },
            ),
            departments=(
                {"department": 1, "code": "DEPT", "name": "Processing", "active": True},
            ),
            sections=(
                {
                    "section": 2,
                    "department": 1,
                    "code": "SEC",
                    "name": "Fillet",
                    "active": True,
                },
            ),
            prunits=(
                {
                    "prunit": 15,
                    "section": 2,
                    "code": "PU15",
                    "name": "Unit 15",
                    "active": True,
                    "configtable": 9,
                },
            ),
            stations=(
                {"station": 3, "prunit": 15, "code": "ST3", "name": "S3", "active": True},
            ),
            configtables=(
                {
                    "configtable": 9,
                    "code": "CFG9",
                    "name": "Unit config",
                    "active": True,
                    "tablename": "proc_cfg",
                },
            ),
            sysprograms=(
                {"sysprogram": 20, "code": "SYS20", "name": "Router", "active": True},
            ),
            schprograms=(
                {
                    "schprogram": 22,
                    "code": "SCH22",
                    "name": "Job",
                    "active": True,
                    "cronstring": "0 0 * * *",
                },
            ),
            devices=(
                {"device": 101, "code": "DEV101", "name": "Scale", "active": True},
            ),
            spinterfaces=(
                {
                    "id": 61,
                    "sysprogram": 20,
                    "interfacename": "RouterIF",
                    "displayname": "Router Interface",
                    "protocoltype": 1,
                    "enabled": False,
                },
            ),
            alarms=(
                {
                    "alarm": 71,
                    "code": "ALM71",
                    "name": "Device alarm",
                    "ownertype": 1,
                    "owner": 101,
                    "active": True,
                },
                {
                    "alarm": 72,
                    "code": "ALM72",
                    "name": "Program alarm 2",
                    "ownertype": 2,
                    "owner": 20,
                    "active": True,
                },
                {
                    "alarm": 73,
                    "code": "ALM73",
                    "name": "Program alarm 8",
                    "ownertype": 8,
                    "owner": 20,
                    "active": True,
                },
            ),
        ),
        built_at=BUILT_AT,
    )
    by_id = node_map(nodes)
    rels = edge_set(edges)

    assert ("form:500", "assembly:7", "controlled_by") in rels
    assert by_id["assembly:7"].name == "Custom Ops"

    assert ("dashboard:21", "dashboard_component:3", "contains") in rels
    assert ("criteria:31", "table:dbo.proc_packs", "reads") in rels

    assert ("prunit:15", "configtable:9", "uses_configtable") in rels
    assert ("configtable:9", "table:dbo.proc_cfg", "reads") in rels
    assert by_id["configtable:9"].source_table == "dbo.base_configtables"

    assert ("alarm:71", "device:101", "monitors") in rels
    assert ("alarm:72", "sysprogram:20", "monitors") in rels
    assert ("alarm:73", "sysprogram:20", "monitors") in rels

    assert attrs_of(by_id["schprogram:22"])["has_cron"] is True
    assert by_id["sp_interface:61"].name == "Router Interface"
    assert by_id["sp_interface:61"].code == "RouterIF"
    assert by_id["sp_interface:61"].active is False

    for node_id in (
        "application:11",
        "dashboard:21",
        "department:1",
        "section:2",
        "prunit:15",
        "station:3",
        "sysprogram:20",
        "schprogram:22",
        "alarm:71",
    ):
        assert by_id[node_id].code is not None, node_id
        assert by_id[node_id].active is True, node_id


def test_cli_module_execution_avoids_double_import_core_inputs_mismatch(
    tmp_path, monkeypatch
):
    import runpy

    out_dir = tmp_path / "cli run #1"
    out_dir.mkdir()
    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    monkeypatch.setattr(
        kg_sql_loader,
        "load_core_graph_inputs_from_env",
        lambda: sample_core_inputs(),
    )
    monkeypatch.setattr(
        "sys.argv",
        ["innova_reader.kg_build", "--out-dir", str(out_dir), "--pillars", "core"],
    )

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("innova_reader.kg_build", run_name="__main__")

    assert exc_info.value.code == 0
    assert (out_dir / "current.json").is_file()
