"""Pure Product 360 request validation and independent section assembly.

This module performs no SQL, ODBC, filesystem, or SQLite I/O. It reuses the
existing ``MaterialRecord`` and ``PackagingLine`` models from
``plant_lookups`` and assembles bounded, JSON-safe responses from injected
read ports. Each child section is queried independently and never multiplied
into a cartesian product. Static ``kg:`` structural references are emitted as
constants; no Knowledge Graph database is opened.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from typing import Any

from .bounded_sql import serialize_safe_cell
from .plant_lookups import MaterialRecord

DEFAULT_MAX_CHILDREN = 50
MAX_CHILDREN_LIMIT = 200
DEFAULT_MAX_PAYLOAD_BYTES = 128 * 1024
MAX_CODE_LENGTH = 64

SECTION_STATUSES = (
    "available",
    "empty",
    "not_requested",
    "unavailable",
    "truncated",
    "unverified",
)
PRODUCT_360_OBSERVATION_WARNING = (
    "Product 360 sections are read via independent point-in-time queries and "
    "are not a single transactional snapshot; customer overrides are reported "
    "separately without applying unverified precedence rules."
)

_SECTION_NAMES = ("packaging", "customer_overrides", "content_specs", "layouts")
_TRIM_ORDER = ("layouts", "content_specs", "customer_overrides", "packaging")
_NARROW_BY_HINTS = {
    "packaging": ("max_children", "include_packaging"),
    "customer_overrides": ("customer_id", "max_children"),
    "content_specs": ("max_children", "include_content_specs"),
    "layouts": ("include_layouts", "max_children"),
}
_STATIC_GRAPH_REFS = (
    "kg:form:124",
    "kg:form:125",
    "kg:form:126",
    "kg:form:127",
    "kg:table:dbo.proc_materials",
    "kg:table:dbo.proc_packagingl",
    "kg:table:dbo.proc_materialc",
    "kg:table:dbo.proc_contentspecs",
    "kg:table:dbo.proc_layouts",
)
_STATIC_INCIDENT_HINTS = {
    "component": "product_360",
    "operation": "inspect_product",
}


class Product360ValidationError(ValueError):
    """Typed rejection for invalid Product 360 requests or bounds."""


@dataclass(frozen=True)
class Product360Request:
    material_id: int | None
    code: str | None
    customer_id: int | None
    include_packaging: bool
    include_content_specs: bool
    include_layouts: bool
    max_children: int


@dataclass(frozen=True)
class MaterialCandidate:
    material: int
    code: str | None
    extcode: str | None
    name: str | None
    active: bool
    matched_field: str


@dataclass(frozen=True)
class CustomerOverrideRecord:
    record_id: int | None
    material: int | None
    customer: int | None
    customer_code: str | None
    customer_name: str | None
    name: str | None
    active: bool | None
    custom_sapdescription1: str | None = None
    item_content_spec: int | None = None
    pack_content_spec: int | None = None
    layout_id: int | None = None
    bom: int | None = None


@dataclass(frozen=True)
class ContentSpecRecord:
    contentspec: int | None
    code: str | None
    name: str | None
    active: bool | None
    nominal_min: str | None = None
    nominal_max: str | None = None
    nominal_fix: str | None = None
    unit: str | None = None
    count_min: int | None = None
    count_max: int | None = None
    tare: str | None = None


@dataclass(frozen=True)
class LayoutSummaryRecord:
    layout: int | None
    code: str | None
    name: str | None
    active: bool | None
    media_type: int | None = None
    role: str | None = None


@dataclass(frozen=True)
class ChildFetchOutcome:
    status: str
    items: tuple[Any, ...] = ()
    truncated: bool = False
    truncation_reason: str | None = None
    narrow_by: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()


def _require_positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Product360ValidationError(f"{field} must be a positive integer")
    return value


def _require_bool(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise Product360ValidationError(f"{field} must be a boolean")
    return value


def validate_product_360_request(
    *,
    material_id: int | None = None,
    code: str | None = None,
    customer_id: int | None = None,
    include_packaging: bool = True,
    include_content_specs: bool = True,
    include_layouts: bool = False,
    max_children: int = DEFAULT_MAX_CHILDREN,
) -> Product360Request:
    """Validate an exact Product 360 selector and bounded section options."""
    parsed_material = None
    if material_id is not None:
        parsed_material = _require_positive_int(material_id, "material_id")

    parsed_code = None
    if code is not None:
        if not isinstance(code, str):
            raise Product360ValidationError("code must be a string")
        if any(
            unicodedata.category(char).startswith("C") for char in code
        ):
            raise Product360ValidationError(
                "code must not contain control characters"
            )
        stripped = code.strip()
        if not stripped:
            raise Product360ValidationError("code must not be empty")
        if len(stripped) > MAX_CODE_LENGTH:
            raise Product360ValidationError(
                f"code must not exceed {MAX_CODE_LENGTH} characters"
            )
        parsed_code = stripped

    if (parsed_material is None) == (parsed_code is None):
        raise Product360ValidationError(
            "provide exactly one of material_id or code"
        )

    parsed_customer = None
    if customer_id is not None:
        parsed_customer = _require_positive_int(customer_id, "customer_id")

    parsed_packaging = _require_bool(include_packaging, "include_packaging")
    parsed_specs = _require_bool(
        include_content_specs, "include_content_specs"
    )
    parsed_layouts = _require_bool(include_layouts, "include_layouts")

    if (
        isinstance(max_children, bool)
        or not isinstance(max_children, int)
        or not 1 <= max_children <= MAX_CHILDREN_LIMIT
    ):
        raise Product360ValidationError(
            f"max_children must be an integer between 1 and {MAX_CHILDREN_LIMIT}"
        )

    return Product360Request(
        material_id=parsed_material,
        code=parsed_code,
        customer_id=parsed_customer,
        include_packaging=parsed_packaging,
        include_content_specs=parsed_specs,
        include_layouts=parsed_layouts,
        max_children=max_children,
    )


def _payload_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: _payload_value(getattr(value, item.name))
            for item in fields(value)
        }
    if isinstance(value, Mapping):
        return {
            str(key): _payload_value(item_value)
            for key, item_value in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_payload_value(item) for item in value]
    return serialize_safe_cell(value)


def _query_filters(request: Product360Request) -> dict[str, Any]:
    return {
        "material_id": request.material_id,
        "code": request.code,
        "customer_id": request.customer_id,
        "include_packaging": request.include_packaging,
        "include_content_specs": request.include_content_specs,
        "include_layouts": request.include_layouts,
        "max_children": request.max_children,
    }


def _section_payload(
    *,
    status: str,
    items: Sequence[Any] = (),
    truncated: bool = False,
    truncation_reason: str | None = None,
    narrow_by: Sequence[str] = (),
    evidence_refs: Sequence[str] = (),
) -> dict[str, Any]:
    payload_items = [_payload_value(item) for item in items]
    return {
        "status": status,
        "returned_count": len(payload_items),
        "items": payload_items,
        "truncated": truncated,
        "truncation_reason": truncation_reason,
        "narrow_by": list(narrow_by),
        "evidence_refs": list(evidence_refs),
    }


def _not_requested_sections() -> dict[str, dict[str, Any]]:
    return {
        name: _section_payload(status="not_requested") for name in _SECTION_NAMES
    }


def _outcome_section(
    name: str,
    outcome: ChildFetchOutcome,
    request: Product360Request,
    warnings: list[str],
) -> dict[str, Any]:
    status = (
        outcome.status
        if outcome.status in SECTION_STATUSES
        else "unavailable"
    )
    items = list(outcome.items)
    truncated = bool(outcome.truncated)
    truncation_reason = outcome.truncation_reason

    if len(items) > request.max_children:
        items = items[: request.max_children]
        truncated = True
        truncation_reason = truncation_reason or "row_limit"

    if truncated and status in {"available", "empty"}:
        status = "truncated"
    elif status == "available" and not items:
        status = "empty"

    if status in {"unverified", "unavailable"}:
        warnings.append(
            f"Section '{name}' is {status}; other sections remain independent."
        )

    return _section_payload(
        status=status,
        items=items,
        truncated=truncated,
        truncation_reason=truncation_reason,
        narrow_by=outcome.narrow_by,
        evidence_refs=outcome.evidence_refs,
    )


def _encoded_payload_size(payload: Mapping[str, Any]) -> int:
    encoded = json.dumps(
        payload,
        indent=2,
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return len(encoded)


def _merge_hints(existing: Sequence[str], additions: Sequence[str]) -> list[str]:
    merged = list(existing)
    for hint in additions:
        if hint not in merged:
            merged.append(hint)
    return merged


def _narrow_by_hints(name: str, request: Product360Request) -> tuple[str, ...]:
    hints = _NARROW_BY_HINTS[name]
    if name == "customer_overrides" and request.customer_id is not None:
        return tuple(hint for hint in hints if hint != "customer_id")
    return hints


def _propagate_upstream_incomplete(
    sections: dict[str, dict[str, Any]],
    request: Product360Request,
    warnings: list[str],
) -> None:
    overrides = sections["customer_overrides"]
    if overrides["status"] == "unavailable":
        reason = "upstream_unavailable"
        state = "unavailable"
    elif overrides["truncated"] or overrides["status"] == "truncated":
        reason = "upstream_truncated"
        state = "truncated"
    else:
        return
    hints = (
        ("customer_id",)
        if request.customer_id is None
        else ("max_children",)
    )
    for name in ("content_specs", "layouts"):
        section = sections[name]
        if section["status"] == "not_requested":
            continue
        if section["status"] not in {"available", "empty", "truncated"}:
            continue
        section["status"] = "truncated"
        section["truncated"] = True
        if section["truncation_reason"] != "byte_limit":
            section["truncation_reason"] = reason
        section["narrow_by"] = _merge_hints(section["narrow_by"], hints)
        warning_text = (
            f"Section '{name}' may be incomplete because customer_overrides "
            f"was {state}; it reflects only the returned subset of customer "
            "overrides."
        )
        if warning_text not in warnings:
            warnings.append(warning_text)


def _trim_to_payload_budget(
    payload: dict[str, Any],
    max_payload_bytes: int,
    request: Product360Request,
) -> None:
    if _encoded_payload_size(payload) <= max_payload_bytes:
        return
    candidates = payload.get("candidates")
    if isinstance(candidates, list) and candidates:
        marked = False
        while (
            candidates
            and _encoded_payload_size(payload) > max_payload_bytes
        ):
            candidates.pop()
            if not marked:
                payload["candidates_truncated"] = True
                payload["truncation_reason"] = "byte_limit"
                marked = True
        if _encoded_payload_size(payload) <= max_payload_bytes:
            return
    for name in _TRIM_ORDER:
        section = payload["sections"][name]
        marked = False
        # ponytail: trim tail items per section and return narrow_by hints
        # instead of cursor pagination; add cursors only after adapters need it.
        while (
            section["items"]
            and _encoded_payload_size(payload) > max_payload_bytes
        ):
            section["items"].pop()
            section["returned_count"] = len(section["items"])
            if not marked:
                section["status"] = "truncated"
                section["truncated"] = True
                section["truncation_reason"] = "byte_limit"
                section["narrow_by"] = _merge_hints(
                    section["narrow_by"], _narrow_by_hints(name, request)
                )
                if name == "customer_overrides":
                    _propagate_upstream_incomplete(
                        payload["sections"], request, payload["warnings"]
                    )
                marked = True
        if _encoded_payload_size(payload) <= max_payload_bytes:
            return
    if _encoded_payload_size(payload) > max_payload_bytes:
        raise Product360ValidationError(
            "max_payload_bytes is too small for the minimal Product 360 "
            "response envelope"
        )


def _base_payload(
    *,
    status: str,
    request: Product360Request,
    material: Mapping[str, Any] | None,
    candidates: Sequence[MaterialCandidate],
    candidates_truncated: bool,
    sections: dict[str, dict[str, Any]],
    warnings: list[str],
    demo: bool,
) -> dict[str, Any]:
    return {
        "status": status,
        "demo": bool(demo),
        "truncation_reason": None,
        "query": _query_filters(request),
        "material": material,
        "candidates": [_payload_value(candidate) for candidate in candidates],
        "candidates_truncated": candidates_truncated,
        "sections": sections,
        "warnings": warnings,
        "graph_refs_mode": "static_structural_reference",
        "graph_refs": list(_STATIC_GRAPH_REFS),
        "incident_hints": dict(_STATIC_INCIDENT_HINTS),
    }


Callback = Callable[[MaterialRecord, Product360Request], ChildFetchOutcome]


def assemble_product_360(
    *,
    request: Product360Request,
    candidates: Sequence[MaterialCandidate],
    material: MaterialRecord | None,
    candidates_truncated: bool = False,
    fetch_packaging: Callback | None = None,
    fetch_customer_overrides: Callback | None = None,
    fetch_content_specs: Callback | None = None,
    fetch_layouts: Callback | None = None,
    demo: bool = False,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
) -> dict[str, Any]:
    """Assemble a bounded Product 360 response from independent read ports.

    Callbacks are invoked only after disambiguation succeeds and only for
    requested sections (customer overrides are always requested). They receive
    ``(material, request)`` and return one ``ChildFetchOutcome``.
    """
    if (
        isinstance(max_payload_bytes, bool)
        or not isinstance(max_payload_bytes, int)
        or max_payload_bytes < 1
    ):
        raise Product360ValidationError(
            "max_payload_bytes must be a positive integer"
        )

    warnings = [PRODUCT_360_OBSERVATION_WARNING]
    bounded_candidates = list(candidates[: request.max_children])
    truncated_candidates = bool(candidates_truncated) or (
        len(candidates) > request.max_children
    )

    if len(candidates) > 1 or truncated_candidates:
        warnings.append(
            "Material selector is ambiguous; no child sections were read."
        )
        if truncated_candidates:
            warnings.append(
                "Candidate material read was truncated; uniqueness could not "
                "be verified."
            )
        payload = _base_payload(
            status="ambiguous",
            request=request,
            material=None,
            candidates=bounded_candidates,
            candidates_truncated=truncated_candidates,
            sections=_not_requested_sections(),
            warnings=warnings,
            demo=demo,
        )
        _trim_to_payload_budget(payload, max_payload_bytes, request)
        return payload

    if material is None:
        warnings.append(
            "Material was not found; no child sections were read."
        )
        payload = _base_payload(
            status="not_found",
            request=request,
            material=None,
            candidates=[],
            candidates_truncated=False,
            sections=_not_requested_sections(),
            warnings=warnings,
            demo=demo,
        )
        _trim_to_payload_budget(payload, max_payload_bytes, request)
        return payload

    callbacks: dict[str, Callback | None] = {
        "packaging": fetch_packaging,
        "customer_overrides": fetch_customer_overrides,
        "content_specs": fetch_content_specs,
        "layouts": fetch_layouts,
    }
    requested = {
        "packaging": request.include_packaging,
        "customer_overrides": True,
        "content_specs": request.include_content_specs,
        "layouts": request.include_layouts,
    }

    sections: dict[str, dict[str, Any]] = {}
    for name in _SECTION_NAMES:
        if not requested[name]:
            sections[name] = _section_payload(status="not_requested")
            continue
        callback = callbacks[name]
        if callback is None:
            warnings.append(
                f"Section '{name}' is unavailable; other sections remain independent."
            )
            sections[name] = _section_payload(status="unavailable")
            continue
        outcome = callback(material, request)
        sections[name] = _outcome_section(name, outcome, request, warnings)

    _propagate_upstream_incomplete(sections, request, warnings)

    # ponytail: keep customer overrides as a separate section; add a
    # precedence solver only after the business rules are explicitly verified.
    payload = _base_payload(
        status="ok",
        request=request,
        material=_payload_value(material),
        candidates=[],
        candidates_truncated=False,
        sections=sections,
        warnings=warnings,
        demo=demo,
    )
    _trim_to_payload_budget(payload, max_payload_bytes, request)
    return payload
