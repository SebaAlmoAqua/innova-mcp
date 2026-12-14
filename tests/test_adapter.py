import sys
import types

import pytest

from innova_reader import adapter


class FakeCursor:
    def __init__(self, rows, connection=None):
        self.rows = rows
        self.connection = connection
        self.executed = []
        self.timeouts = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        self.timeouts.append(
            self.connection.timeout if self.connection is not None else None
        )

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows):
        self.timeout = None
        self.cursor_instance = FakeCursor(rows, self)
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self):
        return self.cursor_instance


def install_fake_pyodbc(monkeypatch, rows=(), error=None):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    connection = FakeConnection(rows)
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
