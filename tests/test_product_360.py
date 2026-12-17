import json
import sqlite3

import pytest

from innova_reader.plant_lookups import MaterialRecord, PackagingLine
from innova_reader.product_360 import (
    DEFAULT_MAX_CHILDREN,
    DEFAULT_MAX_PAYLOAD_BYTES,
    MAX_CHILDREN_LIMIT,
    PRODUCT_360_OBSERVATION_WARNING,
    SECTION_STATUSES,
    ChildFetchOutcome,
    ContentSpecRecord,
    CustomerOverrideRecord,
    LayoutSummaryRecord,
    MaterialCandidate,
    Product360Request,
    Product360ValidationError,
    assemble_product_360,
    validate_product_360_request,
)


def sample_material(*, active: bool = True) -> MaterialRecord:
    return MaterialRecord(
        material=9001,
        code="SYN-RAW-001",
        name="Base product name",
        shname="Base product",
        extcode="EXT-RAW-001",
        active=active,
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
        packaging=(),
    )


def sample_candidate(material: int = 9001) -> MaterialCandidate:
    return MaterialCandidate(
        material=material,
        code="SYN-RAW-001",
        extcode="EXT-RAW-001",
        name="Base product name",
        active=True,
        matched_field="code",
    )


def sample_packaging(sequence: int = 1) -> PackagingLine:
    return PackagingLine(
        sequence=sequence,
        packaging_material=9000 + sequence,
        packaging_code=f"PKG-{sequence}",
        packaging_name=f"Packaging {sequence}",
        count=1.0,
        custom_pkweight=None,
        custom_istare=None,
        packaging_pkweight=0.5,
    )


def sample_override(record_id: int = 1) -> CustomerOverrideRecord:
    return CustomerOverrideRecord(
        record_id=record_id,
        material=9001,
        customer=77,
        customer_code="CUST-77",
        customer_name="Synthetic customer",
        name=f"Customer product {record_id}",
        active=True,
        custom_sapdescription1="SAP description",
        item_content_spec=501,
        pack_content_spec=502,
        layout_id=601,
        bom=9100,
    )


def sample_spec(spec_id: int = 501) -> ContentSpecRecord:
    return ContentSpecRecord(
        contentspec=spec_id,
        code=f"SPEC-{spec_id}",
        name=f"Content spec {spec_id}",
        active=True,
        nominal_min="1.0",
        nominal_max="2.0",
        nominal_fix=None,
        unit="kg",
        count_min=1,
        count_max=10,
        tare="0.05",
    )


def sample_layout(layout_id: int = 601) -> LayoutSummaryRecord:
    return LayoutSummaryRecord(
        layout=layout_id,
        code=f"LAY-{layout_id}",
        name=f"Layout {layout_id}",
        active=True,
        media_type=1,
        role="primary",
    )


def ok_callbacks(
    *,
    packaging_items=(sample_packaging(),),
    override_items=(sample_override(),),
    spec_items=(sample_spec(),),
    layout_items=(sample_layout(),),
):
    calls = {"packaging": 0, "overrides": 0, "specs": 0, "layouts": 0}

    def fetch_packaging(material, request):
        calls["packaging"] += 1
        return ChildFetchOutcome(status="available", items=tuple(packaging_items))

    def fetch_overrides(material, request):
        calls["overrides"] += 1
        return ChildFetchOutcome(status="available", items=tuple(override_items))

    def fetch_specs(material, request):
        calls["specs"] += 1
        return ChildFetchOutcome(status="available", items=tuple(spec_items))

    def fetch_layouts(material, request):
        calls["layouts"] += 1
        return ChildFetchOutcome(status="available", items=tuple(layout_items))

    return calls, fetch_packaging, fetch_overrides, fetch_specs, fetch_layouts


def test_constants_match_contract() -> None:
    assert DEFAULT_MAX_CHILDREN == 50
    assert MAX_CHILDREN_LIMIT == 200
    assert DEFAULT_MAX_PAYLOAD_BYTES == 128 * 1024
    assert SECTION_STATUSES == (
        "available",
        "empty",
        "not_requested",
        "unavailable",
        "truncated",
        "unverified",
    )
    assert PRODUCT_360_OBSERVATION_WARNING == (
        "Product 360 sections are read via independent point-in-time queries "
        "and are not a single transactional snapshot; customer overrides are "
        "reported separately without applying unverified precedence rules."
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"material_id": 1, "code": "SYN-RAW-001"},
        {"material_id": True},
        {"material_id": 0},
        {"material_id": -3},
        {"material_id": "1"},
        {"code": ""},
        {"code": "   "},
        {"code": "bad\x00code"},
        {"code": "bad\ncode"},
        {"code": "bad\u0085code"},
        {"code": "bad\u200bcode"},
        {"code": "A" * 65},
        {"code": 123},
        {"material_id": 1, "customer_id": True},
        {"material_id": 1, "customer_id": 0},
        {"material_id": 1, "customer_id": "7"},
        {"material_id": 1, "include_packaging": 1},
        {"material_id": 1, "include_content_specs": "yes"},
        {"material_id": 1, "include_layouts": None},
        {"material_id": 1, "max_children": True},
        {"material_id": 1, "max_children": 0},
        {"material_id": 1, "max_children": 201},
        {"material_id": 1, "max_children": 1.5},
    ],
)
def test_validate_request_rejects_invalid_inputs(kwargs) -> None:
    with pytest.raises(Product360ValidationError):
        validate_product_360_request(**kwargs)


def test_validate_request_normalizes_code_and_defaults() -> None:
    request = validate_product_360_request(code="  SYN-RAW-001  ")

    assert isinstance(request, Product360Request)
    assert request.material_id is None
    assert request.code == "SYN-RAW-001"
    assert request.customer_id is None
    assert request.include_packaging is True
    assert request.include_content_specs is True
    assert request.include_layouts is False
    assert request.max_children == DEFAULT_MAX_CHILDREN


def test_validate_request_accepts_boundaries() -> None:
    low = validate_product_360_request(
        material_id=1,
        customer_id=2,
        include_packaging=False,
        include_content_specs=False,
        include_layouts=True,
        max_children=1,
    )
    high = validate_product_360_request(
        material_id=1, max_children=MAX_CHILDREN_LIMIT
    )

    assert low.material_id == 1
    assert low.customer_id == 2
    assert low.include_layouts is True
    assert low.max_children == 1
    assert high.max_children == MAX_CHILDREN_LIMIT


def test_ambiguous_code_returns_bounded_candidates_without_child_reads() -> None:
    candidates = [
        MaterialCandidate(
            material=1,
            code="SYN-RAW-001",
            extcode=None,
            name="Material A",
            active=True,
            matched_field="code",
        ),
        MaterialCandidate(
            material=2,
            code=None,
            extcode="SYN-RAW-001",
            name="Material B",
            active=True,
            matched_field="extcode",
        ),
    ]
    calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(
        code="SYN-RAW-001", include_layouts=True
    )

    result = assemble_product_360(
        request=request,
        candidates=candidates,
        material=None,
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["status"] == "ambiguous"
    assert result["material"] is None
    assert result["demo"] is False
    assert len(result["candidates"]) == 2
    assert result["candidates"][0]["material"] == 1
    assert result["candidates"][0]["matched_field"] == "code"
    assert result["candidates"][1]["matched_field"] == "extcode"
    assert calls == {"packaging": 0, "overrides": 0, "specs": 0, "layouts": 0}
    for name in ("packaging", "customer_overrides", "content_specs", "layouts"):
        assert result["sections"][name]["status"] == "not_requested"
        assert result["sections"][name]["returned_count"] == 0
        assert result["sections"][name]["items"] == []
    assert result["sections"]["packaging"]["status"] != "empty"


def test_ambiguous_candidates_respect_max_children_bound() -> None:
    candidates = [
        MaterialCandidate(
            material=index,
            code="SYN-RAW-001",
            extcode=None,
            name=f"Material {index}",
            active=True,
            matched_field="code",
        )
        for index in range(1, 5)
    ]
    request = validate_product_360_request(code="SYN-RAW-001", max_children=2)

    result = assemble_product_360(
        request=request, candidates=candidates, material=None
    )

    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) == 2
    assert result["candidates_truncated"] is True


def test_not_found_material_never_invokes_children() -> None:
    calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(material_id=999, include_layouts=True)

    result = assemble_product_360(
        request=request,
        candidates=[],
        material=None,
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["status"] == "not_found"
    assert result["material"] is None
    assert calls == {"packaging": 0, "overrides": 0, "specs": 0, "layouts": 0}


def test_inactive_material_by_material_id_is_ok_and_preserves_active_false() -> None:
    calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(material_id=9001)

    result = assemble_product_360(
        request=request,
        candidates=[],
        material=sample_material(active=False),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["status"] == "ok"
    assert result["material"]["active"] is False
    assert result["material"]["material"] == 9001
    assert result["status"] != "not_found"


def test_sections_remain_independent_without_cartesian_multiplication() -> None:
    calls, *callbacks = ok_callbacks(
        packaging_items=(sample_packaging(1), sample_packaging(2)),
        override_items=(
            sample_override(1),
            sample_override(2),
            sample_override(3),
        ),
        spec_items=(
            sample_spec(501),
            sample_spec(502),
            sample_spec(503),
            sample_spec(504),
        ),
        layout_items=(sample_layout(601), sample_layout(602)),
    )
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=True,
        include_content_specs=True,
        include_layouts=True,
    )

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["status"] == "ok"
    assert calls == {"packaging": 1, "overrides": 1, "specs": 1, "layouts": 1}
    sections = result["sections"]
    assert sections["packaging"]["returned_count"] == 2
    assert len(sections["packaging"]["items"]) == 2
    assert sections["customer_overrides"]["returned_count"] == 3
    assert len(sections["customer_overrides"]["items"]) == 3
    assert sections["content_specs"]["returned_count"] == 4
    assert len(sections["content_specs"]["items"]) == 4
    assert sections["layouts"]["returned_count"] == 2
    assert len(sections["layouts"]["items"]) == 2
    assert "xml" not in sections["layouts"]["items"][0]
    assert "layoutdata" not in sections["layouts"]["items"][0]


def test_excluded_sections_report_not_requested_never_empty() -> None:
    calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(
        material_id=9001,
        include_packaging=False,
        include_content_specs=False,
        include_layouts=False,
    )

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    sections = result["sections"]
    for name in ("packaging", "content_specs", "layouts"):
        assert sections[name]["status"] == "not_requested"
        assert sections[name]["returned_count"] == 0
        assert sections[name]["items"] == []
        assert sections[name]["status"] != "empty"
    assert calls["packaging"] == 0
    assert calls["specs"] == 0
    assert calls["layouts"] == 0
    assert calls["overrides"] == 1
    assert sections["customer_overrides"]["status"] == "available"


def test_unverified_and_unavailable_sections_survive_independently() -> None:
    calls = {"packaging": 0, "overrides": 1, "specs": 0, "layouts": 1}

    def fetch_packaging(material, request):
        calls["packaging"] += 1
        return ChildFetchOutcome(
            status="unverified", narrow_by=("max_children",)
        )

    def fetch_overrides(material, request):
        return ChildFetchOutcome(status="available", items=(sample_override(),))

    def fetch_specs(material, request):
        calls["specs"] += 1
        return ChildFetchOutcome(status="unavailable")

    def fetch_layouts(material, request):
        return ChildFetchOutcome(status="available", items=(sample_layout(),))

    request = validate_product_360_request(
        material_id=9001, include_layouts=True
    )
    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=fetch_packaging,
        fetch_customer_overrides=fetch_overrides,
        fetch_content_specs=fetch_specs,
        fetch_layouts=fetch_layouts,
    )

    sections = result["sections"]
    assert result["status"] == "ok"
    assert sections["packaging"]["status"] == "unverified"
    assert sections["content_specs"]["status"] == "unavailable"
    assert sections["customer_overrides"]["status"] == "available"
    assert sections["layouts"]["status"] == "available"
    assert len(sections["customer_overrides"]["items"]) == 1
    assert len(sections["layouts"]["items"]) == 1
    warnings = result["warnings"]
    assert PRODUCT_360_OBSERVATION_WARNING in warnings
    assert any("packaging" in warning for warning in warnings)
    assert any("content_specs" in warning for warning in warnings)


def test_missing_requested_callback_reports_unavailable() -> None:
    request = validate_product_360_request(material_id=9001)

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
    )

    sections = result["sections"]
    assert sections["packaging"]["status"] == "unavailable"
    assert sections["customer_overrides"]["status"] == "unavailable"
    assert sections["content_specs"]["status"] == "unavailable"
    assert any("packaging" in warning for warning in result["warnings"])


def test_customer_overrides_stay_separate_from_base_material() -> None:
    override = sample_override()
    _calls, fetch_packaging, fetch_overrides, fetch_specs, fetch_layouts = (
        ok_callbacks(override_items=(override,))
    )
    request = validate_product_360_request(
        material_id=9001, customer_id=77
    )

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(active=True),
        fetch_packaging=fetch_packaging,
        fetch_customer_overrides=fetch_overrides,
        fetch_content_specs=fetch_specs,
        fetch_layouts=fetch_layouts,
    )

    assert result["material"]["name"] == "Base product name"
    assert result["material"]["code"] == "SYN-RAW-001"
    assert "custom_sapdescription1" not in result["material"]
    assert result["query"]["customer_id"] == 77
    override_payload = result["sections"]["customer_overrides"]["items"][0]
    assert override_payload["customer"] == 77
    assert override_payload["name"] == override.name
    assert override_payload["material"] == 9001


def test_total_byte_ceiling_trims_lower_priority_sections_first() -> None:
    huge = "X" * 10_000
    packaging = sample_packaging(1)
    override = sample_override(1)
    spec = sample_spec(501)
    layout = sample_layout(601)
    long_packaging = PackagingLine(
        sequence=1,
        packaging_material=9001,
        packaging_code=huge,
        packaging_name=huge,
        count=1.0,
        custom_pkweight=None,
        custom_istare=None,
        packaging_pkweight=0.5,
    )
    long_override = CustomerOverrideRecord(
        record_id=1,
        material=9001,
        customer=77,
        customer_code=huge,
        customer_name=huge,
        name=huge,
        active=True,
    )
    long_spec = ContentSpecRecord(
        contentspec=501,
        code=huge,
        name=huge,
        active=True,
    )
    long_layout = LayoutSummaryRecord(
        layout=601,
        code=huge,
        name=huge,
        active=True,
    )
    assert packaging and override and spec and layout
    _calls, *callbacks = ok_callbacks(
        packaging_items=(long_packaging,),
        override_items=(long_override,),
        spec_items=(long_spec,),
        layout_items=(long_layout,),
    )
    request = validate_product_360_request(
        material_id=9001, include_layouts=True
    )

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
        max_payload_bytes=8000,
    )

    sections = result["sections"]
    for name in ("layouts", "content_specs", "customer_overrides", "packaging"):
        assert sections[name]["status"] == "truncated"
        assert sections[name]["truncation_reason"] == "byte_limit"
        assert sections[name]["returned_count"] == 0
        assert sections[name]["items"] == []
        assert sections[name]["narrow_by"]
    assert "include_layouts" in sections["layouts"]["narrow_by"]
    assert "customer_id" in sections["customer_overrides"]["narrow_by"]
    encoded = json.dumps(
        result, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    assert len(encoded) <= 8000


def test_demo_flag_is_inside_payload_budget() -> None:
    long_item = sample_spec(501)
    long_item = ContentSpecRecord(
        contentspec=501,
        code="C" * 4000,
        name="N" * 4000,
        active=True,
    )
    _calls, *callbacks = ok_callbacks(spec_items=(long_item,))
    request = validate_product_360_request(material_id=9001)

    baseline = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
        demo=False,
    )
    budget = len(
        json.dumps(
            baseline, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )
    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
        demo=True,
        max_payload_bytes=budget,
    )
    encoded = json.dumps(
        result, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")

    assert result["demo"] is True
    assert len(encoded) <= budget


def test_ambiguous_candidates_trimmed_to_payload_budget() -> None:
    candidates = [
        MaterialCandidate(
            material=index,
            code="SYN-RAW-001",
            extcode=None,
            name="N" * 1000,
            active=True,
            matched_field="code",
        )
        for index in range(1, 6)
    ]
    request = validate_product_360_request(code="SYN-RAW-001")

    result = assemble_product_360(
        request=request,
        candidates=candidates,
        material=None,
        max_payload_bytes=2000,
    )
    encoded = json.dumps(
        result, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")

    assert result["status"] == "ambiguous"
    assert len(encoded) <= 2000
    assert result["candidates_truncated"] is True
    assert result["truncation_reason"] == "byte_limit"
    assert len(result["candidates"]) < len(candidates)


def test_impossible_payload_budget_raises_validation_error() -> None:
    _calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(material_id=9001)

    with pytest.raises(Product360ValidationError):
        assemble_product_360(
            request=request,
            candidates=[sample_candidate()],
            material=sample_material(),
            fetch_packaging=callbacks[0],
            fetch_customer_overrides=callbacks[1],
            fetch_content_specs=callbacks[2],
            fetch_layouts=callbacks[3],
            max_payload_bytes=10,
        )


@pytest.mark.parametrize(
    ("overrides_outcome", "expected_reason", "spec_items"),
    [
        (
            ChildFetchOutcome(
                status="available",
                items=(sample_override(),),
                truncated=True,
                truncation_reason="row_limit",
                narrow_by=("max_children",),
            ),
            "upstream_truncated",
            (sample_spec(),),
        ),
        (
            ChildFetchOutcome(
                status="available",
                items=(sample_override(),),
                truncated=True,
                truncation_reason="row_limit",
                narrow_by=("max_children",),
            ),
            "upstream_truncated",
            (),
        ),
        (
            ChildFetchOutcome(status="unavailable"),
            "upstream_unavailable",
            (sample_spec(),),
        ),
    ],
)
def test_incomplete_customer_overrides_propagate_to_dependent_sections(
    overrides_outcome, expected_reason, spec_items
) -> None:
    def fetch_packaging(material, request):
        return ChildFetchOutcome(status="empty")

    def fetch_overrides(material, request):
        return overrides_outcome

    def fetch_specs(material, request):
        return ChildFetchOutcome(
            status="available" if spec_items else "empty",
            items=spec_items,
        )

    def fetch_layouts(material, request):
        return ChildFetchOutcome(
            status="available", items=(sample_layout(),)
        )

    request = validate_product_360_request(
        material_id=9001, include_layouts=True
    )
    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=fetch_packaging,
        fetch_customer_overrides=fetch_overrides,
        fetch_content_specs=fetch_specs,
        fetch_layouts=fetch_layouts,
    )

    sections = result["sections"]
    for name in ("content_specs", "layouts"):
        assert sections[name]["status"] == "truncated"
        assert sections[name]["truncation_reason"] == expected_reason
        assert "customer_id" in sections[name]["narrow_by"]
    assert sections["content_specs"]["items"] == [
        {
            field: getattr(spec, field)
            for field in (
                "contentspec",
                "code",
                "name",
                "active",
                "nominal_min",
                "nominal_max",
                "nominal_fix",
                "unit",
                "count_min",
                "count_max",
                "tare",
            )
        }
        for spec in spec_items
    ]
    assert any(
        "customer_overrides" in warning and "subset" in warning
        for warning in result["warnings"]
    )


def test_narrow_by_omits_customer_id_when_customer_filter_is_present() -> None:
    huge = "X" * 10_000
    long_override = CustomerOverrideRecord(
        record_id=1,
        material=9001,
        customer=77,
        customer_code=huge,
        customer_name=huge,
        name=huge,
        active=True,
    )
    long_spec = ContentSpecRecord(
        contentspec=501,
        code=huge,
        name=huge,
        active=True,
    )
    _calls, *callbacks = ok_callbacks(
        override_items=(long_override,), spec_items=(long_spec,)
    )
    request = validate_product_360_request(
        material_id=9001, customer_id=77
    )

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
        max_payload_bytes=8000,
    )

    overrides = result["sections"]["customer_overrides"]
    assert overrides["status"] == "truncated"
    assert "customer_id" not in overrides["narrow_by"]


def test_static_graph_refs_emitted_without_touching_sqlite(
    monkeypatch,
) -> None:
    def fail_connect(*args, **kwargs):
        raise AssertionError("sqlite must not be touched")

    monkeypatch.setattr(sqlite3, "connect", fail_connect)
    _calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(material_id=9001)

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["graph_refs_mode"] == "static_structural_reference"
    for ref in (
        "kg:form:124",
        "kg:form:125",
        "kg:form:126",
        "kg:form:127",
        "kg:table:dbo.proc_materials",
    ):
        assert ref in result["graph_refs"]
    hints = result["incident_hints"]
    assert isinstance(hints, dict)
    assert set(hints).issubset({"component", "operation", "error_code"})
    assert hints
    for value in hints.values():
        assert value == value.lower()
        assert " " not in value


def test_single_candidate_with_candidates_truncated_refuses_uniqueness_even_with_material() -> None:
    calls, *callbacks = ok_callbacks()
    request = validate_product_360_request(code="SYN-RAW-001")

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        candidates_truncated=True,
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )

    assert result["status"] == "ambiguous"
    assert result["candidates_truncated"] is True
    assert result["material"] is None
    assert sum(calls.values()) == 0


def test_final_byte_trim_on_customer_overrides_propagates_to_dependent_sections() -> None:
    overrides = tuple(sample_override(index) for index in range(1, 35))
    _calls, *callbacks = ok_callbacks(
        packaging_items=(),
        override_items=overrides,
        spec_items=(),
        layout_items=(),
    )
    request = validate_product_360_request(
        material_id=9001, include_layouts=True
    )
    full = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
    )
    full_mcp_size = len(
        json.dumps(full, indent=2, ensure_ascii=True).encode("utf-8")
    )
    budget = full_mcp_size - 500

    result = assemble_product_360(
        request=request,
        candidates=[sample_candidate()],
        material=sample_material(),
        fetch_packaging=callbacks[0],
        fetch_customer_overrides=callbacks[1],
        fetch_content_specs=callbacks[2],
        fetch_layouts=callbacks[3],
        max_payload_bytes=budget,
    )

    assert result["sections"]["customer_overrides"]["status"] == "truncated"
    assert result["sections"]["customer_overrides"]["truncation_reason"] == "byte_limit"
    assert result["sections"]["content_specs"]["status"] == "truncated"
    assert result["sections"]["content_specs"]["truncation_reason"] == "upstream_truncated"
    assert result["sections"]["layouts"]["status"] == "truncated"
    assert result["sections"]["layouts"]["truncation_reason"] == "upstream_truncated"
    assert any("content_specs" in w for w in result["warnings"])
    assert any("layouts" in w for w in result["warnings"])
    encoded_mcp = json.dumps(result, indent=2, ensure_ascii=True).encode("utf-8")
    assert len(encoded_mcp) <= budget


def test_payload_budget_enforces_mcp_pretty_json_and_monotonic_ambiguity() -> None:
    candidates = [
        MaterialCandidate(
            material=index,
            code=f"CODE-{index}",
            extcode=None,
            name="N" * 80,
            active=True,
            matched_field="code",
        )
        for index in range(1, 6)
    ]
    request = validate_product_360_request(code="CODE-1")
    minimal = assemble_product_360(
        request=request,
        candidates=candidates[:2],
        material=None,
    )
    # Trim down to 0 candidates + byte_limit envelope size to find a tight feasible budget
    full_ambig = assemble_product_360(
        request=request,
        candidates=candidates,
        material=None,
    )
    full_size = len(
        json.dumps(full_ambig, indent=2, ensure_ascii=True).encode("utf-8")
    )
    smaller_size = len(
        json.dumps(minimal, indent=2, ensure_ascii=True).encode("utf-8")
    )
    # Sweep every single-byte boundary across a 60-byte window around one candidate pop:
    # every budget >= a succeeding budget MUST also succeed and stay <= budget in MCP JSON!
    succeeded_once = False
    for budget in range(smaller_size - 20, min(full_size, smaller_size + 80)):
        try:
            res = assemble_product_360(
                request=request,
                candidates=candidates,
                material=None,
                max_payload_bytes=budget,
            )
            encoded = json.dumps(res, indent=2, ensure_ascii=True).encode("utf-8")
            assert len(encoded) <= budget
            succeeded_once = True
        except Product360ValidationError:
            assert not succeeded_once, (
                f"non-monotonic ambiguity budget failed at {budget} after smaller budget succeeded"
            )
    assert succeeded_once

