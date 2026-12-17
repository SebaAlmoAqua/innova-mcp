"""Pure policy, approval registry and safe view for guarded report execution.

This module owns the four independent safety gates around approved historical
report variants. It performs no SQL, ODBC or filesystem I/O. Execution is
delegated to the adapter after the environment opt-in, approval registry,
definition integrity and workload bounds are verified, and every error detail
is redacted so SQL text, parameters and driver diagnostics never leak.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from . import cosecha
from .bounded_sql import BoundedQueryResult, serialize_safe_cell
from .catalog import Node

REPORT_RUN_ENV = "INNOVA_REPORT_RUN"
DEFAULT_MAX_ROWS = 100
MAX_ROWS_LIMIT = 500
DEFAULT_MAX_PAYLOAD_BYTES = 128 * 1024
MIN_REPORT_PAYLOAD_BYTES = 512
DEFAULT_REPORT_TIMEOUT_SECONDS = 10
REPORT_RUN_WARNING = (
    "Read-only guarded execution of an individually approved report variant "
    "against the historical replica; not a transactional snapshot and never "
    "authorizes arbitrary SQL."
)

_TRUTHY = {"1", "true", "yes", "on"}
_ERROR_CODES = frozenset(
    {
        "execution_disabled",
        "unapproved_report",
        "invalid_request",
        "definition_drift",
        "schema_mismatch",
        "execution_failed",
    }
)
_APPROVED_COSECHA_OUTPUT_COLUMNS = (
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


class ReportRunnerError(ValueError):
    """Typed rejection that never carries SQL, parameters or driver details."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code if code in _ERROR_CODES else "execution_failed"
        super().__init__(detail)


@dataclass(frozen=True)
class ApprovedExecutionSpec:
    """Pinned approval metadata for one executable report variant."""

    guiitem: int
    variant_id: str
    approved_source_sha256: str
    expected_filters: tuple[tuple[str, str, str], ...]
    approved_output_columns: tuple[str, ...]
    approved_source_tables: tuple[str, ...]
    workload_class: str
    max_window_days: int
    requires_selective_predicate: bool
    allow_lot_without_window: bool
    max_rows_ceiling: int
    query_timeout_seconds: int
    max_payload_bytes: int


# ponytail: one executable variant (guiitem 285); add generic dispatch machinery
# only when a second independently approved report requires it.
APPROVED_EXECUTION_SPECS: Mapping[int, ApprovedExecutionSpec] = {
    285: ApprovedExecutionSpec(
        guiitem=285,
        variant_id="cosecha_verified_template_v1",
        approved_source_sha256=cosecha.COSECHA_SQL_SHA256,
        expected_filters=tuple(cosecha._EXPECTED_FILTERS),
        approved_output_columns=_APPROVED_COSECHA_OUTPUT_COLUMNS,
        approved_source_tables=(
            "base_companies",
            "cuaq_proc_tipolotes",
            "grd_pieceregs",
            "proc_hiretypes",
            "proc_lotinput",
            "proc_lots",
            "proc_materials",
            "proc_matxacts",
            "proc_packs",
            "proc_pol",
            "proc_pos",
            "proc_prperiods",
            "proc_prunits",
            "proc_rmareas",
            "proc_shifts",
            "proc_xactpaths",
        ),
        workload_class="approved_historical_report",
        max_window_days=cosecha.MAX_WINDOW_DAYS,
        requires_selective_predicate=True,
        allow_lot_without_window=True,
        max_rows_ceiling=MAX_ROWS_LIMIT,
        query_timeout_seconds=25,
        max_payload_bytes=DEFAULT_MAX_PAYLOAD_BYTES,
    )
}


@dataclass(frozen=True)
class ReportRunRequest:
    """Validated report execution request bound to one approved variant."""

    guiitem: int
    variant_id: str
    cosecha_request: cosecha.CosechaQueryRequest

    @property
    def start(self) -> datetime | None:
        return self.cosecha_request.start

    @property
    def end(self) -> datetime | None:
        return self.cosecha_request.end

    @property
    def lot(self) -> int | None:
        return self.cosecha_request.lot

    @property
    def max_rows(self) -> int:
        return self.cosecha_request.max_rows


@dataclass(frozen=True)
class PreparedReportRun:
    """Verified statement and parameters ready for one adapter execution."""

    spec: ApprovedExecutionSpec
    sql: str = field(repr=False)
    params: tuple[Any, ...]
    sql_sha256: str
    request: ReportRunRequest
    node_count: int


def report_run_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to guarded report execution."""
    source = os.environ if environ is None else environ
    return (source.get(REPORT_RUN_ENV) or "").strip().lower() in _TRUTHY


def validate_report_run_request(
    *,
    guiitem: object,
    variant_id: object = None,
    start: object = None,
    end: object = None,
    lot: object = None,
    max_rows: object = DEFAULT_MAX_ROWS,
    extra_params: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
    registry: Mapping[int, ApprovedExecutionSpec] | None = None,
) -> ReportRunRequest:
    """Apply Gate 1 (activation/registry) and Gate 3 (workload bounds)."""
    registry_map = APPROVED_EXECUTION_SPECS if registry is None else registry
    if not report_run_allowed(environ):
        raise ReportRunnerError(
            "execution_disabled",
            "Set INNOVA_REPORT_RUN=1 to enable guarded historical report execution.",
        )
    if isinstance(guiitem, bool) or not isinstance(guiitem, int) or guiitem < 1:
        raise ReportRunnerError(
            "invalid_request", "guiitem must be a positive integer"
        )
    spec = registry_map.get(guiitem)
    if spec is None or spec.guiitem != guiitem:
        raise ReportRunnerError(
            "unapproved_report",
            "guiitem is not in the approved report execution registry",
        )
    if (
        isinstance(spec.max_payload_bytes, bool)
        or not isinstance(spec.max_payload_bytes, int)
        or spec.max_payload_bytes < _minimum_spec_payload_bytes(spec)
    ):
        raise ReportRunnerError(
            "invalid_request",
            "approved report payload byte limit is below the minimum supported envelope",
        )
    if variant_id is not None:
        if not isinstance(variant_id, str) or variant_id != spec.variant_id:
            raise ReportRunnerError(
                "unapproved_report",
                "report variant is not approved for execution",
            )
    if extra_params is not None:
        if not isinstance(extra_params, Mapping):
            raise ReportRunnerError(
                "invalid_request", "extra_params must be an empty mapping"
            )
        if len(extra_params) > 0:
            raise ReportRunnerError(
                "invalid_request", "unexpected parameters are not allowed"
            )
    if start is not None and not isinstance(start, str):
        raise ReportRunnerError(
            "invalid_request", "start must be a local ISO datetime string"
        )
    if end is not None and not isinstance(end, str):
        raise ReportRunnerError(
            "invalid_request", "end must be a local ISO datetime string"
        )
    if lot is not None and (
        isinstance(lot, bool) or not isinstance(lot, int) or lot < 1
    ):
        raise ReportRunnerError(
            "invalid_request", "lot must be a positive integer"
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= spec.max_rows_ceiling
        or max_rows > MAX_ROWS_LIMIT
    ):
        raise ReportRunnerError(
            "invalid_request",
            f"max_rows must be an integer between 1 and {spec.max_rows_ceiling}",
        )
    try:
        query_request = cosecha.parse_query_request(
            start=start, end=end, lot=lot, max_rows=max_rows
        )
    except cosecha.CosechaQueryError:
        raise ReportRunnerError(
            "invalid_request", "invalid report filter parameters"
        ) from None
    if spec.requires_selective_predicate and (
        query_request.start is None and query_request.lot is None
    ):
        raise ReportRunnerError(
            "invalid_request", "provide a registration window or a lot"
        )
    if (
        query_request.lot is not None
        and query_request.start is None
        and not spec.allow_lot_without_window
    ):
        raise ReportRunnerError(
            "invalid_request",
            "lot-only requests are not approved for this report variant",
        )
    if (
        query_request.start is not None
        and query_request.end is not None
        and query_request.end - query_request.start
        > timedelta(days=spec.max_window_days)
    ):
        raise ReportRunnerError(
            "invalid_request",
            f"registration window must not exceed {spec.max_window_days} days",
        )
    return ReportRunRequest(
        guiitem=guiitem,
        variant_id=spec.variant_id,
        cosecha_request=query_request,
    )


def prepare_approved_report(
    nodes: Iterable[Node],
    request: ReportRunRequest,
    *,
    registry: Mapping[int, ApprovedExecutionSpec] | None = None,
) -> PreparedReportRun:
    """Apply Gate 2 (definition integrity) and prepare the parameterized query."""
    registry_map = APPROVED_EXECUTION_SPECS if registry is None else registry
    if not isinstance(request, ReportRunRequest):
        raise ReportRunnerError(
            "invalid_request", "request must be a ReportRunRequest"
        )
    spec = registry_map.get(request.guiitem)
    if spec is None or spec.guiitem != request.guiitem:
        raise ReportRunnerError(
            "unapproved_report",
            "guiitem is not in the approved report execution registry",
        )
    if request.variant_id != spec.variant_id:
        raise ReportRunnerError(
            "unapproved_report",
            "report variant is not approved for execution",
        )
    materialized = list(nodes)
    node_count = sum(
        1
        for node in materialized
        if node.xmldata and node.xmldata.strip()
    )
    try:
        definition = cosecha.resolve_verified_definition(materialized)
        if definition.sql_sha256 != spec.approved_source_sha256:
            raise cosecha.CosechaDefinitionError(
                "definition_drift",
                "Report Sql SHA-256 does not match the approved variant",
            )
        observed = tuple(
            (item.param_name, item.table_name, item.column_name)
            for item in definition.filters
        )
        if observed != tuple(spec.expected_filters):
            raise cosecha.CosechaDefinitionError(
                "definition_drift",
                "Report filter mapping does not match the approved variant",
            )
        prepared = cosecha.prepare_verified_query(
            definition, request.cosecha_request
        )
    except (cosecha.CosechaDefinitionError, cosecha.CosechaQueryError) as exc:
        raise ReportRunnerError("definition_drift", str(exc)) from None
    if prepared.sql_sha256 != spec.approved_source_sha256:
        raise ReportRunnerError(
            "definition_drift",
            "Report Sql SHA-256 does not match the approved variant",
        )
    return PreparedReportRun(
        spec=spec,
        sql=prepared.sql,
        params=prepared.params,
        sql_sha256=prepared.sql_sha256,
        request=request,
        node_count=node_count,
    )


def _minimum_spec_payload_bytes(spec: ApprovedExecutionSpec) -> int:
    envelope = {
        "status": "ok",
        "demo": False,
        "guiitem": spec.guiitem,
        "variant_id": spec.variant_id,
        "sql_sha256": spec.approved_source_sha256,
        "policy": {
            "workload_class": spec.workload_class,
            "query_timeout_seconds": spec.query_timeout_seconds,
            "max_rows_ceiling": spec.max_rows_ceiling,
            "max_payload_bytes": max(
                MIN_REPORT_PAYLOAD_BYTES,
                spec.max_payload_bytes
                if isinstance(spec.max_payload_bytes, int)
                and not isinstance(spec.max_payload_bytes, bool)
                else MIN_REPORT_PAYLOAD_BYTES,
            ),
        },
        "applied_filters": {
            "start": None,
            "end": None,
            "lot": None,
            "timezone": "server_local",
        },
        "columns": list(spec.approved_output_columns),
        "rows": [],
        "returned_count": 0,
        "truncated": True,
        "truncation_reason": "byte_limit",
        "elapsed_ms": 0.0,
        "graph_refs": [f"kg:form:{spec.guiitem}"],
        "warnings": [REPORT_RUN_WARNING],
    }
    return max(MIN_REPORT_PAYLOAD_BYTES, _encoded_payload_size(envelope))


def _encoded_payload_size(payload: Mapping[str, Any]) -> int:
    encoded = json.dumps(
        payload,
        indent=2,
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return len(encoded)


def format_report_run_result(
    prepared: PreparedReportRun,
    query_result: BoundedQueryResult,
    *,
    elapsed_ms: float,
    demo: bool = False,
) -> dict[str, Any]:
    """Apply Gate 4 (schema check and MCP byte ceiling) to a query result."""
    if not isinstance(prepared, PreparedReportRun):
        raise ReportRunnerError(
            "invalid_request", "prepared must be a PreparedReportRun"
        )
    if not isinstance(query_result, BoundedQueryResult):
        raise ReportRunnerError(
            "execution_failed", "report query result is invalid"
        )
    spec = prepared.spec
    approved_columns = tuple(spec.approved_output_columns)
    approved_keys = tuple(
        column.strip().lower() if isinstance(column, str) else ""
        for column in approved_columns
    )
    if (
        any(not key for key in approved_keys)
        or len(set(approved_keys)) != len(approved_keys)
    ):
        raise ReportRunnerError(
            "schema_mismatch",
            "approved report schema metadata is invalid",
        )
    observed_keys = tuple(
        column.strip().lower() if isinstance(column, str) else ""
        for column in query_result.columns
    )
    if observed_keys != approved_keys:
        raise ReportRunnerError(
            "schema_mismatch",
            "query columns do not match the approved report schema",
        )

    rows_payload: list[dict[str, Any]] = []
    for row in query_result.rows:
        values = tuple(row)
        if len(values) != len(approved_columns):
            raise ReportRunnerError(
                "schema_mismatch",
                "query row width does not match the approved report schema",
            )
        rows_payload.append(
            {
                column: serialize_safe_cell(value)
                for column, value in zip(approved_columns, values)
            }
        )

    request = prepared.request
    payload: dict[str, Any] = {
        "status": "ok",
        "demo": bool(demo),
        "guiitem": spec.guiitem,
        "variant_id": spec.variant_id,
        "sql_sha256": prepared.sql_sha256,
        "policy": {
            "workload_class": spec.workload_class,
            "query_timeout_seconds": spec.query_timeout_seconds,
            "max_rows_ceiling": spec.max_rows_ceiling,
            "max_payload_bytes": spec.max_payload_bytes,
        },
        "applied_filters": {
            "start": (
                request.start.isoformat()
                if request.start is not None
                else None
            ),
            "end": (
                request.end.isoformat() if request.end is not None else None
            ),
            "lot": request.lot,
            "timezone": "server_local",
        },
        "columns": list(approved_columns),
        "rows": rows_payload,
        "returned_count": len(rows_payload),
        "truncated": bool(query_result.truncated),
        "truncation_reason": query_result.truncation_reason,
        "elapsed_ms": float(elapsed_ms),
        "graph_refs": [f"kg:form:{spec.guiitem}"],
        "warnings": [REPORT_RUN_WARNING],
    }

    if _encoded_payload_size(payload) > spec.max_payload_bytes:
        marked = False
        # ponytail: trim tail rows monotonically; add cursor pagination only
        # when an approved report needs deterministic continuation pages.
        while (
            payload["rows"]
            and _encoded_payload_size(payload) > spec.max_payload_bytes
        ):
            payload["rows"].pop()
            payload["returned_count"] = len(payload["rows"])
            if not marked:
                payload["truncated"] = True
                payload["truncation_reason"] = "byte_limit"
                marked = True
        if _encoded_payload_size(payload) > spec.max_payload_bytes:
            raise ReportRunnerError(
                "execution_failed",
                "response envelope exceeds the approved payload byte limit",
            )
    return payload
