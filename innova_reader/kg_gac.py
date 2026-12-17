"""Trusted-root Windows GAC assembly inventory adapter.

Reads only explicit assembly files from trusted global assembly cache roots.
It never loads CLR assemblies, executes native code, or reads application
configuration files such as ``mps.config``.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from typing import Iterable, Mapping, Sequence

from .kg_forms import AssemblyIdentity
from .kg_pe import MAX_ASSEMBLY_BYTES

_VERSION_DIR_RE = re.compile(
    r"^(?:v\d+(?:\.\d+)*_)?(?P<version>\d+(?:\.\d+){1,3})__(?P<token>[0-9a-fA-F]+)$"
)

_ARCHITECTURE_BY_DIR_NAME = {
    "GAC_MSIL": "msil",
    "GAC_32": "x86",
    "GAC_64": "x64",
}


class GacInventoryError(RuntimeError):
    """Typed failure for unsafe or incomplete GAC discovery."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class _Candidate:
    architecture: str
    version: str
    public_key_token: str
    path: Path


def _default_gac_roots() -> tuple[Path, ...]:
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if not windir:
        windir = r"C:\Windows"
    base = Path(windir)
    roots: list[Path] = []
    for parent in (base / "Microsoft.NET" / "assembly", base / "assembly"):
        for subdir in ("GAC_MSIL", "GAC_32", "GAC_64"):
            roots.append(parent / subdir)
    return tuple(roots)


def _architecture_for_root(root: Path) -> str:
    upper = root.name.upper()
    for name, architecture in _ARCHITECTURE_BY_DIR_NAME.items():
        if upper == name or upper.endswith("_" + name):
            return architecture
    if "MSIL" in upper:
        return "msil"
    if "32" in upper:
        return "x86"
    if "64" in upper:
        return "x64"
    return "unknown"


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        return True
    return False


def _validate_root_syntax(root: Path) -> None:
    raw = str(root)
    if not raw:
        raise GacInventoryError("invalid_root", "empty gac root")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise GacInventoryError("invalid_root", "UNC gac roots are not allowed")
    if not root.is_absolute():
        raise GacInventoryError("invalid_root", "relative gac roots are not allowed")
    drive, tail = os.path.splitdrive(raw)
    if not drive:
        raise GacInventoryError("invalid_root", "drive-qualified gac root required")
    if tail and not tail.startswith(("\\", "/")):
        raise GacInventoryError("invalid_root", "drive-relative gac roots are not allowed")


def _ensure_no_linked_ancestors(path: Path) -> None:
    current = path.parent
    while True:
        if _is_link(current):
            raise GacInventoryError(
                "unsafe_path", "linked ancestor directory is not allowed"
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def _ensure_within_root(root_resolved: Path, candidate: Path) -> None:
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise GacInventoryError("unsafe_path", "path escapes gac root")


def _parse_version_dir(name: str) -> tuple[str, str] | None:
    match = _VERSION_DIR_RE.match(name)
    if match is None:
        return None
    return match.group("version"), match.group("token").lower()


def _find_child_dir(parent: Path, expected_name: str) -> Path | None:
    target = expected_name.lower()
    try:
        entries = list(parent.iterdir())
    except OSError as exc:
        raise GacInventoryError("source_unavailable", str(exc)) from exc
    for entry in entries:
        if entry.name.lower() == target:
            return entry
    return None


def _read_assembly(path: Path, root_resolved: Path) -> tuple[bytes, str]:
    if _is_link(path):
        raise GacInventoryError("unsafe_path", "linked assembly file is not allowed")
    resolved = path.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise GacInventoryError("unsafe_path", "path escapes gac root")
    try:
        size = path.stat().st_size
        if size > MAX_ASSEMBLY_BYTES:
            raise GacInventoryError("too_large", "assembly exceeds size cap")
        with path.open("rb") as handle:
            data = handle.read(MAX_ASSEMBLY_BYTES + 1)
    except GacInventoryError:
        raise
    except OSError as exc:
        raise GacInventoryError("source_unavailable", str(exc)) from exc
    if len(data) > MAX_ASSEMBLY_BYTES:
        raise GacInventoryError("too_large", "assembly exceeds size cap")
    return data, hashlib.sha256(data).hexdigest()


def _collect_candidates(
    *,
    name: str,
    existing_roots: Sequence[tuple[Path, Path, str]],
    read_cache: dict[Path, tuple[bytes, str]],
) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    for root, root_resolved, architecture in existing_roots:
        assembly_dir = _find_child_dir(root, name)
        if assembly_dir is None:
            continue
        if _is_link(assembly_dir):
            raise GacInventoryError("unsafe_path", "linked assembly directory is not allowed")
        _ensure_within_root(root_resolved, assembly_dir)
        if not assembly_dir.is_dir():
            continue
        try:
            version_entries = list(assembly_dir.iterdir())
        except OSError as exc:
            raise GacInventoryError("source_unavailable", str(exc)) from exc
        for version_dir in version_entries:
            parsed = _parse_version_dir(version_dir.name)
            if parsed is None:
                continue
            if _is_link(version_dir):
                raise GacInventoryError("unsafe_path", "linked version directory is not allowed")
            if not version_dir.is_dir():
                continue
            _ensure_within_root(root_resolved, version_dir)
            dll = _find_child_dir(version_dir, f"{assembly_dir.name}.dll")
            if dll is None:
                continue
            if _is_link(dll):
                raise GacInventoryError("unsafe_path", "linked assembly file is not allowed")
            _ensure_within_root(root_resolved, dll)
            version, token = parsed
            candidates.append(
                _Candidate(
                    architecture=architecture,
                    version=version,
                    public_key_token=token,
                    path=dll,
                )
            )
    return candidates


def discover_gac_assemblies(
    *,
    assembly_names: Iterable[str],
    version: str | None = None,
    gac_roots: Sequence[Path] | None = None,
) -> dict[str, tuple[AssemblyIdentity, bytes]]:
    """Discover requested assemblies from trusted GAC roots.

    Returns a mapping of requested assembly name to its identity and original
    bytes. Duplicate reads are avoided by caching by resolved path.
    """
    roots = tuple(gac_roots) if gac_roots is not None else _default_gac_roots()
    if not roots:
        raise GacInventoryError("source_unavailable", "no GAC roots configured")

    for root in roots:
        _validate_root_syntax(Path(root))

    existing_roots: list[tuple[Path, Path, str]] = []
    for root in roots:
        path = Path(root)
        if not path.exists():
            continue
        if _is_link(path):
            raise GacInventoryError("unsafe_path", "linked GAC root is not allowed")
        _ensure_no_linked_ancestors(path)
        if not path.is_dir():
            continue
        existing_roots.append((path, path.resolve(), _architecture_for_root(path)))

    if not existing_roots:
        raise GacInventoryError("source_unavailable", "trusted GAC roots not found")

    names: list[str] = []
    for raw_name in assembly_names:
        if isinstance(raw_name, str) and raw_name.strip():
            name = raw_name.strip()
            if name not in names:
                names.append(name)

    read_cache: dict[Path, tuple[bytes, str]] = {}
    result: dict[str, tuple[AssemblyIdentity, bytes]] = {}
    for name in names:
        candidates = _collect_candidates(
            name=name,
            existing_roots=existing_roots,
            read_cache=read_cache,
        )
        if version is not None:
            candidates = [item for item in candidates if item.version == version]
        if not candidates:
            raise GacInventoryError(
                "version_not_found",
                f"assembly {name!r} with requested version is unavailable",
            )
        if version is None:
            distinct_versions = {item.version for item in candidates}
            if len(distinct_versions) > 1:
                raise GacInventoryError(
                    "ambiguous_version",
                    f"assembly {name!r} has multiple installed versions",
                )
        if len(candidates) > 1:
            distinct_paths = {item.path.resolve() for item in candidates}
            if len(distinct_paths) > 1:
                raise GacInventoryError(
                    "ambiguous_version",
                    f"assembly {name!r} matched multiple GAC entries",
                )
        candidates.sort(key=lambda item: (item.path.as_posix(),))
        chosen = candidates[0]
        resolved = chosen.path.resolve()
        cached = read_cache.get(resolved)
        if cached is None:
            root_resolved = next(
                resolved_root
                for root, resolved_root, _architecture in existing_roots
                if resolved.is_relative_to(resolved_root)
            )
            cached = _read_assembly(chosen.path, root_resolved)
            read_cache[resolved] = cached
        data, digest = cached
        identity = AssemblyIdentity(
            name=name,
            version=chosen.version,
            public_key_token=chosen.public_key_token,
            architecture=chosen.architecture,
            sha256=digest,
        )
        result[name] = (identity, data)
    return result


__all__ = [
    "GacInventoryError",
    "discover_gac_assemblies",
]
