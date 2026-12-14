from innova_reader import catalog
from innova_reader.demo import demo_nodes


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
