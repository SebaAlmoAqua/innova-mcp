import asyncio
import hashlib
import html
import json
import sys
import types
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

from innova_reader import adapter, catalog, cosecha, report_runner
from innova_reader.adapter import (
    CatalogUnavailable,
    QueryResult,
    SqlCatalog,
)
from innova_reader.bounded_sql import BoundedQueryResult
from innova_reader.catalog import Node
from innova_reader.demo import DemoCatalog, demo_nodes
from innova_reader.server import build_server

RUN_SQL = (
    "  SELECT l.lot, r.Fecha\u00a0FROM synthetic_lote l "
    "JOIN synthetic_reg r ON r.id = l.id "
    "where l.lot not in(1028)  {0} \n"
    "--1=1{0} trailing comment\n"
)
RUN_SHA = hashlib.sha256(RUN_SQL.encode("utf-8")).hexdigest()
FILTERS = (
    ("lot", "l", "lot"),
    ("regtime", "r", "Fecha"),
)
APPROVED_COLUMNS = (
    "FechaCreaciónLote",
    "Tipo MMPP",
    "TipoOrigen",
    "Origen",
    "Lote",
    "lot",
    "Centro",
    "Jaulas",
    "F5s",
    "Dueño MMPP",
    "Productor",
    "Especie",
    "PiezasPlanta",
    "KilosRW",
    "PPRW",
    "PiezasCalibrado",
    "Kilos_Calibrado",
    "Pp_Cali.",
    "Dif.Piezas",
    "%DifPiezas",
    "%R_Calibrado",
    "GuiasCentroCultivo",
)
EXPECTED_WARNING = (
    "Read-only guarded execution of an individually approved report variant "
    "against the historical replica; not a transactional snapshot and never "
    "authorizes arbitrary SQL."
)


def filter_xml(param="lot", table="l", column="lot"):
    return (
        "<Mp5PivotGridGridFilter>"
        f"<ParamName>{param}</ParamName>"
        f"<TableName>{table}</TableName>"
        f"<ColumnName>{column}</ColumnName>"
        "</Mp5PivotGridGridFilter>"
    )


def synthetic_payload(sql=RUN_SQL, filters=None):
    if filters is None:
        filters = "".join(filter_xml(*values) for values in FILTERS)
    return (
        "<DataRoot><Branch><Sql>"
        f"{html.escape(sql, quote=False)}</Sql>{filters}"
        "</Branch></DataRoot>"
    )


def definition_node(payload=None, guinode=493):
    return Node(
        guinode,
        200,
        catalog.MENU_GUI,
        20,
        True,
        "Cosecha",
        285,
        "TFrmCosecha",
        synthetic_payload() if payload is None else payload,
    )


def make_spec(**overrides):
    base = report_runner.APPROVED_EXECUTION_SPECS[285]
    return replace(base, approved_source_sha256=RUN_SHA, **overrides)


def approved(monkeypatch, **spec_overrides):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", RUN_SHA)
    spec = make_spec(**spec_overrides)
    monkeypatch.setattr(
        report_runner, "APPROVED_EXECUTION_SPECS", {285: spec}
    )
    return spec


def validate(**kwargs):
    arguments = {"guiitem": 285, "lot": 5, "environ": {"INNOVA_REPORT_RUN": "1"}}
    arguments.update(kwargs)
    return report_runner.validate_report_run_request(**arguments)


def make_row(**overrides):
    values = {name: None for name in APPROVED_COLUMNS}
    values.update(
        {
            "FechaCreaciónLote": "2026-11-24T01:30:00",
            "Lote": 77,
            "lot": 77,
            "KilosRW": "57.0285",
        }
    )
    values.update(overrides)
    return tuple(values[name] for name in APPROVED_COLUMNS)


def make_result(rows=(), columns=APPROVED_COLUMNS, *, truncated=False, reason=None):
    return BoundedQueryResult(
        columns=tuple(columns),
        rows=tuple(rows),
        returned_count=len(rows),
        truncated=truncated,
        truncation_reason=reason,
        byte_size=2,
    )


def prepared_for(spec, **kwargs):
    request = validate(registry={285: spec}, **kwargs)
    return report_runner.prepare_approved_report(
        (definition_node(),), request, registry={285: spec}
    )


def encoded_size(payload):
    return len(
        json.dumps(
            payload, indent=2, ensure_ascii=True, allow_nan=False
        ).encode("utf-8")
    )


# --- Gate 1: activation and registry ---


def test_gate1_report_run_env_is_strictly_truthy_and_independent():
    for value in ("1", "true", "TRUE", " yes ", "on"):
        assert report_runner.report_run_allowed({"INNOVA_REPORT_RUN": value})
    for value in ("", "0", "false", "no"):
        assert not report_runner.report_run_allowed(
            {"INNOVA_REPORT_RUN": value}
        )
    assert not report_runner.report_run_allowed({})
    assert not report_runner.report_run_allowed(
        {
            "INNOVA_COSECHA_RUN": "1",
            "INNOVA_COSECHA_REVEAL_SQL": "1",
            "INNOVA_REPORT_REVEAL_SOURCE": "1",
        }
    )
    assert report_runner.REPORT_RUN_ENV == "INNOVA_REPORT_RUN"
    assert report_runner.DEFAULT_MAX_ROWS == 100
    assert report_runner.MAX_ROWS_LIMIT == 500
    assert report_runner.DEFAULT_MAX_PAYLOAD_BYTES == 128 * 1024
    assert report_runner.DEFAULT_REPORT_TIMEOUT_SECONDS == 10
    assert report_runner.REPORT_RUN_WARNING == EXPECTED_WARNING


def test_gate1_disabled_env_fails_before_any_catalog_or_registry_work(
    monkeypatch,
):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", RUN_SHA)

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(environ={})

    assert caught.value.code == "execution_disabled"
    assert "INNOVA_REPORT_RUN=1" in str(caught.value)


def test_gate1_unapproved_guiitem_and_variants_fail_closed():
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(guiitem=499)
    assert caught.value.code == "unapproved_report"

    for value in (True, False, 0, -1, "285", 285.0):
        with pytest.raises(report_runner.ReportRunnerError) as caught:
            validate(guiitem=value)
        assert caught.value.code == "invalid_request"

    for variant in ("original_only", "other_variant", 123):
        with pytest.raises(report_runner.ReportRunnerError) as caught:
            validate(variant_id=variant)
        assert caught.value.code == "unapproved_report"

    request = validate(
        variant_id=report_runner.APPROVED_EXECUTION_SPECS[285].variant_id
    )
    assert request.guiitem == 285


def test_gate1_default_registry_contains_only_pinned_guiitem_285():
    assert set(report_runner.APPROVED_EXECUTION_SPECS) == {285}
    spec = report_runner.APPROVED_EXECUTION_SPECS[285]
    assert spec.guiitem == 285
    assert spec.variant_id == "cosecha_verified_template_v1"
    assert spec.approved_source_sha256 == cosecha.COSECHA_SQL_SHA256
    assert spec.expected_filters == tuple(cosecha._EXPECTED_FILTERS)
    assert spec.approved_output_columns == APPROVED_COLUMNS
    assert spec.workload_class == "approved_historical_report"
    assert spec.max_window_days == cosecha.MAX_WINDOW_DAYS
    assert spec.requires_selective_predicate is True
    assert spec.allow_lot_without_window is True
    assert spec.max_rows_ceiling == 500
    assert spec.query_timeout_seconds == 25
    assert spec.max_payload_bytes == report_runner.DEFAULT_MAX_PAYLOAD_BYTES
    assert isinstance(spec.approved_source_tables, tuple)


# --- Gate 3: workload bounds before catalog reads ---


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"lot": None},
        {"start": "2026-11-24T01:00"},
        {"end": "2026-11-24T02:00"},
        {"start": "2026-11-24T02:00", "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T03:00", "end": "2026-11-24T02:00"},
        {
            "start": "2026-10-01T00:00",
            "end": "2026-11-24T00:00",
            "lot": None,
        },
        {"start": "2026-11-24T01:00Z", "end": "2026-11-24T02:00Z"},
        {"lot": 0},
        {"lot": -3},
        {"lot": True},
        {"lot": "7"},
    ],
)
def test_gate3_rejects_invalid_filters_before_catalog(kwargs):
    arguments = {"lot": None}
    arguments.update(kwargs)
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(**arguments)
    assert caught.value.code == "invalid_request"
    assert "987654" not in str(caught.value)


@pytest.mark.parametrize("value", [0, -1, 501, True, False, "10", 1.5])
def test_gate3_rejects_invalid_max_rows_before_catalog(value):
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(max_rows=value)
    assert caught.value.code == "invalid_request"


def test_gate3_enforces_custom_max_rows_ceiling_and_extra_params():
    spec = make_spec(max_rows_ceiling=10)
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(registry={285: spec}, max_rows=11)
    assert caught.value.code == "invalid_request"

    for extra in ({"sql": "SELECT 1"}, {"unknown": 1}):
        with pytest.raises(report_runner.ReportRunnerError) as caught:
            validate(extra_params=extra)
        assert caught.value.code == "invalid_request"
        assert "SELECT" not in str(caught.value)

    assert validate(extra_params={}).guiitem == 285


def test_gate3_enforces_spec_window_and_lot_rules_explicitly():
    short_spec = make_spec(max_window_days=1)
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(
            registry={285: short_spec},
            lot=None,
            start="2026-11-24T00:00",
            end="2026-11-26T00:00",
        )
    assert caught.value.code == "invalid_request"

    exact = validate(
        registry={285: short_spec},
        lot=None,
        start="2026-11-24T00:00",
        end="2026-11-25T00:00",
    )
    assert exact.max_rows == 100

    no_lot_only = make_spec(allow_lot_without_window=False)
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        validate(registry={285: no_lot_only}, lot=5)
    assert caught.value.code == "invalid_request"


# --- Gate 2: definition integrity and preparation ---


def test_gate2_rejects_whitespace_and_sha_drift_without_sql_leak(monkeypatch):
    spec = approved(monkeypatch)
    drifted = synthetic_payload(sql=RUN_SQL.strip())
    request = validate(registry={285: spec})

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.prepare_approved_report(
            (definition_node(drifted),), request, registry={285: spec}
        )

    assert caught.value.code == "definition_drift"
    assert RUN_SQL not in str(caught.value)
    assert "SELECT" not in str(caught.value)


def test_gate2_rejects_conflicting_duplicate_definitions(monkeypatch):
    spec = approved(monkeypatch)
    request = validate(registry={285: spec})
    conflict = synthetic_payload(sql=RUN_SQL + " AND 1 = 1")

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.prepare_approved_report(
            (definition_node(), definition_node(conflict, guinode=692)),
            request,
            registry={285: spec},
        )

    assert caught.value.code == "definition_drift"
    assert RUN_SQL not in str(caught.value)
    assert "SELECT" not in str(caught.value)


def test_gate2_rejects_altered_filter_mapping_and_spec_mismatch(monkeypatch):
    spec = approved(monkeypatch)
    request = validate(registry={285: spec})
    altered = synthetic_payload(
        filters=filter_xml() + filter_xml("regtime", "r", "FechaAlta")
    )

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.prepare_approved_report(
            (definition_node(altered),), request, registry={285: spec}
        )
    assert caught.value.code == "definition_drift"

    mismatched_spec = make_spec(expected_filters=(("lot", "l", "lot"),))
    request = validate(registry={285: mismatched_spec})
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.prepare_approved_report(
            (definition_node(),), request, registry={285: mismatched_spec}
        )
    assert caught.value.code == "definition_drift"


def test_gate2_prepares_identical_sql_and_params_to_cosecha_run(monkeypatch):
    spec = approved(monkeypatch)
    request = validate(
        registry={285: spec},
        start="2026-11-24T01:00",
        end="2026-11-24T02:00",
        lot=77,
        max_rows=25,
    )

    prepared = report_runner.prepare_approved_report(
        (definition_node(), definition_node(guinode=692)),
        request,
        registry={285: spec},
    )
    definition = cosecha.resolve_verified_definition((definition_node(),))
    expected = cosecha.prepare_verified_query(
        definition, request.cosecha_request
    )

    assert prepared.sql == expected.sql
    assert prepared.params == expected.params
    assert prepared.sql_sha256 == RUN_SHA
    assert prepared.node_count == 2
    assert RUN_SQL not in repr(prepared)
    assert "SELECT" not in repr(prepared)


def test_gate2_converts_prepare_query_failure_to_definition_drift(monkeypatch):
    spec = approved(monkeypatch)
    empty_query = cosecha.CosechaQueryRequest(
        start=None, end=None, lot=None, max_rows=10
    )
    request = report_runner.ReportRunRequest(
        guiitem=285,
        variant_id=spec.variant_id,
        cosecha_request=empty_query,
    )

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.prepare_approved_report(
            (definition_node(),), request, registry={285: spec}
        )

    assert caught.value.code == "definition_drift"
    assert RUN_SQL not in str(caught.value)


# --- Gate 4: safe response assembly ---


def test_gate4_rejects_unexpected_duplicate_or_misordered_columns(monkeypatch):
    spec = approved(monkeypatch)
    prepared = prepared_for(spec)
    bad_results = [
        make_result(columns=APPROVED_COLUMNS[:-1]),
        make_result(columns=APPROVED_COLUMNS + ("extra",)),
        make_result(columns=tuple(reversed(APPROVED_COLUMNS))),
        make_result(columns=("Lote",) * len(APPROVED_COLUMNS)),
        make_result(rows=(), columns=APPROVED_COLUMNS[:-1]),
    ]
    for result in bad_results:
        with pytest.raises(report_runner.ReportRunnerError) as caught:
            report_runner.format_report_run_result(
                prepared, result, elapsed_ms=1.0
            )
        assert caught.value.code == "schema_mismatch"


def test_gate4_accepts_case_insensitive_columns_and_preserves_decimal(
    monkeypatch,
):
    spec = approved(monkeypatch)
    prepared = prepared_for(spec)
    result = make_result(
        rows=[
            tuple(
                Decimal("12.3450") if name == "KilosRW" else value
                for name, value in zip(
                    APPROVED_COLUMNS, make_row(KilosRW=None)
                )
            )
        ],
        columns=tuple(name.lower() for name in APPROVED_COLUMNS),
    )

    payload = report_runner.format_report_run_result(
        prepared, result, elapsed_ms=12.5
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["guiitem"] == 285
    assert payload["variant_id"] == "cosecha_verified_template_v1"
    assert payload["sql_sha256"] == RUN_SHA
    assert payload["policy"] == {
        "workload_class": "approved_historical_report",
        "query_timeout_seconds": 25,
        "max_rows_ceiling": 500,
        "max_payload_bytes": report_runner.DEFAULT_MAX_PAYLOAD_BYTES,
    }
    assert payload["applied_filters"] == {
        "start": None,
        "end": None,
        "lot": 5,
        "timezone": "server_local",
    }
    assert payload["columns"] == list(APPROVED_COLUMNS)
    assert payload["rows"][0]["KilosRW"] == "12.3450"
    assert payload["rows"][0]["Lote"] == 77
    assert payload["returned_count"] == 1
    assert payload["truncated"] is False
    assert payload["truncation_reason"] is None
    assert payload["elapsed_ms"] == 12.5
    assert payload["graph_refs"] == ["kg:form:285"]
    assert payload["warnings"] == [EXPECTED_WARNING]
    blob = json.dumps(payload)
    assert RUN_SQL not in blob
    assert "SELECT" not in blob


def test_gate4_redacts_unknown_cells_and_reports_query_truncation(monkeypatch):
    spec = approved(monkeypatch)
    prepared = prepared_for(spec)
    row = tuple(
        object() if name == "Origen" else value
        for name, value in zip(APPROVED_COLUMNS, make_row())
    )
    result = make_result(rows=[row], truncated=True, reason="row_limit")

    payload = report_runner.format_report_run_result(
        prepared, result, elapsed_ms=2.0, demo=True
    )

    assert payload["demo"] is True
    assert payload["rows"][0]["Origen"] is None
    assert payload["truncated"] is True
    assert payload["truncation_reason"] == "row_limit"


def test_gate4_enforces_mcp_byte_ceiling_with_monotonic_tail_trim(
    monkeypatch,
):
    spec = approved(monkeypatch)
    prepared = prepared_for(spec)
    rows = [
        make_row(
            FechaCreaciónLote=f"2026-11-24T01:30:00-{index:02d}-" + "x" * 600
        )
        for index in range(5)
    ]
    big_prepared = replace(
        prepared, spec=replace(prepared.spec, max_payload_bytes=10_000_000)
    )
    full = report_runner.format_report_run_result(
        big_prepared, make_result(rows=rows), elapsed_ms=1.0
    )
    assert full["returned_count"] == 5
    one_row = report_runner.format_report_run_result(
        big_prepared, make_result(rows=rows[:1]), elapsed_ms=1.0
    )
    budget = encoded_size(one_row) + 100
    budget_prepared = replace(
        prepared, spec=replace(prepared.spec, max_payload_bytes=budget)
    )

    trimmed = report_runner.format_report_run_result(
        budget_prepared, make_result(rows=rows), elapsed_ms=1.0
    )

    assert encoded_size(trimmed) <= budget
    assert trimmed["truncated"] is True
    assert trimmed["truncation_reason"] == "byte_limit"
    assert 1 <= trimmed["returned_count"] < 5
    assert trimmed["returned_count"] == len(trimmed["rows"])
    assert trimmed["rows"] == full["rows"][: trimmed["returned_count"]]


def test_gate4_raises_when_envelope_cannot_fit_byte_ceiling(monkeypatch):
    spec = approved(monkeypatch)
    prepared = prepared_for(spec)
    tiny = replace(prepared, spec=replace(prepared.spec, max_payload_bytes=10))

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        report_runner.format_report_run_result(
            tiny, make_result(rows=[make_row()]), elapsed_ms=1.0
        )

    assert caught.value.code == "execution_failed"
    assert RUN_SQL not in str(caught.value)


# --- Adapter containment and timeout ---


class ReportFakeCursor:
    def __init__(self, rows=(), description=(), execute_error=None):
        self.rows = list(rows)
        self.description = description
        self.execute_error = execute_error
        self.executed = []
        self.fetch_sizes = []
        self.fetchall_called = False

    def execute(self, statement, params):
        self.executed.append((statement, params))
        if self.execute_error is not None:
            raise self.execute_error

    def fetchmany(self, size):
        self.fetch_sizes.append(size)
        return self.rows[:size]

    def fetchall(self):
        self.fetchall_called = True
        raise AssertionError("fetchall forbidden")


class ReportFakeConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.timeout = None
        self.kwargs = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def cursor(self):
        return self.cursor_instance


def install_report_pyodbc(
    monkeypatch,
    rows=(),
    description=(),
    execute_error=None,
    connect_error=None,
):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    cursor_error = (
        module.Error(execute_error) if execute_error is not None else None
    )
    connection = ReportFakeConnection(
        ReportFakeCursor(rows, description, cursor_error)
    )
    calls = []

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if connect_error is not None:
            raise module.Error(connect_error)
        connection.kwargs = kwargs
        return connection

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return connection, calls


def adapter_prepared(monkeypatch, **kwargs):
    spec = approved(monkeypatch)
    return prepared_for(spec, **kwargs)


def test_adapter_definition_fetch_is_bounded_and_uses_top_50(monkeypatch):
    row = (
        493,
        200,
        catalog.MENU_GUI,
        20,
        True,
        "Cosecha",
        285,
        "TFrmCosecha",
        "<DataRoot/>",
    )
    connection, calls = install_report_pyodbc(monkeypatch, rows=[row])

    nodes = SqlCatalog("DRIVER={x};SERVER=s").form_definition_bounded(285)

    assert len(nodes) == 1
    assert nodes[0].guinode == 493
    assert nodes[0].guiitem == 285
    cursor = connection.cursor_instance
    assert cursor.fetchall_called is False
    assert cursor.fetch_sizes == [51]
    statement, params = cursor.executed[0]
    assert statement.startswith("SELECT TOP (51) ")
    assert "WHERE n.guiitem = ?" in statement
    assert params == [285]
    assert calls[0][1]["readonly"] is True


def test_adapter_execute_approved_report_uses_bounded_cursor_and_timeout(
    monkeypatch,
):
    prepared = adapter_prepared(monkeypatch, lot=5, max_rows=25)
    description = tuple((name,) for name in APPROVED_COLUMNS)
    connection, _calls = install_report_pyodbc(
        monkeypatch, rows=[make_row()], description=description
    )

    result = SqlCatalog("DRIVER={x};SERVER=s").execute_approved_report(
        prepared
    )

    assert prepared.spec.query_timeout_seconds == 25
    assert connection.timeout == 25
    assert connection.kwargs["readonly"] is True
    cursor = connection.cursor_instance
    assert cursor.fetchall_called is False
    assert cursor.fetch_sizes == [26]
    statement, params = cursor.executed[0]
    assert statement == prepared.sql
    assert params == list(prepared.params)
    assert result.columns == APPROVED_COLUMNS
    assert result.returned_count == 1


def test_adapter_maps_schema_mismatch_to_report_runner_error(monkeypatch):
    prepared = adapter_prepared(monkeypatch, lot=5)
    connection, _calls = install_report_pyodbc(
        monkeypatch, rows=(), description=(("unexpected",),)
    )

    with pytest.raises(report_runner.ReportRunnerError) as caught:
        SqlCatalog("DRIVER={x};SERVER=s").execute_approved_report(prepared)

    assert caught.value.code == "schema_mismatch"
    assert connection.cursor_instance.fetch_sizes == []
    assert RUN_SQL not in str(caught.value)


def test_adapter_redacts_driver_failures_and_connect_errors(monkeypatch):
    prepared = adapter_prepared(monkeypatch, lot=5)
    secret = "SELECT secret FROM dbo.x password=hunter2 server=prod-sql"
    install_report_pyodbc(
        monkeypatch, description=(("a",),), execute_error=secret
    )

    with pytest.raises(CatalogUnavailable) as caught:
        SqlCatalog("DRIVER={x};SERVER=s").execute_approved_report(prepared)
    assert "SELECT" not in str(caught.value)
    assert "hunter2" not in str(caught.value)
    assert "prod-sql" not in str(caught.value)

    install_report_pyodbc(monkeypatch, connect_error=secret)
    with pytest.raises(CatalogUnavailable) as caught:
        SqlCatalog("DRIVER={x};SERVER=s").execute_approved_report(prepared)
    assert "SELECT" not in str(caught.value)
    assert "hunter2" not in str(caught.value)
    assert "prod-sql" not in str(caught.value)


# --- Server tool, demo refusal, and cosecha_run independence ---


class ReportSource:
    is_demo = False

    def __init__(self, payload=None, result=None, execute_error=None):
        self.form_calls = []
        self.execute_calls = []
        self.readonly_calls = []
        self.payload = synthetic_payload() if payload is None else payload
        self.result = (
            make_result(rows=[make_row()]) if result is None else result
        )
        self.execute_error = execute_error

    def menu(self):
        raise AssertionError("report_run must not read the menu")

    def form(self, guiitem):
        self.form_calls.append(guiitem)
        return (definition_node(self.payload),)

    def form_definition_bounded(self, guiitem):
        return self.form(guiitem)

    def execute_approved_report(self, prepared):
        self.execute_calls.append(prepared)
        if self.execute_error is not None:
            raise self.execute_error
        return self.result

    def execute_readonly(self, statement, params=(), *, max_rows=100):
        self.readonly_calls.append((statement, params, max_rows))
        return QueryResult(
            columns=("lot", "Fecha"),
            rows=({"lot": 77, "Fecha": "2026-11-24T01:30:00"},),
            truncated=False,
        )


def server_call(source, name, arguments):
    result = asyncio.run(build_server(source).call_tool(name, arguments))
    return json.loads(result.content[0].text)


def test_server_report_run_gates_before_any_source_read(monkeypatch):
    approved(monkeypatch)
    source = ReportSource()
    monkeypatch.delenv("INNOVA_REPORT_RUN", raising=False)
    monkeypatch.setenv("INNOVA_COSECHA_RUN", "1")

    disabled = server_call(source, "report_run", {"guiitem": 285, "lot": 5})
    assert disabled["error"] == "execution_disabled"
    assert "INNOVA_REPORT_RUN=1" in disabled["detail"]
    assert source.form_calls == []
    assert source.execute_calls == []

    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    unapproved = server_call(source, "report_run", {"guiitem": 499, "lot": 5})
    assert unapproved["error"] == "unapproved_report"
    assert source.form_calls == []
    assert source.execute_calls == []

    invalid = server_call(source, "report_run", {"guiitem": 285, "lot": True})
    assert invalid["error"] == "invalid_request"
    assert source.form_calls == []
    assert source.execute_calls == []

    invalid_limit = server_call(
        source, "report_run", {"guiitem": 285, "lot": 5, "max_rows": 501}
    )
    assert invalid_limit["error"] == "invalid_request"
    assert source.form_calls == []
    assert source.execute_calls == []


def test_server_report_run_executes_approved_variant_and_returns_safe_view(
    monkeypatch,
):
    approved(monkeypatch)
    source = ReportSource()
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    monkeypatch.delenv("INNOVA_COSECHA_RUN", raising=False)

    payload = server_call(
        source,
        "report_run",
        {
            "guiitem": 285,
            "start": "2026-11-24T01:00",
            "end": "2026-11-24T02:00",
            "lot": 77,
            "max_rows": 25,
        },
    )

    assert source.form_calls == [285]
    assert len(source.execute_calls) == 1
    prepared = source.execute_calls[0]
    definition = cosecha.resolve_verified_definition((definition_node(),))
    expected = cosecha.prepare_verified_query(
        definition,
        cosecha.parse_query_request(
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
            lot=77,
            max_rows=25,
        ),
    )
    assert prepared.sql == expected.sql
    assert prepared.params == expected.params
    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["guiitem"] == 285
    assert payload["variant_id"] == "cosecha_verified_template_v1"
    assert payload["sql_sha256"] == RUN_SHA
    assert payload["applied_filters"] == {
        "start": "2026-11-24T01:00:00",
        "end": "2026-11-24T02:00:00",
        "lot": 77,
        "timezone": "server_local",
    }
    assert payload["rows"][0]["lot"] == 77
    assert payload["returned_count"] == 1
    assert payload["truncated"] is False
    assert payload["truncation_reason"] is None
    assert payload["elapsed_ms"] >= 0
    assert payload["graph_refs"] == ["kg:form:285"]
    assert payload["warnings"] == [EXPECTED_WARNING]
    blob = json.dumps(payload)
    assert RUN_SQL not in blob
    assert "SELECT" not in blob


def test_server_report_run_reports_definition_drift_and_schema_mismatch(
    monkeypatch,
):
    approved(monkeypatch)
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    drifted = ReportSource(payload=synthetic_payload(sql=RUN_SQL + " AND 1=1"))
    drift = server_call(drifted, "report_run", {"guiitem": 285, "lot": 5})
    assert drift["error"] == "definition_drift"
    assert "SELECT" not in json.dumps(drift)
    assert drifted.execute_calls == []

    bad_schema = ReportSource(result=make_result(columns=("unexpected",)))
    mismatch = server_call(bad_schema, "report_run", {"guiitem": 285, "lot": 5})
    assert mismatch["error"] == "schema_mismatch"
    assert "SELECT" not in json.dumps(mismatch)


def test_server_report_run_maps_catalog_unavailable_safely(monkeypatch):
    approved(monkeypatch)
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    source = ReportSource(
        execute_error=CatalogUnavailable(
            "Innova report query failed (execution_failed)"
        )
    )

    payload = server_call(source, "report_run", {"guiitem": 285, "lot": 5})

    assert payload == {
        "error": "catalog_unavailable",
        "detail": (
            "Approved report execution failed against the historical catalog"
        ),
    }


def test_server_cosecha_run_remains_independent_when_report_run_is_unset(
    monkeypatch,
):
    approved(monkeypatch)
    source = ReportSource()
    monkeypatch.delenv("INNOVA_REPORT_RUN", raising=False)
    monkeypatch.setenv("INNOVA_COSECHA_RUN", "1")

    cosecha_payload = server_call(source, "cosecha_run", {"lot": 5})
    assert "guiitem" in cosecha_payload
    assert len(source.readonly_calls) == 1
    assert source.execute_calls == []

    disabled = server_call(source, "report_run", {"guiitem": 285, "lot": 5})
    assert disabled["error"] == "execution_disabled"
    assert len(source.readonly_calls) == 1
    assert source.execute_calls == []


def test_demo_report_run_refuses_execution_cleanly(monkeypatch):
    monkeypatch.delenv("INNOVA_REPORT_RUN", raising=False)
    disabled = server_call(
        DemoCatalog(), "report_run", {"guiitem": 285, "lot": 5}
    )
    assert disabled["error"] == "execution_disabled"
    assert "INNOVA_REPORT_RUN=1" in disabled["detail"]

    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    refused = server_call(
        DemoCatalog(), "report_run", {"guiitem": 285, "lot": 5}
    )
    assert refused == {
        "error": "catalog_unavailable",
        "detail": "report_run is disabled in demo mode",
    }

    with pytest.raises(CatalogUnavailable) as caught:
        DemoCatalog().execute_approved_report(None)
    assert str(caught.value) == "report_run is disabled in demo mode"


@pytest.mark.parametrize(
    "arguments",
    [
        {"guiitem": "285", "lot": 5},
        {"guiitem": 285.0, "lot": 5},
        {"guiitem": 285, "lot": "77"},
        {"guiitem": 285, "lot": 5, "max_rows": "1"},
        {"guiitem": 285, "lot": 5, "variant_id": "null"},
        {
            "guiitem": 285,
            "start": "2026-11-24T01:00",
            "end": "2026-11-24T02:00",
            "lot": "null",
        },
        {"guiitem": 285, "lot": 5, "extra_params": {"x": 1}},
        {"guiitem": 285, "lot": 5, "sql": "SELECT 1"},
    ],
)
def test_mcp_report_run_rejects_coerced_and_unexpected_arguments_before_reads(
    monkeypatch, arguments
):
    approved(monkeypatch)
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    source = ReportSource()
    raw = asyncio.run(build_server(source).call_tool("report_run", arguments))
    payload = json.loads(raw.content[0].text)
    assert payload["error"] in {"invalid_request", "unapproved_report"}
    assert source.form_calls == []
    assert source.execute_calls == []


def test_mcp_report_run_redacts_validation_and_catalog_errors(monkeypatch):
    approved(monkeypatch)
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    source = ReportSource()
    raw = asyncio.run(
        build_server(source).call_tool(
            "report_run", {"guiitem": 285, "lot": "SELECT MARKER"}
        )
    )
    text = raw.content[0].text
    assert "SELECT MARKER" not in text
    assert "input_value" not in text
    payload = json.loads(text)
    assert payload["error"] == "invalid_request"
    assert source.form_calls == []
    assert source.execute_calls == []

    secret_source = ReportSource(
        execute_error=CatalogUnavailable("secret server=prod-sql password=x")
    )
    raw_err = asyncio.run(
        build_server(secret_source).call_tool(
            "report_run", {"guiitem": 285, "lot": 5}
        )
    )
    err_text = raw_err.content[0].text
    for forbidden in ("prod-sql", "password", "secret"):
        assert forbidden not in err_text.lower()
    assert json.loads(err_text)["error"] == "catalog_unavailable"


def test_form_definition_bounded_rejects_overflow_and_server_forbids_unbounded_fallback(
    monkeypatch,
):
    row = (1, None, 1, 1, True, "Cosecha", 285, "StdReport", synthetic_payload())
    overflow_rows = [row] * 50 + [
        (51, None, 1, 51, True, "Conflict", 285, "StdReport", "<Sql>SELECT 9</Sql>")
    ]

    class OverflowCursor:
        def execute(self, statement, params=()):
            self.statement = statement
            self.params = params

        def fetchmany(self, size):
            return overflow_rows[:size]

        def fetchall(self):
            raise AssertionError("fetchall forbidden")

    class OverflowConn:
        def __init__(self):
            self.timeout = 0
            self.cursor_obj = OverflowCursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return self.cursor_obj

    fake_conn = OverflowConn()
    monkeypatch.setitem(
        __import__("sys").modules,
        "pyodbc",
        type("FakePyodbc", (), {"connect": lambda *a, **kw: fake_conn, "Error": RuntimeError}),
    )
    with pytest.raises(report_runner.ReportRunnerError) as caught:
        SqlCatalog("DRIVER={x};SERVER=s").form_definition_bounded(285)
    assert caught.value.code == "definition_drift"
    assert "TOP (51)" in fake_conn.cursor_obj.statement

    class UnboundedOnlySource:
        is_demo = False

        def __init__(self):
            self.form_calls = []

        def form(self, guiitem):
            self.form_calls.append(guiitem)
            return (definition_node(synthetic_payload()),)

        def execute_approved_report(self, prepared):
            raise AssertionError("must not execute without bounded definition")

    approved(monkeypatch)
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    unbounded = UnboundedOnlySource()
    res = server_call(unbounded, "report_run", {"guiitem": 285, "lot": 5})
    assert res["error"] == "catalog_unavailable"
    assert unbounded.form_calls == []


def test_impossible_payload_budget_is_rejected_before_execution(monkeypatch):
    spec = replace(
        report_runner.APPROVED_EXECUTION_SPECS[285],
        max_payload_bytes=10,
    )
    monkeypatch.setitem(report_runner.APPROVED_EXECUTION_SPECS, 285, spec) if isinstance(report_runner.APPROVED_EXECUTION_SPECS, dict) else monkeypatch.setattr(
        report_runner, "APPROVED_EXECUTION_SPECS", {285: spec}
    )
    monkeypatch.setenv("INNOVA_REPORT_RUN", "1")
    source = ReportSource()
    res = server_call(source, "report_run", {"guiitem": 285, "lot": 5})
    assert res["error"] == "invalid_request"
    assert source.form_calls == []
    assert source.execute_calls == []

