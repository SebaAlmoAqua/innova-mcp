import asyncio
import hashlib
import html
import json
import sys
import types
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import (
    adapter,
    catalog,
    cosecha,
    demo as demo_module,
    incident_memory,
    kg_model,
    kg_sqlite,
    kg_traversal,
    observability,
    plant_lookups,
    pivot_diagnostics,
    playbook,
    product_360 as product_360_domain,
    report_engine,
    sap_packing,
    scale_correlation,
    shifts,
    sql_catalog,
)
from innova_reader.adapter import CatalogUnavailable, QueryResult
from innova_reader.catalog import Node
from innova_reader.demo import DemoCatalog, demo_nodes
from innova_reader.server import build_server

SYNTHETIC_SQL = "  SELECT l.lot, r.Fecha\u00a0FROM synthetic_lote WHERE x < 2  "
SYNTHETIC_SHA = hashlib.sha256(SYNTHETIC_SQL.encode("utf-8")).hexdigest()


def synthetic_payload(sql=SYNTHETIC_SQL, filters=None):
    if filters is None:
        filters = (
            "<Mp5PivotGridGridFilter><ParamName>lot</ParamName>"
            "<TableName>l</TableName><ColumnName>lot</ColumnName>"
            "</Mp5PivotGridGridFilter>"
            "<Mp5PivotGridGridFilter><ParamName>regtime</ParamName>"
            "<TableName>r</TableName><ColumnName>Fecha</ColumnName>"
            "</Mp5PivotGridGridFilter>"
        )
    return (
        "<DataRoot><Branch><Sql>"
        f"{html.escape(sql, quote=False)}</Sql>{filters}</Branch></DataRoot>"
    )


def call(name: str, arguments: dict) -> dict:
    result = asyncio.run(build_server(DemoCatalog()).call_tool(name, arguments))
    return json.loads(result.content[0].text)


class BrokenCatalog:
    """Stand-in for a catalog whose operator opt-in is missing."""

    def menu(self):
        raise CatalogUnavailable("INNOVA_SERVER is not set; pass --demo for synthetic data")

    def form(self, gui):
        raise CatalogUnavailable("INNOVA_SERVER is not set; pass --demo for synthetic data")


def test_lists_only_the_catalog_tools():
    tools = {
        tool.name: tool for tool in asyncio.run(build_server(DemoCatalog()).list_tools())
    }

    assert set(tools) == {
        "menu_list",
        "menu_search",
        "form_lookup",
        "cosecha_definition",
        "cosecha_run",
        "sql_tables",
        "sql_columns",
        "sql_count",
        "material_lookup",
        "order_lookup",
        "lot_lookup",
        "product_360",
        "report_analyze",
        "lot_cross_report",
        "scale_incident_search",
        "scale_incident_context",
        "device_inventory",
        "device_status",
        "sap_packing_incidents",
        "report_pivot_inspect",
        "innova_log_errors",
        "integration_errors",
        "device_alarm_errors",
        "incident_memory_search",
        "incident_memory_record",
        "playbook_search",
        "playbook_record",
        "shift_schedule",
        "innova_graph_status",
        "innova_graph_search",
        "innova_graph_neighbors",
        "innova_graph_impact",
        "report_run",
    }
    assert set(tools["report_pivot_inspect"].input_schema["properties"]) == {
        "guiitem",
        "include_source",
    }
    assert set(tools["report_pivot_inspect"].input_schema["required"]) == {
        "guiitem",
    }
    assert set(tools["innova_log_errors"].input_schema["properties"]) == {
        "start",
        "end",
        "category",
        "logtype",
        "obj_contains",
        "max_rows",
    }
    assert set(tools["innova_log_errors"].input_schema["required"]) == {
        "start",
        "end",
    }
    assert set(tools["integration_errors"].input_schema["properties"]) == {
        "start",
        "end",
        "source",
        "only_failures",
        "export_type",
        "handler_id",
        "max_rows",
    }
    assert set(tools["integration_errors"].input_schema["required"]) == {
        "start",
        "end",
    }
    assert set(tools["device_alarm_errors"].input_schema["properties"]) == {
        "start",
        "end",
        "source",
        "only_active_alarms",
        "device_id",
        "alarm_id",
        "max_rows",
    }
    assert set(tools["device_alarm_errors"].input_schema["required"]) == {
        "start",
        "end",
    }
    assert set(tools["innova_graph_status"].input_schema["properties"]) == set()
    assert set(tools["innova_graph_neighbors"].input_schema["properties"]) == {
        "node_id",
        "direction",
        "rel_types",
        "include_inactive",
        "max_edges",
    }
    assert set(
        tools["innova_graph_neighbors"].input_schema.get("required", [])
    ) == {"node_id"}
    assert set(tools["innova_graph_impact"].input_schema["properties"]) == {
        "node_id",
        "direction",
        "target_node_id",
        "max_depth",
        "max_nodes",
        "rel_types",
        "allow_hubs",
        "include_inactive",
    }
    assert set(
        tools["innova_graph_impact"].input_schema.get("required", [])
    ) == {"node_id"}
    assert set(tools["innova_graph_search"].input_schema["properties"]) == {
        "query",
        "kind",
        "subsystem",
        "tier",
        "active_only",
        "page",
        "page_size",
    }
    assert (
        set(tools["innova_graph_search"].input_schema.get("required", []))
        == set()
    )
    assert (
        set(tools["innova_graph_status"].input_schema.get("required", []))
        == set()
    )
    assert set(tools["incident_memory_search"].input_schema["properties"]) == {
        "case_id",
        "component",
        "operation",
        "error_code",
        "include_history",
        "max_rows",
    }
    assert (
        set(tools["incident_memory_search"].input_schema.get("required", []))
        == set()
    )
    assert set(tools["incident_memory_record"].input_schema["properties"]) == {
        "case_id",
        "component",
        "operation",
        "error_code",
        "evidence_ref",
        "status",
        "cause_code",
        "resolution_code",
        "decided_by",
    }
    assert set(tools["incident_memory_record"].input_schema["required"]) == {
        "case_id",
        "component",
        "operation",
        "error_code",
        "evidence_ref",
    }
    assert set(tools["playbook_search"].input_schema["properties"]) == {
        "term",
        "context",
        "route_kind",
        "limit",
    }
    assert (
        set(tools["playbook_search"].input_schema.get("required", [])) == set()
    )
    assert set(tools["playbook_record"].input_schema["properties"]) == {
        "route_key",
        "term_code",
        "context_code",
        "route_kind",
        "target_ref",
        "evidence_ref",
        "status",
        "target_field",
        "verified_sql_sha256",
        "verified_source_hash",
        "verified_snapshot_id",
        "decided_by",
    }
    assert set(tools["playbook_record"].input_schema["required"]) == {
        "route_key",
        "term_code",
        "context_code",
        "route_kind",
        "target_ref",
        "evidence_ref",
    }
    assert set(tools["shift_schedule"].input_schema["properties"]) == {
        "section",
        "dayprofile",
        "include_inactive",
    }
    assert (
        set(tools["shift_schedule"].input_schema.get("required", [])) == set()
    )
    assert set(tools["sap_packing_incidents"].input_schema["properties"]) == {
        "start",
        "end",
        "max_rows",
    }
    assert set(tools["sap_packing_incidents"].input_schema["required"]) == {
        "start",
        "end",
    }
    assert set(tools["scale_incident_context"].input_schema["properties"]) == {
        "event_ref",
        "lookback_hours",
    }
    assert set(tools["scale_incident_context"].input_schema["required"]) == {
        "event_ref",
        "lookback_hours",
    }
    assert set(tools["device_inventory"].input_schema["properties"]) == {
        "query",
        "device_id",
        "include_inactive",
        "after_id",
        "max_rows",
    }
    assert (
        set(tools["device_inventory"].input_schema.get("required", [])) == set()
    )
    assert set(tools["device_status"].input_schema["properties"]) == {
        "device_id",
    }
    assert set(tools["device_status"].input_schema["required"]) == {
        "device_id",
    }
    assert set(tools["scale_incident_search"].input_schema["properties"]) == {
        "start",
        "end",
        "max_rows",
    }
    assert set(tools["scale_incident_search"].input_schema["required"]) == {
        "start",
        "end",
    }
    assert set(tools["cosecha_definition"].input_schema["properties"]) == {
        "include_sql"
    }
    assert set(tools["cosecha_run"].input_schema["properties"]) == {
        "start",
        "end",
        "lot",
        "max_rows",
    }
    assert set(tools["sql_tables"].input_schema["properties"]) == {
        "query",
        "schema",
        "page",
        "page_size",
    }
    assert set(tools["sql_columns"].input_schema["properties"]) == {
        "table",
        "schema",
        "page",
        "page_size",
    }
    assert set(tools["sql_count"].input_schema["properties"]) == {
        "table",
        "schema",
    }
    assert set(tools["material_lookup"].input_schema["properties"]) == {
        "query",
        "code",
        "material",
        "active_only",
        "include_packaging",
        "page",
        "page_size",
    }
    assert set(tools["order_lookup"].input_schema["properties"]) == {
        "code",
        "order",
        "material",
        "material_code",
        "query",
        "active_only",
        "include_lines",
        "page",
        "page_size",
    }
    assert set(tools["lot_lookup"].input_schema["properties"]) == {
        "lot",
        "code",
        "query",
        "active_only",
        "page",
        "page_size",
    }
    assert set(tools["product_360"].input_schema["properties"]) == {
        "material_id",
        "code",
        "customer_id",
        "include_packaging",
        "include_content_specs",
        "include_layouts",
        "max_children",
    }
    assert (
        set(tools["product_360"].input_schema.get("required", [])) == set()
    )
    assert set(tools["report_analyze"].input_schema["properties"]) == {
        "guiitem",
        "guinode",
    }
    assert set(tools["lot_cross_report"].input_schema["properties"]) == {
        "start",
        "end",
        "lot",
        "max_rows",
    }
    assert set(tools["report_run"].input_schema["properties"]) == {
        "guiitem",
        "variant_id",
        "start",
        "end",
        "lot",
        "max_rows",
    }
    assert set(tools["report_run"].input_schema["required"]) == {"guiitem"}


def test_menu_list_tool_pages_the_demo_menu():
    payload = call("menu_list", {"page": 1, "page_size": 2})

    assert [item["name"] for item in payload["items"]] == ["Producción", "Órdenes de Producción"]
    assert payload["has_more"] is True


def test_menu_search_tool_finds_named_module():
    payload = call("menu_search", {"query": "Impresoras"})

    assert [item["guinode"] for item in payload["items"]] == [820]


class CountingCatalog:
    """Demo catalog that counts how many reads each tool performs."""

    def __init__(self):
        self.menu_calls = 0
        self.form_calls = []

    def menu(self):
        self.menu_calls += 1
        return demo_nodes()

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        return tuple(node for node in demo_nodes() if node.guiitem == guiitem)


def counting_call(source, name, arguments):
    result = asyncio.run(build_server(source).call_tool(name, arguments))
    return json.loads(result.content[0].text)


def test_form_lookup_tool_accepts_shared_guiitem_or_menu_node():
    by_guiitem = call("form_lookup", {"guiitem": 463})
    by_node = call("form_lookup", {"guinode": 800})

    assert by_guiitem["nodes"] == [751, 800]
    assert by_node == by_guiitem


def test_form_lookup_tool_keeps_unrelated_guiitems_apart():
    assert call("form_lookup", {"guiitem": 285})["nodes"] == [493]
    assert call("form_lookup", {"guinode": 493})["nodes"] == [493]


def test_form_lookup_tool_reads_one_form_and_no_menu_for_a_guiitem():
    source = CountingCatalog()

    payload = counting_call(source, "form_lookup", {"guiitem": 285})

    assert payload["nodes"] == [493]
    assert source.form_calls == [285]
    assert source.menu_calls == 0


def test_form_lookup_tool_reads_the_menu_once_for_a_guinode():
    source = CountingCatalog()

    payload = counting_call(source, "form_lookup", {"guinode": 751})

    assert payload["nodes"] == [751, 800]
    assert source.menu_calls == 1
    assert source.form_calls == [463]


def test_form_lookup_tool_reports_a_folder_as_not_a_form():
    payload = call("form_lookup", {"guinode": 100})

    assert payload["error"] == "not_a_form"


def test_form_lookup_tool_reports_sql_presence_without_leaking_text():
    payload = call("form_lookup", {"guiitem": 9010})

    assert payload["sql_detected"] is True
    assert payload["sql_length"] > 0
    blob = json.dumps(payload)
    assert "SELECT" not in blob
    assert "XtraSerializer" not in blob


def test_form_lookup_tool_requires_a_target():
    assert call("form_lookup", {})["error"] == "invalid_request"
    assert call("form_lookup", {"guinode": 999999})["error"] == "not_found"


def test_unavailable_catalog_returns_a_safe_error():
    result = asyncio.run(build_server(BrokenCatalog()).call_tool("menu_list", {}))
    payload = json.loads(result.content[0].text)

    assert payload["error"] == "catalog_unavailable"
    assert "INNOVA_SERVER" in payload["detail"]


class CosechaSource:
    """Catalog stand-in holding one synthetic verified Cosecha definition."""

    def __init__(self, payload=None, result=None, execute_error=None):
        self.menu_calls = 0
        self.form_calls = []
        self.execute_calls = []
        self.payload = synthetic_payload() if payload is None else payload
        self.result = QueryResult((), (), False) if result is None else result
        self.execute_error = execute_error

    def menu(self):
        self.menu_calls += 1
        return demo_nodes()

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        if guiitem != cosecha.COSECHA_GUIITEM:
            return ()
        return (
            Node(
                493,
                200,
                catalog.MENU_GUI,
                20,
                True,
                "Cosecha",
                285,
                "TFrmCosecha",
                self.payload,
            ),
        )

    def execute_readonly(self, statement, params=(), *, max_rows=100):
        self.execute_calls.append((statement, params, max_rows))
        if self.execute_error is not None:
            raise self.execute_error
        return self.result


def approve_synthetic(monkeypatch):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", SYNTHETIC_SHA)


def test_cosecha_definition_tool_reads_item_285_metadata_without_sql(monkeypatch):
    approve_synthetic(monkeypatch)
    monkeypatch.delenv(cosecha.SQL_DISCLOSURE_ENV, raising=False)
    source = CosechaSource()

    payload = counting_call(source, "cosecha_definition", {})

    assert source.form_calls == [285]
    assert source.menu_calls == 0
    assert payload["guiitem"] == 285
    assert payload["sql_sha256"] == SYNTHETIC_SHA
    assert payload["sql_length"] == len(SYNTHETIC_SQL)
    assert payload["filters"] == [
        {"param_name": "lot", "table_name": "l", "column_name": "lot"},
        {"param_name": "regtime", "table_name": "r", "column_name": "Fecha"},
    ]
    assert payload["sql_included"] is False
    assert "sql" not in payload
    assert SYNTHETIC_SQL not in json.dumps(payload)


def test_cosecha_definition_tool_reveals_sql_only_with_env_and_request(monkeypatch):
    approve_synthetic(monkeypatch)
    source = CosechaSource()
    monkeypatch.delenv(cosecha.SQL_DISCLOSURE_ENV, raising=False)

    refused = counting_call(source, "cosecha_definition", {"include_sql": True})
    assert refused["sql_omitted"] == "env_opt_in_required"
    assert "sql" not in refused

    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    metadata = counting_call(source, "cosecha_definition", {})
    assert "sql" not in metadata

    revealed = counting_call(source, "cosecha_definition", {"include_sql": True})
    assert revealed["sql"] == SYNTHETIC_SQL
    assert revealed["sql_included"] is True


def test_cosecha_definition_tool_rejects_drift_without_leaking_sql(monkeypatch):
    approve_synthetic(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    drifted = synthetic_payload(sql=SYNTHETIC_SQL + " AND 1 = 1")
    source = CosechaSource(drifted)

    payload = counting_call(
        source, "cosecha_definition", {"include_sql": True}
    )

    assert payload["error"] == "definition_drift"
    assert source.form_calls == [285]
    assert SYNTHETIC_SQL not in json.dumps(payload)
    assert "SELECT" not in json.dumps(payload)


def test_demo_catalog_accepts_a_truly_empty_node_tuple():
    empty = DemoCatalog(())

    menu = counting_call(empty, "menu_list", {})
    form = counting_call(empty, "form_lookup", {"guiitem": 463})

    assert menu["total"] == 0
    assert menu["items"] == []
    assert form["nodes"] == []
    assert form["fields"] == []


RUN_SQL = (
    "  SELECT l.lot, r.Fecha\u00a0FROM synthetic_lote l "
    "JOIN synthetic_reg r ON r.id = l.id "
    "where l.lot not in(1028)  {0} \n"
    "--1=1{0} trailing comment\n"
)
RUN_SHA = hashlib.sha256(RUN_SQL.encode("utf-8")).hexdigest()


def approve_run(monkeypatch):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", RUN_SHA)


def run_source(payload=None, **kwargs):
    return CosechaSource(
        synthetic_payload(sql=RUN_SQL) if payload is None else payload, **kwargs
    )


def test_cosecha_run_requires_execution_opt_in_before_any_source_read(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.delenv(cosecha.SQL_EXECUTION_ENV, raising=False)
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    source = run_source()

    payload = counting_call(
        source,
        "cosecha_run",
        {"start": "2026-11-24T01:00", "end": "2026-11-24T02:00", "lot": 5},
    )

    assert payload == {
        "error": "execution_disabled",
        "detail": "Set INNOVA_COSECHA_RUN=1 to enable verified historical Cosecha execution.",
    }
    assert source.form_calls == []
    assert source.execute_calls == []
    assert RUN_SQL not in json.dumps(payload)


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({}, "invalid_filter"),
        ({"start": "2026-11-24T01:00"}, "invalid_filter"),
        ({"start": "2026-11-24T01:00", "end": "2026-11-24T01:00"}, "invalid_filter"),
        ({"start": "2026-11-24T01:00Z", "end": "2026-11-24T02:00Z"}, "invalid_filter"),
        ({"lot": 0}, "invalid_filter"),
        ({"lot": True}, "invalid_filter"),
        ({"lot": 1, "max_rows": 0}, "invalid_limit"),
        ({"lot": 1, "max_rows": 501}, "invalid_limit"),
        ({"lot": 1, "max_rows": True}, "invalid_limit"),
    ],
)
def test_cosecha_run_validates_parameters_before_reading_the_definition(
    monkeypatch, arguments, code
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = run_source()

    payload = counting_call(source, "cosecha_run", arguments)

    assert payload["error"] == code
    assert source.form_calls == []
    assert source.execute_calls == []
    assert RUN_SQL not in json.dumps(payload)


def test_cosecha_run_rejects_drift_before_execution(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    drifted = synthetic_payload(sql=RUN_SQL + " AND 1 = 1")
    source = run_source(drifted)

    payload = counting_call(source, "cosecha_run", {"lot": 5})

    assert payload["error"] == "definition_drift"
    assert source.form_calls == [285]
    assert source.execute_calls == []
    assert RUN_SQL not in json.dumps(payload)
    assert "SELECT" not in json.dumps(payload)


def test_cosecha_run_rejects_unsafe_template_before_execution(monkeypatch):
    unsafe_sql = "SELECT l.lot FROM synthetic_lote l {0}; -- x\n"
    monkeypatch.setattr(
        cosecha,
        "COSECHA_SQL_SHA256",
        hashlib.sha256(unsafe_sql.encode("utf-8")).hexdigest(),
    )
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = run_source(synthetic_payload(sql=unsafe_sql))

    payload = counting_call(source, "cosecha_run", {"lot": 5})

    assert payload["error"] == "unsafe_statement"
    assert source.execute_calls == []
    assert unsafe_sql not in json.dumps(payload)


def test_cosecha_run_executes_only_the_verified_parameterized_query(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    result = QueryResult(
        columns=("lot", "Fecha"),
        rows=({"lot": 77, "Fecha": "2026-11-24T01:30:00"},),
        truncated=False,
    )
    source = run_source(result=result)

    payload = counting_call(
        source,
        "cosecha_run",
        {
            "start": "2026-11-24T01:00",
            "end": "2026-11-24T02:00",
            "lot": 77,
            "max_rows": 25,
        },
    )

    assert source.form_calls == [285]
    assert len(source.execute_calls) == 1
    statement, params, max_rows = source.execute_calls[0]
    assert "AND r.Fecha >= ? AND r.Fecha < ? AND l.lot = ?" in statement
    assert "--1=1{0} trailing comment" in statement
    assert params == (
        cosecha.parse_query_request(
            start="2026-11-24T01:00", end="2026-11-24T02:00"
        ).start,
        cosecha.parse_query_request(
            start="2026-11-24T01:00", end="2026-11-24T02:00"
        ).end,
        77,
    )
    assert max_rows == 25
    assert payload == {
        "guiitem": 285,
        "sql_sha256": RUN_SHA,
        "filters": {
            "start": "2026-11-24T01:00:00",
            "end": "2026-11-24T02:00:00",
            "lot": 77,
            "timezone": "server_local",
        },
        "columns": ["lot", "Fecha"],
        "rows": [{"lot": 77, "Fecha": "2026-11-24T01:30:00"}],
        "row_count": 1,
        "max_rows": 25,
        "truncated": False,
        "warning": (
            "Read-only historical NOLOCK query; not a transactional snapshot "
            "and UI parity is pending."
        ),
    }
    blob = json.dumps(payload)
    assert "SELECT" not in blob
    assert "sql" not in payload


def test_cosecha_run_reports_lot_only_filter_and_truncation(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    result = QueryResult(
        columns=("lot",),
        rows=({"lot": 1},),
        truncated=True,
    )
    source = run_source(result=result)

    payload = counting_call(source, "cosecha_run", {"lot": 1})

    assert payload["filters"] == {
        "start": None,
        "end": None,
        "lot": 1,
        "timezone": "server_local",
    }
    assert payload["truncated"] is True
    assert payload["row_count"] == 1
    assert payload["max_rows"] == cosecha.DEFAULT_MAX_ROWS
    statement, params, max_rows = source.execute_calls[0]
    assert "AND l.lot = ?" in statement
    assert "AND r.Fecha" not in statement
    assert tuple(params) == (1,)
    assert max_rows == cosecha.DEFAULT_MAX_ROWS


def test_cosecha_run_maps_catalog_unavailable_safely(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = run_source(
        execute_error=CatalogUnavailable(
            "Historical Cosecha execution is unavailable in demo mode"
        )
    )

    payload = counting_call(source, "cosecha_run", {"lot": 1})

    assert payload == {
        "error": "catalog_unavailable",
        "detail": "Historical Cosecha execution is unavailable in demo mode",
    }


class TwoStageCatalog:
    """Source exposing the narrow index and page-scoped XML seam."""

    def __init__(self, nodes=None):
        self.nodes = tuple(demo_nodes() if nodes is None else nodes)
        self.menu_calls = 0
        self.menu_index_calls = 0
        self.item_xml_calls = []
        self.form_calls = []

    def menu(self):
        self.menu_calls += 1
        return self.nodes

    def menu_index(self):
        self.menu_index_calls += 1
        return tuple(replace(node, xmldata=None) for node in self.nodes)

    def item_xml(self, guiitems):
        self.item_xml_calls.append(tuple(guiitems))
        payloads = {}
        for node in self.nodes:
            if node.guiitem is not None:
                payloads.setdefault(node.guiitem, node.xmldata)
        return {item: payloads[item] for item in guiitems if item in payloads}

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        return tuple(node for node in self.nodes if node.guiitem == guiitem)


def test_menu_list_uses_two_stage_read_without_loading_the_full_menu():
    source = TwoStageCatalog()

    payload = counting_call(source, "menu_list", {"page": 1, "page_size": 2})

    assert payload == counting_call(
        CountingCatalog(), "menu_list", {"page": 1, "page_size": 2}
    )
    assert source.menu_calls == 0
    assert source.menu_index_calls == 1
    assert source.item_xml_calls == [(463,)]


def test_menu_search_uses_two_stage_read_and_matches_single_stage_payload():
    source = TwoStageCatalog()

    payload = counting_call(
        source, "menu_search", {"query": "producción", "page": 1, "page_size": 25}
    )

    assert payload == counting_call(
        CountingCatalog(),
        "menu_search",
        {"query": "producción", "page": 1, "page_size": 25},
    )
    assert source.menu_calls == 0
    assert source.menu_index_calls == 1
    assert source.item_xml_calls == [(463,)]


def test_form_lookup_guinode_reads_narrow_index_without_menu_xml():
    source = TwoStageCatalog()

    payload = counting_call(source, "form_lookup", {"guinode": 751})

    assert payload["nodes"] == [751, 800]
    assert source.menu_calls == 0
    assert source.menu_index_calls == 1
    assert source.item_xml_calls == []
    assert source.form_calls == [463]


def test_two_stage_server_reads_live_source_without_cross_call_caching():
    source = TwoStageCatalog()
    first = counting_call(source, "menu_search", {"query": "Nueva"})
    assert first["total"] == 0
    assert source.item_xml_calls == []

    source.nodes = (
        Node(
            1,
            None,
            catalog.MENU_GUI,
            10,
            True,
            "Nueva Estación",
            700,
            "TFrmNew",
            "<DataRoot><Sql>SELECT 1</Sql></DataRoot>",
        ),
    )
    second = counting_call(source, "menu_search", {"query": "Nueva"})

    assert [item["name"] for item in second["items"]] == ["Nueva Estación"]
    assert second["items"][0]["sql_detected"] is True
    assert source.menu_calls == 0
    assert source.menu_index_calls == 2
    assert source.item_xml_calls == [(700,)]

    source.nodes = (
        Node(
            1,
            None,
            catalog.MENU_GUI,
            10,
            True,
            "Nueva Estación",
            700,
            "TFrmNew",
            None,
        ),
    )
    third = counting_call(source, "menu_search", {"query": "Nueva"})

    assert third["items"][0]["sql_detected"] is False
    assert source.item_xml_calls == [(700,), (700,)]


def test_minimal_source_without_two_stage_seam_falls_back_to_menu():
    source = CountingCatalog()

    payload = counting_call(source, "menu_list", {"page": 1, "page_size": 2})

    assert payload == call("menu_list", {"page": 1, "page_size": 2})
    assert source.menu_calls == 1


def test_unconfigured_source_exposes_two_stage_methods_as_catalog_unavailable():
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    with pytest.raises(CatalogUnavailable):
        source.menu_index()
    with pytest.raises(CatalogUnavailable):
        source.item_xml([463])

    payload = counting_call(source, "menu_list", {})
    assert payload["error"] == "catalog_unavailable"


class SqlCountingCatalog:
    """Source stand-in recording SQL catalog reads and returning fixtures."""

    def __init__(self):
        self.tables = [sql_catalog.SqlTable("dbo", "demo_lots")]
        self.columns = [
            sql_catalog.SqlColumn(1, "lot", "int", 4, 10, 0, False, True)
        ]
        self.row_count = sql_catalog.SqlRowCount("dbo", "demo_lots", 42)
        self.calls = []

    def menu(self):
        return demo_nodes()

    def form(self, guiitem):
        return ()

    def sql_tables(self, *, schema=None, query=None, page=1, page_size=25):
        self.calls.append(("sql_tables", schema, query, page, page_size))
        return (list(self.tables), False)

    def sql_columns(self, *, schema, table):
        self.calls.append(("sql_columns", schema, table))
        return list(self.columns)

    def sql_count(self, *, schema, table):
        self.calls.append(("sql_count", schema, table))
        return self.row_count


def test_sql_tables_tool_pages_and_filters_the_demo_catalog():
    payload = call("sql_tables", {"page": 1, "page_size": 2})

    assert [item["full_name"] for item in payload["items"]] == [
        "dbo.base_guiitems",
        "dbo.base_guinodes",
    ]
    assert payload["returned"] == 2
    assert payload["has_more"] is True
    assert payload["schema"] is None
    assert payload["query"] is None

    filtered = call("sql_tables", {"query": "DEMO", "schema": "dbo"})

    assert [item["table"] for item in filtered["items"]] == [
        "demo_lots",
        "demo_orders",
    ]
    assert filtered["returned"] == 2
    assert filtered["has_more"] is False
    assert filtered["schema"] == "dbo"
    assert filtered["query"] == "DEMO"


def test_sql_columns_tool_pages_demo_column_metadata():
    first = call("sql_columns", {"table": "demo_lots", "page": 1, "page_size": 2})

    assert first["schema"] == "dbo"
    assert first["table"] == "demo_lots"
    assert first["full_name"] == "dbo.demo_lots"
    assert first["page"] == 1
    assert first["page_size"] == 2
    assert first["total"] == 4
    assert [column["name"] for column in first["columns"]] == ["lot", "regtime"]
    assert first["columns"][0]["position"] == 1
    assert first["columns"][0]["is_identity"] is True
    assert first["has_more"] is True

    second = call("sql_columns", {"table": "demo_lots", "page": 2, "page_size": 2})

    assert [column["name"] for column in second["columns"]] == [
        "species",
        "net_weight_kg",
    ]
    assert second["has_more"] is False


def test_sql_count_tool_reports_approximate_partition_count():
    payload = call("sql_count", {"table": "demo_lots"})

    assert payload == {
        "schema": "dbo",
        "table": "demo_lots",
        "full_name": "dbo.demo_lots",
        "approx_rows": 900,
        "approximate": True,
        "source": "sys.partitions",
        "warning": sql_catalog.APPROX_COUNT_WARNING,
    }


@pytest.mark.parametrize(
    "name, arguments, code",
    [
        ("sql_tables", {"schema": "dbo; DROP TABLE x"}, "invalid_identifier"),
        ("sql_tables", {"query": "bad\x00query"}, "invalid_query"),
        ("sql_tables", {"query": "x" * 129}, "invalid_query"),
        ("sql_tables", {"page": 0}, "invalid_pagination"),
        ("sql_tables", {"page": True}, "invalid_pagination"),
        ("sql_tables", {"page_size": 201}, "invalid_pagination"),
        ("sql_tables", {"page_size": True}, "invalid_pagination"),
        ("sql_columns", {"table": "bad table"}, "invalid_identifier"),
        ("sql_columns", {"table": "demo_lots", "page": 0}, "invalid_pagination"),
        ("sql_columns", {"table": "demo_lots", "page_size": True}, "invalid_pagination"),
        ("sql_count", {"table": "dbo.demo_lots"}, "invalid_identifier"),
    ],
)
def test_sql_tools_validate_parameters_before_touching_source(
    name, arguments, code
):
    source = SqlCountingCatalog()

    payload = counting_call(source, name, arguments)

    assert payload["error"] == code
    assert source.calls == []


def test_sql_tools_report_table_not_found():
    columns = call("sql_columns", {"table": "missing_table"})
    count = call("sql_count", {"table": "missing_table"})

    assert columns["error"] == "table_not_found"
    assert "dbo.missing_table" in columns["detail"]
    assert count["error"] == "table_not_found"
    assert "dbo.missing_table" in count["detail"]


def test_sql_tools_pass_validated_requests_to_source():
    source = SqlCountingCatalog()

    tables = counting_call(
        source, "sql_tables", {"query": "  demo  ", "page": 2, "page_size": 5}
    )
    assert source.calls == [("sql_tables", None, "demo", 2, 5)]
    assert tables["page"] == 2
    assert tables["page_size"] == 5
    assert tables["query"] == "demo"
    assert tables["items"][0]["full_name"] == "dbo.demo_lots"
    assert tables["returned"] == 1
    assert tables["has_more"] is False

    columns = counting_call(
        source, "sql_columns", {"table": "demo_lots", "page": 1, "page_size": 10}
    )
    assert ("sql_columns", "dbo", "demo_lots") in source.calls
    assert columns["full_name"] == "dbo.demo_lots"
    assert columns["total"] == 1
    assert columns["columns"][0]["name"] == "lot"

    count = counting_call(source, "sql_count", {"table": "demo_lots"})
    assert ("sql_count", "dbo", "demo_lots") in source.calls
    assert count["approx_rows"] == 42
    assert count["approximate"] is True


def test_unconfigured_source_exposes_sql_catalog_methods_as_catalog_unavailable():
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    with pytest.raises(CatalogUnavailable):
        source.sql_tables()
    with pytest.raises(CatalogUnavailable):
        source.sql_columns(schema="dbo", table="demo_lots")
    with pytest.raises(CatalogUnavailable):
        source.sql_count(schema="dbo", table="demo_lots")

    for name, arguments in (
        ("sql_tables", {}),
        ("sql_columns", {"table": "demo_lots"}),
        ("sql_count", {"table": "demo_lots"}),
    ):
        payload = counting_call(source, name, arguments)
        assert payload["error"] == "catalog_unavailable"
        assert "INNOVA_SERVER" in payload["detail"]


class PlantCountingCatalog(DemoCatalog):
    """Demo catalog that records validated plant lookup requests."""

    def __init__(self):
        super().__init__()
        self.calls = []

    def material_lookup(self, request):
        self.calls.append(("material_lookup", request))
        return super().material_lookup(request)

    def order_lookup(self, request):
        self.calls.append(("order_lookup", request))
        return super().order_lookup(request)

    def lot_lookup(self, request):
        self.calls.append(("lot_lookup", request))
        return super().lot_lookup(request)


def test_material_lookup_tool_pages_and_filters_demo_catalog():
    default = call("material_lookup", {})

    assert [item["code"] for item in default["items"]] == [
        "SYN-PACK-001",
        "SYN-PKG-005",
        "SYN-RAW-001",
        "SYN-RAW-002",
    ]
    assert default["returned"] == 4
    assert default["has_more"] is False
    assert default["page"] == 1
    assert default["page_size"] == 25
    assert default["warning"] == plant_lookups.REPLICA_WARNING
    assert default["filters"] == {
        "material": None,
        "code": None,
        "query": None,
        "active_only": True,
        "include_packaging": True,
    }
    raw = next(item for item in default["items"] if item["material"] == 9001)
    assert raw["packaging"][0]["packaging_material"] == 9005
    assert raw["packaging"][0]["count"] == 1.0
    assert len(raw["packaging"]) == 2

    inactive = call("material_lookup", {"active_only": False})
    assert [item["code"] for item in inactive["items"]] == [
        "SYN-PACK-001",
        "SYN-PACK-002",
        "SYN-PKG-005",
        "SYN-RAW-001",
        "SYN-RAW-002",
    ]
    assert len(inactive["items"]) == 5

    page_one = call("material_lookup", {"page": 1, "page_size": 2})
    page_two = call("material_lookup", {"page": 2, "page_size": 2})
    assert [item["code"] for item in page_one["items"]] == [
        "SYN-PACK-001",
        "SYN-PKG-005",
    ]
    assert page_one["has_more"] is True
    assert [item["code"] for item in page_two["items"]] == [
        "SYN-RAW-001",
        "SYN-RAW-002",
    ]
    assert page_two["has_more"] is False

    by_code = call("material_lookup", {"code": "EXT-RAW-002"})
    assert [item["material"] for item in by_code["items"]] == [9002]
    assert by_code["items"][0]["packaging"][0]["packaging_code"] == "SYN-PACK-001"

    by_query = call("material_lookup", {"query": "RAW"})
    assert [item["code"] for item in by_query["items"]] == [
        "SYN-RAW-001",
        "SYN-RAW-002",
    ]

    escaped = call("material_lookup", {"query": "SYN-RAW-00%"})
    assert escaped["items"] == []

    no_packaging = call(
        "material_lookup", {"material": 9001, "include_packaging": False}
    )
    assert [item["material"] for item in no_packaging["items"]] == [9001]
    assert no_packaging["items"][0]["packaging"] == []


def test_order_lookup_tool_pages_and_filters_demo_catalog():
    default = call("order_lookup", {})

    assert [item["order"] for item in default["items"]] == [9502, 9501, 9504]
    assert default["returned"] == 3
    assert default["has_more"] is False
    assert default["warning"] == plant_lookups.REPLICA_WARNING
    assert default["filters"] == {
        "order": None,
        "code": None,
        "material": None,
        "material_code": None,
        "query": None,
        "active_only": True,
        "include_lines": True,
    }
    by_order = {item["order"]: item for item in default["items"]}
    assert len(by_order[9501]["lines"]) == 2
    assert by_order[9501]["lines_truncated"] is False
    assert by_order[9501]["lines"][0]["material_code"] == "SYN-RAW-001"
    assert by_order[9504]["lines_truncated"] is True
    assert len(by_order[9504]["lines"]) == plant_lookups.MAX_LINES_PER_ORDER

    inactive = call("order_lookup", {"active_only": False})
    assert [item["order"] for item in inactive["items"]] == [9502, 9501, 9503, 9504]

    by_material = call("order_lookup", {"material": 9001})
    assert [item["order"] for item in by_material["items"]] == [9501, 9504]

    by_material_code = call("order_lookup", {"material_code": "EXT-RAW-002"})
    assert [item["order"] for item in by_material_code["items"]] == [9501]

    by_code = call("order_lookup", {"code": "EXT-ORD-102"})
    assert [item["order"] for item in by_code["items"]] == [9502]

    by_query = call("order_lookup", {"query": "legacy", "active_only": False})
    assert [item["order"] for item in by_query["items"]] == [9503]

    by_id = call("order_lookup", {"order": 9502})
    assert [item["order"] for item in by_id["items"]] == [9502]

    no_lines = call("order_lookup", {"order": 9504, "include_lines": False})
    assert no_lines["items"][0]["lines"] == []
    assert no_lines["items"][0]["lines_truncated"] is False

    page_one = call("order_lookup", {"page": 1, "page_size": 2})
    page_two = call("order_lookup", {"page": 2, "page_size": 2})
    assert [item["order"] for item in page_one["items"]] == [9502, 9501]
    assert page_one["has_more"] is True
    assert [item["order"] for item in page_two["items"]] == [9504]
    assert page_two["has_more"] is False


def test_lot_lookup_tool_pages_and_filters_demo_catalog():
    default = call("lot_lookup", {})

    assert [item["lot"] for item in default["items"]] == [9702, 9701, 9703]
    assert default["returned"] == 3
    assert default["has_more"] is False
    assert default["warning"] == plant_lookups.REPLICA_WARNING
    assert default["filters"] == {
        "lot": None,
        "code": None,
        "query": None,
        "active_only": False,
    }

    active = call("lot_lookup", {"active_only": True})
    assert [item["lot"] for item in active["items"]] == [9702, 9701]

    by_id = call("lot_lookup", {"lot": 9701})
    assert [item["lot"] for item in by_id["items"]] == [9701]
    assert by_id["items"][0]["plot"] == "PLOT-A"

    by_code = call("lot_lookup", {"code": "EXT-LOT-002"})
    assert [item["lot"] for item in by_code["items"]] == [9702]

    by_query = call("lot_lookup", {"query": "CERT-001"})
    assert [item["lot"] for item in by_query["items"]] == [9701]

    escaped = call("lot_lookup", {"query": "SYN_LOT"})
    assert escaped["items"] == []


@pytest.mark.parametrize(
    "name, arguments, code",
    [
        ("material_lookup", {"material": 0}, "invalid_filter"),
        ("material_lookup", {"material": True}, "invalid_filter"),
        ("material_lookup", {"code": "\tcode"}, "invalid_filter"),
        ("material_lookup", {"query": "x" * 129}, "invalid_filter"),
        ("material_lookup", {"page": 0}, "invalid_pagination"),
        ("material_lookup", {"page": True}, "invalid_pagination"),
        ("material_lookup", {"page_size": 101}, "invalid_pagination"),
        ("material_lookup", {"page_size": True}, "invalid_pagination"),
        ("order_lookup", {"order": 0}, "invalid_filter"),
        ("order_lookup", {"material": True}, "invalid_filter"),
        ("order_lookup", {"material_code": "bad\x00code"}, "invalid_filter"),
        ("order_lookup", {"page": True}, "invalid_pagination"),
        ("order_lookup", {"page_size": 0}, "invalid_pagination"),
        ("lot_lookup", {"lot": False}, "invalid_filter"),
        ("lot_lookup", {"query": "x" * 129}, "invalid_filter"),
        ("lot_lookup", {"page_size": True}, "invalid_pagination"),
    ],
)
def test_plant_lookup_tools_validate_before_touching_source(name, arguments, code):
    source = PlantCountingCatalog()

    payload = counting_call(source, name, arguments)

    assert payload["error"] == code
    assert source.calls == []


def test_plant_lookup_tools_pass_validated_requests_and_shape_views():
    source = PlantCountingCatalog()

    materials = counting_call(
        source,
        "material_lookup",
        {
            "query": "  raw  ",
            "active_only": True,
            "include_packaging": False,
            "page": 1,
            "page_size": 1,
        },
    )

    material_request = source.calls[-1][1]
    assert isinstance(material_request, plant_lookups.MaterialLookupRequest)
    assert material_request.query == "raw"
    assert material_request.active_only is True
    assert material_request.include_packaging is False
    assert materials["filters"] == {
        "material": None,
        "code": None,
        "query": "raw",
        "active_only": True,
        "include_packaging": False,
    }
    assert materials["items"][0]["code"] == "SYN-RAW-001"
    assert materials["items"][0]["packaging"] == []
    assert materials["has_more"] is True
    assert materials["warning"] == plant_lookups.REPLICA_WARNING

    orders = counting_call(
        source,
        "order_lookup",
        {"material": 9001, "include_lines": False, "page": 1, "page_size": 1},
    )

    order_request = source.calls[-1][1]
    assert isinstance(order_request, plant_lookups.OrderLookupRequest)
    assert order_request.material == 9001
    assert order_request.include_lines is False
    assert orders["items"][0]["order"] == 9501
    assert orders["items"][0]["lines"] == []
    assert orders["has_more"] is True
    assert orders["warning"] == plant_lookups.REPLICA_WARNING

    lots = counting_call(
        source, "lot_lookup", {"query": "  cert-001  ", "active_only": False}
    )

    lot_request = source.calls[-1][1]
    assert isinstance(lot_request, plant_lookups.LotLookupRequest)
    assert lot_request.query == "cert-001"
    assert lot_request.active_only is False
    assert [item["lot"] for item in lots["items"]] == [9701]
    assert lots["warning"] == plant_lookups.REPLICA_WARNING


def test_product_360_tool_demo_sections_and_markers():
    default = call("product_360", {"code": "SYN-RAW-001"})

    assert default["status"] == "ok"
    assert default["demo"] is True
    assert default["material"]["material"] == 9001
    assert default["material"]["active"] is True
    assert default["sections"]["packaging"]["status"] == "available"
    assert default["sections"]["packaging"]["returned_count"] == 2
    overrides = default["sections"]["customer_overrides"]
    assert overrides["status"] == "available"
    assert any(
        item["custom_sapdescription1"] == "1411173"
        for item in overrides["items"]
    )
    specs = default["sections"]["content_specs"]
    assert specs["status"] == "available"
    assert specs["returned_count"] >= 1
    assert default["sections"]["layouts"]["status"] == "not_requested"
    assert "independent point-in-time" in " ".join(default["warnings"])

    with_layouts = call(
        "product_360",
        {
            "material_id": 9001,
            "customer_id": 77,
            "include_layouts": True,
        },
    )
    assert with_layouts["status"] == "ok"
    assert with_layouts["query"]["customer_id"] == 77
    assert [
        item["customer"] for item in with_layouts["sections"]["customer_overrides"]["items"]
    ] == [77]
    layouts = with_layouts["sections"]["layouts"]
    assert layouts["status"] == "available"
    assert layouts["items"]
    assert all("layoutdata" not in item for item in layouts["items"])
    assert any(
        "item_layout" in (item["role"] or "")
        for item in layouts["items"]
    )
    assert any(
        "customer_item_layout" in (item["role"] or "")
        for item in layouts["items"]
    )

    inactive = call("product_360", {"material_id": 9004})
    assert inactive["status"] == "ok"
    assert inactive["demo"] is True
    assert inactive["material"]["active"] is False

    ambiguous = call("product_360", {"code": "SYN-DUP-001"})
    assert ambiguous["status"] == "ambiguous"
    assert ambiguous["demo"] is True
    assert [item["matched_field"] for item in ambiguous["candidates"]] == [
        "code",
        "extcode",
    ]
    assert all(
        section["status"] == "not_requested"
        for section in ambiguous["sections"].values()
    )

    sap_code = call("product_360", {"code": "1411173"})
    assert sap_code["status"] == "ok"
    assert sap_code["material"]["material"] == 9001


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"material_id": 9001, "code": "SYN-RAW-001"},
        {"material_id": True},
        {"material_id": 0},
        {"code": ""},
        {"customer_id": True},
        {"include_packaging": 1},
        {"include_content_specs": "yes"},
        {"include_layouts": 1},
        {"max_children": True},
        {"max_children": 0},
        {"max_children": 201},
    ],
)
def test_product_360_tool_rejects_invalid_requests(arguments):
    source = PlantCountingCatalog()

    payload = counting_call(source, "product_360", arguments)

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}


class ProductCountingCatalog(PlantCountingCatalog):
    def product_360(self, request):
        self.calls.append(("product_360", request))
        return super().product_360(request)


def test_product_360_tool_passes_validated_request_once():
    source = ProductCountingCatalog()

    payload = counting_call(
        source,
        "product_360",
        {
            "code": "  SYN-RAW-001  ",
            "include_layouts": False,
            "max_children": 5,
        },
    )

    assert payload["status"] == "ok"
    assert len(source.calls) == 1
    name, request = source.calls[0]
    assert name == "product_360"
    assert request.code == "SYN-RAW-001"
    assert request.include_layouts is False
    assert request.max_children == 5


def test_product_360_demo_root_material_never_embeds_packaging():
    no_packaging = call(
        "product_360", {"material_id": 9001, "include_packaging": False}
    )
    assert no_packaging["status"] == "ok"
    assert no_packaging["material"]["packaging"] == []

    limited = call("product_360", {"material_id": 9001, "max_children": 1})
    assert limited["status"] == "ok"
    assert limited["material"]["packaging"] == []


def test_product_360_demo_cross_source_code_is_ambiguous(monkeypatch):
    extra = demo_module.CustomerOverrideRecord(
        record_id=99,
        material=9001,
        customer=77,
        customer_code="CUST-77",
        customer_name="Synthetic customer 77",
        name="Synthetic collision",
        active=True,
        custom_sapdescription1="SYN-RAW-002",
    )
    monkeypatch.setattr(
        demo_module,
        "_DEMO_PRODUCT_360_OVERRIDES",
        demo_module._DEMO_PRODUCT_360_OVERRIDES + (extra,),
    )

    ambiguous = call("product_360", {"code": "SYN-RAW-002"})

    assert ambiguous["status"] == "ambiguous"
    assert [item["material"] for item in ambiguous["candidates"]] == [
        9001,
        9002,
    ]
    assert [item["matched_field"] for item in ambiguous["candidates"]] == [
        "custom_sapdescription1",
        "code",
    ]


def test_unconfigured_source_exposes_plant_lookup_methods_as_catalog_unavailable():
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    with pytest.raises(CatalogUnavailable):
        source.material_lookup(plant_lookups.parse_material_request())
    with pytest.raises(CatalogUnavailable):
        source.order_lookup(plant_lookups.parse_order_request())
    with pytest.raises(CatalogUnavailable):
        source.lot_lookup(plant_lookups.parse_lot_request())

    for name, arguments in (
        ("material_lookup", {}),
        ("order_lookup", {}),
        ("lot_lookup", {}),
    ):
        payload = counting_call(source, name, arguments)
        assert payload["error"] == "catalog_unavailable"
        assert "INNOVA_SERVER" in payload["detail"]

    with pytest.raises(CatalogUnavailable):
        source.product_360(
            product_360_domain.validate_product_360_request(material_id=9001)
        )
    payload = counting_call(source, "product_360", {"material_id": 9001})
    assert payload["error"] == "catalog_unavailable"
    assert "INNOVA_SERVER" in payload["detail"]


DEMO_REPORT_SQL = "SELECT COD_CLIENTE, NOMBRE FROM CLIENTES WHERE ACTIVO = 1"


def test_report_analyze_tool_reads_menu_node_and_guiitem_equivalently():
    by_guiitem = call("report_analyze", {"guiitem": 9010})
    by_node = call("report_analyze", {"guinode": 810})

    assert by_guiitem == by_node
    assert by_guiitem["guiitem"] == 9010
    assert by_guiitem["nodes"] == [810]
    assert by_guiitem["statement_kind"] == "select"
    assert by_guiitem["readonly_eligible"] is True
    assert by_guiitem["tables"] == ["CLIENTES"]
    assert by_guiitem["optimization_status"] == "original_only"
    assert by_guiitem["drift_detected"] is False
    assert by_guiitem["sql_sha256"] == hashlib.sha256(
        DEMO_REPORT_SQL.encode("utf-8")
    ).hexdigest()
    blob = json.dumps(by_guiitem)
    assert DEMO_REPORT_SQL not in blob
    assert "sql" not in by_guiitem


def test_report_analyze_tool_handles_missing_sql_folder_and_invalid_targets(
    monkeypatch,
):
    assert call("report_analyze", {"guiitem": 285})["error"] == "no_sql_found"
    assert call("report_analyze", {"guinode": 100})["error"] == "not_a_form"
    assert call("report_analyze", {"guinode": 999999})["error"] == "not_found"
    assert call("report_analyze", {})["error"] == "invalid_request"

    source = CountingCatalog()
    for arguments in (
        {"guiitem": True},
        {"guiitem": 0},
        {"guiitem": -3},
        {"guinode": True},
        {"guinode": 0},
        {"guinode": -1},
    ):
        payload = counting_call(source, "report_analyze", arguments)
        assert payload["error"] == "invalid_request"
    assert source.menu_calls == 0
    assert source.form_calls == []


def test_report_analyze_tool_detects_cosecha_drift_without_sql_leak(monkeypatch):
    approve_synthetic(monkeypatch)
    source = CosechaSource()
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")

    payload = counting_call(source, "report_analyze", {"guiitem": 285})

    assert payload["optimization_status"] == "drift_detected"
    assert payload["drift_detected"] is True
    assert payload["guiitem"] == 285
    blob = json.dumps(payload)
    assert SYNTHETIC_SQL not in blob
    assert "SELECT" not in blob
    assert "sql" not in payload


class ReportSource:
    """Catalog stand-in exposing one synthetic report form."""

    def __init__(self, nodes):
        self.nodes = tuple(nodes)
        self.menu_calls = 0
        self.form_calls = []

    def menu(self):
        self.menu_calls += 1
        return self.nodes

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        return tuple(node for node in self.nodes if node.guiitem == guiitem)


def test_report_analyze_tool_returns_filters_tables_and_findings():
    sql = (
        "SELECT l.lot, COUNT(*) FROM dbo.synthetic_lots AS l WITH (NOLOCK) "
        "JOIN dbo.synthetic_reg AS r ON r.lot = l.lot "
        "GROUP BY l.lot"
    )
    source = ReportSource(
        (
            Node(
                555,
                None,
                catalog.MENU_GUI,
                10,
                True,
                "Synthetic report",
                555,
                "TFrmSynthetic",
                synthetic_payload(sql=sql),
            ),
        )
    )

    payload = counting_call(source, "report_analyze", {"guiitem": 555})

    assert source.form_calls == [555]
    assert payload["nodes"] == [555]
    assert payload["tables"] == ["dbo.synthetic_lots", "dbo.synthetic_reg"]
    assert [(f["param_name"], f["table_name"], f["column_name"]) for f in payload["filters"]] == [
        ("lot", "l", "lot"),
        ("regtime", "r", "Fecha"),
    ]
    assert payload["metrics"]["has_group_by"] is True
    assert payload["metrics"]["has_nolock"] is True
    codes = {finding["code"] for finding in payload["findings"]}
    assert "nolock_hint" in codes
    assert sql not in json.dumps(payload)


def test_report_analyze_and_cosecha_definition_expose_discovery_columns_without_sql(
    monkeypatch,
):
    from dataclasses import replace
    from innova_reader import report_engine, report_runner

    approve_synthetic(monkeypatch)
    monkeypatch.delenv(cosecha.SQL_DISCLOSURE_ENV, raising=False)
    source = CosechaSource()

    # Drifted guiitem 285 must NOT advertise approved_output_columns.
    drifted_285 = counting_call(source, "report_analyze", {"guiitem": 285})
    assert drifted_285["optimization_status"] == "drift_detected"
    assert drifted_285["output_columns"] == ["lot", "Fecha"]
    assert "approved_output_columns" not in drifted_285
    assert drifted_285["sql_included"] is False

    # Verified guiitem 285 exposes approved_output_columns without revealing SQL.
    verified_variant = replace(
        report_engine.DEFAULT_APPROVED_VARIANTS[285],
        approved_source_sha256=SYNTHETIC_SHA,
    )
    verified_spec = replace(
        report_runner.APPROVED_EXECUTION_SPECS[285],
        approved_source_sha256=SYNTHETIC_SHA,
    )
    monkeypatch.setitem(
        report_engine.DEFAULT_APPROVED_VARIANTS, 285, verified_variant
    )
    monkeypatch.setitem(
        report_runner.APPROVED_EXECUTION_SPECS, 285, verified_spec
    )

    analyzed_285 = counting_call(source, "report_analyze", {"guiitem": 285})
    assert analyzed_285["optimization_status"] == "verified_available"
    assert analyzed_285["output_columns"] == ["lot", "Fecha"]
    assert analyzed_285["output_columns_has_wildcard"] is False
    assert analyzed_285["output_columns_truncated"] is False
    assert analyzed_285["approved_output_columns"] == list(
        verified_spec.approved_output_columns
    )
    assert analyzed_285["sql_included"] is False
    assert "sql" not in analyzed_285
    assert SYNTHETIC_SQL not in json.dumps(analyzed_285)
    assert "WHERE x < 2" not in json.dumps(analyzed_285)

    cosecha_meta = counting_call(source, "cosecha_definition", {})
    assert cosecha_meta["approved_output_columns"] == list(
        verified_spec.approved_output_columns
    )
    assert cosecha_meta["sql_included"] is False
    assert "sql" not in cosecha_meta
    assert SYNTHETIC_SQL not in json.dumps(cosecha_meta)

    unapproved_report = call("report_analyze", {"guiitem": 9010})
    assert "output_columns" in unapproved_report
    assert "approved_output_columns" not in unapproved_report
    assert unapproved_report["sql_included"] is False


class CrossSource(CosechaSource):
    """Cosecha source with bounded lot and order helpers."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lot_calls = []
        self.order_calls = []

    def lots_by_ids(self, lot_ids):
        self.lot_calls.append(list(lot_ids))
        return DemoCatalog().lots_by_ids(lot_ids)

    def orders_by_source_lots(self, lot_ids):
        self.order_calls.append(list(lot_ids))
        return DemoCatalog().orders_by_source_lots(lot_ids)


class OrderBoundCrossSource(CrossSource):
    """Cross-report source with injectable order rows or failure."""

    def __init__(self, *args, order_rows=None, order_error=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.injected_order_rows = order_rows
        self.injected_order_error = order_error

    def orders_by_source_lots(self, lot_ids):
        self.order_calls.append(list(lot_ids))
        if self.injected_order_error is not None:
            raise self.injected_order_error
        if self.injected_order_rows is not None:
            return self.injected_order_rows
        return DemoCatalog().orders_by_source_lots(lot_ids)


def source_order_payload(lot, count):
    return [
        {
            "sourcelot": lot,
            "order": 9501,
            "order_code": "SYN-ORD-101",
            "amount": 1.0,
            "curamount": 0.5,
            "pndamount": 0.5,
        }
        for _ in range(count)
    ]


def test_lot_cross_report_requires_opt_in_before_any_source_read(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.delenv(cosecha.SQL_EXECUTION_ENV, raising=False)
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    source = CrossSource()

    payload = counting_call(
        source,
        "lot_cross_report",
        {"start": "2026-11-24T01:00", "end": "2026-11-24T02:00", "lot": 5},
    )

    assert payload == {
        "error": "execution_disabled",
        "detail": "Set INNOVA_COSECHA_RUN=1 to enable verified historical Cosecha execution.",
    }
    assert source.form_calls == []
    assert source.execute_calls == []
    assert source.lot_calls == []
    assert source.order_calls == []


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({}, "invalid_filter"),
        ({"start": "2026-11-24T01:00"}, "invalid_filter"),
        (
            {"start": "2026-11-24T01:00", "end": "2026-11-24T01:00"},
            "invalid_filter",
        ),
        ({"lot": 0}, "invalid_filter"),
        ({"lot": True}, "invalid_filter"),
        ({"lot": 1, "max_rows": 0}, "invalid_limit"),
        ({"lot": 1, "max_rows": True}, "invalid_limit"),
    ],
)
def test_lot_cross_report_validates_parameters_before_source_reads(
    monkeypatch, arguments, code
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = CrossSource()

    payload = counting_call(source, "lot_cross_report", arguments)

    assert payload["error"] == code
    assert source.form_calls == []
    assert source.execute_calls == []
    assert source.lot_calls == []
    assert source.order_calls == []


def test_lot_cross_report_rejects_drift_before_execution_or_joins(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    drifted = synthetic_payload(sql=RUN_SQL + " AND 1 = 1")
    source = CrossSource(payload=drifted)

    payload = counting_call(source, "lot_cross_report", {"lot": 5})

    assert payload["error"] == "definition_drift"
    assert source.form_calls == [285]
    assert source.execute_calls == []
    assert source.lot_calls == []
    assert source.order_calls == []
    assert RUN_SQL not in json.dumps(payload)


def test_lot_cross_report_joins_cosecha_lot_master_and_aggregated_orders(
    monkeypatch,
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    monkeypatch.setenv(cosecha.SQL_DISCLOSURE_ENV, "1")
    result = QueryResult(
        columns=("lot", "Fecha", "kg"),
        rows=(
            {"lot": 9701, "Fecha": "2026-11-24T01:30:00", "kg": 10.0},
            {"lot": 8801, "Fecha": "2026-11-24T01:40:00", "kg": 4.0},
        ),
        truncated=False,
    )
    source = CrossSource(
        payload=synthetic_payload(sql=RUN_SQL), result=result
    )

    payload = counting_call(
        source,
        "lot_cross_report",
        {
            "start": "2026-11-24T01:00",
            "end": "2026-11-24T02:00",
            "lot": 77,
            "max_rows": 25,
        },
    )

    assert source.form_calls == [285]
    assert source.lot_calls == [[9701, 8801]]
    assert source.order_calls == [[9701, 8801]]
    assert len(source.execute_calls) == 1
    statement, params, max_rows = source.execute_calls[0]
    assert "AND r.Fecha >= ? AND r.Fecha < ? AND l.lot = ?" in statement
    assert len(params) == 3
    assert max_rows == 25
    assert payload["guiitem"] == 285
    assert payload["sql_sha256"] == RUN_SHA
    assert payload["grain"] == "lot"
    assert payload["row_count"] == 2
    assert payload["max_rows"] == 25
    assert payload["truncated"] is False
    assert payload["filters"]["lot"] == 77
    assert payload["filters"]["timezone"] == "server_local"
    assert payload["summary"] == {"matched_lot_master": 1, "lots_with_orders": 1}
    rows = {row["lot"]: row for row in payload["rows"]}
    assert [row["lot"] for row in payload["rows"]] == [9701, 8801]
    first = rows[9701]
    assert first["has_cosecha"] is True
    assert first["has_lot_master"] is True
    assert first["has_orders"] is False
    assert first["cosecha"] == {
        "lot": 9701,
        "Fecha": "2026-11-24T01:30:00",
        "kg": 10.0,
    }
    assert first["lot_master"]["code"] == "SYN-LOT-001"
    assert first["orders"] is None
    second = rows[8801]
    assert second["has_lot_master"] is False
    assert second["lot_master"] is None
    assert second["has_orders"] is True
    assert second["orders"]["lot"] == 8801
    assert second["orders"]["order_count"] == 2
    assert second["orders"]["line_count"] == 2
    assert second["orders"]["order_codes"] == ["SYN-ORD-101", "SYN-ORD-103"]
    assert second["orders"]["total_amount"] == 240.0
    assert second["orders"]["total_curamount"] == 40.0
    assert second["orders"]["total_pndamount"] == 200.0
    assert "NOLOCK" in payload["warning"]
    assert "UI parity" in payload["warning"]
    assert "verify live Innova" in payload["warning"]
    blob = json.dumps(payload)
    assert RUN_SQL not in blob
    assert "SELECT" not in blob
    assert "sql" not in payload


def test_lot_cross_report_rejects_fanout_when_cosecha_duplicates_lot(
    monkeypatch,
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    result = QueryResult(
        columns=("lot",),
        rows=({"lot": 9701}, {"lot": 9701}),
        truncated=True,
    )
    source = CrossSource(
        payload=synthetic_payload(sql=RUN_SQL), result=result
    )

    payload = counting_call(source, "lot_cross_report", {"lot": 77})

    assert payload["error"] == "grain_fanout_risk"
    assert source.lot_calls == [[9701]]
    assert RUN_SQL not in json.dumps(payload)


def test_lot_cross_report_counts_only_positive_integer_lot_ids_and_propagates_truncation(
    monkeypatch,
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    result = QueryResult(
        columns=("lot",),
        rows=(
            {"lot": 9701},
            {"lot": None},
            {"lot": 0},
            {"lot": "bad"},
        ),
        truncated=True,
    )
    source = CrossSource(
        payload=synthetic_payload(sql=RUN_SQL), result=result
    )

    payload = counting_call(source, "lot_cross_report", {"lot": 77})

    assert source.lot_calls == [[9701]]
    assert source.order_calls == [[9701]]
    assert payload["truncated"] is True
    assert payload["row_count"] == 4


def test_lot_cross_report_surfaces_typed_order_line_limit_error(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = OrderBoundCrossSource(
        payload=synthetic_payload(sql=RUN_SQL),
        result=QueryResult(
            columns=("lot",), rows=({"lot": 9701},), truncated=False
        ),
        order_error=adapter.OrderLineLimitError(),
    )

    payload = counting_call(source, "lot_cross_report", {"lot": 77})

    assert payload["error"] == "order_line_limit"
    assert set(payload) == {"error", "detail"}
    assert "2000" in payload["detail"]
    assert "narrow" in payload["detail"].lower()
    assert "filter" in payload["detail"].lower()
    assert "SELECT" not in payload["detail"]
    assert "innova" not in payload["detail"].lower()
    assert RUN_SQL not in json.dumps(payload)
    assert source.order_calls == [[9701]]


def test_lot_cross_report_refuses_more_than_2000_order_rows_from_source(
    monkeypatch,
):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = OrderBoundCrossSource(
        payload=synthetic_payload(sql=RUN_SQL),
        result=QueryResult(
            columns=("lot",), rows=({"lot": 9701},), truncated=False
        ),
        order_rows=source_order_payload(9701, 2001),
    )

    payload = counting_call(source, "lot_cross_report", {"lot": 77})

    assert payload["error"] == "order_line_limit"
    assert set(payload) == {"error", "detail"}
    assert "rows" not in payload
    assert "summary" not in payload
    assert "2000" in payload["detail"]
    assert "narrow" in payload["detail"].lower()
    assert source.order_calls == [[9701]]


def test_lot_cross_report_accepts_exactly_2000_order_rows(monkeypatch):
    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    source = OrderBoundCrossSource(
        payload=synthetic_payload(sql=RUN_SQL),
        result=QueryResult(
            columns=("lot",), rows=({"lot": 9701},), truncated=False
        ),
        order_rows=source_order_payload(9701, 2000),
    )

    payload = counting_call(source, "lot_cross_report", {"lot": 77})

    assert "error" not in payload
    assert payload["row_count"] == 1
    assert payload["summary"] == {
        "matched_lot_master": 1,
        "lots_with_orders": 1,
    }
    orders = payload["rows"][0]["orders"]
    assert orders["lot"] == 9701
    assert orders["line_count"] == 2000
    assert orders["order_count"] == 1
    assert orders["total_amount"] == 2000.0
    assert orders["total_curamount"] == 1000.0
    assert orders["total_pndamount"] == 1000.0


def test_unconfigured_source_exposes_report_tools_as_catalog_unavailable(
    monkeypatch,
):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    with pytest.raises(CatalogUnavailable):
        source.lots_by_ids([9701])
    with pytest.raises(CatalogUnavailable):
        source.orders_by_source_lots([8801])

    report = counting_call(source, "report_analyze", {"guiitem": 463})
    assert report["error"] == "catalog_unavailable"
    assert "INNOVA_SERVER" in report["detail"]

    approve_run(monkeypatch)
    monkeypatch.setenv(cosecha.SQL_EXECUTION_ENV, "1")
    cross = counting_call(source, "lot_cross_report", {"lot": 77})
    assert cross["error"] == "catalog_unavailable"
    assert "INNOVA_SERVER" in cross["detail"]


SCALE_START = "2026-12-14T12:30:00-03:00"
SCALE_END = "2026-12-14T16:35:00-03:00"


class ScaleEventSource:
    """Source exposing only the optional scale_events seam."""

    def __init__(self, events=None, error=None):
        self.events = [] if events is None else events
        self.error = error
        self.calls = []

    def scale_events(self, start, end, limit):
        self.calls.append((start, end, limit))
        if self.error is not None:
            raise self.error
        return self.events[:limit]


def test_scale_incident_search_tool_returns_deterministic_demo_spanish_error():
    first = call(
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END},
    )
    second = call(
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END},
    )

    assert first == second
    assert first["status"] == "ok"
    assert first["demo"] is True
    assert first["start"] == SCALE_START
    assert first["end"] == SCALE_END
    assert first["max_rows"] == 50
    assert first["half_open"] is True
    assert first["evidence_count"] == 1
    assert first["events"] == [
        {
            "time": "2026-12-14T12:31:00-03:00",
            "event_ref": "demo-scale-001",
            "asset_code": "BAL-DEMO-01",
            "classification": "script_error",
            "evidence_code": None,
            "cause": "unknown",
        }
    ]
    assert first["truncated"] is False
    assert first["multiple_devices"] is False
    assert first["asset_codes"] == ["BAL-DEMO-01"]
    assert first["unknown_asset_events"] == 0
    assert "Error al ejecutar el script" not in json.dumps(first)


def test_scale_incident_search_tool_reports_source_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    for source in (_Unconfigured(), BrokenCatalog()):
        payload = counting_call(
            source,
            "scale_incident_search",
            {"start": SCALE_START, "end": SCALE_END},
        )

        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["events"] == []
        assert payload["evidence_count"] == 0
        assert "demo-scale-001" not in json.dumps(payload)


def test_scale_incident_search_tool_uses_optional_scale_events_source():
    sentinel = "RAW_SECRET_MESSAGE_SENTINEL_9371"
    source = ScaleEventSource(
        events=[
            {
                "time": "2026-12-14T12:31:00-03:00",
                "event_ref": "evt-1",
                "message": f"Error de script: {sentinel}",
                "asset_code": "BAL-09",
            }
        ]
    )

    payload = counting_call(
        source,
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END, "max_rows": 7},
    )

    plant = timezone(timedelta(hours=-3))
    assert source.calls == [
        (
            datetime(2026, 12, 14, 12, 30, tzinfo=plant),
            datetime(2026, 12, 14, 16, 35, tzinfo=plant),
            8,
        )
    ]
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["max_rows"] == 7
    assert payload["events"] == [
        {
            "time": "2026-12-14T12:31:00-03:00",
            "event_ref": "evt-1",
            "asset_code": "BAL-09",
            "classification": "script_error",
            "evidence_code": None,
            "cause": "unknown",
        }
    ]
    assert sentinel not in json.dumps(payload)


def install_fake_scale_pyodbc(monkeypatch, rows):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    executed = []
    fetchmany_limits = []

    class Cursor:
        description = None

        def __init__(self):
            self._one = None

        def execute(self, statement, params=None):
            executed.append((statement, params))
            if "SELECT MIN(id), MAX(id)" in statement:
                self._one = (1, 2000)
            elif "SELECT TOP (1) id, regtime" in statement:
                probe_id = params[0] if params else 1
                self._one = (probe_id, datetime(2026, 12, 14, 12, 31))
            else:
                self._one = None

        def fetchone(self):
            return self._one

        def fetchmany(self, size):
            fetchmany_limits.append(size)
            return rows[:size]

    class Connection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            return Cursor()

    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        return Connection()

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return executed, fetchmany_limits, calls


def test_scale_incident_search_historical_source_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_SCALE_LOGS", raising=False)
    executed, fetchmany_limits, calls = install_fake_scale_pyodbc(
        monkeypatch, rows=[]
    )
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(
        source,
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END},
    )

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["events"] == []
    assert calls == []
    assert executed == []
    assert fetchmany_limits == []


def test_scale_incident_search_historical_adapter_returns_safe_typed_evidence(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    rows = [
        (
            1042,
            datetime(2026, 12, 14, 12, 31),
            "sql_datetime_conversion",
        )
    ]
    executed, fetchmany_limits, _calls = install_fake_scale_pyodbc(
        monkeypatch, rows=rows
    )

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END, "max_rows": 7},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["events"] == [
        {
            "time": "2026-12-14T12:31:00-03:00",
            "event_ref": "1042",
            "asset_code": None,
            "classification": "script_error",
            "evidence_code": "sql_datetime_conversion",
            "cause": "unknown",
        }
    ]
    assert payload["evidence_count"] == 1
    assert payload["unknown_asset_events"] == 1
    assert payload["asset_codes"] == []
    statement, params = executed[-1]
    assert "TOP (?)" in statement
    assert "b.id BETWEEN ? AND ?" in statement
    assert params[0] == 8
    assert params[1] <= params[2]
    assert params[3:] == [
        datetime(2026, 12, 14, 12, 30),
        datetime(2026, 12, 14, 16, 35),
    ]
    assert fetchmany_limits == [8]
    assert "M2200TerminalController" not in json.dumps(payload)


def test_scale_incident_search_tool_maps_source_timeout_without_leaking_detail():
    source = ScaleEventSource(error=TimeoutError("secret host RAW detail"))
    payload = counting_call(
        source,
        "scale_incident_search",
        {"start": SCALE_START, "end": SCALE_END},
    )

    assert payload["status"] == "source_timeout"
    assert payload["demo"] is False
    assert payload["events"] == []
    assert "secret host" not in json.dumps(payload)


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"start": "2026-12-14T12:30:00", "end": SCALE_END}, "invalid_datetime"),
        ({"start": SCALE_START, "end": "2026-12-14T16:35:00Z"}, "invalid_datetime"),
        ({"start": SCALE_END, "end": SCALE_START}, "invalid_range"),
        ({"start": SCALE_START, "end": SCALE_START}, "invalid_range"),
        (
            {
                "start": "2026-12-14T10:00:00-03:00",
                "end": "2026-12-14T16:00:01-03:00",
            },
            "invalid_range",
        ),
        ({"start": SCALE_START, "end": SCALE_END, "max_rows": 0}, "invalid_limit"),
        ({"start": SCALE_START, "end": SCALE_END, "max_rows": 101}, "invalid_limit"),
        ({"start": SCALE_START, "end": SCALE_END, "max_rows": True}, "invalid_limit"),
    ],
)
def test_scale_incident_search_validates_before_reading_source(arguments, code):
    source = ScaleEventSource()

    payload = counting_call(source, "scale_incident_search", arguments)

    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


class DeviceInventorySource:
    """Source exposing only the optional device_inventory seam."""

    def __init__(
        self,
        records=(),
        has_more=False,
        error=None,
        *,
        is_demo=False,
        available=True,
    ):
        self.records = list(records)
        self.has_more = has_more
        self.error = error
        self.calls = []
        self.is_demo = is_demo
        self.available = available

    def device_inventory_available(self):
        return self.available

    def device_inventory(self, request):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return list(self.records), self.has_more


def test_device_inventory_tool_demo_filters_and_never_claims_connectivity(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_DEVICE_ADDRESSES", raising=False)

    payload = call("device_inventory", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert [item["device_id"] for item in payload["items"]] == [101, 102, 104]
    assert all(item["address"] is None for item in payload["items"])
    assert payload["returned"] == 3
    assert payload["max_rows"] == 25
    assert payload["has_more"] is False
    assert payload["next_after_id"] == 104
    assert payload["filters"] == {
        "query": None,
        "device_id": None,
        "include_inactive": False,
        "after_id": 0,
    }
    warning = payload["warning"].lower()
    assert "not connectivity" in warning
    assert "no device was contacted" in warning
    assert "impresora-demo.local" not in json.dumps(payload)

    inactive = call("device_inventory", {"include_inactive": True})
    assert [item["device_id"] for item in inactive["items"]] == [101, 102, 103, 104]
    disabled = [
        item for item in inactive["items"] if item["device_id"] == 103
    ][0]
    assert disabled["active"] is False

    queried = call("device_inventory", {"query": "balanza"})
    assert [item["device_id"] for item in queried["items"]] == [101]

    exact = call("device_inventory", {"device_id": 102})
    assert [item["device_id"] for item in exact["items"]] == [102]

    first_page = call("device_inventory", {"max_rows": 2})
    assert [item["device_id"] for item in first_page["items"]] == [101, 102]
    assert first_page["has_more"] is True
    assert first_page["next_after_id"] == 102

    second_page = call(
        "device_inventory", {"max_rows": 2, "after_id": 102}
    )
    assert [item["device_id"] for item in second_page["items"]] == [104]
    assert second_page["has_more"] is False
    assert second_page["next_after_id"] == 104


def test_device_inventory_tool_exposes_only_validated_ipv4_when_opted_in(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_DEVICE_ADDRESSES", "1")

    payload = call("device_inventory", {})

    by_id = {item["device_id"]: item for item in payload["items"]}
    assert by_id[101]["address"] == "10.20.0.11"
    assert by_id[102]["address"] is None
    assert by_id[104]["address"] == "10.20.0.14"
    assert "impresora-demo.local" not in json.dumps(payload)


def test_device_inventory_tool_reports_source_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    for source in (_Unconfigured(), BrokenCatalog()):
        payload = counting_call(source, "device_inventory", {})

        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["items"] == []
        assert payload["returned"] == 0
        assert payload["has_more"] is False
        assert payload["next_after_id"] is None
        assert "impresora-demo.local" not in json.dumps(payload)


def test_device_inventory_tool_uses_optional_device_inventory_source(monkeypatch):
    monkeypatch.delenv("INNOVA_DEVICE_ADDRESSES", raising=False)
    source = DeviceInventorySource(
        records=[
            {
                "device_id": 501,
                "name": "Synthetic Scale",
                "active": True,
                "devicetype": 1,
                "address": "10.9.8.7",
            }
        ]
    )

    payload = counting_call(
        source,
        "device_inventory",
        {
            "query": "Scale",
            "device_id": 501,
            "include_inactive": False,
            "after_id": 10,
            "max_rows": 7,
        },
    )

    assert len(source.calls) == 1
    request = source.calls[0]
    assert request.query == "Scale"
    assert request.device_id == 501
    assert request.include_inactive is False
    assert request.after_id == 10
    assert request.max_rows == 7
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["items"] == [
        {
            "device_id": 501,
            "name": "Synthetic Scale",
            "active": True,
            "devicetype": 1,
            "address": None,
        }
    ]
    assert "10.9.8.7" not in json.dumps(payload)


def test_device_inventory_tool_never_returns_raw_host_or_invalid_address(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_DEVICE_ADDRESSES", "1")
    sentinel = "RAW_HOST_SENTINEL_8841"
    records = [
        {
            "device_id": 601,
            "name": "Synthetic Host",
            "active": True,
            "devicetype": 1,
            "address": sentinel,
        },
        {
            "device_id": 602,
            "name": "Synthetic Valid",
            "active": True,
            "devicetype": 1,
            "address": "10.0.0.5",
        },
        {
            "device_id": 603,
            "name": "Synthetic Invalid",
            "active": True,
            "devicetype": 1,
            "address": "999.1.1.1",
        },
    ]
    source = DeviceInventorySource(records=records)

    payload = counting_call(source, "device_inventory", {})

    by_id = {item["device_id"]: item for item in payload["items"]}
    assert by_id[601]["address"] is None
    assert by_id[602]["address"] == "10.0.0.5"
    assert by_id[603]["address"] is None
    assert sentinel not in json.dumps(payload)


def test_device_inventory_tool_maps_source_timeout_without_leaking_detail():
    source = DeviceInventorySource(
        error=TimeoutError("secret host RAW detail")
    )
    payload = counting_call(source, "device_inventory", {})

    assert payload["status"] == "source_timeout"
    assert payload["demo"] is False
    assert payload["items"] == []
    assert "secret host" not in json.dumps(payload)


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"query": "bad\x00name"}, "invalid_filter"),
        ({"query": "x" * 129}, "invalid_filter"),
        ({"device_id": 0}, "invalid_filter"),
        ({"device_id": True}, "invalid_filter"),
        ({"after_id": -1}, "invalid_pagination"),
        ({"after_id": True}, "invalid_pagination"),
        ({"max_rows": 0}, "invalid_pagination"),
        ({"max_rows": 101}, "invalid_pagination"),
        ({"max_rows": True}, "invalid_pagination"),
    ],
)
def test_device_inventory_validates_before_reading_source(arguments, code):
    source = DeviceInventorySource(records=[])

    payload = counting_call(source, "device_inventory", arguments)

    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


def test_device_inventory_historical_source_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    executed, fetchmany_limits, calls = install_fake_scale_pyodbc(
        monkeypatch, rows=[]
    )
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(source, "device_inventory", {})

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["items"] == []
    assert calls == []
    assert executed == []
    assert fetchmany_limits == []


def test_device_inventory_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    monkeypatch.delenv("INNOVA_DEVICE_ADDRESSES", raising=False)
    rows = [
        (201, "Synthetic Balanza", True, 4, "10.1.2.3"),
        (202, "Synthetic Host", True, 2, "host.local"),
    ]
    executed, fetchmany_limits, _calls = install_fake_scale_pyodbc(
        monkeypatch, rows=rows
    )

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "device_inventory",
        {"query": "Synthetic", "max_rows": 1},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert [item["device_id"] for item in payload["items"]] == [201]
    assert payload["items"][0]["address"] is None
    assert payload["has_more"] is True
    assert payload["next_after_id"] == 201
    assert "host.local" not in json.dumps(payload)
    statement, params = executed[0]
    assert statement.startswith("SELECT TOP (?) d.device")
    assert "FROM dbo.base_devices AS d" in statement
    assert "d.device > ?" in statement
    assert "d.active = 1" in statement
    assert "CHARINDEX(?, d.name) > 0" in statement
    assert "ORDER BY d.device" in statement
    assert params == [2, 0, "Synthetic"]
    assert fetchmany_limits == [2]


class DeviceStatusSource:
    """Source exposing only the optional device_status seam."""

    def __init__(
        self, payload=None, error=None, *, is_demo=False, available=True
    ):
        self.payload = payload
        self.error = error
        self.calls = []
        self.is_demo = is_demo
        self.available = available

    def device_status_available(self):
        return self.available

    def device_status(self, device_id):
        self.calls.append(device_id)
        if self.error is not None:
            raise self.error
        return self.payload


def synthetic_status_payload(device_id=501):
    return {
        "device": {
            "device": device_id,
            "code": "SYN-DEV-501",
            "name": "Synthetic status device",
            "shname": "Status device",
            "extcode": None,
            "active": True,
        },
        "printer": None,
        "events": [],
    }


def test_device_status_tool_demo_evidence_has_no_live_claims():
    payload = call("device_status", {"device_id": 102})

    assert payload["status"] == "found"
    assert payload["demo"] is True
    assert payload["device"]["device"] == 102
    assert payload["printer"]["category"] == "ok"
    assert payload["printer"]["timestamp_available"] is False
    assert payload["latest_event"]["status_code"] == 3
    assert payload["latest_event"]["status_meaning"] == "unknown"
    assert payload["monitor_linkage"]["available"] is False
    assert payload["error"] is None
    warning = " ".join(payload["warnings"]).lower()
    assert "does not prove live connectivity" in warning
    assert "verify live innova" in warning
    text = json.dumps(payload)
    assert "impresora-demo.local" not in text
    assert "10.20.0.11" not in text

    no_status = call("device_status", {"device_id": 104})
    assert no_status["status"] == "found"
    assert no_status["demo"] is True
    assert no_status["printer"] is None
    assert no_status["events"] == []
    assert no_status["latest_event"] is None

    unknown = call("device_status", {"device_id": 999})
    assert unknown["status"] == "not_found"
    assert unknown["demo"] is True
    assert unknown["device"] is None
    assert unknown["error"] is None


def test_device_status_tool_uses_optional_device_status_source():
    source = DeviceStatusSource(payload=synthetic_status_payload(501))

    payload = counting_call(source, "device_status", {"device_id": 501})

    assert source.calls == [501]
    assert payload["status"] == "found"
    assert payload["demo"] is False
    assert payload["device"]["device"] == 501
    assert payload["latest_event"] is None


@pytest.mark.parametrize(
    "error, code",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_device_status_maps_source_failures_without_leaking_detail(
    error, code
):
    source = DeviceStatusSource(error=error)

    payload = counting_call(source, "device_status", {"device_id": 501})

    assert payload["status"] == "unavailable"
    assert payload["error"]["code"] == code
    assert payload["device"] is None
    assert "secret host" not in json.dumps(payload)


def test_device_status_maps_typed_source_error_without_raw_message():
    from innova_reader.device_status import DeviceStatusError

    source = DeviceStatusSource(
        error=DeviceStatusError("source_unavailable", "raw secret detail")
    )

    payload = counting_call(source, "device_status", {"device_id": 501})

    assert payload["status"] == "unavailable"
    assert payload["error"] == {
        "code": "source_unavailable",
        "message": "Device evidence source is not configured.",
    }
    assert "raw secret detail" not in json.dumps(payload)


def test_device_status_unconfigured_source_is_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    for source in (_Unconfigured(), BrokenCatalog()):
        payload = counting_call(source, "device_status", {"device_id": 101})

        assert payload["status"] == "unavailable"
        assert payload["error"]["code"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["device"] is None
        assert payload["events"] == []


@pytest.mark.parametrize(
    "device_id",
    [0, -1, True, 2147483648],
)
def test_device_status_validates_before_reading_source(device_id):
    source = DeviceStatusSource(payload=synthetic_status_payload(501))

    payload = counting_call(
        source, "device_status", {"device_id": device_id}
    )

    assert payload["error"] == "invalid_device_id"
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


def test_device_status_historical_source_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    executed, fetchmany_limits, calls = install_fake_scale_pyodbc(
        monkeypatch, rows=[]
    )
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(source, "device_status", {"device_id": 101})

    assert payload["status"] == "unavailable"
    assert payload["error"]["code"] == "source_unavailable"
    assert payload["demo"] is False
    assert calls == []
    assert executed == []
    assert fetchmany_limits == []


def test_device_status_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    event_time = datetime(2026, 1, 15, 12, 0)
    rows = [
        (
            201,
            "SYN-DEV-201",
            "Synthetic printer",
            "Printer",
            None,
            True,
            True,
            "OK",
            88,
            event_time,
            3,
        )
    ]
    executed, fetchmany_limits, _calls = install_fake_scale_pyodbc(
        monkeypatch, rows=rows
    )

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "device_status",
        {"device_id": 201},
    )

    assert payload["status"] == "found"
    assert payload["demo"] is False
    assert payload["device"]["device"] == 201
    assert payload["printer"]["category"] == "ok"
    assert payload["latest_event"]["status_code"] == 3
    statement, params = executed[0]
    assert statement.startswith("SELECT TOP (2)")
    assert "FROM dbo.base_devices d" in statement
    assert "WHERE d.device = ?" in statement
    assert params == [201]
    assert fetchmany_limits == [2]


SCALE_CONTEXT_RAW_SENTINEL = "RAW_DEVICE_NAME_SENTINEL_5521"
SCALE_CONTEXT_EVENT_TIME = datetime(
    2026, 12, 14, 12, 31, tzinfo=timezone(timedelta(hours=-3))
)


def scale_context_mapping():
    return {
        "controller_id": 105,
        "event_time": SCALE_CONTEXT_EVENT_TIME,
        "initializations": [
            {
                "controller_id": 105,
                "time": SCALE_CONTEXT_EVENT_TIME - timedelta(minutes=10),
                "station_number": 1,
                "event_ref": 1001,
            }
        ],
        "devices": [
            {
                "device": 42,
                "name": f"M2200 Empaque 1 {SCALE_CONTEXT_RAW_SENTINEL}",
                "active": True,
                "devicetype": 177,
            }
        ],
        "truncated": False,
    }


def synthetic_correlation():
    return {
        "status": "indirect",
        "reason": "matched_indirectly",
        "controller_id": 105,
        "candidate_scale_ids": [42],
        "candidate_printer_ids": [],
        "box": "unknown",
        "print": "unknown",
        "root_cause": "unknown",
        "warnings": ["Indirect historical only."],
    }


class ScaleContextSource:
    """Source exposing only the optional scale_context seam and gates."""

    def __init__(
        self,
        mapping=None,
        error=None,
        *,
        is_demo=False,
        scale_available=True,
        device_available=True,
        include_scale_gate=True,
        include_device_gate=True,
    ):
        self.mapping = mapping
        self.error = error
        self.is_demo = is_demo
        self.calls = []
        if include_scale_gate:
            self.scale_events_available = lambda: scale_available
        if include_device_gate:
            self.device_status_available = lambda: device_available

    def scale_context(self, event_ref, lookback_hours):
        self.calls.append((event_ref, lookback_hours))
        if self.error is not None:
            raise self.error
        return self.mapping


def install_correlation_stub(monkeypatch, result=None, error=None):
    calls = []

    def fake_correlate(**kwargs):
        calls.append(kwargs)
        if error is not None:
            raise error
        return synthetic_correlation() if result is None else result

    monkeypatch.setattr(scale_correlation, "correlate_scale", fake_correlate)
    return calls


def test_scale_incident_context_returns_correlation_under_separate_key(monkeypatch):
    mapping = scale_context_mapping()
    source = ScaleContextSource(mapping=mapping)
    result = synthetic_correlation()
    calls = install_correlation_stub(monkeypatch, result=result)

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 6},
    )

    assert source.calls == [(1042, 6)]
    assert calls == [mapping]
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["event_ref"] == "1042"
    assert payload["lookback_hours"] == 6
    assert payload["correlation"] == result
    assert set(payload) == {
        "status",
        "demo",
        "event_ref",
        "lookback_hours",
        "correlation",
        "warning",
    }
    warning = payload["warning"].lower()
    assert "indirect" in warning
    assert "historical" in warning
    assert "only" in warning
    assert "mapping" not in payload
    assert SCALE_CONTEXT_RAW_SENTINEL not in json.dumps(payload)


def test_scale_incident_context_demo_links_synthetic_numeric_event(monkeypatch):
    calls = install_correlation_stub(monkeypatch)

    payload = call(
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 24},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["event_ref"] == "1042"
    assert payload["lookback_hours"] == 24
    assert "indirect" in payload["warning"].lower()
    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["controller_id"] == 105
    assert kwargs["event_time"] == SCALE_CONTEXT_EVENT_TIME
    assert kwargs["event_time"].tzinfo is not None
    assert kwargs["truncated"] is False
    assert kwargs["initializations"] == [
        {
            "controller_id": 105,
            "time": SCALE_CONTEXT_EVENT_TIME - timedelta(minutes=30),
            "station_number": 1,
            "event_ref": 1001,
        }
    ]
    devices = {item["device"]: item for item in kwargs["devices"]}
    assert devices[101] == {
        "device": 101,
        "name": "M2200 Empaque 1",
        "active": True,
        "devicetype": 177,
    }
    assert devices[102] == {
        "device": 102,
        "name": "Impresora Empaque 1",
        "active": True,
        "devicetype": 156,
    }

    unknown = call(
        "scale_incident_context",
        {"event_ref": "999999", "lookback_hours": 1},
    )
    assert unknown["status"] == "not_found"
    assert unknown["demo"] is True
    assert unknown["correlation"] is None
    assert len(calls) == 1

    invalid_demo = call(
        "scale_incident_context",
        {"event_ref": "demo-scale-001", "lookback_hours": 24},
    )
    assert invalid_demo["error"] == "invalid_event_ref"
    assert set(invalid_demo) == {"error", "detail"}


def test_scale_incident_context_demo_correlates_through_real_domain():
    payload = call(
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 24},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert "mapping" not in payload
    correlation = payload["correlation"]
    assert correlation["status"] == "indirect"
    assert correlation["reason"] == "matched_indirectly"
    assert correlation["controller_id"] == 105
    assert correlation["event_time"] == "2026-12-14T12:31:00-03:00"
    assert correlation["station_number"] == 1
    assert correlation["evidence_event_refs"] == [1001]
    assert correlation["candidate_scale_ids"] == [101]
    assert correlation["candidate_printer_ids"] == [102]
    assert correlation["box"] == "unknown"
    assert correlation["print"] == "unknown"
    assert correlation["root_cause"] == "unknown"
    assert "Empaque" not in json.dumps(payload)


@pytest.mark.parametrize(
    "event_ref",
    [
        "",
        "0",
        "01",
        "+1",
        "-1",
        " 1",
        "1 ",
        "1042\n",
        "demo-scale-001",
        "2147483648",
        "abc",
        "1.0",
        "\u0661\u0662\u0663",
    ],
)
def test_scale_incident_context_validates_event_ref_before_source(
    monkeypatch, event_ref
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(mapping=scale_context_mapping())

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": event_ref, "lookback_hours": 4},
    )

    assert payload["error"] == "invalid_event_ref"
    assert set(payload) == {"error", "detail"}
    assert source.calls == []
    assert calls == []


@pytest.mark.parametrize("lookback_hours", [0, 25, -1, 100, True])
def test_scale_incident_context_validates_lookback_hours_before_source(
    monkeypatch, lookback_hours
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(mapping=scale_context_mapping())

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": lookback_hours},
    )

    assert payload["error"] == "invalid_lookback_hours"
    assert set(payload) == {"error", "detail"}
    assert source.calls == []
    assert calls == []


@pytest.mark.parametrize(
    "options",
    [
        {"scale_available": False},
        {"device_available": False},
        {"include_scale_gate": False},
        {"include_device_gate": False},
    ],
)
def test_scale_incident_context_requires_both_gates_for_non_demo(
    monkeypatch, options
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(
        mapping=scale_context_mapping(), **options
    )

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 4},
    )

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["correlation"] is None
    assert "indirect" in payload["warning"].lower()
    assert source.calls == []
    assert calls == []


def test_scale_incident_context_unconfigured_source_is_unavailable(
    monkeypatch,
):
    from innova_reader.server import _Unconfigured

    calls = install_correlation_stub(monkeypatch)
    for source in (_Unconfigured(), BrokenCatalog(), object()):
        payload = counting_call(
            source,
            "scale_incident_context",
            {"event_ref": "1042", "lookback_hours": 4},
        )

        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["correlation"] is None
        assert "indirect" in payload["warning"].lower()
    assert calls == []


def test_scale_incident_context_reports_not_found_without_domain_call(
    monkeypatch,
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(mapping=None)

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 5},
    )

    assert source.calls == [(1042, 5)]
    assert payload["status"] == "not_found"
    assert payload["demo"] is False
    assert payload["event_ref"] == "1042"
    assert payload["lookback_hours"] == 5
    assert payload["correlation"] is None
    assert "indirect" in payload["warning"].lower()
    assert calls == []


@pytest.mark.parametrize(
    "error, status",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_scale_incident_context_redacts_source_failures(
    monkeypatch, error, status
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(error=error)

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 4},
    )

    assert payload["status"] == status
    assert payload["correlation"] is None
    assert "secret host" not in json.dumps(payload)
    assert calls == []


@pytest.mark.parametrize(
    "error",
    [
        scale_correlation.ScaleCorrelationError(
            "invalid_initialization", "secret domain detail"
        ),
        RuntimeError("secret domain detail"),
    ],
)
def test_scale_incident_context_redacts_domain_failures(monkeypatch, error):
    calls = install_correlation_stub(monkeypatch, error=error)
    source = ScaleContextSource(mapping=scale_context_mapping())

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 4},
    )

    assert payload["status"] == "source_error"
    assert payload["correlation"] is None
    assert len(calls) == 1
    assert "secret domain" not in json.dumps(payload)


def test_scale_incident_context_rejects_non_mapping_source_payload(
    monkeypatch,
):
    calls = install_correlation_stub(monkeypatch)
    source = ScaleContextSource(mapping="RAW_MAPPING_SENTINEL_7319")

    payload = counting_call(
        source,
        "scale_incident_context",
        {"event_ref": "1042", "lookback_hours": 4},
    )

    assert payload["status"] == "source_error"
    assert payload["correlation"] is None
    assert calls == []
    assert "RAW_MAPPING_SENTINEL_7319" not in json.dumps(payload)


SAP_PACKING_START = "2026-12-15T10:30:00-03:00"
SAP_PACKING_END = "2026-12-15T10:50:00-03:00"


class SapPackingSource:
    """Source exposing only the optional sap_packing seam."""

    def __init__(
        self,
        records=(),
        truncated=False,
        error=None,
        *,
        is_demo=False,
        available=True,
    ):
        self.records = tuple(records)
        self.truncated = truncated
        self.error = error
        self.calls = []
        self.is_demo = is_demo
        self.available = available

    def sap_packing_available(self):
        return self.available

    def sap_packing_records(self, start, end, max_rows):
        self.calls.append((start, end, max_rows))
        if self.error is not None:
            raise self.error
        return self.records, self.truncated


class SapPackingNoGateSource:
    """Demo-like source exposing only sap_packing_records."""

    def __init__(self, records=(), *, is_demo=False):
        self.records = tuple(records)
        self.calls = []
        self.is_demo = is_demo

    def sap_packing_records(self, start, end, max_rows):
        self.calls.append((start, end, max_rows))
        return self.records, False


def _sap_record(
    pack_id,
    minute,
    *,
    station_id=201,
    station_name="Empaque Demo 1",
    lot_id=9901,
    lot_code="SYN-LOT-901",
    material_id=9901,
    material_code="SYN-MAT-A",
    rtype=1,
    itgr_status=2,
    reason_code="ok",
):
    plant = timezone(timedelta(hours=-3))
    return sap_packing.PackingIntegrationRecord(
        pack_id=pack_id,
        regtime=datetime(2026, 12, 15, 10, minute, tzinfo=plant),
        station_id=station_id,
        station_name=station_name,
        lot_id=lot_id,
        lot_code=lot_code,
        material_id=material_id,
        material_code=material_code,
        rtype=rtype,
        itgr_status=itgr_status,
        reason_code=reason_code,
    )


def test_sap_packing_incidents_tool_returns_deterministic_demo_degradation():
    payload = call(
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["classification"] == "sap_service_degradation"
    assert payload["start"] == SAP_PACKING_START
    assert payload["end"] == SAP_PACKING_END
    assert payload["half_open"] is True
    assert payload["max_rows"] == 500
    assert payload["truncated"] is False
    assert payload["total_packs"] > 0
    assert payload["ok_count"] > 0
    assert payload["rejected_count"] > 0
    assert payload["by_reason"]["sap_program_or_inconsistency"] == payload[
        "rejected_count"
    ]
    assert payload["affected_lots"] == ["SYN-LOT-901"]
    assert payload["warning"] == sap_packing.SAP_PACKING_WARNING
    stations = payload["by_station"]
    assert [station["station_name"] for station in stations] == [
        "Empaque Demo 1",
        "Empaque Demo 2",
    ]
    assert all(station["rejected_count"] > 0 for station in stations)
    assert payload["by_minute"]
    assert "Error de programa o inconsistencia" not in json.dumps(payload)


def test_sap_packing_incidents_tool_reports_source_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    for source in (
        _Unconfigured(),
        BrokenCatalog(),
        SapPackingSource(available=False),
        SapPackingNoGateSource(records=(_sap_record(1, 35),)),
    ):
        payload = counting_call(
            source,
            "sap_packing_incidents",
            {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
        )

        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["classification"] == "unavailable"
        assert payload["total_packs"] == 0
        assert payload["warning"] == sap_packing.SAP_PACKING_WARNING
        assert set(payload) == {
            "status",
            "demo",
            "classification",
            "total_packs",
            "warning",
        }
        assert "SYN-LOT-901" not in json.dumps(payload)
    disabled_source = SapPackingSource(available=False)
    counting_call(
        disabled_source,
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )
    assert disabled_source.calls == []


def test_sap_packing_incidents_tool_uses_optional_source_and_gate():
    plant = timezone(timedelta(hours=-3))
    source = SapPackingSource(
        records=(
            _sap_record(1, 35),
            _sap_record(
                2,
                36,
                rtype=3,
                itgr_status=5,
                reason_code="sap_program_or_inconsistency",
            ),
            _sap_record(
                3,
                37,
                station_id=202,
                station_name="Empaque Demo 2",
                lot_id=9902,
                lot_code="SYN-LOT-902",
                material_id=9902,
                material_code="SYN-MAT-B",
                rtype=3,
                itgr_status=5,
                reason_code="sap_program_or_inconsistency",
            ),
        ),
        truncated=True,
    )

    payload = counting_call(
        source,
        "sap_packing_incidents",
        {
            "start": SAP_PACKING_START,
            "end": SAP_PACKING_END,
            "max_rows": 7,
        },
    )

    assert source.calls == [
        (
            datetime(2026, 12, 15, 10, 30, tzinfo=plant),
            datetime(2026, 12, 15, 10, 50, tzinfo=plant),
            7,
        )
    ]
    assert payload["status"] == "truncated"
    assert payload["demo"] is False
    assert payload["truncated"] is True
    assert payload["max_rows"] == 7
    assert payload["classification"] == "sap_service_degradation"
    assert payload["total_packs"] == 3
    assert payload["ok_count"] == 1
    assert payload["rejected_count"] == 2


def test_sap_packing_incidents_tool_bypasses_gate_only_for_demo_sources():
    source = SapPackingNoGateSource(
        records=(_sap_record(1, 35),), is_demo=True
    )
    payload = counting_call(
        source,
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["classification"] == "healthy"
    assert len(source.calls) == 1


@pytest.mark.parametrize(
    "arguments, code",
    [
        (
            {"start": "2026-12-15T10:30:00", "end": SAP_PACKING_END},
            "invalid_window",
        ),
        (
            {"start": SAP_PACKING_START, "end": "2026-12-15T10:50:00Z"},
            "invalid_window",
        ),
        (
            {"start": "2026-12-15T10:30:00+00:00", "end": SAP_PACKING_END},
            "invalid_window",
        ),
        (
            {"start": SAP_PACKING_END, "end": SAP_PACKING_START},
            "invalid_window",
        ),
        (
            {"start": SAP_PACKING_START, "end": SAP_PACKING_START},
            "invalid_window",
        ),
        (
            {
                "start": "2026-12-15T10:00:00-03:00",
                "end": "2026-12-15T16:00:01-03:00",
            },
            "invalid_window",
        ),
        (
            {"start": SAP_PACKING_START, "end": SAP_PACKING_END, "max_rows": 0},
            "invalid_limit",
        ),
        (
            {
                "start": SAP_PACKING_START,
                "end": SAP_PACKING_END,
                "max_rows": 2001,
            },
            "invalid_limit",
        ),
        (
            {
                "start": SAP_PACKING_START,
                "end": SAP_PACKING_END,
                "max_rows": True,
            },
            "invalid_limit",
        ),
    ],
)
def test_sap_packing_incidents_validates_before_reading_source(arguments, code):
    source = SapPackingSource(records=(_sap_record(1, 35),))

    payload = counting_call(source, "sap_packing_incidents", arguments)

    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


@pytest.mark.parametrize(
    "error, status",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_sap_packing_incidents_maps_source_failures_without_leaking_detail(
    error, status
):
    source = SapPackingSource(error=error)

    payload = counting_call(
        source,
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )

    assert payload["status"] == status
    assert payload["demo"] is False
    assert payload["classification"] == "unavailable"
    assert payload["total_packs"] == 0
    assert payload["warning"] == sap_packing.SAP_PACKING_WARNING
    assert "secret host" not in json.dumps(payload)


def test_sap_packing_incidents_historical_source_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_SAP_PACKING", raising=False)
    executed, fetchmany_limits, calls = install_fake_scale_pyodbc(
        monkeypatch, rows=[]
    )
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(
        source,
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["classification"] == "unavailable"
    assert payload["total_packs"] == 0
    assert calls == []
    assert executed == []
    assert fetchmany_limits == []


def test_sap_packing_incidents_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SAP_PACKING", "1")
    sentinel = "RAW_SOAP_SENTINEL_4821"
    rows = [
        (
            1,
            datetime(2026, 12, 15, 10, 35),
            201,
            "Empaque Demo 1",
            9901,
            "SYN-LOT-901",
            9901,
            "SYN-MAT-A",
            1,
            2,
            "ok",
        ),
        (
            2,
            datetime(2026, 12, 15, 10, 36),
            201,
            "Empaque Demo 1",
            9901,
            "SYN-LOT-901",
            9901,
            "SYN-MAT-A",
            3,
            5,
            "sap_program_or_inconsistency",
        ),
        (
            3,
            datetime(2026, 12, 15, 10, 37),
            202,
            "Empaque Demo 2",
            9902,
            "SYN-LOT-902",
            9902,
            "SYN-MAT-B",
            3,
            5,
            sentinel,
        ),
    ]
    executed, fetchmany_limits, _calls = install_fake_scale_pyodbc(
        monkeypatch, rows=rows
    )

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "sap_packing_incidents",
        {"start": SAP_PACKING_START, "end": SAP_PACKING_END},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["classification"] == "sap_service_degradation"
    assert payload["total_packs"] == 3
    assert payload["ok_count"] == 1
    assert payload["rejected_count"] == 2
    assert payload["by_reason"] == {
        "sap_program_or_inconsistency": 1,
        "other_sap_rejection": 1,
    }
    assert payload["affected_lots"] == ["SYN-LOT-901", "SYN-LOT-902"]
    assert sentinel not in json.dumps(payload)
    statement, params = executed[0]
    assert statement.startswith("SELECT TOP (?)")
    assert "FROM dbo.proc_packs AS p" in statement
    assert params == [
        501,
        datetime(2026, 12, 15, 10, 30),
        datetime(2026, 12, 15, 10, 50),
    ]
    assert fetchmany_limits == [501]
    assert "itgr_wsstaging" not in statement.lower()
    assert "proc_unitoplog" not in statement.lower()
    assert "cus_sapbarcode" not in statement.lower()


INCIDENT_RECORD_BASE = {
    "case_id": "case_001",
    "component": "scale_terminal",
    "operation": "record_unit",
    "error_code": "sql_datetime_conversion",
    "evidence_ref": "ev_001",
}


def test_incident_memory_search_demo_returns_synthetic_confirmed_precedent():
    payload = call("incident_memory_search", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["truncated"] is False
    assert payload["history"] == []
    assert payload["warning"] == incident_memory.INCIDENT_MEMORY_WARNING
    first = next(
        item for item in payload["items"] if item["case_id"] == "demo-case-001"
    )
    assert first["status"] == "confirmed"
    assert first["component"] == "scale_terminal"
    assert first["operation"] == "record_unit"
    assert first["error_code"] == "sql_datetime_conversion"
    assert first["evidence_ref"] == "demo-ev-1042"
    assert first["cause_code"] == "date_format_mismatch"
    assert first["resolution_code"] == "fix_date_script"
    assert first["decided_by"] == "human"


def test_incident_memory_search_demo_filters_and_history():
    filtered = call("incident_memory_search", {"component": "sap_packing"})

    assert [item["case_id"] for item in filtered["items"]] == ["demo-case-002"]
    assert filtered["items"][0]["error_code"] == "sap_program_or_inconsistency"

    missing = call("incident_memory_search", {"component": "printer"})
    assert missing["status"] == "no_matching_evidence"
    assert missing["items"] == []
    assert missing["demo"] is True

    history = call(
        "incident_memory_search",
        {"case_id": "demo-case-001", "include_history": True},
    )
    assert [item["case_id"] for item in history["items"]] == ["demo-case-001"]
    assert [item["case_id"] for item in history["history"]] == ["demo-case-001"]


def test_incident_memory_record_demo_refuses_without_touching_disk(
    tmp_path, monkeypatch
):
    database = tmp_path / "demo.db"
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_WRITE", "1")

    payload = call("incident_memory_record", INCIDENT_RECORD_BASE)

    assert payload == {
        "status": "source_unavailable",
        "demo": True,
        "revision": None,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert not database.exists()

    search = call("incident_memory_search", {})
    assert search["demo"] is True
    assert not database.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        {"max_rows": True},
        {"max_rows": 0},
        {"max_rows": incident_memory.MAX_SEARCH_LIMIT + 1},
        {"include_history": True},
        {"include_history": "yes"},
        {"component": "free text component"},
        {"case_id": "case 001"},
    ],
)
def test_incident_memory_search_validates_before_touching_disk(
    tmp_path, monkeypatch, arguments
):
    database = tmp_path / "incidents.db"
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))

    payload = call("incident_memory_search", arguments)

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}
    assert not database.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "unknown"},
        {"status": "pending", "cause_code": "date_format_mismatch"},
        {"status": "confirmed"},
        {
            "status": "confirmed",
            "decided_by": "agent",
            "cause_code": "date_format_mismatch",
            "resolution_code": "fix_date_script",
        },
        {
            "status": "confirmed",
            "decided_by": "human",
            "cause_code": "free text cause",
            "resolution_code": "fix_date_script",
        },
        {"evidence_ref": "raw log line\nline2"},
        {"case_id": "case 001"},
    ],
)
def test_incident_memory_record_validates_before_touching_disk(
    tmp_path, monkeypatch, overrides
):
    database = tmp_path / "incidents.db"
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_WRITE", "1")

    payload = call("incident_memory_record", {**INCIDENT_RECORD_BASE, **overrides})

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}
    assert not database.exists()


def test_incident_memory_tools_report_source_unavailable_on_unconfigured_live_source(
    monkeypatch,
):
    from innova_reader.server import _Unconfigured

    monkeypatch.delenv("INNOVA_INCIDENT_MEMORY_DB", raising=False)
    monkeypatch.delenv("INNOVA_INCIDENT_MEMORY_WRITE", raising=False)
    source = _Unconfigured()

    search = counting_call(source, "incident_memory_search", {})
    assert search == {
        "status": "source_unavailable",
        "demo": False,
        "items": [],
        "history": [],
        "truncated": False,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }

    record = counting_call(source, "incident_memory_record", INCIDENT_RECORD_BASE)
    assert record == {
        "status": "source_unavailable",
        "demo": False,
        "revision": None,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }


def test_incident_memory_search_reads_only_configured_db_and_never_creates_it(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "incidents.db"
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.delenv("INNOVA_INCIDENT_MEMORY_WRITE", raising=False)
    source = _Unconfigured()

    search = counting_call(source, "incident_memory_search", {})
    assert search == {
        "status": "no_matching_evidence",
        "demo": False,
        "items": [],
        "history": [],
        "truncated": False,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert not database.exists()

    record = counting_call(source, "incident_memory_record", INCIDENT_RECORD_BASE)
    assert record == {
        "status": "source_unavailable",
        "demo": False,
        "revision": None,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert not database.exists()


def test_incident_memory_record_requires_write_opt_in(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "incidents.db"
    with incident_memory.IncidentMemory(database) as memory:
        memory.record_pending(
            "existing",
            incident_memory.SymptomSignature("scale", "weigh", "script_error"),
            "ev_000",
        )
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.delenv("INNOVA_INCIDENT_MEMORY_WRITE", raising=False)

    payload = counting_call(
        _Unconfigured(), "incident_memory_record", INCIDENT_RECORD_BASE
    )

    assert payload == {
        "status": "source_unavailable",
        "demo": False,
        "revision": None,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    with incident_memory.IncidentMemory(database) as memory:
        assert len(memory.get_history("existing")) == 1
        assert memory.get_history("case_001") == ()


def test_incident_memory_tools_reject_invalid_db_env_without_disk_access(
    monkeypatch,
):
    from innova_reader.server import _Unconfigured

    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", ":memory:")
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_WRITE", "1")
    source = _Unconfigured()

    search = counting_call(source, "incident_memory_search", {})
    assert search["status"] == "source_unavailable"
    assert search["demo"] is False
    assert search["items"] == []

    record = counting_call(source, "incident_memory_record", INCIDENT_RECORD_BASE)
    assert record["status"] == "source_unavailable"
    assert record["demo"] is False
    assert record["revision"] is None


def test_incident_memory_record_and_search_roundtrip(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "incidents.db"
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_WRITE", "1")
    source = _Unconfigured()

    pending = counting_call(source, "incident_memory_record", INCIDENT_RECORD_BASE)
    assert pending["status"] == "ok"
    assert pending["demo"] is False
    assert pending["warning"] == incident_memory.INCIDENT_MEMORY_WARNING
    assert pending["revision"]["revision"] == 1
    assert pending["revision"]["status"] == "pending"
    assert database.exists()

    confirmed = counting_call(
        source,
        "incident_memory_record",
        {
            **INCIDENT_RECORD_BASE,
            "evidence_ref": "ev_002",
            "status": "confirmed",
            "cause_code": "date_format_mismatch",
            "resolution_code": "fix_date_script",
            "decided_by": "human",
        },
    )
    assert confirmed["status"] == "ok"
    assert confirmed["revision"]["revision"] == 2
    assert confirmed["revision"]["status"] == "confirmed"
    assert confirmed["revision"]["cause_code"] == "date_format_mismatch"

    found = counting_call(
        source,
        "incident_memory_search",
        {
            "component": " Scale-Terminal ",
            "error_code": "sql_datetime_conversion",
        },
    )
    assert found["status"] == "ok"
    assert found["demo"] is False
    assert found["truncated"] is False
    assert found["history"] == []
    assert [item["case_id"] for item in found["items"]] == ["case_001"]
    assert found["items"][0]["revision"] == 2
    assert found["items"][0]["resolution_code"] == "fix_date_script"
    assert found["warning"] == incident_memory.INCIDENT_MEMORY_WARNING

    rejected = counting_call(
        source,
        "incident_memory_record",
        {
            **INCIDENT_RECORD_BASE,
            "evidence_ref": "ev_003",
            "status": "rejected",
            "cause_code": "wrong_case",
            "resolution_code": "close_duplicate",
            "decided_by": "human",
        },
    )
    assert rejected["status"] == "ok"
    assert rejected["revision"]["revision"] == 3
    assert rejected["revision"]["status"] == "rejected"

    hidden = counting_call(source, "incident_memory_search", {})
    assert hidden["status"] == "no_matching_evidence"
    assert hidden["items"] == []

    history = counting_call(
        source,
        "incident_memory_search",
        {"case_id": "case_001", "include_history": True},
    )
    assert history["status"] == "ok"
    assert history["items"] == []
    assert [item["revision"] for item in history["history"]] == [1, 2, 3]
    assert [item["status"] for item in history["history"]] == [
        "pending",
        "confirmed",
        "rejected",
    ]


def test_incident_memory_tools_redact_corrupted_database_errors(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "corrupted.db"
    database.write_bytes(b"not a sqlite database secret detail")
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(database))
    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_WRITE", "1")
    source = _Unconfigured()

    search = counting_call(source, "incident_memory_search", {})
    assert search == {
        "status": "source_error",
        "demo": False,
        "items": [],
        "history": [],
        "truncated": False,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert str(tmp_path) not in json.dumps(search)
    assert "not a sqlite database" not in json.dumps(search)

    record = counting_call(source, "incident_memory_record", INCIDENT_RECORD_BASE)
    assert record == {
        "status": "source_error",
        "demo": False,
        "revision": None,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert str(tmp_path) not in json.dumps(record)


def test_incident_memory_search_returns_redacted_source_error_on_directory_path(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    monkeypatch.setenv("INNOVA_INCIDENT_MEMORY_DB", str(tmp_path))
    source = _Unconfigured()

    search = counting_call(source, "incident_memory_search", {})
    assert search == {
        "status": "source_error",
        "demo": False,
        "items": [],
        "history": [],
        "truncated": False,
        "warning": incident_memory.INCIDENT_MEMORY_WARNING,
    }
    assert str(tmp_path) not in json.dumps(search)


def _server_graph():
    nodes = (
        kg_model.GraphNode(
            "form:285",
            "form",
            "cosecha",
            "Guías de Despacho",
            "dbo.base_guiitems",
            attributes={
                "incident_hints": {
                    "component": "scale_terminal",
                    "operation": "record_unit",
                    "error_code": "sql_datetime_conversion",
                }
            },
        ),
        kg_model.GraphNode(
            "table:dbo.proc_packs",
            "table",
            "sap_packing",
            "dbo.proc_packs",
            "sys.tables",
        ),
        kg_model.GraphNode(
            "script:21",
            "script",
            "cosecha",
            "Script 21",
            "dbo.base_guiitems",
            attributes={"script_kind": "ironpython_unitop"},
        ),
        kg_model.GraphNode(
            "layout:412",
            "layout",
            "cosecha",
            "Diseño 412",
            "dbo.base_guiitems",
            tier="layout",
        ),
    )
    edges = (
        kg_model.GraphEdge(
            "form:285",
            "table:dbo.proc_packs",
            "reads",
            "config_join",
            "reference",
            "demo_form_packs",
        ),
        kg_model.GraphEdge(
            "form:285",
            "layout:412",
            "uses_layout",
            "explicit_fk",
            "membership",
            "demo_form_layout",
            impact_reverse=True,
        ),
        kg_model.GraphEdge(
            "script:21",
            "form:285",
            "analyzes",
            "static_parse",
            "dependency",
            "demo_script_form",
            impact_forward=True,
            path_allowed=False,
        ),
    )
    source_hash = kg_model.compute_source_hash(
        {
            "pillars": ["cosecha"],
            "nodes": [node.node_id for node in nodes],
            "edges": [edge.evidence_ref for edge in edges],
        }
    )
    snapshot = kg_model.build_snapshot_metadata(
        nodes,
        edges,
        built_at="2026-12-15T12:00:00+00:00",
        source_hash=source_hash,
        pillars=("cosecha",),
        demo=False,
    )
    return snapshot, nodes, edges


def test_innova_graph_status_demo_is_deterministic_and_ignores_env(
    tmp_path, monkeypatch
):
    from innova_reader.demo import demo_graph_data

    snapshot, _, _ = demo_graph_data()
    missing = tmp_path / "missing.sqlite"
    for env_value in (str(missing), ":memory:"):
        monkeypatch.setenv("INNOVA_GRAPH_DB", env_value)
        first = call("innova_graph_status", {})
        second = call("innova_graph_status", {})
        assert first == second
        assert first["status"] == "ok"
        assert first["demo"] is True
        assert first["snapshot_id"] == 1
        assert first["schema_version"] == kg_model.REPORT_FIELDS_SCHEMA_VERSION
        assert first["report_field_count"] == snapshot.report_field_count
        assert first["report_field_count"] > 0
        assert first["node_count"] == snapshot.node_count
        assert first["edge_count"] == snapshot.edge_count
        assert first["counts_by_kind"] == snapshot.counts_by_kind
        assert first["counts_by_subsystem"] == snapshot.counts_by_subsystem
        assert first["pillars"] == list(snapshot.pillars)
        assert first["warning"] == kg_model.GRAPH_WARNING
        assert first["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert isinstance(first["fts5_available"], bool)
        assert list(tmp_path.iterdir()) == []


def test_innova_graph_status_live_unavailable_paths(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    expected = {
        "status": "source_unavailable",
        "demo": False,
        "warning": kg_model.GRAPH_WARNING,
    }
    monkeypatch.delenv("INNOVA_GRAPH_DB", raising=False)
    assert counting_call(source, "innova_graph_status", {}) == expected
    for invalid in (
        "",
        "   ",
        ":memory:",
        "file:graph.sqlite",
        "relative/graph.sqlite",
        "\\\\server\\share\\graph.sqlite",
        "//server/share/graph.sqlite",
    ):
        monkeypatch.setenv("INNOVA_GRAPH_DB", invalid)
        assert counting_call(source, "innova_graph_status", {}) == expected

    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(missing))
    assert counting_call(source, "innova_graph_status", {}) == expected
    assert not missing.exists()
    assert list(tmp_path.iterdir()) == []


def test_innova_graph_status_live_source_errors_are_redacted(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    expected = {
        "status": "source_error",
        "demo": False,
        "warning": kg_model.GRAPH_WARNING,
    }

    directory = tmp_path / "directory"
    directory.mkdir()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(directory))
    payload = counting_call(source, "innova_graph_status", {})
    assert payload == expected
    assert str(directory) not in json.dumps(payload)

    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database secret detail")
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(corrupt))
    payload = counting_call(source, "innova_graph_status", {})
    assert payload == expected
    assert str(corrupt) not in json.dumps(payload)
    assert "not a sqlite database" not in json.dumps(payload)

    malformed = tmp_path / "current.json"
    malformed.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(malformed))
    payload = counting_call(source, "innova_graph_status", {})
    assert payload == expected
    assert str(malformed) not in json.dumps(payload)


def test_innova_graph_status_reports_schema_incompatible(tmp_path, monkeypatch):
    import sqlite3

    from innova_reader.server import _Unconfigured

    snapshot, nodes, edges = _server_graph()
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
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(target))
    payload = counting_call(_Unconfigured(), "innova_graph_status", {})
    assert payload == {
        "status": "schema_incompatible",
        "demo": False,
        "warning": kg_model.GRAPH_WARNING,
    }
    assert str(target) not in json.dumps(payload)


def test_innova_graph_status_reads_direct_sqlite_and_manifest(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    snapshot, nodes, edges = _server_graph()
    source = _Unconfigured()
    expected_common = {
        "status": "ok",
        "demo": False,
        "snapshot_id": 1,
        "schema_version": snapshot.schema_version,
        "builder_version": snapshot.builder_version,
        "built_at": snapshot.built_at,
        "source_hash": snapshot.source_hash,
        "node_count": 4,
        "edge_count": 3,
        "report_field_count": 0,
        "counts_by_kind": snapshot.counts_by_kind,
        "counts_by_subsystem": snapshot.counts_by_subsystem,
        "pillars": ["cosecha"],
        "fts5_available": kg_sqlite.fts5_supported(),
        "stale_warning": kg_model.GRAPH_STALE_WARNING,
        "warning": kg_model.GRAPH_WARNING,
    }

    direct = tmp_path / "direct.sqlite"
    kg_sqlite.write_snapshot(direct, snapshot, nodes, edges)
    before = direct.read_bytes()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(direct))
    direct_payload = counting_call(source, "innova_graph_status", {})
    assert direct_payload == expected_common
    assert str(direct) not in json.dumps(direct_payload)
    assert direct.read_bytes() == before

    directory = tmp_path / "graph dir #1"
    directory.mkdir()
    generation, pointer = kg_sqlite.publish_generation(
        directory, snapshot, nodes, edges
    )
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(pointer))
    manifest_payload = counting_call(source, "innova_graph_status", {})
    assert manifest_payload == expected_common
    assert str(directory) not in json.dumps(manifest_payload)
    assert generation.name not in json.dumps(manifest_payload)


def test_innova_graph_search_validates_before_any_disk_or_env_access(
    monkeypatch,
):
    def forbidden_resolve():
        raise AssertionError("graph path must not be resolved before validation")

    monkeypatch.setattr(kg_model, "resolve_graph_path", forbidden_resolve)
    invalid_requests = (
        {"query": "x" * 129},
        {"query": "bad\x00query"},
        {"kind": "unknown"},
        {"subsystem": "bad subsystem"},
        {"tier": "gold"},
        {"page": True},
        {"page": 0},
        {"page_size": True},
        {"page_size": 101},
    )
    for arguments in invalid_requests:
        payload = call("innova_graph_search", arguments)
        assert payload["error"] == "invalid_request"
        assert set(payload) == {"error", "detail"}


def test_innova_graph_search_demo_is_deterministic_and_ignores_env(
    tmp_path, monkeypatch
):
    from innova_reader.demo import demo_graph_data

    snapshot, _, _ = demo_graph_data()
    missing = tmp_path / "missing.sqlite"
    for env_value in (str(missing), ":memory:"):
        monkeypatch.setenv("INNOVA_GRAPH_DB", env_value)
        first = call("innova_graph_search", {"query": "form:285"})
        second = call("innova_graph_search", {"query": "form:285"})
        assert first == second
        assert first["status"] == "ok"
        assert first["demo"] is True
        assert first["snapshot_id"] == 1
        assert first["schema_version"] == snapshot.schema_version
        assert first["builder_version"] == snapshot.builder_version
        assert first["built_at"] == snapshot.built_at
        assert first["source_hash"] == snapshot.source_hash
        assert first["items"][0]["node_id"] == "form:285"
        assert first["items"][0]["incident_evidence_ref"] == "kg:form:285"
        assert first["total_count"] >= 1
        assert first["has_more"] is False
        assert first["page"] == 1
        assert first["page_size"] == 25
        assert first["fts5_used"] is False
        assert first["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert first["warning"] == kg_model.GRAPH_WARNING
        assert list(tmp_path.iterdir()) == []

    missing_result = call(
        "innova_graph_search", {"query": "zzzznotfound"}
    )
    assert missing_result["status"] == "no_matching_evidence"
    assert missing_result["items"] == []
    assert missing_result["total_count"] == 0

    spanish = call("innova_graph_search", {"query": "Producción"})
    assert spanish["status"] == "ok"
    assert any(
        item["node_id"] == "menu_node:751" for item in spanish["items"]
    )


def test_innova_graph_search_live_unavailable_and_no_demo_fallback(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    monkeypatch.delenv("INNOVA_GRAPH_DB", raising=False)
    payload = counting_call(source, "innova_graph_search", {"query": "form:285"})
    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["items"] == []
    assert payload["total_count"] == 0
    assert payload["has_more"] is False
    assert payload["page"] == 1
    assert payload["page_size"] == 25
    assert payload["fts5_used"] is False
    assert payload["warning"] == kg_model.GRAPH_WARNING
    assert payload["stale_warning"] == kg_model.GRAPH_STALE_WARNING
    assert "form:285" not in json.dumps(payload)

    for invalid in (
        "",
        "   ",
        ":memory:",
        "file:graph.sqlite",
        "relative/graph.sqlite",
        "\\\\server\\share\\graph.sqlite",
        "//server/share/graph.sqlite",
    ):
        monkeypatch.setenv("INNOVA_GRAPH_DB", invalid)
        assert counting_call(
            source, "innova_graph_search", {"query": "form:285"}
        ) == payload

    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(missing))
    assert counting_call(
        source, "innova_graph_search", {"query": "form:285"}
    ) == payload
    assert not missing.exists()
    assert list(tmp_path.iterdir()) == []


def test_innova_graph_search_live_reports_schema_and_redacted_errors(
    tmp_path, monkeypatch
):
    import sqlite3

    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    snapshot, nodes, edges = _server_graph()

    incompatible = tmp_path / "schema.sqlite"
    kg_sqlite.write_snapshot(incompatible, snapshot, nodes, edges)
    connection = sqlite3.connect(str(incompatible))
    try:
        connection.execute(
            "UPDATE kg_snapshots SET schema_version = '9.9.9' WHERE snapshot_id = 1"
        )
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(incompatible))
    payload = counting_call(
        source, "innova_graph_search", {"query": "form:285"}
    )
    assert payload["status"] == "schema_incompatible"
    assert payload["demo"] is False
    assert payload["items"] == []
    assert str(incompatible) not in json.dumps(payload)

    directory = tmp_path / "directory"
    directory.mkdir()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(directory))
    payload = counting_call(
        source, "innova_graph_search", {"query": "form:285"}
    )
    assert payload["status"] == "source_error"
    assert payload["demo"] is False
    assert payload["items"] == []
    assert str(directory) not in json.dumps(payload)

    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database secret detail")
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(corrupt))
    payload = counting_call(
        source, "innova_graph_search", {"query": "form:285"}
    )
    assert payload["status"] == "source_error"
    assert payload["demo"] is False
    assert str(corrupt) not in json.dumps(payload)
    assert "not a sqlite database" not in json.dumps(payload)

    malformed = tmp_path / "current.json"
    malformed.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(malformed))
    payload = counting_call(
        source, "innova_graph_search", {"query": "form:285"}
    )
    assert payload["status"] == "source_error"
    assert payload["demo"] is False
    assert str(malformed) not in json.dumps(payload)


def test_innova_graph_search_reads_direct_sqlite_and_manifest_end_to_end(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    snapshot, nodes, edges = _server_graph()
    source = _Unconfigured()

    for use_manifest in (False, True):
        case_dir = tmp_path / ("manifest" if use_manifest else "direct")
        case_dir.mkdir()
        if use_manifest:
            generation, pointer = kg_sqlite.publish_generation(
                case_dir, snapshot, nodes, edges
            )
            target = pointer
        else:
            generation = case_dir / "direct.sqlite"
            kg_sqlite.write_snapshot(generation, snapshot, nodes, edges)
            target = generation
        before = generation.read_bytes()
        monkeypatch.setenv("INNOVA_GRAPH_DB", str(target))

        payload = counting_call(
            source, "innova_graph_search", {"query": "form:285"}
        )
        assert payload["status"] == "ok"
        assert payload["demo"] is False
        assert payload["snapshot_id"] == 1
        assert payload["schema_version"] == snapshot.schema_version
        assert payload["builder_version"] == snapshot.builder_version
        assert payload["built_at"] == snapshot.built_at
        assert payload["source_hash"] == snapshot.source_hash
        assert payload["items"][0]["node_id"] == "form:285"
        assert payload["total_count"] == 1
        assert payload["has_more"] is False
        assert payload["page"] == 1
        assert payload["page_size"] == 25
        assert payload["fts5_used"] is kg_sqlite.fts5_supported()
        assert payload["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert payload["warning"] == kg_model.GRAPH_WARNING
        assert generation.read_bytes() == before
        blob = json.dumps(payload)
        assert str(case_dir) not in blob
        if use_manifest:
            assert generation.name not in blob

        filtered = counting_call(
            source,
            "innova_graph_search",
            {"query": "form", "kind": "table"},
        )
        assert filtered["status"] == "no_matching_evidence"
        assert filtered["items"] == []

        diacritic = counting_call(
            source, "innova_graph_search", {"query": "Guias"}
        )
        assert diacritic["status"] == "ok"
        assert diacritic["items"][0]["node_id"] == "form:285"


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("innova_graph_neighbors", {"node_id": "bad node"}),
        ("innova_graph_neighbors", {"node_id": "form:285", "direction": "sideways"}),
        ("innova_graph_neighbors", {"node_id": "form:285", "max_edges": 0}),
        ("innova_graph_neighbors", {"node_id": "form:285", "max_edges": 201}),
        ("innova_graph_neighbors", {"node_id": "form:285", "max_edges": True}),
        ("innova_graph_neighbors", {"node_id": "form:285", "rel_types": ["bad rel"]}),
        (
            "innova_graph_neighbors",
            {
                "node_id": "form:285",
                "rel_types": [f"rel_{index}" for index in range(21)],
            },
        ),
        ("innova_graph_impact", {"node_id": "form:285", "direction": "both"}),
        ("innova_graph_impact", {"node_id": "form:285", "direction": "out"}),
        ("innova_graph_impact", {"node_id": "bad node"}),
        (
            "innova_graph_impact",
            {"node_id": "form:285", "target_node_id": "bad target"},
        ),
        ("innova_graph_impact", {"node_id": "form:285", "max_depth": 5}),
        ("innova_graph_impact", {"node_id": "form:285", "max_depth": True}),
        ("innova_graph_impact", {"node_id": "form:285", "max_nodes": 201}),
        ("innova_graph_impact", {"node_id": "form:285", "max_nodes": True}),
        (
            "innova_graph_impact",
            {"node_id": "form:285", "rel_types": ["bad rel"]},
        ),
    ],
)
def test_graph_traversal_tools_validate_before_any_disk_or_env_access(
    monkeypatch, name, arguments
):
    def forbidden_resolve():
        raise AssertionError("graph path must not be resolved before validation")

    monkeypatch.setattr(kg_model, "resolve_graph_path", forbidden_resolve)
    payload = call(name, arguments)
    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}


def test_innova_graph_neighbors_demo_is_deterministic_and_ignores_env(
    tmp_path, monkeypatch
):
    from innova_reader.demo import demo_graph_data

    snapshot, _, _ = demo_graph_data()
    missing = tmp_path / "missing.sqlite"
    for env_value in (str(missing), ":memory:"):
        monkeypatch.setenv("INNOVA_GRAPH_DB", env_value)
        first = call("innova_graph_neighbors", {"node_id": "form:285"})
        second = call("innova_graph_neighbors", {"node_id": "form:285"})
        assert first == second
        assert first["status"] == "ok"
        assert first["demo"] is True
        assert first["snapshot_id"] == 1
        assert first["schema_version"] == snapshot.schema_version
        assert first["builder_version"] == snapshot.builder_version
        assert first["built_at"] == snapshot.built_at
        assert first["source_hash"] == snapshot.source_hash
        assert first["node"]["node_id"] == "form:285"
        assert first["node"]["degree"] == 3
        assert first["node"]["hub"] is False
        assert [item["node_id"] for item in first["neighbors"]] == [
            "menu_node:751",
            "table:dbo.proc_lots",
            "table:dbo.proc_packs",
        ]
        assert first["total_edges"] == 3
        assert first["truncated"] is False
        assert first["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert first["warning"] == kg_model.GRAPH_WARNING
        assert list(tmp_path.iterdir()) == []


def test_innova_graph_impact_demo_blast_radius_and_shortest_path(
    tmp_path, monkeypatch
):
    from innova_reader.demo import demo_graph_data

    snapshot, _, _ = demo_graph_data()
    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(missing))

    blast = call(
        "innova_graph_impact",
        {
            "node_id": "table:dbo.proc_packs",
            "direction": "reverse",
            "max_depth": 1,
        },
    )
    assert blast["status"] == "ok"
    assert blast["demo"] is True
    assert blast["mode"] == "impact"
    assert blast["direction"] == "reverse"
    assert blast["snapshot_id"] == 1
    assert blast["schema_version"] == snapshot.schema_version
    assert blast["start_node"]["node_id"] == "table:dbo.proc_packs"
    assert [
        (item["node_id"], item["depth"]) for item in blast["impacted_nodes"]
    ] == [("form:285", 1)]
    assert blast["impacted_nodes"][0]["via_rel_type"] == "reads"
    assert blast["impacted_nodes"][0]["via_confidence"] == "static_parse"
    assert blast["impacted_nodes"][0]["via_evidence_ref"] == "demo_form_packs"
    assert blast["counts_by_kind"] == {"form": 1}
    assert blast["hub_skipped"] == []
    assert blast["truncated"] is False
    assert blast["nodes_omitted"] == 0
    assert blast["stale_warning"] == kg_model.GRAPH_STALE_WARNING
    assert blast["warning"] == kg_model.GRAPH_WARNING

    path = call(
        "innova_graph_impact",
        {
            "node_id": "menu_node:751",
            "target_node_id": "table:dbo.proc_lots",
            "direction": "forward",
            "max_depth": 3,
        },
    )
    assert path["status"] == "ok"
    assert path["demo"] is True
    assert path["mode"] == "shortest_path"
    assert path["path_found"] is True
    assert path["hop_count"] == 2
    assert [node["node_id"] for node in path["path_nodes"]] == [
        "menu_node:751",
        "form:285",
        "table:dbo.proc_lots",
    ]
    assert [
        (edge["src_id"], edge["dst_id"]) for edge in path["path_edges"]
    ] == [
        ("menu_node:751", "form:285"),
        ("form:285", "table:dbo.proc_lots"),
    ]
    assert path["hub_skipped"] == []
    assert path["truncated"] is False
    assert list(tmp_path.iterdir()) == []


def test_innova_graph_traversal_live_unavailable_and_no_demo_fallback(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    monkeypatch.delenv("INNOVA_GRAPH_DB", raising=False)

    neighbors = counting_call(
        source, "innova_graph_neighbors", {"node_id": "form:285"}
    )
    assert neighbors["status"] == "source_unavailable"
    assert neighbors["demo"] is False
    assert neighbors["node"] is None
    assert neighbors["edges"] == []
    assert neighbors["neighbors"] == []
    assert neighbors["total_edges"] == 0
    assert neighbors["truncated"] is False
    assert neighbors["warning"] == kg_model.GRAPH_WARNING
    assert neighbors["stale_warning"] == kg_model.GRAPH_STALE_WARNING
    assert "form:285" not in json.dumps(neighbors)

    impact = counting_call(
        source, "innova_graph_impact", {"node_id": "table:dbo.proc_packs"}
    )
    assert impact["status"] == "source_unavailable"
    assert impact["demo"] is False
    assert impact["mode"] == "impact"
    assert impact["direction"] == "reverse"
    assert impact["start_node"] is None
    assert impact["impacted_nodes"] == []
    assert impact["counts_by_kind"] == {}
    assert impact["traversed_edges"] == []
    assert impact["hub_skipped"] == []
    assert impact["truncated"] is False
    assert impact["nodes_omitted"] == 0
    assert impact["edges_examined"] == 0
    assert impact["warning"] == kg_model.GRAPH_WARNING
    assert impact["stale_warning"] == kg_model.GRAPH_STALE_WARNING
    assert "table:dbo.proc_packs" not in json.dumps(impact)

    shortest_failure = counting_call(
        source,
        "innova_graph_impact",
        {"node_id": "form:285", "target_node_id": "table:dbo.proc_packs"},
    )
    assert shortest_failure["status"] == "source_unavailable"
    assert shortest_failure["mode"] == "shortest_path"
    assert shortest_failure["path_found"] is False
    assert shortest_failure["hop_count"] is None

    for invalid in (
        "",
        "   ",
        ":memory:",
        "file:graph.sqlite",
        "relative/graph.sqlite",
        "\\\\server\\share\\graph.sqlite",
        "//server/share/graph.sqlite",
    ):
        monkeypatch.setenv("INNOVA_GRAPH_DB", invalid)
        assert counting_call(
            source, "innova_graph_neighbors", {"node_id": "form:285"}
        ) == neighbors
        assert counting_call(
            source, "innova_graph_impact", {"node_id": "table:dbo.proc_packs"}
        ) == impact

    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(missing))
    assert counting_call(
        source, "innova_graph_neighbors", {"node_id": "form:285"}
    ) == neighbors
    assert counting_call(
        source, "innova_graph_impact", {"node_id": "table:dbo.proc_packs"}
    ) == impact
    assert not missing.exists()
    assert list(tmp_path.iterdir()) == []


def test_innova_graph_traversal_live_reports_schema_and_redacted_errors(
    tmp_path, monkeypatch
):
    import sqlite3

    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    snapshot, nodes, edges = _server_graph()

    incompatible = tmp_path / "schema.sqlite"
    kg_sqlite.write_snapshot(incompatible, snapshot, nodes, edges)
    connection = sqlite3.connect(str(incompatible))
    try:
        connection.execute(
            "UPDATE kg_snapshots SET schema_version = '9.9.9' WHERE snapshot_id = 1"
        )
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(incompatible))
    for name, arguments in (
        ("innova_graph_neighbors", {"node_id": "form:285"}),
        ("innova_graph_impact", {"node_id": "form:285"}),
    ):
        payload = counting_call(source, name, arguments)
        assert payload["status"] == "schema_incompatible"
        assert payload["demo"] is False
        assert str(incompatible) not in json.dumps(payload)

    directory = tmp_path / "directory"
    directory.mkdir()
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(directory))
    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database secret detail")
    malformed = tmp_path / "current.json"
    malformed.write_text("{not json", encoding="utf-8")
    for target in (directory, corrupt, malformed):
        monkeypatch.setenv("INNOVA_GRAPH_DB", str(target))
        for name, arguments in (
            ("innova_graph_neighbors", {"node_id": "form:285"}),
            ("innova_graph_impact", {"node_id": "form:285"}),
        ):
            payload = counting_call(source, name, arguments)
            assert payload["status"] == "source_error"
            assert payload["demo"] is False
            assert str(target) not in json.dumps(payload)
            assert "not a sqlite database" not in json.dumps(payload)


def test_innova_graph_traversal_live_direct_and_manifest_end_to_end(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    snapshot, nodes, edges = _server_graph()
    source = _Unconfigured()

    for use_manifest in (False, True):
        case_dir = tmp_path / ("manifest" if use_manifest else "direct")
        case_dir.mkdir()
        if use_manifest:
            generation, pointer = kg_sqlite.publish_generation(
                case_dir, snapshot, nodes, edges
            )
            target = pointer
        else:
            generation = case_dir / "direct.sqlite"
            kg_sqlite.write_snapshot(generation, snapshot, nodes, edges)
            target = generation
        before = generation.read_bytes()
        monkeypatch.setenv("INNOVA_GRAPH_DB", str(target))

        neighbors = counting_call(
            source, "innova_graph_neighbors", {"node_id": "form:285"}
        )
        assert neighbors["status"] == "ok"
        assert neighbors["demo"] is False
        assert neighbors["snapshot_id"] == 1
        assert neighbors["schema_version"] == snapshot.schema_version
        assert neighbors["builder_version"] == snapshot.builder_version
        assert neighbors["built_at"] == snapshot.built_at
        assert neighbors["source_hash"] == snapshot.source_hash
        assert neighbors["node"]["node_id"] == "form:285"
        assert neighbors["total_edges"] == 3
        assert neighbors["truncated"] is False
        assert neighbors["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert neighbors["warning"] == kg_model.GRAPH_WARNING

        impact = counting_call(
            source,
            "innova_graph_impact",
            {"node_id": "layout:412", "direction": "reverse", "max_depth": 2},
        )
        assert impact["status"] == "ok"
        assert impact["demo"] is False
        assert impact["mode"] == "impact"
        assert [
            (item["node_id"], item["depth"]) for item in impact["impacted_nodes"]
        ] == [("form:285", 1)]
        assert impact["impacted_nodes"][0]["via_rel_type"] == "uses_layout"
        assert impact["impacted_nodes"][0]["via_confidence"] == "explicit_fk"
        assert impact["impacted_nodes"][0]["via_evidence_ref"] == "demo_form_layout"
        assert impact["counts_by_kind"] == {"form": 1}
        assert impact["hub_skipped"] == []
        assert impact["stale_warning"] == kg_model.GRAPH_STALE_WARNING
        assert impact["warning"] == kg_model.GRAPH_WARNING

        shortest = counting_call(
            source,
            "innova_graph_impact",
            {
                "node_id": "layout:412",
                "target_node_id": "form:285",
                "direction": "reverse",
                "max_depth": 2,
            },
        )
        assert shortest["status"] == "ok"
        assert shortest["mode"] == "shortest_path"
        assert shortest["path_found"] is True
        assert shortest["hop_count"] == 1
        assert [node["node_id"] for node in shortest["path_nodes"]] == [
            "layout:412",
            "form:285",
        ]

        missing_node = counting_call(
            source, "innova_graph_neighbors", {"node_id": "form:missing"}
        )
        assert missing_node["status"] == "not_found"
        assert missing_node["rebuild_hint"] == kg_traversal.REBUILD_HINT
        assert missing_node["node"] is None

        assert generation.read_bytes() == before
        blob = json.dumps(neighbors) + json.dumps(impact) + json.dumps(shortest)
        assert str(case_dir) not in blob
REPORT_PIVOT_GUIITEM = 474
REPORT_SCRIPT_START = "2026-12-15T10:30:00-03:00"
REPORT_SCRIPT_END = "2026-12-15T10:50:00-03:00"
PLANT_TZ = timezone(timedelta(hours=-3))


class PivotInspectSource:
    """Source exposing only the form seam used by report_pivot_inspect."""

    def __init__(self, nodes=()):
        self.nodes = tuple(nodes)
        self.form_calls = []

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        return tuple(node for node in self.nodes if node.guiitem == guiitem)


class PivotAncestrySource(PivotInspectSource):
    """Source exposing form plus menu index and menu seams."""

    def __init__(self, nodes=(), *, menu_index_nodes=(), menu_nodes=()):
        super().__init__(nodes)
        self.menu_index_nodes = tuple(menu_index_nodes)
        self.menu_nodes = tuple(menu_nodes)
        self.menu_index_calls = 0
        self.menu_calls = 0

    def menu_index(self):
        self.menu_index_calls += 1
        return self.menu_index_nodes

    def menu(self):
        self.menu_calls += 1
        return self.menu_nodes


class PivotMenuOnlySource(PivotInspectSource):
    """Source exposing form plus menu without a menu index."""

    def __init__(self, nodes=(), *, menu_nodes=()):
        super().__init__(nodes)
        self.menu_nodes = tuple(menu_nodes)
        self.menu_calls = 0

    def menu(self):
        self.menu_calls += 1
        return self.menu_nodes


class SystemLogSource:
    """Source exposing the optional system log seam and gate."""

    def __init__(
        self,
        records=(),
        truncated=False,
        error=None,
        *,
        is_demo=False,
        available=True,
    ):
        self.records = tuple(records)
        self.truncated = truncated
        self.error = error
        self.calls = []
        self.is_demo = is_demo
        self.available = available

    def system_log_errors_available(self):
        return self.available

    def system_log_errors(
        self, start, end, max_rows, *, logtype="all", obj_contains=None
    ):
        self.calls.append((start, end, max_rows, logtype, obj_contains))
        if self.error is not None:
            raise self.error
        return self.records, self.truncated


class SystemLogNoGateSource:
    """Demo-like source exposing only system_log_errors."""

    def __init__(self, records=(), *, is_demo=False):
        self.records = tuple(records)
        self.calls = []
        self.is_demo = is_demo

    def system_log_errors(
        self, start, end, max_rows, *, logtype="all", obj_contains=None
    ):
        self.calls.append((start, end, max_rows, logtype, obj_contains))
        return self.records, False


def _system_log(
    log_id,
    minute=36,
    *,
    second=0,
    logtype=3,
    application="HOST01-WinUI/0 5.9.4.0",
    obj="Marel.Mp5.Data.QueryThread",
    message="SENTINEL_RAW_MESSAGE",
    info="System.Exception",
):
    return pivot_diagnostics.SystemLogRecord(
        log_id=log_id,
        time=datetime(2026, 12, 15, 10, minute, second, tzinfo=PLANT_TZ),
        logtype=logtype,
        application=application,
        obj=obj,
        message=message,
        info=info,
    )


class ServerLogCursor:
    """Fake cursor for the fixed base_log bound and log statements."""

    def __init__(self, rows=()):
        self.rows = sorted(rows, key=lambda row: row[0])
        self.executed = []
        self.fetchmany_limits = []
        self._last = []

    def execute(self, statement, params=None):
        params = list(params or [])
        self.executed.append((statement, params))
        rows = self.rows
        if statement == "SELECT MIN(id), MAX(id) FROM dbo.base_log WITH (NOLOCK)":
            self._last = [(rows[0][0], rows[-1][0])] if rows else [(None, None)]
            return
        if "WHERE id >= ? ORDER BY id ASC" in statement:
            mid = params[0]
            match = next((row for row in rows if row[0] >= mid), None)
            self._last = [match] if match is not None else []
            return
        if "WHERE id <= ? ORDER BY id DESC" in statement:
            mid = params[0]
            match = next(
                (row for row in reversed(rows) if row[0] <= mid), None
            )
            self._last = [match] if match is not None else []
            return
        if "SELECT TOP (?) id, regtime, logtype, application, obj, message, info" in statement:
            lo, hi = params[1], params[2]
            start, end = params[3], params[4]
            index = 5
            selected = [
                row
                for row in rows
                if lo <= row[0] <= hi and start <= row[1] < end
            ]
            if "AND logtype = ?" in statement:
                selected = [
                    row for row in selected if row[2] == params[index]
                ]
            selected.sort(key=lambda row: row[0], reverse=True)
            self._last = selected[: params[0]]
            return
        self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._last[:size]

    def fetchall(self):
        return list(self._last)


def install_fake_log_pyodbc(monkeypatch, cursor):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    calls = []

    class Connection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            return cursor

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        return Connection()

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return calls


def test_report_pivot_inspect_tool_returns_demo_pivot_metadata_and_findings():
    payload = call(
        "report_pivot_inspect", {"guiitem": REPORT_PIVOT_GUIITEM}
    )

    assert payload["guiitem"] == REPORT_PIVOT_GUIITEM
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["shared"] is False
    assert payload["source_revealed"] is False
    assert payload["warning"] == pivot_diagnostics.PIVOT_DIAGNOSTICS_WARNING
    assert payload["menu_paths"] == [
        {
            "guinode": 950,
            "code": "TFrmPivotReport",
            "name": "Reporte PivotGrid Sintético",
            "path": ["Reporte PivotGrid Sintético"],
        }
    ]
    fields = {item["field_name"]: item for item in payload["layout_fields"]}
    assert fields["peso"]["area"] == "FilterArea"
    assert fields["peso"]["area_explicit"] is False
    assert fields["peso_premium"]["area"] == "DataArea"
    assert fields["peso_premium"]["area_explicit"] is True
    codes = {item["code"] for item in payload["findings"]}
    assert "totals_script_uses_display_text" in codes
    assert "grid_column_in_filter_area" in codes
    assert "grid_column_missing_from_layout" in codes
    assert payload["sql_detected"] is True
    assert payload["sql"]["sql_detected"] is True
    assert payload["sql"]["source_revealed"] is False
    assert "sql_text" not in payload
    assert "sql_text" not in payload["sql"]
    column = next(
        item
        for item in payload["grid_columns"]
        if item["column_name"] == "peso"
    )
    assert column["totals_calculation"]["has_script"] is True
    assert "script_text" not in column["totals_calculation"]
    blob = json.dumps(payload)
    assert "SELECT l.code" not in blob
    assert "e.DisplayText = 0" not in blob


def test_report_pivot_inspect_tool_reveals_source_only_with_env_and_request(
    monkeypatch,
):
    monkeypatch.delenv(pivot_diagnostics.REPORT_REVEAL_SOURCE_ENV, raising=False)
    hidden = call(
        "report_pivot_inspect",
        {"guiitem": REPORT_PIVOT_GUIITEM, "include_source": True},
    )
    assert hidden["source_revealed"] is False
    assert hidden["source_redacted"] is True
    assert hidden["source_reveal_env"] == "INNOVA_REPORT_REVEAL_SOURCE"
    assert "sql_text" not in hidden
    assert "e.DisplayText = 0" not in json.dumps(hidden)

    monkeypatch.setenv(pivot_diagnostics.REPORT_REVEAL_SOURCE_ENV, "1")
    hidden_request = call(
        "report_pivot_inspect",
        {"guiitem": REPORT_PIVOT_GUIITEM, "include_source": False},
    )
    assert "sql_text" not in hidden_request
    assert hidden_request["source_revealed"] is False

    revealed = call(
        "report_pivot_inspect",
        {"guiitem": REPORT_PIVOT_GUIITEM, "include_source": True},
    )
    assert revealed["source_revealed"] is True
    assert "SELECT l.code" in revealed["sql_text"]
    totals = next(
        column
        for column in revealed["grid_columns"]
        if column["column_name"] == "peso"
    )["totals_calculation"]
    assert totals["script_text"] == "e.DisplayText = 0"


def _demo_pivot_xml():
    return next(
        node.xmldata
        for node in demo_nodes()
        if node.guiitem == REPORT_PIVOT_GUIITEM
    )


def test_report_pivot_inspect_resolves_menu_ancestry_from_menu_index():
    folders = (
        Node(940, None, 7, 10, True, "Informes"),
        Node(945, 940, 7, 20, True, "Reportes"),
    )
    form_node = Node(
        950,
        945,
        7,
        30,
        True,
        "Pivot",
        REPORT_PIVOT_GUIITEM,
        "TFrmPivotReport",
        _demo_pivot_xml(),
    )
    index_node = Node(
        950, 945, 7, 30, True, "Pivot", REPORT_PIVOT_GUIITEM, "TFrmPivotReport", None
    )
    source = PivotAncestrySource(
        nodes=(form_node,),
        menu_index_nodes=(*folders, index_node),
        menu_nodes=(Node(999, None, 7, 1, True, "Wrong Menu"),),
    )

    payload = counting_call(
        source, "report_pivot_inspect", {"guiitem": REPORT_PIVOT_GUIITEM}
    )

    assert payload["status"] == "ok"
    assert payload["sql_detected"] is True
    assert payload["menu_paths"] == [
        {
            "guinode": 950,
            "code": "TFrmPivotReport",
            "name": "Pivot",
            "path": ["Informes", "Reportes", "Pivot"],
        }
    ]
    assert source.menu_index_calls == 1
    assert source.menu_calls == 0


def test_report_pivot_inspect_falls_back_to_menu_and_form_only_sources():
    folders = (
        Node(940, None, 7, 10, True, "Informes"),
        Node(945, 940, 7, 20, True, "Reportes"),
    )
    form_node = Node(
        950, 945, 7, 30, True, "Pivot", REPORT_PIVOT_GUIITEM, "TFrmPivotReport", None
    )

    menu_source = PivotMenuOnlySource(
        nodes=(form_node,), menu_nodes=(*folders, form_node)
    )
    menu_payload = counting_call(
        menu_source, "report_pivot_inspect", {"guiitem": REPORT_PIVOT_GUIITEM}
    )
    assert menu_payload["status"] == "ok"
    assert menu_payload["menu_paths"][0]["path"] == [
        "Informes",
        "Reportes",
        "Pivot",
    ]
    assert menu_source.menu_calls == 1

    form_only = PivotInspectSource(nodes=(form_node,))
    form_payload = counting_call(
        form_only, "report_pivot_inspect", {"guiitem": REPORT_PIVOT_GUIITEM}
    )
    assert form_payload["status"] == "ok"
    assert form_payload["menu_paths"][0]["path"] == ["Pivot"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"guiitem": True},
        {"guiitem": 0},
        {"guiitem": -5},
        {"guiitem": 2_147_483_648},
    ],
)
def test_report_pivot_inspect_validates_before_reading_source(arguments):
    source = PivotInspectSource(nodes=demo_nodes())

    payload = counting_call(source, "report_pivot_inspect", arguments)

    assert payload["error"] == "invalid_guiitem"
    assert set(payload) == {"error", "detail"}
    assert source.form_calls == []


@pytest.mark.parametrize("value", ["yes", 1, None, []])
def test_report_pivot_inspect_rejects_non_boolean_include_source(value):
    source = PivotInspectSource(nodes=demo_nodes())

    payload = counting_call(
        source,
        "report_pivot_inspect",
        {"guiitem": REPORT_PIVOT_GUIITEM, "include_source": value},
    )

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}
    assert source.form_calls == []


def test_report_pivot_inspect_reports_not_found_and_unconfigured_catalog():
    missing = call("report_pivot_inspect", {"guiitem": 9999})
    assert missing["error"] == "not_found"
    assert set(missing) == {"error", "detail"}

    from innova_reader.server import _Unconfigured

    unavailable = counting_call(
        _Unconfigured(), "report_pivot_inspect", {"guiitem": 463}
    )
    assert unavailable["error"] == "catalog_unavailable"
    assert "INNOVA_SERVER" in unavailable["detail"]


def test_innova_log_errors_tool_returns_demo_classification():
    payload = call(
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["event_count"] == 6
    assert payload["truncated"] is False
    assert payload["half_open"] is True
    assert payload["warning"] == pivot_diagnostics.SYSTEM_LOG_WARNING
    assert set(payload["summary_by_category"]) >= {
        "pivot_script",
        "ws_export",
        "query",
        "ui_criteria",
        "ui_plugin",
        "server_internal",
    }
    assert payload["events"][0]["error_code"] == "pivot_totals_missing_display_text"
    assert payload["events"][0]["application_name"] == "WinUI 5.9.4.0"
    assert any(
        event["staging_record_id"] == 4821 for event in payload["events"]
    )
    blob = json.dumps(payload)
    assert "SENTINEL" not in blob
    assert "HOST01" not in blob
    assert "Failed executing operation set" not in blob


@pytest.mark.parametrize(
    "arguments, code",
    [
        (
            {"start": "2026-12-15T10:30:00", "end": REPORT_SCRIPT_END},
            "invalid_datetime",
        ),
        (
            {"start": REPORT_SCRIPT_START, "end": "2026-12-15T10:50:00Z"},
            "invalid_datetime",
        ),
        (
            {"start": "2026-12-15T10:30:00+00:00", "end": REPORT_SCRIPT_END},
            "invalid_datetime",
        ),
        (
            {"start": REPORT_SCRIPT_END, "end": REPORT_SCRIPT_START},
            "invalid_window",
        ),
        (
            {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_START},
            "invalid_window",
        ),
        (
            {
                "start": "2026-12-15T10:00:00-03:00",
                "end": "2026-12-15T16:00:01-03:00",
            },
            "invalid_window",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "max_rows": 0,
            },
            "invalid_limit",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "max_rows": 101,
            },
            "invalid_limit",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "max_rows": True,
            },
            "invalid_limit",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "category": "bogus",
            },
            "invalid_category",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "logtype": "bogus",
            },
            "invalid_logtype",
        ),
        (
            {
                "start": REPORT_SCRIPT_START,
                "end": REPORT_SCRIPT_END,
                "obj_contains": "   ",
            },
            "invalid_obj_contains",
        ),
    ],
)
def test_innova_log_errors_validates_before_reading_source(arguments, code):
    source = SystemLogSource(records=(_system_log(1),))

    payload = counting_call(source, "innova_log_errors", arguments)

    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


def test_innova_log_errors_reports_source_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    for source in (
        _Unconfigured(),
        BrokenCatalog(),
        SystemLogSource(available=False),
        SystemLogNoGateSource(records=(_system_log(1),)),
    ):
        payload = counting_call(
            source,
            "innova_log_errors",
            {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
        )

        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["event_count"] == 0
        assert payload["events"] == []
        assert payload["truncated"] is False
        assert payload["warning"] == pivot_diagnostics.SYSTEM_LOG_WARNING
        assert "SENTINEL_RAW_MESSAGE" not in json.dumps(payload)
    disabled_source = SystemLogSource(available=False)
    counting_call(
        disabled_source,
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )
    assert disabled_source.calls == []


def test_innova_log_errors_uses_optional_source_and_gate():
    source = SystemLogSource(
        records=(
            _system_log(
                1,
                36,
                obj=(
                    "Marel.Mp5.Base.UI.Windows.StandardReport.Pivot."
                    "Scripting.CustomSummaryExecuter"
                ),
                message="Failed executing operation set, result is ScriptingError",
                info=(
                    "System.MissingMemberException:"
                    " 'PivotGridCustomSummaryEventArgs' object has no attribute"
                    " 'DisplayText'"
                ),
            ),
            _system_log(
                2,
                40,
                obj="Marel.Mp5.Other",
                message="RAW_WARNING_SENTINEL",
                info="not relevant",
                logtype=2,
            ),
        ),
        truncated=True,
    )

    payload = counting_call(
        source,
        "innova_log_errors",
        {
            "start": REPORT_SCRIPT_START,
            "end": REPORT_SCRIPT_END,
            "max_rows": 7,
        },
    )

    assert source.calls == [
        (
            datetime(2026, 12, 15, 10, 30, tzinfo=PLANT_TZ),
            datetime(2026, 12, 15, 10, 50, tzinfo=PLANT_TZ),
            7,
            "all",
            None,
        )
    ]
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["truncated"] is True
    assert payload["max_rows"] == 7
    assert payload["event_count"] == 2
    assert payload["summary_by_error_code"] == {
        "generic_warning": 1,
        "pivot_totals_missing_display_text": 1,
    }
    assert "SENTINEL_RAW_MESSAGE" not in json.dumps(payload)
    assert "RAW_WARNING_SENTINEL" not in json.dumps(payload)


def test_innova_log_errors_bypasses_gate_only_for_demo_sources():
    source = SystemLogNoGateSource(
        records=(_system_log(1),), is_demo=True
    )
    payload = counting_call(
        source,
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["event_count"] == 1
    assert len(source.calls) == 1


@pytest.mark.parametrize(
    "error, status",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_innova_log_errors_maps_source_failures_without_leaking_detail(
    error, status
):
    source = SystemLogSource(error=error)

    payload = counting_call(
        source,
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )

    assert payload["status"] == status
    assert payload["demo"] is False
    assert payload["event_count"] == 0
    assert payload["events"] == []
    assert payload["truncated"] is False
    assert payload["warning"] == pivot_diagnostics.SYSTEM_LOG_WARNING
    assert "secret host" not in json.dumps(payload)


def test_innova_log_errors_historical_source_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_SYSTEM_LOGS", raising=False)
    cursor = ServerLogCursor(rows=[])
    calls = install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(
        source,
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["event_count"] == 0
    assert payload["events"] == []
    assert payload["truncated"] is False
    assert payload["warning"] == pivot_diagnostics.SYSTEM_LOG_WARNING
    assert calls == []
    assert cursor.executed == []


def test_innova_log_errors_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    sentinel = "RAW_LOG_SENTINEL_4821"
    rows = [
        (
            501,
            datetime(2026, 12, 15, 10, 36, 30),
            3,
            "HOST01-WinUI/0 5.9.4.0",
            (
                "Marel.Mp5.Base.UI.Windows.StandardReport.Pivot."
                "Scripting.CustomSummaryExecuter"
            ),
            sentinel,
            (
                "System.MissingMemberException:"
                " 'PivotGridCustomSummaryEventArgs' object has no attribute"
                " 'DisplayText' " + sentinel
            ),
        )
    ]
    cursor = ServerLogCursor(rows=rows)
    install_fake_log_pyodbc(monkeypatch, cursor)

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "innova_log_errors",
        {"start": REPORT_SCRIPT_START, "end": REPORT_SCRIPT_END},
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["event_count"] == 1
    assert payload["summary_by_error_code"] == {
        "pivot_totals_missing_display_text": 1
    }
    assert payload["events"][0]["log_id"] == 501
    assert payload["events"][0]["application_name"] == "WinUI 5.9.4.0"
    assert payload["events"][0]["error_code"] == (
        "pivot_totals_missing_display_text"
    )
    assert sentinel not in json.dumps(payload)
    assert "HOST01" not in json.dumps(payload)
    final = [
        (statement, params)
        for statement, params in cursor.executed
        if "SELECT TOP (?) id, regtime, logtype, application, obj, message, info"
        in statement
    ]
    assert len(final) == 1
    statement, params = final[0]
    assert "FROM dbo.base_log WITH (NOLOCK)" in statement
    assert "computer" not in statement.lower()
    assert "username" not in statement.lower()
    assert params[0] == min(max(50 * 4, 50 + 1), 500) + 1
    assert all(
        isinstance(value, datetime) and value.tzinfo is None
        for value in params[3:5]
    )

OBS_START = "2026-12-15T10:30:00-03:00"
OBS_END = "2026-12-15T10:50:00-03:00"
OBS_SENTINEL = "SENTINEL_RAW_OBSERVABILITY_4821"


def _integration_payload(*, truncated=False):
    tz = timezone(timedelta(hours=-3))
    return {
        "ws_summary": [
            observability.WsStagingSummaryRow(
                exporttype=2,
                status=1,
                responsestatus="500",
                count=1,
                retried_count=1,
                max_retry=1,
                with_error_count=1,
                avg_transfer_ms=None,
                max_transfer_ms=None,
            )
        ],
        "ws_records": [
            observability.WsStagingRecord(
                record_id=501,
                exporttype=2,
                time=datetime(2026, 12, 15, 10, 34, tzinfo=tz),
                status=1,
                retrycount=1,
                responsestatus="500",
                lasterror=(
                    "System.Net.WebException: The remote server returned an"
                    f" error: (500) {OBS_SENTINEL} https://secret.example"
                    " 10.0.0.9 HOST-SENTINEL"
                ),
            )
        ],
        "import_records": [
            observability.ImportLogRecord(
                log_id=601,
                time=datetime(2026, 12, 15, 10, 35, tzinfo=tz),
                logtype=3,
                importtype=1,
                importhandler=21,
                destname="Operation",
                fieldname="pkweight",
                errortext=f"No value for element pkweight {OBS_SENTINEL}",
            )
        ],
        "export_records": [
            observability.ExportLogRecord(
                log_id=701,
                time=datetime(2026, 12, 15, 10, 36, tzinfo=tz),
                logtype=3,
                exporthandler=7,
                destname="Operation",
                errortext=(
                    f"Export to web service failed {OBS_SENTINEL}"
                    " https://secret.example"
                ),
            )
        ],
        "truncated": truncated,
    }


def _device_alarm_payload(*, truncated=False):
    tz = timezone(timedelta(hours=-3))
    alarms = []
    device = []
    for index in range(8):
        minute = 40 + index
        alarms.append(
            observability.AlarmEventRecord(
                event_id=800 + index,
                time=datetime(2026, 12, 15, 10, minute, tzinfo=tz),
                alarm_id=301,
                alarm_code="PRINTER_OFFLINE",
                alarm_name="Printer offline",
                alarm_level=2,
                alarm_on=index % 2 == 0,
                state=index,
                state_short_description=(
                    f"Offline {OBS_SENTINEL} https://secret.example"
                    if index == 0
                    else ("OK" if index % 2 else "Warning: paper low")
                ),
            )
        )
        device.append(
            observability.DeviceLogRecord(
                log_id=900 + index,
                time=datetime(2026, 12, 15, 10, minute, tzinfo=tz),
                device_id=101,
                device_name="Synthetic Printer 101",
                device_type=2,
                status=index % 2,
            )
        )
    return {
        "alarm_records": alarms,
        "device_records": device,
        "truncated": truncated,
    }


class IntegrationSource:
    def __init__(
        self,
        payload=None,
        *,
        truncated=False,
        error=None,
        available=True,
        is_demo=False,
    ):
        self.payload = payload or _integration_payload()
        self.truncated = truncated
        self.error = error
        self.available = available
        self.is_demo = is_demo
        self.calls = []

    def integration_logs_available(self):
        return self.available

    def integration_errors(self, request):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        payload = dict(self.payload)
        payload["truncated"] = bool(
            payload.get("truncated", False) or self.truncated
        )
        return payload


class IntegrationNoGateSource:
    def __init__(self, payload=None, *, is_demo=False, error=None):
        self.payload = payload or _integration_payload()
        self.is_demo = is_demo
        self.error = error
        self.calls = []

    def integration_errors(self, request):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return self.payload


class DeviceAlarmSource:
    def __init__(
        self,
        payload=None,
        *,
        truncated=False,
        error=None,
        available=True,
        is_demo=False,
    ):
        self.payload = payload or _device_alarm_payload()
        self.truncated = truncated
        self.error = error
        self.available = available
        self.is_demo = is_demo
        self.calls = []

    def alarm_logs_available(self):
        return self.available

    def device_alarm_errors(self, request):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        payload = dict(self.payload)
        payload["truncated"] = bool(
            payload.get("truncated", False) or self.truncated
        )
        return payload


class DeviceAlarmNoGateSource:
    def __init__(self, payload=None, *, is_demo=False, error=None):
        self.payload = payload or _device_alarm_payload()
        self.is_demo = is_demo
        self.error = error
        self.calls = []

    def device_alarm_errors(self, request):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return self.payload


def test_integration_errors_tool_returns_demo_classification():
    payload = call(
        "integration_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["truncated"] is False
    assert payload["warning"] == observability.INTEGRATION_LOG_WARNING
    assert payload["ws_staging_summary"]
    assert any(
        event["error_code"] == "ws_http_server_error"
        for event in payload["ws_events"]
    )
    assert {
        event["error_code"] for event in payload["import_events"]
    } == {"sap_program_or_inconsistency", "missing_required_element"}
    assert any(
        event.get("missing_element") == "pkweight"
        for event in payload["import_events"]
    )
    assert {
        event["error_code"] for event in payload["export_events"]
    } == {"ws_export_handler_failed"}
    blob = json.dumps(payload)
    assert "SENTINEL" not in blob
    assert "http://sentinel.example" not in blob
    assert "10.0.0.9" not in blob
    assert "Error de programa o inconsistencia" not in blob


def test_device_alarm_errors_tool_returns_demo_classification():
    payload = call(
        "device_alarm_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["truncated"] is False
    assert payload["warning"] == observability.ALARM_LOG_WARNING
    assert payload["alarm_rollups"][0]["flapping_detected"] is True
    assert payload["alarm_rollups"][0]["alarm_on_count"] >= 3
    assert payload["alarm_rollups"][0]["alarm_clear_count"] >= 3
    assert "offline" in payload["alarm_rollups"][0]["state_categories"]
    assert "not_responding" in payload["alarm_rollups"][0]["state_categories"]
    assert payload["device_rollups"]
    assert payload["device_events"]
    blob = json.dumps(payload)
    assert "SENTINEL" not in blob
    assert "printer not responding." not in blob
    assert "Online, printer not responding" not in blob


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"start": "2026-12-15T10:30:00", "end": OBS_END}, "invalid_datetime"),
        ({"start": OBS_END, "end": OBS_START}, "invalid_window"),
        (
            {
                "start": "2026-12-15T10:00:00-03:00",
                "end": "2026-12-15T16:00:01-03:00",
            },
            "invalid_window",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "max_rows": 0},
            "invalid_limit",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "max_rows": 101},
            "invalid_limit",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "source": "bogus"},
            "invalid_source",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "only_failures": "true"},
            "invalid_only_failures",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "export_type": True},
            "invalid_export_type",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "handler_id": 0},
            "invalid_handler_id",
        ),
    ],
)
def test_integration_errors_validates_before_reading_source(arguments, code):
    source = IntegrationSource()
    payload = counting_call(source, "integration_errors", arguments)
    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"start": "2026-12-15T10:30:00", "end": OBS_END}, "invalid_datetime"),
        ({"start": OBS_END, "end": OBS_START}, "invalid_window"),
        (
            {"start": OBS_START, "end": OBS_END, "max_rows": False},
            "invalid_limit",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "source": "bogus"},
            "invalid_source",
        ),
        (
            {
                "start": OBS_START,
                "end": OBS_END,
                "only_active_alarms": "yes",
            },
            "invalid_only_active_alarms",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "device_id": True},
            "invalid_device_id",
        ),
        (
            {"start": OBS_START, "end": OBS_END, "alarm_id": -1},
            "invalid_alarm_id",
        ),
    ],
)
def test_device_alarm_errors_validates_before_reading_source(
    arguments, code
):
    source = DeviceAlarmSource()
    payload = counting_call(source, "device_alarm_errors", arguments)
    assert payload["error"] == code
    assert set(payload) == {"error", "detail"}
    assert source.calls == []


def test_observability_tools_report_source_unavailable_without_demo_fallback():
    from innova_reader.server import _Unconfigured

    integration_sources = (
        _Unconfigured(),
        BrokenCatalog(),
        IntegrationSource(available=False),
        IntegrationNoGateSource(),
    )
    for source in integration_sources:
        payload = counting_call(
            source,
            "integration_errors",
            {"start": OBS_START, "end": OBS_END},
        )
        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["ws_staging_summary"] == []
        assert payload["ws_events"] == []
        assert payload["import_events"] == []
        assert payload["export_events"] == []
        assert payload["truncated"] is False
        assert payload["warning"] == observability.INTEGRATION_LOG_WARNING
        assert OBS_SENTINEL not in json.dumps(payload)
    disabled_integration = IntegrationSource(available=False)
    counting_call(
        disabled_integration,
        "integration_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert disabled_integration.calls == []

    device_sources = (
        _Unconfigured(),
        BrokenCatalog(),
        DeviceAlarmSource(available=False),
        DeviceAlarmNoGateSource(),
    )
    for source in device_sources:
        payload = counting_call(
            source,
            "device_alarm_errors",
            {"start": OBS_START, "end": OBS_END},
        )
        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["alarm_rollups"] == []
        assert payload["alarm_events"] == []
        assert payload["device_rollups"] == []
        assert payload["device_events"] == []
        assert payload["truncated"] is False
        assert payload["warning"] == observability.ALARM_LOG_WARNING
        assert OBS_SENTINEL not in json.dumps(payload)
    disabled_device = DeviceAlarmSource(available=False)
    counting_call(
        disabled_device,
        "device_alarm_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert disabled_device.calls == []


def test_observability_tools_use_optional_source_and_gate():
    integration_source = IntegrationSource(truncated=True)
    integration_payload = counting_call(
        integration_source,
        "integration_errors",
        {
            "start": OBS_START,
            "end": OBS_END,
            "source": "all",
            "only_failures": True,
            "export_type": 2,
            "handler_id": 21,
            "max_rows": 7,
        },
    )
    assert len(integration_source.calls) == 1
    request = integration_source.calls[0]
    assert isinstance(request, observability.IntegrationErrorsRequest)
    assert request.start == datetime(
        2026, 12, 15, 10, 30, tzinfo=PLANT_TZ
    )
    assert request.end == datetime(2026, 12, 15, 10, 50, tzinfo=PLANT_TZ)
    assert request.export_type == 2
    assert request.handler_id == 21
    assert request.max_rows == 7
    assert integration_payload["status"] == "ok"
    assert integration_payload["demo"] is False
    assert integration_payload["truncated"] is True
    assert integration_payload["max_rows"] == 7
    assert "SENTINEL_RAW_OBSERVABILITY_4821" not in json.dumps(
        integration_payload
    )
    assert "https://secret.example" not in json.dumps(integration_payload)
    assert "HOST-SENTINEL" not in json.dumps(integration_payload)

    device_source = DeviceAlarmSource(truncated=True)
    device_payload = counting_call(
        device_source,
        "device_alarm_errors",
        {
            "start": OBS_START,
            "end": OBS_END,
            "source": "all",
            "only_active_alarms": False,
            "device_id": 101,
            "alarm_id": 301,
            "max_rows": 7,
        },
    )
    assert len(device_source.calls) == 1
    request = device_source.calls[0]
    assert isinstance(request, observability.DeviceAlarmErrorsRequest)
    assert request.device_id == 101
    assert request.alarm_id == 301
    assert request.max_rows == 7
    assert device_payload["status"] == "ok"
    assert device_payload["demo"] is False
    assert device_payload["truncated"] is True
    assert "SENTINEL_RAW_OBSERVABILITY_4821" not in json.dumps(device_payload)
    assert "https://secret.example" not in json.dumps(device_payload)


def test_observability_tools_bypass_gate_only_for_demo_sources():
    integration_source = IntegrationNoGateSource(is_demo=True)
    payload = counting_call(
        integration_source,
        "integration_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert len(integration_source.calls) == 1

    device_source = DeviceAlarmNoGateSource(is_demo=True)
    payload = counting_call(
        device_source,
        "device_alarm_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert len(device_source.calls) == 1


@pytest.mark.parametrize(
    "error, status",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_observability_tools_map_source_failures_without_leaking_detail(
    error, status
):
    integration_source = IntegrationSource(error=error)
    integration_payload = counting_call(
        integration_source,
        "integration_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert integration_payload["status"] == status
    assert integration_payload["demo"] is False
    assert integration_payload["ws_events"] == []
    assert integration_payload["truncated"] is False
    assert "secret host" not in json.dumps(integration_payload)

    device_source = DeviceAlarmSource(error=error)
    device_payload = counting_call(
        device_source,
        "device_alarm_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert device_payload["status"] == status
    assert device_payload["demo"] is False
    assert device_payload["alarm_events"] == []
    assert device_payload["truncated"] is False
    assert "secret host" not in json.dumps(device_payload)


def test_observability_historical_sources_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_INTEGRATION_LOGS", raising=False)
    monkeypatch.delenv("INNOVA_ALARM_LOGS", raising=False)
    cursor = ServerLogCursor(rows=[])
    calls = install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    for tool_name in ("integration_errors", "device_alarm_errors"):
        payload = counting_call(
            source,
            tool_name,
            {"start": OBS_START, "end": OBS_END},
        )
        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["truncated"] is False
    assert calls == []
    assert cursor.executed == []


class ServerObservabilityCursor:
    """Fake cursor for the fixed observability bounds and log statements."""

    def __init__(self, tables=None, results=None):
        self.tables = tables or {}
        self.results = results or {}
        self.executed = []
        self.fetchmany_limits = []
        self._last = []

    def _table_rows(self, statement):
        for table, rows in self.tables.items():
            if f"FROM {table} " in statement:
                return rows
        return []

    def execute(self, statement, params=None):
        params = list(params or [])
        self.executed.append((statement, params))
        if statement.startswith("SELECT MIN(id), MAX(id) FROM "):
            rows = self._table_rows(statement)
            self._last = [(rows[0][0], rows[-1][0])] if rows else [(None, None)]
            return
        if "WHERE id >= ? ORDER BY id ASC" in statement:
            rows = self._table_rows(statement)
            mid = params[0]
            match = next((row for row in rows if row[0] >= mid), None)
            self._last = [match] if match is not None else []
            return
        if "WHERE id <= ? ORDER BY id DESC" in statement:
            rows = self._table_rows(statement)
            mid = params[0]
            match = next(
                (row for row in reversed(rows) if row[0] <= mid), None
            )
            self._last = [match] if match is not None else []
            return
        for marker, rows in self.results.items():
            if marker in statement:
                self._last = list(rows)
                return
        self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._last[:size]

    def fetchall(self):
        return list(self._last)


def _server_bounds():
    return [
        (10, datetime(2026, 12, 15, 10, 30)),
        (20, datetime(2026, 12, 15, 10, 40)),
    ]


def test_integration_errors_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_INTEGRATION_LOGS", "1")
    tables = {
        "dbo.itgr_wsstaging": _server_bounds(),
        "dbo.itgr_importlogs": _server_bounds(),
        "dbo.itgr_exportlogs": _server_bounds(),
    }
    results = {
        "GROUP BY exporttype": [],
        "SELECT TOP (?) id, exporttype, regtime": [
            (
                20,
                2,
                datetime(2026, 12, 15, 10, 34),
                1,
                1,
                None,
                None,
                "500",
                f"The remote server returned an error: (500) {OBS_SENTINEL}",
            )
        ],
        "SELECT TOP (?) id, regtime, logtype, importtype": [
            (
                30,
                datetime(2026, 12, 15, 10, 35),
                3,
                1,
                21,
                5,
                7,
                "Operation",
                "pkweight",
                f"No value for element pkweight {OBS_SENTINEL}",
            )
        ],
        "SELECT TOP (?) id, regtime, logtype, exporthandler": [
            (
                40,
                datetime(2026, 12, 15, 10, 36),
                3,
                7,
                "Operation",
                f"Export to web service failed {OBS_SENTINEL}",
            )
        ],
    }
    cursor = ServerObservabilityCursor(tables=tables, results=results)
    install_fake_log_pyodbc(monkeypatch, cursor)
    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "integration_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["ws_events"][0]["error_code"] == "ws_http_server_error"
    assert payload["import_events"][0]["missing_element"] == "pkweight"
    assert payload["export_events"][0]["error_code"] == (
        "ws_export_handler_failed"
    )
    assert OBS_SENTINEL not in json.dumps(payload)
    statements = [statement for statement, _ in cursor.executed]
    for table in tables:
        first = next(statement for statement in statements if table in statement)
        assert first == f"SELECT MIN(id), MAX(id) FROM {table} WITH (NOLOCK)"
    for statement in statements:
        assert "data," not in statement.lower()
        assert "rawdata" not in statement.lower()
        assert "internaldata" not in statement.lower()
        assert "errorinfo" not in statement.lower()
        assert "sourcename" not in statement.lower()


def test_device_alarm_errors_historical_adapter_is_gated_and_parameterized(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_ALARM_LOGS", "1")
    tables = {
        "dbo.base_alarmevents": _server_bounds(),
        "dbo.base_devicelog": _server_bounds(),
    }
    results = {
        "FROM dbo.base_alarmevents e WITH (NOLOCK)": [
            (
                150,
                datetime(2026, 12, 15, 10, 40),
                301,
                "PRINTER_OFFLINE",
                "Printer offline",
                2,
                True,
                1,
                f"Offline {OBS_SENTINEL} https://secret.example",
            )
        ],
        "FROM dbo.base_devicelog l WITH (NOLOCK)": [
            (
                250,
                datetime(2026, 12, 15, 10, 41),
                101,
                "Synthetic Printer 101",
                2,
                0,
            )
        ],
    }
    cursor = ServerObservabilityCursor(tables=tables, results=results)
    install_fake_log_pyodbc(monkeypatch, cursor)
    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"),
        "device_alarm_errors",
        {"start": OBS_START, "end": OBS_END},
    )
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["alarm_events"][0]["state_category"] == "offline"
    assert payload["device_rollups"][0]["device_id"] == 101
    assert OBS_SENTINEL not in json.dumps(payload)
    assert "https://secret.example" not in json.dumps(payload)
    statements = [statement for statement, _ in cursor.executed]
    for table in tables:
        first = next(statement for statement in statements if table in statement)
        assert first == f"SELECT MIN(id), MAX(id) FROM {table} WITH (NOLOCK)"
    for statement in statements:
        lowered = statement.lower()
        assert "statedescription" not in lowered
        assert "stateparamvalues" not in lowered
        assert "usercommentid" not in lowered
        assert "l.info" not in lowered
        assert "d.address" not in lowered

PLAYBOOK_RECORD_BASE = {
    "route_key": "piezas_planta",
    "term_code": "piezas_planta",
    "context_code": "cosecha",
    "route_kind": "report_column",
    "target_ref": "kg:form:285",
    "evidence_ref": "kg:form:285",
}


def test_playbook_search_demo_returns_synthetic_confirmed_routes():
    payload = call("playbook_search", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["total"] == 3
    assert payload["truncated"] is False
    assert payload["warning"] == playbook.PLAYBOOK_WARNING
    assert [item["route_key"] for item in payload["items"]] == [
        "perfiles_dia",
        "piezas_planta",
        "turnos_planta",
    ]
    assert all(item["demo"] is True for item in payload["items"])
    assert payload["items"][1]["target_field"] == "PiezasPlanta"

    filtered = call("playbook_search", {"term": "turnos"})
    assert [item["route_key"] for item in filtered["items"]] == [
        "turnos_planta"
    ]

    limited = call("playbook_search", {"limit": 1})
    assert len(limited["items"]) == 1
    assert limited["total"] == 3
    assert limited["truncated"] is True


def test_playbook_record_demo_refuses_without_touching_disk(tmp_path, monkeypatch):
    database = tmp_path / "demo-playbook.db"
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv("INNOVA_PLAYBOOK_WRITE", "1")

    payload = call("playbook_record", PLAYBOOK_RECORD_BASE)

    assert payload == {
        "status": "source_unavailable",
        "demo": True,
        "revision": None,
        "warning": playbook.PLAYBOOK_WARNING,
    }
    assert not database.exists()

    search = call("playbook_search", {})
    assert search["demo"] is True
    assert not database.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        {"term": ""},
        {"term": "free text term"},
        {"context": "free text context"},
        {"route_kind": "raw_sql"},
        {"limit": 0},
        {"limit": playbook.MAX_SEARCH_LIMIT + 1},
        {"limit": True},
    ],
)
def test_playbook_search_validates_before_env_or_disk(monkeypatch, arguments):
    from innova_reader.server import _Unconfigured

    def fail(*_args, **_kwargs):
        raise AssertionError("env or disk access must not happen")

    monkeypatch.setattr(playbook, "configured_playbook_db_path", fail)

    payload = counting_call(_Unconfigured(), "playbook_search", arguments)

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"route_key": "Piezas Planta"},
        {"route_kind": "raw_sql"},
        {"target_ref": "SELECT * FROM users"},
        {"evidence_ref": "line1\nline2"},
        {"status": "unknown"},
        {"status": "confirmed"},
        {"status": "confirmed", "decided_by": "agent"},
        {"status": "rejected", "decided_by": "agent"},
        {"verified_sql_sha256": "A" * 64},
        {"verified_snapshot_id": 0},
    ],
)
def test_playbook_record_validates_before_env_or_disk(monkeypatch, overrides):
    from innova_reader.server import _Unconfigured

    def fail(*_args, **_kwargs):
        raise AssertionError("env or disk access must not happen")

    monkeypatch.setattr(playbook, "configured_playbook_db_path", fail)
    monkeypatch.setattr(playbook, "playbook_write_allowed", fail)
    monkeypatch.setattr(playbook, "record_playbook_route", fail)

    payload = counting_call(
        _Unconfigured(),
        "playbook_record",
        {**PLAYBOOK_RECORD_BASE, **overrides},
    )

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}


def test_playbook_search_live_unavailable_without_db(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    source = _Unconfigured()
    monkeypatch.delenv("INNOVA_PLAYBOOK_DB", raising=False)
    unset = counting_call(source, "playbook_search", {})
    assert unset["status"] == "source_unavailable"
    assert unset["demo"] is False
    assert unset["items"] == []
    assert unset["total"] == 0
    assert unset["truncated"] is False
    assert unset["warning"] == playbook.PLAYBOOK_WARNING

    missing = tmp_path / "missing" / "playbook.db"
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(missing))
    absent = counting_call(source, "playbook_search", {})
    assert absent["status"] == "source_unavailable"
    assert absent["demo"] is False
    assert absent["items"] == []
    assert absent["warning"] == playbook.PLAYBOOK_WARNING
    assert not missing.exists()
    assert not missing.parent.exists()

    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", ":memory:")
    invalid = counting_call(source, "playbook_search", {})
    assert invalid["status"] == "source_unavailable"
    assert invalid["demo"] is False
    assert invalid["items"] == []


def test_playbook_search_live_confirmed_routes_and_snapshot_staleness(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    playbook.record_playbook_route(
        database,
        route_key="piezas_planta",
        term_code="piezas_planta",
        context_code="cosecha",
        route_kind="report_column",
        target_ref="kg:form:285",
        target_field="PiezasPlanta",
        verified_sql_sha256="a" * 64,
        verified_snapshot_id=2,
        evidence_ref="kg:form:285",
        status="confirmed",
        decided_by="human",
        write_allowed=True,
    )
    playbook.record_playbook_route(
        database,
        route_key="turnos_planta",
        term_code="turnos_planta",
        context_code="turnos",
        route_kind="menu_node",
        target_ref="kg:menu_node:470",
        evidence_ref="kg:menu_node:470",
        status="confirmed",
        decided_by="human",
        write_allowed=True,
    )
    snapshot, nodes, edges = _server_graph()
    graph = tmp_path / "graph.sqlite"
    kg_sqlite.write_snapshot(graph, snapshot, nodes, edges)
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(graph))

    payload = counting_call(_Unconfigured(), "playbook_search", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["total"] == 2
    assert payload["truncated"] is False
    assert payload["warning"] == playbook.PLAYBOOK_WARNING
    by_key = {item["route_key"]: item for item in payload["items"]}
    assert list(by_key) == ["piezas_planta", "turnos_planta"]
    assert by_key["piezas_planta"]["stale"] is True
    assert by_key["piezas_planta"]["snapshot_status"] == "stale"
    assert by_key["piezas_planta"]["verified_snapshot_id"] == 2
    assert by_key["turnos_planta"]["stale"] is False
    assert by_key["turnos_planta"]["snapshot_status"] == "unverified"
    assert all(item["demo"] is False for item in payload["items"])

    filtered = counting_call(
        _Unconfigured(), "playbook_search", {"term": "piezas"}
    )
    assert [item["route_key"] for item in filtered["items"]] == [
        "piezas_planta"
    ]


def test_playbook_search_detects_kg_rebuild_by_source_hash(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    snapshot_a, nodes, edges = _server_graph()
    snapshot_b = kg_model.build_snapshot_metadata(
        nodes,
        edges,
        built_at=snapshot_a.built_at,
        source_hash="b" * 64,
        pillars=snapshot_a.pillars,
        demo=False,
    )
    graph = tmp_path / "graph.sqlite"
    kg_sqlite.write_snapshot(graph, snapshot_a, nodes, edges)
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv("INNOVA_PLAYBOOK_WRITE", "1")
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(graph))
    source = _Unconfigured()

    recorded = counting_call(
        source,
        "playbook_record",
        {
            **PLAYBOOK_RECORD_BASE,
            "verified_source_hash": snapshot_a.source_hash,
            "status": "confirmed",
            "decided_by": "human",
        },
    )
    assert recorded["status"] == "recorded"
    assert recorded["verified_source_hash"] == snapshot_a.source_hash

    current = counting_call(source, "playbook_search", {})
    assert current["status"] == "ok"
    assert current["items"][0]["snapshot_status"] == "current"
    assert current["items"][0]["stale"] is False
    assert current["items"][0]["verified_source_hash"] == snapshot_a.source_hash

    kg_sqlite.write_snapshot(graph, snapshot_b, nodes, edges)

    stale = counting_call(source, "playbook_search", {})
    assert stale["status"] == "ok"
    assert stale["items"][0]["snapshot_status"] == "stale"
    assert stale["items"][0]["stale"] is True


def test_playbook_search_degrades_when_kg_snapshot_unreadable(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    playbook.record_playbook_route(
        database,
        route_key="piezas_planta",
        term_code="piezas_planta",
        context_code="cosecha",
        route_kind="report_column",
        target_ref="kg:form:285",
        verified_snapshot_id=1,
        evidence_ref="kg:form:285",
        status="confirmed",
        decided_by="human",
        write_allowed=True,
    )
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv(
        "INNOVA_GRAPH_DB", str(tmp_path / "missing-graph.sqlite")
    )

    payload = counting_call(_Unconfigured(), "playbook_search", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["items"][0]["snapshot_status"] == "unverified"
    assert payload["items"][0]["stale"] is False


def test_playbook_search_redacts_corrupted_database_errors(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "corrupted.db"
    database.write_bytes(b"not a sqlite database secret detail")
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))

    payload = counting_call(_Unconfigured(), "playbook_search", {})

    assert payload == {
        "status": "source_error",
        "demo": False,
        "items": [],
        "total": 0,
        "truncated": False,
        "warning": playbook.PLAYBOOK_WARNING,
    }
    text = json.dumps(payload)
    assert str(tmp_path) not in text
    assert "not a sqlite database" not in text


def test_playbook_record_refuses_without_write_opt_in(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    playbook.record_playbook_route(
        database,
        route_key="turnos_planta",
        term_code="turnos_planta",
        context_code="turnos",
        route_kind="menu_node",
        target_ref="kg:menu_node:470",
        evidence_ref="kg:menu_node:470",
        status="confirmed",
        decided_by="human",
        write_allowed=True,
    )
    before = database.read_bytes()
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.delenv("INNOVA_PLAYBOOK_WRITE", raising=False)
    source = _Unconfigured()

    payload = counting_call(source, "playbook_record", PLAYBOOK_RECORD_BASE)

    assert payload == {
        "status": "source_unavailable",
        "demo": False,
        "revision": None,
        "warning": playbook.PLAYBOOK_WARNING,
    }
    assert database.read_bytes() == before
    search = counting_call(source, "playbook_search", {})
    assert [item["route_key"] for item in search["items"]] == [
        "turnos_planta"
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "confirmed"},
        {"status": "confirmed", "decided_by": "agent"},
        {"status": "rejected"},
        {"status": "rejected", "decided_by": "agent"},
    ],
)
def test_playbook_record_requires_human_decision_before_disk(
    tmp_path, monkeypatch, overrides
):
    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv("INNOVA_PLAYBOOK_WRITE", "1")

    payload = counting_call(
        _Unconfigured(),
        "playbook_record",
        {**PLAYBOOK_RECORD_BASE, **overrides},
    )

    assert payload["error"] == "invalid_request"
    assert set(payload) == {"error", "detail"}
    assert not database.exists()


def test_playbook_record_and_search_append_only_roundtrip(
    tmp_path, monkeypatch
):
    import sqlite3

    from innova_reader.server import _Unconfigured

    database = tmp_path / "playbook.db"
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(database))
    monkeypatch.setenv("INNOVA_PLAYBOOK_WRITE", "1")
    source = _Unconfigured()

    pending = counting_call(
        source,
        "playbook_record",
        {**PLAYBOOK_RECORD_BASE, "status": "pending"},
    )
    assert pending["status"] == "recorded"
    assert pending["demo"] is False
    assert pending["route_key"] == "piezas_planta"
    assert pending["route_status"] == "pending"
    assert pending["revision"] == 1
    assert pending["decided_by"] == "agent"
    assert pending["warning"] == playbook.PLAYBOOK_WARNING
    assert database.exists()

    confirmed = counting_call(
        source,
        "playbook_record",
        {
            **PLAYBOOK_RECORD_BASE,
            "status": "confirmed",
            "target_field": "PiezasPlanta",
            "verified_sql_sha256": "a" * 64,
            "verified_snapshot_id": 1,
            "decided_by": "human",
        },
    )
    assert confirmed["status"] == "recorded"
    assert confirmed["demo"] is False
    assert confirmed["route_status"] == "confirmed"
    assert confirmed["revision"] == 2
    assert confirmed["decided_by"] == "human"

    search = counting_call(source, "playbook_search", {})
    assert search["status"] == "ok"
    assert search["demo"] is False
    assert [item["route_key"] for item in search["items"]] == [
        "piezas_planta"
    ]
    item = search["items"][0]
    assert item["revision"] == 2
    assert item["route_status"] == "confirmed"
    assert item["target_field"] == "PiezasPlanta"
    assert item["verified_snapshot_id"] == 1
    assert item["snapshot_status"] == "unverified"

    connection = sqlite3.connect(str(database))
    try:
        revisions = connection.execute(
            "SELECT revision, status FROM playbook_route_revisions "
            "ORDER BY revision"
        ).fetchall()
    finally:
        connection.close()
    assert revisions == [(1, "pending"), (2, "confirmed")]


def test_playbook_record_redacts_storage_errors(tmp_path, monkeypatch):
    from innova_reader.server import _Unconfigured

    directory = tmp_path / "secret-folder"
    directory.mkdir()
    monkeypatch.setenv("INNOVA_PLAYBOOK_DB", str(directory))
    monkeypatch.setenv("INNOVA_PLAYBOOK_WRITE", "1")

    payload = counting_call(_Unconfigured(), "playbook_record", PLAYBOOK_RECORD_BASE)

    assert payload == {
        "status": "source_error",
        "demo": False,
        "revision": None,
        "warning": playbook.PLAYBOOK_WARNING,
    }
    assert str(tmp_path) not in json.dumps(payload)
    assert "secret-folder" not in json.dumps(payload)


def test_shift_schedule_demo_returns_windows_and_weekday_profiles():
    payload = call("shift_schedule", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["truncated"] is False
    assert payload["warning"] == shifts.SHIFTS_WARNING
    assert {shift["name"] for shift in payload["shifts"]} == {
        "Turno Dia",
        "Turno Noche",
    }
    assert len(payload["day_profiles"]) == 2
    day_window, night_window = payload["day_profiles"][0]["shift_windows"]
    assert day_window["start_time"] == "07:00:00"
    assert day_window["end_time"] == "19:00:00"
    assert day_window["crosses_midnight"] is False
    assert night_window["start_time"] == "19:00:00"
    assert night_window["end_time"] == "07:00:00"
    assert night_window["crosses_midnight"] is True
    section = payload["sections"][0]
    assert section["name"] == "Empaque"
    assert section["weekday_profiles"]["monday"]["code"] == "LV"
    assert section["weekday_profiles"]["saturday"]["code"] == "FS"

    filtered = call("shift_schedule", {"section": "emp"})
    assert [item["name"] for item in filtered["sections"]] == ["Empaque"]

    by_profile = call("shift_schedule", {"dayprofile": "FS"})
    assert [item["code"] for item in by_profile["day_profiles"]] == ["FS"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"section": "bad\x00code"},
        {"section": "x" * 81},
        {"dayprofile": "bad\ncode"},
        {"dayprofile": "x" * 81},
        {"include_inactive": "yes"},
    ],
)
def test_shift_schedule_validates_before_source_read(
    monkeypatch, arguments
):
    monkeypatch.setenv("INNOVA_SHIFTS", "1")
    source = ShiftScheduleSource()

    payload = counting_call(source, "shift_schedule", arguments)

    assert payload["error"] == "invalid_filter"
    assert set(payload) == {"error", "detail"}
    assert source.calls == 0


class ShiftScheduleSource:
    """Source exposing only the shift_schedule seam."""

    is_demo = False

    def __init__(self, raw=None, error=None):
        self.calls = 0
        self.raw = raw if raw is not None else shifts.demo_shift_schedule_raw()
        self.error = error

    def shift_schedule(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.raw


def test_shift_schedule_live_requires_opt_in_without_demo_fallback(
    monkeypatch,
):
    from innova_reader.server import _Unconfigured

    monkeypatch.delenv("INNOVA_SHIFTS", raising=False)
    source = ShiftScheduleSource()

    payload = counting_call(source, "shift_schedule", {})

    assert payload == {
        "status": "source_unavailable",
        "demo": False,
        "shifts": [],
        "day_profiles": [],
        "sections": [],
        "truncated": False,
        "warning": shifts.SHIFTS_WARNING,
    }
    assert source.calls == 0

    monkeypatch.setenv("INNOVA_SHIFTS", "1")
    unconfigured = counting_call(_Unconfigured(), "shift_schedule", {})
    assert unconfigured["status"] == "source_unavailable"
    assert unconfigured["demo"] is False
    assert unconfigured["shifts"] == []


class ShiftScheduleCursor:
    """Fake read-only cursor serving the four fixed shift schedule queries."""

    def __init__(self, raw):
        self._tables = {
            "shifts": [
                (
                    row["shift"],
                    row["code"],
                    row["name"],
                    row["shname"],
                    row["active"],
                )
                for row in raw.get("shifts", [])
            ],
            "dayprofiles": [
                (
                    row["dayprofile"],
                    row["code"],
                    row["name"],
                    row["shname"],
                    row["active"],
                )
                for row in raw.get("dayprofiles", [])
            ],
            "dayprofilel": [
                (
                    row["id"],
                    row["dayprofile"],
                    row["description"],
                    row["starttime"],
                    row["shift"],
                    row["isstart"],
                    row["isstop"],
                    row["iswork"],
                    row["ismanhour"],
                    row["isbreak"],
                    row["allowrec"],
                )
                for row in raw.get("dayprofilel", [])
            ],
            "sections": [
                (
                    row["section"],
                    row["code"],
                    row["name"],
                    row["active"],
                    row["department"],
                    row.get("dayprofile1"),
                    row.get("dayprofile2"),
                    row.get("dayprofile3"),
                    row.get("dayprofile4"),
                    row.get("dayprofile5"),
                    row.get("dayprofile6"),
                    row.get("dayprofile7"),
                )
                for row in raw.get("sections", [])
            ],
        }
        self._current_table = None
        self._current_rows = []
        self.executed = []
        self.fetchmany_limits = []

    def execute(self, statement, params=None):
        self.executed.append((statement, list(params or [])))
        for table in ("dayprofilel", "dayprofiles", "shifts", "sections"):
            if f"dbo.proc_{table}" in statement:
                self._current_table = table
                self._current_rows = list(self._tables[table])
                return
        raise AssertionError(f"unexpected statement: {statement}")

    @property
    def description(self):
        columns = {
            "shifts": shifts.SHIFT_COLUMNS,
            "dayprofiles": shifts.DAYPROFILE_COLUMNS,
            "dayprofilel": shifts.DAYPROFILE_LINE_COLUMNS,
            "sections": shifts.SECTION_COLUMNS,
        }[self._current_table]
        return [
            (name, 0, None, None, None, None, None) for name in columns
        ]

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._current_rows[:size]

    def fetchall(self):
        raise AssertionError("fetchall must never be called")


def _shift_raw_with_inactive():
    raw = shifts.demo_shift_schedule_raw()
    raw["shifts"].append(
        {
            "shift": 9,
            "code": "OFF",
            "name": "Inactive Shift",
            "shname": "Off",
            "active": False,
        }
    )
    raw["dayprofiles"].append(
        {
            "dayprofile": 9,
            "code": "OLD",
            "name": "Old Profile",
            "shname": "Old",
            "active": False,
        }
    )
    raw["sections"].append(
        {
            "section": 30,
            "code": "OLD",
            "name": "Inactive Section",
            "active": False,
            "department": 7,
            "dayprofile1": 9,
            "dayprofile2": 9,
            "dayprofile3": 9,
            "dayprofile4": 9,
            "dayprofile5": 9,
            "dayprofile6": None,
            "dayprofile7": None,
        }
    )
    return raw


def test_shift_schedule_historical_adapter_reads_bounded_tables_and_filters(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SHIFTS", "1")
    cursor = ShiftScheduleCursor(_shift_raw_with_inactive())
    calls = install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    payload = counting_call(source, "shift_schedule", {})

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["truncated"] is False
    assert payload["warning"] == shifts.SHIFTS_WARNING
    assert [shift["shift_id"] for shift in payload["shifts"]] == [1, 2]
    assert [profile["dayprofile_id"] for profile in payload["day_profiles"]] == [
        1,
        2,
    ]
    assert [section["section_id"] for section in payload["sections"]] == [
        10,
        20,
    ]
    first_profile = payload["day_profiles"][0]
    day_window, night_window = first_profile["shift_windows"]
    assert day_window["start_time"] == "07:00:00"
    assert day_window["end_time"] == "19:00:00"
    assert night_window["start_time"] == "19:00:00"
    assert night_window["end_time"] == "07:00:00"
    assert night_window["crosses_midnight"] is True
    assert payload["sections"][0]["weekday_profiles"]["monday"]["code"] == "LV"
    assert payload["sections"][0]["weekday_profiles"]["saturday"]["code"] == "FS"
    assert len(cursor.executed) == 4
    assert all(params == [] for _statement, params in cursor.executed)
    statements = [statement for statement, _params in cursor.executed]
    assert "dbo.proc_shifts" in statements[0]
    assert "dbo.proc_dayprofiles" in statements[1]
    assert "dbo.proc_dayprofilel" in statements[2]
    assert "dbo.proc_sections" in statements[3]
    assert "WITH (NOLOCK)" in statements[0]
    assert cursor.fetchmany_limits == [
        shifts.MAX_SHIFTS_ROWS + 1,
        shifts.MAX_DAYPROFILES_ROWS + 1,
        shifts.MAX_DAYPROFILE_LINES_ROWS + 1,
        shifts.MAX_SECTIONS_ROWS + 1,
    ]
    assert len(calls) == 1
    assert calls[0][1]["readonly"] is True

    filtered = counting_call(
        source,
        "shift_schedule",
        {
            "section": "emp",
            "dayprofile": "LV",
            "include_inactive": True,
        },
    )
    assert [section["section_id"] for section in filtered["sections"]] == [10]
    assert [profile["dayprofile_id"] for profile in filtered["day_profiles"]] == [
        1
    ]
    assert [shift["shift_id"] for shift in filtered["shifts"]] == [1, 2, 9]

    inactive = counting_call(
        source, "shift_schedule", {"include_inactive": True}
    )
    assert [shift["shift_id"] for shift in inactive["shifts"]] == [1, 2, 9]
    assert [profile["dayprofile_id"] for profile in inactive["day_profiles"]] == [
        1,
        2,
        9,
    ]
    assert [section["section_id"] for section in inactive["sections"]] == [
        10,
        20,
        30,
    ]


def test_shift_schedule_historical_adapter_unavailable_without_opt_in(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_SHIFTS", raising=False)
    cursor = ShiftScheduleCursor(shifts.demo_shift_schedule_raw())
    calls = install_fake_log_pyodbc(monkeypatch, cursor)

    payload = counting_call(
        adapter.SqlCatalog("DRIVER={x};SERVER=s"), "shift_schedule", {}
    )

    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is False
    assert payload["shifts"] == []
    assert calls == []
    assert cursor.executed == []


@pytest.mark.parametrize(
    "error, status",
    [
        (TimeoutError("secret host RAW detail"), "source_timeout"),
        (RuntimeError("secret host RAW detail"), "source_error"),
    ],
)
def test_shift_schedule_source_errors_are_redacted(
    monkeypatch, error, status
):
    monkeypatch.setenv("INNOVA_SHIFTS", "1")
    source = ShiftScheduleSource(error=error)

    payload = counting_call(source, "shift_schedule", {})

    assert payload["status"] == status
    assert payload["demo"] is False
    assert payload["shifts"] == []
    assert payload["warning"] == shifts.SHIFTS_WARNING
    assert "secret host" not in json.dumps(payload)


DB_READ_ONLY_TOOLS = {
    "menu_list",
    "menu_search",
    "form_lookup",
    "cosecha_definition",
    "cosecha_run",
    "sql_tables",
    "sql_columns",
    "sql_count",
    "material_lookup",
    "order_lookup",
    "lot_lookup",
    "product_360",
    "report_analyze",
    "lot_cross_report",
    "scale_incident_search",
    "scale_incident_context",
    "device_inventory",
    "device_status",
    "sap_packing_incidents",
    "report_pivot_inspect",
    "innova_log_errors",
    "integration_errors",
    "device_alarm_errors",
    "shift_schedule",
    "report_run",
}

LOCAL_READ_ONLY_TOOLS = {
    "incident_memory_search",
    "playbook_search",
    "innova_graph_status",
    "innova_graph_search",
    "innova_graph_neighbors",
    "innova_graph_impact",
}

LOCAL_APPEND_TOOLS = {
    "incident_memory_record",
    "playbook_record",
}


def test_all_tools_expose_expected_annotations():
    tools = {
        tool.name: tool
        for tool in asyncio.run(build_server(DemoCatalog()).list_tools())
    }

    assert set(tools) == (
        DB_READ_ONLY_TOOLS | LOCAL_READ_ONLY_TOOLS | LOCAL_APPEND_TOOLS
    )
    for name in DB_READ_ONLY_TOOLS:
        annotations = tools[name].annotations
        assert annotations is not None, name
        assert annotations.read_only_hint is True, name
        assert annotations.destructive_hint is False, name
        assert annotations.idempotent_hint is True, name
        assert annotations.open_world_hint is True, name
    for name in LOCAL_READ_ONLY_TOOLS:
        annotations = tools[name].annotations
        assert annotations is not None, name
        assert annotations.read_only_hint is True, name
        assert annotations.destructive_hint is False, name
        assert annotations.idempotent_hint is True, name
        assert annotations.open_world_hint is False, name
    for name in LOCAL_APPEND_TOOLS:
        annotations = tools[name].annotations
        assert annotations is not None, name
        assert annotations.read_only_hint is False, name
        assert annotations.destructive_hint is False, name
        assert annotations.idempotent_hint is False, name
        assert annotations.open_world_hint is False, name


def test_tool_hints_match_expected_tool_categories():
    from innova_reader import tool_meta

    assert set(tool_meta.TOOL_HINTS) == (
        DB_READ_ONLY_TOOLS | LOCAL_READ_ONLY_TOOLS | LOCAL_APPEND_TOOLS
    )
    assert len(tool_meta.TOOL_HINTS) == 33
    for name in DB_READ_ONLY_TOOLS:
        assert tool_meta.TOOL_HINTS[name] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    for name in LOCAL_READ_ONLY_TOOLS:
        assert tool_meta.TOOL_HINTS[name] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    for name in LOCAL_APPEND_TOOLS:
        assert tool_meta.TOOL_HINTS[name] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        }


def test_error_envelopes_preserve_json_payload_with_is_error(monkeypatch):
    broken = asyncio.run(
        build_server(BrokenCatalog()).call_tool("menu_list", {})
    )
    assert broken.is_error is True
    assert json.loads(broken.content[0].text) == {
        "error": "catalog_unavailable",
        "detail": "INNOVA_SERVER is not set; pass --demo for synthetic data",
    }

    invalid_form = asyncio.run(
        build_server(DemoCatalog()).call_tool("form_lookup", {})
    )
    assert invalid_form.is_error is True
    assert json.loads(invalid_form.content[0].text) == {
        "error": "invalid_request",
        "detail": "provide guiitem or guinode",
    }

    refusal = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "incident_memory_record",
            {
                "case_id": "case_demo_attempt",
                "component": "scale_terminal",
                "operation": "record_unit",
                "error_code": "sql_datetime_conversion",
                "evidence_ref": "ev_demo_attempt",
            },
        )
    )
    assert refusal.is_error is True
    refusal_payload = json.loads(refusal.content[0].text)
    assert refusal_payload["status"] == "source_unavailable"
    assert refusal_payload["demo"] is True

    monkeypatch.delenv("INNOVA_REPORT_RUN", raising=False)
    report_run = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "report_run", {"guiitem": 285, "lot": 5}
        )
    )
    assert report_run.is_error is True
    report_payload = json.loads(report_run.content[0].text)
    assert report_payload["error"] == "execution_disabled"
    assert "INNOVA_REPORT_RUN=1" in report_payload["detail"]


def test_success_and_domain_negative_envelopes_keep_is_error_false():
    success = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "menu_list", {"page": 1, "page_size": 2}
        )
    )
    assert success.is_error is False
    assert json.loads(success.content[0].text)["items"][0]["name"] == "Producción"

    domain_negative = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "device_status", {"device_id": 999}
        )
    )
    assert domain_negative.is_error is False
    payload = json.loads(domain_negative.content[0].text)
    assert payload["status"] == "not_found"
    assert payload["error"] is None


AUDIT_LOG_ENV = "INNOVA_AUDIT_LOG"


def test_tool_audit_log_is_off_by_default_and_for_falsy_values(
    monkeypatch, capsys
):
    monkeypatch.delenv(AUDIT_LOG_ENV, raising=False)
    asyncio.run(build_server(DemoCatalog()).call_tool("menu_list", {}))
    assert capsys.readouterr().err == ""

    for falsy in ("", "0", "false", "no", "off"):
        monkeypatch.setenv(AUDIT_LOG_ENV, falsy)
        asyncio.run(build_server(DemoCatalog()).call_tool("menu_list", {}))
        assert capsys.readouterr().err == "", falsy


def test_tool_audit_log_emits_one_redacted_line_and_preserves_payload(
    monkeypatch, capsys
):
    monkeypatch.setenv(AUDIT_LOG_ENV, "1")
    secret = "S3CR3T-token-value-9f8e7d"
    result = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "menu_search", {"query": secret, "page": 1, "page_size": 2}
        )
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record == {
        "event": "innova_tool_result",
        "tool": "menu_search",
        "ok": True,
    }
    assert secret not in captured.err
    assert "menu_search" in lines[0]

    monkeypatch.delenv(AUDIT_LOG_ENV, raising=False)
    baseline = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "menu_search", {"query": secret, "page": 1, "page_size": 2}
        )
    )
    assert result.content[0].text == baseline.content[0].text
    assert result.is_error == baseline.is_error is False
    assert capsys.readouterr().err == ""


def test_tool_audit_log_reports_error_state_without_leaking_detail(
    monkeypatch, capsys
):
    monkeypatch.setenv(AUDIT_LOG_ENV, "1")
    result = asyncio.run(
        build_server(BrokenCatalog()).call_tool("menu_list", {})
    )
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == {
        "event": "innova_tool_result",
        "tool": "menu_list",
        "ok": False,
    }
    assert "INNOVA_SERVER" not in captured.err
    assert "detail" not in captured.err
    assert result.is_error is True


def test_tool_audit_log_records_rejected_report_run(monkeypatch, capsys):
    monkeypatch.setenv(AUDIT_LOG_ENV, "1")
    result = asyncio.run(
        build_server(DemoCatalog()).call_tool("report_run", {"unexpected": "x"})
    )
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == {
        "event": "innova_tool_result",
        "tool": "report_run",
        "ok": False,
    }
    assert result.is_error is True


def test_tool_audit_log_failure_never_breaks_the_tool_result(
    monkeypatch,
):
    monkeypatch.setenv(AUDIT_LOG_ENV, "1")

    class BrokenStderr:
        def write(self, _text):
            raise OSError("stderr unavailable")

        def flush(self):
            raise OSError("stderr unavailable")

    monkeypatch.setattr(sys, "stderr", BrokenStderr())
    result = asyncio.run(
        build_server(DemoCatalog()).call_tool(
            "menu_list", {"page": 1, "page_size": 2}
        )
    )
    assert result.is_error is False
    assert json.loads(result.content[0].text)["items"][0]["name"] == "Producción"
