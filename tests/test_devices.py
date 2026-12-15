import json

import pytest

from innova_reader import devices
from innova_reader.demo import DemoCatalog
from innova_reader.devices import (
    DeviceInventoryError,
    DeviceRecord,
    device_inventory,
)

RAW_SENTINEL = "RAW_DEVICE_HOST_SENTINEL_5521"


def run(source=None, **kwargs):
    kwargs.setdefault("expose_addresses", False)
    kwargs.setdefault("demo", False)
    return device_inventory(source, **kwargs)


def source_returning(records, has_more=False, calls=None):
    def source(request):
        if calls is not None:
            calls.append(request)
        return list(records), has_more

    return source


def test_blank_query_trims_to_none_and_bounds_accept_one_and_hundred():
    request = devices.parse_device_request(query="  Balanza  ")
    assert request.query == "Balanza"
    assert devices.parse_device_request(query="   ").query is None
    assert devices.parse_device_request(max_rows=1).max_rows == 1
    assert devices.parse_device_request(max_rows=100).max_rows == 100


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"query": 5}, "invalid_filter"),
        ({"query": "bad\x00name"}, "invalid_filter"),
        ({"query": "bad\x7fname"}, "invalid_filter"),
        ({"query": "x" * 129}, "invalid_filter"),
        ({"device_id": 0}, "invalid_filter"),
        ({"device_id": -2}, "invalid_filter"),
        ({"device_id": True}, "invalid_filter"),
        ({"device_id": "10"}, "invalid_filter"),
        ({"device_id": 1.5}, "invalid_filter"),
        ({"include_inactive": "yes"}, "invalid_filter"),
        ({"include_inactive": 1}, "invalid_filter"),
        ({"after_id": -1}, "invalid_pagination"),
        ({"after_id": True}, "invalid_pagination"),
        ({"after_id": "0"}, "invalid_pagination"),
        ({"after_id": 1.5}, "invalid_pagination"),
        ({"max_rows": 0}, "invalid_pagination"),
        ({"max_rows": -1}, "invalid_pagination"),
        ({"max_rows": 101}, "invalid_pagination"),
        ({"max_rows": True}, "invalid_pagination"),
        ({"max_rows": "25"}, "invalid_pagination"),
        ({"max_rows": 1.5}, "invalid_pagination"),
    ],
)
def test_validation_rejects_bad_input_before_reading_source(kwargs, code):
    calls = []

    with pytest.raises(DeviceInventoryError) as exc:
        run(source_returning([], calls=calls), **kwargs)

    assert exc.value.code == code
    assert calls == []


def test_rejects_non_callable_source():
    for bad in ("C:/devices.csv", 123, {"items": []}):
        with pytest.raises(DeviceInventoryError) as exc:
            run(bad)
        assert exc.value.code == "invalid_source"


def test_missing_source_is_unavailable_without_demo_fallback():
    result = run(None, query="Balanza")

    assert result["status"] == "source_unavailable"
    assert result["demo"] is False
    assert result["items"] == []
    assert result["returned"] == 0
    assert result["max_rows"] == 25
    assert result["has_more"] is False
    assert result["next_after_id"] is None
    assert result["filters"] == {
        "query": "Balanza",
        "device_id": None,
        "include_inactive": False,
        "after_id": 0,
    }
    assert "not connectivity" in result["warning"].lower()
    assert "no device was contacted" in result["warning"].lower()
    assert RAW_SENTINEL not in json.dumps(result)


def test_source_receives_normalized_request_and_response_reflects_configuration_only():
    calls = []
    record = DeviceRecord(
        device_id=42,
        name="Synthetic Scale",
        active=True,
        devicetype=7,
        address="10.0.0.42",
    )

    result = run(
        source_returning([record], calls=calls),
        query="  Scale ",
        device_id=42,
        include_inactive=True,
        after_id=10,
        max_rows=7,
        demo=True,
    )

    assert len(calls) == 1
    request = calls[0]
    assert request.query == "Scale"
    assert request.device_id == 42
    assert request.include_inactive is True
    assert request.after_id == 10
    assert request.max_rows == 7
    assert result["status"] == "ok"
    assert result["demo"] is True
    assert result["max_rows"] == 7
    assert result["filters"] == {
        "query": "Scale",
        "device_id": 42,
        "include_inactive": True,
        "after_id": 10,
    }
    assert result["items"] == [
        {
            "device_id": 42,
            "name": "Synthetic Scale",
            "active": True,
            "devicetype": 7,
            "address": None,
        }
    ]
    assert result["returned"] == 1
    assert result["has_more"] is False
    assert result["next_after_id"] == 42
    assert "10.0.0.42" not in json.dumps(result)
    assert "not connectivity" in result["warning"].lower()
    assert "no device was contacted" in result["warning"].lower()


def test_has_more_sets_next_after_id_and_bounds_rows():
    records = [
        DeviceRecord(11, "Synthetic A", True, 1, None),
        DeviceRecord(12, "Synthetic B", True, 1, None),
    ]

    result = run(source_returning(records, has_more=True), max_rows=1)

    assert result["items"] == [
        {
            "device_id": 11,
            "name": "Synthetic A",
            "active": True,
            "devicetype": 1,
            "address": None,
        }
    ]
    assert result["returned"] == 1
    assert result["has_more"] is True
    assert result["next_after_id"] == 11


def test_source_returning_extra_rows_is_bounded_and_marks_has_more():
    records = [
        DeviceRecord(11, "Synthetic A", True, 1, None),
        DeviceRecord(12, "Synthetic B", True, 1, None),
    ]

    result = run(source_returning(records, has_more=False), max_rows=1)

    assert [item["device_id"] for item in result["items"]] == [11]
    assert result["has_more"] is True
    assert result["next_after_id"] == 11


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("10.0.0.1", "10.0.0.1"),
        ("192.168.1.254", "192.168.1.254"),
        ("0.0.0.0", "0.0.0.0"),
        ("255.255.255.255", "255.255.255.255"),
        (RAW_SENTINEL, None),
        ("impresora-demo.local", None),
        ("\\\\server\\share", None),
        ("10.0.0.1:9100", None),
        ("010.0.0.1", None),
        ("999.1.1.1", None),
        ("10.0.0", None),
        ("10.0.0.1 ", None),
        (" 10.0.0.1", None),
        ("::1", None),
        ("http://10.0.0.1", None),
        ("10.0.0.1/24", None),
        ("", None),
        (None, None),
    ],
)
def test_validated_ipv4_only_accepts_plain_dotted_quads(raw, expected):
    assert devices.validated_ipv4(raw) == expected


def test_exposing_addresses_returns_only_validated_ipv4():
    records = [
        DeviceRecord(1, "Synthetic Valid", True, 1, "10.0.0.1"),
        DeviceRecord(2, "Synthetic Host", True, 1, RAW_SENTINEL),
        DeviceRecord(3, "Synthetic Invalid", True, 1, "999.1.1.1"),
    ]

    result = run(
        source_returning(records),
        expose_addresses=True,
    )

    by_id = {item["device_id"]: item for item in result["items"]}
    assert by_id[1]["address"] == "10.0.0.1"
    assert by_id[2]["address"] is None
    assert by_id[3]["address"] is None
    assert RAW_SENTINEL not in json.dumps(result)


def test_source_unavailable_signal_maps_without_leaking_detail():
    def source(_request):
        raise devices.SourceUnavailable("disabled host detail")

    result = run(source)

    assert result["status"] == "source_unavailable"
    assert result["demo"] is False
    assert result["items"] == []
    assert "disabled host detail" not in json.dumps(result)


def test_source_timeout_maps_without_leaking_detail():
    def source(_request):
        raise TimeoutError(f"secret host {RAW_SENTINEL}")

    result = run(source)

    assert result["status"] == "source_timeout"
    assert result["demo"] is False
    assert result["items"] == []
    assert RAW_SENTINEL not in json.dumps(result)


def test_source_error_and_malformed_records_are_redacted():
    def failing(_request):
        raise RuntimeError(f"provider said {RAW_SENTINEL}")

    failed = run(failing)
    assert failed["status"] == "source_error"
    assert failed["items"] == []
    assert RAW_SENTINEL not in json.dumps(failed)

    malformed_variants = [
        [{"device_id": "1", "name": "Synthetic", "active": True}],
        [{"device_id": 1, "name": RAW_SENTINEL, "active": "yes"}],
        [{"device_id": 1, "name": "Synthetic", "active": True, "devicetype": {}}],
        [{"device_id": 1, "name": "Synthetic", "active": True, "address": 5}],
        "not-a-pair",
        (None, False),
    ]
    for broken in malformed_variants:
        def source(_request, broken=broken):
            return broken

        result = run(source)
        assert result["status"] == "source_error"
        assert result["items"] == []
        assert RAW_SENTINEL not in json.dumps(result)


@pytest.mark.parametrize("value", ["1", "true", "TRUE", " yes ", "on"])
def test_env_gates_accept_truthy_values(value):
    environ = {"INNOVA_DEVICES": value, "INNOVA_DEVICE_ADDRESSES": value}
    assert devices.devices_allowed(environ) is True
    assert devices.device_addresses_allowed(environ) is True


@pytest.mark.parametrize("value", [None, "", "0", "false", "no", "off", "2"])
def test_env_gates_reject_other_values(value):
    environ = {}
    if value is not None:
        environ["INNOVA_DEVICES"] = value
        environ["INNOVA_DEVICE_ADDRESSES"] = value
    assert devices.devices_allowed(environ) is False
    assert devices.device_addresses_allowed(environ) is False


def test_env_gates_read_process_environment_when_omitted(monkeypatch):
    monkeypatch.delenv("INNOVA_DEVICES", raising=False)
    monkeypatch.delenv("INNOVA_DEVICE_ADDRESSES", raising=False)
    assert devices.devices_allowed() is False
    assert devices.device_addresses_allowed() is False
    monkeypatch.setenv("INNOVA_DEVICES", "1")
    monkeypatch.setenv("INNOVA_DEVICE_ADDRESSES", "yes")
    assert devices.devices_allowed() is True
    assert devices.device_addresses_allowed() is True


def test_demo_device_inventory_is_deterministic_filters_and_keyset_paginates():
    source = DemoCatalog().device_inventory

    default = run(source, demo=True)
    assert [item["device_id"] for item in default["items"]] == [101, 102, 104]
    assert default["demo"] is True
    assert default["has_more"] is False
    assert default["next_after_id"] == 104
    assert all(item["address"] is None for item in default["items"])
    assert "impresora-demo.local" not in json.dumps(default)

    inactive = run(source, include_inactive=True, demo=True)
    assert [item["device_id"] for item in inactive["items"]] == [
        101,
        102,
        103,
        104,
    ]
    by_id = {item["device_id"]: item for item in inactive["items"]}
    assert by_id[103]["active"] is False
    assert by_id[101]["active"] is True

    queried = run(source, query="balanza", demo=True)
    assert [item["device_id"] for item in queried["items"]] == [101]

    exact = run(source, device_id=102, demo=True)
    assert [item["device_id"] for item in exact["items"]] == [102]

    first_page = run(source, max_rows=2, demo=True)
    assert [item["device_id"] for item in first_page["items"]] == [101, 102]
    assert first_page["has_more"] is True
    assert first_page["next_after_id"] == 102

    second_page = run(source, max_rows=2, after_id=102, demo=True)
    assert [item["device_id"] for item in second_page["items"]] == [104]
    assert second_page["has_more"] is False
    assert second_page["next_after_id"] == 104


def test_demo_device_inventory_exposes_only_validated_ipv4_when_allowed():
    source = DemoCatalog().device_inventory

    payload = run(source, expose_addresses=True, demo=True)

    by_id = {item["device_id"]: item for item in payload["items"]}
    assert by_id[101]["address"] == "10.20.0.11"
    assert by_id[102]["address"] is None
    assert by_id[104]["address"] == "10.20.0.14"
    assert "impresora-demo.local" not in json.dumps(payload)
