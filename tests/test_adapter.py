import sys
import types
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from innova_reader import (
    adapter,
    device_status,
    devices,
    plant_lookups,
    report_runner,
    sap_packing,
    sql_catalog,
)
from innova_reader.demo import DemoCatalog
from innova_reader.incidents import search_incidents
from innova_reader.observability import DeviceAlarmErrorsRequest
from innova_reader.product_360 import Product360Request
from innova_reader.sql_catalog import SqlColumn, SqlRowCount, SqlTable


class FakeCursor:
    def __init__(
        self,
        rows,
        connection=None,
        description=None,
        pages=None,
        execute_error=None,
        bounds_rows=None,
    ):
        self.rows = rows
        self.pages = list(pages) if pages is not None else None
        self.connection = connection
        self.description = description
        self.execute_error = execute_error
        self.bounds_rows = (
            sorted(bounds_rows, key=lambda row: row[0])
            if bounds_rows is not None
            else None
        )
        self.executed = []
        self.timeouts = []
        self.fetchmany_limits = []
        self._last = None

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        self.timeouts.append(
            self.connection.timeout if self.connection is not None else None
        )
        if self.execute_error is not None:
            raise self.execute_error
        if self.bounds_rows is not None:
            rows = self.bounds_rows
            if statement.startswith("SELECT MIN(id), MAX(id) FROM "):
                if rows:
                    self._last = [(rows[0][0], rows[-1][0])]
                else:
                    self._last = [(None, None)]
                return
            if "WHERE id >= ? ORDER BY id ASC" in statement:
                mid = list(params or [])[0]
                match = next((row for row in rows if row[0] >= mid), None)
                self._last = [match] if match is not None else []
                return
            if "WHERE id <= ? ORDER BY id DESC" in statement:
                mid = list(params or [])[0]
                match = next(
                    (row for row in reversed(rows) if row[0] <= mid), None
                )
                self._last = [match] if match is not None else []
                return
            self._last = None
        if self.pages is not None:
            self.rows = self.pages.pop(0)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        if self._last is not None:
            return self._last[0] if self._last else None
        return self.rows[0] if self.rows else None

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self.rows[:size]


class FakeConnection:
    def __init__(
        self, rows, description=None, pages=None, execute_error=None,
        bounds_rows=None,
    ):
        self.timeout = None
        self.close_calls = 0
        self.cursor_instance = FakeCursor(
            rows,
            self,
            description,
            pages=pages,
            execute_error=execute_error,
            bounds_rows=bounds_rows,
        )
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def close(self):
        self.close_calls += 1

    def cursor(self):
        return self.cursor_instance


def install_fake_pyodbc(
    monkeypatch,
    rows=(),
    error=None,
    description=None,
    pages=None,
    error_type=None,
    execute_error=None,
    bounds_rows=None,
):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    connection = FakeConnection(
        rows,
        description,
        pages=pages,
        execute_error=(
            module.Error(execute_error) if execute_error is not None else None
        ),
        bounds_rows=bounds_rows,
    )
    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if error is not None:
            raise (error_type or module.Error)(error)
        connection.kwargs = kwargs
        return connection

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return connection, calls


def test_connection_string_requires_opt_in(monkeypatch):
    monkeypatch.delenv("INNOVA_SERVER", raising=False)
    assert adapter.connection_string() is None
    assert adapter.SqlCatalog.from_env() is None

    monkeypatch.setenv("INNOVA_SERVER", "innova-sql.example")
    connection = adapter.connection_string()
    assert "DATABASE=historico_magallanes" in connection
    assert "Trusted_Connection=yes" in connection
    assert "ApplicationIntent=ReadOnly" in connection
    assert "innova-sql.example" in connection


def test_menu_reads_fixed_read_only_statement(monkeypatch):
    rows = [(751, 100, 1, 10, 1, "Órdenes de Producción", 463, "TFrmProductionOrders", None)]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    nodes = adapter.SqlCatalog("DRIVER={x};SERVER=s;DATABASE=historico_magallanes").menu()

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT n.guinode")
    assert "base_guinodes" in statement and "base_guiitems" in statement
    assert params is None
    assert nodes[0].guinode == 751
    assert nodes[0].parent == 100
    assert nodes[0].active is True
    assert nodes[0].guiitem == 463
    assert nodes[0].controllerextclass == "TFrmProductionOrders"


def test_menu_read_restricts_to_the_menu_category_and_keeps_inactive_rows_flagged(
    monkeypatch,
):
    rows = [
        (751, 100, 1, 10, 1, "Órdenes de Producción", 463, "TFrmProductionOrders", None),
        (179, 100, 1, 20, 0, "Órdenes heredadas", 470, "TFrmOldOrders", None),
    ]
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=rows)

    nodes = adapter.SqlCatalog("DRIVER={x};SERVER=s").menu()

    statement, _params = connection.cursor_instance.executed[0]
    assert "n.gui = 1" in statement
    assert "n.active = 1" not in statement
    assert [node.guinode for node in nodes] == [751, 179]
    assert nodes[1].active is False


def test_form_read_is_parameterized_by_guiitem(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])

    adapter.SqlCatalog("DRIVER={x};SERVER=s").form(463)

    statement, params = connection.cursor_instance.executed[0]
    assert "WHERE n.guiitem = ?" in statement
    assert "n.guiitem IS NOT NULL" in statement
    assert "n.gui = ?" not in statement
    assert params == [463]


def test_form_read_never_matches_a_missing_guiitem(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])

    assert adapter.SqlCatalog("DRIVER={x};SERVER=s").form(None) == []
    assert connection.cursor_instance.executed == []


def test_driver_failure_is_reported_without_connection_details(monkeypatch):
    install_fake_pyodbc(monkeypatch, error="login failed for user domain\\operator at innova-sql")

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql;DATABASE=historico_magallanes").menu()

    message = str(caught.value)
    assert "innova-sql" not in message
    assert "operator" not in message
    assert "Error" in message


def test_query_timeout_is_set_on_connection_before_execution(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    adapter.SqlCatalog("DRIVER={x};SERVER=s").menu()

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert adapter.QUERY_TIMEOUT != adapter.CONNECTION_TIMEOUT
    assert connection.timeout == adapter.QUERY_TIMEOUT
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]


def test_execute_readonly_returns_bounded_rows_and_columns(monkeypatch):
    rows = [(1, "a"), (2, "b"), (3, "c")]
    description = [("lot", 1), ("name", 2)]
    connection, calls = install_fake_pyodbc(
        monkeypatch, rows=rows, description=description
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    result = catalog.execute_readonly(
        "SELECT l.lot, l.name FROM synthetic l WHERE l.lot = ?", (7,), max_rows=2
    )

    assert isinstance(result, adapter.QueryResult)
    assert result.columns == ("lot", "name")
    assert result.rows == ({"lot": 1, "name": "a"}, {"lot": 2, "name": "b"})
    assert result.truncated is True
    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT l.lot")
    assert list(params) == [7]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert connection.cursor_instance.fetchmany_limits == [3]


def test_execute_readonly_reports_untruncated_when_rows_fit(monkeypatch):
    connection, _calls = install_fake_pyodbc(
        monkeypatch, rows=[(1,)], description=[("lot",)]
    )

    result = adapter.SqlCatalog("DRIVER={x};SERVER=s").execute_readonly(
        "SELECT lot FROM synthetic", (), max_rows=5
    )

    assert result.rows == ({"lot": 1},)
    assert result.truncated is False
    assert connection.cursor_instance.fetchmany_limits == [6]


def test_execute_readonly_falls_back_and_disambiguates_column_names(monkeypatch):
    install_fake_pyodbc(monkeypatch, rows=[(1, 2)], description=None)
    fallback = adapter.SqlCatalog("DRIVER={x};SERVER=s").execute_readonly(
        "SELECT 1, 2", (), max_rows=1
    )
    assert fallback.columns == ("col_0", "col_1")
    assert fallback.rows == ({"col_0": 1, "col_1": 2},)

    install_fake_pyodbc(
        monkeypatch,
        rows=[(1, 2, 3)],
        description=[("lot",), (None,), ("lot",)],
    )
    duplicate = adapter.SqlCatalog("DRIVER={x};SERVER=s").execute_readonly(
        "SELECT 1, 2, 3", (), max_rows=1
    )
    assert duplicate.columns == ("lot", "col_1", "lot_2")


def test_execute_readonly_serializes_cells_as_json_safe(monkeypatch):
    moment = datetime(2026, 11, 24, 1, 2, 3)
    day = date(2026, 11, 24)
    rows = [
        (
            None,
            True,
            7,
            1.5,
            "text",
            moment,
            day,
            Decimal("12.75"),
            object(),
        )
    ]
    names = (
        "none",
        "flag",
        "count",
        "ratio",
        "label",
        "moment",
        "day",
        "amount",
        "other",
    )
    install_fake_pyodbc(
        monkeypatch, rows=rows, description=[(name,) for name in names]
    )

    result = adapter.SqlCatalog("DRIVER={x};SERVER=s").execute_readonly(
        "SELECT 1", (), max_rows=1
    )

    row = result.rows[0]
    assert row["none"] is None
    assert row["flag"] is True
    assert row["count"] == 7
    assert row["ratio"] == 1.5
    assert row["label"] == "text"
    assert row["moment"] == "2026-11-24T01:02:03"
    assert row["day"] == "2026-11-24"
    assert row["amount"] == 12.75
    assert row["other"].startswith("<object object")


@pytest.mark.parametrize("value", [0, -1, True, False, "3", 1.5])
def test_execute_readonly_rejects_invalid_max_rows(monkeypatch, value):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])
    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").execute_readonly(
            "SELECT 1", (), max_rows=value
        )
    assert connection.cursor_instance.executed == []


def test_execute_readonly_failure_hides_sql_server_and_credentials(monkeypatch):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT secret FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").execute_readonly(
            "SELECT secret FROM synthetic", (1,), max_rows=1
        )

    message = str(caught.value)
    assert "Innova query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_demo_catalog_refuses_historical_execution():
    with pytest.raises(adapter.CatalogUnavailable) as caught:
        DemoCatalog().execute_readonly("SELECT 1", (), max_rows=1)

    assert str(caught.value) == (
        "Historical Cosecha execution is unavailable in demo mode"
    )


def test_menu_index_projects_metadata_without_loading_xml(monkeypatch):
    rows = [
        (751, 100, 1, 10, 1, "Órdenes de Producción", 463, "TFrmProductionOrders"),
        (179, 100, 1, 20, 0, "Órdenes heredadas", 470, "TFrmOldOrders"),
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    nodes = adapter.SqlCatalog("DRIVER={x};SERVER=s").menu_index()

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT n.guinode")
    assert "base_guinodes" in statement
    assert "LEFT JOIN dbo.base_guiitems" in statement
    assert "i.controllerextclass" in statement
    assert "i.xmldata" not in statement
    assert "n.gui = 1" in statement
    assert "n.active = 1" not in statement
    assert params is None
    assert connection.timeout == adapter.QUERY_TIMEOUT
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert [node.guinode for node in nodes] == [751, 179]
    assert nodes[0].guiitem == 463
    assert nodes[0].controllerextclass == "TFrmProductionOrders"
    assert nodes[0].xmldata is None
    assert nodes[1].active is False


def test_menu_index_failure_is_redacted(monkeypatch):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT n.guinode FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").menu_index()

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_item_xml_empty_request_skips_the_database(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    assert catalog.item_xml([]) == {}
    assert catalog.item_xml([None, None]) == {}

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_item_xml_deduplicates_ids_with_parameterized_placeholders(monkeypatch):
    rows = [(463, "<payload-463/>"), (285, None)]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    xml = adapter.SqlCatalog("DRIVER={x};SERVER=s").item_xml([463, 285, 463])

    assert xml == {463: "<payload-463/>", 285: None}
    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    assert len(connection.cursor_instance.executed) == 1
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith(
        "SELECT i.guiitem, i.xmldata FROM dbo.base_guiitems AS i"
    )
    assert "WHERE i.guiitem IN (?, ?)" in statement
    assert statement.count("?") == 2
    assert "463" not in statement and "285" not in statement
    assert params == [463, 285]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]


def test_item_xml_rejects_boolean_identifiers(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").item_xml([True])

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_item_xml_chunks_large_requests_below_parameter_limit(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])
    ids = list(range(1, 206))

    assert adapter.SqlCatalog("DRIVER={x};SERVER=s").item_xml(ids) == {}

    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    first_statement, first_params = executed[0]
    second_statement, second_params = executed[1]
    assert first_params == ids[:200]
    assert second_params == ids[200:]
    assert first_statement.count("?") == 200
    assert second_statement.count("?") == 5
    assert connection.cursor_instance.timeouts == [
        adapter.QUERY_TIMEOUT,
        adapter.QUERY_TIMEOUT,
    ]


def test_item_xml_failure_is_redacted(monkeypatch):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT i.xmldata FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").item_xml([463])

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_sql_tables_uses_lightweight_metadata_query_without_partitions(monkeypatch):
    rows = [("dbo", "alpha"), ("dbo", "beta"), ("rpt", "gamma")]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    tables, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").sql_tables(
        schema="dbo", query="a_b%c", page=2, page_size=2
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert "FROM sys.tables AS t" in statement
    assert "INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id" in statement
    assert "sys.partitions" not in statement
    assert "t.is_ms_shipped = 0" in statement
    assert "AND s.name = ?" in statement
    assert "AND t.name LIKE ? ESCAPE '\\'" in statement
    assert "ORDER BY s.name, t.name OFFSET ? ROWS FETCH NEXT ? ROWS ONLY" in statement
    assert params == ["dbo", "%a\\_b\\%c%", 2, 3]
    assert connection.cursor_instance.fetchmany_limits == [3]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert has_more is True
    assert tables == [
        SqlTable("dbo", "alpha"),
        SqlTable("dbo", "beta"),
    ]


def test_sql_tables_without_filters_pages_with_offset_and_page_size_plus_one(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[("dbo", "alpha")])

    tables, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").sql_tables()

    statement, params = connection.cursor_instance.executed[0]
    assert "s.name = ?" not in statement
    assert "LIKE" not in statement
    assert params == [0, 26]
    assert connection.cursor_instance.fetchmany_limits == [26]
    assert has_more is False
    assert tables == [SqlTable("dbo", "alpha")]


def test_sql_columns_reads_parameterized_column_metadata(monkeypatch):
    rows = [
        (1, "id", "int", 4, 10, 0, False, True),
        (2, "name", "nvarchar", 200, 0, 0, True, False),
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    columns = adapter.SqlCatalog("DRIVER={x};SERVER=s").sql_columns(
        schema="dbo", table="demo_lots"
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert "FROM sys.columns AS c" in statement
    assert "sys.tables AS t" in statement
    assert "sys.schemas AS s" in statement
    assert "sys.types AS ty" in statement
    assert "WHERE s.name = ? AND t.name = ?" in statement
    assert "t.is_ms_shipped = 0" in statement
    assert "ORDER BY c.column_id" in statement
    assert params == ["dbo", "demo_lots"]
    assert connection.cursor_instance.fetchmany_limits == [1025]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert columns == [
        SqlColumn(1, "id", "int", 4, 10, 0, False, True),
        SqlColumn(2, "name", "nvarchar", 200, 0, 0, True, False),
    ]


def test_sql_count_uses_partitions_and_never_count_star(monkeypatch):
    connection, calls = install_fake_pyodbc(
        monkeypatch, rows=[("dbo", "demo_lots", 12345)]
    )

    row_count = adapter.SqlCatalog("DRIVER={x};SERVER=s").sql_count(
        schema="dbo", table="demo_lots"
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert "sys.partitions AS p" in statement
    assert "p.index_id IN (0, 1)" in statement
    assert "SUM(p.rows)" in statement
    assert "COUNT(*)" not in statement
    assert "WHERE s.name = ? AND t.name = ?" in statement
    assert params == ["dbo", "demo_lots"]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert row_count == SqlRowCount("dbo", "demo_lots", 12345)


def test_sql_count_returns_none_when_table_is_missing(monkeypatch):
    install_fake_pyodbc(monkeypatch, rows=[])

    assert (
        adapter.SqlCatalog("DRIVER={x};SERVER=s").sql_count(
            schema="dbo", table="missing_table"
        )
        is None
    )


def test_sql_catalog_methods_reject_invalid_identifiers_before_connecting(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    with pytest.raises(sql_catalog.SqlCatalogError):
        catalog.sql_columns(schema="dbo; DROP TABLE x", table="demo_lots")
    with pytest.raises(sql_catalog.SqlCatalogError):
        catalog.sql_count(schema="dbo", table="bad table")

    assert calls == []
    assert connection.cursor_instance.executed == []


@pytest.mark.parametrize(
    "method, kwargs",
    [
        ("sql_tables", {"schema": "dbo"}),
        ("sql_columns", {"schema": "dbo", "table": "demo_lots"}),
        ("sql_count", {"schema": "dbo", "table": "demo_lots"}),
    ],
)
def test_sql_catalog_failures_are_redacted(monkeypatch, method, kwargs):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT c.name FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        getattr(adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql"), method)(**kwargs)

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


class SequencedCursor(FakeCursor):
    def __init__(self, row_sets, connection=None):
        super().__init__([], connection)
        self.row_sets = list(row_sets)
        self._current = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        self.timeouts.append(
            self.connection.timeout if self.connection is not None else None
        )
        index = len(self.executed) - 1
        self._current = (
            list(self.row_sets[index]) if index < len(self.row_sets) else []
        )

    def fetchall(self):
        return self._current

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._current[:size]


class SequencedConnection(FakeConnection):
    def __init__(self, row_sets):
        self.timeout = None
        self.close_calls = 0
        self.cursor_instance = SequencedCursor(row_sets, self)
        self.kwargs = None


def install_sequenced_pyodbc(monkeypatch, row_sets=()):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    connection = SequencedConnection(row_sets)
    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        connection.kwargs = kwargs
        return connection

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return connection, calls


def material_row(material=9001, code="SYN-RAW-001", active=1):
    return (
        material,
        code,
        "Frozen fillet block",
        "Fillet block",
        "EXT-RAW-001",
        active,
        1,
        1,
        "Raw material",
        9100,
        "BOM-9100",
        "Synthetic filleting BOM",
        Decimal("25.50"),
        Decimal("5.25"),
        6,
        5,
        30,
        4,
        Decimal("60.0"),
        Decimal("40.0"),
        Decimal("30.0"),
        "SYN0009001",
        1,
        1,
        1,
        1,
        30,
        60,
        90,
        datetime(2026, 1, 10, 8, 0, 0),
    )


def order_row(order=9501, code="SYN-ORD-101", active=1, modified=None):
    return (
        order,
        code,
        "Synthetic order alpha",
        "EXT-ORD-101",
        active,
        1,
        1,
        1,
        datetime(2026, 2, 1, 0, 0, 0),
        datetime(2026, 2, 28, 0, 0, 0),
        datetime(2026, 2, 1, 8, 0, 0),
        datetime(2026, 2, 1, 16, 0, 0),
        datetime(2026, 2, 1, 17, 0, 0),
        Decimal("120.00"),
        Decimal("20.00"),
        Decimal("100.00"),
        Decimal("16.67"),
        modified or datetime(2026, 2, 10, 10, 0, 0),
    )


def order_line_row(
    order=9501,
    sequence=1,
    material=9001,
    code="SYN-RAW-001",
    name="Frozen fillet block",
):
    return (
        order,
        sequence,
        material,
        code,
        name,
        1,
        Decimal("120.00"),
        Decimal("20.00"),
        Decimal("100.00"),
        Decimal("16.67"),
        8801,
        9100,
        1,
        5,
        30,
        6,
    )


def lot_row(lot=9701, code="SYN-LOT-001", active=1):
    return (
        lot,
        code,
        "Synthetic raw lot one",
        "Lot one",
        "EXT-LOT-001",
        active,
        1,
        1,
        datetime(2026, 2, 1, 8, 0, 0),
        datetime(2026, 2, 2, 8, 0, 0),
        datetime(2026, 2, 1, 8, 0, 0),
        None,
        datetime(2026, 2, 1, 0, 0, 0),
        datetime(2026, 2, 28, 0, 0, 0),
        9100,
        Decimal("100.0"),
        Decimal("40.0"),
        "CERT-001",
        "PLOT-A",
    )


def test_material_lookup_parameterizes_filters_and_packaging(monkeypatch):
    packaging_rows = [
        (
            9001,
            1,
            9005,
            "SYN-PKG-005",
            "Synthetic liner bag",
            Decimal("1.0"),
            None,
            None,
            Decimal("0.5"),
        ),
        (
            9001,
            2,
            9003,
            "SYN-PACK-001",
            "Synthetic carton 10 kg",
            Decimal("2.0"),
            Decimal("12.5"),
            False,
            Decimal("0.8"),
        ),
    ]
    connection, calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[material_row()], packaging_rows]
    )
    request = plant_lookups.parse_material_request(
        query="Fillet_50%", page=2, page_size=10
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").material_lookup(
        request
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    statement, params = executed[0]
    assert "FROM dbo.proc_materials AS m" in statement
    assert (
        "LEFT JOIN dbo.proc_materialtypes AS mt ON mt.materialtype = m.materialtype"
        in statement
    )
    assert "LEFT JOIN dbo.proc_boms AS b ON b.bom = m.bom" in statement
    assert "m.active = 1" in statement
    assert (
        "(m.code LIKE ? ESCAPE '\\' OR m.name LIKE ? ESCAPE '\\'"
        " OR m.shname LIKE ? ESCAPE '\\' OR m.extcode LIKE ? ESCAPE '\\')"
        in statement
    )
    assert (
        "ORDER BY m.code, m.material OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        in statement
    )
    assert "Fillet" not in statement
    assert params == [
        "%Fillet\\_50\\%%",
        "%Fillet\\_50\\%%",
        "%Fillet\\_50\\%%",
        "%Fillet\\_50\\%%",
        10,
        11,
    ]
    packaging_statement, packaging_params = executed[1]
    assert "FROM dbo.proc_packagingl AS pl" in packaging_statement
    assert (
        "LEFT JOIN dbo.proc_materials AS pm ON pm.material = pl.packaging"
        in packaging_statement
    )
    assert "pl.[count]" in packaging_statement
    assert "WHERE pl.parent IN (?)" in packaging_statement
    assert "ORDER BY pl.parent, pl.sequence, pl.id" in packaging_statement
    assert packaging_params == [9001]
    assert connection.cursor_instance.fetchmany_limits == [11]
    assert connection.cursor_instance.timeouts == [
        adapter.QUERY_TIMEOUT,
        adapter.QUERY_TIMEOUT,
    ]
    assert has_more is False
    assert len(records) == 1
    record = records[0]
    assert record.material == 9001
    assert record.code == "SYN-RAW-001"
    assert record.name == "Frozen fillet block"
    assert record.shname == "Fillet block"
    assert record.extcode == "EXT-RAW-001"
    assert record.active is True
    assert record.systemtype == 1
    assert record.materialtype == 1
    assert record.materialtype_name == "Raw material"
    assert record.bom == 9100
    assert record.bom_code == "BOM-9100"
    assert record.bom_name == "Synthetic filleting BOM"
    assert record.pkweight == 25.5
    assert record.pieceweight == 5.25
    assert record.packsize == 6
    assert record.stacksize == 5
    assert record.palletpsize == 30
    assert record.palletssize == 4
    assert record.pklength == 60.0
    assert record.pkwidth == 40.0
    assert record.pkheight == 30.0
    assert record.barcode == "SYN0009001"
    assert record.itlabels == 1
    assert record.pklabels == 1
    assert record.stlabels == 1
    assert record.palabels == 1
    assert record.expire1 == 30
    assert record.expire2 == 60
    assert record.expire3 == 90
    assert record.modified == "2026-01-10T08:00:00"
    assert len(record.packaging) == 2
    first = record.packaging[0]
    assert first.sequence == 1
    assert first.packaging_material == 9005
    assert first.packaging_code == "SYN-PKG-005"
    assert first.packaging_name == "Synthetic liner bag"
    assert first.count == 1.0
    assert first.custom_pkweight is None
    assert first.custom_istare is None
    assert first.packaging_pkweight == 0.5
    second = record.packaging[1]
    assert second.sequence == 2
    assert second.packaging_material == 9003
    assert second.count == 2.0
    assert second.custom_pkweight == 12.5
    assert second.custom_istare is False
    assert second.packaging_pkweight == 0.8


def test_material_lookup_filters_by_id_and_code_and_skips_packaging_when_disabled(
    monkeypatch,
):
    connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[material_row()]]
    )
    request = plant_lookups.parse_material_request(
        material=9001,
        code="SYN-RAW-001",
        active_only=False,
        include_packaging=False,
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").material_lookup(
        request
    )

    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    statement, params = executed[0]
    assert "m.material = ?" in statement
    assert "(m.code = ? OR m.extcode = ?)" in statement
    assert "m.active = 1" not in statement
    assert "LIKE" not in statement
    assert params == [9001, "SYN-RAW-001", "SYN-RAW-001", 0, 26]
    assert records[0].packaging == ()
    assert has_more is False


def test_material_lookup_sets_has_more_and_skips_empty_packaging_query(monkeypatch):
    rows = [material_row(9001, "SYN-RAW-001"), material_row(9002, "SYN-RAW-002")]
    connection, _calls = install_sequenced_pyodbc(monkeypatch, row_sets=[rows])

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").material_lookup(
        plant_lookups.parse_material_request(page_size=1)
    )

    assert has_more is True
    assert [record.material for record in records] == [9001]
    assert connection.cursor_instance.executed[1][1] == [9001]

    empty_connection, _calls = install_sequenced_pyodbc(monkeypatch, row_sets=[[]])
    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").material_lookup(
        plant_lookups.parse_material_request(include_packaging=True)
    )

    assert records == []
    assert has_more is False
    assert len(empty_connection.cursor_instance.executed) == 1


def test_material_lookup_chunks_packaging_ids_at_two_hundred(monkeypatch):
    rows = [material_row(9000 + index, f"SYN-{index:04d}") for index in range(1, 206)]
    connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[rows, [], []]
    )
    request = plant_lookups.MaterialLookupRequest(
        material=None,
        code=None,
        query=None,
        active_only=True,
        include_packaging=True,
        page=1,
        page_size=205,
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").material_lookup(
        request
    )

    assert has_more is False
    assert len(records) == 205
    executed = connection.cursor_instance.executed
    assert len(executed) == 3
    assert executed[1][1] == list(range(9001, 9201))
    assert executed[2][1] == list(range(9201, 9206))
    assert executed[1][0].count("?") == 200
    assert executed[2][0].count("?") == 5


def test_order_lookup_parameterizes_filters_and_lines(monkeypatch):
    lines = [
        order_line_row(9501, 1, 9001, "SYN-RAW-001", "Frozen fillet block"),
        order_line_row(9501, 2, 9002, "SYN-RAW-002", "Chilled fillet block"),
    ]
    connection, calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[order_row()], lines]
    )
    request = plant_lookups.parse_order_request(
        order=9501,
        code="SYN-ORD-101",
        query="alpha",
        material=9001,
        material_code="SYN-RAW-001",
        page=1,
        page_size=5,
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").order_lookup(request)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    statement, params = executed[0]
    assert "FROM dbo.proc_orders AS o" in statement
    assert "o.active = 1" in statement
    assert "o.[order] = ?" in statement
    assert "(o.code = ? OR o.extcode = ?)" in statement
    assert (
        "(o.code LIKE ? ESCAPE '\\' OR o.name LIKE ? ESCAPE '\\'"
        " OR o.extcode LIKE ? ESCAPE '\\')"
        in statement
    )
    assert (
        "EXISTS (SELECT 1 FROM dbo.proc_orderl AS ol"
        " WHERE ol.[order] = o.[order] AND ol.material = ?)"
        in statement
    )
    assert (
        "EXISTS (SELECT 1 FROM dbo.proc_orderl AS ol"
        " INNER JOIN dbo.proc_materials AS pm ON pm.material = ol.material"
        " WHERE ol.[order] = o.[order] AND (pm.code = ? OR pm.extcode = ?))"
        in statement
    )
    assert (
        "ORDER BY o.modified DESC, o.[order] DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        in statement
    )
    assert "alpha" not in statement
    assert "SYN-ORD-101" not in statement
    assert params == [
        9501,
        "SYN-ORD-101",
        "SYN-ORD-101",
        "%alpha%",
        "%alpha%",
        "%alpha%",
        9001,
        "SYN-RAW-001",
        "SYN-RAW-001",
        0,
        6,
    ]
    line_statement, line_params = executed[1]
    assert "FROM dbo.proc_orderl AS ol" in line_statement
    assert (
        "LEFT JOIN dbo.proc_materials AS pm ON pm.material = ol.material"
        in line_statement
    )
    assert "WHERE ol.[order] IN (?)" in line_statement
    assert "ORDER BY ol.[order], ol.sequence, ol.id" in line_statement
    assert line_params == [9501]
    assert connection.cursor_instance.fetchmany_limits == [6]
    assert connection.cursor_instance.timeouts == [
        adapter.QUERY_TIMEOUT,
        adapter.QUERY_TIMEOUT,
    ]
    assert has_more is False
    assert len(records) == 1
    record = records[0]
    assert record.order == 9501
    assert record.code == "SYN-ORD-101"
    assert record.name == "Synthetic order alpha"
    assert record.extcode == "EXT-ORD-101"
    assert record.active is True
    assert record.orderstatus == 1
    assert record.ordertype == 1
    assert record.priority == 1
    assert record.validfrom == "2026-02-01T00:00:00"
    assert record.validto == "2026-02-28T00:00:00"
    assert record.begtime == "2026-02-01T08:00:00"
    assert record.endtime == "2026-02-01T16:00:00"
    assert record.dispatchtime == "2026-02-01T17:00:00"
    assert record.amount == 120.0
    assert record.curamount == 20.0
    assert record.pndamount == 100.0
    assert record.completepercentage == 16.67
    assert record.modified == "2026-02-10T10:00:00"
    assert record.lines_truncated is False
    assert len(record.lines) == 2
    first = record.lines[0]
    assert first.sequence == 1
    assert first.material == 9001
    assert first.material_code == "SYN-RAW-001"
    assert first.material_name == "Frozen fillet block"
    assert first.olstatus == 1
    assert first.amount == 120.0
    assert first.curamount == 20.0
    assert first.pndamount == 100.0
    assert first.completepercentage == 16.67
    assert first.sourcelot == 8801
    assert first.bom == 9100
    assert first.prdaymin == 1
    assert first.prdaymax == 5
    assert first.expire1 == 30
    assert first.packsize == 6
    assert record.lines[1].material == 9002
    assert record.lines[1].material_code == "SYN-RAW-002"


def test_order_lookup_truncates_lines_per_order(monkeypatch):
    orders = [order_row(9502, "SYN-ORD-102"), order_row(9501, "SYN-ORD-101")]
    lines = [order_line_row(9502, sequence) for sequence in range(1, 102)] + [
        order_line_row(9501, 1),
        order_line_row(9501, 2),
    ]
    _connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[orders, lines]
    )

    records, _has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").order_lookup(
        plant_lookups.parse_order_request(page_size=5)
    )

    assert records[0].order == 9502
    assert len(records[0].lines) == plant_lookups.MAX_LINES_PER_ORDER
    assert records[0].lines_truncated is True
    assert records[1].order == 9501
    assert len(records[1].lines) == 2
    assert records[1].lines_truncated is False


def test_order_lookup_skips_lines_query_when_disabled_or_empty(monkeypatch):
    connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[order_row()]]
    )

    records, _has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").order_lookup(
        plant_lookups.parse_order_request(include_lines=False)
    )

    assert len(connection.cursor_instance.executed) == 1
    assert records[0].lines == ()
    assert records[0].lines_truncated is False

    empty_connection, _calls = install_sequenced_pyodbc(monkeypatch, row_sets=[[]])
    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").order_lookup(
        plant_lookups.parse_order_request(include_lines=True)
    )

    assert records == []
    assert has_more is False
    assert len(empty_connection.cursor_instance.executed) == 1


def test_order_lookup_chunks_line_ids_at_two_hundred(monkeypatch):
    orders = [
        order_row(9500 + index, f"SYN-ORD-{index:03d}") for index in range(1, 206)
    ]
    connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[orders, [], []]
    )
    request = plant_lookups.OrderLookupRequest(
        order=None,
        code=None,
        material=None,
        material_code=None,
        query=None,
        active_only=True,
        include_lines=True,
        page=1,
        page_size=205,
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").order_lookup(request)

    assert has_more is False
    assert len(records) == 205
    executed = connection.cursor_instance.executed
    assert len(executed) == 3
    assert executed[1][1] == list(range(9501, 9701))
    assert executed[2][1] == list(range(9701, 9706))


def test_lot_lookup_parameterizes_filters_and_orders_by_created(monkeypatch):
    connection, calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[lot_row()]]
    )
    request = plant_lookups.parse_lot_request(
        lot=9701, code="SYN-LOT-001", query="CERT_50%", page=1, page_size=10
    )

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").lot_lookup(request)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    statement, params = executed[0]
    assert "FROM dbo.proc_lots AS l" in statement
    assert "l.active = 1" not in statement
    assert "l.lot = ?" in statement
    assert "(l.code = ? OR l.extcode = ?)" in statement
    assert (
        "(l.code LIKE ? ESCAPE '\\' OR l.name LIKE ? ESCAPE '\\'"
        " OR l.extcode LIKE ? ESCAPE '\\' OR l.cus_ncert LIKE ? ESCAPE '\\')"
        in statement
    )
    assert (
        "ORDER BY l.created DESC, l.lot DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        in statement
    )
    assert params == [
        9701,
        "SYN-LOT-001",
        "SYN-LOT-001",
        "%CERT\\_50\\%%",
        "%CERT\\_50\\%%",
        "%CERT\\_50\\%%",
        "%CERT\\_50\\%%",
        0,
        11,
    ]
    assert connection.cursor_instance.fetchmany_limits == [11]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert has_more is False
    assert len(records) == 1
    record = records[0]
    assert record.lot == 9701
    assert record.code == "SYN-LOT-001"
    assert record.name == "Synthetic raw lot one"
    assert record.shname == "Lot one"
    assert record.extcode == "EXT-LOT-001"
    assert record.active is True
    assert record.lotstatus == 1
    assert record.lottype == 1
    assert record.created == "2026-02-01T08:00:00"
    assert record.modified == "2026-02-02T08:00:00"
    assert record.begtime == "2026-02-01T08:00:00"
    assert record.endtime is None
    assert record.validfrom == "2026-02-01T00:00:00"
    assert record.validto == "2026-02-28T00:00:00"
    assert record.bom == 9100
    assert record.expectedcount == 100.0
    assert record.currentcount == 40.0
    assert record.cus_ncert == "CERT-001"
    assert record.plot == "PLOT-A"


def test_lot_lookup_active_only_and_unfiltered_params(monkeypatch):
    connection, _calls = install_sequenced_pyodbc(monkeypatch, row_sets=[[]])

    records, has_more = adapter.SqlCatalog("DRIVER={x};SERVER=s").lot_lookup(
        plant_lookups.parse_lot_request(active_only=True)
    )

    statement, params = connection.cursor_instance.executed[0]
    assert "l.active = 1" in statement
    assert params == [0, 26]
    assert records == []
    assert has_more is False

    unfiltered_connection, _calls = install_sequenced_pyodbc(
        monkeypatch, row_sets=[[lot_row()]]
    )
    adapter.SqlCatalog("DRIVER={x};SERVER=s").lot_lookup(
        plant_lookups.parse_lot_request(active_only=False)
    )
    statement, params = unfiltered_connection.cursor_instance.executed[0]
    assert " WHERE " not in statement
    assert params == [0, 26]


@pytest.mark.parametrize(
    "method, lookup_request",
    [
        ("material_lookup", plant_lookups.parse_material_request()),
        ("order_lookup", plant_lookups.parse_order_request()),
        ("lot_lookup", plant_lookups.parse_lot_request()),
    ],
)
def test_plant_lookup_failures_are_redacted(
    monkeypatch, method, lookup_request
):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT m.code FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        getattr(adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql"), method)(
            lookup_request
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_lots_by_ids_returns_empty_without_database_calls(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.lots_by_ids([]) == []
    assert catalog.lots_by_ids([0, -1]) == []
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_lots_by_ids_parameterizes_deduplicated_positive_ids(monkeypatch):
    rows = [lot_row(9701), lot_row(9702)]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    records = adapter.SqlCatalog("DRIVER={x};SERVER=s").lots_by_ids(
        [9701, 9702, 9701, 9702]
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    statement, params = executed[0]
    assert "FROM dbo.proc_lots AS l" in statement
    assert "WHERE l.lot IN (?, ?)" in statement
    assert "ORDER BY l.lot" in statement
    assert params == [9701, 9702]
    assert [record.lot for record in records] == [9701, 9702]
    assert records[0].code == "SYN-LOT-001"
    assert records[1].cus_ncert == "CERT-001"
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]


PLANT_TZ = timezone(timedelta(hours=-3))
SCALE_START = datetime(2026, 12, 14, 12, 30, tzinfo=PLANT_TZ)
SCALE_END = datetime(2026, 12, 14, 16, 35, tzinfo=PLANT_TZ)


def test_scale_events_requires_env_opt_in_without_reads(monkeypatch):
    monkeypatch.delenv("INNOVA_SCALE_LOGS", raising=False)
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.scale_events_available() is False
    with pytest.raises(adapter.CatalogUnavailable) as caught:
        catalog.scale_events(SCALE_START, SCALE_END, 11)

    assert "INNOVA_SCALE_LOGS" in str(caught.value)
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_scale_events_opt_out_through_search_reports_unavailable_without_read(
    monkeypatch,
):
    monkeypatch.delenv("INNOVA_SCALE_LOGS", raising=False)
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    result = search_incidents(
        catalog.scale_events,
        "2026-12-14T12:30:00-03:00",
        "2026-12-14T16:35:00-03:00",
    )

    assert result["status"] == "source_unavailable"
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_scale_events_reads_fixed_parameterized_base_log_query(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    rows = [
        (1042, datetime(2026, 12, 14, 12, 31, 5), "sql_datetime_conversion"),
        (1043, datetime(2026, 12, 14, 12, 32), None),
    ]
    connection, calls = install_fake_pyodbc(
        monkeypatch, rows=rows, bounds_rows=rows
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.scale_events_available() is True
    events = catalog.scale_events(SCALE_START, SCALE_END, 11)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert executed[0][0] == (
        "SELECT MIN(id), MAX(id) FROM dbo.base_log WITH (NOLOCK)"
    )
    statement, params = executed[-1]
    assert statement.startswith("SELECT TOP (?) b.id, b.regtime")
    assert (
        "CASE WHEN b.info LIKE"
        " '%Conversion failed when converting date and/or time"
        " from character string%'"
        " THEN 'sql_datetime_conversion' ELSE NULL END"
    ) in statement
    assert "FROM dbo.base_log AS b" in statement
    assert (
        "WHERE b.id BETWEEN ? AND ? AND b.regtime >= ? AND b.regtime < ?"
        in statement
    )
    assert "b.obj LIKE '%M2200TerminalController.%'" in statement
    assert "b.message LIKE '%ScriptingError%'" in statement
    assert "ORDER BY b.regtime, b.id" in statement
    assert params == [
        11,
        1042,
        1043,
        datetime(2026, 12, 14, 12, 30),
        datetime(2026, 12, 14, 16, 35),
    ]
    assert all(param.tzinfo is None for param in params[3:])
    assert connection.cursor_instance.fetchmany_limits == [11]
    assert connection.cursor_instance.timeouts == (
        [adapter.QUERY_TIMEOUT] * len(executed)
    )
    assert len(events) == 2
    assert events[0].time == datetime(2026, 12, 14, 12, 31, 5, tzinfo=PLANT_TZ)
    assert events[0].time.utcoffset() == timedelta(hours=-3)
    assert events[0].event_ref == "1042"
    assert events[0].asset_code is None
    assert events[0].message == (
        "Failed executing operation set, result is ScriptingError"
    )
    assert events[0].evidence_code == "sql_datetime_conversion"
    assert events[1].evidence_code is None


def test_scale_events_converts_window_to_naive_plant_time(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    bounds_rows = [
        (10, datetime(2026, 12, 14, 12, 20)),
        (20, datetime(2026, 12, 14, 12, 40)),
        (30, datetime(2026, 12, 14, 17, 0)),
    ]
    connection, _calls = install_fake_pyodbc(
        monkeypatch, rows=[], bounds_rows=bounds_rows
    )
    utc = timezone.utc

    adapter.SqlCatalog("DRIVER={x};SERVER=s").scale_events(
        datetime(2026, 12, 14, 15, 30, tzinfo=utc),
        datetime(2026, 12, 14, 19, 35, tzinfo=utc),
        6,
    )

    _statement, params = connection.cursor_instance.executed[-1]
    assert params == [
        6,
        10,
        30,
        datetime(2026, 12, 14, 12, 30),
        datetime(2026, 12, 14, 16, 35),
    ]


def test_scale_events_skips_read_when_id_bounds_are_absent(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    rows = [(1042, datetime(2026, 12, 14, 12, 31), "sql_datetime_conversion")]
    connection, _calls = install_fake_pyodbc(
        monkeypatch, rows=rows, bounds_rows=[]
    )

    result = adapter.SqlCatalog("DRIVER={x};SERVER=s").scale_events(
        SCALE_START, SCALE_END, 5
    )

    assert result == ()
    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    assert executed[0][0] == (
        "SELECT MIN(id), MAX(id) FROM dbo.base_log WITH (NOLOCK)"
    )
    assert connection.cursor_instance.fetchmany_limits == []


def test_scale_events_ignores_unrecognized_evidence_text(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    sentinel = "RAW_INFO_SENTINEL_42"
    rows = [(1042, datetime(2026, 12, 14, 12, 31), sentinel)]
    install_fake_pyodbc(monkeypatch, rows=rows, bounds_rows=rows)

    events = adapter.SqlCatalog("DRIVER={x};SERVER=s").scale_events(
        SCALE_START, SCALE_END, 5
    )

    assert events[0].evidence_code is None
    assert sentinel not in repr(events)


def test_scale_events_failure_is_redacted(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT TOP (?) b.id FROM dbo.base_log server innova-sql login failed",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").scale_events(
            SCALE_START, SCALE_END, 5
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "base_log" not in message
    assert "innova-sql" not in message


@pytest.mark.parametrize("value", [0, -1, True, "3", 1.5, 102])
def test_scale_events_rejects_invalid_limit_before_read(monkeypatch, value):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").scale_events(
            SCALE_START, SCALE_END, value
        )

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_lots_by_ids_rejects_non_integer_identifiers(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").lots_by_ids([True])
    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").lots_by_ids(["9701"])

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_lots_by_ids_chunks_at_two_hundred(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])
    ids = list(range(1, 206))

    assert adapter.SqlCatalog("DRIVER={x};SERVER=s").lots_by_ids(ids) == []

    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    assert executed[0][1] == ids[:200]
    assert executed[1][1] == ids[200:]
    assert executed[0][0].count("?") == 200
    assert executed[1][0].count("?") == 5
    assert executed[0][0].startswith("SELECT l.lot")
    assert "ORDER BY l.lot" in executed[0][0]


def test_lots_by_ids_failure_is_redacted(monkeypatch):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT l.lot FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").lots_by_ids([9701])

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_orders_by_source_lots_returns_empty_without_database_calls(monkeypatch):
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    assert adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots([]) == []
    assert adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(
        [0, -5]
    ) == []
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_orders_by_source_lots_parameterizes_and_shapes_rows(monkeypatch):
    rows = [
        (
            8801,
            9501,
            "SYN-ORD-101",
            Decimal("120.00"),
            Decimal("20.00"),
            Decimal("100.00"),
        ),
        (
            8802,
            9502,
            "SYN-ORD-102",
            Decimal("5.50"),
            Decimal("1.25"),
            Decimal("4.25"),
        ),
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)

    payload = adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(
        [8801, 8802, 8801]
    )

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    statement, params = executed[0]
    assert "FROM dbo.proc_orderl AS ol" in statement
    assert (
        "INNER JOIN dbo.proc_orders AS o ON o.[order] = ol.[order]"
        in statement
    )
    assert "WHERE ol.sourcelot IN (?, ?)" in statement
    assert (
        "ORDER BY ol.sourcelot, o.[order], ol.sequence" in statement
    )
    assert params == [8801, 8802]
    assert payload == [
        {
            "sourcelot": 8801,
            "order": 9501,
            "order_code": "SYN-ORD-101",
            "amount": 120.0,
            "curamount": 20.0,
            "pndamount": 100.0,
        },
        {
            "sourcelot": 8802,
            "order": 9502,
            "order_code": "SYN-ORD-102",
            "amount": 5.5,
            "curamount": 1.25,
            "pndamount": 4.25,
        },
    ]


def test_orders_by_source_lots_chunks_at_two_hundred(monkeypatch):
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=[])
    ids = list(range(1, 202))

    assert (
        adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(ids) == []
    )

    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    assert executed[0][1] == ids[:200]
    assert executed[1][1] == ids[200:]
    assert executed[0][0].count("?") == 200
    assert executed[1][0].count("?") == 1


def test_orders_by_source_lots_failure_is_redacted(monkeypatch):
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT ol.[order] FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").orders_by_source_lots(
            [8801]
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def source_order_rows(lot, start, count):
    return [
        (
            lot,
            9500 + start + index,
            f"SYN-ORD-{start + index:04d}",
            Decimal("1.25"),
            Decimal("0.50"),
            Decimal("0.75"),
        )
        for index in range(count)
    ]


def test_orders_by_source_lots_uses_top_and_fetchmany_for_exact_2000(
    monkeypatch,
):
    rows = source_order_rows(8801, 0, 2000)
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=rows)

    payload = adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(
        [8801]
    )

    assert len(payload) == 2000
    assert payload[0]["sourcelot"] == 8801
    assert payload[-1]["order"] == 11499
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT TOP (2001) ")
    assert params == [8801]
    assert connection.cursor_instance.fetchmany_limits == [2001]


def test_orders_by_source_lots_rejects_2001_rows_as_order_line_limit(
    monkeypatch,
):
    rows = source_order_rows(8801, 0, 2001)
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=rows)

    with pytest.raises(Exception) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots([8801])

    assert isinstance(caught.value, adapter.OrderLineLimitError)
    assert caught.value.code == "order_line_limit"
    message = str(caught.value)
    assert "2000" in message
    assert "narrow" in message.lower()
    assert "filter" in message.lower()
    assert "SELECT" not in message
    assert "innova" not in message.lower()
    assert connection.cursor_instance.fetchmany_limits == [2001]


def test_orders_by_source_lots_accepts_exact_2000_across_chunks(monkeypatch):
    ids = list(range(1, 202))
    pages = [
        source_order_rows(ids[0], 0, 1500),
        source_order_rows(ids[200], 1500, 500),
    ]
    connection, _calls = install_fake_pyodbc(monkeypatch, pages=pages)

    payload = adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(
        ids
    )

    assert len(payload) == 2000
    executed = connection.cursor_instance.executed
    assert len(executed) == 2
    assert executed[0][1] == ids[:200]
    assert executed[1][1] == ids[200:]
    assert executed[0][0].startswith("SELECT TOP (2001) ")
    assert executed[1][0].startswith("SELECT TOP (501) ")
    assert connection.cursor_instance.fetchmany_limits == [2001, 501]


@pytest.mark.parametrize("split", [(1500, 501), (2000, 1)])
def test_orders_by_source_lots_rejects_overflow_across_chunks(
    monkeypatch, split
):
    ids = list(range(1, 202))
    first_count, second_count = split
    pages = [
        source_order_rows(ids[0], 0, first_count),
        source_order_rows(ids[200], first_count, second_count),
    ]
    connection, _calls = install_fake_pyodbc(monkeypatch, pages=pages)

    with pytest.raises(Exception) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=s").orders_by_source_lots(ids)

    assert isinstance(caught.value, adapter.OrderLineLimitError)
    assert caught.value.code == "order_line_limit"
    assert connection.cursor_instance.fetchmany_limits == [
        2001,
        2001 - first_count,
    ]


def test_demo_catalog_serves_lots_by_ids_and_orders_by_source_lot():
    demo = DemoCatalog()

    lots = demo.lots_by_ids([9701, 9702, 9701])
    assert [record.lot for record in lots] == [9701, 9702]
    assert lots[0].code == "SYN-LOT-001"
    assert demo.lots_by_ids([]) == []

    orders = demo.orders_by_source_lots([8801])
    assert len(orders) == 2
    assert {row["order"] for row in orders} == {9501, 9503}
    assert all(row["sourcelot"] == 8801 for row in orders)
    assert all(row["order_code"].startswith("SYN-ORD-") for row in orders)
    assert demo.orders_by_source_lots([]) == []


def test_device_inventory_requires_env_opt_in_without_reads(monkeypatch):
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = devices.parse_device_request()

    assert catalog.device_inventory_available() is False
    with pytest.raises(adapter.CatalogUnavailable) as caught:
        catalog.device_inventory(request)

    assert "INNOVA_DEVICES" in str(caught.value)
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_device_inventory_rejects_invalid_request_before_read(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    request = devices.DeviceInventoryRequest(
        query=None,
        device_id=None,
        include_inactive=False,
        after_id=0,
        max_rows=101,
    )

    with pytest.raises(ValueError):
        adapter.SqlCatalog("DRIVER={x};SERVER=s").device_inventory(request)

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_device_inventory_reads_fixed_parameterized_query(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    rows = [
        (101, "Synthetic Balanza Uno", True, 4, "10.1.2.3"),
        (102, "Synthetic Balanza Dos", True, 4, "device-host.local"),
        (103, "Synthetic Balanza Tres", True, 4, "10.1.2.5"),
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = devices.parse_device_request(
        query="Balanza",
        after_id=100,
        max_rows=2,
    )

    assert catalog.device_inventory_available() is True
    records, has_more = catalog.device_inventory(request)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT TOP (?) d.device, d.name, d.active,")
    assert "FROM dbo.base_devices AS d" in statement
    assert "d.device > ?" in statement
    assert "d.active = 1" in statement
    assert "CHARINDEX(?, d.name) > 0" in statement
    assert "ORDER BY d.device" in statement
    assert params == [3, 100, "Balanza"]
    assert connection.cursor_instance.fetchmany_limits == [3]
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    assert has_more is True
    assert [record.device_id for record in records] == [101, 102]
    assert records[0].name == "Synthetic Balanza Uno"
    assert records[0].active is True
    assert records[0].devicetype == 4
    assert records[0].address == "10.1.2.3"
    assert records[1].address is None
    assert "device-host.local" not in repr(records)


def test_device_inventory_include_inactive_and_exact_device_filters(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    rows = [(7, "Synthetic Device", False, 2, "10.0.0.7")]
    connection, _calls = install_fake_pyodbc(monkeypatch, rows=rows)
    request = devices.parse_device_request(
        device_id=7,
        include_inactive=True,
        max_rows=1,
    )

    records, has_more = adapter.SqlCatalog(
        "DRIVER={x};SERVER=s"
    ).device_inventory(request)

    statement, params = connection.cursor_instance.executed[0]
    assert "d.active = 1" not in statement
    assert "d.device = ?" in statement
    assert "CHARINDEX(?, d.name)" not in statement
    assert params == [2, 0, 7]
    assert connection.cursor_instance.fetchmany_limits == [2]
    assert has_more is False
    assert records == [
        devices.DeviceRecord(
            device_id=7,
            name="Synthetic Device",
            active=False,
            devicetype=2,
            address="10.0.0.7",
        )
    ]


def test_device_inventory_failure_is_redacted(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    install_fake_pyodbc(
        monkeypatch,
        error=(
            "SELECT TOP (?) d.device FROM dbo.base_devices server innova-sql"
            " login failed"
        ),
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").device_inventory(
            devices.parse_device_request()
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "base_devices" not in message
    assert "innova-sql" not in message


def test_device_status_requires_env_opt_in_without_reads(monkeypatch):
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.device_status_available() is False
    with pytest.raises(device_status.DeviceStatusError) as caught:
        catalog.device_status(1001)

    assert caught.value.code == "source_unavailable"
    assert calls == []
    assert connection.cursor_instance.executed == []


@pytest.mark.parametrize(
    "value", [True, False, 0, -1, 2147483648, "1001", 1001.0, None]
)
def test_device_status_rejects_invalid_id_before_read(monkeypatch, value):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    with pytest.raises(device_status.DeviceStatusError) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=s").device_status(value)

    assert caught.value.code == "invalid_device_id"
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_device_status_reads_fixed_parameterized_query(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    event_time = datetime(2026, 1, 15, 12, 0)
    rows = [
        (
            1001,
            "SYN-DEV-001",
            "Synthetic label printer",
            "Label printer",
            "EXT-DEV-001",
            True,
            True,
            "Online printer not responding",
            77,
            event_time,
            3,
        )
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.device_status_available() is True
    result = catalog.device_status(1001)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT TOP (2)")
    assert "FROM dbo.base_devices d" in statement
    assert "LEFT JOIN dbo.proc_printerstatus p ON p.device = d.device" in statement
    assert "WHERE d.device = ?" in statement
    assert params == [1001]
    assert connection.cursor_instance.fetchmany_limits == [2]
    assert result == {
        "device": {
            "device": 1001,
            "code": "SYN-DEV-001",
            "name": "Synthetic label printer",
            "shname": "Label printer",
            "extcode": "EXT-DEV-001",
            "active": True,
        },
        "printer": {
            "statusok": True,
            "statustext": "Online printer not responding",
        },
        "events": [{"id": 77, "regtime": event_time, "status": 3}],
    }


def test_device_status_masks_unknown_printer_text(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    sentinel = "SYN-RAW-PRINTER-SECRET"
    rows = [
        (
            1001,
            "SYN-DEV-001",
            "Synthetic label printer",
            "Label printer",
            None,
            True,
            False,
            sentinel,
            None,
            None,
            None,
        )
    ]
    install_fake_pyodbc(monkeypatch, rows=rows)

    result = adapter.SqlCatalog("DRIVER={x};SERVER=s").device_status(1001)

    assert result["printer"] == {"statusok": False, "statustext": None}
    assert result["events"] == []
    assert sentinel not in repr(result)


def test_device_status_failure_is_redacted(monkeypatch):
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    install_fake_pyodbc(
        monkeypatch,
        error=(
            "SELECT TOP (2) d.device FROM dbo.base_devices server innova-sql"
            " login failed"
        ),
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").device_status(1001)

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "SELECT" not in message
    assert "base_devices" not in message
    assert "innova-sql" not in message


SAP_START = datetime(2026, 12, 15, 10, 30, tzinfo=PLANT_TZ)
SAP_END = datetime(2026, 12, 15, 10, 56, tzinfo=PLANT_TZ)


def test_sap_packing_requires_env_opt_in_without_reads(monkeypatch):
    monkeypatch.delenv(sap_packing.SAP_PACKING_ENV, raising=False)
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.sap_packing_available() is False
    with pytest.raises(adapter.CatalogUnavailable) as caught:
        catalog.sap_packing_records(SAP_START, SAP_END, 500)

    assert "INNOVA_SAP_PACKING" in str(caught.value)
    assert calls == []
    assert connection.cursor_instance.executed == []


def test_sap_packing_reads_fixed_parameterized_proc_packs_query(monkeypatch):
    monkeypatch.setenv(sap_packing.SAP_PACKING_ENV, "1")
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
    ]
    connection, calls = install_fake_pyodbc(monkeypatch, rows=rows)
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    assert catalog.sap_packing_available() is True
    records, truncated = catalog.sap_packing_records(SAP_START, SAP_END, 500)

    assert calls[0][1] == {"readonly": True, "timeout": adapter.CONNECTION_TIMEOUT}
    assert connection.timeout == adapter.QUERY_TIMEOUT
    assert connection.cursor_instance.timeouts == [adapter.QUERY_TIMEOUT]
    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT TOP (?)")
    assert "FROM dbo.proc_packs AS p" in statement
    assert "WHERE p.regtime >= ? AND p.regtime < ?" in statement
    assert "ORDER BY p.regtime, p.id" in statement
    assert "itgr_wsstaging" not in statement.lower()
    assert "proc_unitoplog" not in statement.lower()
    assert "cus_sapbarcode" not in statement.lower()
    assert params == [
        501,
        datetime(2026, 12, 15, 10, 30),
        datetime(2026, 12, 15, 10, 56),
    ]
    assert connection.cursor_instance.fetchmany_limits == [501]
    assert truncated is False
    assert len(records) == 2
    assert records[0].pack_id == 1
    assert records[0].regtime == datetime(2026, 12, 15, 10, 35, tzinfo=PLANT_TZ)
    assert records[0].station_id == 201
    assert records[0].lot_code == "SYN-LOT-901"
    assert records[0].material_code == "SYN-MAT-A"
    assert records[0].reason_code == "ok"
    assert records[1].reason_code == "sap_program_or_inconsistency"


def test_sap_packing_timeout_maps_to_timeout_error(monkeypatch):
    monkeypatch.setenv(sap_packing.SAP_PACKING_ENV, "1")
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})

    def connect(connection_string, **kwargs):
        raise module.OperationalError("[HYT00] Query timeout expired innova-sql")

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)

    with pytest.raises(TimeoutError) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").sap_packing_records(
            SAP_START, SAP_END, 10
        )

    assert "innova-sql" not in str(caught.value)
    assert "HYT00" not in str(caught.value)


def test_sap_packing_failure_is_redacted(monkeypatch):
    monkeypatch.setenv(sap_packing.SAP_PACKING_ENV, "1")
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT dbo.proc_packs server innova-sql login failed secret",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").sap_packing_records(
            SAP_START, SAP_END, 10
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "proc_packs" not in message
    assert "innova-sql" not in message
    assert "secret" not in message


@pytest.mark.parametrize(
    "start, end, max_rows, code",
    [
        (SAP_START, SAP_END, True, "invalid_limit"),
        (SAP_START, SAP_END, 0, "invalid_limit"),
        (SAP_START, SAP_END, 2001, "invalid_limit"),
        (SAP_START, SAP_START, 10, "invalid_window"),
        (
            SAP_START,
            datetime(2026, 12, 15, 16, 30, 1, tzinfo=PLANT_TZ),
            10,
            "invalid_window",
        ),
    ],
)
def test_sap_packing_validates_before_read(monkeypatch, start, end, max_rows, code):
    monkeypatch.setenv(sap_packing.SAP_PACKING_ENV, "1")
    connection, calls = install_fake_pyodbc(monkeypatch, rows=[])

    with pytest.raises(sap_packing.SapPackingError) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=s").sap_packing_records(
            start, end, max_rows
        )

    assert caught.value.code == code
    assert calls == []
    assert connection.cursor_instance.executed == []


_ADAPTER_LOG_START = datetime(2026, 12, 15, 10, 30)
_ADAPTER_LOG_END = datetime(2026, 12, 15, 10, 50)


def _bounds_then_rows(rows, *, branches=1):
    pages = []
    for _ in range(branches):
        pages.extend(
            [
                [(10, 10)],
                [(10, _ADAPTER_LOG_START)],
                [(10, _ADAPTER_LOG_START)],
                rows,
            ]
        )
    return pages


def _system_log_rows(count):
    return [
        (
            100 + index,
            datetime(2026, 12, 15, 10, 34),
            1,
            "App",
            "Obj",
            "Message",
            "Info",
        )
        for index in range(count)
    ]


def _alarm_rows(count):
    return [
        (
            100 + index,
            datetime(2026, 12, 15, 10, 34),
            301,
            "CODE",
            "Name",
            2,
            bool(index % 2),
            index,
            "OK",
        )
        for index in range(count)
    ]


def _device_log_rows(count):
    return [
        (
            200 + index,
            datetime(2026, 12, 15, 10, 34),
            101,
            "Printer",
            2,
            index % 2,
        )
        for index in range(count)
    ]


def test_system_log_errors_escapes_like_wildcards_in_obj_filter(monkeypatch):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    connection, _calls = install_fake_pyodbc(
        monkeypatch, pages=_bounds_then_rows(_system_log_rows(1))
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    records, truncated = catalog.system_log_errors(
        _ADAPTER_LOG_START,
        _ADAPTER_LOG_END,
        2,
        obj_contains="50%_x[y]",
    )

    assert len(records) == 1
    assert truncated is False
    statement, params = next(
        (statement, params)
        for statement, params in connection.cursor_instance.executed
        if statement.startswith("SELECT TOP (?)")
    )
    assert "AND obj LIKE ? ESCAPE '\\'" in statement
    assert params[-1] == "%50\\%\\_x\\[y]%"


@pytest.mark.parametrize("extra_rows, expected_truncated", [(0, False), (1, True)])
def test_system_log_errors_detects_truncation_with_lookahead(
    monkeypatch, extra_rows, expected_truncated
):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    max_rows = 2
    scan_limit = min(max(max_rows * 4, max_rows + 1), 500)
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        pages=_bounds_then_rows(_system_log_rows(scan_limit + extra_rows)),
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")

    records, truncated = catalog.system_log_errors(
        _ADAPTER_LOG_START, _ADAPTER_LOG_END, max_rows
    )

    assert truncated is expected_truncated
    assert len(records) == scan_limit
    statement, params = next(
        (statement, params)
        for statement, params in connection.cursor_instance.executed
        if statement.startswith("SELECT TOP (?)")
    )
    assert params[0] == scan_limit + 1
    assert connection.cursor_instance.fetchmany_limits == [scan_limit + 1]


@pytest.mark.parametrize(
    "source, records_field, row_builder",
    [
        ("alarms", "alarm_records", _alarm_rows),
        ("device_log", "device_records", _device_log_rows),
    ],
)
@pytest.mark.parametrize("extra_rows, expected_truncated", [(0, False), (1, True)])
def test_device_alarm_errors_detects_truncation_with_lookahead(
    monkeypatch,
    source,
    records_field,
    row_builder,
    extra_rows,
    expected_truncated,
):
    monkeypatch.setenv("INNOVA_ALARM_LOGS", "1")
    max_rows = 2
    scan_limit = min(max(max_rows * 4, max_rows + 1), 500)
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        pages=_bounds_then_rows(row_builder(scan_limit + extra_rows)),
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = DeviceAlarmErrorsRequest(
        start=_ADAPTER_LOG_START,
        end=_ADAPTER_LOG_END,
        source=source,
        max_rows=max_rows,
    )

    payload = catalog.device_alarm_errors(request)

    assert payload["truncated"] is expected_truncated
    assert len(payload[records_field]) == scan_limit
    statement, params = next(
        (statement, params)
        for statement, params in connection.cursor_instance.executed
        if statement.startswith("SELECT TOP (?)")
    )
    assert params[0] == scan_limit + 1
    assert connection.cursor_instance.fetchmany_limits == [scan_limit + 1]


def _prepared_report_for_close_probe():
    spec = replace(
        report_runner.APPROVED_EXECUTION_SPECS[285],
        approved_output_columns=("value",),
    )
    return report_runner.PreparedReportRun(
        spec=spec,
        sql="SELECT 1 AS value",
        params=(),
        sql_sha256="0" * 64,
        request=types.SimpleNamespace(max_rows=5),
        node_count=1,
    )


def _catalog_close_probe(monkeypatch, path, *, execute_error=None):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    monkeypatch.setenv("INNOVA_ALARM_LOGS", "1")
    description = None
    pages = None
    if path == "system_log_errors":
        pages = _bounds_then_rows(_system_log_rows(1))
    elif path == "device_alarm_errors":
        pages = _bounds_then_rows(_alarm_rows(1))
    elif path == "execute_readonly":
        description = [("lot",)]
    elif path == "execute_approved_report":
        description = [("value",)]
    elif path == "product_360":
        description = [
            (name,) for name in adapter._PRODUCT_360_MATERIAL_COLUMN_NAMES
        ]
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        description=description,
        pages=pages,
        execute_error=execute_error,
    )
    catalog = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    if path == "menu":
        call = catalog.menu
    elif path == "execute_readonly":
        call = lambda: catalog.execute_readonly(
            "SELECT l.lot FROM synthetic AS l", max_rows=5
        )
    elif path == "system_log_errors":
        call = lambda: catalog.system_log_errors(
            _ADAPTER_LOG_START, _ADAPTER_LOG_END, 2
        )
    elif path == "device_alarm_errors":
        request = DeviceAlarmErrorsRequest(
            start=_ADAPTER_LOG_START,
            end=_ADAPTER_LOG_END,
            source="alarms",
            max_rows=2,
        )
        call = lambda: catalog.device_alarm_errors(request)
    elif path == "execute_approved_report":
        prepared = _prepared_report_for_close_probe()
        call = lambda: catalog.execute_approved_report(prepared)
    elif path == "product_360":
        request = Product360Request(
            material_id=9001,
            code=None,
            customer_id=None,
            include_packaging=False,
            include_content_specs=False,
            include_layouts=False,
            max_children=1,
        )
        call = lambda: catalog.product_360(request)
    else:
        raise AssertionError(f"unknown path: {path}")
    return connection, call


_CLOSE_PROBE_PATHS = (
    "menu",
    "execute_readonly",
    "system_log_errors",
    "device_alarm_errors",
    "execute_approved_report",
    "product_360",
)


@pytest.mark.parametrize("path", _CLOSE_PROBE_PATHS)
def test_catalog_read_closes_connection_on_success(monkeypatch, path):
    connection, call = _catalog_close_probe(monkeypatch, path)

    call()

    assert connection.close_calls == 1


@pytest.mark.parametrize("path", _CLOSE_PROBE_PATHS)
def test_catalog_read_closes_connection_when_execute_raises(monkeypatch, path):
    connection, call = _catalog_close_probe(
        monkeypatch, path, execute_error="simulated execute failure"
    )

    with pytest.raises(adapter.CatalogUnavailable):
        call()

    assert connection.close_calls == 1
