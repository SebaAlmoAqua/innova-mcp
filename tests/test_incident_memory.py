import sqlite3

import pytest

from innova_reader.incident_memory import (
    CaseRevision,
    IncidentMemory,
    IncidentMemoryError,
    IncidentMemoryValidationError,
    SymptomSignature,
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
