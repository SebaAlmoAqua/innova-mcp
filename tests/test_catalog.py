import html
from dataclasses import replace

from innova_reader import catalog
from innova_reader.catalog import MENU_GUI, Node
from innova_reader.demo import DemoCatalog, demo_nodes


def test_menu_page_reports_total_and_ancestry():
    page = catalog.menu_page(demo_nodes(), page=1, page_size=4)

    assert page["total"] == 12
    assert [item["name"] for item in page["items"]] == [
        "Producción",
        "Órdenes de Producción",
        "Registro de Captura",
        "Informes",
    ]
    orders = page["items"][1]
    assert orders["depth"] == 1
    assert orders["path"] == ["Producción", "Órdenes de Producción"]
    assert orders["gui"] == 1
    assert orders["guiitem"] == 463
    assert page["has_more"] is True


def test_menu_page_second_page_and_input_clamping():
    page = catalog.menu_page(demo_nodes(), page=2, page_size=4)

    assert page["page"] == 2
    assert page["items"][0]["name"] == "Producción por período"

    clamped = catalog.menu_page(demo_nodes(), page=0, page_size=10_000)
    assert clamped["page"] == 1
    assert clamped["page_size"] == 200
    assert clamped["has_more"] is False


def test_inactive_nodes_are_never_listed():
    names = [
        item["name"]
        for page in (1, 2, 3)
        for item in catalog.menu_page(demo_nodes(), page, 200)["items"]
    ]
    assert "Editor heredado" not in names
    assert len(names) == 12


def test_menu_excludes_rows_outside_the_menu_category():
    names = [
        item["name"]
        for page in (1, 2, 3)
        for item in catalog.menu_page(demo_nodes(), page, 200)["items"]
    ]

    assert "Lote 900" not in names
    assert catalog.menu_search(demo_nodes(), "")["total"] == 12


def test_nested_menu_keeps_its_ancestor_path():
    entries = catalog.menu_page(demo_nodes(), 1, 200)["items"]
    guides = next(item for item in entries if item["guinode"] == 493)

    assert guides["path"] == ["Informes", "Guías de Despacho"]
    assert guides["depth"] == 1
    assert guides["guiitem"] == 285


def test_search_matches_display_name_and_form_class():
    by_name = catalog.menu_search(demo_nodes(), "producción")
    assert [item["guinode"] for item in by_name["items"]] == [100, 751, 800]

    narrow = catalog.menu_search(demo_nodes(), "órdenes")
    assert [item["guinode"] for item in narrow["items"]] == [751]

    by_form = catalog.menu_search(demo_nodes(), "TFrmPrinters")
    assert [item["guinode"] for item in by_form["items"]] == [820]
    assert by_form["items"][0]["path"] == ["Configuración", "Impresoras"]

    assert catalog.menu_search(demo_nodes(), "")["total"] == 12


def test_form_lookup_resolves_shared_guiitem_751_and_800():
    form = catalog.form_view(demo_nodes(), 463)

    assert form["guiitem"] == 463
    assert form["nodes"] == [751, 800]
    assert form["forms"] == ["TFrmProductionOrders"]
    assert {field["field"]: field["format"] for field in form["fields"]} == {
        "NRO_ORDEN": "d",
        "FECHA": None,
        "PESO_NETO": "n2",
    }


def test_form_lookup_keeps_an_unrelated_guiitem_separate():
    unrelated = catalog.form_view(demo_nodes(), 285)

    assert unrelated["nodes"] == [493]
    assert [field["field"] for field in unrelated["fields"]] == ["GUIA"]
    assert 493 not in catalog.form_view(demo_nodes(), 463)["nodes"]


def test_folders_without_a_guiitem_never_match_a_lookup():
    assert [node for node in demo_nodes() if node.guiitem is None]

    assert catalog.form_view(demo_nodes(), None)["nodes"] == []


def test_form_lookup_rejects_unknown_form():
    form = catalog.form_view(demo_nodes(), 999)

    assert form["nodes"] == []
    assert form["fields"] == []
    assert form["name"] is None


def test_form_view_includes_inactive_and_other_gui_references_with_flags():
    nodes = (
        catalog.Node(100, None, catalog.MENU_GUI, 10, True, "Produccion"),
        catalog.Node(
            751, 100, catalog.MENU_GUI, 10, True, "Ordenes", 463, "TFrmOrders", None
        ),
        catalog.Node(
            179, 100, catalog.MENU_GUI, 20, False, "Heredadas", 463, "TFrmOrders", None
        ),
        catalog.Node(900, None, 7, 30, True, "Lote", 463, "TFrmLotRecord", None),
    )

    form = catalog.form_view(nodes, 463)

    assert set(form["nodes"]) == {751, 179, 900}
    references = {item["guinode"]: item for item in form["references"]}
    assert references[751]["active"] is True
    assert references[751]["gui"] == 1
    assert references[179]["active"] is False
    assert references[179]["gui"] == 1
    assert references[900]["active"] is True
    assert references[900]["gui"] == 7
    listed = catalog.menu_page(nodes, 1, 200)["items"]
    assert [item["guinode"] for item in listed] == [100, 751]


def test_cycle_paths_are_deterministic_regardless_of_input_order():
    first = catalog.Node(1, 2, catalog.MENU_GUI, 10, True, "A")
    second = catalog.Node(2, 1, catalog.MENU_GUI, 20, True, "B")

    forward = catalog.menu_page((first, second), 1, 10)["items"]
    backward = catalog.menu_page((second, first), 1, 10)["items"]

    expected = [(1, ["A"]), (2, ["A", "B"])]
    assert [(item["guinode"], item["path"]) for item in forward] == [
        (item["guinode"], item["path"]) for item in backward
    ]
    assert [(item["guinode"], item["path"]) for item in forward] == expected


SQL_XML = "<DataRoot><Sql>SELECT 1</Sql></DataRoot>"
PLAIN_XML = "<DataRoot/>"


def _parity_nodes():
    return (
        Node(1, None, MENU_GUI, 10, True, "Root"),
        Node(2, 1, MENU_GUI, 10, True, "Alpha", 101, "TFrmAlpha", SQL_XML),
        Node(3, 1, MENU_GUI, 20, True, "Beta", 202, "TFrmBeta", PLAIN_XML),
        Node(4, 1, MENU_GUI, 30, True, "Shared Alpha", 101, "TFrmAlpha", SQL_XML),
        Node(5, 1, MENU_GUI, 40, True, "Folder Only"),
        Node(6, 1, MENU_GUI, 50, False, "Inactive", 303, "TFrmInactive", PLAIN_XML),
    )


def _two_stage(nodes):
    index = tuple(replace(node, xmldata=None) for node in nodes)
    payloads = {}
    for node in nodes:
        if node.guiitem is not None:
            payloads.setdefault(node.guiitem, node.xmldata)

    def loader(guiitems):
        return {item: payloads[item] for item in guiitems if item in payloads}

    return index, loader


def test_two_stage_menu_page_matches_single_stage_exactly():
    nodes = _parity_nodes()
    index, loader = _two_stage(nodes)

    for page, size in ((1, 2), (2, 2), (1, 4), (3, 2), (1, 200)):
        assert catalog.menu_page(
            index, page, size, xml_loader=loader
        ) == catalog.menu_page(nodes, page, size)

    for query in ("", "alpha", "TFrmBeta", "folder", "missing"):
        for page, size in ((1, 2), (1, 200)):
            assert catalog.menu_search(
                index, query, page, size, xml_loader=loader
            ) == catalog.menu_search(nodes, query, page, size)


def test_two_stage_menu_page_loads_only_visible_unique_guiitems():
    nodes = _parity_nodes()
    index, _ = _two_stage(nodes)
    calls = []

    def loader(guiitems):
        calls.append(tuple(guiitems))
        return {}

    first = catalog.menu_page(index, 1, 2, xml_loader=loader)
    assert [item["guinode"] for item in first["items"]] == [1, 2]
    assert calls == [(101,)]

    calls.clear()
    catalog.menu_page(index, 2, 2, xml_loader=loader)
    assert calls == [(202, 101)]

    calls.clear()
    catalog.menu_page(index, 1, 4, xml_loader=loader)
    assert calls == [(101, 202)]


def test_two_stage_menu_page_skips_loader_for_empty_or_folder_only_pages():
    nodes = _parity_nodes()
    index, _ = _two_stage(nodes)
    calls = []

    def loader(guiitems):
        calls.append(tuple(guiitems))
        return {}

    catalog.menu_page(index, 1, 1, xml_loader=loader)
    catalog.menu_page(index, 5, 2, xml_loader=loader)
    catalog.menu_page((), 1, 10, xml_loader=loader)
    folder_only = (Node(9, None, MENU_GUI, 10, True, "Solo carpeta"),)
    catalog.menu_page(folder_only, 1, 10, xml_loader=loader)
    catalog.menu_search(index, "Folder", 1, 10, xml_loader=loader)
    catalog.menu_search(index, "missing", 1, 10, xml_loader=loader)

    assert calls == []


def test_two_stage_menu_page_hydrates_visible_entries_from_loader():
    index = (
        Node(2, None, MENU_GUI, 10, True, "Alpha", 101, "TFrmAlpha", None),
    )

    page = catalog.menu_page(
        index, 1, 10, xml_loader=lambda _items: {101: SQL_XML}
    )

    assert page["items"][0]["sql_detected"] is True
    assert page["items"][0]["form"] == "TFrmAlpha"


def test_demo_catalog_two_stage_reads_match_single_stage_menu():
    demo = DemoCatalog()

    for page, size in ((1, 4), (2, 4), (3, 4)):
        assert catalog.menu_page(
            demo.menu_index(), page, size, xml_loader=demo.item_xml
        ) == catalog.menu_page(demo.menu(), page, size)

    for query in ("", "producción", "Impresoras", "TFrmCosecha"):
        assert catalog.menu_search(
            demo.menu_index(), query, 1, 200, xml_loader=demo.item_xml
        ) == catalog.menu_search(demo.menu(), query, 1, 200)


def test_demo_catalog_menu_index_omits_xml_and_item_xml_prefers_sql_payload():
    nodes = (
        Node(1, None, MENU_GUI, 10, True, "Root"),
        Node(
            2, 1, MENU_GUI, 10, True, "Shared Empty", 463, "TFrmOrders", None
        ),
        Node(
            3, 1, MENU_GUI, 20, True, "Shared Plain", 463, "TFrmOrders", PLAIN_XML
        ),
        Node(
            4, 1, MENU_GUI, 30, True, "Shared Sql", 463, "TFrmOrders", SQL_XML
        ),
        Node(5, 1, MENU_GUI, 40, True, "Other", 285, "TFrmOther", PLAIN_XML),
    )
    demo = DemoCatalog(nodes)

    index = demo.menu_index()
    assert all(node.xmldata is None for node in index)
    assert [node.guinode for node in index] == [1, 2, 3, 4, 5]

    assert demo.item_xml([463, 285, 463]) == {463: SQL_XML, 285: PLAIN_XML}
    assert demo.item_xml([]) == {}


DOCTYPE_PAYLOAD = (
    '<!DOCTYPE DataRoot [<!ENTITY field "NRO">]>'
    "<DataRoot><GridLayout><Item1><FieldName>&field;</FieldName></Item1>"
    "</GridLayout><Sql>SELECT 1</Sql></DataRoot>"
)
ENTITY_DECLARATION_PAYLOAD = (
    '<!ENTITY field "NRO">'
    "<DataRoot><GridLayout><Item1><FieldName>NRO</FieldName></Item1>"
    "</GridLayout><Sql>SELECT 1</Sql></DataRoot>"
)


def test_parse_layout_rejects_doctype_and_entity_declarations():
    for payload in (
        DOCTYPE_PAYLOAD,
        html.escape(DOCTYPE_PAYLOAD),
        ENTITY_DECLARATION_PAYLOAD,
        html.escape(ENTITY_DECLARATION_PAYLOAD),
        DOCTYPE_PAYLOAD.replace("<!DOCTYPE", "<!doctype"),
    ):
        layout = catalog.parse_layout(payload)

        assert layout == catalog.ReportLayout()


def test_parse_layout_keeps_parsing_escaped_and_nested_xml():
    item = (
        "<Item1><FieldName>NRO</FieldName>"
        "<CellFormat><FormatString>d</FormatString></CellFormat></Item1>"
    )
    plain = (
        "<DataRoot><GridLayout>"
        + item
        + "</GridLayout><Sql>SELECT 1</Sql></DataRoot>"
    )
    escaped = (
        "<DataRoot><GridLayout>"
        + html.escape(item)
        + "</GridLayout><Sql>SELECT 1</Sql></DataRoot>"
    )
    expected = catalog.ReportLayout(
        fields=(catalog.ReportField(control="Item1", field="NRO", format="d"),),
        sql_detected=True,
        sql_length=8,
    )

    assert catalog.parse_layout(plain) == expected
    assert catalog.parse_layout(escaped) == expected
