import json
import sys
import types
from datetime import datetime
from decimal import Decimal

import pytest

from innova_reader import adapter
from innova_reader.adapter import CatalogUnavailable, SqlCatalog
from innova_reader.product_360 import validate_product_360_request

MATERIAL_COLUMNS = (
    "material",
    "code",
    "name",
    "shname",
    "extcode",
    "active",
    "systemtype",
    "materialtype",
    "materialtype_name",
    "bom",
    "bom_code",
    "bom_name",
    "pkweight",
    "pieceweight",
    "packsize",
    "stacksize",
    "palletpsize",
    "palletssize",
    "pklength",
    "pkwidth",
    "pkheight",
    "barcode",
    "itlabels",
    "pklabels",
    "stlabels",
    "palabels",
    "expire1",
    "expire2",
    "expire3",
    "modified",
    "itcontentspecs",
    "pkcontentspecs",
    "itlayout",
    "itlayout2",
    "itlayout3",
    "itlayout4",
    "itlayout5",
    "itlayout6",
    "itlayout7",
    "itlayout8",
    "pklayout",
    "pklayout2",
    "pklayout3",
    "pklayout4",
    "pklayout5",
    "pklayout6",
    "pklayout7",
    "pklayout8",
    "stlayout",
    "palayout",
)
SAP_COLUMNS = MATERIAL_COLUMNS + (
    "custom_sapdescription1",
    "customer_extcode",
)
PACKAGING_COLUMNS = (
    "parent",
    "sequence",
    "packaging",
    "code",
    "name",
    "count",
    "custom_pkweight",
    "custom_istare",
    "pkweight",
)
OVERRIDE_COLUMNS = (
    "id",
    "material",
    "customer",
    "customer_code",
    "customer_name",
    "name",
    "active",
    "bom",
    "custom_sapdescription1",
    "itcontentspecs",
    "pkcontentspecs",
    "itlayout",
    "itlayout2",
    "itlayout3",
    "itlayout4",
    "itlayout5",
    "itlayout6",
    "itlayout7",
    "itlayout8",
    "pklayout",
    "pklayout2",
    "pklayout3",
    "pklayout4",
    "pklayout5",
    "pklayout6",
    "pklayout7",
    "pklayout8",
    "stlayout",
    "palayout",
)
SPEC_COLUMNS = (
    "contentspec",
    "code",
    "name",
    "active",
    "nominalmin",
    "nominalmax",
    "nominalfix",
    "nomunit",
    "cntmin",
    "cntmax",
    "tare",
)
LAYOUT_COLUMNS = ("layout", "code", "name", "active", "mediatype")


def row_for(columns, defaults=None, **overrides):
    values = {name: None for name in columns}
    if defaults:
        values.update(defaults)
    values.update(overrides)
    return tuple(values[name] for name in columns)


def material_row(
    material=9001,
    code="SYN-RAW-001",
    active=1,
    itcontentspecs=501,
    pkcontentspecs=502,
    itlayout=601,
    pklayout=602,
    *,
    extcode="EXT-RAW-001",
):
    return row_for(
        MATERIAL_COLUMNS,
        {
            "material": material,
            "code": code,
            "name": "Frozen fillet block",
            "shname": "Fillet block",
            "extcode": extcode,
            "active": active,
            "systemtype": 1,
            "materialtype": 1,
            "materialtype_name": "Raw material",
            "bom": 9100,
            "bom_code": "BOM-9100",
            "bom_name": "Synthetic filleting BOM",
            "pkweight": Decimal("25.50"),
            "pieceweight": Decimal("5.25"),
            "packsize": 6,
            "stacksize": 5,
            "palletpsize": 30,
            "palletssize": 4,
            "pklength": Decimal("60.0"),
            "pkwidth": Decimal("40.0"),
            "pkheight": Decimal("30.0"),
            "barcode": "SYN0009001",
            "itlabels": 1,
            "pklabels": 1,
            "stlabels": 1,
            "palabels": 1,
            "expire1": 30,
            "expire2": 60,
            "expire3": 90,
            "modified": datetime(2026, 1, 10, 8, 0, 0),
            "itcontentspecs": itcontentspecs,
            "pkcontentspecs": pkcontentspecs,
            "itlayout": itlayout,
            "pklayout": pklayout,
        },
    )


def sap_row(material=9001, code="SYN-RAW-001", **extra):
    return material_row(material=material, code=code) + (
        extra.get("custom_sapdescription1"),
        extra.get("customer_extcode"),
    )


def packaging_row(sequence=1, parent=9001):
    return row_for(
        PACKAGING_COLUMNS,
        {
            "parent": parent,
            "sequence": sequence,
            "packaging": 9003,
            "code": "SYN-PACK-001",
            "name": "Synthetic carton 10 kg",
            "count": Decimal("2.0"),
            "custom_pkweight": None,
            "custom_istare": None,
            "pkweight": Decimal("0.5"),
        },
    )


def override_row(**overrides):
    defaults = {
        "id": 7,
        "material": 9001,
        "customer": 77,
        "customer_code": "CUST-77",
        "customer_name": "Synthetic customer",
        "name": "Customer product",
        "active": 1,
        "bom": 9100,
        "custom_sapdescription1": "1411173",
        "itcontentspecs": 503,
        "pkcontentspecs": None,
        "itlayout": 603,
    }
    defaults.update(overrides)
    return row_for(OVERRIDE_COLUMNS, defaults)


def spec_row(contentspec=501):
    return row_for(
        SPEC_COLUMNS,
        {
            "contentspec": contentspec,
            "code": f"SPEC-{contentspec}",
            "name": f"Content spec {contentspec}",
            "active": 1,
            "nominalmin": Decimal("9.5"),
            "nominalmax": Decimal("10.5"),
            "nominalfix": None,
            "nomunit": "kg",
            "cntmin": 1,
            "cntmax": 20,
            "tare": Decimal("0.05"),
        },
    )


def layout_row(layout=601):
    return row_for(
        LAYOUT_COLUMNS,
        {
            "layout": layout,
            "code": f"LAY-{layout}",
            "name": f"Layout {layout}",
            "active": 1,
            "mediatype": 1,
        },
    )


class BoundedFakeCursor:
    def __init__(self, handlers):
        self.handlers = list(handlers)
        self.executed = []
        self.fetch_sizes = []
        self.fetchall_called = False
        self.description = None
        self._rows = []

    def execute(self, statement, params=None):
        self.executed.append(
            (statement, list(params) if params is not None else [])
        )
        for needle, handler in self.handlers:
            if needle in statement:
                columns, rows = handler(statement, params)
                self.description = [(name,) for name in columns]
                self._rows = list(rows)
                return
        raise AssertionError(f"unexpected SQL executed: {statement}")

    def fetchmany(self, size):
        self.fetch_sizes.append(size)
        return self._rows[:size]

    def fetchall(self):
        self.fetchall_called = True
        raise AssertionError("fetchall forbidden")

    def fetchone(self):
        raise AssertionError("fetchone forbidden")


class BoundedFakeConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.timeout = None
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self):
        return self.cursor_instance


def install_product_pyodbc(monkeypatch, handlers, connect_error=None):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    connection = BoundedFakeConnection(BoundedFakeCursor(handlers))
    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if connect_error is not None:
            raise module.Error(connect_error)
        connection.kwargs = kwargs
        return connection

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return connection, calls


def static_handler(columns, rows):
    def handler(_statement, _params):
        return columns, rows

    return handler


def test_product_360_uses_bounded_cursor_and_reports_row_limit(monkeypatch):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        (
            "FROM dbo.proc_packagingl",
            static_handler(
                PACKAGING_COLUMNS,
                [packaging_row(1), packaging_row(2), packaging_row(3)],
            ),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    connection, calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=True,
        include_content_specs=False,
        include_layouts=False,
        max_children=2,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert adapter.PRODUCT_360_QUERY_TIMEOUT == 3
    assert connection.timeout == 3
    assert calls[0][1] == {
        "readonly": True,
        "timeout": adapter.CONNECTION_TIMEOUT,
    }
    cursor = connection.cursor_instance
    assert cursor.fetchall_called is False
    assert 3 in cursor.fetch_sizes
    assert len(cursor.executed) == 3
    for statement, _params in cursor.executed:
        assert "WITH (NOLOCK)" in statement
        assert "TOP (?)" in statement
    assert result["status"] == "ok"
    packaging = result["sections"]["packaging"]
    assert packaging["status"] == "truncated"
    assert packaging["truncation_reason"] == "row_limit"
    assert packaging["returned_count"] == 2
    assert packaging["truncated"] is True
    assert result["sections"]["content_specs"]["status"] == "not_requested"
    assert result["sections"]["layouts"]["status"] == "not_requested"


def test_product_360_hostile_code_is_bound_as_parameter(monkeypatch):
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, []),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    hostile = "' OR 1=1 --"
    request = validate_product_360_request(code=hostile)

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert len(cursor.executed) == 2
    assert result["status"] == "not_found"
    assert result["material"] is None
    assert all(
        section["status"] == "not_requested"
        for section in result["sections"].values()
    )
    for statement, params in cursor.executed:
        assert hostile not in statement
        assert "1=1" not in statement
        assert params[0] == adapter.PRODUCT_360_CANDIDATE_LIMIT
    assert cursor.executed[0][1].count(hostile) == 2
    assert cursor.executed[1][1].count(hostile) == 4
    assert "?" in cursor.executed[0][0]
    assert "?" in cursor.executed[1][0]


def test_product_360_ambiguous_code_runs_zero_child_queries(monkeypatch):
    rows = [
        material_row(material=9001, code="DUP-001"),
        row_for(
            MATERIAL_COLUMNS,
            {
                "material": 9002,
                "code": "SYN-OTHER",
                "name": "Other material",
                "extcode": "DUP-001",
                "active": 1,
                "itcontentspecs": 501,
                "itlayout": 701,
            },
        ),
    ]
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, rows),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="DUP-001", include_layouts=True
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert len(cursor.executed) == 2
    assert result["status"] == "ambiguous"
    assert [item["material"] for item in result["candidates"]] == [9001, 9002]
    assert [item["matched_field"] for item in result["candidates"]] == [
        "code",
        "extcode",
    ]
    for name in ("packaging", "customer_overrides", "content_specs", "layouts"):
        assert result["sections"][name]["status"] == "not_requested"
    for forbidden in (
        "proc_packagingl",
        "proc_contentspecs",
        "proc_layouts",
        "base_companies",
    ):
        assert all(forbidden not in statement for statement, _ in cursor.executed)


def test_product_360_inactive_material_by_id_is_ok_not_found_distinct(
    monkeypatch,
):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(
                MATERIAL_COLUMNS, [material_row(material=9004, active=0)]
            ),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9004,
        include_packaging=False,
        include_content_specs=False,
        include_layouts=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert result["status"] == "ok"
    assert result["material"]["material"] == 9004
    assert result["material"]["active"] is False
    assert len(connection.cursor_instance.executed) == 2
    material_statement, _ = connection.cursor_instance.executed[0]
    assert "ORDER BY m.material" in material_statement

    missing_handlers = [
        ("WHERE m.material = ?", static_handler(MATERIAL_COLUMNS, [])),
    ]
    missing_connection, _ = install_product_pyodbc(
        monkeypatch, missing_handlers
    )
    missing = SqlCatalog("DRIVER={x};SERVER=s").product_360(
        validate_product_360_request(
            material_id=999,
            include_packaging=False,
            include_content_specs=False,
        )
    )

    assert missing["status"] == "not_found"
    assert missing["material"] is None
    assert len(missing_connection.cursor_instance.executed) == 1


def test_product_360_sap_code_fallback_resolves_single_material(monkeypatch):
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, []),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(
                SAP_COLUMNS,
                [
                    sap_row(
                        custom_sapdescription1="1411173",
                        customer_extcode="EXT-1411173",
                    )
                ],
            ),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="1411173",
        include_packaging=False,
        include_content_specs=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert result["status"] == "ok"
    assert result["material"]["material"] == 9001
    assert result["material"]["code"] == "SYN-RAW-001"
    assert len(cursor.executed) == 3
    sap_statement, sap_params = cursor.executed[1]
    assert "dbo.proc_materialc AS mc" in sap_statement
    assert "INNER JOIN dbo.proc_materials AS m" in sap_statement
    assert "GROUP BY mc.material" in sap_statement
    assert sap_params == [
        adapter.PRODUCT_360_CANDIDATE_LIMIT,
        "1411173",
        "1411173",
        "1411173",
        "1411173",
    ]


def test_product_360_sap_code_ambiguous_skips_children(monkeypatch):
    rows = [
        sap_row(
            material=9001,
            custom_sapdescription1="1411173",
            customer_extcode=None,
        ),
        sap_row(
            material=9002,
            code="SYN-RAW-002",
            custom_sapdescription1=None,
            customer_extcode="1411173",
        ),
    ]
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, []),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, rows),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(
        validate_product_360_request(code="1411173")
    )

    assert result["status"] == "ambiguous"
    assert [item["matched_field"] for item in result["candidates"]] == [
        "custom_sapdescription1",
        "customer_extcode",
    ]
    assert len(connection.cursor_instance.executed) == 2


def test_product_360_direct_code_match_also_checks_sap_overrides(monkeypatch):
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, []),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(
        validate_product_360_request(
            code="SYN-RAW-001",
            include_packaging=False,
            include_content_specs=False,
        )
    )

    cursor = connection.cursor_instance
    assert result["status"] == "ok"
    first_statement, first_params = cursor.executed[0]
    assert "TOP (?)" in first_statement
    assert first_params == [
        adapter.PRODUCT_360_CANDIDATE_LIMIT,
        "SYN-RAW-001",
        "SYN-RAW-001",
    ]
    assert len(cursor.executed) == 3
    sap_statement, _sap_params = cursor.executed[1]
    assert "mc.custom_sapdescription1 =" in sap_statement
    assert "GROUP BY mc.material" in sap_statement
    assert "LEFT JOIN dbo.base_companies" in cursor.executed[2][0]


def test_product_360_reads_metadata_only_for_specs_layouts_and_customer_join(
    monkeypatch,
):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, [override_row()]),
        ),
        (
            "FROM dbo.proc_contentspecs",
            static_handler(
                SPEC_COLUMNS, [spec_row(501), spec_row(502), spec_row(503)]
            ),
        ),
        (
            "FROM dbo.proc_layouts",
            static_handler(
                LAYOUT_COLUMNS,
                [layout_row(601), layout_row(602), layout_row(603)],
            ),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=True,
        include_layouts=True,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert result["status"] == "ok"
    specs = result["sections"]["content_specs"]
    assert specs["status"] == "available"
    assert [item["contentspec"] for item in specs["items"]] == [501, 502, 503]
    layouts = result["sections"]["layouts"]
    assert layouts["status"] == "available"
    assert [item["layout"] for item in layouts["items"]] == [601, 602, 603]
    roles = {item["role"] for item in layouts["items"]}
    assert roles == {"item_layout", "pack_layout", "customer_item_layout"}
    overrides = result["sections"]["customer_overrides"]
    assert overrides["status"] == "available"
    assert overrides["items"][0]["customer_code"] == "CUST-77"
    assert overrides["items"][0]["custom_sapdescription1"] == "1411173"

    all_statements = " ".join(
        statement for statement, _params in cursor.executed
    ).lower()
    for forbidden in (
        "layoutdata",
        "designerdata",
        "xmldata",
        "layoutfile",
        "email",
        "telephone",
        "mobile",
        "address",
        "prlogo",
        "pklogo",
    ):
        assert forbidden not in all_statements
    override_statement, _override_params = cursor.executed[1]
    assert "LEFT JOIN dbo.base_companies" in override_statement
    assert "bc.code" in override_statement
    assert "bc.name" in override_statement
    spec_statement, spec_params = cursor.executed[2]
    assert "FROM dbo.proc_contentspecs" in spec_statement
    assert spec_params[1:] == [501, 502, 503]
    layout_statement, layout_params = cursor.executed[3]
    assert "FROM dbo.proc_layouts" in layout_statement
    assert layout_params[1:] == [601, 602, 603]
    assert "l.mediatype" in layout_statement


def test_product_360_child_failure_degrades_without_losing_material(
    monkeypatch,
):
    def failing_packaging(_statement, _params):
        raise RuntimeError(
            "server=prod-sql password=hunter2 SELECT * FROM dbo.secret"
        )

    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        ("FROM dbo.proc_packagingl", failing_packaging),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=True,
        include_content_specs=False,
        include_layouts=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert result["status"] == "ok"
    assert result["material"]["material"] == 9001
    assert result["sections"]["packaging"]["status"] == "unavailable"
    assert result["sections"]["customer_overrides"]["status"] == "empty"
    assert any("packaging" in warning for warning in result["warnings"])
    blob = json.dumps(result).lower()
    assert "prod-sql" not in blob
    assert "hunter2" not in blob


def test_product_360_child_schema_mismatch_degrades_independently(
    monkeypatch,
):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
        (
            "FROM dbo.proc_layouts",
            static_handler(("layout", "layoutdata"), [(601, "<xml/>")]),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=False,
        include_layouts=True,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert result["status"] == "ok"
    assert result["material"]["material"] == 9001
    assert result["sections"]["layouts"]["status"] == "unavailable"
    assert "<xml/>" not in json.dumps(result)


def test_product_360_connection_failure_is_redacted(monkeypatch):
    install_product_pyodbc(
        monkeypatch,
        [],
        connect_error=(
            "login failed for user sa password=hunter2 server=prod-sql"
        ),
    )

    with pytest.raises(CatalogUnavailable) as caught:
        SqlCatalog("DRIVER={x};SERVER=prod-sql").product_360(
            validate_product_360_request(material_id=9001)
        )

    message = str(caught.value).lower()
    for forbidden in ("hunter2", "prod-sql", "password", "login", "select"):
        assert forbidden not in message
    assert caught.value.__cause__ is None


def test_product_360_material_query_failure_is_redacted(monkeypatch):
    def failing_material(_statement, _params):
        raise RuntimeError("SELECT secret FROM dbo.proc_materials server=prod")

    install_product_pyodbc(
        monkeypatch,
        [("WHERE m.material = ?", failing_material)],
    )

    with pytest.raises(CatalogUnavailable) as caught:
        SqlCatalog("DRIVER={x};SERVER=prod").product_360(
            validate_product_360_request(material_id=9001)
        )

    message = str(caught.value).lower()
    for forbidden in ("select", "secret", "prod", "proc_materials"):
        assert forbidden not in message
    assert caught.value.__cause__ is None


def test_product_360_cross_source_candidates_return_ambiguous(monkeypatch):
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(
                MATERIAL_COLUMNS,
                [
                    material_row(
                        material=9001,
                        code="PK1411173",
                        extcode="1411173",
                    )
                ],
            ),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(
                SAP_COLUMNS,
                [
                    sap_row(
                        material=9002,
                        code="SF750PR184",
                        custom_sapdescription1="1411173",
                    )
                ],
            ),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="1411173",
        include_packaging=False,
        include_content_specs=False,
        include_layouts=True,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert result["status"] == "ambiguous"
    assert [item["material"] for item in result["candidates"]] == [
        9001,
        9002,
    ]
    assert [item["matched_field"] for item in result["candidates"]] == [
        "extcode",
        "custom_sapdescription1",
    ]
    assert len(cursor.executed) == 2
    for forbidden in (
        "proc_packagingl",
        "proc_contentspecs",
        "proc_layouts",
        "base_companies",
    ):
        assert all(forbidden not in statement for statement, _ in cursor.executed)


def test_product_360_cross_source_same_material_deduplicates(monkeypatch):
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(
                MATERIAL_COLUMNS,
                [material_row(material=9001, code="1411173")],
            ),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(
                SAP_COLUMNS,
                [
                    sap_row(
                        material=9001,
                        code="SYN-RAW-001",
                        custom_sapdescription1="1411173",
                    )
                ],
            ),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(OVERRIDE_COLUMNS, []),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="1411173",
        include_packaging=False,
        include_content_specs=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert result["status"] == "ok"
    assert result["material"]["material"] == 9001
    assert len(cursor.executed) == 3
    assert "mc.custom_sapdescription1 =" in cursor.executed[1][0]


def test_product_360_many_overrides_do_not_hide_second_candidate(monkeypatch):
    rows = [
        sap_row(
            material=9001,
            code="PK1411173",
            custom_sapdescription1="1411173",
        )
        for _ in range(21)
    ]
    rows.append(
        sap_row(
            material=9002,
            code="SF750PR184",
            custom_sapdescription1="1411173",
        )
    )
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, []),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, rows),
        ),
    ]
    connection, _calls = install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="1411173",
        include_packaging=False,
        include_content_specs=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    cursor = connection.cursor_instance
    assert result["status"] == "ambiguous"
    assert [item["material"] for item in result["candidates"]] == [
        9001,
        9002,
    ]
    sap_statement, _ = cursor.executed[1]
    assert "GROUP BY mc.material" in sap_statement
    assert "ORDER BY m.material" in sap_statement
    assert len(cursor.executed) == 2


def test_product_360_direct_candidates_over_limit_are_truncated(monkeypatch):
    rows = [
        material_row(
            material=index,
            code="DUP-OVER-LIMIT",
            extcode=f"EXT-{index}",
        )
        for index in range(1, 23)
    ]
    handlers = [
        (
            "m.code = ? OR m.extcode = ?",
            static_handler(MATERIAL_COLUMNS, rows),
        ),
        (
            "mc.custom_sapdescription1 = ?",
            static_handler(SAP_COLUMNS, []),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        code="DUP-OVER-LIMIT",
        include_packaging=False,
        include_content_specs=False,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) == 20
    assert result["candidates_truncated"] is True


def test_product_360_oversized_root_row_raises_catalog_unavailable(
    monkeypatch,
):
    row = list(material_row())
    row[MATERIAL_COLUMNS.index("name")] = "X" * 70000
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [tuple(row)]),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=False,
    )

    with pytest.raises(CatalogUnavailable) as caught:
        SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert "payload byte limit" in str(caught.value)


def test_product_360_truncated_overrides_marks_dependents_incomplete(
    monkeypatch,
):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(
                OVERRIDE_COLUMNS,
                [override_row(customer=77), override_row(id=8, customer=88)],
            ),
        ),
        (
            "FROM dbo.proc_contentspecs",
            static_handler(
                SPEC_COLUMNS, [spec_row(501), spec_row(502), spec_row(503)]
            ),
        ),
        (
            "FROM dbo.proc_layouts",
            static_handler(
                LAYOUT_COLUMNS,
                [layout_row(601), layout_row(602), layout_row(603)],
            ),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=True,
        include_layouts=True,
        max_children=1,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    overrides = result["sections"]["customer_overrides"]
    assert overrides["status"] == "truncated"
    for name in ("content_specs", "layouts"):
        section = result["sections"][name]
        assert section["status"] == "truncated"
        assert section["truncation_reason"] == "upstream_truncated"
        assert section["returned_count"] > 0
        assert "customer_id" in section["narrow_by"]
    assert any(
        "customer_overrides" in warning and "subset" in warning
        for warning in result["warnings"]
    )


def test_product_360_truncated_overrides_marks_empty_dependents_incomplete(
    monkeypatch,
):
    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(
                MATERIAL_COLUMNS,
                [
                    material_row(
                        itcontentspecs=None,
                        pkcontentspecs=None,
                        itlayout=None,
                        pklayout=None,
                    )
                ],
            ),
        ),
        (
            "LEFT JOIN dbo.base_companies",
            static_handler(
                OVERRIDE_COLUMNS,
                [
                    override_row(
                        customer=77,
                        itcontentspecs=None,
                        itlayout=None,
                    ),
                    override_row(
                        id=8,
                        customer=88,
                        itcontentspecs=None,
                        itlayout=None,
                    ),
                ],
            ),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=True,
        include_layouts=True,
        max_children=1,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    for name in ("content_specs", "layouts"):
        section = result["sections"][name]
        assert section["status"] == "truncated"
        assert section["truncation_reason"] == "upstream_truncated"
        assert section["returned_count"] == 0


def test_product_360_unavailable_overrides_marks_dependents_incomplete(
    monkeypatch,
):
    def failing_overrides(_statement, _params):
        raise RuntimeError("server=synthetic password=hunter2")

    handlers = [
        (
            "WHERE m.material = ?",
            static_handler(MATERIAL_COLUMNS, [material_row()]),
        ),
        ("LEFT JOIN dbo.base_companies", failing_overrides),
        (
            "FROM dbo.proc_contentspecs",
            static_handler(SPEC_COLUMNS, [spec_row(501), spec_row(502)]),
        ),
        (
            "FROM dbo.proc_layouts",
            static_handler(LAYOUT_COLUMNS, [layout_row(601), layout_row(602)]),
        ),
    ]
    install_product_pyodbc(monkeypatch, handlers)
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=True,
        include_layouts=True,
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").product_360(request)

    assert result["sections"]["customer_overrides"]["status"] == "unavailable"
    for name in ("content_specs", "layouts"):
        section = result["sections"][name]
        assert section["status"] == "truncated"
        assert section["truncation_reason"] == "upstream_unavailable"
        assert section["returned_count"] > 0
    blob = json.dumps(result).lower()
    assert "hunter2" not in blob
    assert any(
        "customer_overrides" in warning and "subset" in warning
        for warning in result["warnings"]
    )
