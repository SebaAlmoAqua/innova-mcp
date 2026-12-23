"""SQLite + FTS5 transport for derived Innova Knowledge Graph snapshots.

Writing uses immutable generation files and a plain JSON pointer manifest with
Windows-safe same-directory atomic replacement. Reading is strictly read-only
per call through SQLite URIs and never creates, modifies or migrates a file.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import kg_query, kg_traversal
from .kg_model import (
    GraphEdge,
    GraphNode,
    GraphSnapshot,
    KnowledgeGraphError,
    KnowledgeGraphSchemaError,
    KnowledgeGraphValidationError,
    NON_TRAVERSABLE_HUB_REL_TYPES,
    READABLE_SCHEMA_VERSIONS,
    REPORT_FIELDS_SCHEMA_VERSION,
    ReportField,
    SCHEMA_VERSION,
    canonical_json,
    resolve_graph_path,
)

_NON_TRAVERSABLE_SQL = ", ".join(
    f"'{rel_type}'"
    for rel_type in sorted(
        NON_TRAVERSABLE_HUB_REL_TYPES,
        key=lambda value: (
            {
                "lookup_table": 0,
                "info_join": 1,
                "one_to_one_join": 2,
            }.get(value, 3)
        ),
    )
)

_SCHEMA_SQL = """
CREATE TABLE kg_snapshots (
    snapshot_id INTEGER PRIMARY KEY CHECK (snapshot_id = 1),
    schema_version TEXT NOT NULL,
    builder_version TEXT NOT NULL,
    built_at TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    demo INTEGER NOT NULL CHECK (demo IN (0, 1)),
    node_count INTEGER NOT NULL CHECK (node_count >= 0),
    edge_count INTEGER NOT NULL CHECK (edge_count >= 0),
    pillars_json TEXT NOT NULL CHECK (json_valid(pillars_json)),
    counts_by_kind_json TEXT NOT NULL CHECK (json_valid(counts_by_kind_json)),
    counts_by_subsystem_json TEXT NOT NULL CHECK (json_valid(counts_by_subsystem_json))
);
CREATE TABLE kg_nodes (
    node_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    subsystem TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('core', 'layout', 'column')),
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    code TEXT,
    name TEXT NOT NULL,
    search_text TEXT NOT NULL,
    attributes_json TEXT NOT NULL CHECK (
        json_valid(attributes_json)
        AND length(CAST(attributes_json AS BLOB)) <= 2048
    ),
    source_table TEXT NOT NULL
);
CREATE TABLE kg_edges (
    edge_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    src_id TEXT NOT NULL REFERENCES kg_nodes(node_id),
    dst_id TEXT NOT NULL REFERENCES kg_nodes(node_id),
    rel_type TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (
        confidence IN ('explicit_fk', 'config_join', 'static_parse')
    ),
    edge_class TEXT NOT NULL CHECK (
        edge_class IN ('hierarchy', 'membership', 'dependency', 'reference', 'data_flow')
    ),
    impact_reverse INTEGER NOT NULL CHECK (impact_reverse IN (0, 1)),
    impact_forward INTEGER NOT NULL CHECK (impact_forward IN (0, 1)),
    path_allowed INTEGER NOT NULL CHECK (path_allowed IN (0, 1)),
    evidence_ref TEXT NOT NULL,
    UNIQUE(src_id, dst_id, rel_type, evidence_ref)
);
CREATE INDEX idx_kg_edges_src ON kg_edges(src_id, rel_type);
CREATE INDEX idx_kg_edges_dst ON kg_edges(dst_id, rel_type);
CREATE INDEX idx_kg_nodes_kind ON kg_nodes(kind, subsystem, tier);
CREATE INDEX idx_kg_nodes_code ON kg_nodes(code);
"""

_FTS_SQL = (
    "CREATE VIRTUAL TABLE kg_nodes_fts USING fts5("
    "node_id, code, name, kind, subsystem, search_text, "
    "content='kg_nodes', content_rowid='node_pk', "
    "tokenize='unicode61 remove_diacritics 2')"
)

_REPORT_FIELDS_SCHEMA_SQL = """
CREATE TABLE kg_report_fields (
    field_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    form_node_id TEXT NOT NULL REFERENCES kg_nodes(node_id),
    field_name TEXT NOT NULL,
    caption TEXT,
    source TEXT NOT NULL CHECK (
        source IN ('sql_select', 'pivot_grid', 'layout_field', 'report_filter')
    ),
    search_tokens TEXT NOT NULL,
    UNIQUE(form_node_id, field_name, source)
);
CREATE INDEX idx_kg_report_fields_form ON kg_report_fields(form_node_id);
"""

_REPORT_FIELDS_FTS_SQL = (
    "CREATE VIRTUAL TABLE kg_report_fields_fts USING fts5("
    "form_node_id, field_name, caption, source, search_tokens, "
    "content='kg_report_fields', content_rowid='field_pk', "
    "tokenize='unicode61 remove_diacritics 2')"
)

_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
_REPLACE_ATTEMPTS = 5
_MANIFEST_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
_MANIFEST_SOURCE_HASH_RE = re.compile(r"[0-9a-f]{64}")
_GENERATION_FILE_RE = re.compile(
    r"innova_graph-[A-Za-z0-9][A-Za-z0-9._-]{0,31}-[0-9a-f]{16}\.sqlite"
)
_PUBLISH_LOCK_NAME = ".innova-graph-publish.lock"
_LOCK_RETRY_SECONDS = 0.05
_LOCK_TIMEOUT_SECONDS = 30.0
_LOCK_STALE_SECONDS = 300.0
_MAX_POINTER_BYTES = 64 * 1024


@lru_cache(maxsize=1)
def fts5_supported() -> bool:
    """Return whether this SQLite build can create FTS5 virtual tables."""
    try:
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute(
                "CREATE VIRTUAL TABLE kg_fts_probe USING fts5(value)"
            )
        finally:
            connection.close()
    except sqlite3.Error:
        return False
    return True


def _validate_local_path(path: object) -> Path:
    if not isinstance(path, (str, os.PathLike)):
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local path"
        )
    raw = os.fspath(path)
    if not isinstance(raw, str):
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local path"
        )
    if not raw.strip():
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local path"
        )
    if raw != raw.strip():
        raw = raw.strip()
    if any(ord(character) < 32 or ord(character) == 127 for character in raw):
        raise KnowledgeGraphValidationError(
            "graph path contains control characters"
        )
    lowered = raw.lower()
    if lowered == ":memory:" or lowered.startswith("file:"):
        raise KnowledgeGraphValidationError(
            "graph path must be an explicit local file path"
        )
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise KnowledgeGraphValidationError("graph path must not be a UNC path")
    path = Path(raw)
    if not path.is_absolute():
        raise KnowledgeGraphValidationError(
            "graph path must be an absolute local path"
        )
    return path


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction(path)) if callable(is_junction) else False


def _validate_plain_filename(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise KnowledgeGraphError("file name must be a plain basename")
    if value in {".", ".."} or ".." in value:
        raise KnowledgeGraphError("file name must be a plain basename")
    if any(separator in value for separator in ("/", "\\", ":")):
        raise KnowledgeGraphError("file name must be a plain basename")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise KnowledgeGraphError("file name must be a plain basename")
    return value


def _remove_sidecars(path: Path) -> None:
    for suffix in _SIDECAR_SUFFIXES:
        sidecar = Path(str(path) + suffix)
        try:
            sidecar.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def _cleanup_temp(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass
    _remove_sidecars(path)


def _atomic_replace(temp_path: Path, target_path: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(str(temp_path), str(target_path))
            return
        except PermissionError as exc:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise KnowledgeGraphError(
                    "failed to replace graph file atomically"
                ) from exc
            time.sleep(0.05 * (attempt + 1))


def _fsync_file(path: Path) -> None:
    with open(path, "rb+") as handle:
        handle.flush()
        os.fsync(handle.fileno())


def write_snapshot(
    target_path: Path,
    snapshot: GraphSnapshot,
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge],
    *,
    report_fields: Sequence[ReportField] | None = None,
) -> Path:
    target = _validate_local_path(target_path)
    if not isinstance(snapshot, GraphSnapshot):
        raise KnowledgeGraphValidationError("snapshot must be a GraphSnapshot")
    node_tuple = tuple(nodes)
    edge_tuple = tuple(edges)
    report_field_tuple = (
        tuple(snapshot.report_fields)
        if report_fields is None
        else tuple(report_fields)
    )
    for rf in report_field_tuple:
        if not isinstance(rf, ReportField):
            raise KnowledgeGraphValidationError(
                "report_fields must contain ReportField instances"
            )
    if (
        len(node_tuple) != snapshot.node_count
        or len(edge_tuple) != snapshot.edge_count
    ):
        raise KnowledgeGraphValidationError(
            "snapshot metadata counts do not match the supplied nodes or edges"
        )
    if _is_link_or_junction(target):
        raise KnowledgeGraphError("graph target must not be a symlink")
    if target.exists() and not target.is_file():
        raise KnowledgeGraphError("graph target must be a regular file")
    parent = target.parent
    if not parent.is_dir():
        raise KnowledgeGraphValidationError("graph directory does not exist")

    include_report_fields_table = bool(
        snapshot.schema_version == REPORT_FIELDS_SCHEMA_VERSION
        or report_field_tuple
    )

    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(parent)
    )
    os.close(descriptor)
    temp_path = Path(temp_name)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(temp_path))
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.execute("PRAGMA synchronous = FULL")
        connection.executescript(_SCHEMA_SQL)
        fts_enabled = fts5_supported()
        if fts_enabled:
            connection.execute(_FTS_SQL)
        if include_report_fields_table:
            connection.executescript(_REPORT_FIELDS_SCHEMA_SQL)
            if fts_enabled:
                connection.execute(_REPORT_FIELDS_FTS_SQL)
        pillars = list(snapshot.pillars)
        counts_by_kind = dict(snapshot.counts_by_kind or {})
        counts_by_subsystem = dict(snapshot.counts_by_subsystem or {})
        with connection:
            connection.execute(
                "INSERT INTO kg_snapshots ("
                "snapshot_id, schema_version, builder_version, built_at, "
                "source_hash, demo, node_count, edge_count, pillars_json, "
                "counts_by_kind_json, counts_by_subsystem_json"
                ") VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot.schema_version,
                    snapshot.builder_version,
                    snapshot.built_at,
                    snapshot.source_hash,
                    1 if snapshot.demo else 0,
                    snapshot.node_count,
                    snapshot.edge_count,
                    canonical_json(pillars),
                    canonical_json(counts_by_kind),
                    canonical_json(counts_by_subsystem),
                ),
            )
            connection.executemany(
                "INSERT INTO kg_nodes ("
                "node_id, kind, subsystem, tier, active, code, name, "
                "search_text, attributes_json, source_table"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        node.node_id,
                        node.kind,
                        node.subsystem,
                        node.tier,
                        1 if node.active else 0,
                        node.code,
                        node.name,
                        node.search_text,
                        node.attributes_json,
                        node.source_table,
                    )
                    for node in node_tuple
                ],
            )
            connection.executemany(
                "INSERT INTO kg_edges ("
                "src_id, dst_id, rel_type, confidence, edge_class, "
                "impact_reverse, impact_forward, path_allowed, evidence_ref"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        edge.src_id,
                        edge.dst_id,
                        edge.rel_type,
                        edge.confidence,
                        edge.edge_class,
                        1 if edge.impact_reverse else 0,
                        1 if edge.impact_forward else 0,
                        1 if edge.path_allowed else 0,
                        edge.evidence_ref,
                    )
                    for edge in edge_tuple
                ],
            )
            if include_report_fields_table and report_field_tuple:
                connection.executemany(
                    "INSERT INTO kg_report_fields ("
                    "form_node_id, field_name, caption, source, search_tokens"
                    ") VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            rf.form_node_id,
                            rf.field_name,
                            rf.caption,
                            rf.source,
                            rf.search_tokens,
                        )
                        for rf in report_field_tuple
                    ],
                )
            if fts_enabled:
                connection.execute(
                    "INSERT INTO kg_nodes_fts(kg_nodes_fts) VALUES('rebuild')"
                )
                if include_report_fields_table:
                    connection.execute(
                        "INSERT INTO kg_report_fields_fts("
                        "kg_report_fields_fts) VALUES('rebuild')"
                    )
        quick_check = connection.execute("PRAGMA quick_check").fetchone()
        if quick_check is None or quick_check[0] != "ok":
            raise KnowledgeGraphError("graph database integrity check failed")
        foreign_key_rows = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()
        if foreign_key_rows:
            raise KnowledgeGraphError("graph database foreign key check failed")
        connection.close()
        connection = None
        _fsync_file(temp_path)
        for suffix in _SIDECAR_SUFFIXES:
            if Path(str(temp_path) + suffix).exists():
                raise KnowledgeGraphError(
                    "graph database left an unexpected sidecar file"
                )
        _atomic_replace(temp_path, target)
        return target
    except sqlite3.Error as exc:
        raise KnowledgeGraphError("failed to write graph snapshot") from exc
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        if temp_path.exists() or any(
            Path(str(temp_path) + suffix).exists()
            for suffix in _SIDECAR_SUFFIXES
        ):
            _cleanup_temp(temp_path)


def publish_generation(
    directory: Path,
    snapshot: GraphSnapshot,
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge],
    *,
    pointer_name: str = "current.json",
) -> tuple[Path, Path]:
    target_directory = _validate_local_path(directory)
    if _is_link_or_junction(target_directory):
        raise KnowledgeGraphError("graph directory must not be a symlink")
    if not target_directory.is_dir():
        raise KnowledgeGraphError("graph directory does not exist")
    validated_pointer_name = _validate_plain_filename(pointer_name)
    if not isinstance(snapshot, GraphSnapshot):
        raise KnowledgeGraphValidationError("snapshot must be a GraphSnapshot")
    generation_path = target_directory / (
        f"innova_graph-{snapshot.schema_version}-"
        f"{snapshot.source_hash[:16]}.sqlite"
    )
    pointer_path = target_directory / validated_pointer_name
    payload = canonical_json(
        {
            "schema_version": snapshot.schema_version,
            "builder_version": snapshot.builder_version,
            "source_hash": snapshot.source_hash,
            "built_at": snapshot.built_at,
            "file": generation_path.name,
        }
    ).encode("utf-8")
    with _publish_lock(target_directory):
        write_snapshot(generation_path, snapshot, nodes, edges)
        descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{validated_pointer_name}.",
            suffix=".tmp",
            dir=str(target_directory),
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            _atomic_replace(temp_path, pointer_path)
        except BaseException:
            _cleanup_temp(temp_path)
            raise
        _prune_obsolete_generations(target_directory, generation_path.name)
    return generation_path, pointer_path


@contextmanager
def _publish_lock(directory: Path) -> Iterator[None]:
    """Exclusive cross-process lock for pointer swaps and pruning in one directory."""
    lock_path = directory / _PUBLISH_LOCK_NAME
    deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            # ponytail: age-based stale-lock recovery; switch to OS locks if multi-host
            try:
                stale = time.time() - lock_path.stat().st_mtime > _LOCK_STALE_SECONDS
            except OSError:
                stale = False
            if stale:
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                raise KnowledgeGraphError("graph publish is busy")
            time.sleep(_LOCK_RETRY_SECONDS)
            continue
        os.close(descriptor)
        break
    try:
        yield
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


def _manifest_referenced_generations(directory: Path) -> set[str]:
    referenced: set[str] = set()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return referenced
    for entry in entries:
        if entry.suffix.lower() != ".json":
            continue
        try:
            if _is_link_or_junction(entry) or not entry.is_file():
                continue
            if entry.stat().st_size > _MAX_POINTER_BYTES:
                continue
            payload = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        file_name = payload.get("file")
        if isinstance(file_name, str) and _GENERATION_FILE_RE.fullmatch(file_name):
            referenced.add(file_name)
    return referenced


def _direct_generation_name(directory: Path) -> str | None:
    """Name of a generation explicitly referenced by INNOVA_GRAPH_DB, if local."""
    try:
        configured = resolve_graph_path()
    except KnowledgeGraphValidationError:
        return None
    if configured is None:
        return None
    try:
        if configured.resolve().parent != directory.resolve():
            return None
    except OSError:
        return None
    return configured.name


def _prune_obsolete_generations(directory: Path, keep_name: str) -> None:
    keep = {keep_name}
    keep |= _manifest_referenced_generations(directory)
    direct = _direct_generation_name(directory)
    if direct is not None:
        keep.add(direct)
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for candidate in entries:
        if candidate.name in keep:
            continue
        if not _GENERATION_FILE_RE.fullmatch(candidate.name):
            continue
        try:
            if _is_link_or_junction(candidate) or not candidate.is_file():
                continue
            candidate.unlink()
        except OSError:
            continue
        _remove_sidecars(candidate)


def _resolve_manifest(path: Path) -> tuple[Path, str, dict[str, str]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KnowledgeGraphError("invalid graph manifest") from exc
    if not isinstance(payload, dict):
        raise KnowledgeGraphError("invalid graph manifest")
    try:
        file_name = _validate_plain_filename(payload.get("file"))
    except KnowledgeGraphError as exc:
        raise KnowledgeGraphError("invalid graph manifest") from exc
    schema_version = payload.get("schema_version")
    if not isinstance(schema_version, str) or not _MANIFEST_VERSION_RE.fullmatch(
        schema_version
    ):
        raise KnowledgeGraphError("invalid graph manifest")
    if schema_version not in READABLE_SCHEMA_VERSIONS:
        raise KnowledgeGraphSchemaError("graph schema version is incompatible")
    source_hash = payload.get("source_hash")
    if not isinstance(source_hash, str) or not _MANIFEST_SOURCE_HASH_RE.fullmatch(
        source_hash
    ):
        raise KnowledgeGraphError("invalid graph manifest")
    candidate = path.parent / file_name
    if _is_link_or_junction(candidate):
        raise KnowledgeGraphError("graph generation must not be a symlink")
    if not candidate.exists() or not candidate.is_file():
        raise KnowledgeGraphError("graph generation is missing")
    uri = candidate.resolve().as_uri() + "?mode=ro&immutable=1"
    return candidate, uri, {
        "schema_version": schema_version,
        "source_hash": source_hash,
    }


def _validate_manifest_generation(
    connection: sqlite3.Connection, expected: dict[str, str]
) -> None:
    try:
        row = connection.execute(
            "SELECT schema_version, source_hash FROM kg_snapshots "
            "WHERE snapshot_id = 1"
        ).fetchone()
    except sqlite3.Error as exc:
        raise KnowledgeGraphError("graph source is unreadable") from exc
    if row is None:
        raise KnowledgeGraphError("graph snapshot row is missing")
    if (
        row[0] not in READABLE_SCHEMA_VERSIONS
        or row[0] != expected["schema_version"]
    ):
        raise KnowledgeGraphSchemaError("graph schema version is incompatible")
    if row[1] != expected["source_hash"]:
        raise KnowledgeGraphError("graph manifest source hash mismatch")


def _read_status_from_connection(
    connection: sqlite3.Connection,
) -> dict[str, Any]:
    table_rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    tables = {row[0] for row in table_rows}
    if not {"kg_snapshots", "kg_nodes", "kg_edges"} <= tables:
        raise KnowledgeGraphError("graph schema tables are missing")
    snapshot_count = connection.execute(
        "SELECT COUNT(*) FROM kg_snapshots"
    ).fetchone()[0]
    if snapshot_count != 1:
        raise KnowledgeGraphError("graph snapshot row invariant failed")
    row = connection.execute(
        "SELECT snapshot_id, schema_version, builder_version, built_at, "
        "source_hash, demo, node_count, edge_count, pillars_json, "
        "counts_by_kind_json, counts_by_subsystem_json FROM kg_snapshots"
    ).fetchone()
    if row is None:
        raise KnowledgeGraphError("graph snapshot row is missing")
    if row["snapshot_id"] != 1:
        raise KnowledgeGraphError("graph snapshot id invariant failed")
    if row["schema_version"] not in READABLE_SCHEMA_VERSIONS:
        raise KnowledgeGraphSchemaError("graph schema version is incompatible")
    stored_node_count = row["node_count"]
    stored_edge_count = row["edge_count"]
    if (
        isinstance(stored_node_count, bool)
        or not isinstance(stored_node_count, int)
        or stored_node_count < 0
        or isinstance(stored_edge_count, bool)
        or not isinstance(stored_edge_count, int)
        or stored_edge_count < 0
    ):
        raise KnowledgeGraphError("graph snapshot counts are invalid")
    actual_node_count = connection.execute(
        "SELECT COUNT(*) FROM kg_nodes"
    ).fetchone()[0]
    actual_edge_count = connection.execute(
        "SELECT COUNT(*) FROM kg_edges"
    ).fetchone()[0]
    if (
        actual_node_count != stored_node_count
        or actual_edge_count != stored_edge_count
    ):
        raise KnowledgeGraphError("graph snapshot counts do not match stored rows")
    try:
        pillars = json.loads(row["pillars_json"])
        counts_by_kind = json.loads(row["counts_by_kind_json"])
        counts_by_subsystem = json.loads(row["counts_by_subsystem_json"])
    except (TypeError, ValueError) as exc:
        raise KnowledgeGraphError("graph snapshot metadata is invalid") from exc
    if not isinstance(pillars, list) or not all(
        isinstance(pillar, str) for pillar in pillars
    ):
        raise KnowledgeGraphError("graph snapshot metadata is invalid")
    for counts in (counts_by_kind, counts_by_subsystem):
        if not isinstance(counts, dict):
            raise KnowledgeGraphError("graph snapshot metadata is invalid")
        for key, value in counts.items():
            if (
                not isinstance(key, str)
                or isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                raise KnowledgeGraphError("graph snapshot metadata is invalid")
    report_field_count = 0
    if "kg_report_fields" in tables:
        report_field_count = connection.execute(
            "SELECT COUNT(*) FROM kg_report_fields"
        ).fetchone()[0]
    return {
        "snapshot_id": 1,
        "schema_version": row["schema_version"],
        "builder_version": row["builder_version"],
        "built_at": row["built_at"],
        "source_hash": row["source_hash"],
        "demo": bool(row["demo"]),
        "node_count": actual_node_count,
        "edge_count": actual_edge_count,
        "report_field_count": report_field_count,
        "counts_by_kind": counts_by_kind,
        "counts_by_subsystem": counts_by_subsystem,
        "pillars": pillars,
        "fts5_available": "kg_nodes_fts" in tables,
    }


def _open_readonly_connection(
    configured_path: Path,
) -> sqlite3.Connection | None:
    path = _validate_local_path(configured_path)
    if _is_link_or_junction(path):
        raise KnowledgeGraphError("graph path must not be a symlink")
    if not path.exists():
        return None
    if not path.is_file():
        raise KnowledgeGraphError("graph path must be a regular file")
    if path.suffix.lower() == ".json":
        _, uri, expected = _resolve_manifest(path)
    else:
        uri = path.resolve().as_uri() + "?mode=ro"
        expected = None
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise KnowledgeGraphError("graph source is unavailable") from exc
    connection.row_factory = sqlite3.Row
    if expected is not None:
        try:
            _validate_manifest_generation(connection, expected)
        except BaseException:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            raise
    return connection


def read_graph_status(configured_path: Path) -> dict[str, Any] | None:
    connection = _open_readonly_connection(configured_path)
    if connection is None:
        return None
    try:
        return _read_status_from_connection(connection)
    except KnowledgeGraphError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        raise KnowledgeGraphError("graph source is unreadable") from exc
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


_NODE_COLUMNS = (
    "n.node_pk, n.node_id, n.kind, n.subsystem, n.tier, n.active, "
    "n.code, n.name, n.search_text, n.attributes_json, n.source_table"
)


def _filter_clauses(
    request: kg_query.GraphSearchRequest,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if request.kind is not None:
        clauses.append("n.kind = ?")
        params.append(request.kind)
    if request.subsystem is not None:
        clauses.append("LOWER(n.subsystem) = ?")
        params.append(request.subsystem.lower())
    if request.tier is not None:
        clauses.append("n.tier = ?")
        params.append(request.tier)
    if request.active_only:
        clauses.append("n.active = 1")
    return clauses, params


def _search_from_connection(
    connection: sqlite3.Connection,
    status: dict[str, Any],
    request: kg_query.GraphSearchRequest,
) -> dict[str, Any]:
    filter_clauses, filter_params = _filter_clauses(request)
    fts5_used = False

    if request.query is None:
        where = f" WHERE {' AND '.join(filter_clauses)}" if filter_clauses else ""
        rows = connection.execute(
            f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n{where}",
            filter_params,
        ).fetchall()
        ranked_rows = sorted(
            (dict(row) for row in rows),
            key=lambda row: (
                kg_query.TIER_RANK[row["tier"]],
                0 if row["active"] else 1,
                row["kind"],
                row["node_id"],
            ),
        )
    else:
        q_lower = request.query.lower()
        tokens = kg_query.tokenize_search_query(request.query)
        records: dict[int, dict[str, Any]] = {}

        exact_clauses = [
            "(LOWER(n.node_id) = ? OR LOWER(n.code) = ?)"
        ] + filter_clauses
        exact_params: list[Any] = [q_lower, q_lower, *filter_params]
        for row in connection.execute(
            f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n"
            f" WHERE {' AND '.join(exact_clauses)}",
            exact_params,
        ).fetchall():
            record = dict(row)
            record["_exact"] = True
            record["_bm25_rank"] = float("inf")
            records[record["node_pk"]] = record

        if tokens:
            expression = kg_query.build_fts5_match_expression(tokens)
            if status["fts5_available"]:
                fts5_used = True
                fts_clauses = ["kg_nodes_fts MATCH ?"] + filter_clauses
                fts_params: list[Any] = [expression, *filter_params]
                fts_rows = connection.execute(
                    f"SELECT {_NODE_COLUMNS}, "
                    "bm25(kg_nodes_fts, 10.0, 8.0, 5.0, 2.0, 2.0, 1.0) AS bm25_rank "
                    "FROM kg_nodes_fts "
                    "JOIN kg_nodes AS n ON n.node_pk = kg_nodes_fts.rowid "
                    f"WHERE {' AND '.join(fts_clauses)}",
                    fts_params,
                ).fetchall()
                for row in fts_rows:
                    record = dict(row)
                    existing = records.get(record["node_pk"])
                    bm25_rank = record.pop("bm25_rank", 0.0)
                    if bm25_rank is None:
                        bm25_rank = 0.0
                    if existing is not None:
                        existing["_bm25_rank"] = bm25_rank
                    else:
                        record["_exact"] = False
                        record["_bm25_rank"] = bm25_rank
                        records[record["node_pk"]] = record
            else:
                like_clauses = [
                    "n.search_text LIKE ? ESCAPE '\\'"
                    for _ in tokens
                ]
                like_params = [
                    f"%{kg_query.escape_like_token(token)}%"
                    for token in tokens
                ]
                all_clauses = like_clauses + filter_clauses
                all_params = like_params + filter_params
                like_rows = connection.execute(
                    f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n"
                    f" WHERE {' AND '.join(all_clauses)}",
                    all_params,
                ).fetchall()
                for row in like_rows:
                    record = dict(row)
                    if record["node_pk"] not in records:
                        record["_exact"] = False
                        record["_bm25_rank"] = 0.0
                        records[record["node_pk"]] = record

            table_names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if "kg_report_fields" in table_names:
                if "kg_report_fields_fts" in table_names and status["fts5_available"]:
                    fts5_used = True
                    rf_clauses = ["kg_report_fields_fts MATCH ?"] + filter_clauses
                    rf_params: list[Any] = [expression, *filter_params]
                    rf_rows = connection.execute(
                        f"SELECT {_NODE_COLUMNS}, "
                        "rf.field_name AS rf_field_name, "
                        "rf.caption AS rf_caption, "
                        "rf.source AS rf_source, "
                        "bm25(kg_report_fields_fts) AS rf_bm25_rank "
                        "FROM kg_report_fields_fts "
                        "JOIN kg_report_fields AS rf ON rf.field_pk = kg_report_fields_fts.rowid "
                        "JOIN kg_nodes AS n ON n.node_id = rf.form_node_id "
                        f"WHERE {' AND '.join(rf_clauses)}",
                        rf_params,
                    ).fetchall()
                else:
                    rf_like_clauses = [
                        "(' ' || rf.search_tokens || ' ') LIKE ? ESCAPE '\\'"
                        for _ in tokens
                    ]
                    rf_like_params = [
                        f"% {kg_query.escape_like_token(token)} %"
                        for token in tokens
                    ]
                    rf_clauses = rf_like_clauses + filter_clauses
                    rf_params = rf_like_params + filter_params
                    rf_rows = connection.execute(
                        f"SELECT {_NODE_COLUMNS}, "
                        "rf.field_name AS rf_field_name, "
                        "rf.caption AS rf_caption, "
                        "rf.source AS rf_source, "
                        "0.0 AS rf_bm25_rank "
                        "FROM kg_report_fields AS rf "
                        "JOIN kg_nodes AS n ON n.node_id = rf.form_node_id "
                        f"WHERE {' AND '.join(rf_clauses)}",
                        rf_params,
                    ).fetchall()
                for row in rf_rows:
                    record = dict(row)
                    field_entry: dict[str, Any] = {
                        "name": record.pop("rf_field_name"),
                        "source": record.pop("rf_source"),
                    }
                    rf_caption = record.pop("rf_caption", None)
                    if rf_caption is not None:
                        field_entry["caption"] = rf_caption
                    rf_rank = record.pop("rf_bm25_rank", 0.0)
                    if rf_rank is None:
                        rf_rank = 0.0
                    existing = records.get(record["node_pk"])
                    if existing is not None:
                        existing.setdefault("_matched_fields", []).append(field_entry)
                        if rf_rank < existing["_bm25_rank"]:
                            existing["_bm25_rank"] = rf_rank
                    else:
                        record["_exact"] = False
                        record["_bm25_rank"] = rf_rank
                        record["_matched_fields"] = [field_entry]
                        records[record["node_pk"]] = record

        ranked_records = sorted(
            records.values(),
            key=lambda row: (
                0 if row["_exact"] else 1,
                kg_query.TIER_RANK[row["tier"]],
                0 if row["active"] else 1,
                row["_bm25_rank"],
                row["kind"],
                row["node_id"],
            ),
        )
        ranked_rows = ranked_records

    start = (request.page - 1) * request.page_size
    visible = ranked_rows[start : start + request.page_size]
    items: list[dict[str, Any]] = []
    for row in visible:
        summary = kg_query.row_to_summary(row)
        matched = row.get("_matched_fields")
        if matched:
            summary["matched_fields"] = kg_query.format_matched_fields(matched)
        items.append(summary)
    return {
        "status": "ok" if items else "no_matching_evidence",
        "snapshot_id": status["snapshot_id"],
        "schema_version": status["schema_version"],
        "builder_version": status["builder_version"],
        "built_at": status["built_at"],
        "source_hash": status["source_hash"],
        "demo": status["demo"],
        "items": items,
        "total_count": len(ranked_rows),
        "has_more": start + len(visible) < len(ranked_rows),
        "page": request.page,
        "page_size": request.page_size,
        "fts5_used": fts5_used,
    }


def search_graph(
    configured_path: Path,
    request: kg_query.GraphSearchRequest,
) -> dict[str, Any] | None:
    """Search one existing graph snapshot read-only, per call."""
    if not isinstance(request, kg_query.GraphSearchRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphSearchRequest"
        )
    connection = _open_readonly_connection(configured_path)
    if connection is None:
        return None
    try:
        status = _read_status_from_connection(connection)
        return _search_from_connection(connection, status, request)
    except KnowledgeGraphError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        raise KnowledgeGraphError("graph source is unreadable") from exc
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


_EDGE_COLUMNS = (
    "src_id, dst_id, rel_type, confidence, edge_class, "
    "impact_reverse, impact_forward, path_allowed, evidence_ref"
)
_IN_CHUNK_SIZE = 500


def _snapshot_fields(status: dict[str, Any]) -> dict[str, Any]:
    return {
        "snapshot_id": status["snapshot_id"],
        "schema_version": status["schema_version"],
        "builder_version": status["builder_version"],
        "built_at": status["built_at"],
        "source_hash": status["source_hash"],
        "demo": status["demo"],
    }


def _edge_views_from_rows(
    rows: Sequence[sqlite3.Row],
) -> list[dict[str, Any]]:
    return [kg_traversal.normalize_edge(dict(row)) for row in rows]


def _neighbors_from_connection(
    connection: sqlite3.Connection,
    status: dict[str, Any],
    request: kg_traversal.GraphNeighborsRequest,
) -> dict[str, Any]:
    focus_row = connection.execute(
        f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n WHERE n.node_id = ?",
        (request.node_id,),
    ).fetchone()
    if focus_row is None:
        payload = {
            "status": "not_found",
            "node": None,
            "edges": [],
            "neighbors": [],
            "total_edges": 0,
            "truncated": False,
            "rebuild_hint": kg_traversal.REBUILD_HINT,
        }
        payload.update(_snapshot_fields(status))
        return payload
    focus = kg_query.row_to_summary(dict(focus_row))
    degree_row = connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN "
        f"rel_type NOT IN ({_NON_TRAVERSABLE_SQL}) "
        "THEN 1 ELSE 0 END), 0) FROM kg_edges "
        "WHERE src_id = ? OR dst_id = ?",
        (request.node_id, request.node_id),
    ).fetchone()
    total_degree = int(degree_row[0])
    traversal_degree = int(degree_row[1])
    if request.direction == "out":
        rows = connection.execute(
            f"SELECT {_EDGE_COLUMNS} FROM kg_edges WHERE src_id = ?",
            (request.node_id,),
        ).fetchall()
    elif request.direction == "in":
        rows = connection.execute(
            f"SELECT {_EDGE_COLUMNS} FROM kg_edges WHERE dst_id = ?",
            (request.node_id,),
        ).fetchall()
    else:
        rows = connection.execute(
            f"SELECT {_EDGE_COLUMNS} FROM kg_edges "
            "WHERE src_id = ? OR dst_id = ?",
            (request.node_id, request.node_id),
        ).fetchall()
    edge_views = _edge_views_from_rows(rows)
    node_summaries: dict[str, dict[str, Any]] = {request.node_id: focus}
    neighbor_ids = sorted(
        (
            {view["src_id"] for view in edge_views}
            | {view["dst_id"] for view in edge_views}
        )
        - {request.node_id}
    )
    for start in range(0, len(neighbor_ids), _IN_CHUNK_SIZE):
        chunk = neighbor_ids[start : start + _IN_CHUNK_SIZE]
        placeholders = ", ".join("?" for _ in chunk)
        node_rows = connection.execute(
            f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n "
            f"WHERE n.node_id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in node_rows:
            summary = kg_query.row_to_summary(dict(row))
            node_summaries[summary["node_id"]] = summary
    payload = kg_traversal._compute_neighbors_core(
        request,
        node_summaries,
        edge_views,
        total_degree,
        traversal_degree,
    )
    payload.update(_snapshot_fields(status))
    return payload


def _impact_from_connection(
    connection: sqlite3.Connection,
    status: dict[str, Any],
    request: kg_traversal.GraphImpactRequest,
) -> dict[str, Any]:
    def get_node(node_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            f"SELECT {_NODE_COLUMNS} FROM kg_nodes AS n WHERE n.node_id = ?",
            (node_id,),
        ).fetchone()
        if row is None:
            return None
        return kg_query.row_to_summary(dict(row))

    def get_degree(node_id: str) -> int:
        row = connection.execute(
            "SELECT COUNT(*) FROM kg_edges WHERE src_id = ? OR dst_id = ?",
            (node_id, node_id),
        ).fetchone()
        return int(row[0])

    def get_traversal_degree(node_id: str) -> int:
        row = connection.execute(
            "SELECT COUNT(*) FROM kg_edges "
            "WHERE (src_id = ? OR dst_id = ?) "
            f"AND rel_type NOT IN ({_NON_TRAVERSABLE_SQL})",
            (node_id, node_id),
        ).fetchone()
        return int(row[0])

    if request.direction == "forward":
        edge_sql = (
            f"SELECT {_EDGE_COLUMNS} FROM kg_edges WHERE src_id = ?"
        )
    else:
        edge_sql = (
            f"SELECT {_EDGE_COLUMNS} FROM kg_edges WHERE dst_id = ?"
        )

    def get_edges(node_id: str) -> list[dict[str, Any]]:
        rows = connection.execute(edge_sql, (node_id,)).fetchall()
        return _edge_views_from_rows(rows)

    payload = kg_traversal.compute_impact_core(
        request,
        get_node,
        get_degree,
        get_edges,
        get_traversal_degree,
    )
    payload.update(_snapshot_fields(status))
    return payload


def read_graph_neighbors(
    configured_path: Path,
    request: kg_traversal.GraphNeighborsRequest,
) -> dict[str, Any] | None:
    """Read bounded 1-hop adjacency from one snapshot, read-only per call."""
    if not isinstance(request, kg_traversal.GraphNeighborsRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphNeighborsRequest"
        )
    connection = _open_readonly_connection(configured_path)
    if connection is None:
        return None
    try:
        status = _read_status_from_connection(connection)
        return _neighbors_from_connection(connection, status, request)
    except KnowledgeGraphError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        raise KnowledgeGraphError("graph source is unreadable") from exc
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def read_graph_impact(
    configured_path: Path,
    request: kg_traversal.GraphImpactRequest,
) -> dict[str, Any] | None:
    """Run bounded impact or shortest path from one snapshot, read-only."""
    if not isinstance(request, kg_traversal.GraphImpactRequest):
        raise KnowledgeGraphValidationError(
            "request must be a GraphImpactRequest"
        )
    connection = _open_readonly_connection(configured_path)
    if connection is None:
        return None
    try:
        status = _read_status_from_connection(connection)
        return _impact_from_connection(connection, status, request)
    except KnowledgeGraphError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        raise KnowledgeGraphError("graph source is unreadable") from exc
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass
