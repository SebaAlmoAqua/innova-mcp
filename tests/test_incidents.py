import json
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import incidents
from innova_reader.incidents import IncidentQueryError, ScaleEvent, search_incidents

START = "2026-12-14T12:30:00-03:00"
END = "2026-12-14T16:35:00-03:00"
PLANT = timezone(timedelta(hours=-3))
RAW_SENTINEL = "RAW_SECRET_MESSAGE_SENTINEL_9371"


def at(hour, minute=0):
    return datetime(2026, 12, 14, hour, minute, 0, tzinfo=PLANT)


def event(
    hour,
    minute,
    ref,
    message="Script error: timeout opening port",
    asset_code="BAL-01",
):
    return {
        "time": at(hour, minute),
        "event_ref": ref,
        "message": message,
        "asset_code": asset_code,
    }


def run(source, start=START, end=END, max_rows=50):
    return search_incidents(source, start, end, max_rows)


def test_rejects_naive_start():
    with pytest.raises(IncidentQueryError) as exc:
        run([], start="2026-12-14T12:30:00")
    assert exc.value.code == "invalid_datetime"


def test_rejects_non_plant_offsets():
    for bad in (
        "2026-12-14T12:30:00Z",
        "2026-12-14T12:30:00+00:00",
        "2026-12-14T12:30:00-04:00",
    ):
        with pytest.raises(IncidentQueryError) as exc:
            run([], start=bad)
        assert exc.value.code == "invalid_datetime"


def test_rejects_non_iso_datetime():
    with pytest.raises(IncidentQueryError) as exc:
        run([], end="14/12/2026 16:35")
    assert exc.value.code == "invalid_datetime"


def test_rejects_reversed_or_equal_window():
    for start, end in (
        (END, START),
        (START, START),
    ):
        with pytest.raises(IncidentQueryError) as exc:
            run([], start=start, end=end)
        assert exc.value.code == "invalid_range"


def test_window_is_at_most_six_hours_and_accepts_exactly_six():
    with pytest.raises(IncidentQueryError) as exc:
        run([], start="2026-12-14T10:00:00-03:00", end="2026-12-14T16:00:01-03:00")
    assert exc.value.code == "invalid_range"
    calls = []
    result = search_incidents(
        lambda s, e, limit: calls.append((s, e, limit)) or [],
        "2026-12-14T10:00:00-03:00",
        "2026-12-14T16:00:00-03:00",
    )
    assert result["status"] == "no_matching_evidence"
    assert len(calls) == 1


def test_rejects_max_rows_out_of_bounds_and_bool():
    for bad in (0, -1, 101, True, False, "10", 1.5):
        with pytest.raises(IncidentQueryError) as exc:
            run([], max_rows=bad)
        assert exc.value.code == "invalid_limit"


def test_accepts_max_rows_bounds():
    empty = lambda s, e, limit: []
    assert run(empty, max_rows=1)["max_rows"] == 1
    assert run(empty, max_rows=100)["max_rows"] == 100


def test_rejects_non_callable_source_like_path():
    for bad in ("C:/logs/scale.log", 123, {"events": []}):
        with pytest.raises(IncidentQueryError) as exc:
            run(bad)
        assert exc.value.code == "invalid_source"


def test_validation_happens_before_source_is_read():
    calls = []

    def source(s, e, limit):
        calls.append((s, e, limit))
        return []

    with pytest.raises(IncidentQueryError):
        run(source, start="2026-12-14T12:30:00", max_rows=10)
    with pytest.raises(IncidentQueryError):
        run(source, max_rows=0)
    assert calls == []


def test_missing_source_is_distinguished():
    result = run(None)
    assert result["status"] == "source_unavailable"
    assert result["events"] == []
    assert result["truncated"] is False
    assert result["multiple_devices"] is False
    assert result["evidence_count"] == 0


def test_source_receives_aware_datetimes_and_limit_plus_one():
    calls = []

    def source(start_dt, end_dt, limit):
        calls.append((start_dt, end_dt, limit))
        return []

    run(source, max_rows=7)
    assert len(calls) == 1
    start_dt, end_dt, limit = calls[0]
    assert start_dt == at(12, 30)
    assert end_dt == at(16, 35)
    assert start_dt.utcoffset() == timedelta(hours=-3)
    assert limit == 8


def test_english_script_error_match_returns_safe_structured_evidence():
    raw = f"{RAW_SENTINEL} Script error when opening serial port"
    result = run(lambda s, e, limit: [event(12, 31, "evt-1", raw)])
    assert result["status"] == "ok"
    assert result["half_open"] is True
    assert result["evidence_count"] == 1
    assert result["truncated"] is False
    assert result["multiple_devices"] is False
    assert result["events"] == [
        {
            "time": "2026-12-14T12:31:00-03:00",
            "event_ref": "evt-1",
            "asset_code": "BAL-01",
            "classification": "script_error",
            "evidence_code": None,
            "cause": "unknown",
        }
    ]
    assert RAW_SENTINEL not in json.dumps(result)


def test_spanish_script_error_matching_with_and_without_accents():
    messages = [
        "Error al ejecutar el script de tara",
        "script falló al iniciar",
        "Fallo de script en balanza",
        "No se pudo ejecutar el script",
        "Excepción de script",
    ]
    events = [event(12, 31 + i, f"evt-{i}", msg) for i, msg in enumerate(messages)]
    result = run(lambda s, e, limit: events)
    assert result["status"] == "ok"
    assert len(result["events"]) == len(messages)
    assert {item["classification"] for item in result["events"]} == {"script_error"}


def test_non_matching_messages_give_no_matching_evidence():
    events = [
        event(12, 31, "evt-1", "Normal weighing completed"),
        event(12, 32, "evt-2", "Connection reset"),
    ]
    result = run(lambda s, e, limit: events)
    assert result["status"] == "no_matching_evidence"
    assert result["events"] == []
    assert result["evidence_count"] == 0
    assert result["truncated"] is False


def test_unknown_asset_events_are_included_and_counted_separately():
    events = [
        event(12, 31, "evt-1", "Error de script", asset_code=None),
        event(12, 32, "evt-2", "Script failure", asset_code="BAL-02"),
        event(12, 33, "evt-3", "Script error", asset_code="  "),
    ]
    result = run(lambda s, e, limit: events)
    assert result["status"] == "ok"
    assert result["evidence_count"] == 3
    assert result["unknown_asset_events"] == 2
    assert result["asset_codes"] == ["BAL-02"]
    assert result["multiple_devices"] is False
    assert [item["asset_code"] for item in result["events"]] == [None, "BAL-02", None]


def test_multiple_devices_reported_with_sorted_codes():
    events = [
        event(12, 31, "evt-1", "Script error", asset_code="BAL-09"),
        event(12, 32, "evt-2", "Error de script", asset_code="BAL-02"),
        event(12, 33, "evt-3", "Script error", asset_code="BAL-09"),
    ]
    result = run(lambda s, e, limit: events)
    assert result["multiple_devices"] is True
    assert result["asset_codes"] == ["BAL-02", "BAL-09"]


def test_truncated_when_source_returns_limit_plus_one_candidates():
    events = [
        event(12, 31 + i, f"evt-{i}", "Script error") for i in range(4)
    ]
    result = run(lambda s, e, limit: events, max_rows=3)
    assert result["status"] == "truncated"
    assert result["truncated"] is True
    assert len(result["events"]) == 3
    assert result["evidence_count"] == 3


def test_exactly_max_rows_is_not_truncated():
    events = [event(12, 31 + i, f"evt-{i}", "Script error") for i in range(3)]
    result = run(lambda s, e, limit: events, max_rows=3)
    assert result["status"] == "ok"
    assert result["truncated"] is False
    assert len(result["events"]) == 3


def test_timeout_at_call_is_distinguished():
    def source(s, e, limit):
        raise TimeoutError("secret host detail")

    result = run(source)
    assert result["status"] == "source_timeout"
    assert result["events"] == []
    assert result["truncated"] is False
    assert "secret host detail" not in json.dumps(result)


def test_timeout_during_iteration_is_distinguished():
    def source(s, e, limit):
        yield event(12, 31, "evt-1", "Script error")
        raise TimeoutError("secret detail")

    result = run(source)
    assert result["status"] == "source_timeout"
    assert result["events"] == []


def test_other_source_failure_is_typed_without_leaking_message():
    def source(s, e, limit):
        raise RuntimeError(f"provider said {RAW_SENTINEL}")

    result = run(source)
    assert result["status"] == "source_error"
    assert result["events"] == []
    assert RAW_SENTINEL not in json.dumps(result)


def test_malformed_event_is_typed_without_leaking_content():
    result = run(lambda s, e, limit: [{"time": at(12, 31), "message": RAW_SENTINEL}])
    assert result["status"] == "source_error"
    assert result["events"] == []
    assert RAW_SENTINEL not in json.dumps(result)


def test_half_open_window_filters_events():
    events = [
        event(12, 30, "at-start", "Script error"),
        event(16, 35, "at-end", "Script error"),
        event(11, 59, "before", "Script error"),
    ]
    result = run(lambda s, e, limit: events)
    assert [item["event_ref"] for item in result["events"]] == ["at-start"]


def test_events_are_sorted_and_scale_event_objects_accepted():
    events = [
        ScaleEvent(at(13, 0), "evt-b", "Script error", "BAL-01"),
        ScaleEvent(at(12, 45), "evt-a", "Script error", None),
    ]
    result = run(lambda s, e, limit: events)
    assert result["status"] == "ok"
    assert [item["event_ref"] for item in result["events"]] == ["evt-a", "evt-b"]
    assert result["unknown_asset_events"] == 1


def test_scripting_error_operation_set_phrase_matches_safely():
    raw = f"{RAW_SENTINEL} Failed executing operation set, result is ScriptingError"
    result = run(lambda s, e, limit: [event(12, 31, "1042", raw, asset_code=None)])
    assert result["status"] == "ok"
    assert result["events"] == [
        {
            "time": "2026-12-14T12:31:00-03:00",
            "event_ref": "1042",
            "asset_code": None,
            "classification": "script_error",
            "evidence_code": None,
            "cause": "unknown",
        }
    ]
    assert RAW_SENTINEL not in json.dumps(result)


def test_typed_evidence_code_is_returned_without_raw_details():
    sentinel = "RAW_INFO_CONVERSION_SENTINEL_5512"
    raw_message = (
        "Failed executing operation set, result is ScriptingError " + sentinel
    )
    event_obj = ScaleEvent(
        at(12, 31),
        "evt-evidence",
        raw_message,
        None,
        incidents.EVIDENCE_SQL_DATETIME_CONVERSION,
    )
    result = run(lambda s, e, limit: [event_obj])
    assert result["status"] == "ok"
    payload = result["events"][0]
    assert payload["evidence_code"] == "sql_datetime_conversion"
    assert payload["cause"] == "unknown"
    assert payload["asset_code"] is None
    assert sentinel not in json.dumps(result)


def test_unrecognized_evidence_code_is_rejected_without_echoing_it():
    sentinel = "RAW_EVIDENCE_VALUE_SENTINEL_7719"
    raw = {
        "time": at(12, 31),
        "event_ref": "evt-1",
        "message": "Failed executing operation set, result is ScriptingError",
        "asset_code": None,
        "evidence_code": sentinel,
    }
    result = run(lambda s, e, limit: [raw])
    assert result["status"] == "source_error"
    assert result["events"] == []
    assert sentinel not in json.dumps(result)


def test_source_unavailable_signal_maps_to_source_unavailable():
    def source(s, e, limit):
        raise incidents.SourceUnavailable("disabled host detail")

    result = run(source)
    assert result["status"] == "source_unavailable"
    assert result["events"] == []
    assert "host detail" not in json.dumps(result)


def test_source_called_once_for_full_read():
    calls = []

    def source(s, e, limit):
        calls.append(1)
        return [event(12, 31, "evt-1", "Script error")]

    result = run(source)
    assert result["status"] == "ok"
    assert calls == [1]
