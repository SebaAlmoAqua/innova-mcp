import json
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import adapter
from innova_reader.incidents import SourceUnavailable
from innova_reader.scale_context_sql import (
    MAX_DEVICE_ROWS,
    MAX_INITIALIZATION_ROWS,
    read_scale_context,
)

PLANT_TZ = timezone(timedelta(hours=-3))
EVENT_ID = 7001
EVENT_TIME = datetime(2026, 12, 14, 12, 0)
CONTROLLER_PREFIX = (
    "Marel.Mp5.OptiPack.Services.Stations.M2200TerminalController."
)
RAW_SENTINEL = "RAW_SCALE_CONTEXT_SENTINEL_9917"


class FakeCursor:
    def __init__(self, row_sets, connection):
        self.row_sets = [list(rows) for rows in row_sets]
        self.connection = connection
        self.executed = []
        self.fetchmany_limits = []
        self._current = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        index = len(self.executed) - 1
        self._current = (
            list(self.row_sets[index]) if index < len(self.row_sets) else []
        )

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._current[:size]


class FakeConnection:
    def __init__(self, row_sets):
        self.timeout = None
        self.cursor_instance = FakeCursor(row_sets, self)
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self):
        return self.cursor_instance


def install_fake_pyodbc(monkeypatch, row_sets=(), error=None):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    connection = FakeConnection(row_sets)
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


def enable_sources(monkeypatch):
    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    monkeypatch.setenv("INNOVA_DEVICES", "1")


def target_row(event_id=EVENT_ID, regtime=EVENT_TIME, controller_id=105):
    return (event_id, regtime, controller_id)


def init_row(
    event_ref=6990,
    regtime=datetime(2026, 12, 14, 11, 55),
    station_number=1,
):
    return (event_ref, regtime, station_number)


def device_row(
    device=42,
    name="M2200 Empaque 1",
    active=True,
    devicetype=177,
):
    return (device, name, active, devicetype)


def catalog():
    return adapter.SqlCatalog("DRIVER={x};SERVER=s")


def test_adapter_requires_both_source_opt_ins_before_connecting(monkeypatch):
    monkeypatch.delenv("INNOVA_SCALE_LOGS", raising=False)
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    connection, calls = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    with pytest.raises(SourceUnavailable) as caught:
        catalog().scale_context(EVENT_ID, 24)

    assert isinstance(caught.value, adapter.CatalogUnavailable)
    assert "INNOVA_SCALE_LOGS" in str(caught.value)
    assert calls == []
    assert connection.cursor_instance.executed == []

    monkeypatch.setenv("INNOVA_SCALE_LOGS", "1")
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    connection2, calls2 = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    with pytest.raises(SourceUnavailable) as caught2:
        catalog().scale_context(EVENT_ID, 24)

    assert "INNOVA_DEVICES" in str(caught2.value)
    assert calls2 == []
    assert connection2.cursor_instance.executed == []


@pytest.mark.parametrize(
    "event_id",
    [True, False, 0, -1, 2147483648, "7001", 7001.0, None],
)
def test_rejects_invalid_event_id_before_connecting(monkeypatch, event_id):
    enable_sources(monkeypatch)
    connection, calls = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    with pytest.raises(ValueError):
        catalog().scale_context(event_id, 24)

    assert calls == []
    assert connection.cursor_instance.executed == []


@pytest.mark.parametrize(
    "lookback_hours",
    [True, False, 0, 25, -1, 48, "24", 1.5, None],
)
def test_rejects_invalid_lookback_before_connecting(
    monkeypatch, lookback_hours
):
    enable_sources(monkeypatch)
    connection, calls = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    with pytest.raises(ValueError):
        catalog().scale_context(EVENT_ID, lookback_hours)

    assert calls == []
    assert connection.cursor_instance.executed == []


def test_read_scale_context_accepts_one_and_twenty_four_hours():
    for hours in (1, 24):
        cursor = FakeCursor([[]], None)
        assert read_scale_context(cursor, EVENT_ID, hours) is None
        assert cursor.fetchmany_limits == [2]
        assert cursor.executed[0][1] == [EVENT_ID]


def test_returns_none_without_write_queries_when_target_is_missing(monkeypatch):
    enable_sources(monkeypatch)
    connection, calls = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    result = catalog().scale_context(EVENT_ID, 2)

    assert result is None
    assert calls[0][1] == {
        "readonly": True,
        "timeout": adapter.CONNECTION_TIMEOUT,
    }
    assert connection.timeout == adapter.QUERY_TIMEOUT
    executed = connection.cursor_instance.executed
    assert len(executed) == 1
    statement, params = executed[0]
    assert params == [EVENT_ID]
    assert connection.cursor_instance.fetchmany_limits == [2]


def test_returns_exact_correlate_kwargs_with_plant_aware_times(monkeypatch):
    enable_sources(monkeypatch)
    connection, calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row(controller_id=105)],
            [init_row(event_ref=6990, station_number=1)],
            [
                device_row(42, "M2200 Empaque 1", True, 177),
                device_row(84, "Impresora Empaque 1", True, 156),
            ],
        ],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert set(result) == {
        "controller_id",
        "event_time",
        "initializations",
        "devices",
        "truncated",
    }
    assert result == {
        "controller_id": 105,
        "event_time": datetime(2026, 12, 14, 12, 0, tzinfo=PLANT_TZ),
        "initializations": [
            {
                "controller_id": 105,
                "time": datetime(2026, 12, 14, 11, 55, tzinfo=PLANT_TZ),
                "station_number": 1,
                "event_ref": 6990,
            }
        ],
        "devices": [
            {
                "device": 42,
                "name": "M2200 Empaque 1",
                "active": True,
                "devicetype": 177,
            },
            {
                "device": 84,
                "name": "Impresora Empaque 1",
                "active": True,
                "devicetype": 156,
            },
        ],
        "truncated": False,
    }
    assert result["event_time"].utcoffset() == timedelta(hours=-3)
    assert result["initializations"][0]["time"].utcoffset() == timedelta(
        hours=-3
    )
    assert calls[0][1] == {
        "readonly": True,
        "timeout": adapter.CONNECTION_TIMEOUT,
    }
    assert connection.timeout == adapter.QUERY_TIMEOUT
    assert connection.cursor_instance.fetchmany_limits == [2, 21, 101]
    assert len(connection.cursor_instance.executed) == 3


def test_target_query_is_bound_and_requires_exact_controller_and_scripting_error(
    monkeypatch,
):
    enable_sources(monkeypatch)
    connection, _calls = install_fake_pyodbc(monkeypatch, row_sets=[[]])

    catalog().scale_context(EVENT_ID, 2)

    statement, params = connection.cursor_instance.executed[0]
    assert statement.startswith("SELECT TOP (2) b.id, b.regtime")
    assert "FROM dbo.base_log AS b" in statement
    assert "WHERE b.id = ?" in statement
    assert statement.count("?") == 1
    assert params == [EVENT_ID]
    assert "b.message LIKE '%ScriptingError%'" in statement
    assert f"b.obj LIKE '{CONTROLLER_PREFIX}[1-9]%'" in statement
    assert "NOT LIKE '%[^0-9]%'" in statement
    assert "LEN(b.obj) - LEN('" + CONTROLLER_PREFIX + "') <= 10" in statement
    assert "TRY_CONVERT(BIGINT" in statement
    assert "SUBSTRING(b.obj, LEN('" + CONTROLLER_PREFIX + "') + 1," in statement
    assert "LEN(b.obj))" in statement
    lowered = statement.lower()
    assert "b.info" not in lowered
    assert "b.application" not in lowered
    assert "b.obj AS" not in lowered
    assert "; b.application" not in lowered


def test_initialization_query_joins_same_full_object_and_application_in_window(
    monkeypatch,
):
    enable_sources(monkeypatch)
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[[target_row()], [init_row()], []],
    )

    catalog().scale_context(EVENT_ID, 2)

    statement, params = connection.cursor_instance.executed[1]
    assert statement.startswith("SELECT TOP (21) i.id, i.regtime")
    assert "FROM dbo.base_log AS i" in statement
    assert "INNER JOIN dbo.base_log AS e ON e.id = ?" in statement
    assert "e.obj = i.obj" in statement
    assert "e.application = i.application" in statement
    assert "i.message LIKE 'Initializing %'" in statement
    assert "i.regtime >= ? AND i.regtime < ?" in statement
    assert "i.id <> e.id" in statement
    assert "ORDER BY i.regtime, i.id" in statement
    assert "LIKE 'Initializing Empaque [1-9]% took _%'" in statement
    assert "NOT LIKE '%[^0-9]%'" in statement
    assert "THEN TRY_CONVERT(INT," in statement
    assert "ELSE NULL END" in statement
    assert "SUBSTRING(i.message, 22," in statement
    assert "CASE WHEN CHARINDEX(' took ', i.message) >= 23" in statement
    assert "CHARINDEX(' took ', i.message) - 22 ELSE 1 END" in statement
    assert statement.count("?") == 3
    assert params == [
        EVENT_ID,
        datetime(2026, 12, 14, 10, 0),
        EVENT_TIME,
    ]
    assert all(
        not isinstance(value, datetime) or value.tzinfo is None
        for value in params[1:]
    )
    lowered = statement.lower()
    assert "i.info" not in lowered
    assert "i.application AS" not in lowered
    assert "i.obj AS" not in lowered
    assert "i.message AS" not in lowered
    assert "i.application," not in lowered


def test_device_query_selects_only_active_scale_and_printer_candidates(
    monkeypatch,
):
    enable_sources(monkeypatch)
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[[target_row()], [], [device_row()]],
    )

    catalog().scale_context(EVENT_ID, 2)

    statement, params = connection.cursor_instance.executed[2]
    assert statement.startswith(
        "SELECT TOP (101) d.device, d.name, d.active, d.devicetype"
    )
    assert "FROM dbo.base_devices AS d" in statement
    assert "d.active = 1" in statement
    assert "d.devicetype IN (177, 156)" in statement
    assert "ORDER BY d.device" in statement
    assert "address" not in statement.lower()
    assert "?" not in statement
    assert params is None
    assert connection.cursor_instance.fetchmany_limits[-1] == 101
    assert MAX_DEVICE_ROWS == 100


def test_initialization_rows_outside_strict_window_are_ignored(monkeypatch):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row()],
            [
                init_row(
                    event_ref=6993,
                    regtime=datetime(2026, 12, 14, 10, 0),
                    station_number=3,
                ),
                init_row(
                    event_ref=6989,
                    regtime=datetime(2026, 12, 14, 9, 59),
                    station_number=4,
                ),
                init_row(
                    event_ref=6990,
                    regtime=EVENT_TIME,
                    station_number=1,
                ),
                init_row(
                    event_ref=6991,
                    regtime=EVENT_TIME + timedelta(minutes=1),
                    station_number=2,
                ),
                init_row(
                    event_ref=6992,
                    regtime=datetime(2026, 12, 14, 11, 59),
                    station_number=5,
                ),
            ],
            [],
        ],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert [item["event_ref"] for item in result["initializations"]] == [
        6993,
        6992,
    ]
    assert result["truncated"] is False


def test_unknown_initialization_abstains_through_truncated_flag(monkeypatch):
    enable_sources(monkeypatch)
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row()],
            [
                init_row(event_ref=6990, station_number=1),
                init_row(event_ref=6991, station_number=None),
            ],
            [],
        ],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert result["truncated"] is True
    assert [item["event_ref"] for item in result["initializations"]] == [6990]
    assert connection.cursor_instance.fetchmany_limits == [2, 21, 101]


def test_initialization_sentinel_caps_twenty_rows_and_marks_truncated(
    monkeypatch,
):
    enable_sources(monkeypatch)
    rows = [
        init_row(event_ref=100 + index, station_number=1)
        for index in range(MAX_INITIALIZATION_ROWS + 1)
    ]
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[[target_row()], rows, []],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert result["truncated"] is True
    assert len(result["initializations"]) == MAX_INITIALIZATION_ROWS
    assert result["initializations"][0]["event_ref"] == 100
    assert result["initializations"][-1]["event_ref"] == 119
    assert connection.cursor_instance.fetchmany_limits == [2, 21, 101]


def test_device_sentinel_caps_one_hundred_rows_and_marks_truncated(monkeypatch):
    enable_sources(monkeypatch)
    rows = [
        device_row(device=1000 + index, name=f"M2200 Empaque {index}", active=True)
        for index in range(MAX_DEVICE_ROWS + 1)
    ]
    connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[[target_row()], [], rows],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert result["truncated"] is True
    assert len(result["devices"]) == MAX_DEVICE_ROWS
    assert result["devices"][0]["device"] == 1000
    assert result["devices"][-1]["device"] == 1099
    assert connection.cursor_instance.fetchmany_limits == [2, 21, 101]


def test_defensively_drops_inactive_or_wrong_type_device_rows(monkeypatch):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row()],
            [],
            [
                device_row(40, "Inactive", False, 177),
                device_row(41, "Wrong type", True, 999),
                device_row(42, "Active scale", True, 177),
            ],
        ],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    assert [item["device"] for item in result["devices"]] == [42]
    assert result["truncated"] is False


def test_duplicate_target_rows_are_rejected_safely(monkeypatch):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[[target_row(), target_row()]],
    )

    with pytest.raises(ValueError):
        catalog().scale_context(EVENT_ID, 2)


@pytest.mark.parametrize(
    "row",
    [
        (EVENT_ID, EVENT_TIME, "105"),
        (EVENT_ID, EVENT_TIME, True),
        (EVENT_ID, EVENT_TIME, 0),
        (EVENT_ID, "not a datetime", 105),
        (EVENT_ID, EVENT_TIME),
        (9999, EVENT_TIME, 105),
    ],
)
def test_malformed_target_row_is_rejected_without_raw_text(monkeypatch, row):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(monkeypatch, row_sets=[[row]])

    with pytest.raises(ValueError) as caught:
        catalog().scale_context(EVENT_ID, 2)

    assert RAW_SENTINEL not in str(caught.value)
    assert "not a datetime" not in str(caught.value)


def test_malformed_device_row_is_rejected_without_raw_text(monkeypatch):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row()],
            [],
            [(42, RAW_SENTINEL, "yes", 177)],
        ],
    )

    with pytest.raises(ValueError) as caught:
        catalog().scale_context(EVENT_ID, 2)

    assert RAW_SENTINEL not in str(caught.value)


def test_adapter_failure_is_redacted(monkeypatch):
    enable_sources(monkeypatch)
    install_fake_pyodbc(
        monkeypatch,
        error="SELECT b.obj FROM [innova-sql] login failed for domain\\operator",
    )

    with pytest.raises(adapter.CatalogUnavailable) as caught:
        adapter.SqlCatalog("DRIVER={x};SERVER=innova-sql").scale_context(
            EVENT_ID, 2
        )

    message = str(caught.value)
    assert "Innova catalog query failed" in message
    assert "Error" in message
    assert "SELECT" not in message
    assert "base_log" not in message
    assert "innova-sql" not in message
    assert "operator" not in message


def test_context_never_contains_raw_log_fields(monkeypatch):
    enable_sources(monkeypatch)
    _connection, _calls = install_fake_pyodbc(
        monkeypatch,
        row_sets=[
            [target_row()],
            [init_row()],
            [device_row(42, "Synthetic no-sentinel scale")],
        ],
    )

    result = catalog().scale_context(EVENT_ID, 2)

    serialized = json.dumps(result, default=str)
    assert RAW_SENTINEL not in serialized
    for forbidden in ("obj", "application", "message", "info"):
        assert forbidden not in result
    for item in result["initializations"]:
        assert set(item) == {
            "controller_id",
            "time",
            "station_number",
            "event_ref",
        }
    for item in result["devices"]:
        assert set(item) == {"device", "name", "active", "devicetype"}
