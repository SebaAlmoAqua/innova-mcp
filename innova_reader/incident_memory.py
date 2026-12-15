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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

HUMAN_DECISION = "human"
_DECISION_STATUSES = ("confirmed", "rejected")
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
        self.path = Path(raw)
        self._connection = sqlite3.connect(str(self.path))
        self._connection.row_factory = sqlite3.Row
        self._closed = False
        try:
            with self._connection:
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
        with self._connection:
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

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True

    def __enter__(self) -> "IncidentMemory":
        self._require_open()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
