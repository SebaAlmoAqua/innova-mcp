import html
import json

from innova_reader import catalog
from innova_reader.demo import demo_nodes


def payload(inner: str, layers: int = 1) -> str:
    text = f'<XtraSerializer version="1.0"><property name="Root">{inner}</property></XtraSerializer>'
    for _ in range(layers):
        text = html.escape(text, quote=False)
    return f"<GridLayout><GridLayout>{text}</GridLayout></GridLayout>"


def test_layout_reads_field_name_and_cell_format():
    layout = catalog.parse_layout(
        payload(
            '<property name="Item13"><property name="FieldName">NRO_ORDEN</property>'
            '<property name="CellFormat"><property name="FormatString">d</property>'
            "</property></property>"
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("Item13", "NRO_ORDEN", "d")
    ]


def test_layout_survives_double_escaping_and_skips_controls_without_field():
    layout = catalog.parse_layout(
        payload(
            '<property name="Band1"><property name="Text">Totales</property></property>'
            '<property name="Item7"><property name="CellFormat">'
            '<property name="FormatString">n2</property></property>'
            '<property name="FieldName">PESO_NETO</property></property>',
            layers=2,
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("Item7", "PESO_NETO", "n2")
    ]


def test_embedded_sql_is_detected_but_never_returned():
    sql = "SELECT COD_CLIENTE FROM CLIENTES WHERE ACTIVO = 1"
    layout = catalog.parse_layout(
        payload(
            '<property name="Item12"><property name="FieldName">COD_CLIENTE</property></property>'
            f'<property name="Sql">{sql}</property>'
        )
    )

    assert layout.sql_detected is True
    assert layout.sql_length == len(sql)
    assert [field.field for field in layout.fields] == ["COD_CLIENTE"]
    assert "SELECT" not in json.dumps([field.field for field in layout.fields])


def test_form_view_only_reports_sql_presence():
    form = catalog.form_view(demo_nodes(), 9010)

    assert form["sql_detected"] is True
    assert form["sql_length"] > 0
    assert "SELECT" not in json.dumps(form)


def test_empty_payload_has_no_fields():
    assert catalog.parse_layout(None).fields == ()
    assert catalog.parse_layout("   ").fields == ()

def real_payload(items: str, sql: str | None = None) -> str:
    """Build the payload shape the live catalog actually stores."""
    serializer = (
        f'<XtraSerializer version="1.0"><property name="Root">{items}</property></XtraSerializer>'
    )
    inner = html.escape(serializer, quote=False)
    sql_element = f"<Sql>{html.escape(sql, quote=False)}</Sql>" if sql else ""
    return (
        "<DataRoot><Setup>"
        f"{sql_element}"
        f"<GridLayout><GridLayout>{inner}</GridLayout></GridLayout>"
        "</Setup></DataRoot>"
    )


def test_layout_reads_real_setup_wrapper_and_direct_sql_element():
    sql = "Select material, peso From lotes"
    layout = catalog.parse_layout(
        real_payload(
            '<property name="Item13"><property name="FieldName">material</property>'
            '<property name="CellFormat"><property name="FormatString">d</property>'
            "</property></property>",
            sql=sql,
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("Item13", "material", "d")
    ]
    assert layout.sql_detected is True
    assert layout.sql_length == len(sql)


def test_layout_keeps_each_controls_nested_format_with_its_field():
    layout = catalog.parse_layout(
        real_payload(
            '<property name="Item13"><property name="CellFormat">'
            '<property name="FormatString">d</property></property>'
            '<property name="FieldName">material</property></property>'
            '<property name="Item21"><property name="FieldName">peso</property>'
            '<property name="CellFormat"><property name="FormatString">n2</property>'
            "</property></property>"
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("Item13", "material", "d"),
        ("Item21", "peso", "n2"),
    ]


def test_layout_supports_direct_field_name_elements():
    layout = catalog.parse_layout(
        real_payload(
            "<Item7><FieldName>material</FieldName>"
            "<CellFormat><FormatString>d</FormatString></CellFormat></Item7>"
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("Item7", "material", "d")
    ]


def test_real_payload_never_leaks_the_statement_into_fields():
    sql = "Select secreto From lotes"
    layout = catalog.parse_layout(
        real_payload(
            '<property name="Item13"><property name="FieldName">material</property></property>',
            sql=sql,
        )
    )

    assert layout.sql_detected is True
    assert "Select" not in json.dumps(
        [[field.control, field.field, field.format] for field in layout.fields]
    )


def test_malformed_payload_yields_no_fields():
    assert catalog.parse_layout("<DataRoot><Setup><GridLayout").fields == ()


def test_nested_control_format_does_not_bleed_into_parent_control():
    layout = catalog.parse_layout(
        real_payload(
            '<property name="ItemOuter"><property name="FieldName">TOTAL</property>'
            '<property name="ItemInner"><property name="FieldName">NRO</property>'
            '<property name="CellFormat"><property name="FormatString">d</property>'
            "</property></property></property>"
        )
    )

    assert [(field.control, field.field, field.format) for field in layout.fields] == [
        ("ItemOuter", "TOTAL", None),
        ("ItemInner", "NRO", "d"),
    ]
