"""TDD coverage for Pillars 4-6 Knowledge Graph enrichment and S9 hints."""

from __future__ import annotations

import json
import re

import pytest

from innova_reader import (
    incident_memory,
    kg_build,
    kg_model,
    kg_sql_loader,
    kg_sqlite,
)
from innova_reader.kg_build import (
    CoreGraphInputs,
    build_core_graph,
    extract_integration_refs,
    extract_layout_refs,
    parse_pillars,
)
from innova_reader.kg_model import (
    KnowledgeGraphValidationError,
    to_incident_evidence_ref,
)

BUILT_AT = "2026-12-15T12:00:00+00:00"


def node_map(nodes):
    return {node.node_id: node for node in nodes}


def edge_set(edges):
    return {(edge.src_id, edge.dst_id, edge.rel_type) for edge in edges}


def attrs_of(node):
    return json.loads(node.attributes_json)


def sample_enriched_inputs(**overrides):
    layout_xml = (
        "<LayoutData>"
        '<Item Path="process.script.21"/>'
        '<Item DataPath="process.macro.5"/>'
        '<Item Path="process.gs1macro.6"/>'
        '<Item Path="PROCESS.SCRIPT.22"/>'
        "<StoredProcedureName>dbo.secret_proc</StoredProcedureName>"
        "<StoredProcedureName>dbo.secret_proc_two</StoredProcedureName>"
        "<LabelText>CONFIDENTIAL_LABEL_TEXT</LabelText>"
        "</LayoutData>"
    )
    handler_xml = (
        "<Handler>"
        "<ScriptId>21</ScriptId>"
        "<UnitOperationToRun>104</UnitOperationToRun>"
        "<DefaultProcessUnit>15</DefaultProcessUnit>"
        "<DefaultDestinationProcessUnit>16</DefaultDestinationProcessUnit>"
        "<TableName>dbo.proc_packs</TableName>"
        "<DatabaseConnectionString>"
        "Server=10.9.8.7;Password=TopSecret99"
        "</DatabaseConnectionString>"
        "<EncryptionPassword>EncPass42!</EncryptionPassword>"
        "</Handler>"
    )
    detail_xml = (
        "<Detail>"
        "<TableName>proc_lots</TableName>"
        "<DatabaseConnectionString>"
        "Server=10.9.8.7;Password=TopSecret99"
        "</DatabaseConnectionString>"
        "<EncryptionPassword>EncPass42!</EncryptionPassword>"
        "</Detail>"
    )
    datapoint_xml = (
        "<DataPoint><TableName>dbo.proc_materials</TableName></DataPoint>"
    )
    values = {
        "assemblies": (
            {"id": 7, "assemblyname": "Custom Ops", "partialname": "DrvCustom"},
        ),
        "applications": (
            {"application": 11, "code": "APP11", "name": "App 11", "active": True},
        ),
        "tables": (
            {"schema": "dbo", "table": "proc_packs", "approx_rows": 10},
            {"schema": "dbo", "table": "proc_lots", "approx_rows": 10},
            {"schema": "dbo", "table": "proc_materials", "approx_rows": 10},
        ),
        "prunits": (
            {"prunit": 15, "code": "PU15", "name": "Unit 15", "active": True},
            {"prunit": 16, "code": "PU16", "name": "Unit 16", "active": True},
        ),
        "xactpaths": (
            {"xactpath": 1, "srcprunit": 15, "dstprunit": 16, "name": "Flow"},
        ),
        "devices": (
            {
                "device": 101,
                "code": "DEV101",
                "name": "Balanza Recepcion",
                "active": True,
            },
        ),
        "sysprograms": (
            {
                "sysprogram": 20,
                "code": "SYS20",
                "name": "Device router",
                "active": True,
                "programtype": 2,
            },
        ),
        "unitops": (
            {
                "unitop": 104,
                "code": "UOP104",
                "name": "SAP packing unit operation",
                "active": True,
            },
        ),
        "scripts": (
            {
                "script": 21,
                "code": "SCR21",
                "name": "Packing script",
                "scripttype": 2,
                "scripttext": "",
                "active": True,
            },
        ),
        # Pillar 4
        "mediatypes": (
            {"mediatype": 1, "code": "MED1", "name": "Label media", "active": True},
        ),
        "labelmacros": (
            {"labelmacro": 5, "code": "LM5", "name": "Label macro", "active": True},
        ),
        "labelmacrol": (
            {"id": 1, "labelmacro": 5},
            {"id": 2, "labelmacro": 5},
        ),
        "gs1macros": (
            {"gs1macro": 6, "code": "GS6", "name": "GS1 macro", "active": True},
        ),
        "gs1macrol": ({"id": 1, "gs1macro": 6},),
        "printerstatus": (
            {
                "device": 101,
                "mediatype": 1,
                "statusok": True,
                "statustext": "RAW PRINTER ERR",
                "printersettings": "<secret/>",
            },
        ),
        "layouts": (
            {
                "layout": 100,
                "code": "L100",
                "name": "Layout 100",
                "active": True,
                "layouttype": 1,
                "unittype": 2,
                "nextlayout": 101,
                "mediatype": 1,
                "layoutdata": layout_xml,
                "designerdata": "<secret/>",
                "layoutfile": "C:\\secret\\layout.xml",
                "printserver": "10.9.8.7",
            },
            {
                "layout": 101,
                "code": "L101",
                "name": "Layout 101",
                "active": True,
                "layouttype": 1,
                "unittype": 2,
                "nextlayout": 101,
                "mediatype": 0,
                "layoutdata": None,
            },
            {
                "layout": 102,
                "code": "L102",
                "name": "Layout 102",
                "active": True,
                "layouttype": 2,
                "unittype": 2,
                "nextlayout": 100,
                "mediatype": 1,
                "script_ids": ("22",),
                "macro_ids": (),
                "gs1_macro_ids": (),
                "layoutdata_missing": False,
                "stored_proc_count": 0,
            },
        ),
        # Pillar 5
        "extsystems": (
            {"id": 7, "code": "SAP", "name": "SAP system", "active": True},
        ),
        "importprocesses": (
            {
                "importprocess": 30,
                "code": "IMP30",
                "name": "Import 30",
                "active": True,
            },
        ),
        "importhandlers": (
            {
                "importhandler": 40,
                "code": "H40",
                "name": "WS Handler",
                "active": True,
                "assemblyid": 7,
                "classname": "HandlerClass",
                "importprocess": 30,
                "xmldata": handler_xml,
            },
        ),
        "importprocessd": (
            {
                "importprocessdetail": 50,
                "importprocess": 30,
                "sequence": 1,
                "assemblyid": 7,
                "recordclassname": "DetailRow",
                "description": "Import detail 50",
                "xmldata": detail_xml,
            },
        ),
        "syncprofiles": (
            {
                "id": 60,
                "code": "SYNC60",
                "name": "Sync 60",
                "active": True,
                "profiletype": 2,
                "sourceurl": "https://sync.secret",
                "snapshot": "SNAPSHOT-SENTINEL",
            },
        ),
        "syncdatapoints": (
            {
                "id": 61,
                "profile": 60,
                "name": "Data point 61",
                "sequence": 1,
                "active": True,
                "xmldata": datapoint_xml,
            },
        ),
        "servicerepository": (
            {
                "service": 70,
                "code": "SVC70",
                "name": "Service 70",
                "active": True,
                "interfacename": "IF70",
                "classname": "ServiceClass",
                "classassemblyid": 7,
                "host": "10.20.30.40",
                "port": "8443",
                "url": "https://secret.internal:8443/ws",
                "protocol": "https",
            },
        ),
        # Pillar 6
        "grader_systems": (
            {"system": 80, "systype": 1, "sysprogram": 20, "unitop": 104},
        ),
        "graders": (
            {
                "id": 81,
                "system": 80,
                "device": 101,
                "station": 3,
                "prunit": 15,
                "assemblyid": 7,
                "classname": "GraderClass",
            },
        ),
        "grader_programs": (
            {
                "program": 82,
                "code": "GP82",
                "name": "Grader program 82",
                "active": True,
                "application": 11,
                "prunit": 15,
            },
        ),
        "grader_programl": (
            {
                "id": 1,
                "program": 82,
                "sequence": 1,
                "gatelist": 1,
                "unitop": 104,
            },
        ),
        "grader_gates": (
            {
                "id": 83,
                "system": 80,
                "gatenumber": 1,
                "shname": "Gate 1",
                "grader": 81,
                "gateseq": 1,
                "unitop": 104,
            },
        ),
        "grader_gateseq": (
            {"gateseq": 1, "code": "GS1", "name": "Gate sequence", "active": True},
        ),
        "grader_grades": (
            {
                "id": 84,
                "program": 82,
                "sequence": 1,
                "gatelist": 1,
                "unitop": 104,
                "gateseq": 1,
            },
        ),
        "grader_algorithms": (
            {
                "algorithm": 85,
                "code": "ALG85",
                "name": "Algorithm 85",
                "active": True,
                "batchmode": 0,
            },
        ),
        "grader_algorithm_links": (
            {"algorithm": 85, "grader": 81, "enabled": True},
        ),
        "productlists": (
            {
                "productlist": 90,
                "code": "PL90",
                "name": "Product list 90",
                "active": True,
                "prunit": 15,
                "bom": 91,
            },
        ),
        "yieldpointp": (
            {
                "id": 92,
                "yieldpoint": 5,
                "pathnumber": 1,
                "xactpath": 1,
                "isinput": True,
                "isactivity": False,
            },
        ),
        "inventories": (
            {
                "inventory": 93,
                "inventorytype": 1,
                "allowpartial": False,
                "locationuse": 1,
            },
        ),
        "invlocations": (
            {
                "id": 94,
                "inventory": 93,
                "code": "LOC94",
                "description": "Cold room",
            },
        ),
        "dayprofiles": (
            {
                "dayprofile": 95,
                "code": "DP95",
                "name": "Day profile 95",
                "active": True,
            },
        ),
        "dayprofilel": (
            {"id": 1, "dayprofile": 95, "shift": 1},
            {"id": 2, "dayprofile": 95, "shift": 2},
        ),
        "materialtypes": (
            {
                "materialtype": 96,
                "code": "MT96",
                "name": "Material type 96",
                "active": True,
            },
        ),
        "boms": (
            {
                "bom": 91,
                "code": "BOM91",
                "name": "BOM 91",
                "active": True,
                "ispack": True,
                "prunit": 15,
            },
            {
                "bom": 97,
                "code": "BOM97",
                "name": "BOM 97",
                "active": True,
                "ispack": False,
                "prunit": None,
            },
        ),
    }
    values.update(overrides)
    return CoreGraphInputs(**values)


def test_extract_layout_refs_is_hardened_and_never_returns_xml():
    xml = (
        "<LayoutData>"
        '<Item Path="process.script.42"/>'
        '<Item DataPath="process.macro.7"/>'
        '<Item Path="process.gs1macro.9"/>'
        '<Item Path="PROCESS.SCRIPT.42"/>'
        "<Path>process.script.3</Path>"
        "<StoredProcedureName>dbo.secret_proc</StoredProcedureName>"
        "<StoredProcedureName>dbo.other_proc</StoredProcedureName>"
        "<LabelText>CONFIDENTIAL_LABEL_TEXT</LabelText>"
        "</LayoutData>"
    )
    refs = extract_layout_refs(xml)
    assert refs["layoutdata_missing"] is False
    assert refs["script_ids"] == ("3", "42")
    assert refs["macro_ids"] == ("7",)
    assert refs["gs1_macro_ids"] == ("9",)
    assert refs["stored_proc_count"] == 2
    assert "CONFIDENTIAL_LABEL_TEXT" not in json.dumps(refs)
    assert "secret_proc" not in json.dumps(refs)

    for blank in (None, "", "   "):
        missing = extract_layout_refs(blank)
        assert missing == {
            "layoutdata_missing": True,
            "script_ids": (),
            "macro_ids": (),
            "gs1_macro_ids": (),
            "stored_proc_count": 0,
        }

    for bad in (
        '<!DOCTYPE root [<!ENTITY x "y">]><root>&x;</root>',
        "<root><broken></root>",
    ):
        rejected = extract_layout_refs(bad)
        assert rejected["layoutdata_missing"] is False
        assert rejected["script_ids"] == ()
        assert rejected["macro_ids"] == ()
        assert rejected["gs1_macro_ids"] == ()
        assert rejected["stored_proc_count"] == 0


def test_extract_integration_refs_allowlist_ignores_secrets():
    xml = (
        "<Handler>"
        '<ExecuteScript ScriptId="21"/>'
        "<UnitOperationToRun>104</UnitOperationToRun>"
        "<DefaultProcessUnit>15</DefaultProcessUnit>"
        "<DefaultDestinationProcessUnit>16</DefaultDestinationProcessUnit>"
        "<TableName>dbo.proc_packs</TableName>"
        "<TableName>proc_lots</TableName>"
        "<DatabaseConnectionString>"
        "Server=10.9.8.7;Password=TopSecret99"
        "</DatabaseConnectionString>"
        "<EncryptionPassword>EncPass42!</EncryptionPassword>"
        "</Handler>"
    )
    refs = extract_integration_refs(xml)
    assert refs["script_ids"] == ("21",)
    assert refs["unitop_ids"] == ("104",)
    assert refs["prunit_ids"] == ("15", "16")
    assert refs["table_names"] == ("dbo.proc_lots", "dbo.proc_packs")
    blob = json.dumps(refs)
    for sentinel in (
        "10.9.8.7",
        "TopSecret99",
        "EncPass42!",
        "DatabaseConnectionString",
        "EncryptionPassword",
    ):
        assert sentinel not in blob

    for blank in (None, "", "   "):
        empty = extract_integration_refs(blank)
        assert empty == {
            "script_ids": (),
            "unitop_ids": (),
            "prunit_ids": (),
            "table_names": (),
        }
    rejected = extract_integration_refs('<!DOCTYPE root [<!ENTITY x "y">]><root/>')
    assert rejected["script_ids"] == ()


def test_parse_pillars_accepts_all_and_canonical_subsets():
    assert kg_build.VALID_PILLARS == (
        "core",
        "layouts",
        "integrations",
        "operations",
    )
    assert kg_build.ALL_PILLARS == kg_build.VALID_PILLARS
    assert parse_pillars("core") == ("core",)
    assert parse_pillars("all") == kg_build.ALL_PILLARS
    assert parse_pillars("core,layouts") == ("core", "layouts")
    assert parse_pillars(("operations", "layouts", "core", "core")) == (
        "core",
        "layouts",
        "operations",
    )
    for bad in ("", "other", "core,other"):
        with pytest.raises(KnowledgeGraphValidationError):
            parse_pillars(bad)


def test_build_core_graph_pillars_four_five_six_and_s9_hints():
    inputs = sample_enriched_inputs()
    snapshot, nodes, edges = build_core_graph(
        inputs, built_at=BUILT_AT, pillars="all"
    )
    by_id = node_map(nodes)
    rels = edge_set(edges)

    assert snapshot.pillars == kg_build.ALL_PILLARS

    # Pillar 4 nodes, attributes and edges.
    layout = by_id["layout:100"]
    assert layout.tier == "layout"
    assert layout.source_table == "dbo.proc_layouts"
    layout_attrs = attrs_of(layout)
    assert layout_attrs["layouttype"] == 1
    assert layout_attrs["unittype"] == 2
    assert layout_attrs["layoutdata_missing"] is False
    assert layout_attrs["stored_proc_count"] == 2
    assert attrs_of(by_id["layout:101"])["layoutdata_missing"] is True
    assert attrs_of(by_id["label_macro:5"])["line_count"] == 2
    assert attrs_of(by_id["gs1_macro:6"])["line_count"] == 1
    assert by_id["media_type:1"].source_table == "dbo.proc_mediatypes"
    assert by_id["media_type:1"].tier == "core"

    assert ("layout:100", "media_type:1", "uses_mediatype") in rels
    assert ("layout:100", "layout:101", "next_layout") in rels
    assert ("layout:101", "layout:101", "next_layout") in rels
    assert ("layout:102", "layout:100", "next_layout") in rels
    assert ("layout:100", "script:21", "uses_script") in rels
    assert ("layout:100", "script:22", "uses_script") in rels
    assert ("layout:100", "label_macro:5", "uses_label_macro") in rels
    assert ("layout:100", "gs1_macro:6", "uses_gs1_macro") in rels
    assert ("device:101", "media_type:1", "uses_mediatype") in rels
    assert ("layout:100", "script:21", "uses_script") in {
        (e.src_id, e.dst_id, e.rel_type)
        for e in edges
    }
    layout_script = next(
        edge
        for edge in edges
        if edge.src_id == "layout:100"
        and edge.dst_id == "script:21"
        and edge.rel_type == "uses_script"
    )
    assert layout_script.confidence == "static_parse"
    assert layout_script.edge_class == "dependency"
    assert layout_script.impact_reverse is True
    layout_media = next(
        edge
        for edge in edges
        if edge.src_id == "layout:100" and edge.rel_type == "uses_mediatype"
    )
    assert layout_media.confidence == "config_join"
    assert layout_media.edge_class == "reference"
    next_edge = next(
        edge
        for edge in edges
        if edge.src_id == "layout:100"
        and edge.dst_id == "layout:101"
        and edge.rel_type == "next_layout"
    )
    assert next_edge.impact_forward is True

    # Pillar 5 nodes and edges.
    assert by_id["external_system:7"].source_table == "dbo.itgr_extsystems"
    assert by_id["import_process:30"].source_table == "dbo.itgr_importprocesses"
    assert by_id["import_handler:40"].source_table == "dbo.itgr_importhandlers"
    assert by_id["import_detail:50"].source_table == "dbo.itgr_importprocessd"
    assert by_id["import_detail:50"].code == "DetailRow"
    assert by_id["sync_profile:60"].source_table == "dbo.itgr_syncprofiles"
    assert by_id["sync_datapoint:61"].source_table == "dbo.itgr_syncdatapoints"
    assert by_id["service_endpoint:70"].source_table == "dbo.base_servicerepository"

    assert ("import_process:30", "import_handler:40", "has_handler") in rels
    assert ("import_handler:40", "assembly:7", "uses_assembly") in rels
    assert ("import_handler:40", "script:21", "runs_script") in rels
    assert ("import_handler:40", "unitop:104", "runs_unitop") in rels
    assert ("import_handler:40", "prunit:15", "targets_prunit") in rels
    assert ("import_handler:40", "table:dbo.proc_packs", "maps_table") in rels
    assert ("import_process:30", "import_detail:50", "has_detail") in rels
    assert ("import_detail:50", "assembly:7", "uses_assembly") in rels
    assert ("import_detail:50", "table:dbo.proc_lots", "maps_table") in rels
    assert ("sync_profile:60", "sync_datapoint:61", "has_datapoint") in rels
    assert ("sync_datapoint:61", "table:dbo.proc_materials", "maps_table") in rels
    assert ("service_endpoint:70", "assembly:7", "uses_assembly") in rels
    maps_table = next(
        edge
        for edge in edges
        if edge.src_id == "import_handler:40"
        and edge.dst_id == "table:dbo.proc_packs"
    )
    assert maps_table.confidence == "static_parse"
    assert maps_table.edge_class == "data_flow"
    assert maps_table.impact_reverse is True
    assert maps_table.impact_forward is True

    # Pillar 6 nodes and edges.
    assert ("grader_system:80", "sysprogram:20", "uses_sysprogram") in rels
    assert ("grader_system:80", "unitop:104", "executes_unitop") in rels
    assert ("grader:81", "grader_system:80", "belongs_to_system") in rels
    assert ("grader:81", "device:101", "uses_device") in rels
    assert ("grader:81", "prunit:15", "runs_on_prunit") in rels
    assert ("grader:81", "grader_algorithm:85", "uses_algorithm") in rels
    assert ("grader:81", "grader_gate:83", "has_gate") in rels
    assert ("grader_gate:83", "grader_system:80", "belongs_to_system") in rels
    assert ("grader_program:82", "prunit:15", "runs_on_prunit") in rels
    assert ("grader_program:82", "application:11", "belongs_to_app") in rels
    assert ("grader_program:82", "grader_grade:84", "has_grade") in rels
    assert ("product_list:90", "prunit:15", "configured_for_prunit") in rels
    assert ("product_list:90", "bom:91", "uses_bom") in rels
    yield_attrs = attrs_of(by_id["yieldpoint_config:92"])
    assert yield_attrs["yieldpoint"] == 5
    assert yield_attrs["pathnumber"] == 1
    assert yield_attrs["isinput"] is True
    assert yield_attrs["orphan_yieldpoint_header"] is True
    assert ("yieldpoint_config:92", "xactpath:1", "measures_path") in rels
    assert by_id["inventory:93"].kind == "inventory"
    assert by_id["inventory_location:94"].name == "Cold room"
    assert ("inventory:93", "inventory_location:94", "contains") in rels
    assert attrs_of(by_id["dayprofile:95"])["line_count"] == 2
    assert by_id["material_type:96"].kind == "material_type"
    assert attrs_of(by_id["bom:91"])["ispack"] is True
    assert ("bom:91", "prunit:15", "configured_for_prunit") in rels

    # Deterministic advisory S9 hints.
    assert attrs_of(by_id["table:dbo.proc_packs"])["incident_hints"] == {
        "component": "sap_packing",
        "operation": "send_pack",
    }
    assert attrs_of(by_id["import_handler:40"])["incident_hints"] == {
        "component": "sap_packing",
        "operation": "send_pack",
    }
    assert attrs_of(by_id["unitop:104"])["incident_hints"] == {
        "component": "sap_packing",
        "operation": "send_pack",
    }
    assert attrs_of(by_id["script:21"])["incident_hints"] == {
        "component": "sap_packing",
        "operation": "send_pack",
    }
    assert attrs_of(by_id["device:101"])["incident_hints"] == {
        "component": "scale_terminal",
        "operation": "record_unit",
    }
    assert attrs_of(by_id["sysprogram:20"])["incident_hints"] == {
        "component": "scale_terminal",
        "operation": "record_unit",
    }
    assert attrs_of(by_id["grader:81"])["incident_hints"] == {
        "component": "grader",
        "operation": "grade_piece",
    }
    assert attrs_of(by_id["grader_system:80"])["incident_hints"] == {
        "component": "grader",
        "operation": "grade_piece",
    }
    assert attrs_of(by_id["layout:100"])["incident_hints"] == {
        "component": "label_printer",
        "operation": "print_label",
    }

    # Every generated hint and evidence reference passes S9 validation.
    hinted = [node for node in nodes if "incident_hints" in attrs_of(node)]
    assert hinted
    for node in hinted:
        hints = attrs_of(node)["incident_hints"]
        assert hints
        for key, value in hints.items():
            assert incident_memory._normalize_code(key, value) == value
        signature = incident_memory.SymptomSignature(
            component=hints["component"],
            operation=hints["operation"],
            error_code=hints.get("error_code", "unknown"),
        )
        assert signature.component == hints["component"]
        reference = to_incident_evidence_ref(node.node_id)
        assert incident_memory._EVIDENCE_RE.fullmatch(reference)
        assert incident_memory._validate_evidence_ref(reference) == reference


def test_full_sqlite_bytes_contain_zero_pillar_four_six_sentinels(tmp_path):
    inputs = sample_enriched_inputs()
    snapshot, nodes, edges = build_core_graph(
        inputs, built_at=BUILT_AT, pillars=parse_pillars("all")
    )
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
        "DatabaseConnectionString",
        "EncryptionPassword",
        "TopSecret99",
        "EncPass42!",
        "10.9.8.7",
        "10.20.30.40",
        "secret.internal",
        "RAW PRINTER ERR",
        "<secret/>",
        "https://sync.secret",
        "SNAPSHOT-SENTINEL",
        "CONFIDENTIAL_LABEL_TEXT",
        "secret_proc",
        "C:\\\\secret",
        "xmldata",
        "sourceurl",
        "statustext",
        "printersettings",
    )
    for sentinel in sentinels:
        assert sentinel not in payload_blob, sentinel
        encoded = sentinel.encode("utf-8")
        assert encoded not in sqlite_bytes, sentinel
        assert encoded not in manifest_bytes, sentinel

    assert list(tmp_path.glob("*.wal")) == []
    assert list(tmp_path.glob("*-wal")) == []
    assert list(tmp_path.glob("*-shm")) == []
    assert list(tmp_path.glob("*-journal")) == []


class BatchingCursor:
    def __init__(self, calls, layout_batches):
        self.calls = calls
        self.layout_batches = layout_batches
        self.description = []
        self._rows = []

    def execute(self, statement, params=()):
        self.calls.append((statement, tuple(params)))
        lowered = statement.lower()
        if "from dbo.proc_layouts" in lowered:
            offset = int(params[0])
            self._rows = self.layout_batches.get(offset, [])
        else:
            self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

    def close(self):
        pass


class BatchingConnection:
    def __init__(self, calls, layout_batches):
        self.calls = calls
        self.layout_batches = layout_batches
        self.timeout = None
        self.closed = False

    def cursor(self):
        return BatchingCursor(self.calls, self.layout_batches)

    def close(self):
        self.closed = True


def test_sql_loader_streams_layouts_in_batches_and_discards_layoutdata():
    calls = []
    first_batch = [
        {
            "layout": layout_id,
            "code": f"L{layout_id}",
            "name": f"Layout {layout_id}",
            "active": True,
            "layouttype": 1,
            "unittype": 2,
            "nextlayout": layout_id + 1,
            "mediatype": 1,
            "layoutdata": (
                '<Layout><Item Path="process.script.21"/>'
                "<LabelText>CONFIDENTIAL_LABEL_TEXT</LabelText></Layout>"
            ),
        }
        for layout_id in range(1, 101)
    ]
    second_batch = [
        {
            "layout": 101,
            "code": "L101",
            "name": "Layout 101",
            "active": True,
            "layouttype": 1,
            "unittype": 2,
            "nextlayout": 101,
            "mediatype": 0,
            "layoutdata": None,
        },
        {
            "layout": 102,
            "code": "L102",
            "name": "Layout 102",
            "active": True,
            "layouttype": 1,
            "unittype": 2,
            "nextlayout": 100,
            "mediatype": 0,
            "layoutdata": None,
        },
    ]
    layout_batches = {0: first_batch, 100: second_batch}

    def fake_connect(connection_string, **kwargs):
        return BatchingConnection(calls, layout_batches)

    inputs = kg_sql_loader.load_graph_inputs_from_env(
        pillars=("core", "layouts"),
        connect=fake_connect,
        environ={"INNOVA_SERVER": "synthetic-server"},
    )
    assert isinstance(inputs, CoreGraphInputs)
    assert len(inputs.layouts) == 102
    assert all("layoutdata" not in row for row in inputs.layouts)
    assert inputs.layouts[0]["script_ids"] == ("21",)
    assert inputs.layouts[0]["stored_proc_count"] == 0
    assert inputs.layouts[100]["layoutdata_missing"] is True
    assert "CONFIDENTIAL_LABEL_TEXT" not in repr(inputs.layouts)

    layout_calls = [
        (statement, params)
        for statement, params in calls
        if "from dbo.proc_layouts" in statement.lower()
    ]
    assert len(layout_calls) == 2
    assert layout_calls[0][1] == (0,)
    assert layout_calls[1][1] == (100,)
    assert "TOP (100)" in layout_calls[0][0]
    assert "WHERE layout > ?" in layout_calls[0][0]
    assert "ORDER BY layout ASC" in layout_calls[0][0]
    assert "layoutdata" in layout_calls[0][0].lower()

    # Unrequested pillar fields remain empty.
    assert inputs.extsystems == ()
    assert inputs.grader_systems == ()


def test_all_loader_statements_are_static_safe_and_secret_free():
    statements = kg_sql_loader.ALL_LOADER_STATEMENTS
    assert statements
    joined = "\n".join(statements).lower()
    assert "dbo.proc_layouts" in joined
    assert "top (100)" in joined
    assert "where layout > ?" in joined
    assert "dbo.itgr_importhandlers" in joined
    assert "dbo.base_servicerepository" in joined
    assert "dbo.grd_systems" in joined
    assert "dbo.pack_productlists" in joined
    assert "dbo.proc_yieldpointp" in joined
    assert "dbo.proc_materialtypes" in joined
    assert "dbo.proc_boms" in joined

    forbidden_patterns = (
        r"\bhost\b",
        r"\bport\b",
        r"\burl\b",
        r"\bprotocol\b",
        r"\bsourceurl\b",
        r"\bsnapshot\b",
        r"\bstatustext\b",
        r"\bprintersettings\b",
        r"\bdesignerdata\b",
        r"\blayoutfile\b",
        r"\bprintserver\b",
        r"\bdbpassword\b",
        r"\bdbuser\b",
        r"\baddress\b",
        r"\bserial\b",
    )
    for statement in statements:
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith("SELECT ")
        assert "WITH (NOLOCK)" in normalized
        assert "SELECT *" not in normalized
        assert "COUNT(*)" not in normalized
        assert ";" not in statement
        lowered = statement.lower()
        for pattern in forbidden_patterns:
            assert re.search(pattern, lowered) is None, (pattern, statement)

    for statement in statements:
        lowered = statement.lower()
        if "base_servicerepository" in lowered:
            assert re.search(r"\bxmldata\b", lowered) is None
        if "itgr_syncprofiles" in lowered:
            assert re.search(r"\bxmldata\b", lowered) is None
        if "proc_printerstatus" in lowered:
            assert re.search(r"\bstatusok\b", lowered) is not None
        if "proc_layouts" in lowered:
            assert re.search(r"\bxmldata\b", lowered) is None


def test_cli_pillars_all_uses_new_loader_and_records_pillars(
    tmp_path, monkeypatch, capsys
):
    out_dir = tmp_path / "graph all"
    out_dir.mkdir()
    monkeypatch.setenv("INNOVA_GRAPH_BUILD", "1")
    captured = []

    def fake_loader(*, pillars=("core",), connect=None, environ=None):
        captured.append(tuple(pillars))
        return sample_enriched_inputs()

    monkeypatch.setattr(
        kg_sql_loader, "load_graph_inputs_from_env", fake_loader
    )

    code = kg_build.main(
        ["--out-dir", str(out_dir), "--pillars", "all"]
    )
    assert code == 0
    assert captured == [kg_build.ALL_PILLARS]
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "ok"
    assert summary["pillars"] == list(kg_build.ALL_PILLARS)
    assert summary["node_count"] > 0
    assert (out_dir / "current.json").is_file()
    assert re.fullmatch(r"[0-9a-f]{64}", summary["source_hash"])
    assert str(out_dir) not in json.dumps(summary)
