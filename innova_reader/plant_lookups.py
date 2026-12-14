"""Pure validation and views for bounded operational plant lookups.

This module performs no I/O. It validates caller filters and pagination before
any catalog read and shapes bounded, JSON-safe responses for materials,
orders and lots sourced from the historical replica.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
MAX_TEXT_LENGTH = 128
MAX_LINES_PER_ORDER = 100
REPLICA_WARNING = (
    "Read-only historical replica data; verify live Innova before operational changes."
)

JsonScalar = str | int | float | bool | None


class PlantLookupError(ValueError):
    """Typed rejection for invalid plant lookup requests."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class MaterialLookupRequest:
    material: int | None
    code: str | None
    query: str | None
    active_only: bool
    include_packaging: bool
    page: int
    page_size: int


@dataclass(frozen=True)
class OrderLookupRequest:
    order: int | None
    code: str | None
    material: int | None
    material_code: str | None
    query: str | None
    active_only: bool
    include_lines: bool
    page: int
    page_size: int


@dataclass(frozen=True)
class LotLookupRequest:
    lot: int | None
    code: str | None
    query: str | None
    active_only: bool
    page: int
    page_size: int


@dataclass(frozen=True)
class PackagingLine:
    sequence: JsonScalar
    packaging_material: JsonScalar
    packaging_code: JsonScalar
    packaging_name: JsonScalar
    count: JsonScalar
    custom_pkweight: JsonScalar
    custom_istare: JsonScalar
    packaging_pkweight: JsonScalar


@dataclass(frozen=True)
class MaterialRecord:
    material: JsonScalar
    code: JsonScalar
    name: JsonScalar
    shname: JsonScalar
    extcode: JsonScalar
    active: bool
    systemtype: JsonScalar
    materialtype: JsonScalar
    materialtype_name: JsonScalar
    bom: JsonScalar
    bom_code: JsonScalar
    bom_name: JsonScalar
    pkweight: JsonScalar
    pieceweight: JsonScalar
    packsize: JsonScalar
    stacksize: JsonScalar
    palletpsize: JsonScalar
    palletssize: JsonScalar
    pklength: JsonScalar
    pkwidth: JsonScalar
    pkheight: JsonScalar
    barcode: JsonScalar
    itlabels: JsonScalar
    pklabels: JsonScalar
    stlabels: JsonScalar
    palabels: JsonScalar
    expire1: JsonScalar
    expire2: JsonScalar
    expire3: JsonScalar
    modified: JsonScalar
    packaging: tuple[PackagingLine, ...] = ()


@dataclass(frozen=True)
class OrderLineRecord:
    sequence: JsonScalar
    material: JsonScalar
    material_code: JsonScalar
    material_name: JsonScalar
    olstatus: JsonScalar
    amount: JsonScalar
    curamount: JsonScalar
    pndamount: JsonScalar
    completepercentage: JsonScalar
    sourcelot: JsonScalar
    bom: JsonScalar
    prdaymin: JsonScalar
    prdaymax: JsonScalar
    expire1: JsonScalar
    packsize: JsonScalar


@dataclass(frozen=True)
class OrderRecord:
    order: JsonScalar
    code: JsonScalar
    name: JsonScalar
    extcode: JsonScalar
    active: bool
    orderstatus: JsonScalar
    ordertype: JsonScalar
    priority: JsonScalar
    validfrom: JsonScalar
    validto: JsonScalar
    begtime: JsonScalar
    endtime: JsonScalar
    dispatchtime: JsonScalar
    amount: JsonScalar
    curamount: JsonScalar
    pndamount: JsonScalar
    completepercentage: JsonScalar
    modified: JsonScalar
    lines: tuple[OrderLineRecord, ...] = ()
    lines_truncated: bool = False


@dataclass(frozen=True)
class LotRecord:
    lot: JsonScalar
    code: JsonScalar
    name: JsonScalar
    shname: JsonScalar
    extcode: JsonScalar
    active: bool
    lotstatus: JsonScalar
    lottype: JsonScalar
    created: JsonScalar
    modified: JsonScalar
    begtime: JsonScalar
    endtime: JsonScalar
    validfrom: JsonScalar
    validto: JsonScalar
    bom: JsonScalar
    expectedcount: JsonScalar
    currentcount: JsonScalar
    cus_ncert: JsonScalar
    plot: JsonScalar


def _parse_positive_int(value: object, *, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PlantLookupError(
            "invalid_filter", f"{field} must be a positive integer"
        )
    return value


def _parse_text(value: object, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PlantLookupError("invalid_filter", f"{field} must be a string")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise PlantLookupError(
            "invalid_filter", f"{field} must not contain control characters"
        )
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_TEXT_LENGTH:
        raise PlantLookupError(
            "invalid_filter",
            f"{field} must not exceed {MAX_TEXT_LENGTH} characters",
        )
    return stripped


def _parse_bool(value: object, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise PlantLookupError("invalid_filter", f"{field} must be a boolean")
    return value


def _parse_pagination(page: object, page_size: object) -> tuple[int, int]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise PlantLookupError(
            "invalid_pagination",
            "page must be an integer greater than or equal to 1",
        )
    if (
        isinstance(page_size, bool)
        or not isinstance(page_size, int)
        or not 1 <= page_size <= MAX_PAGE_SIZE
    ):
        raise PlantLookupError(
            "invalid_pagination",
            f"page_size must be between 1 and {MAX_PAGE_SIZE}",
        )
    return page, page_size


def parse_material_request(
    *,
    material: int | None = None,
    code: str | None = None,
    query: str | None = None,
    active_only: bool = True,
    include_packaging: bool = True,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> MaterialLookupRequest:
    """Validate material lookup filters and pagination."""
    parsed_material = _parse_positive_int(material, field="material")
    parsed_code = _parse_text(code, field="code")
    parsed_query = _parse_text(query, field="query")
    parsed_active = _parse_bool(active_only, field="active_only")
    parsed_packaging = _parse_bool(
        include_packaging, field="include_packaging"
    )
    parsed_page, parsed_page_size = _parse_pagination(page, page_size)
    return MaterialLookupRequest(
        material=parsed_material,
        code=parsed_code,
        query=parsed_query,
        active_only=parsed_active,
        include_packaging=parsed_packaging,
        page=parsed_page,
        page_size=parsed_page_size,
    )


def parse_order_request(
    *,
    order: int | None = None,
    code: str | None = None,
    material: int | None = None,
    material_code: str | None = None,
    query: str | None = None,
    active_only: bool = True,
    include_lines: bool = True,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> OrderLookupRequest:
    """Validate order lookup filters and pagination."""
    parsed_order = _parse_positive_int(order, field="order")
    parsed_code = _parse_text(code, field="code")
    parsed_material = _parse_positive_int(material, field="material")
    parsed_material_code = _parse_text(material_code, field="material_code")
    parsed_query = _parse_text(query, field="query")
    parsed_active = _parse_bool(active_only, field="active_only")
    parsed_lines = _parse_bool(include_lines, field="include_lines")
    parsed_page, parsed_page_size = _parse_pagination(page, page_size)
    return OrderLookupRequest(
        order=parsed_order,
        code=parsed_code,
        material=parsed_material,
        material_code=parsed_material_code,
        query=parsed_query,
        active_only=parsed_active,
        include_lines=parsed_lines,
        page=parsed_page,
        page_size=parsed_page_size,
    )


def parse_lot_request(
    *,
    lot: int | None = None,
    code: str | None = None,
    query: str | None = None,
    active_only: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> LotLookupRequest:
    """Validate lot lookup filters and pagination."""
    parsed_lot = _parse_positive_int(lot, field="lot")
    parsed_code = _parse_text(code, field="code")
    parsed_query = _parse_text(query, field="query")
    parsed_active = _parse_bool(active_only, field="active_only")
    parsed_page, parsed_page_size = _parse_pagination(page, page_size)
    return LotLookupRequest(
        lot=parsed_lot,
        code=parsed_code,
        query=parsed_query,
        active_only=parsed_active,
        page=parsed_page,
        page_size=parsed_page_size,
    )


def _page_payload(
    items: Sequence[dict],
    request: MaterialLookupRequest | OrderLookupRequest | LotLookupRequest,
    *,
    filters: dict,
    has_more: bool,
) -> dict:
    return {
        "page": request.page,
        "page_size": request.page_size,
        "filters": filters,
        "items": list(items),
        "returned": len(items),
        "has_more": has_more,
        "warning": REPLICA_WARNING,
    }


def _material_payload(record: MaterialRecord) -> dict:
    payload = asdict(record)
    payload["packaging"] = [asdict(line) for line in record.packaging]
    return payload


def _order_payload(record: OrderRecord) -> dict:
    payload = asdict(record)
    payload["lines"] = [asdict(line) for line in record.lines]
    return payload


def materials_view(
    materials: Sequence[MaterialRecord],
    request: MaterialLookupRequest,
    *,
    has_more: bool,
) -> dict:
    """Shape a material lookup page."""
    return _page_payload(
        [_material_payload(record) for record in materials],
        request,
        filters={
            "material": request.material,
            "code": request.code,
            "query": request.query,
            "active_only": request.active_only,
            "include_packaging": request.include_packaging,
        },
        has_more=has_more,
    )


def orders_view(
    orders: Sequence[OrderRecord],
    request: OrderLookupRequest,
    *,
    has_more: bool,
) -> dict:
    """Shape an order lookup page."""
    return _page_payload(
        [_order_payload(record) for record in orders],
        request,
        filters={
            "order": request.order,
            "code": request.code,
            "material": request.material,
            "material_code": request.material_code,
            "query": request.query,
            "active_only": request.active_only,
            "include_lines": request.include_lines,
        },
        has_more=has_more,
    )


def lots_view(
    lots: Sequence[LotRecord],
    request: LotLookupRequest,
    *,
    has_more: bool,
) -> dict:
    """Shape a lot lookup page."""
    return _page_payload(
        [asdict(record) for record in lots],
        request,
        filters={
            "lot": request.lot,
            "code": request.code,
            "query": request.query,
            "active_only": request.active_only,
        },
        has_more=has_more,
    )
