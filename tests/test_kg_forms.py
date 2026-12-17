"""Pure-domain tests for static WinForms binding resolution."""

from __future__ import annotations

import re

from innova_reader.kg_forms import (
    ALLOWED_REASON_CODES,
    BINDING_ORIGINS,
    BINDING_ROLES,
    PRIVACY_DENY_TABLES,
    RESOLUTION_STATUSES,
    AssemblyIdentity,
    ControllerFactSet,
    DescriptorFact,
    FormBinding,
    FormResolution,
    resolve_form_bindings,
)

IDENTITY = AssemblyIdentity(
    name="Marel.Mp5.Base.UI",
    version="5.9.4.0",
    public_key_token="0123456789abcdef",
    architecture="msil",
    sha256="a" * 64,
)
EVIDENCE_RE = re.compile(r"wf:[0-9a-f]{24}")


def fact(
    declaring_type: str,
    field_identity: str,
    fact_kind: str,
    target_identifier: str | None = None,
    related_field_identity: str | None = None,
    provenance: str = "",
) -> DescriptorFact:
    return DescriptorFact(
        declaring_type=declaring_type,
        field_identity=field_identity,
        fact_kind=fact_kind,
        target_identifier=target_identifier,
        related_field_identity=related_field_identity,
        provenance=provenance,
    )


def descriptor_facts(
    controller: str,
    field_identity: str,
    table: str,
    record_type: str | None = None,
    *,
    register: bool = True,
    base_table: str | None = None,
) -> list[DescriptorFact]:
    result = [
        fact(controller, field_identity, "table_name", table),
    ]
    if base_table is not None:
        result.append(fact(controller, field_identity, "base_table_name", base_table))
    if record_type is not None:
        result.append(fact(controller, field_identity, "record_type", record_type))
    if register:
        result.append(fact(controller, field_identity, "register_descriptor", field_identity))
    return result


def resolve(
    form_id: str,
    controller_type: str | None,
    factsets: dict[str, ControllerFactSet],
    catalog: set[str] | frozenset[str],
    *,
    declared_assembly: str | None = "Marel.Mp5.Base.UI",
    identity: AssemblyIdentity | None = IDENTITY,
    record_type_tables: dict[str, str] | None = None,
    privacy_deny_tables: frozenset[str] = PRIVACY_DENY_TABLES,
) -> FormResolution:
    return resolve_form_bindings(
        form_id=form_id,
        declared_assembly=declared_assembly,
        controller_type=controller_type,
        controller_facts_by_type=factsets,
        catalog_tables=frozenset(catalog),
        assembly_identity=identity,
        record_type_tables=record_type_tables,
        privacy_deny_tables=privacy_deny_tables,
    )


def test_controlled_vocabularies_are_stable() -> None:
    assert BINDING_ROLES == ("primary", "detail", "info_join", "one_to_one", "lookup")
    assert BINDING_ORIGINS == ("direct", "inherited", "helper", "composed")
    assert set(RESOLUTION_STATUSES) == {
        "resolved",
        "partial",
        "unsupported",
        "ambiguous",
        "type_not_found",
        "assembly_mismatch",
        "catalog_miss",
        "version_unverified",
        "source_unavailable",
    }
    assert PRIVACY_DENY_TABLES == frozenset(
        {"dbo.base_employees", "dbo.base_groupmembers"}
    )
    assert "privacy_suppressed" in ALLOWED_REASON_CODES


def test_root_matches_literal_grid_name_not_first_descriptor() -> None:
    facts = [
        *descriptor_facts("OrdersAll", "firstDescriptor", "proc_wrong", "WrongRecord"),
        *descriptor_facts(
            "OrdersAll", "secondDescriptor", "proc_orders", "OrdersRecord"
        ),
        fact("OrdersAll", "grid", "grid_root_name", "proc_orders"),
    ]
    factsets = {
        "OrdersAll": ControllerFactSet(
            controller_type="OrdersAll",
            assembly_name="Marel.Mp5.Base.UI",
            base_type=None,
            facts=tuple(facts),
        )
    }
    catalog = {"dbo.proc_orders", "dbo.proc_wrong"}
    record_types = {"OrdersRecord": "proc_orders", "WrongRecord": "proc_wrong"}

    result = resolve(
        "form:274",
        "OrdersAll",
        factsets,
        catalog,
        record_type_tables=record_types,
    )

    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_orders"
    assert len(result.bindings) == 1
    binding = result.bindings[0]
    assert binding.table_id == "dbo.proc_orders"
    assert binding.role == "primary"
    assert binding.origin == "direct"
    assert binding.record_type == "OrdersRecord"
    assert binding.parent_table_id is None
    assert EVIDENCE_RE.fullmatch(binding.evidence_ref)

    reordered_set = {
        "OrdersAll": ControllerFactSet(
            controller_type="OrdersAll",
            assembly_name="Marel.Mp5.Base.UI",
            base_type=None,
            facts=tuple(reversed(facts)),
        )
    }
    assert resolve(
        "form:274",
        "OrdersAll",
        reordered_set,
        catalog,
        record_type_tables=record_types,
    ) == result


def test_record_type_mapping_rejects_descriptor_with_wrong_record_table() -> None:
    facts = [
        *descriptor_facts(
            "OrdersAll", "descriptor", "proc_orders", "OrdersRecord"
        ),
        fact("OrdersAll", "grid", "grid_root_name", "proc_orders"),
    ]
    factsets = {
        "OrdersAll": ControllerFactSet(
            "OrdersAll", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve(
        "form:274",
        "OrdersAll",
        factsets,
        {"dbo.proc_orders", "dbo.other"},
        record_type_tables={"OrdersRecord": "proc_other"},
    )
    assert result.status == "ambiguous"
    assert result.primary_table is None
    assert result.bindings == ()


def test_same_field_name_in_different_declaring_types_stays_distinct() -> None:
    base_facts = [
        *descriptor_facts("BaseForm", "shared", "proc_base", "BaseRecord"),
    ]
    derived_facts = [
        *descriptor_facts("DerivedForm", "shared", "proc_derived", "DerivedRecord"),
        fact("DerivedForm", "grid", "grid_root_name", "proc_derived"),
    ]
    factsets = {
        "BaseForm": ControllerFactSet(
            "BaseForm", "Marel.Mp5.Base.UI", None, tuple(base_facts)
        ),
        "DerivedForm": ControllerFactSet(
            "DerivedForm", "Marel.Mp5.Base.UI", "BaseForm", tuple(derived_facts)
        ),
    }
    result = resolve(
        "form:1",
        "DerivedForm",
        factsets,
        {"dbo.proc_base", "dbo.proc_derived"},
    )
    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_derived"
    assert [b.table_id for b in result.bindings] == ["dbo.proc_derived"]
    assert "base_table_conflict" not in result.reason_codes


def test_base_descriptor_and_derived_descriptor_same_field_do_not_merge() -> None:
    base_facts = [
        fact("BaseForm", "shared", "table_name", "proc_base"),
        fact("BaseForm", "shared", "record_type", "BaseRecord"),
        fact("BaseForm", "shared", "register_descriptor", "shared"),
        fact("BaseForm", "grid", "grid_root_name", "proc_base"),
    ]
    derived_facts = [
        fact("DerivedForm", "shared", "base_table_name", "proc_other"),
        fact("DerivedForm", "newDescriptor", "table_name", "proc_derived"),
        fact(
            "DerivedForm",
            "newDescriptor",
            "register_descriptor",
            "newDescriptor",
        ),
    ]
    factsets = {
        "BaseForm": ControllerFactSet(
            "BaseForm", "Marel.Mp5.Base.UI", None, tuple(base_facts)
        ),
        "DerivedForm": ControllerFactSet(
            "DerivedForm", "Marel.Mp5.Base.UI", "BaseForm", tuple(derived_facts)
        ),
    }
    result = resolve(
        "form:2",
        "DerivedForm",
        factsets,
        {"dbo.proc_base", "dbo.proc_derived"},
    )
    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_base"
    assert "base_table_conflict" not in result.reason_codes


def test_additive_inheritance_keeps_base_root_and_adds_derived_detail() -> None:
    base_facts = [
        *descriptor_facts("Products", "materials", "proc_materials", "MaterialsRecord"),
        fact("Products", "grid", "grid_root_name", "proc_materials"),
    ]
    derived_facts = [
        *descriptor_facts(
            "Packaging", "packagingl", "proc_packagingl", "PackagingRecord"
        ),
        fact(
            "Packaging",
            "relationPackaging",
            "relation",
            "proc_packagingl",
            "proc_materials",
        ),
    ]
    factsets = {
        "Products": ControllerFactSet(
            "Products", "Marel.Mp5.Base.UI", None, tuple(base_facts)
        ),
        "Packaging": ControllerFactSet(
            "Packaging", "Marel.Mp5.Base.UI", "Products", tuple(derived_facts)
        ),
    }
    result = resolve(
        "form:125",
        "Packaging",
        factsets,
        {"dbo.proc_materials", "dbo.proc_packagingl"},
    )
    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_materials"
    by_table = {binding.table_id: binding for binding in result.bindings}
    assert by_table["dbo.proc_materials"].role == "primary"
    assert by_table["dbo.proc_materials"].origin == "inherited"
    assert by_table["dbo.proc_packagingl"].role == "detail"
    assert by_table["dbo.proc_packagingl"].origin == "direct"
    assert by_table["dbo.proc_packagingl"].parent_table_id == "dbo.proc_materials"
    assert result.detail_count == 1


def test_orders_all_direct_and_nested_details_cycle_safe_and_deduplicated() -> None:
    facts = [
        *descriptor_facts("OrdersAll", "orders", "proc_orders", "OrdersRecord"),
        fact("OrdersAll", "grid", "grid_root_name", "proc_orders"),
        fact("OrdersAll", "r1", "relation", "proc_orderl", "proc_orders"),
        fact("OrdersAll", "r2", "relation", "proc_orderinfo", "proc_orders"),
        fact("OrdersAll", "r3", "relation", "base_partners", "proc_orders"),
        fact("OrdersAll", "r4", "relation", "base_objecttexts", "proc_orderl"),
        fact("OrdersAll", "r5", "relation", "base_objectxlate", "proc_orderl"),
        # Duplicate relation and a cycle back to the root must be harmless.
        fact("OrdersAll", "r6", "relation", "proc_orderl", "proc_orders"),
        fact("OrdersAll", "r7", "relation", "proc_orders", "proc_orderl"),
        fact("OrdersAll", "r8", "relation", "proc_orderl", "proc_orderl"),
    ]
    factsets = {
        "OrdersAll": ControllerFactSet(
            "OrdersAll", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog = {
        "dbo.proc_orders",
        "dbo.proc_orderl",
        "dbo.proc_orderinfo",
        "dbo.base_partners",
        "dbo.base_objecttexts",
        "dbo.base_objectxlate",
    }
    result = resolve("form:274", "OrdersAll", factsets, catalog)

    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_orders"
    assert result.detail_count == 5
    by_table = {binding.table_id: binding for binding in result.bindings}
    assert set(by_table) == catalog
    assert by_table["dbo.proc_orders"].role == "primary"
    for direct in ("dbo.proc_orderl", "dbo.proc_orderinfo", "dbo.base_partners"):
        assert by_table[direct].parent_table_id == "dbo.proc_orders"
    for nested in ("dbo.base_objecttexts", "dbo.base_objectxlate"):
        assert by_table[nested].parent_table_id == "dbo.proc_orderl"
        assert by_table[nested].role == "detail"


def test_relation_through_descriptor_field_identities_resolves_tables() -> None:
    facts = [
        *descriptor_facts("OrdersAll", "ordersDesc", "proc_orders", "OrdersRecord"),
        *descriptor_facts("OrdersAll", "linesDesc", "proc_orderl", "LinesRecord"),
        fact("OrdersAll", "grid", "grid_root_name", "proc_orders"),
        fact("OrdersAll", "rel", "relation", "linesDesc", "ordersDesc"),
    ]
    factsets = {
        "OrdersAll": ControllerFactSet(
            "OrdersAll", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve(
        "form:274",
        "OrdersAll",
        factsets,
        {"dbo.proc_orders", "dbo.proc_orderl"},
    )
    assert result.status == "resolved"
    assert result.detail_count == 1
    detail = [b for b in result.bindings if b.role == "detail"][0]
    assert detail.table_id == "dbo.proc_orderl"
    assert detail.parent_table_id == "dbo.proc_orders"


def test_null_nested_grid_without_valid_root_is_ambiguous() -> None:
    facts = [
        *descriptor_facts("DetailOnly", "desc", "proc_detail", "DetailRecord"),
        fact("DetailOnly", "grid", "null_nested_grid"),
    ]
    factsets = {
        "DetailOnly": ControllerFactSet(
            "DetailOnly", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve("form:5", "DetailOnly", factsets, {"dbo.proc_detail"})
    assert result.status == "ambiguous"
    assert "null_nested_grid" in result.reason_codes
    assert result.bindings == ()


def test_null_nested_grid_alongside_root_is_partial_with_gap() -> None:
    facts = [
        *descriptor_facts("Mixed", "desc", "proc_mixed", "MixedRecord"),
        fact("Mixed", "grid", "grid_root_name", "proc_mixed"),
        fact("Mixed", "nestedGrid", "null_nested_grid"),
    ]
    factsets = {
        "Mixed": ControllerFactSet("Mixed", "Marel.Mp5.Base.UI", None, tuple(facts))
    }
    result = resolve("form:6", "Mixed", factsets, {"dbo.proc_mixed"})
    assert result.status == "partial"
    assert "null_nested_grid" in result.reason_codes
    assert result.primary_table == "dbo.proc_mixed"


def test_multiple_matching_root_descriptors_is_ambiguous() -> None:
    facts = [
        *descriptor_facts("DupRoot", "a", "proc_same", "RecA"),
        *descriptor_facts("DupRoot", "b", "proc_same", "RecB"),
        fact("DupRoot", "grid", "grid_root_name", "proc_same"),
    ]
    factsets = {
        "DupRoot": ControllerFactSet(
            "DupRoot", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve("form:7", "DupRoot", factsets, {"dbo.proc_same"})
    assert result.status == "ambiguous"
    assert result.primary_table is None


def test_base_table_name_conflict_is_reported_as_partial() -> None:
    facts = [
        *descriptor_facts(
            "Conflicted",
            "desc",
            "proc_materials",
            "MaterialsRecord",
            base_table="proc_legacy_materials",
        ),
        fact("Conflicted", "grid", "grid_root_name", "proc_materials"),
    ]
    factsets = {
        "Conflicted": ControllerFactSet(
            "Conflicted", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve("form:8", "Conflicted", factsets, {"dbo.proc_materials"})
    assert result.status == "partial"
    assert result.primary_table == "dbo.proc_materials"
    assert "base_table_conflict" in result.reason_codes
    assert [b.table_id for b in result.bindings] == ["dbo.proc_materials"]


def test_unknown_numeric_alias_is_not_stripped_to_base_table() -> None:
    facts = [
        *descriptor_facts("AliasForm", "desc", "proc_orders", "OrdersRecord"),
        fact("AliasForm", "grid", "grid_root_name", "proc_orders"),
        fact("AliasForm", "lookup", "lookup_table", "base_companies1"),
    ]
    factsets = {
        "AliasForm": ControllerFactSet(
            "AliasForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve(
        "form:9",
        "AliasForm",
        factsets,
        {"dbo.proc_orders", "dbo.base_companies"},
    )
    assert result.status == "partial"
    assert "unresolved_alias" in result.reason_codes
    assert result.lookup_count == 0
    assert "dbo.base_companies" not in {b.table_id for b in result.bindings}
    assert "dbo.base_companies1" not in {b.table_id for b in result.bindings}


def test_privacy_deny_tables_are_suppressed_case_insensitively() -> None:
    facts = [
        *descriptor_facts("People", "desc", "proc_orders", "OrdersRecord"),
        fact("People", "grid", "grid_root_name", "proc_orders"),
        fact("People", "rel", "relation", "dbo.base_employees", "proc_orders"),
        fact("People", "join", "info_join", "BASE_GROUPMEMBERS", "proc_orders"),
    ]
    factsets = {
        "People": ControllerFactSet("People", "Marel.Mp5.Base.UI", None, tuple(facts))
    }
    catalog = {
        "dbo.proc_orders",
        "dbo.base_employees",
        "dbo.base_groupmembers",
    }
    result = resolve("form:10", "People", factsets, catalog)
    assert "privacy_suppressed" in result.reason_codes
    assert "dbo.base_employees" not in {b.table_id for b in result.bindings}
    assert "dbo.base_groupmembers" not in {b.table_id for b in result.bindings}
    assert result.status == "partial"


def test_privacy_suppressed_primary_root_leaves_no_binding() -> None:
    facts = [
        *descriptor_facts("PrivateForm", "desc", "base_employees", "EmployeeRecord"),
        fact("PrivateForm", "grid", "grid_root_name", "base_employees"),
    ]
    factsets = {
        "PrivateForm": ControllerFactSet(
            "PrivateForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve("form:11", "PrivateForm", factsets, {"dbo.base_employees"})
    assert result.bindings == ()
    assert result.primary_table is None
    assert "privacy_suppressed" in result.reason_codes
    assert result.status == "partial"


def test_inheritance_cycle_terminates_and_reports_reason() -> None:
    a_facts = [
        *descriptor_facts("AForm", "descA", "proc_a", "ARecord"),
        fact("AForm", "grid", "grid_root_name", "proc_a"),
    ]
    b_facts = [
        fact("BForm", "descB", "table_name", "proc_b"),
    ]
    factsets = {
        "AForm": ControllerFactSet(
            "AForm", "Marel.Mp5.Base.UI", "BForm", tuple(a_facts)
        ),
        "BForm": ControllerFactSet(
            "BForm", "Marel.Mp5.Base.UI", "AForm", tuple(b_facts)
        ),
    }
    result = resolve("form:12", "AForm", factsets, {"dbo.proc_a", "dbo.proc_b"})
    assert result.status == "partial"
    assert "inheritance_cycle" in result.reason_codes
    assert result.primary_table == "dbo.proc_a"


def test_inheritance_depth_is_bounded() -> None:
    factsets: dict[str, ControllerFactSet] = {}
    for index in range(20):
        name = f"Form{index}"
        base = f"Form{index - 1}" if index > 0 else None
        facts = (
            descriptor_facts(name, "desc", "proc_deep", "DeepRecord")
            if index == 5
            else ()
        )
        if index == 5:
            facts = (
                *facts,
                fact(name, "grid", "grid_root_name", "proc_deep"),
            )
        factsets[name] = ControllerFactSet(
            name, "Marel.Mp5.Base.UI", base, tuple(facts)
        )
    result = resolve("form:13", "Form19", factsets, {"dbo.proc_deep"})
    assert result.primary_table == "dbo.proc_deep"
    assert result.status == "partial"
    assert "inheritance_cycle" in result.reason_codes


def test_qualified_controller_type_resolves_simple_factset() -> None:
    facts = [
        *descriptor_facts("OrdersAll", "desc", "proc_orders", "OrdersRecord"),
        fact("OrdersAll", "grid", "grid_root_name", "proc_orders"),
    ]
    factsets = {
        "OrdersAll": ControllerFactSet(
            "OrdersAll", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve(
        "form:274",
        "Marel.Mp5.Process.UI.Windows.Orders.OrdersAll",
        factsets,
        {"dbo.proc_orders"},
        record_type_tables={"OrdersRecord": "proc_orders"},
    )
    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_orders"
    assert result.bindings[0].origin == "direct"


def test_assembly_mismatch_and_type_not_found_and_catalog_miss() -> None:
    other_facts = [
        *descriptor_facts("OtherForm", "desc", "proc_other", "OtherRecord"),
    ]
    # The controller is mapped under a qualified key but belongs to another assembly.
    factsets = {
        "Other.Namespace.OtherForm": ControllerFactSet(
            "OtherForm", "Other.Assembly", None, tuple(other_facts)
        )
    }
    mismatch = resolve(
        "form:14",
        "OtherForm",
        factsets,
        {"dbo.proc_other"},
        declared_assembly="Marel.Mp5.Base.UI",
    )
    assert mismatch.status == "assembly_mismatch"
    assert mismatch.assembly_identity == IDENTITY

    not_found = resolve(
        "form:15",
        "MissingForm",
        factsets,
        {"dbo.proc_other"},
    )
    assert not_found.status == "type_not_found"

    facts = [
        *descriptor_facts("MissingCatalog", "desc", "proc_absent", "AbsentRecord"),
        fact("MissingCatalog", "grid", "grid_root_name", "proc_absent"),
    ]
    factsets2 = {
        "MissingCatalog": ControllerFactSet(
            "MissingCatalog", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog_miss = resolve(
        "form:16", "MissingCatalog", factsets2, {"dbo.proc_other"}
    )
    assert catalog_miss.status == "catalog_miss"
    assert catalog_miss.bindings == ()
    assert catalog_miss.primary_table is None

    unavailable = resolve(
        "form:17",
        "MissingCatalog",
        factsets2,
        {"dbo.proc_absent"},
        identity=None,
    )
    assert unavailable.status == "source_unavailable"
    assert unavailable.assembly_identity is None


def test_unsupported_controller_without_table_descriptors() -> None:
    factsets = {
        "EmptyForm": ControllerFactSet(
            "EmptyForm", "Marel.Mp5.Base.UI", None, ()
        )
    }
    result = resolve("form:18", "EmptyForm", factsets, {"dbo.proc_orders"})
    assert result.status == "unsupported"
    assert result.bindings == ()


def test_secondary_roles_precedence_and_composed_controller_not_primary() -> None:
    facts = [
        *descriptor_facts("RoleForm", "desc", "proc_orders", "OrdersRecord"),
        fact("RoleForm", "grid", "grid_root_name", "proc_orders"),
        fact("RoleForm", "join", "info_join", "base_partners", "proc_orders"),
        fact("RoleForm", "one", "one_to_one_join", "base_companies", "proc_orders"),
        fact("RoleForm", "lookup", "lookup_table", "base_products"),
        # Same target with weaker role must not downgrade the stronger role.
        fact("RoleForm", "lookupDup", "lookup_table", "base_partners"),
        # Composed controller must never become primary.
        fact("RoleForm", "composed", "composed_controller", "proc_composed"),
        fact("RoleForm", "composedRoot", "composed_controller", "proc_orders"),
    ]
    factsets = {
        "RoleForm": ControllerFactSet(
            "RoleForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog = {
        "dbo.proc_orders",
        "dbo.base_partners",
        "dbo.base_companies",
        "dbo.base_products",
        "dbo.proc_composed",
    }
    result = resolve("form:19", "RoleForm", factsets, catalog)
    assert result.status == "resolved"
    assert result.primary_table == "dbo.proc_orders"
    by_table = {binding.table_id: binding for binding in result.bindings}
    assert by_table["dbo.proc_orders"].role == "primary"
    assert by_table["dbo.base_partners"].role == "info_join"
    assert by_table["dbo.base_companies"].role == "one_to_one"
    assert by_table["dbo.base_products"].role == "lookup"
    assert by_table["dbo.proc_composed"].role != "primary"
    assert result.lookup_count == 1
    # Deterministic ordering: primary, detail, info_join, one_to_one, lookup.
    role_order = [BINDING_ROLES.index(binding.role) for binding in result.bindings]
    assert role_order == sorted(role_order)
    for role in ("info_join", "one_to_one", "lookup"):
        binding = next(b for b in result.bindings if b.role == role)
        assert binding.parent_table_id in (None, "dbo.proc_orders")


def test_lookup_unresolved_and_unmatched_relation_emit_gaps() -> None:
    facts = [
        *descriptor_facts("GapsForm", "desc", "proc_orders", "OrdersRecord"),
        fact("GapsForm", "grid", "grid_root_name", "proc_orders"),
        fact("GapsForm", "lookup", "lookup_table", "missing_lookup"),
        fact("GapsForm", "rel", "relation", "missing_child", "proc_orders"),
    ]
    factsets = {
        "GapsForm": ControllerFactSet(
            "GapsForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve("form:20", "GapsForm", factsets, {"dbo.proc_orders"})
    assert result.status == "partial"
    assert "unresolved_lookup" in result.reason_codes
    assert "unmatched_relation" in result.reason_codes


def test_deterministic_ordering_and_evidence_ref_hash_contract() -> None:
    facts = [
        *descriptor_facts("OrderForm", "desc", "proc_orders", "OrdersRecord"),
        fact("OrderForm", "grid", "grid_root_name", "proc_orders"),
        fact("OrderForm", "relB", "relation", "proc_zline", "proc_orders"),
        fact("OrderForm", "relA", "relation", "proc_aline", "proc_orders"),
        fact("OrderForm", "join", "info_join", "base_partners", "proc_orders"),
        fact("OrderForm", "lookup", "lookup_table", "base_products"),
    ]
    factsets = {
        "OrderForm": ControllerFactSet(
            "OrderForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog = {
        "dbo.proc_orders",
        "dbo.proc_aline",
        "dbo.proc_zline",
        "dbo.base_partners",
        "dbo.base_products",
    }
    first = resolve("form:21", "OrderForm", factsets, catalog)
    second_factsets = {
        "OrderForm": ControllerFactSet(
            "OrderForm", "Marel.Mp5.Base.UI", None, tuple(reversed(facts))
        )
    }
    second = resolve("form:21", "OrderForm", second_factsets, catalog)
    assert first == second
    assert first.reason_codes == tuple(sorted(first.reason_codes))
    table_keys = [
        (BINDING_ROLES.index(b.role), b.table_id, b.parent_table_id or "")
        for b in first.bindings
    ]
    assert table_keys == sorted(table_keys)
    refs = [binding.evidence_ref for binding in first.bindings]
    assert len(refs) == len(set(refs))
    for ref in refs:
        assert EVIDENCE_RE.fullmatch(ref)
    # A different role for the same target produces a different evidence ref.
    third = resolve(
        "form:21",
        "OrderForm",
        {
            "OrderForm": ControllerFactSet(
                "OrderForm",
                "Marel.Mp5.Base.UI",
                None,
                tuple(
                    [
                        *descriptor_facts(
                            "OrderForm", "desc", "proc_other", "OtherRecord"
                        ),
                        fact("OrderForm", "grid", "grid_root_name", "proc_other"),
                        fact("OrderForm", "lookup", "lookup_table", "proc_orders"),
                    ]
                ),
            )
        },
        {"dbo.proc_other", "dbo.proc_orders"},
    )
    lookup_binding = next(b for b in third.bindings if b.table_id == "dbo.proc_orders")
    assert lookup_binding.role == "lookup"
    assert lookup_binding.evidence_ref != next(
        b.evidence_ref
        for b in first.bindings
        if b.table_id == "dbo.proc_orders" and b.role == "primary"
    )


def test_form_binding_and_resolution_dataclass_defaults() -> None:
    binding = FormBinding(
        form_id="form:1",
        table_id="dbo.proc_orders",
        role="primary",
        origin="direct",
        parent_table_id=None,
        record_type="OrdersRecord",
        evidence_ref="wf:" + "0" * 24,
    )
    assert binding.table_id == "dbo.proc_orders"
    assert resolve(
        "form:1", None, {}, set(), declared_assembly="Marel.Mp5.Base.UI"
    ).status in ("type_not_found", "source_unavailable")


def test_privacy_suppressed_primary_suppresses_dependent_details_and_lookups() -> None:
    facts = [
        *descriptor_facts(
            "Employees", "desc", "dbo.base_employees", "EmployeeRecord"
        ),
        fact("Employees", "grid", "grid_root_name", "dbo.base_employees"),
        fact(
            "Employees",
            "rel",
            "relation",
            "dbo.base_employeecompanies",
            "dbo.base_employees",
        ),
        fact("Employees", "lookup", "lookup_table", "dbo.base_companies"),
    ]
    factsets = {
        "Employees": ControllerFactSet(
            "Employees", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog = {
        "dbo.base_employees",
        "dbo.base_employeecompanies",
        "dbo.base_companies",
    }
    result = resolve("form:80", "Employees", factsets, catalog)
    assert result.bindings == ()
    assert result.primary_table is None
    assert result.detail_count == 0
    assert result.lookup_count == 0
    assert result.reason_codes == ("privacy_suppressed",)
    assert set(result.reason_codes) <= ALLOWED_REASON_CODES


def test_privacy_denied_parent_suppresses_surviving_binding() -> None:
    facts = [
        *descriptor_facts("ParentDeny", "orders", "proc_orders", "OrdersRecord"),
        fact("ParentDeny", "grid", "grid_root_name", "proc_orders"),
        fact("ParentDeny", "empDesc", "table_name", "base_employees"),
        fact(
            "ParentDeny",
            "lookup",
            "lookup_table",
            "base_companies",
            related_field_identity="empDesc",
        ),
    ]
    factsets = {
        "ParentDeny": ControllerFactSet(
            "ParentDeny", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    result = resolve(
        "form:81",
        "ParentDeny",
        factsets,
        {"dbo.proc_orders", "dbo.base_employees", "dbo.base_companies"},
    )
    assert [binding.table_id for binding in result.bindings] == ["dbo.proc_orders"]
    assert result.lookup_count == 0
    assert "privacy_suppressed" in result.reason_codes
    assert "dbo.base_employees" not in {b.parent_table_id for b in result.bindings}


def test_transitive_privacy_orphan_is_suppressed() -> None:
    facts = [
        *descriptor_facts("ChainForm", "orders", "proc_orders", "OrdersRecord"),
        fact("ChainForm", "grid", "grid_root_name", "proc_orders"),
        *descriptor_facts("ChainForm", "emp", "base_employees", "EmpRecord"),
        *descriptor_facts("ChainForm", "orderl", "proc_orderl", "OrderLineRecord"),
        *descriptor_facts("ChainForm", "other", "proc_other", "OtherRecord"),
        fact("ChainForm", "r1", "relation", "emp", "orders"),
        fact("ChainForm", "r2", "relation", "orderl", "emp"),
        fact("ChainForm", "r3", "relation", "other", "orderl"),
    ]
    factsets = {
        "ChainForm": ControllerFactSet(
            "ChainForm", "Marel.Mp5.Base.UI", None, tuple(facts)
        )
    }
    catalog = {
        "dbo.proc_orders",
        "dbo.base_employees",
        "dbo.proc_orderl",
        "dbo.proc_other",
    }
    result = resolve("form:82", "ChainForm", factsets, catalog)
    assert [binding.table_id for binding in result.bindings] == ["dbo.proc_orders"]
    assert result.detail_count == 0
    assert "privacy_suppressed" in result.reason_codes


