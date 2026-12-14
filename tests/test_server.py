import asyncio
import json

from innova_reader.adapter import CatalogUnavailable
from innova_reader.demo import DemoCatalog, demo_nodes
from innova_reader.server import build_server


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
    tools = {tool.name for tool in asyncio.run(build_server(DemoCatalog()).list_tools())}

    assert tools == {"menu_list", "menu_search", "form_lookup"}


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


def test_demo_catalog_accepts_a_truly_empty_node_tuple():
    empty = DemoCatalog(())

    menu = counting_call(empty, "menu_list", {})
    form = counting_call(empty, "form_lookup", {"guiitem": 463})

    assert menu["total"] == 0
    assert menu["items"] == []
    assert form["nodes"] == []
    assert form["fields"] == []
