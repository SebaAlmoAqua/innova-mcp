import json
from datetime import datetime, timezone

import pytest

from innova_reader.device_status import (
    REPLICA_WARNING,
    DeviceStatusError,
    get_device_status,
)
from innova_reader.device_status_sql import read_device_status

UTC = timezone.utc
NOW = datetime(2026, 1, 15, 15, 0, tzinfo=UTC)
RAW_SENTINEL = "SYN-RAW-PRINTER-TEXT-SECRET"
EVENT_TIME = datetime(2026, 1, 15, 12, 0)


class FakeCursor:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.executed = []
        self.fetchmany_calls = []

    def execute(self, statement, params=()):
        self.executed.append((statement, list(params)))

    def fetchmany(self, size):
        self.fetchmany_calls.append(size)
        return self.rows[:size]


def _row(
    *,
    device_id=1001,
    code="SYN-DEV-001",
    name="Synthetic label printer",
    shname="Label printer",
    extcode="EXT-DEV-001",
    active=True,
    statusok=True,
    statustext="OK",
    event_id=77,
    event_regtime=EVENT_TIME,
    event_status=3,
):
    return (
        device_id,
        code,
        name,
        shname,
        extcode,
        active,
        statusok,
        statustext,
        event_id,
        event_regtime,
        event_status,
    )


@pytest.mark.parametrize(
    "value",
    [True, False, 0, -1, 2147483648, "1001", 1001.0, None],
)
def test_rejects_non_positive_or_non_sql_integer_device_id(value):
    cursor = FakeCursor([_row()])
    with pytest.raises(DeviceStatusError) as excinfo:
        read_device_status(cursor, value)
    assert excinfo.value.code == "invalid_device_id"
    assert cursor.executed == []
    assert cursor.fetchmany_calls == []


def test_executes_single_fixed_parameterized_latest_event_query():
    cursor = FakeCursor([_row()])
    result = read_device_status(cursor, 1001)

    assert result is not None
    assert len(cursor.executed) == 1
    statement, params = cursor.executed[0]
    assert params == [1001]
    assert cursor.fetchmany_calls == [2]
    assert "SELECT TOP (2)" in statement
    assert "FROM dbo.base_devices d" in statement
    assert "LEFT JOIN dbo.proc_printerstatus p ON p.device = d.device" in statement
    assert "OUTER APPLY (" in statement
    assert "SELECT TOP (1) e.id, e.regtime, e.status" in statement
    assert "FROM dbo.base_devicelog e" in statement
    assert "WHERE e.device = d.device" in statement
    assert "ORDER BY e.regtime DESC, e.id DESC" in statement
    assert "WHERE d.device = ?" in statement
    assert statement.count("?") == 1
    assert "CASE" in statement
    assert "THEN 'OK'" in statement
    assert "THEN 'Offline'" in statement
    assert "THEN 'Online printer not responding'" in statement
    assert (
        "LOWER(LTRIM(RTRIM(p.statustext))) = 'online, printer not responding.'"
        in statement
    )
    assert "ELSE NULL" in statement
    lowered = statement.lower()
    assert "p.statustext," not in lowered
    for forbidden in ("info", "address", "xml"):
        assert forbidden not in lowered


def test_returns_exact_source_mapping_with_allowlisted_printer_and_event():
    cursor = FakeCursor([_row(statusok=True, statustext="OK")])
    result = read_device_status(cursor, 1001)

    assert result == {
        "device": {
            "device": 1001,
            "code": "SYN-DEV-001",
            "name": "Synthetic label printer",
            "shname": "Label printer",
            "extcode": "EXT-DEV-001",
            "active": True,
        },
        "printer": {"statusok": True, "statustext": "OK"},
        "events": [{"id": 77, "regtime": EVENT_TIME, "status": 3}],
    }


def test_missing_device_returns_none():
    cursor = FakeCursor()
    assert read_device_status(cursor, 1001) is None
    assert cursor.fetchmany_calls == [2]


def test_missing_printer_and_missing_event_return_none_and_empty():
    cursor = FakeCursor(
        [
            _row(
                statusok=None,
                statustext=None,
                event_id=None,
                event_regtime=None,
                event_status=None,
            )
        ]
    )
    result = read_device_status(cursor, 1001)
    assert result["printer"] is None
    assert result["events"] == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("OK", "OK"),
        ("Offline", "Offline"),
        ("Online printer not responding", "Online printer not responding"),
        ("Online, printer not responding.", "Online printer not responding"),
        ("  ONline,  printer NOT responding. ", "Online printer not responding"),
        ("Online, printer not responding", None),
        ("Online printer not responding.", None),
        ("Online, printer not responding. Extra", None),
        ("  offline  ", "Offline"),
        (RAW_SENTINEL, None),
        ("Printing labels", None),
        (None, None),
    ],
)
def test_printer_text_allowlist_masks_unknown_text_and_returns_canonical(
    raw, expected
):
    cursor = FakeCursor([_row(statusok=True, statustext=raw)])
    result = read_device_status(cursor, 1001)
    assert result["printer"]["statustext"] == expected
    serialized = json.dumps(result, default=str)
    assert RAW_SENTINEL not in serialized
    assert "Printing labels" not in serialized


def test_multiple_rows_are_rejected_as_duplicates():
    cursor = FakeCursor([_row(), _row()])
    with pytest.raises(DeviceStatusError) as excinfo:
        read_device_status(cursor, 1001)
    assert excinfo.value.code == "invalid_source_payload"
    assert cursor.fetchmany_calls == [2]


@pytest.mark.parametrize(
    "row",
    [
        _row()[:10],
        _row(device_id=True),
        _row(code=None),
        _row(name=5),
        _row(active=1),
        _row(statusok=1),
        _row(statustext=5),
        _row(event_id=True),
        _row(event_status=True),
        _row(event_regtime=123),
    ],
)
def test_malformed_rows_fail_safely(row):
    cursor = FakeCursor([row])
    with pytest.raises(DeviceStatusError) as excinfo:
        read_device_status(cursor, 1001)
    assert excinfo.value.code == "invalid_source_payload"
    assert RAW_SENTINEL not in str(excinfo.value)


def test_device_identity_mismatch_uses_safe_code():
    cursor = FakeCursor([_row(device_id=2002)])
    with pytest.raises(DeviceStatusError) as excinfo:
        read_device_status(cursor, 1001)
    assert excinfo.value.code == "device_identity_mismatch"


def test_reader_source_integrates_with_get_device_status():
    cursor = FakeCursor([_row()])
    result = get_device_status(
        lambda device_id: read_device_status(cursor, device_id),
        1001,
        now=NOW,
    )
    assert result["status"] == "found"
    assert result["device"]["device"] == 1001
    assert result["printer"]["category"] == "ok"
    assert result["latest_event"] == {
        "id": 77,
        "observed_at": "2026-01-15T12:00:00-03:00",
        "age_seconds": 0,
        "age": "recent",
        "status_code": 3,
        "status_meaning": "unknown",
    }
    assert result["monitor_linkage"] == {
        "available": False,
        "reason": "not queried; linkage unverified",
    }
    assert result["warnings"][0] == REPLICA_WARNING
    assert RAW_SENTINEL not in json.dumps(result)


def test_punctuated_printer_status_integrates_as_online_not_responding():
    cursor = FakeCursor(
        [_row(statusok=True, statustext="Online, printer not responding.")]
    )
    result = get_device_status(
        lambda device_id: read_device_status(cursor, device_id),
        1001,
        now=NOW,
    )
    assert result["status"] == "found"
    assert result["printer"]["category"] == "online_printer_not_responding"
    assert "statustext" not in result["printer"]
    assert "Online, printer not responding." not in json.dumps(result)


def test_absent_reader_source_integrates_as_not_found():
    cursor = FakeCursor([])
    result = get_device_status(
        lambda device_id: read_device_status(cursor, device_id),
        1001,
        now=NOW,
    )
    assert result["status"] == "not_found"
    assert result["device"] is None
    assert result["error"] is None
