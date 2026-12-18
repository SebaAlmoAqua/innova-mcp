"""Synthetic catalog used by ``--demo`` and by the tests.

The shape mirrors the read-only Innova query: every row joins
``dbo.base_guinodes`` with ``dbo.base_guiitems``. ``gui`` is the row category
(``1`` for every main menu row) and ``guiitem`` is the shared form item id.
The synthetic SQL catalog fixtures mirror ``sql_tables``, ``sql_columns`` and
``sql_count`` metadata, and the synthetic plant fixtures mirror
``material_lookup``, ``order_lookup`` and ``lot_lookup``. Values are invented;
no production data is embedded here.
"""

from __future__ import annotations

import hashlib
import html
from dataclasses import replace
from datetime import datetime
from typing import Any, Sequence

from .adapter import CatalogUnavailable, QueryResult
from .catalog import MENU_GUI, Node, parse_layout
from .devices import (
    DeviceInventoryRequest,
    DeviceRecord,
    parse_device_request,
    validated_ipv4,
)
from .incident_memory import (
    CaseRevision,
    IncidentSearchRequest,
    SymptomSignature,
    search_revisions,
)
from .incidents import PLANT_TIMEZONE, ScaleEvent
from . import kg_model, kg_sqlite, shifts
from .kg_model import GraphEdge, GraphNode, GraphSnapshot
from .observability import (
    AlarmEventRecord,
    DeviceAlarmErrorsRequest,
    DeviceLogRecord,
    ExportLogRecord,
    ImportLogRecord,
    IntegrationErrorsRequest,
    ObservabilityQueryError,
    WsStagingRecord,
    WsStagingSummaryRow,
)
from .pivot_diagnostics import SystemLogRecord
from .sap_packing import PackingIntegrationRecord
from .plant_lookups import (
    MAX_LINES_PER_ORDER,
    LotLookupRequest,
    LotRecord,
    MaterialLookupRequest,
    MaterialRecord,
    OrderLineRecord,
    OrderLookupRequest,
    OrderRecord,
    PackagingLine,
)
from .product_360 import (
    ChildFetchOutcome,
    ContentSpecRecord,
    CustomerOverrideRecord,
    LayoutSummaryRecord,
    MaterialCandidate,
    Product360Request,
    assemble_product_360,
)
from .sql_catalog import (
    SqlColumn,
    SqlRowCount,
    SqlTable,
    parse_table_target,
    parse_tables_request,
)

_DEMO_INCIDENT_MEMORY: tuple[CaseRevision, ...] = (
    CaseRevision(
        case_id="demo-case-001",
        revision=1,
        status="confirmed",
        signature=SymptomSignature(
            "scale_terminal", "record_unit", "sql_datetime_conversion"
        ),
        evidence_ref="demo-ev-1042",
        cause_code="date_format_mismatch",
        resolution_code="fix_date_script",
        decided_by="human",
        recorded_at="2026-12-14T12:31:00+00:00",
    ),
    CaseRevision(
        case_id="demo-case-002",
        revision=1,
        status="confirmed",
        signature=SymptomSignature(
            "sap_packing", "send_pack", "sap_program_or_inconsistency"
        ),
        evidence_ref="demo-ev-901",
        cause_code="sap_program_or_inconsistency",
        resolution_code="review_sap_program",
        decided_by="human",
        recorded_at="2026-12-15T10:37:00+00:00",
    ),
)


def search_demo_incident_memory(
    request: IncidentSearchRequest,
) -> dict[str, Any]:
    if not isinstance(request, IncidentSearchRequest):
        raise ValueError("request must be an IncidentSearchRequest")
    return search_revisions(_DEMO_INCIDENT_MEMORY, request)


_DEMO_SCALE_EVENTS: tuple[ScaleEvent, ...] = (
    ScaleEvent(
        datetime(2026, 12, 14, 12, 31, 0, tzinfo=PLANT_TIMEZONE),
        "demo-scale-001",
        "Error al ejecutar el script de tara",
        "BAL-DEMO-01",
    ),
    ScaleEvent(
        datetime(2026, 12, 14, 12, 32, 0, tzinfo=PLANT_TIMEZONE),
        "demo-scale-002",
        "Pesaje completado sin novedad",
        "BAL-DEMO-01",
    ),
)

_DEMO_SCALE_CONTEXT: dict[int, dict[str, Any]] = {
    1042: {
        "controller_id": 105,
        "event_time": datetime(2026, 12, 14, 12, 31, tzinfo=PLANT_TIMEZONE),
        "initializations": (
            {
                "controller_id": 105,
                "time": datetime(
                    2026, 12, 14, 12, 1, tzinfo=PLANT_TIMEZONE
                ),
                "station_number": 1,
                "event_ref": 1001,
            },
        ),
        "devices": (
            {
                "device": 101,
                "name": "M2200 Empaque 1",
                "active": True,
                "devicetype": 177,
            },
            {
                "device": 102,
                "name": "Impresora Empaque 1",
                "active": True,
                "devicetype": 156,
            },
        ),
        "truncated": False,
    },
}

_DEMO_DEVICES: tuple[DeviceRecord, ...] = (
    DeviceRecord(
        101, "Balanza Demo Recepción", True, 1, "10.20.0.11"
    ),
    DeviceRecord(
        102, "Impresora Demo Etiquetas", True, 2, "impresora-demo.local"
    ),
    DeviceRecord(
        103, "Balanza Demo Histórica", False, 1, "10.20.0.13"
    ),
    DeviceRecord(
        104, "Terminal Demo Planta", True, 3, "10.20.0.14"
    ),
)

_DEMO_DEVICE_STATUSES: dict[int, dict[str, Any]] = {
    101: {
        "device": {
            "device": 101,
            "code": "SYN-DEV-101",
            "name": "Balanza Demo Recepción",
            "shname": "Balanza demo recepción",
            "extcode": "SYN-EXT-101",
            "active": True,
        },
        "printer": None,
        "events": [
            {
                "id": 101001,
                "status": 1,
                "regtime": datetime(2026, 12, 14, 12, 31),
            }
        ],
    },
    102: {
        "device": {
            "device": 102,
            "code": "SYN-DEV-102",
            "name": "Impresora Demo Etiquetas",
            "shname": "Impresora demo",
            "extcode": None,
            "active": True,
        },
        "printer": {"statusok": True, "statustext": "OK"},
        "events": [
            {
                "id": 102001,
                "status": 3,
                "regtime": datetime(2026, 12, 14, 12, 32),
            }
        ],
    },
    103: {
        "device": {
            "device": 103,
            "code": "SYN-DEV-103",
            "name": "Balanza Demo Histórica",
            "shname": "Balanza demo histórica",
            "extcode": None,
            "active": False,
        },
        "printer": None,
        "events": [],
    },
    104: {
        "device": {
            "device": 104,
            "code": "SYN-DEV-104",
            "name": "Terminal Demo Planta",
            "shname": "Terminal demo",
            "extcode": None,
            "active": True,
        },
        "printer": None,
        "events": [],
    },
}

def _demo_sap_packing_record(
    pack_id: int,
    minute: int,
    *,
    station_id: int,
    station_name: str,
    material_id: int,
    material_code: str,
    rtype: int,
    itgr_status: int,
    reason_code: str,
    second: int = 0,
) -> PackingIntegrationRecord:
    return PackingIntegrationRecord(
        pack_id=pack_id,
        regtime=datetime(
            2026, 12, 15, 10, minute, second, tzinfo=PLANT_TIMEZONE
        ),
        station_id=station_id,
        station_name=station_name,
        lot_id=9901,
        lot_code="SYN-LOT-901",
        material_id=material_id,
        material_code=material_code,
        rtype=rtype,
        itgr_status=itgr_status,
        reason_code=reason_code,
    )


_DEMO_SAP_PACKING_RECORDS: tuple[PackingIntegrationRecord, ...] = (
    _demo_sap_packing_record(
        1,
        35,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=1,
        itgr_status=2,
        reason_code="ok",
    ),
    _demo_sap_packing_record(
        2,
        35,
        second=30,
        station_id=202,
        station_name="Empaque Demo 2",
        material_id=9902,
        material_code="SYN-MAT-B",
        rtype=1,
        itgr_status=2,
        reason_code="ok",
    ),
    _demo_sap_packing_record(
        3,
        36,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=1,
        itgr_status=2,
        reason_code="ok",
    ),
    _demo_sap_packing_record(
        4,
        36,
        second=30,
        station_id=202,
        station_name="Empaque Demo 2",
        material_id=9902,
        material_code="SYN-MAT-B",
        rtype=1,
        itgr_status=2,
        reason_code="ok",
    ),
    _demo_sap_packing_record(
        5,
        37,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        6,
        37,
        second=30,
        station_id=202,
        station_name="Empaque Demo 2",
        material_id=9902,
        material_code="SYN-MAT-B",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        7,
        38,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        8,
        38,
        second=30,
        station_id=202,
        station_name="Empaque Demo 2",
        material_id=9902,
        material_code="SYN-MAT-B",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        9,
        39,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        10,
        39,
        second=30,
        station_id=202,
        station_name="Empaque Demo 2",
        material_id=9902,
        material_code="SYN-MAT-B",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
    _demo_sap_packing_record(
        11,
        45,
        station_id=201,
        station_name="Empaque Demo 1",
        material_id=9901,
        material_code="SYN-MAT-A",
        rtype=3,
        itgr_status=5,
        reason_code="sap_program_or_inconsistency",
    ),
)

_DEMO_SQL_TABLES: tuple[SqlTable, ...] = (
    SqlTable("dbo", "base_guiitems"),
    SqlTable("dbo", "base_guinodes"),
    SqlTable("dbo", "demo_lots"),
    SqlTable("dbo", "demo_orders"),
    SqlTable("rpt", "demo_summary"),
)

_DEMO_SQL_COLUMNS: dict[tuple[str, str], tuple[SqlColumn, ...]] = {
    ("dbo", "base_guiitems"): (
        SqlColumn(1, "guiitem", "int", 4, 10, 0, False, True),
        SqlColumn(2, "controllerextclass", "nvarchar", 200, 0, 0, True, False),
        SqlColumn(3, "xmldata", "nvarchar", -1, 0, 0, True, False),
    ),
    ("dbo", "base_guinodes"): (
        SqlColumn(1, "guinode", "int", 4, 10, 0, False, True),
        SqlColumn(2, "parent", "int", 4, 10, 0, True, False),
        SqlColumn(3, "gui", "int", 4, 10, 0, True, False),
        SqlColumn(4, "sequence", "int", 4, 10, 0, False, False),
        SqlColumn(5, "active", "bit", 1, 1, 0, False, False),
        SqlColumn(6, "displayname", "nvarchar", 200, 0, 0, True, False),
        SqlColumn(7, "guiitem", "int", 4, 10, 0, True, False),
    ),
    ("dbo", "demo_lots"): (
        SqlColumn(1, "lot", "int", 4, 10, 0, False, True),
        SqlColumn(2, "regtime", "datetime", 8, 23, 3, False, False),
        SqlColumn(3, "species", "nvarchar", 40, 0, 0, True, False),
        SqlColumn(4, "net_weight_kg", "decimal", 9, 18, 2, True, False),
    ),
    ("dbo", "demo_orders"): (
        SqlColumn(1, "order_id", "int", 4, 10, 0, False, True),
        SqlColumn(2, "lot", "int", 4, 10, 0, False, False),
        SqlColumn(3, "status", "nvarchar", 20, 0, 0, False, False),
        SqlColumn(4, "created_at", "datetime2", 8, 27, 7, False, False),
    ),
    ("rpt", "demo_summary"): (
        SqlColumn(1, "report_date", "date", 3, 10, 0, False, False),
        SqlColumn(2, "total_kg", "decimal", 9, 18, 2, True, False),
        SqlColumn(3, "order_count", "int", 4, 10, 0, True, False),
    ),
}

_DEMO_SQL_COUNTS: dict[tuple[str, str], int] = {
    ("dbo", "base_guiitems"): 1200,
    ("dbo", "base_guinodes"): 3400,
    ("dbo", "demo_lots"): 900,
    ("dbo", "demo_orders"): 4500,
    ("rpt", "demo_summary"): 30,
}


def _demo_material(
    material: int,
    code: str,
    name: str,
    shname: str,
    extcode: str,
    *,
    active: bool = True,
    packaging: tuple[PackagingLine, ...] = (),
) -> MaterialRecord:
    is_raw = code.startswith("SYN-RAW")
    return MaterialRecord(
        material=material,
        code=code,
        name=name,
        shname=shname,
        extcode=extcode,
        active=active,
        systemtype=1,
        materialtype=1 if is_raw else 2,
        materialtype_name="Raw material" if is_raw else "Packaging",
        bom=9100 if is_raw else None,
        bom_code="BOM-9100" if is_raw else None,
        bom_name="Synthetic filleting BOM" if is_raw else None,
        pkweight=25.0 if is_raw else 0.5,
        pieceweight=5.0 if is_raw else None,
        packsize=6 if is_raw else 1,
        stacksize=5,
        palletpsize=30,
        palletssize=4,
        pklength=60.0 if is_raw else 30.0,
        pkwidth=40.0 if is_raw else 20.0,
        pkheight=30.0 if is_raw else 10.0,
        barcode=f"SYN{material:07d}",
        itlabels=1,
        pklabels=1,
        stlabels=1,
        palabels=1,
        expire1=30,
        expire2=60,
        expire3=90,
        modified="2026-01-10T08:00:00",
        packaging=packaging,
    )


_DEMO_MATERIALS: tuple[MaterialRecord, ...] = (
    _demo_material(
        9001,
        "SYN-RAW-001",
        "Frozen fillet block",
        "Fillet block",
        "EXT-RAW-001",
        packaging=(
            PackagingLine(
                1,
                9005,
                "SYN-PKG-005",
                "Synthetic liner bag",
                1.0,
                None,
                None,
                0.5,
            ),
            PackagingLine(
                2,
                9003,
                "SYN-PACK-001",
                "Synthetic carton 10 kg",
                2.0,
                12.5,
                False,
                0.8,
            ),
        ),
    ),
    _demo_material(
        9002,
        "SYN-RAW-002",
        "Chilled fillet block",
        "Chilled block",
        "EXT-RAW-002",
        packaging=(
            PackagingLine(
                1,
                9003,
                "SYN-PACK-001",
                "Synthetic carton 10 kg",
                1.0,
                None,
                None,
                0.8,
            ),
        ),
    ),
    _demo_material(
        9003,
        "SYN-PACK-001",
        "Synthetic carton 10 kg",
        "Carton 10 kg",
        "EXT-PACK-001",
    ),
    _demo_material(
        9004,
        "SYN-PACK-002",
        "Synthetic carton 20 kg",
        "Carton 20 kg",
        "EXT-PACK-002",
        active=False,
    ),
    _demo_material(
        9005,
        "SYN-PKG-005",
        "Synthetic liner bag",
        "Liner bag",
        "EXT-PKG-005",
    ),
)

_DEMO_MATERIALS_BY_ID = {
    record.material: record for record in _DEMO_MATERIALS
}
_DEMO_PRODUCT_360_MATERIALS: tuple[MaterialRecord, ...] = _DEMO_MATERIALS + (
    _demo_material(
        9006,
        "SYN-DUP-001",
        "Synthetic duplicate code material",
        "Duplicate A",
        "EXT-DUP-001",
    ),
    _demo_material(
        9007,
        "SYN-OTHER-001",
        "Synthetic duplicate extcode material",
        "Duplicate B",
        "SYN-DUP-001",
    ),
)
_DEMO_PRODUCT_360_MATERIALS_BY_ID = {
    record.material: record for record in _DEMO_PRODUCT_360_MATERIALS
}
_DEMO_PRODUCT_360_OVERRIDES: tuple[CustomerOverrideRecord, ...] = (
    CustomerOverrideRecord(
        record_id=1,
        material=9001,
        customer=77,
        customer_code="CUST-77",
        customer_name="Synthetic customer 77",
        name="Customer 77 frozen block",
        active=True,
        custom_sapdescription1="1411173",
        item_content_spec=501,
        pack_content_spec=502,
        layout_id=601,
        bom=9100,
    ),
    CustomerOverrideRecord(
        record_id=2,
        material=9001,
        customer=88,
        customer_code="CUST-88",
        customer_name="Synthetic customer 88",
        name="Customer 88 frozen block",
        active=True,
        custom_sapdescription1="SAP-88-DESC",
        item_content_spec=501,
        pack_content_spec=503,
        layout_id=602,
        bom=9100,
    ),
    CustomerOverrideRecord(
        record_id=3,
        material=9002,
        customer=77,
        customer_code="CUST-77",
        customer_name="Synthetic customer 77",
        name="Customer 77 chilled block",
        active=False,
        custom_sapdescription1="SAP-77-CHILLED",
        item_content_spec=502,
        pack_content_spec=None,
        layout_id=602,
        bom=None,
    ),
)
_DEMO_PRODUCT_360_CONTENT_SPECS: dict[int, ContentSpecRecord] = {
    501: ContentSpecRecord(
        contentspec=501,
        code="SPEC-501",
        name="Net weight 10 kg range",
        active=True,
        nominal_min="9.5",
        nominal_max="10.5",
        nominal_fix=None,
        unit="kg",
        count_min=1,
        count_max=20,
        tare="0.05",
    ),
    502: ContentSpecRecord(
        contentspec=502,
        code="SPEC-502",
        name="Piece count 6 units",
        active=True,
        nominal_min=None,
        nominal_max=None,
        nominal_fix="6",
        unit="units",
        count_min=6,
        count_max=6,
        tare="0.00",
    ),
    503: ContentSpecRecord(
        contentspec=503,
        code="SPEC-503",
        name="Legacy net weight",
        active=False,
        nominal_min="19.5",
        nominal_max="20.5",
        nominal_fix=None,
        unit="kg",
        count_min=1,
        count_max=10,
        tare="0.10",
    ),
}
_DEMO_PRODUCT_360_LAYOUTS: dict[int, LayoutSummaryRecord] = {
    601: LayoutSummaryRecord(
        layout=601,
        code="LAY-601",
        name="Synthetic item label",
        active=True,
        media_type=1,
    ),
    602: LayoutSummaryRecord(
        layout=602,
        code="LAY-602",
        name="Synthetic pack label",
        active=True,
        media_type=1,
    ),
    603: LayoutSummaryRecord(
        layout=603,
        code="LAY-603",
        name="Synthetic legacy label",
        active=False,
        media_type=2,
    ),
}
_DEMO_PRODUCT_360_SPEC_LINKS: dict[int, tuple[int, ...]] = {
    9001: (501, 502),
    9002: (502,),
    9004: (503,),
}
_DEMO_PRODUCT_360_LAYOUT_LINKS: dict[int, tuple[tuple[int, str], ...]] = {
    9001: ((601, "item_layout"), (602, "pack_layout")),
    9002: ((602, "pack_layout"),),
    9004: ((603, "item_layout"),),
}


def _demo_order_line(
    sequence: int,
    material: int,
    material_code: str,
    material_name: str,
    *,
    olstatus: int = 1,
    amount: float = 120.0,
    curamount: float = 20.0,
    pndamount: float = 100.0,
    completepercentage: float = 16.67,
    sourcelot: int | None = 8801,
    bom: int | None = 9100,
    prdaymin: int | None = 1,
    prdaymax: int | None = 5,
    expire1: int | None = 30,
    packsize: int | None = 6,
) -> OrderLineRecord:
    return OrderLineRecord(
        sequence=sequence,
        material=material,
        material_code=material_code,
        material_name=material_name,
        olstatus=olstatus,
        amount=amount,
        curamount=curamount,
        pndamount=pndamount,
        completepercentage=completepercentage,
        sourcelot=sourcelot,
        bom=bom,
        prdaymin=prdaymin,
        prdaymax=prdaymax,
        expire1=expire1,
        packsize=packsize,
    )


def _bulk_order_lines() -> tuple[OrderLineRecord, ...]:
    return tuple(
        _demo_order_line(
            sequence,
            9001,
            "SYN-RAW-001",
            "Frozen fillet block",
            olstatus=1 if sequence <= 100 else 0,
            amount=1.0,
            curamount=0.0,
            pndamount=1.0,
            completepercentage=0.0,
            sourcelot=8803,
        )
        for sequence in range(1, 106)
    )


def _demo_order(
    order: int,
    code: str,
    name: str,
    extcode: str,
    *,
    active: bool,
    modified: str,
    lines: tuple[OrderLineRecord, ...],
) -> OrderRecord:
    return OrderRecord(
        order=order,
        code=code,
        name=name,
        extcode=extcode,
        active=active,
        orderstatus=1,
        ordertype=1,
        priority=1,
        validfrom="2026-02-01T00:00:00",
        validto="2026-02-28T00:00:00",
        begtime="2026-02-01T08:00:00",
        endtime="2026-02-01T16:00:00",
        dispatchtime="2026-02-01T17:00:00",
        amount=120.0,
        curamount=20.0,
        pndamount=100.0,
        completepercentage=16.67,
        modified=modified,
        lines=lines,
    )


_DEMO_ORDERS: tuple[OrderRecord, ...] = (
    _demo_order(
        9501,
        "SYN-ORD-101",
        "Synthetic order alpha",
        "EXT-ORD-101",
        active=True,
        modified="2026-02-10T10:00:00",
        lines=(
            _demo_order_line(
                1, 9001, "SYN-RAW-001", "Frozen fillet block"
            ),
            _demo_order_line(
                2,
                9002,
                "SYN-RAW-002",
                "Chilled fillet block",
                olstatus=0,
                amount=80.0,
                curamount=0.0,
                pndamount=80.0,
                completepercentage=0.0,
                sourcelot=8802,
                bom=None,
                prdaymax=3,
                packsize=4,
            ),
        ),
    ),
    _demo_order(
        9502,
        "SYN-ORD-102",
        "Synthetic order beta",
        "EXT-ORD-102",
        active=True,
        modified="2026-02-12T10:00:00",
        lines=(
            _demo_order_line(
                1,
                9003,
                "SYN-PACK-001",
                "Synthetic carton 10 kg",
                amount=500.0,
                curamount=100.0,
                pndamount=400.0,
                completepercentage=20.0,
                sourcelot=None,
                bom=None,
                prdaymin=None,
                prdaymax=None,
                expire1=None,
                packsize=10,
            ),
        ),
    ),
    _demo_order(
        9503,
        "SYN-ORD-103",
        "Synthetic order legacy",
        "EXT-ORD-103",
        active=False,
        modified="2026-01-05T10:00:00",
        lines=(_demo_order_line(1, 9001, "SYN-RAW-001", "Frozen fillet block"),),
    ),
    _demo_order(
        9504,
        "SYN-ORD-104",
        "Synthetic order bulk",
        "EXT-ORD-104",
        active=True,
        modified="2026-01-01T10:00:00",
        lines=_bulk_order_lines(),
    ),
)


def _demo_lot(
    lot: int,
    code: str,
    name: str,
    shname: str,
    extcode: str,
    *,
    active: bool,
    created: str,
    cus_ncert: str | None,
    plot: str,
) -> LotRecord:
    return LotRecord(
        lot=lot,
        code=code,
        name=name,
        shname=shname,
        extcode=extcode,
        active=active,
        lotstatus=1,
        lottype=1,
        created=created,
        modified=created,
        begtime=created,
        endtime=None,
        validfrom="2026-02-01T00:00:00",
        validto="2026-02-28T00:00:00",
        bom=9100,
        expectedcount=100.0,
        currentcount=40.0,
        cus_ncert=cus_ncert,
        plot=plot,
    )


_DEMO_LOTS: tuple[LotRecord, ...] = (
    _demo_lot(
        9701,
        "SYN-LOT-001",
        "Synthetic raw lot one",
        "Lot one",
        "EXT-LOT-001",
        active=True,
        created="2026-02-01T08:00:00",
        cus_ncert="CERT-001",
        plot="PLOT-A",
    ),
    _demo_lot(
        9702,
        "SYN-LOT-002",
        "Synthetic packaging lot two",
        "Lot two",
        "EXT-LOT-002",
        active=True,
        created="2026-02-05T08:00:00",
        cus_ncert="CERT-002",
        plot="PLOT-B",
    ),
    _demo_lot(
        9703,
        "SYN-LOT-003",
        "Synthetic legacy lot",
        "Legacy lot",
        "EXT-LOT-003",
        active=False,
        created="2026-01-01T08:00:00",
        cus_ncert=None,
        plot="PLOT-C",
    ),
)


_DEMO_SYSTEM_LOG_RECORDS: tuple[SystemLogRecord, ...] = (
    SystemLogRecord(
        log_id=910001,
        time=datetime(2026, 12, 15, 10, 45, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WinUI/0 5.9.4.0",
        obj=(
            "Marel.Mp5.Base.UI.Windows.StandardReport.Pivot.Scripting."
            "CustomSummaryExecuter"
        ),
        message="Failed executing operation set, result is ScriptingError",
        info=(
            "System.MissingMemberException:"
            " 'PivotGridCustomSummaryEventArgs' object has no attribute"
            " 'DisplayText' at SENTINEL_DEMO_STACK"
        ),
    ),
    SystemLogRecord(
        log_id=910002,
        time=datetime(2026, 12, 15, 10, 44, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WsExportHandlerApplication/42 1.0",
        obj="Marel.Mp5.Integration.ExportToWebServiceHandler",
        message=(
            "WebException occurred while posting staging record to web"
            " service. Staging Record Id: 4821"
        ),
        info="System.Net.WebException: The remote server returned an error",
    ),
    SystemLogRecord(
        log_id=910003,
        time=datetime(2026, 12, 15, 10, 43, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WinUI/1 5.9.4.0",
        obj="Marel.Mp5.Data.QueryThread",
        message="Query exception while running report",
        info="System.Data.SqlClient.SqlException",
    ),
    SystemLogRecord(
        log_id=910004,
        time=datetime(2026, 12, 15, 10, 42, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WinUI/2 5.9.4.0",
        obj="Marel.Mp5.Base.UI.CriteriaHandler",
        message="Form is trying to use a missing criteria",
        info="System.ArgumentException",
    ),
    SystemLogRecord(
        log_id=910005,
        time=datetime(2026, 12, 15, 10, 41, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WinUI/3 5.9.4.0",
        obj="Marel.Mp5.Base.UI.GridControl",
        message="Unable to load one or more of the requested types",
        info=(
            "System.Reflection.ReflectionTypeLoadException:"
            " Retrieve the LoaderExceptions property"
        ),
    ),
    SystemLogRecord(
        log_id=910006,
        time=datetime(2026, 12, 15, 10, 40, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        application="SENTINEL_DEMO_HOST-WinUI/4 5.9.4.0",
        obj="Marel.Mp5.Base.Data.ExtDataSet",
        message=(
            "Server encountered an internal error. For more information,"
            " turn off customErrors"
        ),
        info="System.Exception",
    ),
)


_DEMO_WS_SUMMARY: tuple[WsStagingSummaryRow, ...] = (
    WsStagingSummaryRow(
        exporttype=1,
        status=3,
        responsestatus="OK",
        count=12,
        retried_count=0,
        max_retry=0,
        with_error_count=0,
        avg_transfer_ms=120,
        max_transfer_ms=450,
    ),
    WsStagingSummaryRow(
        exporttype=2,
        status=1,
        responsestatus="500",
        count=1,
        retried_count=2,
        max_retry=2,
        with_error_count=1,
        avg_transfer_ms=None,
        max_transfer_ms=None,
    ),
)

_DEMO_WS_STAGING_RECORDS: tuple[WsStagingRecord, ...] = (
    WsStagingRecord(
        record_id=4821,
        exporttype=2,
        time=datetime(2026, 12, 15, 10, 44, 0, tzinfo=PLANT_TIMEZONE),
        status=1,
        retrycount=2,
        lastretry=datetime(2026, 12, 15, 10, 45, 0, tzinfo=PLANT_TIMEZONE),
        transfertime_ms=250,
        responsestatus="500",
        lasterror=(
            "System.Net.WebException: The remote server returned an error:"
            " (500) Internal Server Error SENTINEL_DEMO_WS"
            " http://sentinel.example/secret 10.0.0.9 HOST-SENTINEL"
        ),
    ),
    WsStagingRecord(
        record_id=4822,
        exporttype=1,
        time=datetime(2026, 12, 15, 10, 43, 0, tzinfo=PLANT_TIMEZONE),
        status=3,
        retrycount=0,
        transfertime_ms=120,
        responsestatus="OK",
        lasterror=None,
    ),
)

_DEMO_IMPORT_LOG_RECORDS: tuple[ImportLogRecord, ...] = (
    ImportLogRecord(
        log_id=920001,
        time=datetime(2026, 12, 15, 10, 43, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        importtype=1,
        importhandler=21,
        importprocess=5,
        importprocessdetail=7,
        destname="Operation",
        fieldname=None,
        errortext=(
            "Error de programa o inconsistencia SENTINEL_DEMO_IMPORT"
            " http://sentinel.example/secret"
        ),
    ),
    ImportLogRecord(
        log_id=920002,
        time=datetime(2026, 12, 15, 10, 42, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        importtype=2,
        importhandler=18,
        importprocess=5,
        importprocessdetail=8,
        destname="Operation",
        fieldname="pkweight",
        errortext=(
            "No value for element pkweight SENTINEL_DEMO_IMPORT"
            " http://sentinel.example/secret"
        ),
    ),
)

_DEMO_EXPORT_LOG_RECORDS: tuple[ExportLogRecord, ...] = (
    ExportLogRecord(
        log_id=930001,
        time=datetime(2026, 12, 15, 10, 41, 0, tzinfo=PLANT_TIMEZONE),
        logtype=3,
        exporthandler=7,
        destname="No record available",
        errortext=(
            "Export to web service failed SENTINEL_DEMO_EXPORT"
            " http://sentinel.example/secret 10.0.0.9"
        ),
    ),
)

_DEMO_ALARM_EVENT_RECORDS: tuple[AlarmEventRecord, ...] = (
    AlarmEventRecord(
        event_id=940001,
        time=datetime(2026, 12, 15, 10, 40, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=True,
        state=1,
        state_short_description="Offline",
    ),
    AlarmEventRecord(
        event_id=940002,
        time=datetime(2026, 12, 15, 10, 41, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=False,
        state=0,
        state_short_description="OK",
    ),
    AlarmEventRecord(
        event_id=940003,
        time=datetime(2026, 12, 15, 10, 42, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=True,
        state=1,
        state_short_description="Offline",
    ),
    AlarmEventRecord(
        event_id=940004,
        time=datetime(2026, 12, 15, 10, 43, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=False,
        state=0,
        state_short_description="OK",
    ),
    AlarmEventRecord(
        event_id=940005,
        time=datetime(2026, 12, 15, 10, 44, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=True,
        state=1,
        state_short_description="Warning: paper low",
    ),
    AlarmEventRecord(
        event_id=940006,
        time=datetime(2026, 12, 15, 10, 45, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=False,
        state=0,
        state_short_description="OK",
    ),
    AlarmEventRecord(
        event_id=940007,
        time=datetime(2026, 12, 15, 10, 46, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=True,
        state=1,
        state_short_description="Online, printer not responding.",
    ),
    AlarmEventRecord(
        event_id=940008,
        time=datetime(2026, 12, 15, 10, 47, 0, tzinfo=PLANT_TIMEZONE),
        alarm_id=301,
        alarm_code="PRINTER_OFFLINE",
        alarm_name="Printer offline",
        alarm_level=2,
        alarm_on=False,
        state=0,
        state_short_description="OK",
    ),
)

_DEMO_DEVICE_LOG_RECORDS: tuple[DeviceLogRecord, ...] = (
    DeviceLogRecord(
        log_id=950001,
        time=datetime(2026, 12, 15, 10, 40, 0, tzinfo=PLANT_TIMEZONE),
        device_id=101,
        device_name="Synthetic Printer 101",
        device_type=2,
        status=0,
    ),
    DeviceLogRecord(
        log_id=950002,
        time=datetime(2026, 12, 15, 10, 41, 0, tzinfo=PLANT_TIMEZONE),
        device_id=101,
        device_name="Synthetic Printer 101",
        device_type=2,
        status=1,
    ),
    DeviceLogRecord(
        log_id=950003,
        time=datetime(2026, 12, 15, 10, 42, 0, tzinfo=PLANT_TIMEZONE),
        device_id=101,
        device_name="Synthetic Printer 101",
        device_type=2,
        status=0,
    ),
    DeviceLogRecord(
        log_id=950004,
        time=datetime(2026, 12, 15, 10, 43, 0, tzinfo=PLANT_TIMEZONE),
        device_id=101,
        device_name="Synthetic Printer 101",
        device_type=2,
        status=2,
    ),
    DeviceLogRecord(
        log_id=950005,
        time=datetime(2026, 12, 15, 10, 44, 0, tzinfo=PLANT_TIMEZONE),
        device_id=101,
        device_name="Synthetic Printer 101",
        device_type=2,
        status=0,
    ),
)


def _matches_text(value: Any, expected: str) -> bool:
    return isinstance(value, str) and value.lower() == expected.lower()


def _contains_any(values: Sequence[Any], needle: str) -> bool:
    lowered = needle.lower()
    return any(
        isinstance(value, str) and lowered in value.lower()
        for value in values
    )


def _sort_text(value: Any) -> str:
    return value.lower() if isinstance(value, str) else ""


def _sort_int(value: Any) -> int:
    return value if isinstance(value, int) else 0


def _material_sort_key(record: MaterialRecord):
    return (
        record.code is not None,
        _sort_text(record.code),
        _sort_int(record.material),
    )


def _order_sort_key(record: OrderRecord):
    return (
        record.modified is not None,
        _sort_text(record.modified),
        _sort_int(record.order),
    )


def _lot_sort_key(record: LotRecord):
    return (
        record.created is not None,
        _sort_text(record.created),
        _sort_int(record.lot),
    )


def _demo_positive_ids(values: Sequence[int]) -> set[int]:
    wanted: set[int] = set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("lot ids must contain integers")
        if value > 0:
            wanted.add(value)
    return wanted


def _layout(
    items: tuple[tuple[str, str, str | None], ...], sql: str | None = None
) -> str:
    """Build a payload shaped like the stored ``DataRoot/Setup`` document.

    The ``XtraSerializer`` grid is escaped inside ``GridLayout/GridLayout`` and
    an embedded ``Sql`` statement sits next to it as a plain element.
    """
    properties = []
    for control, field_name, fmt in items:
        cell = (
            f'<property name="CellFormat"><property name="FormatString">{fmt}</property></property>'
            if fmt
            else ""
        )
        properties.append(
            f'<property name="{control}"><property name="FieldName">{field_name}</property>{cell}</property>'
        )
    serializer = (
        f'<XtraSerializer version="1.0"><property name="Root">{"".join(properties)}</property></XtraSerializer>'
    )
    statement = f"<Sql>{html.escape(sql, quote=False)}</Sql>" if sql else ""
    return (
        "<DataRoot><Setup>"
        f"{statement}"
        "<GridLayout><GridLayout>"
        f"{html.escape(serializer, quote=False)}"
        "</GridLayout></GridLayout>"
        "</Setup></DataRoot>"
    )


def _pivot_layout() -> str:
    """Build a synthetic PivotGrid payload with scripts and layout gaps."""
    properties = (
        '<property name="Item1">'
        '<property name="Name">fieldLot</property>'
        '<property name="FieldName">lot_code</property>'
        '<property name="Area">DataArea</property>'
        '<property name="AreaIndex">0</property>'
        "</property>"
        '<property name="Item2">'
        '<property name="Name">fieldPeso</property>'
        '<property name="FieldName">peso</property>'
        '<property name="AreaIndex">0</property>'
        "</property>"
        '<property name="Item3">'
        '<property name="Name">fieldPesoPremium</property>'
        '<property name="FieldName">peso_premium</property>'
        '<property name="Area">DataArea</property>'
        '<property name="AreaIndex">1</property>'
        '<property name="CellFormat">'
        '<property name="FormatString">n2</property>'
        "</property>"
        "</property>"
    )
    serializer = (
        '<XtraSerializer version="1.0"><property name="Root">'
        f"{properties}</property></XtraSerializer>"
    )
    sql = (
        "SELECT l.code AS lot_code, r.peso, r.peso_premium"
        " FROM dbo.synthetic_lots AS l"
        " JOIN dbo.synthetic_rows AS r ON r.lot = l.lot"
    )
    return (
        "<DataRoot><Setup>"
        f"<Sql>{html.escape(sql, quote=False)}</Sql>"
        "<IsStoredProcedureReport>false</IsStoredProcedureReport>"
        "<ExecuteSqlOnStartup>true</ExecuteSqlOnStartup>"
        "<Mp5PivotGridGridFilter>"
        "<ParamName>lot</ParamName>"
        "<TableName>l</TableName>"
        "<ColumnName>code</ColumnName>"
        "</Mp5PivotGridGridFilter>"
        "<GridLayout><GridLayout>"
        f"{html.escape(serializer, quote=False)}"
        "</GridLayout></GridLayout>"
        "<GridColumns>"
        "<PivotGridFieldSetup>"
        "<PivotGridColumnName>peso</PivotGridColumnName>"
        "<SummaryType>Sum</SummaryType>"
        "<YieldColumnCalculations>"
        "<TotalYieldColumn>peso_base</TotalYieldColumn>"
        "<DividerColumn>peso_premium</DividerColumn>"
        "<MultiplicationFactor>100</MultiplicationFactor>"
        "<AdditionConstant>0</AdditionConstant>"
        "<SummarizeDivider>true</SummarizeDivider>"
        "<SummarizeYield>false</SummarizeYield>"
        "</YieldColumnCalculations>"
        "<ScriptSetup>"
        "<CellCalculation>"
        "<IsActive>true</IsActive>"
        "<Script>e.DisplayText = str(e.Value)</Script>"
        "</CellCalculation>"
        "<TotalsCalculation>"
        "<IsActive>true</IsActive>"
        "<Script>e.DisplayText = 0</Script>"
        "</TotalsCalculation>"
        "</ScriptSetup>"
        "</PivotGridFieldSetup>"
        "<PivotGridFieldSetup>"
        "<PivotGridColumnName>costo</PivotGridColumnName>"
        "<SummaryType>Sum</SummaryType>"
        "</PivotGridFieldSetup>"
        "</GridColumns>"
        "</Setup></DataRoot>"
    )


def demo_nodes() -> tuple[Node, ...]:
    """Return a deterministic catalog covering the named modules."""
    return (
        Node(100, None, MENU_GUI, 10, True, "Producción"),
        Node(
            751,
            100,
            MENU_GUI,
            10,
            True,
            "Órdenes de Producción",
            463,
            "TFrmProductionOrders",
            _layout((("Item13", "NRO_ORDEN", "d"),)),
        ),
        Node(760, 100, MENU_GUI, 20, True, "Registro de Captura", 9005, "TFrmCatch", None),
        Node(200, None, MENU_GUI, 20, True, "Informes"),
        Node(
            800,
            200,
            MENU_GUI,
            10,
            True,
            "Producción por período",
            463,
            "TFrmProductionOrders",
            _layout(
                (
                    ("Item21", "FECHA", None),
                    ("Item13", "NRO_ORDEN", "d"),
                    ("Item30", "PESO_NETO", "n2"),
                )
            ),
        ),
        Node(
            493,
            200,
            MENU_GUI,
            20,
            True,
            "Guías de Despacho",
            285,
            "TFrmDispatchNotes",
            _layout((("Item5", "GUIA", None),)),
        ),
        Node(300, None, MENU_GUI, 30, True, "Clientes"),
        Node(
            810,
            300,
            MENU_GUI,
            10,
            True,
            "Parámetros de Clientes",
            9010,
            "TFrmCustomerParams",
            _layout(
                (("Item12", "COD_CLIENTE", None), ("Item15", "NOMBRE", None)),
                sql="SELECT COD_CLIENTE, NOMBRE FROM CLIENTES WHERE ACTIVO = 1",
            ),
        ),
        Node(400, None, MENU_GUI, 40, True, "Configuración"),
        Node(820, 400, MENU_GUI, 10, True, "Impresoras", 9020, "TFrmPrinters", None),
        Node(830, 400, MENU_GUI, 20, True, "Editor de Menú", 9030, "TFrmMenuEditor", None),
        Node(835, 400, MENU_GUI, 30, True, "Diseños", 9040, "TFrmLayouts", None),
        Node(840, 400, MENU_GUI, 40, False, "Editor heredado", 9041, "TFrmLegacyEditor", None),
        Node(900, None, 7, 50, True, "Lote 900 / 21-05", None, "TFrmLotRecord", None),
        Node(
            950,
            None,
            7,
            60,
            True,
            "Reporte PivotGrid Sintético",
            474,
            "TFrmPivotReport",
            _pivot_layout(),
        ),
    )


def _line_matches_material_code(
    line: OrderLineRecord, material_code: str
) -> bool:
    material = _DEMO_MATERIALS_BY_ID.get(line.material)
    if material is None:
        return False
    return _matches_text(material.code, material_code) or _matches_text(
        material.extcode, material_code
    )


def _payload_score(xmldata: str | None) -> tuple[bool, bool]:
    if not xmldata or not xmldata.strip():
        return (False, False)
    return (parse_layout(xmldata).sql_detected, True)


_DEMO_GRAPH_BUILT_AT = "2026-12-15T00:00:00+00:00"


def _demo_wf_evidence_ref(role: str, table_id: str) -> str:
    digest = hashlib.sha256(
        f"demo|{role}|{table_id}".encode("ascii")
    ).hexdigest()[:24]
    return f"wf:{digest}"
_DEMO_GRAPH_PILLARS = (
    "cosecha",
    "sap_packing",
    "scale",
    "integration",
    "winforms",
)


def _build_demo_graph() -> tuple[
    GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]
]:
    nodes = (
        GraphNode(
            "gui:1",
            "gui",
            "menu",
            "Menú principal",
            "dbo.base_guis",
        ),
        GraphNode(
            "menu_node:751",
            "menu_node",
            "menu",
            "Órdenes de Producción",
            "dbo.base_guinodes",
            code="TFrmProductionOrders",
        ),
        GraphNode(
            "form:285",
            "form",
            "cosecha",
            "Guías de Despacho",
            "dbo.base_guiitems",
            code="TFrmDispatchNotes",
            attributes={
                "incident_hints": {
                    "component": "scale_terminal",
                    "operation": "record_unit",
                    "error_code": "sql_datetime_conversion",
                }
            },
        ),
        GraphNode(
            "table:dbo.proc_packs",
            "table",
            "sap_packing",
            "dbo.proc_packs",
            "sys.tables",
        ),
        GraphNode(
            "table:dbo.proc_lots",
            "table",
            "cosecha",
            "dbo.proc_lots",
            "sys.tables",
        ),
        GraphNode(
            "form:274",
            "form",
            "sap_packing",
            "Órdenes de producción",
            "dbo.base_guiitems",
            code="TFrmProductionOrders",
            attributes={
                "binding_status": "resolved",
                "binding_origin": "direct",
                "primary_table": "dbo.proc_orders",
                "detail_count": 1,
                "lookup_count": 1,
                "assembly_version": "5.9.4.0",
                "binding_reasons": [],
            },
        ),
        GraphNode(
            "form:474",
            "form",
            "sap_packing",
            "Reporte PivotGrid Sintético",
            "dbo.base_guiitems",
            code="TFrmPivotReport",
        ),
        GraphNode(
            "table:dbo.proc_orders",
            "table",
            "sap_packing",
            "dbo.proc_orders",
            "sys.tables",
        ),
        GraphNode(
            "table:dbo.proc_orderl",
            "table",
            "sap_packing",
            "dbo.proc_orderl",
            "sys.tables",
        ),
        GraphNode(
            "table:dbo.base_partners",
            "table",
            "sap_packing",
            "dbo.base_partners",
            "sys.tables",
        ),
        GraphNode(
            "script:21",
            "script",
            "sap_packing",
            "Script 21",
            "dbo.base_scripts",
            attributes={"script_kind": "ironpython_unitop"},
        ),
        GraphNode(
            "unitop:104",
            "unitop",
            "sap_packing",
            "Unidad de operación 104",
            "dbo.proc_unitops",
        ),
        GraphNode(
            "station:3",
            "station",
            "sap_packing",
            "Estación 3",
            "dbo.proc_stations",
        ),
        GraphNode(
            "prunit:15",
            "prunit",
            "sap_packing",
            "Unidad de proceso 15",
            "dbo.proc_prunits",
        ),
        GraphNode(
            "prunit:16",
            "prunit",
            "sap_packing",
            "Unidad de proceso 16",
            "dbo.proc_prunits",
        ),
        GraphNode(
            "xactpath:1",
            "xactpath",
            "sap_packing",
            "Ruta transaccional 1",
            "dbo.proc_xactpaths",
        ),
        GraphNode(
            "device:101",
            "device",
            "scale",
            "Balanza demo recepción",
            "dbo.base_devices",
        ),
        GraphNode(
            "sysprogram:20",
            "sysprogram",
            "integration",
            "Router de dispositivos 20",
            "dbo.base_sysprograms",
        ),
        GraphNode(
            "import_handler:7",
            "import_handler",
            "integration",
            "Manejador de importación 7",
            "dbo.itgr_importhandlers",
        ),
        GraphNode(
            "layout:412",
            "layout",
            "sap_packing",
            "Diseño 412",
            "dbo.proc_layouts",
            tier="layout",
        ),
        GraphNode(
            "column:dbo.proc_packs.custom_itgrstatus",
            "column",
            "sap_packing",
            "custom_itgrstatus",
            "sys.columns",
            tier="column",
        ),
    )
    edges = (
        GraphEdge(
            "gui:1",
            "menu_node:751",
            "contains",
            "config_join",
            "hierarchy",
            "demo_gui_menu",
        ),
        GraphEdge(
            "menu_node:751",
            "form:285",
            "opens",
            "config_join",
            "hierarchy",
            "demo_menu_form",
        ),
        GraphEdge(
            "form:285",
            "table:dbo.proc_lots",
            "reads",
            "static_parse",
            "dependency",
            "demo_form_lots",
            impact_reverse=True,
        ),
        GraphEdge(
            "form:285",
            "table:dbo.proc_packs",
            "reads",
            "static_parse",
            "dependency",
            "demo_form_packs",
            impact_reverse=True,
        ),
        GraphEdge(
            "form:474",
            "table:dbo.proc_orderl",
            "reads",
            "static_parse",
            "dependency",
            "demo_pivot_form_orderl",
            impact_reverse=True,
        ),
        GraphEdge(
            "form:274",
            "table:dbo.proc_orders",
            "primary_table",
            "static_parse",
            "dependency",
            _demo_wf_evidence_ref("primary", "dbo.proc_orders"),
            impact_reverse=True,
            impact_forward=True,
        ),
        GraphEdge(
            "form:274",
            "table:dbo.proc_orderl",
            "detail_table",
            "static_parse",
            "dependency",
            _demo_wf_evidence_ref("detail", "dbo.proc_orderl"),
            impact_reverse=True,
            impact_forward=True,
        ),
        GraphEdge(
            "form:274",
            "table:dbo.base_partners",
            "lookup_table",
            "static_parse",
            "reference",
            _demo_wf_evidence_ref("lookup", "dbo.base_partners"),
            path_allowed=False,
        ),
        GraphEdge(
            "unitop:104",
            "script:21",
            "executes_script",
            "static_parse",
            "dependency",
            "demo_unitop_script",
            impact_reverse=True,
            impact_forward=True,
        ),
        GraphEdge(
            "prunit:15",
            "station:3",
            "contains",
            "config_join",
            "hierarchy",
            "demo_prunit_station",
        ),
        GraphEdge(
            "prunit:15",
            "xactpath:1",
            "flows_via",
            "config_join",
            "data_flow",
            "demo_prunit_path_src",
            impact_forward=True,
        ),
        GraphEdge(
            "xactpath:1",
            "prunit:16",
            "flows_to",
            "config_join",
            "data_flow",
            "demo_prunit_path_dst",
            impact_forward=True,
        ),
        GraphEdge(
            "device:101",
            "sysprogram:20",
            "routes_via",
            "config_join",
            "dependency",
            "demo_device_router",
            impact_reverse=True,
        ),
        GraphEdge(
            "import_handler:7",
            "unitop:104",
            "runs_unitop",
            "static_parse",
            "dependency",
            "demo_handler_unitop",
            impact_reverse=True,
            impact_forward=True,
        ),
        GraphEdge(
            "import_handler:7",
            "table:dbo.proc_packs",
            "maps_table",
            "static_parse",
            "data_flow",
            "demo_handler_packs",
            impact_forward=True,
        ),
        GraphEdge(
            "layout:412",
            "script:21",
            "uses_script",
            "static_parse",
            "dependency",
            "demo_layout_script",
            impact_reverse=True,
        ),
        GraphEdge(
            "table:dbo.proc_packs",
            "column:dbo.proc_packs.custom_itgrstatus",
            "has_column",
            "config_join",
            "hierarchy",
            "demo_packs_column",
        ),
    )
    report_fields = (
        kg_model.ReportField(
            "form:285",
            "PiezasPlanta",
            "sql_select",
            "piezasplanta piezas planta",
        ),
        kg_model.ReportField(
            "form:285",
            "PiezasPlanta",
            "layout_field",
            "piezasplanta piezas planta",
            caption="Piezas Planta",
        ),
        kg_model.ReportField(
            "form:285",
            "KilosRW",
            "sql_select",
            "kilosrw kilos rw",
        ),
        kg_model.ReportField(
            "form:285",
            "KilosCalibrado",
            "sql_select",
            "kiloscalibrado kilos calibrado",
        ),
        kg_model.ReportField(
            "form:285",
            "FechaCreaciónLote",
            "sql_select",
            "fechacreacionlote fecha creacion lote",
        ),
        kg_model.ReportField(
            "form:285",
            "lot:l.lot",
            "report_filter",
            "lot l",
        ),
        kg_model.ReportField(
            "form:285",
            "regtime:r.Fecha",
            "report_filter",
            "regtime r fecha",
        ),
        kg_model.ReportField(
            "form:474",
            "peso",
            "pivot_grid",
            "peso",
        ),
        kg_model.ReportField(
            "form:474",
            "costo",
            "pivot_grid",
            "costo",
        ),
        kg_model.ReportField(
            "form:474",
            "peso",
            "layout_field",
            "peso real",
            caption="Peso Real",
        ),
        kg_model.ReportField(
            "form:474",
            "regtime:p.regtime",
            "report_filter",
            "regtime p",
        ),
    )
    source_hash = kg_model.compute_source_hash(
        {
            "demo": True,
            "pillars": list(_DEMO_GRAPH_PILLARS),
            "nodes": [node.node_id for node in nodes],
            "edges": [edge.evidence_ref for edge in edges],
            "report_fields": [
                [rf.form_node_id, rf.field_name, rf.caption, rf.source]
                for rf in report_fields
            ],
        }
    )
    snapshot = kg_model.build_snapshot_metadata(
        nodes,
        edges,
        built_at=_DEMO_GRAPH_BUILT_AT,
        source_hash=source_hash,
        pillars=_DEMO_GRAPH_PILLARS,
        demo=True,
        schema_version=kg_model.REPORT_FIELDS_SCHEMA_VERSION,
        report_fields=report_fields,
    )
    return snapshot, nodes, edges


def demo_graph_data() -> tuple[
    GraphSnapshot, tuple[GraphNode, ...], tuple[GraphEdge, ...]
]:
    """Return the deterministic synthetic mini-graph without touching disk."""
    return _build_demo_graph()


demo_graph_snapshot = demo_graph_data


def demo_graph_status() -> dict[str, Any]:
    snapshot, _, _ = demo_graph_data()
    return {
        "status": "ok",
        "demo": True,
        "snapshot_id": 1,
        "schema_version": snapshot.schema_version,
        "builder_version": snapshot.builder_version,
        "built_at": snapshot.built_at,
        "source_hash": snapshot.source_hash,
        "node_count": snapshot.node_count,
        "edge_count": snapshot.edge_count,
        "report_field_count": snapshot.report_field_count,
        "counts_by_kind": dict(snapshot.counts_by_kind or {}),
        "counts_by_subsystem": dict(snapshot.counts_by_subsystem or {}),
        "pillars": list(snapshot.pillars),
        "fts5_available": kg_sqlite.fts5_supported(),
        "stale_warning": kg_model.GRAPH_STALE_WARNING,
        "warning": kg_model.GRAPH_WARNING,
    }


class DemoCatalog:
    """In-memory catalog with the same seam as the read-only adapter."""

    is_demo = True

    def __init__(self, nodes: tuple[Node, ...] | None = None) -> None:
        self._nodes = demo_nodes() if nodes is None else nodes

    def menu(self) -> tuple[Node, ...]:
        return self._nodes

    def menu_index(self) -> tuple[Node, ...]:
        return tuple(replace(node, xmldata=None) for node in self._nodes)

    def item_xml(self, guiitems: Sequence[int | None]) -> dict[int, str | None]:
        ordered: list[int] = []
        for item in guiitems:
            if item is None:
                continue
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError("guiitems must contain integer ids or None")
            ordered.append(item)
        requested = list(dict.fromkeys(ordered))
        result: dict[int, str | None] = {}
        for guiitem in requested:
            candidates = [node for node in self._nodes if node.guiitem == guiitem]
            if not candidates:
                continue
            best = candidates[0]
            best_score = _payload_score(best.xmldata)
            for node in candidates[1:]:
                score = _payload_score(node.xmldata)
                if score > best_score:
                    best = node
                    best_score = score
            result[guiitem] = best.xmldata
        return result

    def form(self, guiitem: int | None) -> tuple[Node, ...]:
        if guiitem is None:
            return ()
        return tuple(node for node in self._nodes if node.guiitem == guiitem)

    def material_lookup(
        self, request: MaterialLookupRequest
    ) -> tuple[list[MaterialRecord], bool]:
        matches = list(_DEMO_MATERIALS)
        if request.active_only:
            matches = [material for material in matches if material.active]
        if request.material is not None:
            matches = [
                material
                for material in matches
                if material.material == request.material
            ]
        if request.code is not None:
            matches = [
                material
                for material in matches
                if _matches_text(material.code, request.code)
                or _matches_text(material.extcode, request.code)
            ]
        if request.query is not None:
            matches = [
                material
                for material in matches
                if _contains_any(
                    (
                        material.code,
                        material.name,
                        material.shname,
                        material.extcode,
                    ),
                    request.query,
                )
            ]
        matches.sort(key=_material_sort_key)
        start = (request.page - 1) * request.page_size
        visible = matches[start : start + request.page_size]
        has_more = start + len(visible) < len(matches)
        records = [
            replace(
                material,
                packaging=(
                    material.packaging
                    if request.include_packaging
                    else ()
                ),
            )
            for material in visible
        ]
        return records, has_more

    def order_lookup(
        self, request: OrderLookupRequest
    ) -> tuple[list[OrderRecord], bool]:
        matches = list(_DEMO_ORDERS)
        if request.active_only:
            matches = [order for order in matches if order.active]
        if request.order is not None:
            matches = [order for order in matches if order.order == request.order]
        if request.code is not None:
            matches = [
                order
                for order in matches
                if _matches_text(order.code, request.code)
                or _matches_text(order.extcode, request.code)
            ]
        if request.query is not None:
            matches = [
                order
                for order in matches
                if _contains_any(
                    (order.code, order.name, order.extcode), request.query
                )
            ]
        if request.material is not None:
            matches = [
                order
                for order in matches
                if any(
                    line.material == request.material for line in order.lines
                )
            ]
        if request.material_code is not None:
            matches = [
                order
                for order in matches
                if any(
                    _line_matches_material_code(line, request.material_code)
                    for line in order.lines
                )
            ]
        matches.sort(key=_order_sort_key, reverse=True)
        start = (request.page - 1) * request.page_size
        visible = matches[start : start + request.page_size]
        has_more = start + len(visible) < len(matches)
        records: list[OrderRecord] = []
        for order in visible:
            if request.include_lines:
                records.append(
                    replace(
                        order,
                        lines=order.lines[:MAX_LINES_PER_ORDER],
                        lines_truncated=len(order.lines) > MAX_LINES_PER_ORDER,
                    )
                )
            else:
                records.append(
                    replace(order, lines=(), lines_truncated=False)
                )
        return records, has_more

    def lot_lookup(
        self, request: LotLookupRequest
    ) -> tuple[list[LotRecord], bool]:
        matches = list(_DEMO_LOTS)
        if request.active_only:
            matches = [lot for lot in matches if lot.active]
        if request.lot is not None:
            matches = [lot for lot in matches if lot.lot == request.lot]
        if request.code is not None:
            matches = [
                lot
                for lot in matches
                if _matches_text(lot.code, request.code)
                or _matches_text(lot.extcode, request.code)
            ]
        if request.query is not None:
            matches = [
                lot
                for lot in matches
                if _contains_any(
                    (lot.code, lot.name, lot.extcode, lot.cus_ncert),
                    request.query,
                )
            ]
        matches.sort(key=_lot_sort_key, reverse=True)
        start = (request.page - 1) * request.page_size
        visible = matches[start : start + request.page_size]
        has_more = start + len(visible) < len(matches)
        return visible, has_more

    def product_360(self, request: Product360Request) -> dict[str, Any]:
        if not isinstance(request, Product360Request):
            raise ValueError("request must be a Product360Request")

        def candidate(
            record: MaterialRecord, matched_field: str
        ) -> MaterialCandidate:
            return MaterialCandidate(
                material=(
                    record.material
                    if isinstance(record.material, int)
                    else 0
                ),
                code=(
                    record.code if isinstance(record.code, str) else None
                ),
                extcode=(
                    record.extcode
                    if isinstance(record.extcode, str)
                    else None
                ),
                name=(
                    record.name if isinstance(record.name, str) else None
                ),
                active=record.active,
                matched_field=matched_field,
            )

        code = request.code or ""
        candidates: list[MaterialCandidate] = []
        material: MaterialRecord | None = None
        field_precedence = {
            "code": 0,
            "extcode": 1,
            "custom_sapdescription1": 2,
            "customer_extcode": 3,
        }
        if request.material_id is not None:
            for record in _DEMO_PRODUCT_360_MATERIALS:
                if record.material == request.material_id:
                    material = record
                    candidates = [candidate(record, "material")]
                    break
        else:
            entries: dict[
                int, tuple[MaterialCandidate, MaterialRecord]
            ] = {}

            def add_entry(
                record: MaterialRecord, matched_field: str
            ) -> None:
                key = (
                    record.material
                    if isinstance(record.material, int)
                    else 0
                )
                item = candidate(record, matched_field)
                existing = entries.get(key)
                if existing is None or field_precedence[
                    matched_field
                ] < field_precedence[existing[0].matched_field]:
                    entries[key] = (item, record)

            for record in _DEMO_PRODUCT_360_MATERIALS:
                if _matches_text(record.code, code):
                    add_entry(record, "code")
                elif _matches_text(record.extcode, code):
                    add_entry(record, "extcode")
            for override in _DEMO_PRODUCT_360_OVERRIDES:
                if not _matches_text(override.custom_sapdescription1, code):
                    continue
                material_key = override.material
                if material_key is None:
                    continue
                record = _DEMO_PRODUCT_360_MATERIALS_BY_ID.get(
                    material_key
                )
                if record is None:
                    continue
                add_entry(record, "custom_sapdescription1")
            ordered_keys = sorted(entries)
            candidates = [entries[key][0] for key in ordered_keys]
            if len(candidates) == 1:
                material = entries[ordered_keys[0]][1]

        if len(candidates) != 1 or material is None:
            return assemble_product_360(
                request=request,
                candidates=candidates,
                material=None,
                demo=True,
            )

        def overrides_for(
            record: MaterialRecord,
        ) -> list[CustomerOverrideRecord]:
            return [
                override
                for override in _DEMO_PRODUCT_360_OVERRIDES
                if override.material == record.material
                and (
                    request.customer_id is None
                    or override.customer == request.customer_id
                )
            ]

        def child_outcome(items: Sequence[Any]) -> ChildFetchOutcome:
            item_tuple = tuple(items)
            if len(item_tuple) > request.max_children:
                return ChildFetchOutcome(
                    status="available",
                    items=item_tuple[: request.max_children],
                    truncated=True,
                    truncation_reason="row_limit",
                    narrow_by=("max_children",),
                )
            return ChildFetchOutcome(
                status="available" if item_tuple else "empty",
                items=item_tuple,
            )

        def fetch_packaging(
            record: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            source = _DEMO_PRODUCT_360_MATERIALS_BY_ID.get(record.material)
            return child_outcome(
                source.packaging if source is not None else ()
            )

        def fetch_customer_overrides(
            record: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            return child_outcome(overrides_for(record))

        def fetch_content_specs(
            record: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            spec_ids = list(
                _DEMO_PRODUCT_360_SPEC_LINKS.get(record.material, ())
            )
            for override in overrides_for(record):
                for spec_id in (
                    override.item_content_spec,
                    override.pack_content_spec,
                ):
                    if spec_id is not None and spec_id not in spec_ids:
                        spec_ids.append(spec_id)
            items = [
                _DEMO_PRODUCT_360_CONTENT_SPECS[spec_id]
                for spec_id in sorted(spec_ids)
                if spec_id in _DEMO_PRODUCT_360_CONTENT_SPECS
            ]
            return child_outcome(items)

        def fetch_layouts(
            record: MaterialRecord, _request: Product360Request
        ) -> ChildFetchOutcome:
            roles: dict[int, list[str]] = {}
            for layout_id, role in _DEMO_PRODUCT_360_LAYOUT_LINKS.get(
                record.material, ()
            ):
                roles.setdefault(layout_id, []).append(role)
            for override in overrides_for(record):
                if override.layout_id is not None:
                    roles.setdefault(override.layout_id, []).append(
                        "customer_item_layout"
                    )
            items: list[LayoutSummaryRecord] = []
            for layout_id in sorted(roles):
                summary = _DEMO_PRODUCT_360_LAYOUTS.get(layout_id)
                if summary is None:
                    continue
                items.append(
                    replace(
                        summary,
                        role=",".join(
                            dict.fromkeys(roles[layout_id])
                        ),
                    )
                )
            return child_outcome(items)

        return assemble_product_360(
            request=request,
            candidates=candidates,
            material=replace(material, packaging=()),
            fetch_packaging=fetch_packaging,
            fetch_customer_overrides=fetch_customer_overrides,
            fetch_content_specs=fetch_content_specs,
            fetch_layouts=fetch_layouts,
            demo=True,
        )

    def lots_by_ids(self, lot_ids: Sequence[int]) -> list[LotRecord]:
        wanted = _demo_positive_ids(lot_ids)
        return [lot for lot in _DEMO_LOTS if lot.lot in wanted]

    def orders_by_source_lots(
        self, lot_ids: Sequence[int]
    ) -> list[dict[str, Any]]:
        wanted = _demo_positive_ids(lot_ids)
        rows: list[dict[str, Any]] = []
        for order in _DEMO_ORDERS:
            for line in order.lines:
                if line.sourcelot not in wanted:
                    continue
                rows.append(
                    {
                        "sourcelot": line.sourcelot,
                        "order": order.order,
                        "order_code": order.code,
                        "amount": line.amount,
                        "curamount": line.curamount,
                        "pndamount": line.pndamount,
                    }
                )
        return rows

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]:
        request = parse_tables_request(
            schema=schema, query=query, page=page, page_size=page_size
        )
        matches = list(_DEMO_SQL_TABLES)
        if request.schema is not None:
            matches = [
                table
                for table in matches
                if table.schema.lower() == request.schema.lower()
            ]
        if request.query is not None:
            needle = request.query.lower()
            matches = [table for table in matches if needle in table.table.lower()]
        start = (request.page - 1) * request.page_size
        visible = matches[start : start + request.page_size]
        has_more = start + len(visible) < len(matches)
        return (visible, has_more)

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]:
        target = parse_table_target(schema=schema, table=table)
        key = (target.schema.lower(), target.table.lower())
        return list(_DEMO_SQL_COLUMNS.get(key, ()))

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None:
        target = parse_table_target(schema=schema, table=table)
        key = (target.schema.lower(), target.table.lower())
        approx_rows = _DEMO_SQL_COUNTS.get(key)
        if approx_rows is None:
            return None
        matched = next(
            item
            for item in _DEMO_SQL_TABLES
            if (item.schema.lower(), item.table.lower()) == key
        )
        return SqlRowCount(
            schema=matched.schema, table=matched.table, approx_rows=approx_rows
        )

    def scale_events_available(self) -> bool:
        return True

    def scale_events(
        self, start: datetime, end: datetime, limit: int
    ) -> tuple[ScaleEvent, ...]:
        matches = [
            event
            for event in _DEMO_SCALE_EVENTS
            if start <= event.time < end
        ]
        return tuple(matches[:limit])

    def scale_context(
        self, event_ref: int, lookback_hours: int
    ) -> dict[str, Any] | None:
        if (
            isinstance(event_ref, bool)
            or not isinstance(event_ref, int)
            or event_ref < 1
        ):
            raise ValueError("event_ref must be a positive integer")
        if (
            isinstance(lookback_hours, bool)
            or not isinstance(lookback_hours, int)
            or not 1 <= lookback_hours <= 24
        ):
            raise ValueError(
                "lookback_hours must be an integer between 1 and 24"
            )
        template = _DEMO_SCALE_CONTEXT.get(event_ref)
        if template is None:
            return None
        return {
            "controller_id": template["controller_id"],
            "event_time": template["event_time"],
            "initializations": [
                dict(item) for item in template["initializations"]
            ],
            "devices": [dict(item) for item in template["devices"]],
            "truncated": template["truncated"],
        }

    def device_inventory(
        self, request: DeviceInventoryRequest
    ) -> tuple[list[DeviceRecord], bool]:
        if not isinstance(request, DeviceInventoryRequest):
            raise ValueError("request must be a DeviceInventoryRequest")
        request = parse_device_request(
            query=request.query,
            device_id=request.device_id,
            include_inactive=request.include_inactive,
            after_id=request.after_id,
            max_rows=request.max_rows,
        )
        matches = list(_DEMO_DEVICES)
        if not request.include_inactive:
            matches = [device for device in matches if device.active]
        if request.device_id is not None:
            matches = [
                device
                for device in matches
                if device.device_id == request.device_id
            ]
        if request.query is not None:
            needle = request.query.lower()
            matches = [
                device
                for device in matches
                if isinstance(device.name, str)
                and needle in device.name.lower()
            ]
        matches = [
            device for device in matches if device.device_id > request.after_id
        ]
        matches.sort(key=lambda device: device.device_id)
        window = matches[: request.max_rows + 1]
        has_more = len(window) > request.max_rows
        records = [
            replace(device, address=validated_ipv4(device.address))
            for device in window[: request.max_rows]
        ]
        return records, has_more

    def shift_schedule(self) -> dict[str, Any]:
        return shifts.demo_shift_schedule_raw()

    def device_status_available(self) -> bool:
        return True

    def device_status(self, device_id: int) -> dict[str, Any] | None:
        return _DEMO_DEVICE_STATUSES.get(device_id)

    def sap_packing_available(self) -> bool:
        return True

    def sap_packing_records(
        self, start: datetime, end: datetime, max_rows: int
    ) -> tuple[tuple[PackingIntegrationRecord, ...], bool]:
        matches = [
            record
            for record in _DEMO_SAP_PACKING_RECORDS
            if start <= record.regtime < end
        ]
        return tuple(matches[:max_rows]), len(matches) > max_rows

    def system_log_errors_available(self) -> bool:
        return True

    def system_log_errors(
        self,
        start: datetime,
        end: datetime,
        max_rows: int,
        *,
        logtype: str = "all",
        obj_contains: str | None = None,
    ) -> tuple[list[SystemLogRecord], bool]:
        def aware(value: datetime) -> datetime:
            if value.tzinfo is None or value.utcoffset() is None:
                return value.replace(tzinfo=PLANT_TIMEZONE)
            return value.astimezone(PLANT_TIMEZONE)

        start_time = aware(start)
        end_time = aware(end)
        logtype_codes = {"error": 3, "warning": 2, "info": 1}
        wanted_logtype = logtype_codes.get(logtype)
        needle = obj_contains.casefold() if isinstance(obj_contains, str) else None
        matches = []
        for record in _DEMO_SYSTEM_LOG_RECORDS:
            observed = aware(record.time)
            if not start_time <= observed < end_time:
                continue
            if wanted_logtype is not None and record.logtype != wanted_logtype:
                continue
            if needle is not None:
                if not isinstance(record.obj, str) or needle not in record.obj.casefold():
                    continue
            matches.append(record)
        top_limit = min(max(max_rows * 4, max_rows + 1), 500)
        return matches[:top_limit], len(matches) > top_limit

    def integration_logs_available(self) -> bool:
        return True

    def integration_errors(
        self, request: IntegrationErrorsRequest
    ) -> dict[str, Any]:
        if not isinstance(request, IntegrationErrorsRequest):
            raise ObservabilityQueryError(
                "invalid_request",
                "request must be an IntegrationErrorsRequest",
            )

        def aware(value: datetime) -> datetime:
            if value.tzinfo is None or value.utcoffset() is None:
                return value.replace(tzinfo=PLANT_TIMEZONE)
            return value.astimezone(PLANT_TIMEZONE)

        start_time = aware(request.start)
        end_time = aware(request.end)
        ws_summary = []
        ws_records = []
        import_records = []
        export_records = []
        if request.source in ("all", "ws_staging"):
            ws_summary = [
                row
                for row in _DEMO_WS_SUMMARY
                if request.export_type is None
                or row.exporttype == request.export_type
            ]
            for record in _DEMO_WS_STAGING_RECORDS:
                if not start_time <= aware(record.time) < end_time:
                    continue
                if (
                    request.export_type is not None
                    and record.exporttype != request.export_type
                ):
                    continue
                if request.only_failures:
                    has_error = (
                        isinstance(record.lasterror, str)
                        and bool(record.lasterror.strip())
                    )
                    if not (
                        record.status != 3
                        or record.retrycount > 0
                        or has_error
                    ):
                        continue
                ws_records.append(record)
        if request.source in ("all", "import_logs"):
            for record in _DEMO_IMPORT_LOG_RECORDS:
                if not start_time <= aware(record.time) < end_time:
                    continue
                if (
                    request.handler_id is not None
                    and record.importhandler != request.handler_id
                ):
                    continue
                import_records.append(record)
        if request.source in ("all", "export_logs"):
            for record in _DEMO_EXPORT_LOG_RECORDS:
                if not start_time <= aware(record.time) < end_time:
                    continue
                if (
                    request.handler_id is not None
                    and record.exporthandler != request.handler_id
                ):
                    continue
                export_records.append(record)
        truncated = any(
            len(items) > request.max_rows
            for items in (ws_summary, ws_records, import_records, export_records)
        )
        return {
            "ws_summary": ws_summary[: request.max_rows],
            "ws_records": ws_records[: request.max_rows],
            "import_records": import_records[: request.max_rows],
            "export_records": export_records[: request.max_rows],
            "truncated": truncated,
        }

    def alarm_logs_available(self) -> bool:
        return True

    def device_alarm_errors(
        self, request: DeviceAlarmErrorsRequest
    ) -> dict[str, Any]:
        if not isinstance(request, DeviceAlarmErrorsRequest):
            raise ObservabilityQueryError(
                "invalid_request",
                "request must be a DeviceAlarmErrorsRequest",
            )

        def aware(value: datetime) -> datetime:
            if value.tzinfo is None or value.utcoffset() is None:
                return value.replace(tzinfo=PLANT_TIMEZONE)
            return value.astimezone(PLANT_TIMEZONE)

        start_time = aware(request.start)
        end_time = aware(request.end)
        alarms = []
        devices = []
        if request.source in ("all", "alarms"):
            for record in _DEMO_ALARM_EVENT_RECORDS:
                if not start_time <= aware(record.time) < end_time:
                    continue
                if request.only_active_alarms and not record.alarm_on:
                    continue
                if (
                    request.alarm_id is not None
                    and record.alarm_id != request.alarm_id
                ):
                    continue
                alarms.append(record)
        if request.source in ("all", "device_log"):
            for record in _DEMO_DEVICE_LOG_RECORDS:
                if not start_time <= aware(record.time) < end_time:
                    continue
                if (
                    request.device_id is not None
                    and record.device_id != request.device_id
                ):
                    continue
                devices.append(record)
        top_limit = min(max(request.max_rows * 4, request.max_rows + 1), 500)
        truncated = len(alarms) > top_limit or len(devices) > top_limit
        return {
            "alarm_records": alarms[:top_limit],
            "device_records": devices[:top_limit],
            "truncated": truncated,
        }

    def execute_readonly(
        self, statement: str, params=(), *, max_rows: int = 100
    ) -> QueryResult:
        raise CatalogUnavailable(
            "Historical Cosecha execution is unavailable in demo mode"
        )

    def execute_approved_report(self, prepared) -> Any:
        raise CatalogUnavailable("report_run is disabled in demo mode")
