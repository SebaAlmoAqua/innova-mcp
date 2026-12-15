import json
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import sap_packing
from innova_reader.sap_packing import (
    BUSINESS_VALIDATION_REASONS,
    DEFAULT_MAX_ROWS,
    MAX_ROWS_LIMIT,
    MAX_WINDOW,
    PLANT_TIMEZONE,
    SAP_PACKING_ENV,
    SAP_PACKING_WARNING,
    ALLOWED_REASON_CODES,
    PackingIntegrationRecord,
    SapPackingError,
    analyze_sap_packing,
    normalize_reason_code,
    parse_sap_packing_request,
    sap_packing_allowed,
)
from innova_reader.sap_packing_sql import read_sap_packing_records

TZ = PLANT_TIMEZONE
SYN_START = "2026-12-15T10:30:00-03:00"
SYN_END = "2026-12-15T10:56:00-03:00"
RAW_SENTINEL = (
    "<soap><user>DOMAIN\\operator</user><barcode>SYN-BARCODE-42</barcode></soap>"
)


def _request(start=SYN_START, end=SYN_END, max_rows=DEFAULT_MAX_ROWS):
    return parse_sap_packing_request(
        start=start, end=end, max_rows=max_rows
    )


def _record(
    pack_id,
    minute=35,
    second=0,
    *,
    station_id=201,
    station_name="Empaque Demo 1",
    lot_id=9901,
    lot_code="SYN-LOT-901",
    material_id=9901,
    material_code="SYN-MAT-A",
    rtype=1,
    itgr_status=2,
    reason_code="ok",
    day=15,
    hour=10,
):
    return PackingIntegrationRecord(
        pack_id=pack_id,
        regtime=datetime(2026, 12, day, hour, minute, second, tzinfo=TZ),
        station_id=station_id,
        station_name=station_name,
        lot_id=lot_id,
        lot_code=lot_code,
        material_id=material_id,
        material_code=material_code,
        rtype=rtype,
        itgr_status=itgr_status,
        reason_code=reason_code,
    )


def test_domain_constants_match_contract():
    assert SAP_PACKING_ENV == "INNOVA_SAP_PACKING"
    assert DEFAULT_MAX_ROWS == 500
    assert MAX_ROWS_LIMIT == 2000
    assert MAX_WINDOW == timedelta(hours=6)
    assert PLANT_TIMEZONE.utcoffset(None) == timedelta(hours=-3)
    assert SAP_PACKING_WARNING == (
        "Historical replica packing integration evidence only; never exposes"
        " raw SOAP XML, raw status text, barcodes or usernames, and does not"
        " prove a hardware or cable fault."
    )
    assert set(ALLOWED_REASON_CODES) == {
        "empty",
        "ok",
        "sap_program_or_inconsistency",
        "weight_out_of_range",
        "units_mismatch",
        "other_sap_rejection",
    }
    assert BUSINESS_VALIDATION_REASONS == frozenset(
        {"weight_out_of_range", "units_mismatch"}
    )


def test_opt_in_helper_reads_truthy_and_invalid_values(monkeypatch):
    monkeypatch.delenv(SAP_PACKING_ENV, raising=False)
    assert sap_packing_allowed() is False
    assert sap_packing_allowed({}) is False
    for value in ("1", "true", "TRUE", " yes ", "on", "On"):
        assert sap_packing_allowed({SAP_PACKING_ENV: value}) is True
    for value in ("0", "false", "", " off", "no", "enabled"):
        assert sap_packing_allowed({SAP_PACKING_ENV: value}) is False
    monkeypatch.setenv(SAP_PACKING_ENV, "yes")
    assert sap_packing_allowed() is True


@pytest.mark.parametrize(
    "start, end, code",
    [
        ("2026-12-15T10:30:00", SYN_END, "invalid_window"),
        ("2026-12-15T10:30:00Z", SYN_END, "invalid_window"),
        ("2026-12-15T10:30:00+00:00", SYN_END, "invalid_window"),
        ("2026-12-15T10:30:00-04:00", SYN_END, "invalid_window"),
        (None, SYN_END, "invalid_window"),
        (123, SYN_END, "invalid_window"),
        ("2026-13-01T10:30:00-03:00", SYN_END, "invalid_window"),
        (SYN_END, SYN_START, "invalid_window"),
        (SYN_START, SYN_START, "invalid_window"),
        ("2026-12-15T10:00:00-03:00", "2026-12-15T16:00:01-03:00", "invalid_window"),
        (SYN_START, "2026-12-15T10:56:00-04:00", "invalid_window"),
    ],
)
def test_parse_rejects_invalid_windows(start, end, code):
    with pytest.raises(SapPackingError) as caught:
        parse_sap_packing_request(start=start, end=end)
    assert caught.value.code == code


@pytest.mark.parametrize(
    "value",
    [True, False, 0, -1, MAX_ROWS_LIMIT + 1, "500", 500.0, None],
)
def test_parse_rejects_invalid_max_rows(value):
    with pytest.raises(SapPackingError) as caught:
        parse_sap_packing_request(
            start=SYN_START, end=SYN_END, max_rows=value
        )
    assert caught.value.code == "invalid_limit"


def test_parse_accepts_valid_window_and_boundaries():
    request = parse_sap_packing_request(start=SYN_START, end=SYN_END)
    assert request.start == datetime(2026, 12, 15, 10, 30, tzinfo=TZ)
    assert request.end == datetime(2026, 12, 15, 10, 56, tzinfo=TZ)
    assert request.max_rows == DEFAULT_MAX_ROWS

    minute_precision = parse_sap_packing_request(
        start="2026-12-15T10:30-03:00",
        end="2026-12-15T16:30:00-03:00",
        max_rows=MAX_ROWS_LIMIT,
    )
    assert minute_precision.start == datetime(2026, 12, 15, 10, 30, tzinfo=TZ)
    assert minute_precision.end == datetime(2026, 12, 15, 16, 30, tzinfo=TZ)
    assert minute_precision.max_rows == MAX_ROWS_LIMIT

    smallest = parse_sap_packing_request(
        start=SYN_START, end=SYN_END, max_rows=1
    )
    assert smallest.max_rows == 1


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, "empty"),
        ("", "empty"),
        ("   ", "empty"),
        ("ok", "ok"),
        ("OK", "ok"),
        (" Ok ", "ok"),
        ("empty", "empty"),
        ("weight_out_of_range", "weight_out_of_range"),
        ("units_mismatch", "units_mismatch"),
        ("sap_program_or_inconsistency", "sap_program_or_inconsistency"),
        ("other_sap_rejection", "other_sap_rejection"),
        ("Error de programa o inconsistencia", "sap_program_or_inconsistency"),
        (
            "  Error de programa o inconsistencia  ",
            "sap_program_or_inconsistency",
        ),
        (
            "Peso está fuera de rango para la caja",
            "weight_out_of_range",
        ),
        ("Peso 12.5 kg fuera de rango", "weight_out_of_range"),
        (
            "Las unidades no corresponden a caja",
            "units_mismatch",
        ),
        ("unidades no corresponden a caja", "units_mismatch"),
        ("Error de red desconocido", "other_sap_rejection"),
        (RAW_SENTINEL, "other_sap_rejection"),
    ],
)
def test_normalize_reason_code_allowlists_and_redacts(raw, expected):
    result = normalize_reason_code(raw)
    assert result == expected
    assert result in ALLOWED_REASON_CODES
    assert RAW_SENTINEL not in result


def test_analysis_filters_half_open_window_and_reports_no_activity():
    request = _request(
        start="2026-12-15T10:30:00-03:00",
        end="2026-12-15T10:31:00-03:00",
    )
    records = [
        _record(1, minute=29, second=59, rtype=3, itgr_status=5, reason_code="ok"),
        _record(2, minute=30, second=0),
        _record(3, minute=30, second=59),
        _record(4, minute=31, second=0, rtype=3, itgr_status=5, reason_code="ok"),
    ]
    payload = analyze_sap_packing(records, request=request)

    assert payload["status"] == "ok"
    assert payload["half_open"] is True
    assert payload["classification"] == "healthy"
    assert payload["total_packs"] == 2
    assert payload["ok_count"] == 2
    assert payload["rejected_count"] == 0
    assert payload["other_count"] == 0
    assert payload["rejection_rate"] == 0.0
    assert payload["by_reason"] == {}
    assert payload["affected_lots"] == []
    assert payload["affected_lots_truncated"] is False
    assert payload["affected_materials_count"] == 0
    assert payload["overlapping_ok_and_rejected_pairs"] == 0
    assert payload["warning"] == SAP_PACKING_WARNING
    assert payload["start"] == "2026-12-15T10:30:00-03:00"
    assert payload["end"] == "2026-12-15T10:31:00-03:00"
    assert payload["max_rows"] == DEFAULT_MAX_ROWS
    assert payload["truncated"] is False

    empty = analyze_sap_packing([], request=request)
    assert empty["status"] == "no_matching_evidence"
    assert empty["classification"] == "no_activity"
    assert empty["total_packs"] == 0
    assert empty["rejection_rate"] == 0.0
    assert empty["by_station"] == []
    assert empty["by_minute"] == []
    assert json.loads(json.dumps(empty)) == empty


def test_analysis_classifies_ok_other_and_rejected_with_redacted_reasons():
    request = _request()
    records = [
        _record(1, minute=35),
        _record(2, minute=35, second=30, rtype=1, itgr_status=3, reason_code=""),
        _record(
            3,
            minute=36,
            lot_id=9910,
            lot_code="SYN-LOT-910",
            material_id=9910,
            material_code="SYN-MAT-X",
            rtype=3,
            itgr_status=5,
            reason_code="Error de programa o inconsistencia",
        ),
        _record(
            4,
            minute=36,
            second=30,
            lot_id=9910,
            lot_code="SYN-LOT-910",
            material_id=9910,
            material_code="SYN-MAT-X",
            rtype=1,
            itgr_status=5,
            reason_code="ok",
        ),
        _record(
            5,
            minute=37,
            lot_id=9910,
            lot_code="SYN-LOT-910",
            material_id=9910,
            material_code="SYN-MAT-X",
            rtype=3,
            itgr_status=1,
            reason_code="empty",
        ),
        _record(
            6,
            minute=37,
            second=30,
            lot_id=9910,
            lot_code="SYN-LOT-910",
            material_id=9910,
            material_code="SYN-MAT-X",
            rtype=3,
            itgr_status=5,
            reason_code=RAW_SENTINEL,
        ),
    ]
    payload = analyze_sap_packing(records, request=request)

    assert payload["total_packs"] == 6
    assert payload["ok_count"] == 1
    assert payload["other_count"] == 1
    assert payload["rejected_count"] == 4
    assert payload["rejection_rate"] == round(4 / 6, 4)
    by_reason = payload["by_reason"]
    assert by_reason == {
        "sap_program_or_inconsistency": 1,
        "other_sap_rejection": 3,
    }
    assert list(by_reason) == [
        "other_sap_rejection",
        "sap_program_or_inconsistency",
    ]
    serialized = json.dumps(payload)
    assert RAW_SENTINEL not in serialized
    assert "Error de programa o inconsistencia" not in serialized
    assert payload["classification"] == "isolated_sap_rejection"


def test_analysis_groups_by_minute_chronologically():
    request = _request()
    records = [
        _record(1, minute=35, second=0),
        _record(2, minute=35, second=20, rtype=1, itgr_status=3, reason_code=""),
        _record(3, minute=35, second=40),
        _record(
            4,
            minute=36,
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(5, minute=38),
    ]
    payload = analyze_sap_packing(records, request=request)

    assert payload["by_minute"] == [
        {
            "minute": "2026-12-15T10:35-03:00",
            "ok": 2,
            "rejected": 0,
            "other": 1,
        },
        {
            "minute": "2026-12-15T10:36-03:00",
            "ok": 0,
            "rejected": 1,
            "other": 0,
        },
        {
            "minute": "2026-12-15T10:38-03:00",
            "ok": 1,
            "rejected": 0,
            "other": 0,
        },
    ]


def test_analysis_groups_by_station_with_counts_and_sorting():
    request = _request()
    records = [
        _record(1, minute=35, station_id=1, station_name="Station One"),
        _record(2, minute=35, second=10, station_id=100, station_name="Station Hundred"),
        _record(
            3,
            minute=36,
            station_id=5,
            station_name="Station Five",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            4,
            minute=37,
            station_id=5,
            station_name="Station Five",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            5,
            minute=36,
            station_id=1,
            station_name="Station One",
            rtype=3,
            itgr_status=5,
            reason_code="weight_out_of_range",
        ),
        _record(
            6,
            minute=36,
            station_id=100,
            station_name="Station Hundred",
            rtype=3,
            itgr_status=5,
            reason_code="units_mismatch",
        ),
        _record(
            7,
            minute=36,
            station_id=None,
            station_name=None,
            rtype=3,
            itgr_status=5,
            reason_code="other_sap_rejection",
        ),
        _record(
            8,
            minute=37,
            station_id=None,
            station_name=None,
            rtype=1,
            itgr_status=3,
            reason_code="",
        ),
    ]
    payload = analyze_sap_packing(records, request=request)

    station_ids = [item["station_id"] for item in payload["by_station"]]
    assert station_ids == [5, 1, 100, None]
    five = payload["by_station"][0]
    assert five == {
        "station_id": 5,
        "station_name": "Station Five",
        "ok_count": 0,
        "rejected_count": 2,
        "pending_count": 2,
        "first_rejection": "2026-12-15T10:36:00-03:00",
        "last_rejection": "2026-12-15T10:37:00-03:00",
    }
    one = payload["by_station"][1]
    assert one["ok_count"] == 1
    assert one["rejected_count"] == 1
    assert one["pending_count"] == 1
    assert one["first_rejection"] == "2026-12-15T10:36:00-03:00"
    assert one["last_rejection"] == "2026-12-15T10:36:00-03:00"
    missing = payload["by_station"][3]
    assert missing["station_id"] is None
    assert missing["station_name"] is None
    assert missing["ok_count"] == 0
    assert missing["rejected_count"] == 1
    assert missing["pending_count"] == 1


def test_station_pending_count_tracks_rejected_pending_packs():
    request = _request()
    payload = analyze_sap_packing(
        [
            _record(
                1,
                minute=35,
                station_id=201,
                rtype=3,
                itgr_status=5,
                reason_code="other_sap_rejection",
            )
        ],
        request=request,
    )

    station = payload["by_station"][0]
    assert station["rejected_count"] == 1
    assert station["pending_count"] == 1


def test_station_pending_count_ignores_rejected_not_pending_packs():
    request = _request()
    payload = analyze_sap_packing(
        [
            _record(
                1,
                minute=35,
                station_id=201,
                rtype=1,
                itgr_status=5,
                reason_code="other_sap_rejection",
            )
        ],
        request=request,
    )

    station = payload["by_station"][0]
    assert station["rejected_count"] == 1
    assert station["pending_count"] == 0


def test_station_pending_count_ignores_other_packs():
    request = _request()
    payload = analyze_sap_packing(
        [
            _record(
                1,
                minute=35,
                station_id=201,
                rtype=2,
                itgr_status=0,
                reason_code="",
            )
        ],
        request=request,
    )

    assert payload["other_count"] == 1
    station = payload["by_station"][0]
    assert station["pending_count"] == 0
    assert station["ok_count"] == 0
    assert station["rejected_count"] == 0


def test_analysis_caps_affected_lots_at_fifty_and_flags_truncation():
    request = _request(max_rows=MAX_ROWS_LIMIT)
    records = [
        _record(
            index,
            minute=35,
            lot_id=index + 1,
            lot_code=f"SYN-LOT-{index:03d}",
            station_id=1,
            rtype=3,
            itgr_status=5,
            reason_code="units_mismatch",
        )
        for index in range(55)
    ]
    records.append(
        _record(
            999,
            minute=35,
            lot_id=9999,
            lot_code="   ",
            station_id=1,
            rtype=3,
            itgr_status=5,
            reason_code="units_mismatch",
        )
    )
    payload = analyze_sap_packing(records, request=request)

    assert len(payload["affected_lots"]) == 50
    assert payload["affected_lots"][0] == "SYN-LOT-000"
    assert payload["affected_lots"][-1] == "SYN-LOT-049"
    assert payload["affected_lots_truncated"] is True
    assert payload["classification"] == "business_validation_rejection"


def test_analysis_counts_material_identities_and_overlap_pairs():
    request = _request()
    records = [
        _record(1, minute=35, lot_id=77, material_id=88, material_code="SYN-MAT-A"),
        _record(
            2,
            minute=36,
            lot_id=77,
            material_id=88,
            material_code="SYN-MAT-A",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            3,
            minute=36,
            lot_id=77,
            material_id=88,
            material_code="SYN-MAT-A",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            4,
            minute=36,
            lot_id=99,
            lot_code="SYN-LOT-902",
            material_id=None,
            material_code="SYN-MAT-B",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            5,
            minute=37,
            lot_id=None,
            material_id=88,
            material_code="SYN-MAT-A",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            6,
            minute=37,
            lot_id=None,
            material_id=None,
            material_code="",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
    ]
    payload = analyze_sap_packing(records, request=request)

    assert payload["overlapping_ok_and_rejected_pairs"] == 1
    assert payload["affected_materials_count"] == 2
    assert payload["classification"] == "sap_service_degradation"


def test_analysis_classifies_multi_station_sap_degradation():
    request = _request()
    records = [
        _record(
            1,
            minute=35,
            station_id=201,
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
        _record(
            2,
            minute=35,
            station_id=202,
            station_name="Empaque Demo 2",
            lot_id=9902,
            lot_code="SYN-LOT-902",
            material_id=9902,
            material_code="SYN-MAT-B",
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        ),
    ]
    payload = analyze_sap_packing(records, request=request)

    rejected_stations = [
        item["station_id"]
        for item in payload["by_station"]
        if item["station_id"] is not None and item["rejected_count"] > 0
    ]
    assert rejected_stations == [201, 202]
    assert payload["overlapping_ok_and_rejected_pairs"] == 0
    assert payload["classification"] == "sap_service_degradation"


def test_analysis_classifies_single_station_rejection_as_isolated():
    request = _request()
    records = [
        _record(
            1,
            minute=35,
            station_id=201,
            rtype=3,
            itgr_status=5,
            reason_code="sap_program_or_inconsistency",
        )
    ]
    payload = analyze_sap_packing(records, request=request)

    assert payload["overlapping_ok_and_rejected_pairs"] == 0
    assert payload["classification"] == "isolated_sap_rejection"

    other_only = analyze_sap_packing(
        [
            _record(
                2,
                minute=36,
                station_id=201,
                rtype=3,
                itgr_status=5,
                reason_code="other_sap_rejection",
            )
        ],
        request=request,
    )
    assert other_only["classification"] == "isolated_sap_rejection"


def test_analysis_classifies_business_validation_rejection():
    request = _request()
    records = [
        _record(
            1,
            minute=35,
            station_id=201,
            rtype=3,
            itgr_status=5,
            reason_code="weight_out_of_range",
        ),
        _record(
            2,
            minute=35,
            station_id=202,
            station_name="Empaque Demo 2",
            rtype=3,
            itgr_status=5,
            reason_code="units_mismatch",
        ),
    ]
    payload = analyze_sap_packing(records, request=request)

    assert set(payload["by_reason"]) <= BUSINESS_VALIDATION_REASONS
    assert payload["classification"] == "business_validation_rejection"


def test_analysis_marks_truncated_status_only_when_activity_exists():
    request = _request()
    records = [_record(1, minute=35)]
    truncated = analyze_sap_packing(records, request=request, truncated=True)
    assert truncated["truncated"] is True
    assert truncated["status"] == "truncated"

    empty_truncated = analyze_sap_packing(
        [], request=request, truncated=True
    )
    assert empty_truncated["status"] == "no_matching_evidence"
    assert empty_truncated["classification"] == "no_activity"


class FakeCursor:
    def __init__(self, rows=(), *, fetchall_only=False):
        self.rows = list(rows)
        self.executed = []
        self.fetchmany_calls = []
        self.fetchall_calls = 0
        self._fetchall_only = fetchall_only
        if fetchall_only:
            self.fetchmany = None

    def execute(self, statement, params=None):
        self.executed.append((statement, params))

    def fetchmany(self, size):
        if self._fetchall_only:
            raise AssertionError("fetchmany should not be called")
        self.fetchmany_calls.append(size)
        return self.rows[:size]

    def fetchall(self):
        self.fetchall_calls += 1
        return self.rows


def _row(
    pack_id=1,
    regtime=datetime(2026, 12, 15, 10, 35),
    station_id=201,
    station_name="Empaque Demo 1",
    lot_id=9901,
    lot_code="SYN-LOT-901",
    material_id=9901,
    material_code="SYN-MAT-A",
    rtype=1,
    itgr_status=2,
    reason_code="ok",
):
    return (
        pack_id,
        regtime,
        station_id,
        station_name,
        lot_id,
        lot_code,
        material_id,
        material_code,
        rtype,
        itgr_status,
        reason_code,
    )


def test_sql_reader_runs_single_fixed_parameterized_proc_packs_query():
    cursor = FakeCursor([_row()])

    records, truncated = read_sap_packing_records(
        cursor,
        datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 12, 15, 13, 56, tzinfo=timezone.utc),
        500,
    )

    assert truncated is False
    assert len(cursor.executed) == 1
    statement, params = cursor.executed[0]
    assert statement.startswith("SELECT TOP (?)")
    assert "p.id, p.regtime, p.station, s.name, p.lot, l.code" in statement
    assert "p.material, m.code, p.rtype, p.custom_itgrstatus" in statement
    assert "FROM dbo.proc_packs AS p" in statement
    assert "LEFT JOIN dbo.proc_stations AS s ON s.station = p.station" in statement
    assert "LEFT JOIN dbo.proc_lots AS l ON l.lot = p.lot" in statement
    assert "LEFT JOIN dbo.proc_materials AS m ON m.material = p.material" in statement
    assert "WHERE p.regtime >= ? AND p.regtime < ?" in statement
    assert "ORDER BY p.regtime, p.id" in statement
    assert statement.count("?") == 3
    for allowed in (
        "'empty'",
        "'ok'",
        "'sap_program_or_inconsistency'",
        "'weight_out_of_range'",
        "'units_mismatch'",
        "'other_sap_rejection'",
        "'Error de programa o inconsistencia'",
        "'Peso%fuera de rango%'",
        "'%unidades no corresponden a caja%'",
    ):
        assert allowed in statement
    lowered = statement.lower()
    for forbidden in (
        "itgr_wsstaging",
        "proc_unitoplog",
        "cus_sapbarcode",
        "username",
        "password",
        "soap",
    ):
        assert forbidden not in lowered
    assert "p.custom_itgrstatusinfo," not in lowered
    assert params == [
        501,
        datetime(2026, 12, 15, 10, 30),
        datetime(2026, 12, 15, 10, 56),
    ]
    assert all(param.tzinfo is None for param in params[1:])
    assert cursor.fetchmany_calls == [501]
    assert records[0].pack_id == 1
    assert records[0].regtime == datetime(2026, 12, 15, 10, 35, tzinfo=TZ)
    assert records[0].regtime.utcoffset() == timedelta(hours=-3)
    assert records[0].station_id == 201
    assert records[0].station_name == "Empaque Demo 1"
    assert records[0].lot_id == 9901
    assert records[0].lot_code == "SYN-LOT-901"
    assert records[0].material_id == 9901
    assert records[0].material_code == "SYN-MAT-A"
    assert records[0].rtype == 1
    assert records[0].itgr_status == 2
    assert records[0].reason_code == "ok"


def test_sql_reader_normalizes_reason_codes_and_redacts_raw_text():
    rows = [
        _row(1, reason_code=RAW_SENTINEL),
        _row(2, reason_code="Error de programa o inconsistencia"),
        _row(3, reason_code="Peso 12.5 kg fuera de rango"),
        _row(4, reason_code="unidades no corresponden a caja"),
        _row(5, reason_code=None),
        _row(6, reason_code="OK"),
    ]
    cursor = FakeCursor(rows)

    records, _truncated = read_sap_packing_records(
        cursor,
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 56, tzinfo=TZ),
        500,
    )

    assert [record.reason_code for record in records] == [
        "other_sap_rejection",
        "sap_program_or_inconsistency",
        "weight_out_of_range",
        "units_mismatch",
        "empty",
        "ok",
    ]
    assert RAW_SENTINEL not in repr(records)


def test_sql_reader_detects_truncation_and_bounds_rows():
    cursor = FakeCursor([_row(1), _row(2), _row(3)])

    records, truncated = read_sap_packing_records(
        cursor,
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 56, tzinfo=TZ),
        2,
    )

    assert truncated is True
    assert len(records) == 2
    assert cursor.fetchmany_calls == [3]

    exact_cursor = FakeCursor([_row(1), _row(2)])
    exact_records, exact_truncated = read_sap_packing_records(
        exact_cursor,
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 56, tzinfo=TZ),
        2,
    )
    assert exact_truncated is False
    assert len(exact_records) == 2


def test_sql_reader_falls_back_to_fetchall_when_fetchmany_missing():
    cursor = FakeCursor([_row(1), _row(2), _row(3)], fetchall_only=True)

    records, truncated = read_sap_packing_records(
        cursor,
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 56, tzinfo=TZ),
        2,
    )

    assert cursor.fetchall_calls == 1
    assert truncated is True
    assert len(records) == 2


@pytest.mark.parametrize(
    "start, end, max_rows, code",
    [
        (datetime(2026, 12, 15, 10, 30, tzinfo=TZ), datetime(2026, 12, 15, 10, 56, tzinfo=TZ), True, "invalid_limit"),
        (datetime(2026, 12, 15, 10, 30, tzinfo=TZ), datetime(2026, 12, 15, 10, 56, tzinfo=TZ), 0, "invalid_limit"),
        (datetime(2026, 12, 15, 10, 30, tzinfo=TZ), datetime(2026, 12, 15, 10, 56, tzinfo=TZ), MAX_ROWS_LIMIT + 1, "invalid_limit"),
        (datetime(2026, 12, 15, 10, 30, tzinfo=TZ), datetime(2026, 12, 15, 10, 30, tzinfo=TZ), 10, "invalid_window"),
        (datetime(2026, 12, 15, 10, 30, tzinfo=TZ), datetime(2026, 12, 15, 16, 30, 1, tzinfo=TZ), 10, "invalid_window"),
        ("2026-12-15T10:30:00-03:00", datetime(2026, 12, 15, 10, 56, tzinfo=TZ), 10, "invalid_window"),
    ],
)
def test_sql_reader_validates_before_executing(start, end, max_rows, code):
    cursor = FakeCursor([_row()])
    with pytest.raises(SapPackingError) as caught:
        read_sap_packing_records(cursor, start, end, max_rows)
    assert caught.value.code == code
    assert cursor.executed == []
    assert cursor.fetchmany_calls == []
