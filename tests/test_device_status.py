import json
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader.device_status import (
    PRINTER_CATEGORIES,
    REPLICA_WARNING,
    STALE_AFTER_SECONDS,
    UTC_MINUS_3,
    DeviceStatusError,
    get_device_status,
)

UTC = timezone.utc
NOW = datetime(2026, 1, 15, 15, 0, tzinfo=UTC)
TOP_LEVEL_KEYS = {
    "device_id",
    "status",
    "device",
    "printer",
    "events",
    "latest_event",
    "monitor_linkage",
    "error",
    "warnings",
}


def _device(device_id=1001):
    return {
        "device": device_id,
        "code": "SYN-DEV-001",
        "name": "Synthetic label printer",
        "shname": "Label printer",
        "extcode": "EXT-DEV-001",
        "active": True,
    }


def _payload(**overrides):
    payload = {
        "device": _device(),
        "printer": None,
        "events": [],
    }
    payload.update(overrides)
    return payload


def _event(event_id=1, regtime=datetime(2026, 1, 15, 11, 0), status=3):
    return {
        "id": event_id,
        "regtime": regtime,
        "status": status,
        "info": "Synthetic INFO-SECRET raw text",
    }


@pytest.mark.parametrize(
    "value",
    [True, False, 0, -1, 2147483648, "1001", 1001.0, None],
)
def test_rejects_non_positive_or_non_sql_integer_device_id(value):
    with pytest.raises(DeviceStatusError) as excinfo:
        get_device_status(None, value, now=NOW)
    assert excinfo.value.code == "invalid_device_id"


def test_rejects_non_callable_source():
    with pytest.raises(DeviceStatusError) as excinfo:
        get_device_status({}, 1001, now=NOW)
    assert excinfo.value.code == "invalid_source"


@pytest.mark.parametrize("now_value", [datetime(2026, 1, 15, 15, 0), "2026-01-15"])
def test_rejects_naive_or_non_datetime_now(now_value):
    with pytest.raises(DeviceStatusError) as excinfo:
        get_device_status(None, 1001, now=now_value)
    assert excinfo.value.code == "invalid_now"


def test_none_source_reports_unavailable_with_stable_shape():
    result = get_device_status(None, 1001, now=NOW)
    assert set(result) == TOP_LEVEL_KEYS
    assert result["device_id"] == 1001
    assert result["status"] == "unavailable"
    assert result["error"] == {
        "code": "source_unavailable",
        "message": "Device evidence source is not configured.",
    }
    assert result["device"] is None
    assert result["printer"] is None
    assert result["events"] == []
    assert result["latest_event"] is None
    assert result["monitor_linkage"]["available"] is False


def test_none_from_source_means_absent_device_not_unavailable():
    calls = []

    def source(device_id):
        calls.append(device_id)
        return None

    result = get_device_status(source, 1001, now=NOW)
    assert calls == [1001]
    assert set(result) == TOP_LEVEL_KEYS
    assert result["status"] == "not_found"
    assert result["device"] is None
    assert result["printer"] is None
    assert result["events"] == []
    assert result["error"] is None


def test_found_device_keeps_allowlisted_identity_and_drops_infrastructure():
    payload = _payload()
    payload["device"].update(
        {
            "address": "SYN-SECRET-ADDRESS",
            "serial": "SYN-SECRET-SERIAL",
            "program": "SYN-SECRET-PROGRAM",
        }
    )

    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["status"] == "found"
    assert result["error"] is None
    assert result["device"] == {
        "device": 1001,
        "code": "SYN-DEV-001",
        "name": "Synthetic label printer",
        "shname": "Label printer",
        "extcode": "EXT-DEV-001",
        "active": True,
    }
    serialized = json.dumps(result)
    assert "SYN-SECRET" not in serialized
    assert "address" not in result["device"]


def test_found_device_without_printer_or_events_has_no_evidence():
    result = get_device_status(lambda device_id: _payload(), 1001, now=NOW)
    assert result["status"] == "found"
    assert result["printer"] is None
    assert result["events"] == []
    assert result["latest_event"] is None


def test_identity_mismatch_is_rejected_safely():
    payload = _payload(device=_device(2002))
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "device_identity_mismatch"
    assert result["device"] is None
    assert "2002" not in json.dumps(result)


@pytest.mark.parametrize(
    "payload",
    [
        "not a mapping",
        {},
        {"device": "not a mapping"},
        {"device": {"device": 1001, "code": "C", "name": "N"}},
        {"device": {**_device(), "code": 123}},
        {"device": {**_device(), "active": "yes"}},
        {"device": _device(), "printer": "not a mapping"},
        {"device": _device(), "printer": {"statusok": 1, "statustext": "OK"}},
        {"device": _device(), "printer": {"statusok": True, "statustext": 5}},
        {"device": _device(), "events": "not a sequence"},
        {"device": _device(), "events": [{"id": 1, "regtime": None, "status": True}]},
        {"device": _device(), "events": [{"id": True, "regtime": None, "status": 3}]},
        {"device": _device(), "events": [{"id": 1, "regtime": "bad timestamp", "status": 3}]},
    ],
)
def test_malformed_source_payload_is_a_safe_unavailable_error(payload):
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "invalid_source_payload"
    assert result["device"] is None
    assert result["events"] == []


@pytest.mark.parametrize(
    "events",
    [
        [
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
            _event(1, datetime(2026, 1, 15, 11, 0), 5),
        ],
        [
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
            _event(1, datetime(2026, 1, 15, 11, 5), 3),
        ],
        [
            _event(1, None, 3),
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
        ],
    ],
)
def test_conflicting_duplicate_event_ids_fail_safely(events):
    result = get_device_status(
        lambda device_id: _payload(events=events), 1001, now=NOW
    )
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "invalid_source_payload"
    assert result["device"] is None
    assert result["events"] == []
    assert "Synthetic INFO-SECRET raw text" not in json.dumps(result)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("OK", "ok"),
        ("  ok  ", "ok"),
        ("Offline", "offline"),
        ("offline", "offline"),
        ("Online printer not responding", "online_printer_not_responding"),
        (" online   printer NOT responding ", "online_printer_not_responding"),
        ("Online, printer not responding.", "online_printer_not_responding"),
        ("  ONLINE,   PRINTER NOT RESPONDING.  ", "online_printer_not_responding"),
        ("Online, printer not responding", "unknown"),
        ("Online printer not responding.", "unknown"),
        ("Online, printer not responding. Extra", "unknown"),
        ("Printer paper jam", "unknown"),
        ("SYN-RAW-PRINTER-TEXT", "unknown"),
        (None, "unknown"),
    ],
)
def test_printer_status_is_limited_to_allowlisted_snapshot_categories(raw, expected):
    payload = _payload(printer={"statusok": True, "statustext": raw})
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    printer = result["printer"]
    assert printer["category"] == expected
    assert printer["category"] in PRINTER_CATEGORIES
    assert printer["status_ok"] is True
    assert printer["timestamp_available"] is False
    assert "observed_at" not in printer
    assert "statustext" not in printer
    assert result["latest_event"] is None
    serialized = json.dumps(result)
    assert "SYN-RAW-PRINTER-TEXT" not in serialized
    assert "Printer paper jam" not in serialized


def test_printer_with_false_status_ok_keeps_bit_and_category_separate():
    payload = _payload(printer={"statusok": False, "statustext": "Offline"})
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["printer"]["status_ok"] is False
    assert result["printer"]["category"] == "offline"


def test_event_timestamp_assumes_utc_minus_3_and_reports_age():
    payload = _payload(events=[_event(regtime=datetime(2026, 1, 15, 12, 0))])
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    event = result["events"][0]
    assert event == {
        "id": 1,
        "observed_at": "2026-01-15T12:00:00-03:00",
        "age_seconds": 0,
        "age": "recent",
        "status_code": 3,
        "status_meaning": "unknown",
    }
    assert result["latest_event"] == event
    assert "Synthetic INFO-SECRET raw text" not in json.dumps(result)


def test_event_aware_utc_timestamp_is_converted_to_utc_minus_3():
    payload = _payload(
        events=[_event(regtime=datetime(2026, 1, 15, 15, 0, tzinfo=UTC))]
    )
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["events"][0]["observed_at"] == "2026-01-15T12:00:00-03:00"
    assert result["events"][0]["age"] == "recent"


def test_event_iso_string_with_space_is_interpreted_as_utc_minus_3():
    payload = _payload(events=[_event(regtime="2026-01-15 12:00:00")])
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["events"][0]["observed_at"] == "2026-01-15T12:00:00-03:00"
    assert UTC_MINUS_3.utcoffset(None) == timedelta(hours=-3)


def test_event_missing_future_recent_and_old_timestamps_are_distinct():
    now = datetime(2026, 1, 15, 15, 0, tzinfo=UTC)
    payload = _payload(
        events=[
            _event(1, None, 3),
            _event(2, now + timedelta(hours=1), 3),
            _event(3, now - timedelta(seconds=STALE_AFTER_SECONDS), 5),
            _event(4, now - timedelta(seconds=STALE_AFTER_SECONDS + 1), 5),
        ]
    )
    result = get_device_status(lambda device_id: payload, 1001, now=now)
    by_id = {event["id"]: event for event in result["events"]}
    assert by_id[1]["observed_at"] is None
    assert by_id[1]["age"] == "missing"
    assert by_id[1]["age_seconds"] is None
    assert by_id[2]["age"] == "future"
    assert by_id[2]["age_seconds"] == -3600
    assert by_id[3]["age"] == "recent"
    assert by_id[3]["age_seconds"] == STALE_AFTER_SECONDS
    assert by_id[4]["age"] == "old"
    assert by_id[4]["age_seconds"] == STALE_AFTER_SECONDS + 1


def test_status_codes_3_and_5_are_unknown_not_diagnosed():
    payload = _payload(
        events=[
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
            _event(2, datetime(2026, 1, 15, 11, 5), 5),
            _event(3, datetime(2026, 1, 15, 11, 10), 99),
        ]
    )
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert [event["status_code"] for event in result["events"]] == [3, 5, 99]
    assert {event["status_meaning"] for event in result["events"]} == {"unknown"}
    assert result["latest_event"]["id"] == 3
    assert "cable_fault" not in json.dumps(result)


def test_duplicate_event_ids_collapse_while_distinct_ids_remain():
    payload = _payload(
        events=[
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
            _event(1, datetime(2026, 1, 15, 11, 0), 3),
            _event(2, datetime(2026, 1, 15, 11, 0), 3),
        ]
    )
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert [event["id"] for event in result["events"]] == [1, 2]


def test_latest_event_is_none_when_all_timestamps_are_missing():
    payload = _payload(events=[_event(1, None, 3), _event(2, None, 5)])
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert len(result["events"]) == 2
    assert result["latest_event"] is None


def test_source_timeout_returns_safe_unavailable_error():
    def source(device_id):
        raise TimeoutError("SYN-SECRET timeout detail")

    result = get_device_status(source, 1001, now=NOW)
    assert result["status"] == "unavailable"
    assert result["error"] == {
        "code": "source_timeout",
        "message": "Device evidence source timed out.",
    }
    assert "SYN-SECRET" not in json.dumps(result)


def test_typed_safe_source_error_is_preserved_without_detail():
    def source(device_id):
        raise DeviceStatusError("source_unavailable", "SYN-SECRET adapter detail")

    result = get_device_status(source, 1001, now=NOW)
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "source_unavailable"
    assert "SYN-SECRET" not in json.dumps(result)


def test_unexpected_source_exception_does_not_leak_message():
    def source(device_id):
        raise RuntimeError("SYN-SECRET runtime detail")

    result = get_device_status(source, 1001, now=NOW)
    assert result["status"] == "unavailable"
    assert result["error"] == {
        "code": "source_error",
        "message": "Device evidence source failed safely.",
    }
    assert "SYN-SECRET" not in json.dumps(result)


def test_monitor_payload_is_ignored_and_linkage_stays_unavailable():
    payload = _payload(
        monitor={"deviceid": 1001, "monitored": True, "devicestatus": 1}
    )
    result = get_device_status(lambda device_id: payload, 1001, now=NOW)
    assert result["monitor_linkage"] == {
        "available": False,
        "reason": "not queried; linkage unverified",
    }
    assert result["device_id"] == 1001


def test_warnings_never_claim_live_connectivity():
    result = get_device_status(lambda device_id: _payload(), 1001, now=NOW)
    assert result["warnings"][0] == REPLICA_WARNING
    serialized = json.dumps(result)
    assert "does not prove live connectivity" in serialized
    for forbidden in ("is_live", "live_connected", "cable_fault"):
        assert forbidden not in result
