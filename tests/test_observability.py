import json
import re
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import adapter, observability
from innova_reader.adapter import CatalogUnavailable
from innova_reader.demo import DemoCatalog
from innova_reader.incidents import SourceUnavailable
from innova_reader.observability import (
    ALARM_LOGS_ENV,
    DEVICE_ALARM_SOURCES,
    INTEGRATION_LOG_WARNING,
    INTEGRATION_LOGS_ENV,
    INTEGRATION_SOURCES,
    AlarmEventRecord,
    DeviceAlarmErrorsRequest,
    DeviceLogRecord,
    ExportLogRecord,
    ImportLogRecord,
    IntegrationErrorsRequest,
    ObservabilityQueryError,
    WsStagingRecord,
    WsStagingSummaryRow,
    alarm_logs_allowed,
    analyze_device_alarm_errors,
    analyze_integration_errors,
    integration_logs_allowed,
    parse_device_alarm_errors_request,
    parse_integration_errors_request,
)

TZ = timezone(timedelta(hours=-3))
START = "2026-12-15T10:30:00-03:00"
END = "2026-12-15T10:50:00-03:00"
START_DT = datetime(2026, 12, 15, 10, 30, tzinfo=TZ)
END_DT = datetime(2026, 12, 15, 10, 50, tzinfo=TZ)
FORBIDDEN_COLUMN = re.compile(
    r"\b(?:data|response|queryparams|rawdata|internaldata|errorinfo|"
    r"sourcename|statedescription|stateparamvalues|usercommentid)\b",
    re.IGNORECASE,
)


def _json_no_sentinels(payload, *sentinels):
    blob = json.dumps(payload)
    for sentinel in sentinels:
        assert sentinel not in blob


# --- environment gates and pure request validation ----------------------


@pytest.mark.parametrize("value", ["1", "true", "YES", " On "])
def test_env_gates_accept_truthy_values(value):
    assert integration_logs_allowed({INTEGRATION_LOGS_ENV: value}) is True
    assert alarm_logs_allowed({ALARM_LOGS_ENV: value}) is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "2"])
def test_env_gates_reject_non_truthy_values(value):
    assert integration_logs_allowed({INTEGRATION_LOGS_ENV: value}) is False
    assert alarm_logs_allowed({ALARM_LOGS_ENV: value}) is False


def test_env_gates_default_false_without_variables(monkeypatch):
    monkeypatch.delenv(INTEGRATION_LOGS_ENV, raising=False)
    monkeypatch.delenv(ALARM_LOGS_ENV, raising=False)
    assert integration_logs_allowed() is False
    assert alarm_logs_allowed() is False


def test_source_allowlists_match_contract():
    assert INTEGRATION_SOURCES == (
        "all",
        "ws_staging",
        "import_logs",
        "export_logs",
    )
    assert DEVICE_ALARM_SOURCES == ("all", "alarms", "device_log")


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"start": "2026-12-15T10:30:00", "end": END}, "invalid_datetime"),
        ({"start": START, "end": "2026-12-15T10:50:00Z"}, "invalid_datetime"),
        (
            {"start": "2026-12-15T10:30:00+00:00", "end": END},
            "invalid_datetime",
        ),
        ({"start": END, "end": START}, "invalid_window"),
        ({"start": START, "end": START}, "invalid_window"),
        (
            {
                "start": "2026-12-15T10:00:00-03:00",
                "end": "2026-12-15T16:00:01-03:00",
            },
            "invalid_window",
        ),
        ({"start": START, "end": END, "max_rows": 0}, "invalid_limit"),
        ({"start": START, "end": END, "max_rows": 101}, "invalid_limit"),
        ({"start": START, "end": END, "max_rows": True}, "invalid_limit"),
        (
            {"start": START, "end": END, "source": "bogus"},
            "invalid_source",
        ),
        (
            {"start": START, "end": END, "only_failures": 1},
            "invalid_only_failures",
        ),
        (
            {"start": START, "end": END, "only_failures": "true"},
            "invalid_only_failures",
        ),
        (
            {"start": START, "end": END, "export_type": True},
            "invalid_export_type",
        ),
        (
            {"start": START, "end": END, "export_type": 0},
            "invalid_export_type",
        ),
        (
            {"start": START, "end": END, "export_type": 2_147_483_648},
            "invalid_export_type",
        ),
        (
            {"start": START, "end": END, "handler_id": False},
            "invalid_handler_id",
        ),
        (
            {"start": START, "end": END, "handler_id": -1},
            "invalid_handler_id",
        ),
    ],
)
def test_parse_integration_errors_rejects_invalid_arguments(kwargs, code):
    with pytest.raises(ObservabilityQueryError) as exc:
        parse_integration_errors_request(**kwargs)
    assert exc.value.code == code


def test_parse_integration_errors_accepts_six_hour_half_open_window():
    request = parse_integration_errors_request(
        START,
        "2026-12-15T16:30:00-03:00",
        source="ws_staging",
        only_failures=False,
        export_type=2,
        handler_id=21,
        max_rows=100,
    )
    assert isinstance(request, IntegrationErrorsRequest)
    assert request.start == START_DT
    assert request.end == datetime(2026, 12, 15, 16, 30, tzinfo=TZ)
    assert request.source == "ws_staging"
    assert request.only_failures is False
    assert request.export_type == 2
    assert request.handler_id == 21
    assert request.max_rows == 100


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"start": "2026-12-15T10:30:00", "end": END}, "invalid_datetime"),
        ({"start": END, "end": START}, "invalid_window"),
        (
            {
                "start": "2026-12-15T10:00:00-03:00",
                "end": "2026-12-15T16:00:01-03:00",
            },
            "invalid_window",
        ),
        ({"start": START, "end": END, "max_rows": 0}, "invalid_limit"),
        ({"start": START, "end": END, "max_rows": 101}, "invalid_limit"),
        ({"start": START, "end": END, "max_rows": False}, "invalid_limit"),
        ({"start": START, "end": END, "source": "bogus"}, "invalid_source"),
        (
            {"start": START, "end": END, "only_active_alarms": 1},
            "invalid_only_active_alarms",
        ),
        (
            {"start": START, "end": END, "device_id": True},
            "invalid_device_id",
        ),
        ({"start": START, "end": END, "device_id": 0}, "invalid_device_id"),
        ({"start": START, "end": END, "alarm_id": False}, "invalid_alarm_id"),
        ({"start": START, "end": END, "alarm_id": -5}, "invalid_alarm_id"),
    ],
)
def test_parse_device_alarm_errors_rejects_invalid_arguments(kwargs, code):
    with pytest.raises(ObservabilityQueryError) as exc:
        parse_device_alarm_errors_request(**kwargs)
    assert exc.value.code == code


def test_parse_device_alarm_errors_accepts_valid_request():
    request = parse_device_alarm_errors_request(
        START,
        END,
        source="alarms",
        only_active_alarms=True,
        device_id=101,
        alarm_id=301,
        max_rows=10,
    )
    assert isinstance(request, DeviceAlarmErrorsRequest)
    assert request.start == START_DT
    assert request.only_active_alarms is True
    assert request.device_id == 101
    assert request.alarm_id == 301
    assert request.max_rows == 10


def test_frozen_dataclasses_match_contract_fields():
    summary = WsStagingSummaryRow(
        exporttype=1,
        status=3,
        responsestatus="OK",
        count=2,
        retried_count=0,
        max_retry=0,
        with_error_count=0,
        avg_transfer_ms=120,
        max_transfer_ms=240,
    )
    ws = WsStagingRecord(
        record_id=1,
        exporttype=1,
        time=START_DT,
        status=3,
        retrycount=0,
    )
    imp = ImportLogRecord(
        log_id=2,
        time=START_DT,
        logtype=3,
        importtype=1,
        importhandler=21,
    )
    exp = ExportLogRecord(
        log_id=3,
        time=START_DT,
        logtype=3,
        exporthandler=7,
    )
    alarm = AlarmEventRecord(
        event_id=4,
        time=START_DT,
        alarm_id=301,
        alarm_code="CODE",
        alarm_name="Name",
        alarm_level=2,
        alarm_on=True,
        state=1,
    )
    device = DeviceLogRecord(
        log_id=5,
        time=START_DT,
        device_id=101,
        device_name="Printer",
        device_type=2,
        status=0,
    )
    assert summary.count == 2
    assert ws.lastretry is None
    assert imp.importprocess is None
    assert exp.destname is None
    assert alarm.state_short_description is None
    assert device.status == 0
    with pytest.raises(Exception):
        summary.count = 9


# --- integration analysis ------------------------------------------------


def _ws_record(
    record_id,
    *,
    minute=35,
    exporttype=1,
    status=1,
    retrycount=0,
    lastretry=None,
    transfertime_ms=None,
    responsestatus=None,
    lasterror=None,
):
    return WsStagingRecord(
        record_id=record_id,
        exporttype=exporttype,
        time=datetime(2026, 12, 15, 10, minute, tzinfo=TZ),
        status=status,
        retrycount=retrycount,
        lastretry=lastretry,
        transfertime_ms=transfertime_ms,
        responsestatus=responsestatus,
        lasterror=lasterror,
    )


def _ws_summary(
    exporttype=1,
    status=3,
    responsestatus="OK",
    count=1,
    retried_count=0,
    max_retry=0,
    with_error_count=0,
    avg_transfer_ms=100,
    max_transfer_ms=200,
):
    return WsStagingSummaryRow(
        exporttype=exporttype,
        status=status,
        responsestatus=responsestatus,
        count=count,
        retried_count=retried_count,
        max_retry=max_retry,
        with_error_count=with_error_count,
        avg_transfer_ms=avg_transfer_ms,
        max_transfer_ms=max_transfer_ms,
    )


def _import_record(
    log_id,
    *,
    minute=40,
    logtype=3,
    importtype=1,
    importhandler=21,
    importprocess=5,
    importprocessdetail=7,
    destname="Operation",
    fieldname=None,
    errortext="",
):
    return ImportLogRecord(
        log_id=log_id,
        time=datetime(2026, 12, 15, 10, minute, tzinfo=TZ),
        logtype=logtype,
        importtype=importtype,
        importhandler=importhandler,
        importprocess=importprocess,
        importprocessdetail=importprocessdetail,
        destname=destname,
        fieldname=fieldname,
        errortext=errortext,
    )


def _export_record(
    log_id,
    *,
    minute=41,
    logtype=3,
    exporthandler=7,
    destname="Operation",
    errortext="",
):
    return ExportLogRecord(
        log_id=log_id,
        time=datetime(2026, 12, 15, 10, minute, tzinfo=TZ),
        logtype=logtype,
        exporthandler=exporthandler,
        destname=destname,
        errortext=errortext,
    )


def test_analyze_ws_records_classifies_all_families_and_redacts():
    request = parse_integration_errors_request(
        START, END, source="ws_staging", only_failures=True
    )
    raw_500 = (
        "System.Net.WebException: The remote server returned an error: (500)"
        " RAW_WS_SENTINEL http://secret.example/path 10.0.0.9 HOST-SENTINEL"
    )
    raw_404 = "The remote server returned an error: (404) RAW_WS_SENTINEL"
    raw_timeout = "Operation timed out RAW_WS_SENTINEL http://secret.example"
    raw_connection = (
        "Unable to connect to the remote server: name resolution failed"
        " RAW_WS_SENTINEL"
    )
    raw_web = "System.Net.WebException: RAW_WS_SENTINEL remote server returned"
    records = [
        _ws_record(1, minute=31, responsestatus="500", lasterror=raw_500),
        _ws_record(2, minute=32, responsestatus="404", lasterror=raw_404),
        _ws_record(3, minute=33, lasterror=raw_timeout),
        _ws_record(4, minute=34, lasterror=raw_connection),
        _ws_record(5, minute=35, lasterror=raw_web),
        _ws_record(6, minute=36, status=1, retrycount=0),
        _ws_record(7, minute=37, status=3, retrycount=0, responsestatus="OK"),
        _ws_record(
            8,
            minute=38,
            lasterror="Unexpected staging failure RAW_WS_SENTINEL",
        ),
    ]
    result = analyze_integration_errors(
        ws_summary=[],
        ws_records=records,
        import_records=[],
        export_records=[],
        request=request,
    )
    by_id = {event["staging_record_id"]: event for event in result["ws_events"]}
    assert by_id[1]["error_code"] == "ws_http_server_error"
    assert by_id[1]["http_status_code"] == 500
    assert by_id[2]["error_code"] == "ws_http_client_error"
    assert by_id[2]["http_status_code"] == 404
    assert by_id[3]["error_code"] == "ws_timeout"
    assert by_id[4]["error_code"] == "ws_connection_error"
    assert by_id[5]["error_code"] == "ws_web_exception"
    assert by_id[6]["error_code"] == "ws_retry_pending"
    assert 7 not in by_id
    assert by_id[8]["error_code"] == "ws_unknown_error"
    assert [event["staging_record_id"] for event in result["ws_events"]] == [
        8,
        6,
        5,
        4,
        3,
        2,
        1,
    ]
    assert set(by_id[1]) == {
        "staging_record_id",
        "export_type",
        "time",
        "status",
        "retry_count",
        "last_retry",
        "transfer_time_ms",
        "http_status_code",
        "error_code",
        "remediation_hint",
    }
    assert result["status"] == "ok"
    assert result["warning"] == INTEGRATION_LOG_WARNING
    _json_no_sentinels(
        result,
        "RAW_WS_SENTINEL",
        "http://secret.example",
        "10.0.0.9",
        "HOST-SENTINEL",
        "remote server returned an error",
    )


def test_analyze_ws_includes_ok_only_when_only_failures_false():
    records = [
        _ws_record(
            7,
            minute=37,
            status=3,
            retrycount=0,
            responsestatus="OK",
        )
    ]
    failures_request = parse_integration_errors_request(
        START, END, source="ws_staging", only_failures=True
    )
    all_request = parse_integration_errors_request(
        START, END, source="ws_staging", only_failures=False
    )
    failures = analyze_integration_errors(
        ws_summary=[],
        ws_records=records,
        import_records=[],
        export_records=[],
        request=failures_request,
    )
    everything = analyze_integration_errors(
        ws_summary=[],
        ws_records=records,
        import_records=[],
        export_records=[],
        request=all_request,
    )
    assert failures["ws_events"] == []
    assert failures["status"] == "no_matching_evidence"
    assert everything["ws_events"][0]["error_code"] == "ws_ok"
    assert everything["ws_events"][0]["http_status_code"] is None


def test_analyze_ws_summary_filters_export_type_and_extracts_http_code():
    request = parse_integration_errors_request(
        START,
        END,
        source="ws_staging",
        export_type=2,
    )
    rows = [
        _ws_summary(exporttype=1, status=3, responsestatus="OK"),
        _ws_summary(
            exporttype=2,
            status=1,
            responsestatus="503 Service Unavailable SENTINEL",
            count=3,
            retried_count=2,
            max_retry=4,
            with_error_count=3,
            avg_transfer_ms=150,
            max_transfer_ms=900,
        ),
    ]
    result = analyze_integration_errors(
        ws_summary=rows,
        ws_records=[],
        import_records=[],
        export_records=[],
        request=request,
    )
    assert result["status"] == "ok"
    assert result["ws_staging_summary"] == [
        {
            "export_type": 2,
            "status": 1,
            "count": 3,
            "retried_count": 2,
            "max_retry": 4,
            "with_error_count": 3,
            "avg_transfer_ms": 150,
            "max_transfer_ms": 900,
            "http_status_code": 503,
        }
    ]
    _json_no_sentinels(result, "SENTINEL", "Unavailable")


def test_analyze_import_records_classifies_and_redacts():
    request = parse_integration_errors_request(
        START, END, source="import_logs"
    )
    records = [
        _import_record(
            1,
            minute=41,
            importhandler=21,
            errortext=(
                "Error de programa o inconsistencia RAW_IMPORT_SENTINEL"
                " http://secret.example 10.0.0.9 HOST-SENTINEL"
            ),
        ),
        _import_record(
            2,
            minute=42,
            importhandler=18,
            fieldname="pkweight",
            errortext="No value for element pkweight RAW_IMPORT_SENTINEL",
        ),
        _import_record(
            3,
            minute=43,
            importhandler=18,
            errortext="Error in data but not halted RAW_IMPORT_SENTINEL",
        ),
        _import_record(
            4,
            minute=44,
            importhandler=18,
            errortext="Invalid required value not found RAW_IMPORT_SENTINEL",
        ),
        _import_record(
            5,
            minute=45,
            importhandler=22,
            errortext="Unexpected import failure RAW_IMPORT_SENTINEL",
        ),
    ]
    result = analyze_integration_errors(
        ws_summary=[],
        ws_records=[],
        import_records=records,
        export_records=[],
        request=request,
    )
    events = result["import_events"]
    assert [event["log_id"] for event in events] == [5, 4, 3, 2, 1]
    by_id = {event["log_id"]: event for event in events}
    assert by_id[1]["error_code"] == "sap_program_or_inconsistency"
    assert by_id[2]["error_code"] == "missing_required_element"
    assert by_id[2]["missing_element"] == "pkweight"
    assert by_id[3]["error_code"] == "data_error_not_halted"
    assert by_id[4]["error_code"] == "import_validation_error"
    assert by_id[5]["error_code"] == "import_generic_error"
    assert set(by_id[1]) == {
        "log_id",
        "time",
        "logtype",
        "import_type",
        "handler_id",
        "import_process",
        "import_process_detail",
        "dest_kind",
        "field_name",
        "missing_element",
        "error_code",
        "remediation_hint",
    }
    assert by_id[1]["dest_kind"] == "Operation"
    assert by_id[2]["field_name"] == "pkweight"
    assert result["import_summary_by_error_code"] == {
        "data_error_not_halted": 1,
        "import_generic_error": 1,
        "import_validation_error": 1,
        "missing_required_element": 1,
        "sap_program_or_inconsistency": 1,
    }
    assert result["import_summary_by_handler"] == {"18": 3, "21": 1, "22": 1}
    _json_no_sentinels(
        result,
        "RAW_IMPORT_SENTINEL",
        "http://secret.example",
        "10.0.0.9",
        "HOST-SENTINEL",
        "Error de programa",
    )


def test_analyze_import_dest_kind_and_field_name_sanitization():
    request = parse_integration_errors_request(
        START, END, source="import_logs"
    )
    records = [
        _import_record(
            1,
            minute=41,
            destname="C:\\private\\server\\Operation",
            fieldname="bad field!",
            errortext="import failed",
        ),
        _import_record(
            2,
            minute=42,
            destname="\\\\HOST-SENTINEL-01\\share",
            fieldname="safe_field",
            errortext="import failed",
        ),
        _import_record(
            3,
            minute=43,
            destname="No record available",
            fieldname=None,
            errortext="import failed",
        ),
    ]
    result = analyze_integration_errors(
        ws_summary=[],
        ws_records=[],
        import_records=records,
        export_records=[],
        request=request,
    )
    by_id = {event["log_id"]: event for event in result["import_events"]}
    assert by_id[1]["dest_kind"] == "Operation"
    assert by_id[1]["field_name"] is None
    assert by_id[2]["dest_kind"] == "share"
    assert by_id[2]["field_name"] == "safe_field"
    assert by_id[3]["dest_kind"] == "No record available"
    _json_no_sentinels(result, "HOST-SENTINEL", "C:\\private", "server")


def test_analyze_export_records_classifies_and_redacts():
    request = parse_integration_errors_request(
        START, END, source="export_logs"
    )
    records = [
        _export_record(
            1,
            minute=41,
            exporthandler=7,
            errortext=(
                "Export to web service failed RAW_EXPORT_SENTINEL"
                " http://secret.example 10.0.0.9"
            ),
        ),
        _export_record(
            2,
            minute=42,
            exporthandler=8,
            errortext="WsExportHandler failure RAW_EXPORT_SENTINEL",
        ),
        _export_record(
            3,
            minute=43,
            exporthandler=9,
            errortext="Unexpected export error RAW_EXPORT_SENTINEL",
        ),
    ]
    result = analyze_integration_errors(
        ws_summary=[],
        ws_records=[],
        import_records=[],
        export_records=records,
        request=request,
    )
    events = result["export_events"]
    assert [event["log_id"] for event in events] == [3, 2, 1]
    by_id = {event["log_id"]: event for event in events}
    assert by_id[1]["error_code"] == "ws_export_handler_failed"
    assert by_id[2]["error_code"] == "ws_export_handler_failed"
    assert by_id[3]["error_code"] == "export_generic_error"
    assert set(by_id[1]) == {
        "log_id",
        "time",
        "logtype",
        "handler_id",
        "dest_kind",
        "error_code",
        "remediation_hint",
    }
    assert result["export_summary_by_error_code"] == {
        "export_generic_error": 1,
        "ws_export_handler_failed": 2,
    }
    _json_no_sentinels(
        result,
        "RAW_EXPORT_SENTINEL",
        "http://secret.example",
        "10.0.0.9",
        "Export to web service failed",
    )


def test_analyze_integration_filters_sources_handlers_window_and_truncation():
    request = parse_integration_errors_request(
        START,
        END,
        source="all",
        export_type=2,
        handler_id=21,
        max_rows=1,
    )
    ws_records = [
        _ws_record(
            1,
            minute=31,
            exporttype=1,
            responsestatus="500",
            lasterror="(500)",
        ),
        _ws_record(
            2,
            minute=32,
            exporttype=2,
            responsestatus="500",
            lasterror="(500)",
        ),
        _ws_record(
            3,
            minute=33,
            exporttype=2,
            responsestatus="500",
            lasterror="(500)",
        ),
        _ws_record(
            4,
            minute=55,
            exporttype=2,
            responsestatus="500",
            lasterror="(500)",
        ),
    ]
    import_records = [
        _import_record(10, minute=34, importhandler=21, errortext="failed"),
        _import_record(11, minute=35, importhandler=18, errortext="failed"),
    ]
    export_records = [
        _export_record(20, minute=36, exporthandler=21, errortext="failed"),
    ]
    result = analyze_integration_errors(
        ws_summary=[_ws_summary(exporttype=1), _ws_summary(exporttype=2)],
        ws_records=ws_records,
        import_records=import_records,
        export_records=export_records,
        request=request,
        truncated=False,
    )
    assert [event["staging_record_id"] for event in result["ws_events"]] == [3]
    assert [event["log_id"] for event in result["import_events"]] == [10]
    assert [event["log_id"] for event in result["export_events"]] == [20]
    assert len(result["ws_staging_summary"]) == 1
    assert result["truncated"] is True
    assert result["totals"]["ws_events"] == 1
    assert result["totals"]["import_events"] == 1
    assert result["totals"]["export_events"] == 1

    import_only = parse_integration_errors_request(
        START, END, source="import_logs", max_rows=100
    )
    filtered = analyze_integration_errors(
        ws_summary=[_ws_summary()],
        ws_records=ws_records,
        import_records=import_records,
        export_records=export_records,
        request=import_only,
        truncated=True,
    )
    assert filtered["ws_staging_summary"] == []
    assert filtered["ws_events"] == []
    assert filtered["export_events"] == []
    assert filtered["truncated"] is True
    assert filtered["status"] == "ok"


def test_analyze_integration_no_matching_evidence():
    request = parse_integration_errors_request(START, END)
    result = analyze_integration_errors(
        ws_summary=[],
        ws_records=[],
        import_records=[],
        export_records=[],
        request=request,
    )
    assert result["status"] == "no_matching_evidence"
    assert result["truncated"] is False
    assert result["ws_staging_summary"] == []
    assert result["ws_events"] == []
    assert result["import_events"] == []
    assert result["export_events"] == []
    assert result["totals"] == {
        "ws_summary_rows": 0,
        "ws_events": 0,
        "import_events": 0,
        "export_events": 0,
        "events": 0,
    }


# --- device and alarm analysis ------------------------------------------


def _alarm_event(
    event_id,
    *,
    minute=40,
    alarm_id=301,
    alarm_code="PRINTER_OFFLINE",
    alarm_name="Printer offline",
    alarm_level=2,
    alarm_on=True,
    state=1,
    description="Offline",
):
    return AlarmEventRecord(
        event_id=event_id,
        time=datetime(2026, 12, 15, 10, minute, tzinfo=TZ),
        alarm_id=alarm_id,
        alarm_code=alarm_code,
        alarm_name=alarm_name,
        alarm_level=alarm_level,
        alarm_on=alarm_on,
        state=state,
        state_short_description=description,
    )


def _device_log(
    log_id,
    *,
    minute=40,
    device_id=101,
    device_name="Synthetic Printer 101",
    device_type=2,
    status=0,
):
    return DeviceLogRecord(
        log_id=log_id,
        time=datetime(2026, 12, 15, 10, minute, tzinfo=TZ),
        device_id=device_id,
        device_name=device_name,
        device_type=device_type,
        status=status,
    )


@pytest.mark.parametrize(
    "description, category",
    [
        ("Offline", "offline"),
        ("Disconnected", "offline"),
        ("Online, printer not responding.", "not_responding"),
        ("Timeout waiting for response", "not_responding"),
        ("OK", "ok_recovered"),
        ("Online", "ok_recovered"),
        ("Error: paper jam", "error_fault"),
        ("Printer fault detected", "error_fault"),
        ("Warning: paper low", "warning_state"),
        ("Ribbon low", "warning_state"),
        ("Head open", "warning_state"),
        ("Unknown state", "other_state"),
    ],
)
def test_analyze_alarm_state_categories(description, category):
    request = parse_device_alarm_errors_request(START, END, source="alarms")
    result = analyze_device_alarm_errors(
        alarm_records=[_alarm_event(1, description=description)],
        device_records=[],
        request=request,
    )
    assert result["alarm_events"][0]["state_category"] == category


def test_analyze_alarm_rollups_detect_flapping_and_redact_description():
    request = parse_device_alarm_errors_request(START, END, source="alarms")
    sentinel_description = (
        "Offline RAW_STATE_SENTINEL http://secret.example 10.0.0.9 HOST-SENTINEL"
    )
    records = [
        _alarm_event(1, minute=40, alarm_on=True, description=sentinel_description),
        _alarm_event(2, minute=41, alarm_on=False, description="OK"),
        _alarm_event(3, minute=42, alarm_on=True, description="Offline"),
        _alarm_event(4, minute=43, alarm_on=False, description="OK"),
        _alarm_event(5, minute=44, alarm_on=True, description="Warning: paper low"),
        _alarm_event(6, minute=45, alarm_on=False, description="OK"),
        _alarm_event(
            7,
            minute=46,
            alarm_on=True,
            description="Online, printer not responding.",
        ),
        _alarm_event(8, minute=47, alarm_on=False, description="OK"),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=records,
        device_records=[],
        request=request,
    )
    assert result["status"] == "ok"
    assert result["alarm_rollups"] == [
        {
            "alarm_id": 301,
            "alarm_code": "PRINTER_OFFLINE",
            "alarm_name": "Printer offline",
            "alarm_level": 2,
            "alarm_on_count": 4,
            "alarm_clear_count": 4,
            "total_events": 8,
            "flapping_detected": True,
            "state_categories": {
                "not_responding": 1,
                "offline": 2,
                "ok_recovered": 4,
                "warning_state": 1,
            },
            "latest_state_category": "ok_recovered",
            "latest_alarm_on": False,
            "latest_time": "2026-12-15T10:47:00-03:00",
        }
    ]
    assert [event["event_id"] for event in result["alarm_events"]] == [
        8,
        7,
        6,
        5,
        4,
        3,
        2,
        1,
    ]
    assert set(result["alarm_events"][0]) == {
        "event_id",
        "time",
        "alarm_id",
        "alarm_code",
        "alarm_name",
        "alarm_level",
        "alarm_on",
        "state",
        "state_category",
    }
    assert result["warning"] == observability.ALARM_LOG_WARNING
    _json_no_sentinels(
        result,
        "RAW_STATE_SENTINEL",
        "http://secret.example",
        "10.0.0.9",
        "HOST-SENTINEL",
        "not responding.",
    )


def test_analyze_alarm_rollups_sort_and_rollup_counts():
    request = parse_device_alarm_errors_request(
        START, END, source="alarms", only_active_alarms=False
    )
    records = [
        _alarm_event(1, minute=40, alarm_id=302, alarm_on=False, description="OK"),
        _alarm_event(2, minute=41, alarm_id=301, alarm_on=True, description="Offline"),
        _alarm_event(3, minute=42, alarm_id=301, alarm_on=False, description="OK"),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=records,
        device_records=[],
        request=request,
    )
    assert [item["alarm_id"] for item in result["alarm_rollups"]] == [301, 302]
    assert result["alarm_rollups"][0]["flapping_detected"] is False
    assert result["alarm_rollups"][1]["alarm_on_count"] == 0
    assert result["alarm_rollups"][1]["alarm_clear_count"] == 1


def test_analyze_alarm_filters_active_alarm_and_device_filters():
    active_request = parse_device_alarm_errors_request(
        START,
        END,
        source="alarms",
        only_active_alarms=True,
        alarm_id=301,
        max_rows=1,
    )
    alarm_records = [
        _alarm_event(1, minute=41, alarm_id=301, alarm_on=True),
        _alarm_event(2, minute=42, alarm_id=301, alarm_on=False),
        _alarm_event(3, minute=43, alarm_id=302, alarm_on=True),
        _alarm_event(4, minute=55, alarm_id=301, alarm_on=True),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=alarm_records,
        device_records=[],
        request=active_request,
    )
    assert [event["event_id"] for event in result["alarm_events"]] == [1]
    assert result["alarm_rollups"][0]["alarm_on_count"] == 1
    assert result["truncated"] is False

    device_request = parse_device_alarm_errors_request(
        START, END, source="device_log", device_id=101, max_rows=2
    )
    device_records = [
        _device_log(1, minute=41, device_id=101, status=0),
        _device_log(2, minute=42, device_id=101, status=1),
        _device_log(3, minute=43, device_id=101, status=0),
        _device_log(4, minute=44, device_id=102, status=2),
        _device_log(5, minute=55, device_id=101, status=1),
    ]
    device_result = analyze_device_alarm_errors(
        alarm_records=alarm_records,
        device_records=device_records,
        request=device_request,
    )
    assert device_result["alarm_rollups"] == []
    assert device_result["alarm_events"] == []
    assert [event["log_id"] for event in device_result["device_events"]] == [3, 2]
    assert device_result["truncated"] is True
    assert device_result["device_rollups"] == [
        {
            "device_id": 101,
            "device_name": "Synthetic Printer 101",
            "device_type": 2,
            "status_counts": {"0": 2, "1": 1},
            "total_events": 3,
            "latest_status": 0,
            "latest_time": "2026-12-15T10:43:00-03:00",
        }
    ]
    assert set(device_result["device_events"][0]) == {
        "log_id",
        "time",
        "device_id",
        "device_name",
        "device_type",
        "status",
    }
    assert device_result["totals"] == {
        "alarms": 0,
        "alarm_events": 0,
        "devices": 1,
        "device_events": 2,
    }


def test_analyze_device_rollups_sort_and_no_matching_evidence():
    request = parse_device_alarm_errors_request(
        START, END, source="device_log"
    )
    records = [
        _device_log(1, minute=41, device_id=102, status=1),
        _device_log(2, minute=42, device_id=101, status=0),
        _device_log(3, minute=43, device_id=101, status=1),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=[],
        device_records=records,
        request=request,
    )
    assert [item["device_id"] for item in result["device_rollups"]] == [101, 102]
    assert result["device_rollups"][0]["total_events"] == 2
    empty = analyze_device_alarm_errors(
        alarm_records=[],
        device_records=[],
        request=request,
    )
    assert empty["status"] == "no_matching_evidence"
    assert empty["truncated"] is False


# --- adapter integration reads ------------------------------------------


class FakeObservabilityCursor:
    """In-memory cursor for the allowlisted observability statements."""

    def __init__(self, tables=None, results=None):
        self.tables = tables or {}
        self.results = results or {}
        self.executed = []
        self.fetchmany_limits = []
        self._last = []

    def _table_rows(self, statement):
        match = re.search(r"FROM (?P<table>dbo\.[a-z_]+)", statement)
        return self.tables.get(match.group("table"), []) if match else []

    def execute(self, statement, params=None):
        params = list(params or [])
        self.executed.append((statement, params))
        if statement.startswith("SELECT MIN(id), MAX(id) FROM "):
            rows = self._table_rows(statement)
            self._last = [(rows[0][0], rows[-1][0])] if rows else [(None, None)]
            return
        if "WHERE id >= ? ORDER BY id ASC" in statement:
            rows = self._table_rows(statement)
            mid = params[0]
            match = next((row for row in rows if row[0] >= mid), None)
            self._last = [match] if match is not None else []
            return
        if "WHERE id <= ? ORDER BY id DESC" in statement:
            rows = self._table_rows(statement)
            mid = params[0]
            match = next(
                (row for row in reversed(rows) if row[0] <= mid), None
            )
            self._last = [match] if match is not None else []
            return
        for marker, rows in self.results.items():
            if marker in statement:
                self._last = list(rows)
                return
        self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._last[:size]

    def fetchall(self):
        return list(self._last)


def _install_fake_observability_pyodbc(
    monkeypatch, cursor, *, connect_error=None
):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    calls = []

    class Connection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            return cursor

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if connect_error is not None:
            raise connect_error
        return Connection()

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return calls


def _bounds_table(minutes=()):
    base = datetime(2026, 12, 15, 10, 30)
    return [(10 + index, base + timedelta(minutes=minute)) for index, minute in enumerate(minutes)]


def test_adapter_integration_errors_requires_opt_in(monkeypatch):
    monkeypatch.delenv(INTEGRATION_LOGS_ENV, raising=False)
    cursor = FakeObservabilityCursor()
    calls = _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    assert source.integration_logs_available() is False
    with pytest.raises(SourceUnavailable):
        source.integration_errors(
            parse_integration_errors_request(START, END)
        )
    assert calls == []
    assert cursor.executed == []


def test_adapter_integration_errors_uses_bounds_and_excludes_sensitive_columns(
    monkeypatch,
):
    monkeypatch.setenv(INTEGRATION_LOGS_ENV, "1")
    tables = {
        "dbo.itgr_wsstaging": _bounds_table((0, 10)),
        "dbo.itgr_importlogs": _bounds_table((0, 10)),
        "dbo.itgr_exportlogs": _bounds_table((0, 10)),
    }
    results = {
        "GROUP BY exporttype": [
            (2, 1, "500", 1, 2, 2, 1, None, None),
        ],
        "SELECT TOP (?) id, exporttype, regtime": [
            (
                20,
                2,
                datetime(2026, 12, 15, 10, 34),
                1,
                2,
                datetime(2026, 12, 15, 10, 35),
                250,
                "500",
                "RAW_WS_SENTINEL http://secret.example 10.0.0.9 HOST-SENTINEL",
            ),
        ],
        "SELECT TOP (?) id, regtime, logtype, importtype": [
            (
                30,
                datetime(2026, 12, 15, 10, 35),
                3,
                1,
                21,
                5,
                7,
                "Operation",
                "pkweight",
                "No value for element pkweight RAW_IMPORT_SENTINEL",
            ),
        ],
        "SELECT TOP (?) id, regtime, logtype, exporthandler": [
            (
                40,
                datetime(2026, 12, 15, 10, 36),
                3,
                7,
                "Operation",
                "Export to web service failed RAW_EXPORT_SENTINEL",
            ),
        ],
    }
    cursor = FakeObservabilityCursor(tables=tables, results=results)
    calls = _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = parse_integration_errors_request(
        START,
        END,
        source="all",
        only_failures=True,
        export_type=2,
        handler_id=21,
        max_rows=5,
    )
    payload = source.integration_errors(request)

    assert calls and calls[0][1].get("readonly") is True
    assert payload["truncated"] is False
    assert len(payload["ws_summary"]) == 1
    assert payload["ws_summary"][0].avg_transfer_ms is None
    assert payload["ws_records"][0].record_id == 20
    assert payload["import_records"][0].log_id == 30
    assert payload["export_records"][0].log_id == 40
    statements = [statement for statement, _ in cursor.executed]
    assert all("WITH (NOLOCK)" in statement for statement in statements)
    for table in tables:
        assert any(
            statement
            == f"SELECT MIN(id), MAX(id) FROM {table} WITH (NOLOCK)"
            for statement in statements
        )
        first = next(statement for statement in statements if table in statement)
        assert first == f"SELECT MIN(id), MAX(id) FROM {table} WITH (NOLOCK)"
    for statement in statements:
        assert FORBIDDEN_COLUMN.search(statement) is None

    summary_statement, summary_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "GROUP BY exporttype" in statement
    )
    assert "FROM dbo.itgr_wsstaging WITH (NOLOCK)" in summary_statement
    assert "LEFT(responsestatus, 64)" in summary_statement
    assert "exporttype = ?" in summary_statement
    assert summary_params[-1] == 2
    assert all(
        isinstance(value, datetime) and value.tzinfo is None
        for value in summary_params[2:4]
    )

    event_statement, event_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "SELECT TOP (?) id, exporttype, regtime" in statement
    )
    assert "status <> 3 OR retrycount > 0" in event_statement
    assert "LEFT(lasterror, 512)" in event_statement
    assert "ORDER BY id DESC" in event_statement
    assert event_params[0] == 6
    assert event_params[-1] == 2
    assert cursor.fetchmany_limits[-1] == 6

    import_statement, import_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "SELECT TOP (?) id, regtime, logtype, importtype" in statement
    )
    assert "FROM dbo.itgr_importlogs WITH (NOLOCK)" in import_statement
    assert "importhandler = ?" in import_statement
    assert import_params[0] == 6
    assert import_params[-1] == 21

    export_statement, export_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "SELECT TOP (?) id, regtime, logtype, exporthandler" in statement
    )
    assert "FROM dbo.itgr_exportlogs WITH (NOLOCK)" in export_statement
    assert "exporthandler = ?" in export_statement
    assert export_params[0] == 6
    assert export_params[-1] == 21

    analysis = analyze_integration_errors(
        ws_summary=payload["ws_summary"],
        ws_records=payload["ws_records"],
        import_records=payload["import_records"],
        export_records=payload["export_records"],
        request=request,
        truncated=payload["truncated"],
    )
    assert analysis["status"] == "ok"
    _json_no_sentinels(
        analysis,
        "RAW_WS_SENTINEL",
        "RAW_IMPORT_SENTINEL",
        "RAW_EXPORT_SENTINEL",
        "http://secret.example",
        "10.0.0.9",
        "HOST-SENTINEL",
    )


def test_adapter_integration_errors_skips_queries_without_bounds_and_truncates(
    monkeypatch,
):
    monkeypatch.setenv(INTEGRATION_LOGS_ENV, "1")
    cursor = FakeObservabilityCursor(tables={}, results={})
    _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = parse_integration_errors_request(START, END)
    payload = source.integration_errors(request)
    assert payload == {
        "ws_summary": [],
        "ws_records": [],
        "import_records": [],
        "export_records": [],
        "truncated": False,
    }
    assert all("SELECT TOP (?)" not in statement for statement, _ in cursor.executed)

    tables = {
        "dbo.itgr_wsstaging": _bounds_table((0, 10)),
        "dbo.itgr_importlogs": _bounds_table((0, 10)),
        "dbo.itgr_exportlogs": _bounds_table((0, 10)),
    }
    rows = [
        (1, 1, datetime(2026, 12, 15, 10, 34), 1, 1, None, None, "500", "(500)"),
        (2, 1, datetime(2026, 12, 15, 10, 35), 1, 1, None, None, "500", "(500)"),
    ]
    results = {
        "GROUP BY exporttype": [],
        "SELECT TOP (?) id, exporttype, regtime": rows,
        "SELECT TOP (?) id, regtime, logtype, importtype": [],
        "SELECT TOP (?) id, regtime, logtype, exporthandler": [],
    }
    cursor = FakeObservabilityCursor(tables=tables, results=results)
    _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = parse_integration_errors_request(START, END, max_rows=1)
    payload = source.integration_errors(request)
    assert payload["truncated"] is True
    assert len(payload["ws_records"]) == 1


def test_adapter_observability_maps_timeout_and_errors_without_leaking(
    monkeypatch,
):
    monkeypatch.setenv(INTEGRATION_LOGS_ENV, "1")
    monkeypatch.setenv(ALARM_LOGS_ENV, "1")
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})

    class TimeoutConnection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            raise module.OperationalError("HYT00 timeout secret host")

    module.connect = lambda connection_string, **kwargs: TimeoutConnection()
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=secret host")
    with pytest.raises(TimeoutError) as exc:
        source.integration_errors(
            parse_integration_errors_request(START, END)
        )
    assert "secret host" not in str(exc.value)
    with pytest.raises(TimeoutError) as exc:
        source.device_alarm_errors(
            parse_device_alarm_errors_request(START, END)
        )
    assert "secret host" not in str(exc.value)

    class BrokenConnection(TimeoutConnection):
        def cursor(self):
            raise module.Error("raw server detail secret host")

    module.connect = lambda connection_string, **kwargs: BrokenConnection()
    with pytest.raises(CatalogUnavailable) as exc:
        source.integration_errors(
            parse_integration_errors_request(START, END)
        )
    assert "secret host" not in str(exc.value)
    assert "raw server" not in str(exc.value)
    with pytest.raises(CatalogUnavailable) as exc:
        source.device_alarm_errors(
            parse_device_alarm_errors_request(START, END)
        )
    assert "secret host" not in str(exc.value)
    assert "raw server" not in str(exc.value)


# --- adapter alarm and device reads -------------------------------------


def test_adapter_device_alarm_errors_requires_opt_in(monkeypatch):
    monkeypatch.delenv(ALARM_LOGS_ENV, raising=False)
    cursor = FakeObservabilityCursor()
    calls = _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    assert source.alarm_logs_available() is False
    with pytest.raises(SourceUnavailable):
        source.device_alarm_errors(
            parse_device_alarm_errors_request(START, END)
        )
    assert calls == []
    assert cursor.executed == []


def test_adapter_device_alarm_errors_uses_bounds_joins_and_excludes_sensitive_columns(
    monkeypatch,
):
    monkeypatch.setenv(ALARM_LOGS_ENV, "1")
    tables = {
        "dbo.base_alarmevents": _bounds_table((0, 10)),
        "dbo.base_devicelog": _bounds_table((0, 10)),
    }
    results = {
        "FROM dbo.base_alarmevents e WITH (NOLOCK)": [
            (
                150,
                datetime(2026, 12, 15, 10, 40),
                301,
                "PRINTER_OFFLINE",
                "Printer offline",
                2,
                True,
                1,
                "Online, printer not responding. RAW_STATE_SENTINEL",
            ),
        ],
        "FROM dbo.base_devicelog l WITH (NOLOCK)": [
            (
                250,
                datetime(2026, 12, 15, 10, 41),
                101,
                "Synthetic Printer 101",
                2,
                0,
            ),
        ],
    }
    cursor = FakeObservabilityCursor(tables=tables, results=results)
    calls = _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = parse_device_alarm_errors_request(
        START,
        END,
        source="all",
        only_active_alarms=True,
        device_id=101,
        alarm_id=301,
        max_rows=5,
    )
    payload = source.device_alarm_errors(request)

    assert calls and calls[0][1].get("readonly") is True
    assert payload["truncated"] is False
    assert payload["alarm_records"][0].event_id == 150
    assert payload["alarm_records"][0].state_short_description is not None
    assert payload["device_records"][0].log_id == 250
    statements = [statement for statement, _ in cursor.executed]
    assert all("WITH (NOLOCK)" in statement for statement in statements)
    for table in tables:
        first = next(statement for statement in statements if table in statement)
        assert first == f"SELECT MIN(id), MAX(id) FROM {table} WITH (NOLOCK)"
    for statement in statements:
        assert FORBIDDEN_COLUMN.search(statement) is None
        assert "l.info" not in statement.lower()
        assert "d.address" not in statement.lower()
    alarm_statement, alarm_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "FROM dbo.base_alarmevents e WITH (NOLOCK)" in statement
    )
    assert "LEFT JOIN dbo.base_alarms a WITH (NOLOCK) ON a.alarm = e.alarm" in alarm_statement
    assert "LEFT(e.stateshortdescription, 160)" in alarm_statement
    assert "e.alarmon = 1" in alarm_statement
    assert "e.alarm = ?" in alarm_statement
    assert "ORDER BY e.id DESC" in alarm_statement
    assert alarm_params[0] == 21
    assert alarm_params[-1] == 301
    assert all(
        isinstance(value, datetime) and value.tzinfo is None
        for value in alarm_params[3:5]
    )
    device_statement, device_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "FROM dbo.base_devicelog l WITH (NOLOCK)" in statement
    )
    assert "LEFT JOIN dbo.base_devices d WITH (NOLOCK) ON d.device = l.device" in device_statement
    assert "l.device = ?" in device_statement
    assert "ORDER BY l.id DESC" in device_statement
    assert device_params[0] == 21
    assert device_params[-1] == 101


def test_adapter_device_alarm_errors_skips_missing_bounds_and_caps_headroom(
    monkeypatch,
):
    monkeypatch.setenv(ALARM_LOGS_ENV, "1")
    cursor = FakeObservabilityCursor(tables={}, results={})
    _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    payload = source.device_alarm_errors(
        parse_device_alarm_errors_request(START, END)
    )
    assert payload == {
        "alarm_records": [],
        "device_records": [],
        "truncated": False,
    }
    assert all("SELECT TOP (?)" not in statement for statement, _ in cursor.executed)

    tables = {
        "dbo.base_alarmevents": _bounds_table((0, 10)),
        "dbo.base_devicelog": _bounds_table((0, 10)),
    }
    alarm_rows = [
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
        for index in range(9)
    ]
    device_rows = [
        (
            200 + index,
            datetime(2026, 12, 15, 10, 34),
            101,
            "Printer",
            2,
            index % 2,
        )
        for index in range(9)
    ]
    results = {
        "FROM dbo.base_alarmevents e WITH (NOLOCK)": alarm_rows,
        "FROM dbo.base_devicelog l WITH (NOLOCK)": device_rows,
    }
    cursor = FakeObservabilityCursor(tables=tables, results=results)
    _install_fake_observability_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    request = parse_device_alarm_errors_request(
        START, END, source="all", max_rows=2
    )
    payload = source.device_alarm_errors(request)
    assert len(payload["alarm_records"]) == 8
    assert len(payload["device_records"]) == 8
    assert payload["truncated"] is True
    analysis = analyze_device_alarm_errors(
        alarm_records=payload["alarm_records"],
        device_records=payload["device_records"],
        request=request,
        truncated=payload["truncated"],
    )
    assert analysis["truncated"] is True

    source_only_alarm = source.device_alarm_errors(
        parse_device_alarm_errors_request(START, END, source="alarms", max_rows=50)
    )
    assert source_only_alarm["alarm_records"]
    assert source_only_alarm["device_records"] == []
    source_only_device = source.device_alarm_errors(
        parse_device_alarm_errors_request(START, END, source="device_log", max_rows=50)
    )
    assert source_only_device["alarm_records"] == []
    assert source_only_device["device_records"]


# --- demo fixtures ------------------------------------------------------


def test_demo_catalog_integration_errors_deterministic_and_redacted():
    source = DemoCatalog()
    assert source.integration_logs_available() is True
    request = parse_integration_errors_request(START, END)
    payload = source.integration_errors(request)
    analysis = analyze_integration_errors(
        ws_summary=payload["ws_summary"],
        ws_records=payload["ws_records"],
        import_records=payload["import_records"],
        export_records=payload["export_records"],
        request=request,
        truncated=payload["truncated"],
    )
    assert analysis["status"] == "ok"
    assert analysis["ws_staging_summary"]
    assert {event["error_code"] for event in analysis["ws_events"]} == {
        "ws_http_server_error"
    }
    assert {event["error_code"] for event in analysis["import_events"]} == {
        "sap_program_or_inconsistency",
        "missing_required_element",
    }
    assert {event["error_code"] for event in analysis["export_events"]} == {
        "ws_export_handler_failed"
    }
    assert any(
        event.get("missing_element") == "pkweight"
        for event in analysis["import_events"]
    )
    _json_no_sentinels(
        analysis,
        "SENTINEL",
        "http://sentinel.example",
        "10.0.0.9",
        "HOST-SENTINEL",
        "Internal Server Error",
    )
    second = source.integration_errors(request)
    assert second == payload


def test_demo_catalog_device_alarm_errors_deterministic_and_redacted():
    source = DemoCatalog()
    assert source.alarm_logs_available() is True
    request = parse_device_alarm_errors_request(START, END)
    payload = source.device_alarm_errors(request)
    analysis = analyze_device_alarm_errors(
        alarm_records=payload["alarm_records"],
        device_records=payload["device_records"],
        request=request,
        truncated=payload["truncated"],
    )
    assert analysis["status"] == "ok"
    assert analysis["alarm_rollups"][0]["flapping_detected"] is True
    assert analysis["alarm_rollups"][0]["alarm_on_count"] >= 3
    assert analysis["alarm_rollups"][0]["alarm_clear_count"] >= 3
    assert "offline" in analysis["alarm_rollups"][0]["state_categories"]
    assert "ok_recovered" in analysis["alarm_rollups"][0]["state_categories"]
    assert "not_responding" in analysis["alarm_rollups"][0]["state_categories"]
    assert analysis["device_rollups"]
    _json_no_sentinels(
        analysis,
        "SENTINEL",
        "http://sentinel.example",
        "10.0.0.9",
        "printer not responding.",
    )
    second = source.device_alarm_errors(request)
    assert second == payload


def test_alarm_code_preserves_entity_dot_id_and_rejects_fqdn_and_ip():
    request = parse_device_alarm_errors_request(START, END, source="alarms")
    records = [
        AlarmEventRecord(
            event_id=1,
            time=datetime(2026, 12, 15, 10, 40, tzinfo=TZ),
            alarm_id=13,
            alarm_code="Printer.78",
            alarm_name="Printer 6 status",
            alarm_level=3,
            alarm_on=True,
            state=0,
            state_short_description="Offline",
        ),
        AlarmEventRecord(
            event_id=2,
            time=datetime(2026, 12, 15, 10, 41, tzinfo=TZ),
            alarm_id=14,
            alarm_code="printer.corp.local",
            alarm_name="Printer 7 status",
            alarm_level=3,
            alarm_on=True,
            state=0,
            state_short_description="Offline",
        ),
        AlarmEventRecord(
            event_id=3,
            time=datetime(2026, 12, 15, 10, 42, tzinfo=TZ),
            alarm_id=15,
            alarm_code="10.1.2.3",
            alarm_name="Printer 8 status",
            alarm_level=3,
            alarm_on=True,
            state=0,
            state_short_description="Offline",
        ),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=records, device_records=[], request=request
    )
    by_alarm = {item["alarm_id"]: item for item in result["alarm_rollups"]}
    assert by_alarm[13]["alarm_code"] == "Printer.78"
    assert by_alarm[14]["alarm_code"] is None
    assert by_alarm[15]["alarm_code"] is None


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Bal-01", "Bal-01"),
        ("Impresora.Empaque", "Impresora.Empaque"),
        ("Linea 1/2", "Linea 1/2"),
    ],
)
def test_safe_label_preserves_plant_names_with_interior_separators(
    value, expected
):
    assert observability._safe_label(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://secret.example/path",
        "https://secret.example",
        "user@example.com",
        "C:\\private\\share",
        "\\\\HOST-SENTINEL-01\\share",
        "host:1433",
        "10.0.0.9",
        "../etc/passwd",
        "printer.corp.local",
        "/etc/passwd",
    ],
)
def test_safe_label_rejects_urls_emails_paths_ipv4_and_fqdns(value):
    assert observability._safe_label(value) is None


def test_analyze_alarm_and_device_rollups_capped_to_max_rows():
    request = parse_device_alarm_errors_request(
        START, END, source="all", only_active_alarms=False, max_rows=2
    )
    alarm_records = [
        _alarm_event(1, minute=40, alarm_id=301, alarm_on=True),
        _alarm_event(2, minute=41, alarm_id=302, alarm_on=True),
        _alarm_event(3, minute=42, alarm_id=303, alarm_on=True),
    ]
    device_records = [
        _device_log(1, minute=43, device_id=101),
        _device_log(2, minute=44, device_id=102),
        _device_log(3, minute=45, device_id=103),
    ]
    result = analyze_device_alarm_errors(
        alarm_records=alarm_records,
        device_records=device_records,
        request=request,
    )
    assert [item["alarm_id"] for item in result["alarm_rollups"]] == [
        301,
        302,
    ]
    assert [item["device_id"] for item in result["device_rollups"]] == [
        101,
        102,
    ]
    assert result["totals"]["alarms"] == 2
    assert result["totals"]["devices"] == 2
    assert result["truncated"] is True

