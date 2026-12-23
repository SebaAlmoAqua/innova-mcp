"""Local append-only operational routing playbook.

Stores validated routing hints between operational terms and Innova targets.
Routes are local operational routing hints only: they never prove live Innova
state and never authorize automatic SQL execution. Only structured codes,
opaque references and bounded field identifiers are accepted; raw SQL, logs,
credentials, paths and free text are rejected.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from innova_reader.kg_model import (
    KnowledgeGraphValidationError,
    validate_safe_text,
)

HUMAN_DECISION = "human"
AGENT_DECISION = "agent"
PLAYBOOK_DB_ENV = "INNOVA_PLAYBOOK_DB"
PLAYBOOK_WRITE_ENV = "INNOVA_PLAYBOOK_WRITE"
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 50
PLAYBOOK_WARNING = (
    "The Innova playbook routes are local operational routing hints only; they "
    "never prove live Innova state and never authorize automatic SQL "
    "execution."
)
ROUTE_STATUSES = ("pending", "confirmed", "rejected")
DECISION_STATUSES = ("confirmed", "rejected")
ROUTE_KINDS = (
    "report_column",
    "menu_node",
    "form",
    "shift_profile",
    "table_lookup",
)
_MAX_ROUTE_CODE_LENGTH = 64
_MAX_CONTEXT_CODE_LENGTH = 40
_MAX_TARGET_FIELD_LENGTH = 80
_TRUTHY = {"1", "true", "yes", "on"}
_CODE_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_REF_PREFIX_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_REF_SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_TARGET_FIELD_RE = re.compile(
    r"[%A-Za-z_\u00c0-\u024f][A-Za-z0-9_.%\u00c0-\u024f-]{0,79}"
)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_COLUMNS = (
    "revision_id, route_key, revision, status, term_code, context_code, "
    "route_kind, target_ref, target_field, verified_sql_sha256, "
    "verified_source_hash, verified_snapshot_id, evidence_ref, decided_by, "
    "recorded_at"
)
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS playbook_route_revisions (
    revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_key TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    status TEXT NOT NULL CHECK (status IN ('pending', 'confirmed', 'rejected')),
    term_code TEXT NOT NULL,
    context_code TEXT NOT NULL,
    route_kind TEXT NOT NULL CHECK (
        route_kind IN (
            'report_column', 'menu_node', 'form', 'shift_profile', 'table_lookup'
        )
    ),
    target_ref TEXT NOT NULL,
    target_field TEXT,
    verified_sql_sha256 TEXT,
    verified_source_hash TEXT,
    verified_snapshot_id INTEGER,
    evidence_ref TEXT NOT NULL,
    decided_by TEXT NOT NULL CHECK (decided_by IN ('agent', 'human')),
    recorded_at TEXT NOT NULL,
    UNIQUE (route_key, revision),
    CHECK (status = 'pending' OR decided_by = 'human'),
    CHECK (verified_snapshot_id IS NULL OR verified_snapshot_id >= 1),
    CHECK (
        verified_sql_sha256 IS NULL
        OR (
            length(verified_sql_sha256) = 64
            AND verified_sql_sha256 NOT GLOB '*[^0-9a-f]*'
        )
    ),
    CHECK (
        verified_source_hash IS NULL
        OR (
            length(verified_source_hash) = 64
            AND verified_source_hash NOT GLOB '*[^0-9a-f]*'
        )
    )
);
CREATE TRIGGER IF NOT EXISTS playbook_route_revisions_no_update
BEFORE UPDATE ON playbook_route_revisions
BEGIN
    SELECT RAISE(ABORT, 'playbook revisions are append-only');
END;
CREATE TRIGGER IF NOT EXISTS playbook_route_revisions_no_delete
BEFORE DELETE ON playbook_route_revisions
BEGIN
    SELECT RAISE(ABORT, 'playbook revisions are append-only');
END;
"""


class PlaybookError(Exception):
    """Base error for local playbook operations."""


class PlaybookValidationError(PlaybookError, ValueError):
    """Raised when a playbook route input is invalid."""


def _normalize_code(
    field: str, value: object, *, max_length: int = _MAX_ROUTE_CODE_LENGTH
) -> str:
    if not isinstance(value, str):
        raise PlaybookValidationError(f"{field} must be a string code")
    normalized = re.sub(r"_+", "_", value.strip().lower().replace("-", "_"))
    normalized = normalized.strip("_")
    if (
        not normalized
        or len(normalized) > max_length
        or not _CODE_RE.fullmatch(normalized)
    ):
        raise PlaybookValidationError(
            f"{field} must be a normalized structured code"
        )
    return normalized


def _validate_ref(field: str, value: object) -> str:
    if not isinstance(value, str):
        raise PlaybookValidationError(f"{field} must be a string reference")
    reference = value.strip()
    if not reference:
        raise PlaybookValidationError(
            f"{field} must be an opaque reference token"
        )
    try:
        validate_safe_text(field, reference, max_length=128)
    except KnowledgeGraphValidationError:
        raise PlaybookValidationError(
            f"{field} contains unsafe or invalid content"
        ) from None
    segments = reference.split(":")
    if (
        len(segments) < 2
        or not _REF_PREFIX_RE.fullmatch(segments[0])
        or not all(
            _REF_SEGMENT_RE.fullmatch(segment)
            for segment in segments[1:]
        )
    ):
        raise PlaybookValidationError(
            f"{field} must be an opaque reference token with structured segments"
        )
    return reference


def _validate_optional_target_field(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PlaybookValidationError("target_field must be a string identifier")
    if not value.strip():
        raise PlaybookValidationError("target_field must not be empty")
    if len(value) > _MAX_TARGET_FIELD_LENGTH:
        raise PlaybookValidationError(
            "target_field exceeds maximum length"
        )
    try:
        validated = validate_safe_text(
            "target_field", value, max_length=_MAX_TARGET_FIELD_LENGTH
        )
    except KnowledgeGraphValidationError:
        raise PlaybookValidationError(
            "target_field contains unsafe or invalid content"
        ) from None
    if not _TARGET_FIELD_RE.fullmatch(validated):
        raise PlaybookValidationError(
            "target_field must be a single field identifier"
        )
    return validated


def _validate_optional_sha256(
    value: object, *, field: str = "verified_sql_sha256"
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise PlaybookValidationError(
            f"{field} must be a lowercase SHA-256 hex digest"
        )
    return value


def _validate_optional_snapshot_id(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PlaybookValidationError(
            "verified_snapshot_id must be a positive integer"
        )
    return value


def _validate_limit(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_SEARCH_LIMIT
    ):
        raise PlaybookValidationError(
            f"limit must be an integer between 1 and {MAX_SEARCH_LIMIT}"
        )
    return value


def _validate_route_kind(value: object) -> str:
    if not isinstance(value, str) or value not in ROUTE_KINDS:
        raise PlaybookValidationError("route_kind is not an allowed route kind")
    return value


def _validate_local_path(path: object) -> Path:
    if not isinstance(path, (str, os.PathLike)):
        raise PlaybookValidationError(
            "path must be an explicit local file path"
        )
    raw = os.fspath(path)
    if not isinstance(raw, str):
        raise PlaybookValidationError(
            "path must be an explicit local file path"
        )
    if _CONTROL_RE.search(raw):
        raise PlaybookValidationError("path contains control characters")
    raw = raw.strip()
    if not raw:
        raise PlaybookValidationError(
            "path must be an explicit local file path"
        )
    lowered = raw.lower()
    if lowered == ":memory:" or lowered.startswith("file:"):
        raise PlaybookValidationError(
            "path must be an explicit local file path"
        )
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise PlaybookValidationError("path must not be a UNC path")
    resolved = Path(raw)
    if not resolved.is_absolute():
        raise PlaybookValidationError("path must be an absolute local path")
    _ensure_no_linked_path(resolved)
    return resolved


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction(path)) if callable(is_junction) else False


def _ensure_no_linked_path(path: Path) -> None:
    current = path
    while True:
        if _is_link_or_junction(current):
            raise PlaybookValidationError(
                "playbook path must not traverse a symlink or junction"
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def configured_playbook_db_path(
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    env = os.environ if environ is None else environ
    raw = env.get(PLAYBOOK_DB_ENV)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise PlaybookValidationError(
            "path must be an explicit local file path"
        )
    if not raw.strip():
        return None
    return _validate_local_path(raw)


def playbook_write_allowed(
    environ: Mapping[str, str] | None = None,
) -> bool:
    env = os.environ if environ is None else environ
    flag = env.get(PLAYBOOK_WRITE_ENV)
    if not isinstance(flag, str) or flag.strip().lower() not in _TRUTHY:
        return False
    try:
        return configured_playbook_db_path(env) is not None
    except PlaybookValidationError:
        return False


def validate_search_request(
    *,
    term: str | None = None,
    context: str | None = None,
    route_kind: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> dict[str, Any]:
    """Validate pure search filters before any environment or disk access."""
    return {
        "term": None if term is None else _normalize_code("term", term),
        "context": (
            None
            if context is None
            else _normalize_code(
                "context", context, max_length=_MAX_CONTEXT_CODE_LENGTH
            )
        ),
        "route_kind": (
            None if route_kind is None else _validate_route_kind(route_kind)
        ),
        "limit": _validate_limit(limit),
    }


def validate_record_request(
    *,
    route_key: str,
    term_code: str,
    context_code: str,
    route_kind: str,
    target_ref: str,
    evidence_ref: str,
    status: str = "pending",
    target_field: str | None = None,
    verified_sql_sha256: str | None = None,
    verified_source_hash: str | None = None,
    verified_snapshot_id: int | None = None,
    decided_by: str | None = None,
) -> dict[str, Any]:
    """Validate pure record fields before any environment or disk access."""
    validated_route_key = _normalize_code("route_key", route_key)
    validated_term_code = _normalize_code("term_code", term_code)
    validated_context_code = _normalize_code(
        "context_code", context_code, max_length=_MAX_CONTEXT_CODE_LENGTH
    )
    validated_route_kind = _validate_route_kind(route_kind)
    validated_target_ref = _validate_ref("target_ref", target_ref)
    validated_target_field = _validate_optional_target_field(target_field)
    validated_sha256 = _validate_optional_sha256(verified_sql_sha256)
    validated_source_hash = _validate_optional_sha256(
        verified_source_hash, field="verified_source_hash"
    )
    validated_snapshot_id = _validate_optional_snapshot_id(
        verified_snapshot_id
    )
    validated_evidence_ref = _validate_ref("evidence_ref", evidence_ref)
    if not isinstance(status, str) or status not in ROUTE_STATUSES:
        raise PlaybookValidationError(
            "status must be 'pending', 'confirmed' or 'rejected'"
        )
    decision = AGENT_DECISION if decided_by is None else decided_by
    if not isinstance(decision, str) or decision not in (
        AGENT_DECISION,
        HUMAN_DECISION,
    ):
        raise PlaybookValidationError(
            "decided_by must be 'agent' or 'human'"
        )
    if status in DECISION_STATUSES and decision != HUMAN_DECISION:
        raise PlaybookValidationError(
            "confirmed or rejected route requires human decision"
        )
    return {
        "route_key": validated_route_key,
        "term_code": validated_term_code,
        "context_code": validated_context_code,
        "route_kind": validated_route_kind,
        "target_ref": validated_target_ref,
        "target_field": validated_target_field,
        "verified_sql_sha256": validated_sha256,
        "verified_source_hash": validated_source_hash,
        "verified_snapshot_id": validated_snapshot_id,
        "evidence_ref": validated_evidence_ref,
        "status": status,
        "decided_by": decision,
    }


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_playbook_route(
    db_path: str | os.PathLike[str],
    *,
    route_key: str,
    term_code: str,
    context_code: str,
    route_kind: str,
    target_ref: str,
    evidence_ref: str,
    write_allowed: bool = False,
    status: str = "pending",
    target_field: str | None = None,
    verified_sql_sha256: str | None = None,
    verified_source_hash: str | None = None,
    verified_snapshot_id: int | None = None,
    decided_by: str | None = None,
) -> dict[str, Any]:
    if write_allowed is not True:
        raise PlaybookValidationError(
            "write_allowed=True is required to record playbook routes"
        )

    validated_route_key = _normalize_code("route_key", route_key)
    validated_term_code = _normalize_code("term_code", term_code)
    validated_context_code = _normalize_code(
        "context_code", context_code, max_length=_MAX_CONTEXT_CODE_LENGTH
    )
    validated_route_kind = _validate_route_kind(route_kind)
    validated_target_ref = _validate_ref("target_ref", target_ref)
    validated_target_field = _validate_optional_target_field(target_field)
    validated_sha256 = _validate_optional_sha256(verified_sql_sha256)
    validated_source_hash = _validate_optional_sha256(
        verified_source_hash, field="verified_source_hash"
    )
    validated_snapshot_id = _validate_optional_snapshot_id(
        verified_snapshot_id
    )
    validated_evidence_ref = _validate_ref("evidence_ref", evidence_ref)

    if not isinstance(status, str) or status not in ROUTE_STATUSES:
        raise PlaybookValidationError(
            "status must be 'pending', 'confirmed' or 'rejected'"
        )
    if decided_by is None:
        decided_by = AGENT_DECISION
    if not isinstance(decided_by, str) or decided_by not in (
        AGENT_DECISION,
        HUMAN_DECISION,
    ):
        raise PlaybookValidationError(
            "decided_by must be 'agent' or 'human'"
        )
    if status in DECISION_STATUSES and decided_by != HUMAN_DECISION:
        raise PlaybookValidationError(
            "confirmed or rejected route requires human decision"
        )

    path = _validate_local_path(db_path)
    if path.exists() and not path.is_file():
        raise PlaybookError("playbook path must be a regular file")
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(path), isolation_level=None)
    try:
        connection.executescript(_SCHEMA_SQL)
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(playbook_route_revisions)"
            ).fetchall()
        }
        if "verified_source_hash" not in columns:
            connection.execute(
                "ALTER TABLE playbook_route_revisions "
                "ADD COLUMN verified_source_hash TEXT"
            )
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 AS next_revision "
                "FROM playbook_route_revisions WHERE route_key = ?",
                (validated_route_key,),
            ).fetchone()
            revision = int(row[0])
            recorded_at = _utc_timestamp()
            connection.execute(
                "INSERT INTO playbook_route_revisions ("
                "route_key, revision, status, term_code, context_code, "
                "route_kind, target_ref, target_field, verified_sql_sha256, "
                "verified_source_hash, verified_snapshot_id, evidence_ref, "
                "decided_by, recorded_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    validated_route_key,
                    revision,
                    status,
                    validated_term_code,
                    validated_context_code,
                    validated_route_kind,
                    validated_target_ref,
                    validated_target_field,
                    validated_sha256,
                    validated_source_hash,
                    validated_snapshot_id,
                    validated_evidence_ref,
                    decided_by,
                    recorded_at,
                ),
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()

    return {
        "status": "recorded",
        "route_key": validated_route_key,
        "revision": revision,
        "route_status": status,
        "term_code": validated_term_code,
        "context_code": validated_context_code,
        "route_kind": validated_route_kind,
        "target_ref": validated_target_ref,
        "target_field": validated_target_field,
        "verified_sql_sha256": validated_sha256,
        "verified_source_hash": validated_source_hash,
        "verified_snapshot_id": validated_snapshot_id,
        "evidence_ref": validated_evidence_ref,
        "decided_by": decided_by,
        "recorded_at": recorded_at,
        "warning": PLAYBOOK_WARNING,
    }


def _snapshot_status(
    verified_snapshot_id: int | None,
    current_snapshot_id: int | None,
    *,
    verified_source_hash: str | None = None,
    current_source_hash: str | None = None,
) -> str:
    if verified_source_hash is not None:
        if current_source_hash is None:
            return "unverified"
        if verified_source_hash == current_source_hash:
            return "current"
        return "stale"
    if verified_snapshot_id is None or current_snapshot_id is None:
        return "unverified"
    if verified_snapshot_id == current_snapshot_id:
        return "current"
    return "stale"


def _row_to_item(
    row: sqlite3.Row,
    current_snapshot_id: int | None,
    current_source_hash: str | None,
) -> dict[str, Any]:
    verified_snapshot_id = row["verified_snapshot_id"]
    verified_source_hash = row["verified_source_hash"]
    snapshot_status = _snapshot_status(
        verified_snapshot_id,
        current_snapshot_id,
        verified_source_hash=verified_source_hash,
        current_source_hash=current_source_hash,
    )
    return {
        "route_key": row["route_key"],
        "revision": row["revision"],
        "route_status": row["status"],
        "term_code": row["term_code"],
        "context_code": row["context_code"],
        "route_kind": row["route_kind"],
        "target_ref": row["target_ref"],
        "target_field": row["target_field"],
        "verified_sql_sha256": row["verified_sql_sha256"],
        "verified_source_hash": verified_source_hash,
        "verified_snapshot_id": verified_snapshot_id,
        "evidence_ref": row["evidence_ref"],
        "decided_by": row["decided_by"],
        "recorded_at": row["recorded_at"],
        "stale": snapshot_status == "stale",
        "snapshot_status": snapshot_status,
        "demo": False,
    }


def _route_matches(
    item: Mapping[str, Any],
    *,
    term: str | None,
    context: str | None,
    route_kind: str | None,
) -> bool:
    if context is not None and item["context_code"] != context:
        return False
    if route_kind is not None and item["route_kind"] != route_kind:
        return False
    if term is not None:
        term_code = item["term_code"]
        matched = (
            term_code == term
            or term in term_code.split("_")
            or term_code.startswith(term + "_")
        )
        if not matched:
            target_field = item.get("target_field")
            if isinstance(target_field, str):
                compact_term = term.replace("_", "")
                compact_field = re.sub(
                    r"[^a-z0-9]+", "", target_field.lower()
                )
                matched = bool(compact_term) and compact_term in compact_field
        if not matched:
            return False
    return True


def search_playbook_routes(
    db_path: str | os.PathLike[str],
    *,
    term: str | None = None,
    context: str | None = None,
    route_kind: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    current_snapshot_id: int | None = None,
    current_source_hash: str | None = None,
) -> dict[str, Any] | None:
    validated_term = (
        None if term is None else _normalize_code("term", term)
    )
    validated_context = (
        None
        if context is None
        else _normalize_code(
            "context", context, max_length=_MAX_CONTEXT_CODE_LENGTH
        )
    )
    validated_route_kind = (
        None if route_kind is None else _validate_route_kind(route_kind)
    )
    validated_limit = _validate_limit(limit)
    validated_current_snapshot = _validate_optional_snapshot_id(
        current_snapshot_id
    )
    validated_current_source_hash = _validate_optional_sha256(
        current_source_hash, field="current_source_hash"
    )
    path = _validate_local_path(db_path)
    if not path.exists():
        return None
    if not path.is_file():
        raise PlaybookError("playbook path must be a regular file")

    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.row_factory = sqlite3.Row
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = "
            "'playbook_route_revisions'"
        ).fetchone()
        if table is None:
            return None
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(playbook_route_revisions)"
            ).fetchall()
        }
        selected_columns = (
            _COLUMNS
            if "verified_source_hash" in columns
            else _COLUMNS.replace(
                "verified_source_hash", "NULL AS verified_source_hash"
            )
        )
        rows = connection.execute(
            f"SELECT {selected_columns} FROM playbook_route_revisions r "
            "WHERE r.status = 'confirmed' AND r.revision = ("
            "SELECT MAX(m.revision) FROM playbook_route_revisions m "
            "WHERE m.route_key = r.route_key"
            ") ORDER BY r.route_key ASC"
        ).fetchall()
    finally:
        connection.close()

    matched: list[dict[str, Any]] = []
    for row in rows:
        item = _row_to_item(
            row, validated_current_snapshot, validated_current_source_hash
        )
        if _route_matches(
            item,
            term=validated_term,
            context=validated_context,
            route_kind=validated_route_kind,
        ):
            matched.append(item)
    truncated = len(matched) > validated_limit
    return {
        "status": "ok",
        "items": matched[:validated_limit],
        "total": len(matched),
        "truncated": truncated,
        "warning": PLAYBOOK_WARNING,
    }


_DEMO_RECORDED_AT = "2026-01-01T00:00:00+00:00"
_DEMO_ROUTE_DEFINITIONS = (
    (
        "piezas_planta",
        "piezas_planta",
        "cosecha",
        "report_column",
        "kg:form:285",
        "PiezasPlanta",
        "kg:form:285",
    ),
    (
        "turnos_planta",
        "turnos_planta",
        "turnos",
        "menu_node",
        "kg:menu_node:470",
        None,
        "kg:menu_node:470",
    ),
    (
        "perfiles_dia",
        "perfiles_dia",
        "general",
        "form",
        "kg:form:94",
        None,
        "kg:form:94",
    ),
)


def demo_playbook_routes() -> tuple[dict[str, Any], ...]:
    routes = []
    for (
        route_key,
        term_code,
        context_code,
        route_kind,
        target_ref,
        target_field,
        evidence_ref,
    ) in _DEMO_ROUTE_DEFINITIONS:
        routes.append(
            {
                "route_key": route_key,
                "revision": 1,
                "route_status": "confirmed",
                "term_code": term_code,
                "context_code": context_code,
                "route_kind": route_kind,
                "target_ref": target_ref,
                "target_field": target_field,
                "verified_sql_sha256": None,
                "verified_source_hash": None,
                "verified_snapshot_id": None,
                "evidence_ref": evidence_ref,
                "decided_by": HUMAN_DECISION,
                "recorded_at": _DEMO_RECORDED_AT,
                "stale": False,
                "snapshot_status": "unverified",
                "demo": True,
            }
        )
    routes.sort(key=lambda item: item["route_key"])
    return tuple(routes)


def search_demo_playbook_routes(
    *,
    term: str | None = None,
    context: str | None = None,
    route_kind: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> dict[str, Any]:
    validated_term = (
        None if term is None else _normalize_code("term", term)
    )
    validated_context = (
        None
        if context is None
        else _normalize_code(
            "context", context, max_length=_MAX_CONTEXT_CODE_LENGTH
        )
    )
    validated_route_kind = (
        None if route_kind is None else _validate_route_kind(route_kind)
    )
    validated_limit = _validate_limit(limit)
    matched = [
        item
        for item in demo_playbook_routes()
        if _route_matches(
            item,
            term=validated_term,
            context=validated_context,
            route_kind=validated_route_kind,
        )
    ]
    truncated = len(matched) > validated_limit
    return {
        "status": "ok",
        "items": matched[:validated_limit],
        "total": len(matched),
        "truncated": truncated,
        "warning": PLAYBOOK_WARNING,
        "demo": True,
    }
