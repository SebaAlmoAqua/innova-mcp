"""Pure validation and bounded inventory for passive device configuration.

No database, network, or device probing lives here. This module validates
caller filters and keyset pagination before any source read, sanitizes device
addresses down to validated IPv4 values only when local exposure is enabled,
and reports configuration records without claiming connectivity or live state.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Any, Mapping

DEVICES_ENV = "INNOVA_DEVICES"
DEVICE_ADDRESSES_ENV = "INNOVA_DEVICE_ADDRESSES"
DEFAULT_MAX_ROWS = 25
MAX_ROWS_LIMIT = 100
MAX_TEXT_LENGTH = 128
_TRUTHY = {"1", "true", "yes", "on"}
DEVICE_WARNING = (
    "Read-only historical configuration data; active is a configuration flag, "
    "not connectivity or live device status. No device was contacted. Verify "
    "live Innova before operational changes."
)

JsonScalar = str | int | float | bool | None


class DeviceInventoryError(ValueError):
    """Typed rejection for invalid device inventory requests."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


class SourceUnavailable(RuntimeError):
    """Raised by a source that is not enabled or available for this read."""


class _MalformedSource(Exception):
    """Internal typed rejection carrying no source content."""


@dataclass(frozen=True)
class DeviceInventoryRequest:
    query: str | None
    device_id: int | None
    include_inactive: bool
    after_id: int
    max_rows: int


@dataclass(frozen=True)
class DeviceRecord:
    device_id: int
    name: JsonScalar
    active: bool
    devicetype: JsonScalar
    address: str | None = None


def _env_truthy(environ: Mapping[str, str] | None, key: str) -> bool:
    source = os.environ if environ is None else environ
    raw = source.get(key)
    return isinstance(raw, str) and raw.strip().lower() in _TRUTHY


def devices_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to device inventory reads."""
    return _env_truthy(environ, DEVICES_ENV)


def device_addresses_allowed(
    environ: Mapping[str, str] | None = None,
) -> bool:
    """True only when validated IPv4 device addresses may be exposed."""
    return _env_truthy(environ, DEVICE_ADDRESSES_ENV)


def validated_ipv4(value: object) -> str | None:
    """Return a canonical plain IPv4 string, or None for anything else."""
    if not isinstance(value, str) or not value:
        return None
    if any(char not in "0123456789." for char in value):
        return None
    parts = value.split(".")
    if len(parts) != 4:
        return None
    for part in parts:
        if not part or len(part) > 3:
            return None
        if len(part) > 1 and part.startswith("0"):
            return None
    try:
        parsed = IPv4Address(value)
    except ValueError:
        return None
    if str(parsed) != value:
        return None
    return str(parsed)


def _parse_text(value: object, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise DeviceInventoryError("invalid_filter", f"{field} must be a string")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise DeviceInventoryError(
            "invalid_filter", f"{field} must not contain control characters"
        )
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_TEXT_LENGTH:
        raise DeviceInventoryError(
            "invalid_filter",
            f"{field} must not exceed {MAX_TEXT_LENGTH} characters",
        )
    return stripped


def _parse_positive_int(value: object, *, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DeviceInventoryError(
            "invalid_filter", f"{field} must be a positive integer"
        )
    return value


def parse_device_request(
    *,
    query: str | None = None,
    device_id: int | None = None,
    include_inactive: bool = False,
    after_id: int = 0,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> DeviceInventoryRequest:
    """Validate device inventory filters and keyset pagination."""
    parsed_query = _parse_text(query, field="query")
    parsed_device_id = _parse_positive_int(device_id, field="device_id")
    if not isinstance(include_inactive, bool):
        raise DeviceInventoryError(
            "invalid_filter", "include_inactive must be a boolean"
        )
    if (
        isinstance(after_id, bool)
        or not isinstance(after_id, int)
        or after_id < 0
    ):
        raise DeviceInventoryError(
            "invalid_pagination",
            "after_id must be an integer greater than or equal to 0",
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise DeviceInventoryError(
            "invalid_pagination",
            f"max_rows must be between 1 and {MAX_ROWS_LIMIT}",
        )
    return DeviceInventoryRequest(
        query=parsed_query,
        device_id=parsed_device_id,
        include_inactive=include_inactive,
        after_id=after_id,
        max_rows=max_rows,
    )


def _source_field(raw: Any, name: str) -> Any:
    if isinstance(raw, Mapping):
        return raw.get(name)
    return getattr(raw, name, None)


def _coerce_record(raw: Any, *, expose_addresses: bool) -> dict:
    device_id = _source_field(raw, "device_id")
    if device_id is None and isinstance(raw, Mapping):
        device_id = raw.get("device")
    if device_id is None and not isinstance(raw, Mapping):
        device_id = getattr(raw, "device", None)
    if (
        isinstance(device_id, bool)
        or not isinstance(device_id, int)
        or device_id < 1
    ):
        raise _MalformedSource()
    name = _source_field(raw, "name")
    if name is not None and not isinstance(name, str):
        raise _MalformedSource()
    active = _source_field(raw, "active")
    if not isinstance(active, bool):
        raise _MalformedSource()
    devicetype = _source_field(raw, "devicetype")
    if not isinstance(devicetype, (bool, int, float, str, type(None))):
        raise _MalformedSource()
    address = _source_field(raw, "address")
    if address is not None and not isinstance(address, str):
        raise _MalformedSource()
    visible_address = (
        validated_ipv4(address) if expose_addresses else None
    )
    return {
        "device_id": device_id,
        "name": name,
        "active": active,
        "devicetype": devicetype,
        "address": visible_address,
    }


def _response(
    status: str,
    request: DeviceInventoryRequest,
    *,
    demo: bool,
    items: list[dict],
    has_more: bool,
) -> dict:
    return {
        "status": status,
        "demo": bool(demo),
        "filters": {
            "query": request.query,
            "device_id": request.device_id,
            "include_inactive": request.include_inactive,
            "after_id": request.after_id,
        },
        "items": items,
        "returned": len(items),
        "max_rows": request.max_rows,
        "has_more": has_more,
        "next_after_id": items[-1]["device_id"] if items else None,
        "warning": DEVICE_WARNING,
    }


def _read_source(
    source,
    request: DeviceInventoryRequest,
    *,
    expose_addresses: bool,
) -> tuple[list[dict], bool]:
    result = source(request)
    if not isinstance(result, tuple) or len(result) != 2:
        raise _MalformedSource()
    raw_records, has_more_flag = result
    if not isinstance(has_more_flag, bool):
        raise _MalformedSource()
    if raw_records is None or isinstance(
        raw_records, (str, bytes, Mapping)
    ):
        raise _MalformedSource()
    try:
        raw_list = list(raw_records)
    except TypeError:
        raise _MalformedSource() from None
    has_more = has_more_flag or len(raw_list) > request.max_rows
    items = [
        _coerce_record(record, expose_addresses=expose_addresses)
        for record in raw_list[: request.max_rows]
    ]
    return items, has_more


def device_inventory(
    source,
    *,
    query: str | None = None,
    device_id: int | None = None,
    include_inactive: bool = False,
    after_id: int = 0,
    max_rows: int = DEFAULT_MAX_ROWS,
    expose_addresses: bool = False,
    demo: bool = False,
) -> dict:
    """Validate and read one bounded keyset page of passive devices.

    ``source`` is None or a callable invoked with a validated
    :class:`DeviceInventoryRequest` returning ``(records, has_more)``. Invalid
    requests are rejected before the source is called. Missing or unavailable
    sources return ``source_unavailable`` and never fall back to demo data.
    Source failures are typed and redacted; raw addresses and hostnames are
    never returned, only validated IPv4 values when ``expose_addresses`` is
    true.
    """
    request = parse_device_request(
        query=query,
        device_id=device_id,
        include_inactive=include_inactive,
        after_id=after_id,
        max_rows=max_rows,
    )
    if source is None:
        return _response(
            "source_unavailable",
            request,
            demo=demo,
            items=[],
            has_more=False,
        )
    if not callable(source):
        raise DeviceInventoryError(
            "invalid_source", "source must be None or a callable(request)"
        )
    try:
        items, has_more = _read_source(
            source, request, expose_addresses=expose_addresses
        )
    except TimeoutError:
        return _response(
            "source_timeout", request, demo=demo, items=[], has_more=False
        )
    except SourceUnavailable:
        return _response(
            "source_unavailable", request, demo=demo, items=[], has_more=False
        )
    except Exception:
        return _response(
            "source_error", request, demo=demo, items=[], has_more=False
        )
    return _response(
        "ok", request, demo=demo, items=items, has_more=has_more
    )
