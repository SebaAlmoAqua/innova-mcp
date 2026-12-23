import sqlite3
import threading
import time
from pathlib import Path

import pytest

from innova_reader.incident_memory import (
    DEFAULT_SEARCH_LIMIT,
    INCIDENT_MEMORY_DB_ENV,
    INCIDENT_MEMORY_WARNING,
    INCIDENT_MEMORY_WRITE_ENV,
    MAX_SEARCH_LIMIT,
    CaseRevision,
    IncidentMemory,
    IncidentMemoryError,
    IncidentMemoryValidationError,
    IncidentSearchRequest,
    SymptomSignature,
    incident_memory_db_path,
    incident_memory_write_allowed,
    parse_record_request,
    parse_search_request,
    revision_to_dict,
    search_store_readonly,
)


def signature(**overrides):
    values = {
        "component": "scale",
        "operation": "weigh",
        "error_code": "script_error",
    }
    values.update(overrides)
    return SymptomSignature(**values)


def test_signature_normalizes_structured_codes():
    assert SymptomSignature(" Scale ", "WEIGH-BATCH", "Script__Error") == signature(
        operation="weigh_batch", error_code="script_error"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("component", "scale script failed"),
        ("operation", ""),
        ("error_code", "log line: 2026-12-14 ERROR"),
        ("component", "x" * 41),
        ("operation", None),
        ("error_code", 7),
    ],
)
def test_signature_rejects_free_text_invalid_codes_and_types(field, value):
    with pytest.raises(IncidentMemoryValidationError):
        signature(**{field: value})


@pytest.mark.parametrize(
    "path",
    ["", "   ", ":memory:", "file:cases.sqlite3?mode=memory", None],
)
def test_store_requires_explicit_local_file_path(path):
    with pytest.raises(IncidentMemoryValidationError):
        IncidentMemory(path)


@pytest.mark.parametrize(
    "case_id",
    ["", "   ", "case 001", "case\n001", "x" * 65, None],
)
def test_case_id_validation(tmp_path, case_id):
    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.record_pending(case_id, signature(), "ev_001")


def test_pending_persists_normalized_case_and_evidence_with_explicit_path(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    with IncidentMemory(database) as memory:
        recorded = memory.record_pending(
            "case_001", signature(component=" Scale "), " ev_scale_001 "
        )

    assert isinstance(recorded, CaseRevision)
    assert (recorded.case_id, recorded.revision, recorded.status) == (
        "case_001",
        1,
        "pending",
    )
    assert recorded.signature == signature()
    assert recorded.evidence_ref == "ev_scale_001"
    assert recorded.cause_code is None
    assert recorded.resolution_code is None
    assert recorded.decided_by is None

    with IncidentMemory(database) as reopened:
        assert reopened.get_history("case_001") == (recorded,)
        assert reopened.get_latest_confirmed("case_001") is None
        assert reopened.list_confirmed() == ()


@pytest.mark.parametrize(
    "evidence",
    [
        "",
        "   ",
        "2026-12-14 12:30 ERROR scale timeout",
        "line1\nline2",
        "x" * 129,
        None,
        12,
    ],
)
def test_evidence_reference_rejects_raw_logs_and_invalid_types(tmp_path, evidence):
    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.record_pending("case_001", signature(), evidence)
        assert memory.get_history("case_001") == ()


def test_signature_must_be_typed(tmp_path):
    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.record_pending(
                "case_001", {"component": "scale"}, "ev_001"
            )
        assert memory.get_history("case_001") == ()


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "pending"},
        {"status": "unknown"},
        {"status": None},
        {"decided_by": "agent"},
        {"decided_by": None},
        {"decided_by": "human "},
        {"cause_code": ""},
        {"cause_code": "free text cause"},
        {"cause_code": None},
        {"resolution_code": ""},
        {"resolution_code": "restart the scale script"},
        {"resolution_code": 4},
    ],
)
def test_decision_requires_human_and_structured_codes(tmp_path, overrides):
    values = {
        "status": "confirmed",
        "cause_code": "scale_comm_timeout",
        "resolution_code": "restart_script",
        "decided_by": "human",
    }
    values.update(overrides)

    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.record_decision(
                "case_001",
                signature(),
                "ev_001",
                status=values["status"],
                cause_code=values["cause_code"],
                resolution_code=values["resolution_code"],
                decided_by=values["decided_by"],
            )
        assert memory.get_history("case_001") == ()


def test_confirmed_correction_supersedes_previous_and_preserves_history(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    with IncidentMemory(database) as memory:
        pending = memory.record_pending("case_001", signature(), "ev_001")
        first = memory.record_decision(
            "case_001",
            signature(),
            "ev_002",
            status="confirmed",
            cause_code="scale_comm_timeout",
            resolution_code="restart_script",
            decided_by="human",
        )
        corrected = memory.record_decision(
            "case_001",
            signature(operation="weigh_batch", error_code="script_timeout"),
            "ev_003",
            status="confirmed",
            cause_code="plant_network_drop",
            resolution_code="restore_switch",
            decided_by="human",
        )

        assert first.status == "confirmed"
        assert first.cause_code == "scale_comm_timeout"
        assert first.resolution_code == "restart_script"
        assert corrected.revision == 3
        assert memory.get_latest_confirmed("case_001") == corrected
        assert memory.list_confirmed() == (corrected,)
        assert memory.get_history("case_001") == (pending, first, corrected)

    with IncidentMemory(database) as reopened:
        assert reopened.get_history("case_001") == (pending, first, corrected)
        assert reopened.get_latest_confirmed("case_001") == corrected
        assert reopened.list_confirmed() == (corrected,)


def test_rejection_supersedes_confirmed_and_hides_it_from_retrieval(tmp_path):
    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        confirmed = memory.record_decision(
            "case_001",
            signature(),
            "ev_001",
            status="confirmed",
            cause_code="scale_comm_timeout",
            resolution_code="restart_script",
            decided_by="human",
        )
        rejected = memory.record_decision(
            "case_001",
            signature(),
            "ev_002",
            status="rejected",
            cause_code="wrong_case",
            resolution_code="close_duplicate",
            decided_by="human",
        )

        assert rejected.revision == 2
        assert rejected.status == "rejected"
        assert memory.get_latest_confirmed("case_001") is None
        assert memory.list_confirmed() == ()
        assert memory.get_history("case_001") == (confirmed, rejected)


def test_list_confirmed_returns_only_latest_confirmed_per_case(tmp_path):
    with IncidentMemory(tmp_path / "cases.sqlite3") as memory:
        memory.record_decision(
            "case_a",
            signature(),
            "ev_a1",
            status="confirmed",
            cause_code="scale_comm_timeout",
            resolution_code="restart_script",
            decided_by="human",
        )
        memory.record_decision(
            "case_a",
            signature(),
            "ev_a2",
            status="rejected",
            cause_code="wrong_case",
            resolution_code="close_duplicate",
            decided_by="human",
        )
        memory.record_decision(
            "case_b",
            signature(component="printer"),
            "ev_b1",
            status="confirmed",
            cause_code="paper_jam",
            resolution_code="clear_jam",
            decided_by="human",
        )
        corrected_b = memory.record_decision(
            "case_b",
            signature(component="printer", operation="print_label", error_code="jam"),
            "ev_b2",
            status="confirmed",
            cause_code="label_roll_stuck",
            resolution_code="reload_roll",
            decided_by="human",
        )
        memory.record_pending("case_c", signature(), "ev_c1")

        assert memory.list_confirmed() == (corrected_b,)
        assert memory.get_latest_confirmed("case_b") == corrected_b
        assert memory.get_latest_confirmed("case_a") is None
        assert memory.get_latest_confirmed("case_c") is None
        assert memory.get_latest_confirmed("missing") is None
        assert memory.get_history("missing") == ()


def test_database_rejects_update_and_delete_of_revisions(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    with IncidentMemory(database) as memory:
        recorded = memory.record_pending("case_001", signature(), "ev_001")

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute(
                "UPDATE incident_case_revisions SET status = 'confirmed'"
            )
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("DELETE FROM incident_case_revisions")
    finally:
        connection.close()

    with IncidentMemory(database) as reopened:
        assert reopened.get_history("case_001") == (recorded,)


def test_string_path_is_accepted_and_closed_store_rejects_use(tmp_path):
    database = str(tmp_path / "cases.sqlite3")
    memory = IncidentMemory(database)
    try:
        memory.record_pending("case_001", signature(), "ev_001")
    finally:
        memory.close()

    with pytest.raises(IncidentMemoryError):
        memory.get_history("case_001")


def test_incident_memory_db_path_reads_env_and_rejects_malformed_values(tmp_path):
    database = tmp_path / "incidents.db"

    assert incident_memory_db_path({}) is None
    assert incident_memory_db_path({INCIDENT_MEMORY_DB_ENV: "   "}) is None
    assert incident_memory_db_path(
        {INCIDENT_MEMORY_DB_ENV: f" {database} "}
    ) == Path(str(database))

    for malformed in (":memory:", "file:incidents.db?mode=memory"):
        with pytest.raises(IncidentMemoryValidationError):
            incident_memory_db_path({INCIDENT_MEMORY_DB_ENV: malformed})


def test_incident_memory_write_allowed_requires_truthy_flag_and_valid_db(
    tmp_path,
):
    database = tmp_path / "incidents.db"

    assert incident_memory_write_allowed({}) is False
    assert incident_memory_write_allowed(
        {INCIDENT_MEMORY_WRITE_ENV: "1"}
    ) is False
    assert incident_memory_write_allowed(
        {INCIDENT_MEMORY_DB_ENV: str(database)}
    ) is False
    assert incident_memory_write_allowed(
        {
            INCIDENT_MEMORY_DB_ENV: str(database),
            INCIDENT_MEMORY_WRITE_ENV: "0",
        }
    ) is False
    assert incident_memory_write_allowed(
        {
            INCIDENT_MEMORY_DB_ENV: ":memory:",
            INCIDENT_MEMORY_WRITE_ENV: "1",
        }
    ) is False
    for truthy in ("1", "true", "YES", " on "):
        assert incident_memory_write_allowed(
            {
                INCIDENT_MEMORY_DB_ENV: str(database),
                INCIDENT_MEMORY_WRITE_ENV: truthy,
            }
        ) is True


def test_revision_to_dict_is_json_safe_and_flattens_signature():
    revision = CaseRevision(
        case_id="case_001",
        revision=2,
        status="confirmed",
        signature=signature(component="scale_terminal"),
        evidence_ref="ev_002",
        cause_code="date_format_mismatch",
        resolution_code="fix_date_script",
        decided_by="human",
        recorded_at="2026-12-14T12:31:00+00:00",
    )

    payload = revision_to_dict(revision)

    assert payload == {
        "case_id": "case_001",
        "revision": 2,
        "status": "confirmed",
        "component": "scale_terminal",
        "operation": "weigh",
        "error_code": "script_error",
        "evidence_ref": "ev_002",
        "cause_code": "date_format_mismatch",
        "resolution_code": "fix_date_script",
        "decided_by": "human",
        "recorded_at": "2026-12-14T12:31:00+00:00",
    }


def test_search_confirmed_filters_and_reports_truncation(tmp_path):
    with IncidentMemory(tmp_path / "cases.db") as memory:
        memory.record_decision(
            "case_a",
            signature(component="scale_terminal", operation="record_unit"),
            "ev_a",
            status="confirmed",
            cause_code="date_format_mismatch",
            resolution_code="fix_date_script",
            decided_by="human",
        )
        memory.record_decision(
            "case_b",
            signature(component="scale_terminal", operation="record_unit"),
            "ev_b",
            status="confirmed",
            cause_code="date_format_mismatch",
            resolution_code="fix_date_script",
            decided_by="human",
        )
        memory.record_decision(
            "case_c",
            signature(
                component="sap_packing",
                operation="send_pack",
                error_code="sap_program_or_inconsistency",
            ),
            "ev_c",
            status="confirmed",
            cause_code="sap_program_or_inconsistency",
            resolution_code="review_sap_program",
            decided_by="human",
        )

        all_items, truncated = memory.search_confirmed()
        assert [item.case_id for item in all_items] == [
            "case_a",
            "case_b",
            "case_c",
        ]
        assert truncated is False

        filtered, _ = memory.search_confirmed(
            component=" SCALE-TERMINAL ", operation="record-unit"
        )
        assert [item.case_id for item in filtered] == ["case_a", "case_b"]

        by_error, _ = memory.search_confirmed(
            error_code="SAP_PROGRAM_OR_INCONSISTENCY"
        )
        assert [item.case_id for item in by_error] == ["case_c"]

        limited, limited_truncated = memory.search_confirmed(limit=2)
        assert len(limited) == 2
        assert limited_truncated is True

        none_matched, none_truncated = memory.search_confirmed(
            component="printer"
        )
        assert none_matched == ()
        assert none_truncated is False


@pytest.mark.parametrize("limit", [0, -1, MAX_SEARCH_LIMIT + 1, True, "5", None])
def test_search_confirmed_rejects_invalid_limit(tmp_path, limit):
    with IncidentMemory(tmp_path / "cases.db") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.search_confirmed(limit=limit)


def test_search_confirmed_rejects_free_text_filters(tmp_path):
    with IncidentMemory(tmp_path / "cases.db") as memory:
        with pytest.raises(IncidentMemoryValidationError):
            memory.search_confirmed(component="scale script failed")
        with pytest.raises(IncidentMemoryValidationError):
            memory.search_confirmed(operation="")
        with pytest.raises(IncidentMemoryValidationError):
            memory.search_confirmed(error_code="log line: 2026-12-14 ERROR")


def test_search_store_readonly_does_not_create_missing_database(tmp_path):
    database = tmp_path / "missing" / "incidents.db"
    request = parse_search_request()

    result = search_store_readonly(database, request)

    assert result == {
        "status": "no_matching_evidence",
        "items": [],
        "history": [],
        "truncated": False,
    }
    assert not database.exists()
    assert not database.parent.exists()


def test_search_store_readonly_reads_existing_database_without_modifying_it(
    tmp_path,
):
    database = tmp_path / "incidents.db"
    with IncidentMemory(database) as memory:
        memory.record_pending("case_a", signature(), "ev_001")
        memory.record_decision(
            "case_a",
            signature(),
            "ev_002",
            status="confirmed",
            cause_code="scale_comm_timeout",
            resolution_code="restart_script",
            decided_by="human",
        )
        memory.record_decision(
            "case_b",
            signature(component="printer", operation="print_label", error_code="jam"),
            "ev_003",
            status="confirmed",
            cause_code="label_roll_stuck",
            resolution_code="reload_roll",
            decided_by="human",
        )
    before = database.read_bytes()

    result = search_store_readonly(
        database, parse_search_request(component="scale")
    )

    assert result["status"] == "ok"
    assert [item["case_id"] for item in result["items"]] == ["case_a"]
    assert result["items"][0]["revision"] == 2
    assert result["history"] == []
    assert result["truncated"] is False

    history_result = search_store_readonly(
        database, parse_search_request(case_id="case_a", include_history=True)
    )
    assert [item["revision"] for item in history_result["history"]] == [1, 2]
    assert [item["case_id"] for item in history_result["items"]] == ["case_a"]

    truncated_result = search_store_readonly(
        database, parse_search_request(max_rows=1)
    )
    assert truncated_result["status"] == "truncated"
    assert truncated_result["truncated"] is True
    assert len(truncated_result["items"]) == 1

    assert database.read_bytes() == before


def test_search_store_readonly_handles_database_without_table(tmp_path):
    database = tmp_path / "empty.db"
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE unrelated (id INTEGER)")
        connection.commit()
    finally:
        connection.close()

    result = search_store_readonly(database, parse_search_request())

    assert result == {
        "status": "no_matching_evidence",
        "items": [],
        "history": [],
        "truncated": False,
    }


def test_search_store_readonly_raises_on_directory_path(tmp_path):
    with pytest.raises(IncidentMemoryError):
        search_store_readonly(tmp_path, parse_search_request())


def test_parse_search_request_normalizes_and_enforces_bounds():
    request = parse_search_request(
        case_id=" case_001 ",
        component=" Scale-Terminal ",
        operation="record_unit",
        error_code="sql_datetime_conversion",
        include_history=True,
        max_rows=MAX_SEARCH_LIMIT,
    )

    assert isinstance(request, IncidentSearchRequest)
    assert request.case_id == "case_001"
    assert request.component == "scale_terminal"
    assert request.operation == "record_unit"
    assert request.error_code == "sql_datetime_conversion"
    assert request.include_history is True
    assert request.max_rows == MAX_SEARCH_LIMIT

    defaults = parse_search_request()
    assert defaults.include_history is False
    assert defaults.max_rows == DEFAULT_SEARCH_LIMIT


@pytest.mark.parametrize(
    "kwargs",
    [
        {"include_history": True},
        {"include_history": 1},
        {"case_id": ""},
        {"case_id": "case 001"},
        {"component": "free text component"},
        {"operation": ""},
        {"error_code": "line1\nline2"},
        {"max_rows": True},
        {"max_rows": 0},
        {"max_rows": MAX_SEARCH_LIMIT + 1},
        {"max_rows": "5"},
    ],
)
def test_parse_search_request_rejects_invalid_input(kwargs):
    with pytest.raises(IncidentMemoryValidationError):
        parse_search_request(**kwargs)


def test_parse_record_request_validates_pending_and_decisions():
    pending = parse_record_request(
        case_id=" case_001 ",
        component=" Scale ",
        operation="weigh_batch",
        error_code="Script__Error",
        evidence_ref=" ev_001 ",
    )
    assert pending.case_id == "case_001"
    assert pending.signature == signature(operation="weigh_batch")
    assert pending.evidence_ref == "ev_001"
    assert pending.status == "pending"
    assert pending.cause_code is None
    assert pending.resolution_code is None
    assert pending.decided_by is None

    confirmed = parse_record_request(
        case_id="case_001",
        component="scale",
        operation="weigh",
        error_code="script_error",
        evidence_ref="ev_002",
        status="confirmed",
        cause_code="scale-comm-timeout",
        resolution_code="restart script".replace(" ", "_"),
        decided_by="human",
    )
    assert confirmed.status == "confirmed"
    assert confirmed.cause_code == "scale_comm_timeout"
    assert confirmed.resolution_code == "restart_script"
    assert confirmed.decided_by == "human"

    rejected = parse_record_request(
        case_id="case_001",
        component="scale",
        operation="weigh",
        error_code="script_error",
        evidence_ref="ev_003",
        status="rejected",
        cause_code="wrong_case",
        resolution_code="close_duplicate",
        decided_by="human",
    )
    assert rejected.status == "rejected"


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "unknown"},
        {"status": None},
        {"status": "pending", "cause_code": "scale_comm_timeout"},
        {"status": "pending", "resolution_code": "restart_script"},
        {"status": "pending", "decided_by": "human"},
        {"status": "confirmed"},
        {"status": "confirmed", "decided_by": "agent"},
        {"status": "confirmed", "decided_by": "human "},
        {"status": "confirmed", "decided_by": "human", "cause_code": None},
        {
            "status": "confirmed",
            "decided_by": "human",
            "cause_code": "free text cause",
        },
        {
            "status": "rejected",
            "decided_by": "agent",
            "cause_code": "wrong_case",
            "resolution_code": "close_duplicate",
        },
        {"evidence_ref": "2026-12-14 line1\nline2"},
        {"case_id": "case 001"},
        {"component": "free text component"},
    ],
)
def test_parse_record_request_rejects_invalid_input(overrides):
    values = {
        "case_id": "case_001",
        "component": "scale",
        "operation": "weigh",
        "error_code": "script_error",
        "evidence_ref": "ev_001",
    }
    values.update(overrides)

    with pytest.raises(IncidentMemoryValidationError):
        parse_record_request(**values)


def test_incident_memory_warning_states_precedent_not_root_cause():
    assert "historical precedent only" in INCIDENT_MEMORY_WARNING
    assert "never proves the root cause" in INCIDENT_MEMORY_WARNING
    assert "human-confirmed latest revisions" in INCIDENT_MEMORY_WARNING


_INCIDENT_COLUMNS = (
    "case_id, revision, status, component, operation, error_code, "
    "evidence_ref, cause_code, resolution_code, decided_by, recorded_at"
)


def test_concurrent_writer_serializes_behind_begin_immediate(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    ready = threading.Event()
    locked = threading.Event()
    result = {}
    errors = []

    def writer():
        try:
            with IncidentMemory(database) as memory:
                ready.set()
                assert locked.wait(timeout=5)
                result["revision"] = memory.record_pending(
                    "case_x", signature(), "ev_001"
                )
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    worker = threading.Thread(target=writer)
    worker.start()
    try:
        assert ready.wait(timeout=5)
        connection = sqlite3.connect(database)
        try:
            connection.isolation_level = None
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                f"INSERT INTO incident_case_revisions ({_INCIDENT_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "case_x",
                    1,
                    "pending",
                    "scale",
                    "weigh",
                    "script_error",
                    "ev_000",
                    None,
                    None,
                    None,
                    "2026-12-14T00:00:00+00:00",
                ),
            )
            locked.set()
            time.sleep(0.15)
            connection.execute("COMMIT")
        finally:
            connection.close()
        worker.join(timeout=10)
    finally:
        if worker.is_alive():
            worker.join(timeout=1)

    assert errors == []
    assert not worker.is_alive()
    recorded = result["revision"]
    assert recorded.case_id == "case_x"
    assert recorded.revision == 2


def test_insert_or_replace_cannot_replace_existing_revision(tmp_path):
    database = tmp_path / "incidents.sqlite3"
    with IncidentMemory(database) as memory:
        memory.record_pending("case_001", signature(), "ev_001")

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                f"INSERT OR REPLACE INTO incident_case_revisions "
                f"({_INCIDENT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "case_001",
                    1,
                    "pending",
                    "scale",
                    "weigh",
                    "script_error",
                    "ev_002",
                    None,
                    None,
                    None,
                    "2026-12-14T00:00:00+00:00",
                ),
            )
    finally:
        connection.close()
