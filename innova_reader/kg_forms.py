"""Pure-domain static WinForms assembly binding resolution.

This module contains immutable value objects and deterministic resolution logic
only. It performs no filesystem, network, database, or CLR access.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Mapping, Sequence

BINDING_ROLES = ("primary", "detail", "info_join", "one_to_one", "lookup")
BINDING_ORIGINS = ("direct", "inherited", "helper", "composed")
RESOLUTION_STATUSES = (
    "resolved",
    "partial",
    "unsupported",
    "ambiguous",
    "type_not_found",
    "assembly_mismatch",
    "catalog_miss",
    "version_unverified",
    "source_unavailable",
)
PRIVACY_DENY_TABLES = frozenset({"dbo.base_employees", "dbo.base_groupmembers"})

_ROLE_RANK = {role: index for index, role in enumerate(BINDING_ROLES)}
_ORIGIN_RANK = {origin: index for index, origin in enumerate(BINDING_ORIGINS)}
_MAX_INHERITANCE_DEPTH = 16
_TRAILING_DIGITS_RE = re.compile(r"\d+$")
_ALL_FACT_KINDS = frozenset(
    {
        "grid_root_name",
        "table_name",
        "base_table_name",
        "record_type",
        "register_descriptor",
        "active_data_descriptor",
        "relation",
        "info_join",
        "one_to_one_join",
        "lookup_table",
        "null_nested_grid",
        "composed_controller",
    }
)
_DESCRIPTOR_FACT_KINDS = frozenset(
    {
        "table_name",
        "base_table_name",
        "record_type",
        "register_descriptor",
        "active_data_descriptor",
    }
)
ALLOWED_REASON_CODES = frozenset(
    {
        "unresolved_alias",
        "unresolved_lookup",
        "base_table_conflict",
        "unmatched_relation",
        "null_nested_grid",
        "inheritance_cycle",
        "privacy_suppressed",
        "root_unresolved",
    }
)
_DIAGNOSTIC_GAPS = ALLOWED_REASON_CODES


@dataclass(frozen=True)
class AssemblyIdentity:
    name: str
    version: str
    public_key_token: str | None
    architecture: str
    sha256: str


@dataclass(frozen=True)
class DescriptorFact:
    declaring_type: str
    field_identity: str
    fact_kind: str
    target_identifier: str | None = None
    related_field_identity: str | None = None
    provenance: str = ""


@dataclass(frozen=True)
class ControllerFactSet:
    controller_type: str
    assembly_name: str
    base_type: str | None
    facts: tuple[DescriptorFact, ...]


@dataclass(frozen=True)
class FormBinding:
    form_id: str
    table_id: str
    role: str
    origin: str
    parent_table_id: str | None
    record_type: str | None
    evidence_ref: str


@dataclass(frozen=True)
class FormResolution:
    form_id: str
    controller_type: str
    status: str
    bindings: tuple[FormBinding, ...]
    reason_codes: tuple[str, ...]
    assembly_identity: AssemblyIdentity | None
    catalog_compatibility: str = "unverified"
    primary_table: str | None = None
    detail_count: int = 0
    lookup_count: int = 0


def _normalize_table(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned.startswith("dbo."):
        return cleaned
    if "." in cleaned:
        return cleaned
    return f"dbo.{cleaned}"


def _normalize_catalog(catalog_tables: frozenset[str]) -> frozenset[str]:
    normalized = set()
    for table in catalog_tables:
        value = _normalize_table(table)
        if value is not None:
            normalized.add(value)
    return frozenset(normalized)


def _normalize_privacy(deny_tables: frozenset[str]) -> frozenset[str]:
    normalized = set()
    for table in deny_tables:
        value = _normalize_table(table)
        if value is not None:
            normalized.add(value)
    return frozenset(normalized)


def _clean_type_name(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if "/" in cleaned:
        cleaned = cleaned.replace("/", ".")
    return cleaned


def _short_type_name(value: str | None) -> str:
    cleaned = _clean_type_name(value)
    if "." in cleaned:
        return cleaned.rsplit(".", 1)[1]
    return cleaned


def _resolve_table_ref(
    ref: str | None,
    fact_declaring_type: str,
    descriptor_targets: Mapping[tuple[str, str], str],
    global_targets: Mapping[str, tuple[str, ...]],
) -> str | None:
    if ref is None:
        return None
    cleaned = ref.strip()
    if not cleaned:
        return None
    key = (fact_declaring_type, cleaned)
    if key in descriptor_targets:
        return descriptor_targets[key]
    matches = global_targets.get(cleaned)
    if matches and len(matches) == 1:
        return matches[0]
    return _normalize_table(cleaned)


def _field_is_descriptor_ref(
    ref: str | None,
    fact_declaring_type: str,
    descriptor_targets: Mapping[tuple[str, str], str],
    global_targets: Mapping[str, tuple[str, ...]],
) -> bool:
    if not isinstance(ref, str):
        return False
    if (fact_declaring_type, ref) in descriptor_targets:
        return True
    matches = global_targets.get(ref)
    return bool(matches and len(matches) == 1)


def _origin_for_fact(fact: DescriptorFact, controller_type: str) -> str:
    kind = fact.fact_kind
    if kind == "composed_controller":
        return "composed"
    provenance = (fact.provenance or "").lower()
    if "helper" in provenance:
        return "helper"
    if "composed" in provenance:
        return "composed"
    if fact.declaring_type and _short_type_name(
        fact.declaring_type
    ) != _short_type_name(controller_type):
        return "inherited"
    return "direct"


def _evidence_ref(
    extractor_version: str,
    assembly_sha256: str,
    controller_type: str,
    role: str,
    table_id: str,
    parent_table_id: str | None,
    record_type: str | None,
) -> str:
    payload = [
        extractor_version,
        assembly_sha256,
        controller_type,
        role,
        table_id,
        parent_table_id,
        record_type,
    ]
    canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("ascii")).hexdigest()[:24]
    return f"wf:{digest}"


class _DescriptorState:
    def __init__(self, key: tuple[str, str]) -> None:
        self.key = key
        self.table_names: set[str] = set()
        self.base_table_names: set[str] = set()
        self.record_types: set[str] = set()
        self.registered = False

    @property
    def table_name(self) -> str | None:
        if not self.table_names:
            return None
        if len(self.table_names) == 1:
            return next(iter(self.table_names))
        return sorted(self.table_names)[0]

    @property
    def base_table_name(self) -> str | None:
        if not self.base_table_names:
            return None
        return sorted(self.base_table_names)[0]

    @property
    def record_type(self) -> str | None:
        if not self.record_types:
            return None
        return sorted(self.record_types)[0]

    @property
    def table_ambiguous(self) -> bool:
        return len(self.table_names) > 1


def _error_resolution(
    form_id: str,
    controller_type: str,
    status: str,
    assembly_identity: AssemblyIdentity | None,
    reason_codes: Sequence[str] = (),
) -> FormResolution:
    return FormResolution(
        form_id=form_id,
        controller_type=controller_type or "",
        status=status,
        bindings=(),
        reason_codes=tuple(sorted(set(reason_codes))),
        assembly_identity=assembly_identity,
    )


def _find_factset(
    controller_type: str,
    controller_facts_by_type: Mapping[str, ControllerFactSet],
) -> ControllerFactSet | None:
    direct = controller_facts_by_type.get(controller_type)
    if direct is not None:
        return direct
    simple = controller_type.rsplit(".", 1)[-1]
    matches: dict[int, ControllerFactSet] = {}
    for key, value in controller_facts_by_type.items():
        if (
            value.controller_type == controller_type
            or value.controller_type.rsplit(".", 1)[-1] == simple
            or key.rsplit(".", 1)[-1] == simple
        ):
            matches[id(value)] = value
    if len(matches) == 1:
        return next(iter(matches.values()))
    return None


def resolve_form_bindings(
    *,
    form_id: str,
    declared_assembly: str | None,
    controller_type: str | None,
    controller_facts_by_type: Mapping[str, ControllerFactSet],
    catalog_tables: frozenset[str],
    assembly_identity: AssemblyIdentity | None,
    record_type_tables: Mapping[str, str] | None = None,
    extractor_version: str = "0.1.0",
    privacy_deny_tables: frozenset[str] = PRIVACY_DENY_TABLES,
) -> FormResolution:
    """Resolve one form controller to deterministic table bindings.

    Resolution is intentionally evidence-driven: descriptor order never selects
    the root, inheritance is additive, and unknown aliases are never guessed by
    stripping numeric suffixes.
    """
    if assembly_identity is None:
        return _error_resolution(
            form_id, controller_type or "", "source_unavailable", None
        )
    if not controller_type:
        return _error_resolution(
            form_id, "", "type_not_found", assembly_identity
        )

    primary_factset = controller_facts_by_type.get(controller_type)
    if primary_factset is None:
        simple = (
            controller_type.rsplit(".", 1)[-1]
            if "." in controller_type
            else controller_type
        )
        candidate_map: dict[int, ControllerFactSet] = {}
        for key, value in controller_facts_by_type.items():
            if (
                value.controller_type == controller_type
                or key == controller_type
                or value.controller_type.rsplit(".", 1)[-1] == simple
                or key.rsplit(".", 1)[-1] == simple
            ):
                candidate_map[id(value)] = value
        candidates = list(candidate_map.values())
        if not candidates:
            return _error_resolution(
                form_id, controller_type, "type_not_found", assembly_identity
            )
        matching = [
            value
            for value in candidates
            if not declared_assembly
            or value.assembly_name == declared_assembly
        ]
        if not matching:
            return _error_resolution(
                form_id, controller_type, "assembly_mismatch", assembly_identity
            )
        if len(matching) > 1:
            return _error_resolution(
                form_id, controller_type, "ambiguous", assembly_identity
            )
        primary_factset = matching[0]
    elif declared_assembly and primary_factset.assembly_name != declared_assembly:
        return _error_resolution(
            form_id, controller_type, "assembly_mismatch", assembly_identity
        )

    reasons: set[str] = set()
    chain: list[ControllerFactSet] = []
    seen_types: set[str] = set()
    current: str | None = controller_type
    while current is not None and len(chain) < _MAX_INHERITANCE_DEPTH:
        if current in seen_types:
            reasons.add("inheritance_cycle")
            break
        seen_types.add(current)
        factset = (
            primary_factset
            if current == controller_type
            else _find_factset(current, controller_facts_by_type)
        )
        if factset is None:
            break
        chain.append(factset)
        base_type = factset.base_type
        if not base_type:
            current = None
        else:
            current = base_type
    if current is not None and len(chain) >= _MAX_INHERITANCE_DEPTH:
        # A base pointer still exists after the cap: stop deterministically.
        reasons.add("inheritance_cycle")

    all_facts: list[DescriptorFact] = []
    for factset in chain:
        all_facts.extend(factset.facts)

    descriptors: dict[tuple[str, str], _DescriptorState] = {}
    for fact in all_facts:
        if fact.fact_kind not in _DESCRIPTOR_FACT_KINDS:
            continue
        key = (fact.declaring_type, fact.field_identity)
        state = descriptors.get(key)
        if state is None:
            state = _DescriptorState(key)
            descriptors[key] = state
        target = _normalize_table(fact.target_identifier)
        if fact.fact_kind == "table_name" and target:
            state.table_names.add(target)
        elif fact.fact_kind == "base_table_name" and target:
            state.base_table_names.add(target)
        elif fact.fact_kind == "record_type" and isinstance(
            fact.target_identifier, str
        ) and fact.target_identifier.strip():
            state.record_types.add(fact.target_identifier.strip())
        elif fact.fact_kind in ("register_descriptor", "active_data_descriptor"):
            state.registered = True
            # Registration facts may reference a descriptor via target_identifier.
            alternate = fact.target_identifier
            if alternate and alternate != fact.field_identity:
                alt_key = (fact.declaring_type, alternate)
                alt_state = descriptors.get(alt_key)
                if alt_state is None:
                    alt_state = _DescriptorState(alt_key)
                    descriptors[alt_key] = alt_state
                alt_state.registered = True

    if not descriptors:
        return _error_resolution(
            form_id, controller_type, "unsupported", assembly_identity
        )

    # Propagate registrations that appear after their descriptor facts.
    registration_aliases: set[tuple[str, str]] = set()
    registration_fields: set[str] = set()
    for fact in all_facts:
        if fact.fact_kind not in ("register_descriptor", "active_data_descriptor"):
            continue
        if fact.field_identity:
            registration_fields.add(fact.field_identity)
            registration_aliases.add((fact.declaring_type, fact.field_identity))
        if fact.target_identifier:
            registration_fields.add(fact.target_identifier)
            registration_aliases.add((fact.declaring_type, fact.target_identifier))
    any_registered = bool(registration_aliases)

    for key, state in descriptors.items():
        if key in registration_aliases or state.key[1] in registration_fields:
            state.registered = True

    def is_active(state: _DescriptorState) -> bool:
        if not any_registered:
            return True
        return state.registered

    catalog_normalized = _normalize_catalog(catalog_tables)
    record_type_tables = record_type_tables or {}
    record_type_table_map = {
        str(record_type): _normalize_table(table)
        for record_type, table in record_type_tables.items()
        if isinstance(record_type, str)
        and isinstance(table, str)
        and _normalize_table(table) is not None
    }

    # Conflict diagnostics are evaluated across inherited and direct descriptors.
    for state in descriptors.values():
        table = state.table_name
        base_table = state.base_table_name
        if table and base_table and table != base_table:
            reasons.add("base_table_conflict")

    descriptor_targets: dict[tuple[str, str], str] = {}
    global_target_map: dict[str, list[str]] = {}
    for key, state in descriptors.items():
        table = state.table_name
        if not table:
            continue
        descriptor_targets[key] = table
        global_target_map.setdefault(key[1], []).append(table)
    global_targets: dict[str, tuple[str, ...]] = {
        field: tuple(sorted(set(tables)))
        for field, tables in global_target_map.items()
    }

    grid_facts = [
        fact
        for fact in all_facts
        if fact.fact_kind == "grid_root_name"
        and isinstance(fact.target_identifier, str)
        and fact.target_identifier.strip()
    ]
    null_grid_facts = [
        fact
        for fact in all_facts
        if fact.fact_kind == "null_nested_grid"
        or (
            fact.fact_kind == "grid_root_name"
            and (not isinstance(fact.target_identifier, str)
                 or not fact.target_identifier.strip())
        )
    ]
    has_null_grid = bool(null_grid_facts)

    if not grid_facts:
        if has_null_grid:
            reasons.add("null_nested_grid")
            return _error_resolution(
                form_id,
                controller_type,
                "ambiguous",
                assembly_identity,
                reasons,
            )
        reasons.add("root_unresolved")
        return _error_resolution(
            form_id, controller_type, "ambiguous", assembly_identity, reasons
        )

    grid_literals = {
        _normalize_table(fact.target_identifier) for fact in grid_facts
    }
    grid_literals.discard(None)
    if len(grid_literals) > 1:
        return _error_resolution(
            form_id, controller_type, "ambiguous", assembly_identity, reasons
        )
    grid_literal = next(iter(grid_literals))
    matching_descriptors: list[_DescriptorState] = []
    for state in descriptors.values():
        if not is_active(state):
            continue
        if state.table_ambiguous:
            return _error_resolution(
                form_id, controller_type, "ambiguous", assembly_identity, reasons
            )
        table = state.table_name
        if not table or table != grid_literal:
            continue
        record_type = state.record_type
        if record_type and record_type in record_type_table_map:
            if record_type_table_map[record_type] != table:
                continue
        matching_descriptors.append(state)

    if len(matching_descriptors) != 1:
        return _error_resolution(
            form_id, controller_type, "ambiguous", assembly_identity, reasons
        )

    root_state = matching_descriptors[0]
    root_table = root_state.table_name
    assert root_table is not None
    root_record_type = root_state.record_type
    if root_table not in catalog_normalized:
        return _error_resolution(
            form_id, controller_type, "catalog_miss", assembly_identity
        )

    if has_null_grid:
        reasons.add("null_nested_grid")

    primary_origin = "direct"
    for fact in all_facts:
        if fact.fact_kind == "table_name" and (
            fact.declaring_type,
            fact.field_identity,
        ) == root_state.key:
            primary_origin = _origin_for_fact(fact, controller_type)
            break

    # Candidate insertion: table_id -> dict with role etc.
    candidates: dict[str, dict[str, object]] = {}

    def add_candidate(
        table_id: str,
        role: str,
        origin: str,
        parent_table_id: str | None,
        record_type: str | None,
    ) -> None:
        new_rank = _ROLE_RANK[role]
        new_parent = parent_table_id or ""
        new_origin = _ORIGIN_RANK.get(origin, len(_ORIGIN_RANK))
        existing = candidates.get(table_id)
        if existing is not None:
            old_rank = _ROLE_RANK[str(existing["role"])]
            old_parent = str(existing["parent_table_id"] or "")
            old_origin = _ORIGIN_RANK.get(str(existing["origin"]), len(_ORIGIN_RANK))
            if (new_rank, new_parent, new_origin) >= (old_rank, old_parent, old_origin):
                return
        candidates[table_id] = {
            "role": role,
            "origin": origin,
            "parent_table_id": parent_table_id,
            "record_type": record_type,
        }

    add_candidate(
        root_table,
        "primary",
        primary_origin,
        None,
        root_record_type,
    )

    def table_record_type_for(table_id: str) -> str | None:
        for descriptor_target_key, descriptor_target in descriptor_targets.items():
            if descriptor_target == table_id:
                state = descriptors.get(descriptor_target_key)
                if state is not None and state.record_type:
                    return state.record_type
        return None

    # Relations form a deterministic, cycle-safe graph rooted at the primary table.
    relation_facts = [fact for fact in all_facts if fact.fact_kind == "relation"]
    edges: dict[tuple[str, str], tuple[str, int, int]] = {}
    for fact in relation_facts:
        child_ref = fact.target_identifier
        parent_ref = fact.related_field_identity
        if not parent_ref and _field_is_descriptor_ref(
            fact.field_identity,
            fact.declaring_type,
            descriptor_targets,
            global_targets,
        ):
            parent_ref = fact.field_identity
        child_table = _resolve_table_ref(
            child_ref, fact.declaring_type, descriptor_targets, global_targets
        )
        parent_table = _resolve_table_ref(
            parent_ref, fact.declaring_type, descriptor_targets, global_targets
        )
        if not child_table or not parent_table:
            reasons.add("unmatched_relation")
            continue
        if child_table == parent_table:
            # Self-relation inside a nested grid does not add a new table.
            continue
        if child_table not in catalog_normalized or parent_table not in catalog_normalized:
            if (
                child_table
                and _TRAILING_DIGITS_RE.search(child_table.rsplit(".", 1)[-1])
            ) or (
                parent_table
                and _TRAILING_DIGITS_RE.search(parent_table.rsplit(".", 1)[-1])
            ):
                reasons.add("unresolved_alias")
            reasons.add("unmatched_relation")
            continue
        origin = _origin_for_fact(fact, controller_type)
        edge_rank = (
            origin,
            _ORIGIN_RANK.get(origin, len(_ORIGIN_RANK)),
            0,
        )
        key = (parent_table, child_table)
        existing_edge = edges.get(key)
        if existing_edge is None or edge_rank[1] < existing_edge[1]:
            edges[key] = (origin, edge_rank[1], 0)

    adjacency: dict[str, list[str]] = {}
    for (parent_table, child_table) in sorted(edges):
        adjacency.setdefault(parent_table, []).append(child_table)
    visited = {root_table}
    queue: deque[str] = deque([root_table])
    discovered_via_relation: set[str] = set()
    while queue:
        current_table = queue.popleft()
        for child in sorted(adjacency.get(current_table, ())):
            if child in visited:
                continue
            visited.add(child)
            discovered_via_relation.add(child)
            origin = edges[(current_table, child)][0]
            add_candidate(
                child,
                "detail",
                origin,
                current_table,
                table_record_type_for(child),
            )
            queue.append(child)

    secondary_specs = (
        ("info_join", "info_join"),
        ("one_to_one_join", "one_to_one"),
        ("lookup_table", "lookup"),
    )
    for fact_kind, role in secondary_specs:
        for fact in all_facts:
            if fact.fact_kind != fact_kind:
                continue
            target_ref = fact.target_identifier
            if not target_ref:
                if role == "lookup":
                    reasons.add("unresolved_lookup")
                else:
                    reasons.add("unmatched_relation")
                continue
            target_table = _resolve_table_ref(
                target_ref, fact.declaring_type, descriptor_targets, global_targets
            )
            if not target_table:
                if role == "lookup":
                    reasons.add("unresolved_lookup")
                else:
                    reasons.add("unmatched_relation")
                continue
            if target_table not in catalog_normalized:
                trailing = _TRAILING_DIGITS_RE.search(
                    target_table.rsplit(".", 1)[-1]
                )
                if trailing:
                    reasons.add("unresolved_alias")
                if role == "lookup":
                    reasons.add("unresolved_lookup")
                else:
                    reasons.add("unmatched_relation")
                continue
            parent_table: str | None
            if role == "lookup":
                parent_ref = fact.related_field_identity
                parent_table = (
                    _resolve_table_ref(
                        parent_ref,
                        fact.declaring_type,
                        descriptor_targets,
                        global_targets,
                    )
                    if parent_ref
                    else None
                )
                if parent_table and parent_table not in catalog_normalized:
                    parent_table = None
            else:
                parent_ref = fact.related_field_identity
                if parent_ref:
                    parent_table = _resolve_table_ref(
                        parent_ref,
                        fact.declaring_type,
                        descriptor_targets,
                        global_targets,
                    )
                    if parent_table not in catalog_normalized:
                        parent_table = root_table
                else:
                    parent_table = root_table
            add_candidate(
                target_table,
                role,
                _origin_for_fact(fact, controller_type),
                parent_table,
                table_record_type_for(target_table),
            )

    # Composed controllers are never promoted to the primary binding.
    for fact in all_facts:
        if fact.fact_kind != "composed_controller":
            continue
        target_ref = fact.target_identifier or fact.related_field_identity
        if not target_ref:
            continue
        target_table = _resolve_table_ref(
            target_ref, fact.declaring_type, descriptor_targets, global_targets
        )
        if not target_table or target_table == root_table:
            continue
        if target_table not in catalog_normalized:
            if _TRAILING_DIGITS_RE.search(target_table.rsplit(".", 1)[-1]):
                reasons.add("unresolved_alias")
            reasons.add("unmatched_relation")
            continue
        add_candidate(
            target_table,
            "detail",
            "composed",
            root_table,
            table_record_type_for(target_table),
        )

    # Pre-publication privacy filter suppresses denied tables and transitive orphans.
    deny_normalized = _normalize_privacy(privacy_deny_tables)
    filtered_candidates: dict[str, dict[str, object]] = {}
    if root_table in deny_normalized:
        reasons.add("privacy_suppressed")
    else:
        non_denied: dict[str, dict[str, object]] = {}
        for table_id, candidate in candidates.items():
            parent_value = candidate.get("parent_table_id")
            normalized_parent = (
                _normalize_table(parent_value)
                if isinstance(parent_value, str)
                else None
            )
            if table_id in deny_normalized or (
                normalized_parent is not None
                and normalized_parent in deny_normalized
            ):
                reasons.add("privacy_suppressed")
                continue
            non_denied[table_id] = candidate
        reachable: set[str] = {root_table} if root_table in non_denied else set()
        changed = True
        while changed:
            changed = False
            for table_id, candidate in non_denied.items():
                if table_id in reachable or candidate.get("role") != "detail":
                    continue
                parent_value = candidate.get("parent_table_id")
                normalized_parent = (
                    _normalize_table(parent_value)
                    if isinstance(parent_value, str)
                    else None
                )
                if normalized_parent in reachable:
                    reachable.add(table_id)
                    changed = True
        for table_id, candidate in non_denied.items():
            role = candidate.get("role")
            parent_value = candidate.get("parent_table_id")
            normalized_parent = (
                _normalize_table(parent_value)
                if isinstance(parent_value, str)
                else None
            )
            if role == "primary":
                if table_id in reachable:
                    filtered_candidates[table_id] = candidate
                else:
                    reasons.add("privacy_suppressed")
            elif role == "detail":
                if table_id in reachable:
                    filtered_candidates[table_id] = candidate
                else:
                    reasons.add("privacy_suppressed")
            elif normalized_parent is None or normalized_parent in reachable:
                filtered_candidates[table_id] = candidate
            else:
                reasons.add("privacy_suppressed")

    bindings: list[FormBinding] = []
    for table_id, candidate in filtered_candidates.items():
        role = str(candidate["role"])
        origin = str(candidate["origin"])
        parent_table_id = candidate["parent_table_id"]
        record_type = candidate["record_type"]
        evidence_ref = _evidence_ref(
            extractor_version,
            assembly_identity.sha256,
            controller_type,
            role,
            table_id,
            parent_table_id if isinstance(parent_table_id, str) else None,
            record_type if isinstance(record_type, str) else None,
        )
        bindings.append(
            FormBinding(
                form_id=form_id,
                table_id=table_id,
                role=role,
                origin=origin,
                parent_table_id=parent_table_id
                if isinstance(parent_table_id, str)
                else None,
                record_type=record_type
                if isinstance(record_type, str)
                else None,
                evidence_ref=evidence_ref,
            )
        )
    bindings.sort(
        key=lambda binding: (
            _ROLE_RANK[binding.role],
            binding.table_id,
            binding.parent_table_id or "",
        )
    )

    primary_present = any(binding.role == "primary" for binding in bindings)
    primary_table = root_table if primary_present else None
    detail_count = sum(1 for binding in bindings if binding.role == "detail")
    lookup_count = sum(1 for binding in bindings if binding.role == "lookup")

    allowed_reasons = {
        reason for reason in reasons if reason in ALLOWED_REASON_CODES
    }
    diagnostic_gaps = allowed_reasons & _DIAGNOSTIC_GAPS
    if diagnostic_gaps or not primary_present:
        status = "partial"
    else:
        status = "resolved"

    return FormResolution(
        form_id=form_id,
        controller_type=controller_type,
        status=status,
        bindings=tuple(bindings),
        reason_codes=tuple(sorted(allowed_reasons)),
        assembly_identity=assembly_identity,
        catalog_compatibility="unverified",
        primary_table=primary_table,
        detail_count=detail_count,
        lookup_count=lookup_count,
    )


__all__ = [
    "ALLOWED_REASON_CODES",
    "BINDING_ORIGINS",
    "BINDING_ROLES",
    "PRIVACY_DENY_TABLES",
    "RESOLUTION_STATUSES",
    "AssemblyIdentity",
    "ControllerFactSet",
    "DescriptorFact",
    "FormBinding",
    "FormResolution",
    "resolve_form_bindings",
]
