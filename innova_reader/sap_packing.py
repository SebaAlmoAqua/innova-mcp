"""Pure domain analysis for bounded SAP packing integration rejections.

No database, network, or filesystem access lives here. Callers supply typed
packing integration records; this module validates the request before any
read, filters a half-open plant-local window, redacts every reason to an
allowlisted code, and returns bounded structured summaries only.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence

from .incidents import PLANT_TIMEZONE

SAP_PACKING_ENV = "INNOVA_SAP_PACKING"
DEFAULT_MAX_ROWS = 500
MAX_ROWS_LIMIT = 2000
MAX_WINDOW = timedelta(hours=6)
PLANT_OFFSET = "-03:00"
AFFECTED_LOTS_CAP = 50
SAP_PACKING_WARNING = (
    "Historical replica packing integration evidence only; never exposes raw"
    " SOAP XML, raw status text, barcodes or usernames, and does not prove a"
    " hardware or cable fault."
)
ALLOWED_REASON_CODES = frozenset(
    {
        "empty",
        "ok",
        "sap_program_or_inconsistency",
        "weight_out_of_range",
        "units_mismatch",
        "other_sap_rejection",
    }
)
BUSINESS_VALIDATION_REASONS = frozenset(
    {"weight_out_of_range", "units_mismatch"}
)
_TRUTHY = {"1", "true", "yes", "on"}
_ISO_PLANT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?-03:00\Z"
)


class SapPackingError(ValueError):
    """Typed rejection for caller-supplied SAP packing request parameters."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


@dataclass(frozen=True)
class SapPackingRequest:
    """Validated half-open plant-local window and bounded row limit."""

    start: datetime
    end: datetime
    max_rows: int


@dataclass(frozen=True)
class PackingIntegrationRecord:
    """Typed packing integration row before classification."""

    pack_id: int
    regtime: datetime
    station_id: int | None
    station_name: str | None
    lot_id: int | None
    lot_code: str | None
    material_id: int | None
    material_code: str | None
    rtype: int | None
    itgr_status: int | None
    reason_code: str


def sap_packing_allowed(environ: Mapping[str, str] | None = None) -> bool:
    """True only when the local operator opted in to SAP packing reads."""
    source = os.environ if environ is None else environ
    raw = source.get(SAP_PACKING_ENV)
    return isinstance(raw, str) and raw.strip().lower() in _TRUTHY


def _parse_plant_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _ISO_PLANT.match(value):
        raise SapPackingError(
            "invalid_window",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise SapPackingError(
            "invalid_window",
            f"{field} requires an explicit ISO-8601 datetime with"
            f" {PLANT_OFFSET} offset",
        ) from None
    if parsed.utcoffset() != timedelta(hours=-3):
        raise SapPackingError(
            "invalid_window",
            f"{field} requires the plant offset {PLANT_OFFSET}",
        )
    return parsed.astimezone(PLANT_TIMEZONE)


def parse_sap_packing_request(
    *,
    start: object,
    end: object,
    max_rows: object = DEFAULT_MAX_ROWS,
) -> SapPackingRequest:
    """Validate the bounded packing integration window and row limit."""
    parsed_start = _parse_plant_datetime(start, "start")
    parsed_end = _parse_plant_datetime(end, "end")
    if parsed_start >= parsed_end:
        raise SapPackingError(
            "invalid_window", "start must be earlier than end"
        )
    if parsed_end - parsed_start > MAX_WINDOW:
        raise SapPackingError(
            "invalid_window", "search window must not exceed 6 hours"
        )
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= MAX_ROWS_LIMIT
    ):
        raise SapPackingError(
            "invalid_limit",
            f"max_rows must be an integer between 1 and {MAX_ROWS_LIMIT}",
        )
    return SapPackingRequest(
        start=parsed_start,
        end=parsed_end,
        max_rows=max_rows,
    )


def normalize_reason_code(value: str | None) -> str:
    """Map raw or allowlisted status text to one safe canonical code.

    Unknown non-empty text always collapses to ``other_sap_rejection`` and
    is never echoed back to the caller.
    """
    if value is None or not isinstance(value, str):
        return "empty"
    stripped = value.strip()
    if not stripped:
        return "empty"
    lowered = stripped.lower()
    if lowered in ALLOWED_REASON_CODES:
        return lowered
    if lowered == "error de programa o inconsistencia":
        return "sap_program_or_inconsistency"
    if lowered.startswith("peso") and "fuera de rango" in lowered:
        return "weight_out_of_range"
    if "unidades no corresponden a caja" in lowered:
        return "units_mismatch"
    return "other_sap_rejection"


def _plant_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(PLANT_TIMEZONE)


def _material_identity(record: PackingIntegrationRecord) -> tuple[str, Any] | None:
    if record.material_id is not None:
        return ("id", record.material_id)
    if isinstance(record.material_code, str):
        code = record.material_code.strip()
        if code:
            return ("code", code)
    return None


def analyze_sap_packing(
    records: Sequence[PackingIntegrationRecord],
    *,
    request: SapPackingRequest,
    truncated: bool = False,
) -> dict:
    """Summarize and classify packing integration records in the window."""
    total = 0
    ok_count = 0
    rejected_count = 0
    other_count = 0
    reason_counts: dict[str, int] = {}
    stations: dict[int | None, dict[str, Any]] = {}
    minutes: dict[str, dict[str, Any]] = {}
    rejected_lots: set[str] = set()
    rejected_materials: set[tuple[str, Any]] = set()
    ok_pairs: set[tuple[int, int]] = set()
    rejected_pairs: set[tuple[int, int]] = set()
    affected_station_ids: set[int] = set()

    for record in records:
        observed = _plant_aware(record.regtime)
        if not request.start <= observed < request.end:
            continue
        total += 1
        is_rejected = record.itgr_status == 5 or record.rtype == 3
        is_ok = (
            not is_rejected
            and record.rtype == 1
            and record.itgr_status in (2, None)
        )
        if is_rejected:
            rejected_count += 1
            reason = normalize_reason_code(record.reason_code)
            if reason in ("empty", "ok"):
                reason = "other_sap_rejection"
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            if isinstance(record.lot_code, str):
                lot_code = record.lot_code.strip()
                if lot_code:
                    rejected_lots.add(lot_code)
            identity = _material_identity(record)
            if identity is not None:
                rejected_materials.add(identity)
            if record.lot_id is not None and record.material_id is not None:
                rejected_pairs.add((record.lot_id, record.material_id))
            if record.station_id is not None:
                affected_station_ids.add(record.station_id)
        elif is_ok:
            ok_count += 1
            if record.lot_id is not None and record.material_id is not None:
                ok_pairs.add((record.lot_id, record.material_id))
        else:
            other_count += 1

        station = stations.get(record.station_id)
        if station is None:
            station = {
                "station_id": record.station_id,
                "station_name": record.station_name,
                "ok_count": 0,
                "rejected_count": 0,
                "pending_count": 0,
                "first_rejection": None,
                "last_rejection": None,
                "_first_dt": None,
                "_last_dt": None,
            }
            stations[record.station_id] = station
        elif (
            station["station_name"] is None
            and record.station_name is not None
        ):
            station["station_name"] = record.station_name
        if is_rejected:
            station["rejected_count"] += 1
            first = station["_first_dt"]
            last = station["_last_dt"]
            if first is None or observed < first:
                station["_first_dt"] = observed
            if last is None or observed > last:
                station["_last_dt"] = observed
        elif is_ok:
            station["ok_count"] += 1
        if record.rtype == 3:
            station["pending_count"] += 1

        minute_key = observed.strftime("%Y-%m-%dT%H:%M") + PLANT_OFFSET
        bucket = minutes.get(minute_key)
        if bucket is None:
            bucket = {
                "minute": minute_key,
                "ok": 0,
                "rejected": 0,
                "other": 0,
            }
            minutes[minute_key] = bucket
        if is_rejected:
            bucket["rejected"] += 1
        elif is_ok:
            bucket["ok"] += 1
        else:
            bucket["other"] += 1

    by_reason = dict(
        sorted(reason_counts.items(), key=lambda item: (-item[1], item[0]))
    )

    by_station: list[dict[str, Any]] = []
    for station in stations.values():
        first_dt = station.pop("_first_dt")
        last_dt = station.pop("_last_dt")
        station["first_rejection"] = (
            first_dt.isoformat() if first_dt is not None else None
        )
        station["last_rejection"] = (
            last_dt.isoformat() if last_dt is not None else None
        )
        by_station.append(station)
    by_station.sort(
        key=lambda item: (
            -item["rejected_count"],
            item["station_id"] is None,
            item["station_id"] if item["station_id"] is not None else 0,
        )
    )

    by_minute = [minutes[key] for key in sorted(minutes)]
    ordered_lots = sorted(rejected_lots)
    affected_lots = ordered_lots[:AFFECTED_LOTS_CAP]
    affected_lots_truncated = len(ordered_lots) > AFFECTED_LOTS_CAP
    overlapping_pairs = len(ok_pairs & rejected_pairs)
    affected_stations_count = len(affected_station_ids)

    if total == 0:
        classification = "no_activity"
    elif rejected_count == 0:
        classification = "healthy"
    elif (
        by_reason.get("sap_program_or_inconsistency", 0) > 0
        and (
            affected_stations_count >= 2
            or overlapping_pairs > 0
        )
    ):
        classification = "sap_service_degradation"
    elif (
        rejected_count > 0
        and set(by_reason).issubset(BUSINESS_VALIDATION_REASONS)
    ):
        classification = "business_validation_rejection"
    else:
        classification = "isolated_sap_rejection"

    if total == 0:
        status = "no_matching_evidence"
    elif truncated:
        status = "truncated"
    else:
        status = "ok"

    return {
        "status": status,
        "start": request.start.isoformat(),
        "end": request.end.isoformat(),
        "half_open": True,
        "max_rows": request.max_rows,
        "truncated": bool(truncated),
        "classification": classification,
        "total_packs": total,
        "ok_count": ok_count,
        "rejected_count": rejected_count,
        "other_count": other_count,
        "rejection_rate": (
            round(rejected_count / total, 4) if total else 0.0
        ),
        "by_reason": by_reason,
        "by_station": by_station,
        "by_minute": by_minute,
        "affected_lots": affected_lots,
        "affected_lots_truncated": affected_lots_truncated,
        "affected_materials_count": len(rejected_materials),
        "overlapping_ok_and_rejected_pairs": overlapping_pairs,
        "warning": SAP_PACKING_WARNING,
    }
