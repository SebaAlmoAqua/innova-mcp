import asyncio
import hashlib
import html
import json
from dataclasses import replace

import pytest

from innova_reader import catalog, cosecha, sql_catalog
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
