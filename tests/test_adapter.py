import sys
import types
from datetime import date, datetime
from decimal import Decimal

import pytest

from innova_reader import adapter
from innova_reader.demo import DemoCatalog


class FakeCursor:
    def __init__(self, rows, connection=None, description=None):
        self.rows = rows
        self.connection = connection
        self.description = description
        self.executed = []
        self.timeouts = []
        self.fetchmany_limits = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        self.timeouts.append(
            self.connection.timeout if self.connection is not None else None
        )

    def fetchall(self):
        return self.rows

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self.rows[:size]


class FakeConnection:
    def __init__(self, rows, description=None):
        self.timeout = None
        self.cursor_instance = FakeCursor(rows, self, description)
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self):
        return self.cursor_instance


def install_fake_pyodbc(monkeypatch, rows=(), error=None, description=None):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    connection = FakeConnection(rows, description)
    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if error is not None:
            raise module.Error(error)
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
