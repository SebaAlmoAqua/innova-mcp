import json
from dataclasses import fields

import pytest

from innova_reader.plant_lookups import (
    DEFAULT_PAGE_SIZE,
    MAX_LINES_PER_ORDER,
    MAX_PAGE_SIZE,
    MAX_TEXT_LENGTH,
    REPLICA_WARNING,
    LotRecord,
    MaterialLookupRequest,
    MaterialRecord,
    OrderLineRecord,
    OrderLookupRequest,
    OrderRecord,
    LotLookupRequest,
    PackagingLine,
    PlantLookupError,
    lots_view,
    materials_view,
    orders_view,
    parse_lot_request,
    parse_material_request,
    parse_order_request,
)


def sample_packaging_line():
    return PackagingLine(
        sequence=1,
        packaging_material=9005,
        packaging_code="SYN-PKG-005",
        packaging_name="Synthetic liner bag",
        count=1.0,
        custom_pkweight=None,
        custom_istare=None,
        packaging_pkweight=0.5,
    )


def sample_material():
    return MaterialRecord(
        material=9001,
        code="SYN-RAW-001",
        name="Frozen fillet block",
        shname="Fillet block",
        extcode="EXT-RAW-001",
        active=True,
        systemtype=1,
        materialtype=1,
        materialtype_name="Raw material",
        bom=9100,
        bom_code="BOM-9100",
        bom_name="Synthetic filleting BOM",
        pkweight=25.0,
        pieceweight=5.0,
        packsize=6,
        stacksize=5,
        palletpsize=30,
        palletssize=4,
        pklength=60.0,
        pkwidth=40.0,
        pkheight=30.0,
        barcode="SYN0009001",
        itlabels=1,
        pklabels=1,
        stlabels=1,
        palabels=1,
        expire1=30,
        expire2=60,
        expire3=90,
        modified="2026-01-10T08:00:00",
        packaging=(sample_packaging_line(),),
    )


def sample_order_line():
    return OrderLineRecord(
        sequence=1,
        material=9001,
        material_code="SYN-RAW-001",
        material_name="Frozen fillet block",
        olstatus=1,
        amount=120.0,
        curamount=20.0,
        pndamount=100.0,
        completepercentage=16.67,
        sourcelot=8801,
        bom=9100,
        prdaymin=1,
        prdaymax=5,
        expire1=30,
        packsize=6,
    )


def sample_order():
    return OrderRecord(
        order=9501,
        code="SYN-ORD-101",
        name="Synthetic order alpha",
        extcode="EXT-ORD-101",
        active=True,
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
        modified="2026-02-10T10:00:00",
        lines=(sample_order_line(),),
        lines_truncated=True,
    )


def sample_lot():
    return LotRecord(
        lot=9701,
        code="SYN-LOT-001",
        name="Synthetic raw lot one",
        shname="Lot one",
        extcode="EXT-LOT-001",
        active=True,
        lotstatus=1,
        lottype=1,
        created="2026-02-01T08:00:00",
        modified="2026-02-02T08:00:00",
        begtime="2026-02-01T08:00:00",
        endtime=None,
        validfrom="2026-02-01T00:00:00",
        validto="2026-02-28T00:00:00",
        bom=9100,
        expectedcount=100.0,
        currentcount=40.0,
        cus_ncert="CERT-001",
        plot="PLOT-A",
    )


def test_constants_match_bounded_contract():
    assert DEFAULT_PAGE_SIZE == 25
    assert MAX_PAGE_SIZE == 100
    assert MAX_TEXT_LENGTH == 128
    assert MAX_LINES_PER_ORDER == 100
    assert REPLICA_WARNING == (
        "Read-only historical replica data; verify live Innova before operational changes."
    )


def test_record_field_order_matches_contract():
    assert [field.name for field in fields(PackagingLine)] == [
        "sequence",
        "packaging_material",
        "packaging_code",
        "packaging_name",
        "count",
        "custom_pkweight",
        "custom_istare",
        "packaging_pkweight",
    ]
    assert [field.name for field in fields(MaterialRecord)] == [
        "material",
        "code",
        "name",
        "shname",
        "extcode",
        "active",
        "systemtype",
        "materialtype",
        "materialtype_name",
        "bom",
        "bom_code",
        "bom_name",
        "pkweight",
        "pieceweight",
        "packsize",
        "stacksize",
        "palletpsize",
        "palletssize",
        "pklength",
        "pkwidth",
        "pkheight",
        "barcode",
        "itlabels",
        "pklabels",
        "stlabels",
        "palabels",
        "expire1",
        "expire2",
        "expire3",
        "modified",
        "packaging",
    ]
    assert [field.name for field in fields(OrderLineRecord)] == [
        "sequence",
        "material",
        "material_code",
        "material_name",
        "olstatus",
        "amount",
        "curamount",
        "pndamount",
        "completepercentage",
        "sourcelot",
        "bom",
        "prdaymin",
        "prdaymax",
        "expire1",
        "packsize",
    ]
    assert [field.name for field in fields(OrderRecord)] == [
        "order",
        "code",
        "name",
        "extcode",
        "active",
        "orderstatus",
        "ordertype",
        "priority",
        "validfrom",
        "validto",
        "begtime",
        "endtime",
        "dispatchtime",
        "amount",
        "curamount",
        "pndamount",
        "completepercentage",
        "modified",
        "lines",
        "lines_truncated",
    ]
    assert [field.name for field in fields(LotRecord)] == [
        "lot",
        "code",
        "name",
        "shname",
        "extcode",
        "active",
        "lotstatus",
        "lottype",
        "created",
        "modified",
        "begtime",
        "endtime",
        "validfrom",
        "validto",
        "bom",
        "expectedcount",
        "currentcount",
        "cus_ncert",
        "plot",
    ]


def test_parse_material_request_defaults():
    assert parse_material_request() == MaterialLookupRequest(
        material=None,
        code=None,
        query=None,
        active_only=True,
        include_packaging=True,
        page=1,
        page_size=25,
    )


def test_parse_order_request_defaults():
    assert parse_order_request() == OrderLookupRequest(
        order=None,
        code=None,
        material=None,
        material_code=None,
        query=None,
        active_only=True,
        include_lines=True,
        page=1,
        page_size=25,
    )


def test_parse_lot_request_defaults():
    assert parse_lot_request() == LotLookupRequest(
        lot=None,
        code=None,
        query=None,
        active_only=False,
        page=1,
        page_size=25,
    )


@pytest.mark.parametrize("value", [0, -1, True, False, "7", 7.0])
def test_positive_identifiers_reject_invalid_values(value):
    with pytest.raises(PlantLookupError) as caught:
        parse_material_request(material=value)
    assert caught.value.code == "invalid_filter"
    with pytest.raises(PlantLookupError) as caught:
        parse_order_request(order=value)
    assert caught.value.code == "invalid_filter"
    with pytest.raises(PlantLookupError) as caught:
        parse_order_request(material=value)
    assert caught.value.code == "invalid_filter"
    with pytest.raises(PlantLookupError) as caught:
        parse_lot_request(lot=value)
    assert caught.value.code == "invalid_filter"


def test_positive_identifiers_accept_positive_integers():
    assert parse_material_request(material=9001).material == 9001
    assert parse_order_request(order=9501, material=9001).order == 9501
    assert parse_order_request(order=9501, material=9001).material == 9001
    assert parse_lot_request(lot=9701).lot == 9701


@pytest.mark.parametrize("field", ["code", "query"])
@pytest.mark.parametrize(
    "value", ["\tvalue", "value\n", "\x00value", "va\x7flue"]
)
def test_material_text_filters_reject_control_characters_before_strip(
    field, value
):
    with pytest.raises(PlantLookupError) as caught:
        parse_material_request(**{field: value})
    assert caught.value.code == "invalid_filter"


def test_order_and_lot_text_filters_reject_control_characters_and_non_strings():
    for parser, kwargs in (
        (parse_order_request, {"code": "bad\rcode"}),
        (parse_order_request, {"material_code": "\traw"}),
        (parse_order_request, {"query": "bad\x00query"}),
        (parse_lot_request, {"code": "bad\ncode"}),
        (parse_lot_request, {"query": 123}),
        (parse_material_request, {"code": 123}),
    ):
        with pytest.raises(PlantLookupError) as caught:
            parser(**kwargs)
        assert caught.value.code == "invalid_filter"


def test_text_filters_strip_whitespace_and_map_blank_to_none():
    request = parse_order_request(
        code="  SYN-ORD-101  ",
        material_code="  EXT-RAW-001  ",
        query="   ",
    )
    assert request.code == "SYN-ORD-101"
    assert request.material_code == "EXT-RAW-001"
    assert request.query is None
    assert parse_lot_request(lot=None, query="   ").query is None


def test_text_filters_reject_values_longer_than_the_limit_after_stripping():
    accepted = parse_material_request(query="  " + "x" * MAX_TEXT_LENGTH + "  ")
    assert accepted.query == "x" * MAX_TEXT_LENGTH

    for parser, field in (
        (parse_material_request, "code"),
        (parse_order_request, "material_code"),
        (parse_lot_request, "query"),
    ):
        with pytest.raises(PlantLookupError) as caught:
            parser(**{field: "x" * (MAX_TEXT_LENGTH + 1)})
        assert caught.value.code == "invalid_filter"


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_material_booleans_must_be_bools(value):
    with pytest.raises(PlantLookupError) as caught:
        parse_material_request(active_only=value)
    assert caught.value.code == "invalid_filter"
    with pytest.raises(PlantLookupError) as caught:
        parse_material_request(include_packaging=value)
    assert caught.value.code == "invalid_filter"


def test_order_and_lot_booleans_must_be_bools():
    for parser, kwargs in (
        (parse_order_request, {"active_only": 1}),
        (parse_order_request, {"include_lines": "yes"}),
        (parse_lot_request, {"active_only": 2}),
    ):
        with pytest.raises(PlantLookupError) as caught:
            parser(**kwargs)
        assert caught.value.code == "invalid_filter"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": 0},
        {"page": -1},
        {"page": True},
        {"page": "1"},
        {"page": 1.0},
        {"page_size": 0},
        {"page_size": MAX_PAGE_SIZE + 1},
        {"page_size": True},
        {"page_size": "25"},
    ],
)
def test_pagination_rejects_invalid_values(kwargs):
    with pytest.raises(PlantLookupError) as caught:
        parse_material_request(**kwargs)
    assert caught.value.code == "invalid_pagination"


def test_pagination_accepts_the_documented_bounds():
    request = parse_material_request(page=1, page_size=MAX_PAGE_SIZE)
    assert request.page == 1
    assert request.page_size == MAX_PAGE_SIZE


def test_materials_view_is_json_safe_with_filters_and_warning():
    request = parse_material_request(query="raw", page=2, page_size=10)
    payload = materials_view([sample_material()], request, has_more=True)

    assert payload["page"] == 2
    assert payload["page_size"] == 10
    assert payload["filters"] == {
        "material": None,
        "code": None,
        "query": "raw",
        "active_only": True,
        "include_packaging": True,
    }
    assert payload["returned"] == 1
    assert payload["has_more"] is True
    assert payload["warning"] == REPLICA_WARNING
    item = payload["items"][0]
    assert item["material"] == 9001
    assert item["code"] == "SYN-RAW-001"
    assert item["active"] is True
    assert item["modified"] == "2026-01-10T08:00:00"
    assert isinstance(item["packaging"], list)
    assert item["packaging"][0] == {
        "sequence": 1,
        "packaging_material": 9005,
        "packaging_code": "SYN-PKG-005",
        "packaging_name": "Synthetic liner bag",
        "count": 1.0,
        "custom_pkweight": None,
        "custom_istare": None,
        "packaging_pkweight": 0.5,
    }
    json.dumps(payload)


def test_orders_view_is_json_safe_with_lines_and_filters():
    request = parse_order_request(material=9001, include_lines=False, page=3)
    payload = orders_view([sample_order()], request, has_more=False)

    assert payload["page"] == 3
    assert payload["page_size"] == 25
    assert payload["filters"] == {
        "order": None,
        "code": None,
        "material": 9001,
        "material_code": None,
        "query": None,
        "active_only": True,
        "include_lines": False,
    }
    assert payload["returned"] == 1
    assert payload["has_more"] is False
    assert payload["warning"] == REPLICA_WARNING
    item = payload["items"][0]
    assert item["order"] == 9501
    assert item["lines_truncated"] is True
    assert isinstance(item["lines"], list)
    assert item["lines"][0]["material_code"] == "SYN-RAW-001"
    assert item["lines"][0]["amount"] == 120.0
    json.dumps(payload)


def test_lots_view_is_json_safe_with_filters():
    request = parse_lot_request(query="cert", page=1, page_size=5)
    payload = lots_view([sample_lot()], request, has_more=True)

    assert payload["page"] == 1
    assert payload["page_size"] == 5
    assert payload["filters"] == {
        "lot": None,
        "code": None,
        "query": "cert",
        "active_only": False,
    }
    assert payload["returned"] == 1
    assert payload["has_more"] is True
    assert payload["warning"] == REPLICA_WARNING
    item = payload["items"][0]
    assert item["lot"] == 9701
    assert item["code"] == "SYN-LOT-001"
    assert item["endtime"] is None
    assert item["expectedcount"] == 100.0
    assert item["cus_ncert"] == "CERT-001"
    assert item["plot"] == "PLOT-A"
    json.dumps(payload)
