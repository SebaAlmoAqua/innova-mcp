import json
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader.scale_correlation import (
    ScaleCorrelationError,
    correlate_scale,
)

PLANT_TZ = timezone(timedelta(hours=-3))
EVENT_TIME = datetime(2026, 12, 14, 12, 0, tzinfo=PLANT_TZ)
INIT_TIME = EVENT_TIME - timedelta(minutes=5)
RAW_SENTINEL = "RAW_DEVICE_NAME_SENTINEL_7731"


def init(
    *,
    controller_id=105,
    time=INIT_TIME,
    station_number=5,
    event_ref=1001,
):
    return {
        "controller_id": controller_id,
        "time": time,
        "station_number": station_number,
        "event_ref": event_ref,
    }


def device(
    *,
    device_id=42,
    name="M2200 Empaque 5",
    active=True,
    devicetype=177,
):
    return {
        "device": device_id,
        "name": name,
        "active": active,
        "devicetype": devicetype,
    }


def scale(device_id=42, station=5, **overrides):
    values = {
        "device_id": device_id,
        "name": f"M2200 Empaque {station}",
        "active": True,
        "devicetype": 177,
    }
    values.update(overrides)
    return device(**values)


def printer(device_id=84, station=5, **overrides):
    values = {
        "device_id": device_id,
        "name": f"Impresora Empaque {station}",
        "active": True,
        "devicetype": 156,
    }
    values.update(overrides)
    return device(**values)


def run(
    controller_id=105,
    event_time=EVENT_TIME,
    initializations=None,
    devices=None,
    *,
    truncated=False,
):
    if initializations is None:
        initializations = [init()]
    if devices is None:
        devices = [scale(), printer()]
    return correlate_scale(
        controller_id,
        event_time,
        initializations,
        devices,
        truncated=truncated,
    )


def test_unique_prior_initialization_and_exact_devices_are_indirect():
    result = run(
        devices=[
            scale(42),
            printer(84),
            scale(999, name=f"M2200 Empaque 5 Extra {RAW_SENTINEL}"),
        ]
    )

    assert result["status"] == "indirect"
    assert result["reason"] == "matched_indirectly"
    assert result["controller_id"] == 105
    assert result["event_time"] == EVENT_TIME.isoformat()
    assert result["station_number"] == 5
    assert result["evidence_event_refs"] == [1001]
    assert result["candidate_scale_ids"] == [42]
    assert result["candidate_printer_ids"] == [84]
    assert result["missing_evidence"] == []
    assert result["box"] == "unknown"
    assert result["print"] == "unknown"
    assert result["root_cause"] == "unknown"
    assert result["warnings"]
    rendered = json.dumps(result)
    assert "Empaque" not in rendered
    assert RAW_SENTINEL not in rendered


def test_future_initializations_are_ignored_for_selection_and_conflicts():
    future_conflict = init(
        time=EVENT_TIME + timedelta(seconds=1),
        station_number=9,
        event_ref=1002,
    )
    result = run(initializations=[init(), future_conflict])

    assert result["status"] == "indirect"
    assert result["station_number"] == 5
    assert result["evidence_event_refs"] == [1001]

    only_future = run(initializations=[future_conflict])
    assert only_future["status"] == "insufficient"
    assert only_future["reason"] == "no_prior_initialization"
    assert only_future["station_number"] is None
    assert only_future["evidence_event_refs"] == []
    assert only_future["candidate_scale_ids"] == []
    assert only_future["candidate_printer_ids"] == []
    assert only_future["missing_evidence"] == ["prior_initialization"]


def test_equal_timestamp_initialization_is_not_prior():
    result = run(initializations=[init(time=EVENT_TIME)])

    assert result["status"] == "insufficient"
    assert result["reason"] == "no_prior_initialization"
    assert result["station_number"] is None
    assert result["evidence_event_refs"] == []
    assert result["candidate_scale_ids"] == []
    assert result["candidate_printer_ids"] == []
    assert result["missing_evidence"] == ["prior_initialization"]


def test_other_controller_initializations_are_ignored():
    other = init(
        controller_id=106,
        station_number=9,
        event_ref=1002,
    )
    result = run(initializations=[other, init()])

    assert result["status"] == "indirect"
    assert result["station_number"] == 5
    assert result["evidence_event_refs"] == [1001]

    only_other = run(initializations=[other])
    assert only_other["status"] == "insufficient"
    assert only_other["reason"] == "no_prior_initialization"


def test_conflicting_prior_stations_abstain():
    conflicting = init(station_number=9, event_ref=1002)
    result = run(initializations=[init(), conflicting])

    assert result["status"] == "ambiguous"
    assert result["reason"] == "conflicting_stations"
    assert result["station_number"] is None
    assert result["evidence_event_refs"] == [1001, 1002]
    assert result["candidate_scale_ids"] == []
    assert result["candidate_printer_ids"] == []
    assert result["missing_evidence"] == []


def test_truncated_evidence_abstains_without_partial_candidates():
    result = run(truncated=True)

    assert result["status"] == "insufficient"
    assert result["reason"] == "evidence_truncated"
    assert result["station_number"] is None
    assert result["evidence_event_refs"] == []
    assert result["candidate_scale_ids"] == []
    assert result["candidate_printer_ids"] == []
    assert result["missing_evidence"] == ["complete_initialization_evidence"]


def test_missing_controller_id_abstains():
    result = run(controller_id=None)

    assert result["status"] == "insufficient"
    assert result["reason"] == "missing_controller_id"
    assert result["controller_id"] is None
    assert result["station_number"] is None
    assert result["candidate_scale_ids"] == []
    assert result["candidate_printer_ids"] == []
    assert result["missing_evidence"] == ["controller_id"]


def test_no_initializations_are_insufficient():
    result = run(initializations=[])

    assert result["status"] == "insufficient"
    assert result["reason"] == "no_prior_initialization"
    assert result["station_number"] is None
    assert result["missing_evidence"] == ["prior_initialization"]


@pytest.mark.parametrize(
    "candidate",
    [
        scale(active=False),
        scale(devicetype=176),
        scale(devicetype=178),
        scale(name="M2200 Empaque 55"),
        scale(name="M2200 Empaque 15"),
        scale(name="M2200 Empaque 5 Extra"),
        scale(name="M2200 Empaque 5 "),
        scale(name=" M2200 Empaque 5"),
        scale(name="m2200 empaque 5"),
        scale(name="M2200 Empaque 50"),
        scale(name="X M2200 Empaque 5"),
    ],
)
def test_scale_requires_exact_active_type_and_name(candidate):
    result = run(devices=[candidate, printer()])

    assert result["status"] == "insufficient"
    assert result["reason"] == "missing_device_evidence"
    assert result["candidate_scale_ids"] == []
    assert result["candidate_printer_ids"] == [84]
    assert result["missing_evidence"] == ["scale_device"]


@pytest.mark.parametrize(
    "candidate",
    [
        printer(active=False),
        printer(devicetype=177),
        printer(devicetype=155),
        printer(name="Impresora Empaque 55"),
        printer(name="Impresora Empaque 15"),
        printer(name="Impresora Empaque 5 Extra"),
        printer(name="impresora empaque 5"),
        printer(name="X Impresora Empaque 5"),
    ],
)
def test_printer_requires_exact_active_type_and_name(candidate):
    result = run(devices=[scale(), candidate])

    assert result["status"] == "insufficient"
    assert result["reason"] == "missing_device_evidence"
    assert result["candidate_scale_ids"] == [42]
    assert result["candidate_printer_ids"] == []
    assert result["missing_evidence"] == ["printer_device"]


def test_multiple_exact_scale_matches_are_ambiguous():
    result = run(devices=[scale(43), scale(42), printer(84)])

    assert result["status"] == "ambiguous"
    assert result["reason"] == "ambiguous_device_matches"
    assert result["station_number"] == 5
    assert result["candidate_scale_ids"] == [42, 43]
    assert result["candidate_printer_ids"] == [84]
    assert result["missing_evidence"] == []


def test_multiple_exact_printer_matches_are_ambiguous():
    result = run(devices=[scale(42), printer(85), printer(84)])

    assert result["status"] == "ambiguous"
    assert result["reason"] == "ambiguous_device_matches"
    assert result["candidate_scale_ids"] == [42]
    assert result["candidate_printer_ids"] == [84, 85]
    assert result["missing_evidence"] == []


def test_duplicate_device_rows_do_not_create_ambiguity():
    result = run(devices=[scale(42), scale(42), printer(84), printer(84)])

    assert result["status"] == "indirect"
    assert result["candidate_scale_ids"] == [42]
    assert result["candidate_printer_ids"] == [84]


def test_suffix_controller_station_and_event_refs_are_never_device_ids():
    initializations = [init(controller_id=5, station_number=5, event_ref=105)]
    devices = [
        scale(99),
        printer(77),
        device(device_id=5, name="Unrelated 5", active=True, devicetype=177),
        device(device_id=105, name="Unrelated 105", active=True, devicetype=177),
        device(device_id=9005, name="Unrelated 9005", active=True, devicetype=177),
        device(device_id=5, name="M2200 Empaque 5", active=True, devicetype=1),
        device(device_id=105, name="M2200 Empaque 5", active=False, devicetype=177),
    ]

    result = run(
        controller_id=5,
        initializations=initializations,
        devices=devices,
    )

    assert result["status"] == "indirect"
    assert result["station_number"] == 5
    assert result["candidate_scale_ids"] == [99]
    assert result["candidate_printer_ids"] == [77]
    assert 5 not in result["candidate_scale_ids"]
    assert 105 not in result["candidate_scale_ids"]
    assert 9005 not in result["candidate_scale_ids"]


def test_same_station_records_reduce_to_sorted_unique_evidence_refs():
    initializations = [
        init(time=INIT_TIME - timedelta(minutes=10), event_ref=1002),
        init(time=INIT_TIME - timedelta(minutes=5), event_ref=1001),
        init(time=INIT_TIME - timedelta(minutes=1), event_ref=1001),
    ]

    result = run(initializations=initializations)

    assert result["status"] == "indirect"
    assert result["station_number"] == 5
    assert result["evidence_event_refs"] == [1001, 1002]


def test_timezone_aware_comparison_respects_instants():
    utc = timezone.utc
    prior_utc = init(
        time=(EVENT_TIME - timedelta(minutes=2)).astimezone(utc),
        event_ref=1001,
    )
    future_utc = init(
        time=(EVENT_TIME + timedelta(seconds=2)).astimezone(utc),
        station_number=9,
        event_ref=1002,
    )

    result = run(
        event_time=EVENT_TIME,
        initializations=[future_utc, prior_utc],
    )

    assert result["status"] == "indirect"
    assert result["station_number"] == 5
    assert result["evidence_event_refs"] == [1001]
    assert result["event_time"] == EVENT_TIME.isoformat()


def test_raw_text_in_unmatched_evidence_is_never_echoed():
    devices = [
        scale(42),
        printer(84),
        device(
            device_id=999,
            name=RAW_SENTINEL,
            active=True,
            devicetype=177,
        ),
    ]
    result = run(devices=devices)

    assert result["status"] == "indirect"
    assert RAW_SENTINEL not in json.dumps(result)
    assert result["candidate_scale_ids"] == [42]


@pytest.mark.parametrize("controller_id", [0, -1, True, "105", 1.5])
def test_invalid_controller_id_rejected(controller_id):
    with pytest.raises(ScaleCorrelationError) as exc:
        run(controller_id=controller_id)

    assert exc.value.code == "invalid_controller_id"


def test_naive_event_time_rejected():
    with pytest.raises(ScaleCorrelationError) as exc:
        run(event_time=datetime(2026, 12, 14, 12, 0))

    assert exc.value.code == "invalid_event_time"


def test_non_boolean_truncated_rejected():
    with pytest.raises(ScaleCorrelationError) as exc:
        run(truncated=1)

    assert exc.value.code == "invalid_truncated"


def test_malformed_initialization_rejected():
    bad = init()
    bad["time"] = datetime(2026, 12, 14, 11, 55)

    with pytest.raises(ScaleCorrelationError) as exc:
        run(initializations=[bad])

    assert exc.value.code == "invalid_initialization"


def test_malformed_device_rejected():
    bad = printer()
    bad["active"] = "yes"

    with pytest.raises(ScaleCorrelationError) as exc:
        run(devices=[scale(), bad])

    assert exc.value.code == "invalid_device"
