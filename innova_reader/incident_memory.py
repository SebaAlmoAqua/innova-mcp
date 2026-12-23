"""Local append-only SQLite memory for confirmed scale incident cases.

Standalone by design: opening a store requires an explicit local file path and
nothing is persisted until a caller records a pending revision or human decision.
Only structured codes and opaque evidence references are accepted; raw logs and
free text are rejected.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HUMAN_DECISION = "human"
INCIDENT_MEMORY_DB_ENV = "INNOVA_INCIDENT_MEMORY_DB"
INCIDENT_MEMORY_WRITE_ENV = "INNOVA_INCIDENT_MEMORY_WRITE"
DEFAULT_SEARCH_LIMIT = 50
MAX_SEARCH_LIMIT = 200
INCIDENT_MEMORY_WARNING = (
    "Prior incident memory is historical precedent only and never proves the "
    "root cause of a current incident; only human-confirmed latest revisions "
    "are listed as solutions."
)
_TRUTHY = {"1", "true", "yes", "on"}
_DECISION_STATUSES = ("confirmed", "rejected")
_RECORD_STATUSES = ("pending", "confirmed", "rejected")
_MAX_CODE_LENGTH = 40
_CODE_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_EVIDENCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_CASE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_COLUMNS = (
    "case_id, revision, status, component, operation, error_code, evidence_ref, "
    "cause_code, resolution_code, decided_by, recorded_at"
)
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS incident_case_revisions (
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    status TEXT NOT NULL CHECK (status IN ('pending', 'confirmed', 'rejected')),
    component TEXT NOT NULL,
    operation TEXT NOT NULL,
    error_code TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    cause_code TEXT,
    resolution_code TEXT,
    decided_by TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (case_id, revision),
    CHECK (
        (status = 'pending'
            AND cause_code IS NULL
            AND resolution_code IS NULL
            AND decided_by IS NULL)
        OR
        (status IN ('confirmed', 'rejected')
            AND cause_code IS NOT NULL
            AND resolution_code IS NOT NULL
            AND decided_by = 'human')
    )
);
CREATE TRIGGER IF NOT EXISTS incident_case_revisions_no_update
BEFORE UPDATE ON incident_case_revisions
BEGIN
    SELECT RAISE(ABORT, 'incident revisions are append-only');
END;
CREATE TRIGGER IF NOT EXISTS incident_case_revisions_no_delete
BEFORE DELETE ON incident_case_revisions
BEGIN
    SELECT RAISE(ABORT, 'incident revisions are append-only');
END;
CREATE TRIGGER IF NOT EXISTS incident_case_revisions_no_replace
BEFORE INSERT ON incident_case_revisions
WHEN EXISTS (
    SELECT 1 FROM incident_case_revisions
    WHERE case_id = NEW.case_id AND revision = NEW.revision
)
BEGIN
    SELECT RAISE(ABORT, 'incident revisions are append-only');
END;
"""


class IncidentMemoryError(Exception):
    """Base error for local incident memory operations."""


class IncidentMemoryValidationError(IncidentMemoryError, ValueError):
    """Raised when a structured incident input is invalid."""


def _normalize_code(field: str, value: object) -> str:
    if not isinstance(value, str):
        raise IncidentMemoryValidationError(f"{field} must be a string code")
    normalized = re.sub(r"_+", "_", value.strip().lower().replace("-", "_"))
    normalized = normalized.strip("_")
    if (
        not normalized
        or len(normalized) > _MAX_CODE_LENGTH
        or not _CODE_RE.fullmatch(normalized)
    ):
        raise IncidentMemoryValidationError(
            f"{field} must be a normalized structured code"
        )
    return normalized


def _validate_case_id(value: object) -> str:
    if not isinstance(value, str):
        raise IncidentMemoryValidationError("case_id must be a string identifier")
    case_id = value.strip()
    if not case_id or not _CASE_ID_RE.fullmatch(case_id):
        raise IncidentMemoryValidationError("case_id must be a bounded identifier")
    return case_id


def _validate_evidence_ref(value: object) -> str:
    if not isinstance(value, str):
        raise IncidentMemoryValidationError("evidence_ref must be a string reference")
    reference = value.strip()
    if not reference or not _EVIDENCE_RE.fullmatch(reference):
        raise IncidentMemoryValidationError(
            "evidence_ref must be an opaque reference token"
        )
    return reference


def _validate_signature(value: object) -> SymptomSignature:
    if not isinstance(value, SymptomSignature):
        raise IncidentMemoryValidationError("signature must be a SymptomSignature")
    return value


def _validate_local_path(path: object) -> Path:
    if not isinstance(path, (str, os.PathLike)):
        raise IncidentMemoryValidationError(
            "path must be an explicit local file path"
        )
    raw = os.fspath(path)
    if not isinstance(raw, str):
        raise IncidentMemoryValidationError(
            "path must be an explicit local file path"
        )
    raw = raw.strip()
    lowered = raw.lower()
    if not raw or lowered == ":memory:" or lowered.startswith("file:"):
        raise IncidentMemoryValidationError(
            "path must be an explicit local file path"
        )
    return Path(raw)


def incident_memory_db_path(
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    env = os.environ if environ is None else environ
    raw = env.get(INCIDENT_MEMORY_DB_ENV)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise IncidentMemoryValidationError(
            "path must be an explicit local file path"
        )
    if not raw.strip():
        return None
    return _validate_local_path(raw)


def incident_memory_write_allowed(
    environ: Mapping[str, str] | None = None,
) -> bool:
    env = os.environ if environ is None else environ
    flag = env.get(INCIDENT_MEMORY_WRITE_ENV)
    if not isinstance(flag, str) or flag.strip().lower() not in _TRUTHY:
        return False
    try:
        return incident_memory_db_path(env) is not None
    except IncidentMemoryValidationError:
        return False


@dataclass(frozen=True)
class SymptomSignature:
    component: str
    operation: str
    error_code: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "component", _normalize_code("component", self.component)
        )
        object.__setattr__(
            self, "operation", _normalize_code("operation", self.operation)
        )
        object.__setattr__(
            self, "error_code", _normalize_code("error_code", self.error_code)
        )


@dataclass(frozen=True)
class CaseRevision:
    case_id: str
    revision: int
    status: str
    signature: SymptomSignature
    evidence_ref: str
    cause_code: str | None = None
    resolution_code: str | None = None
    decided_by: str | None = None
    recorded_at: str = ""


@dataclass(frozen=True)
class IncidentSearchRequest:
    case_id: str | None = None
    component: str | None = None
    operation: str | None = None
    error_code: str | None = None
    include_history: bool = False
    max_rows: int = DEFAULT_SEARCH_LIMIT


@dataclass(frozen=True)
class IncidentRecordRequest:
    case_id: str
    signature: SymptomSignature
    evidence_ref: str
    status: str = "pending"
    cause_code: str | None = None
    resolution_code: str | None = None
    decided_by: str | None = None


def revision_to_dict(revision: CaseRevision) -> dict[str, Any]:
    return {
        "case_id": revision.case_id,
        "revision": revision.revision,
        "status": revision.status,
        "component": revision.signature.component,
        "operation": revision.signature.operation,
        "error_code": revision.signature.error_code,
        "evidence_ref": revision.evidence_ref,
        "cause_code": revision.cause_code,
        "resolution_code": revision.resolution_code,
        "decided_by": revision.decided_by,
        "recorded_at": revision.recorded_at,
    }


def _validate_limit(value: object, field: str = "limit") -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_SEARCH_LIMIT
    ):
        raise IncidentMemoryValidationError(
            f"{field} must be an integer between 1 and {MAX_SEARCH_LIMIT}"
        )
    return value


def parse_search_request(
    *,
    case_id: object = None,
    component: object = None,
    operation: object = None,
    error_code: object = None,
    include_history: object = False,
    max_rows: object = DEFAULT_SEARCH_LIMIT,
) -> IncidentSearchRequest:
    if not isinstance(include_history, bool):
        raise IncidentMemoryValidationError("include_history must be a boolean")
    validated_case = None if case_id is None else _validate_case_id(case_id)
    if include_history and validated_case is None:
        raise IncidentMemoryValidationError("include_history requires case_id")
    return IncidentSearchRequest(
        case_id=validated_case,
        component=(
            None if component is None else _normalize_code("component", component)
        ),
        operation=(
            None if operation is None else _normalize_code("operation", operation)
        ),
        error_code=(
            None
            if error_code is None
            else _normalize_code("error_code", error_code)
        ),
        include_history=include_history,
        max_rows=_validate_limit(max_rows, "max_rows"),
    )


def parse_record_request(
    *,
    case_id: object,
    component: object,
    operation: object,
    error_code: object,
    evidence_ref: object,
    status: object = "pending",
    cause_code: object = None,
    resolution_code: object = None,
    decided_by: object = None,
) -> IncidentRecordRequest:
    validated_case = _validate_case_id(case_id)
    signature = SymptomSignature(component, operation, error_code)
    validated_evidence = _validate_evidence_ref(evidence_ref)
    if not isinstance(status, str) or status not in _RECORD_STATUSES:
        raise IncidentMemoryValidationError(
            "status must be 'pending', 'confirmed' or 'rejected'"
        )
    if status == "pending":
        if any(
            value is not None
            for value in (cause_code, resolution_code, decided_by)
        ):
            raise IncidentMemoryValidationError(
                "pending records cannot include cause_code, resolution_code "
                "or decided_by"
            )
        return IncidentRecordRequest(
            case_id=validated_case,
            signature=signature,
            evidence_ref=validated_evidence,
        )
    if not isinstance(decided_by, str) or decided_by != HUMAN_DECISION:
        raise IncidentMemoryValidationError(
            "confirmed or rejected decision requires human decision"
        )
    return IncidentRecordRequest(
        case_id=validated_case,
        signature=signature,
        evidence_ref=validated_evidence,
        status=status,
        cause_code=_normalize_code("cause_code", cause_code),
        resolution_code=_normalize_code("resolution_code", resolution_code),
        decided_by=decided_by,
    )


def _row_to_revision(row: sqlite3.Row) -> CaseRevision:
    return CaseRevision(
        case_id=row["case_id"],
        revision=row["revision"],
        status=row["status"],
        signature=SymptomSignature(
            row["component"], row["operation"], row["error_code"]
        ),
        evidence_ref=row["evidence_ref"],
        cause_code=row["cause_code"],
        resolution_code=row["resolution_code"],
        decided_by=row["decided_by"],
        recorded_at=row["recorded_at"],
    )


class IncidentMemory:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = _validate_local_path(path)
        self._connection = sqlite3.connect(
            str(self.path), isolation_level=None, timeout=5.0
        )
        self._connection.row_factory = sqlite3.Row
        self._closed = False
        try:
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.execute("PRAGMA journal_mode = DELETE")
            self._connection.execute("PRAGMA synchronous = FULL")
            self._connection.executescript(_SCHEMA_SQL)
        except Exception:
            self._connection.close()
            self._closed = True
            raise

    def _require_open(self) -> None:
        if self._closed:
            raise IncidentMemoryError("incident memory is closed")

    def _append(
        self,
        case_id: str,
        status: str,
        signature: SymptomSignature,
        evidence_ref: str,
        cause_code: str | None,
        resolution_code: str | None,
        decided_by: str | None,
    ) -> CaseRevision:
        recorded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            row = self._connection.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 AS next_revision "
                "FROM incident_case_revisions WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            revision = int(row["next_revision"])
            self._connection.execute(
                "INSERT INTO incident_case_revisions ("
                + _COLUMNS
                + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    case_id,
                    revision,
                    status,
                    signature.component,
                    signature.operation,
                    signature.error_code,
                    evidence_ref,
                    cause_code,
                    resolution_code,
                    decided_by,
                    recorded_at,
                ),
            )
            self._connection.execute("COMMIT")
        except BaseException:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")
            raise
        return CaseRevision(
            case_id=case_id,
            revision=revision,
            status=status,
            signature=signature,
            evidence_ref=evidence_ref,
            cause_code=cause_code,
            resolution_code=resolution_code,
            decided_by=decided_by,
            recorded_at=recorded_at,
        )

    def record_pending(
        self, case_id: str, signature: SymptomSignature, evidence_ref: str
    ) -> CaseRevision:
        self._require_open()
        validated_case_id = _validate_case_id(case_id)
        validated_signature = _validate_signature(signature)
        validated_evidence = _validate_evidence_ref(evidence_ref)
        return self._append(
            validated_case_id,
            "pending",
            validated_signature,
            validated_evidence,
            None,
            None,
            None,
        )

    def record_decision(
        self,
        case_id: str,
        signature: SymptomSignature,
        evidence_ref: str,
        *,
        status: str,
        cause_code: str,
        resolution_code: str,
        decided_by: str,
    ) -> CaseRevision:
        self._require_open()
        validated_case_id = _validate_case_id(case_id)
        validated_signature = _validate_signature(signature)
        validated_evidence = _validate_evidence_ref(evidence_ref)
        if not isinstance(status, str) or status not in _DECISION_STATUSES:
            raise IncidentMemoryValidationError(
                "status must be 'confirmed' or 'rejected'"
            )
        if not isinstance(decided_by, str) or decided_by != HUMAN_DECISION:
            raise IncidentMemoryValidationError(
                "confirmed or rejected decision requires human decision"
            )
        validated_cause = _normalize_code("cause_code", cause_code)
        validated_resolution = _normalize_code("resolution_code", resolution_code)
        return self._append(
            validated_case_id,
            status,
            validated_signature,
            validated_evidence,
            validated_cause,
            validated_resolution,
            decided_by,
        )

    def get_history(self, case_id: str) -> tuple[CaseRevision, ...]:
        self._require_open()
        validated_case_id = _validate_case_id(case_id)
        rows = self._connection.execute(
            f"SELECT {_COLUMNS} FROM incident_case_revisions "
            "WHERE case_id = ? ORDER BY revision ASC",
            (validated_case_id,),
        ).fetchall()
        return tuple(_row_to_revision(row) for row in rows)

    def get_latest_confirmed(self, case_id: str) -> CaseRevision | None:
        self._require_open()
        validated_case_id = _validate_case_id(case_id)
        row = self._connection.execute(
            f"SELECT {_COLUMNS} FROM incident_case_revisions "
            "WHERE case_id = ? AND status = 'confirmed' AND revision = ("
            "SELECT MAX(revision) FROM incident_case_revisions WHERE case_id = ?"
            ")",
            (validated_case_id, validated_case_id),
        ).fetchone()
        return None if row is None else _row_to_revision(row)

    def list_confirmed(self) -> tuple[CaseRevision, ...]:
        self._require_open()
        rows = self._connection.execute(
            f"SELECT {_COLUMNS} FROM incident_case_revisions r "
            "WHERE r.status = 'confirmed' AND r.revision = ("
            "SELECT MAX(m.revision) FROM incident_case_revisions m "
            "WHERE m.case_id = r.case_id"
            ") ORDER BY r.case_id ASC"
        ).fetchall()
        return tuple(_row_to_revision(row) for row in rows)

    def search_confirmed(
        self,
        *,
        component: str | None = None,
        operation: str | None = None,
        error_code: str | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> tuple[tuple[CaseRevision, ...], bool]:
        self._require_open()
        component_code = (
            None if component is None else _normalize_code("component", component)
        )
        operation_code = (
            None if operation is None else _normalize_code("operation", operation)
        )
        error_code_value = (
            None
            if error_code is None
            else _normalize_code("error_code", error_code)
        )
        validated_limit = _validate_limit(limit)
        matched: list[CaseRevision] = []
        for revision in self.list_confirmed():
            signature = revision.signature
            if (
                component_code is not None
                and signature.component != component_code
            ):
                continue
            if (
                operation_code is not None
                and signature.operation != operation_code
            ):
                continue
            if (
                error_code_value is not None
                and signature.error_code != error_code_value
            ):
                continue
            matched.append(revision)
        return tuple(matched[:validated_limit]), len(matched) > validated_limit

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True

    def __enter__(self) -> "IncidentMemory":
        self._require_open()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


def _empty_search_result() -> dict[str, Any]:
    return {
        "status": "no_matching_evidence",
        "items": [],
        "history": [],
        "truncated": False,
    }


def _revision_matches(
    revision: CaseRevision, request: IncidentSearchRequest
) -> bool:
    signature = revision.signature
    if request.component is not None and signature.component != request.component:
        return False
    if request.operation is not None and signature.operation != request.operation:
        return False
    if request.error_code is not None and signature.error_code != request.error_code:
        return False
    return True


def search_revisions(
    revisions: Sequence[CaseRevision], request: IncidentSearchRequest
) -> dict[str, Any]:
    by_case: dict[str, list[CaseRevision]] = {}
    for revision in revisions:
        by_case.setdefault(revision.case_id, []).append(revision)
    for revisions_for_case in by_case.values():
        revisions_for_case.sort(key=lambda item: item.revision)

    if request.case_id is not None:
        case_history = by_case.get(request.case_id, [])
        latest_confirmed = None
        if case_history and case_history[-1].status == "confirmed":
            latest_confirmed = case_history[-1]
        items = [
            latest_confirmed
        ] if latest_confirmed is not None and _revision_matches(
            latest_confirmed, request
        ) else []
        history = list(case_history) if request.include_history else []
        return {
            "status": (
                "ok" if items or history else "no_matching_evidence"
            ),
            "items": [revision_to_dict(item) for item in items],
            "history": [revision_to_dict(item) for item in history],
            "truncated": False,
        }

    matched: list[CaseRevision] = []
    for case_history in by_case.values():
        if not case_history or case_history[-1].status != "confirmed":
            continue
        latest = case_history[-1]
        if _revision_matches(latest, request):
            matched.append(latest)
    matched.sort(key=lambda item: item.case_id)
    truncated = len(matched) > request.max_rows
    visible = matched[: request.max_rows]
    return {
        "status": (
            "truncated"
            if truncated
            else ("ok" if visible else "no_matching_evidence")
        ),
        "items": [revision_to_dict(item) for item in visible],
        "history": [],
        "truncated": truncated,
    }


def search_store_readonly(
    db_path: Path, request: IncidentSearchRequest
) -> dict[str, Any]:
    if not db_path.exists():
        return _empty_search_result()
    if not db_path.is_file():
        raise IncidentMemoryError("incident memory path must be a regular file")
    uri = db_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.row_factory = sqlite3.Row
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = "
            "'incident_case_revisions'"
        ).fetchone()
        if table is None:
            return _empty_search_result()
        rows = connection.execute(
            f"SELECT {_COLUMNS} FROM incident_case_revisions "
            "ORDER BY case_id ASC, revision ASC"
        ).fetchall()
    finally:
        connection.close()
    return search_revisions(tuple(_row_to_revision(row) for row in rows), request)
