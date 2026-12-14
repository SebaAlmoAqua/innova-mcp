import asyncio
import hashlib
import html
import json

from innova_reader import catalog, cosecha
from innova_reader.adapter import CatalogUnavailable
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
    }
    assert set(tools["cosecha_definition"].input_schema["properties"]) == {
        "include_sql"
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

    def __init__(self, payload=None):
        self.menu_calls = 0
        self.form_calls = []
        self.payload = synthetic_payload() if payload is None else payload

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
