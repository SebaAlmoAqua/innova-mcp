import hashlib
import html
from dataclasses import replace

import pytest

from innova_reader import catalog, report_engine as engine
from innova_reader.catalog import Node
from innova_reader.report_engine import (
    ApprovedVariant,
    ReportEngineError,
    ReportFilter,
    analyze_report_sql,
    extract_report_from_nodes,
)


def digest(sql):
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def payload(sql=None, filters=()):
    statement = (
        f"<Sql>{html.escape(sql, quote=False)}</Sql>" if sql is not None else ""
    )
    filter_xml = "".join(
        "<Mp5PivotGridGridFilter>"
        f"<ParamName>{param}</ParamName>"
        f"<TableName>{table}</TableName>"
        f"<ColumnName>{column}</ColumnName>"
        "</Mp5PivotGridGridFilter>"
        for param, table, column in filters
    )
    return (
        "<DataRoot><Setup>"
        f"{statement}{filter_xml}"
        "</Setup></DataRoot>"
    )


def node(guiitem, xmldata, *, guinode=1, active=True):
    return Node(
        guinode,
        None,
        catalog.MENU_GUI,
        1,
        active,
        "Synthetic report",
        guiitem,
        "TFrmSynthetic",
        xmldata,
    )


def filters(*triples):
    return tuple(ReportFilter(*triple) for triple in triples)


def test_nested_block_comment_ignores_inner_placeholder_and_update():
    sql = (
        "SELECT l.lot FROM dbo.proc_lots AS l "
        "/* outer /* inner */ {0} UPDATE dbo.proc_lots SET lot = 0 */ "
        "WHERE l.lot = 1"
    )

    analysis = analyze_report_sql(sql, guiitem=285)

    assert analysis.readonly_eligible is True
    assert analysis.write_keywords == ()
    assert analysis.active_placeholders == ()
    assert analysis.commented_placeholders == 1
    assert analysis.tables == ("dbo.proc_lots",)
    assert {finding.code for finding in analysis.findings}.isdisjoint(
        {"write_keyword_detected", "multiple_statements"}
    )


def test_deeply_nested_comment_before_select_keeps_statement_readonly_select():
    sql = (
        "/* level1 /* level2 /* level3 */ still level2 */ UPDATE dbo.proc_lots "
        "SET lot = 0 */ SELECT l.lot FROM dbo.proc_lots AS l"
    )

    analysis = analyze_report_sql(sql, guiitem=285)

    assert analysis.statement_kind == "select"
    assert analysis.readonly_eligible is True
    assert analysis.write_keywords == ()
    assert analysis.tables == ("dbo.proc_lots",)


def test_nested_block_comment_keeps_outer_placeholder_and_code_outside_active():
    sql = (
        "SELECT {1} FROM synthetic_t "
        "/* outer /* inner */ {0} UPDATE synthetic_t SET x = 1 */ "
        "WHERE active = 1"
    )

    analysis = analyze_report_sql(sql, guiitem=46)

    assert analysis.readonly_eligible is True
    assert analysis.write_keywords == ()
    assert analysis.active_placeholders == ("{1}",)
    assert analysis.commented_placeholders == 1


def test_nested_block_comment_with_unclosed_outer_is_ineligible():
    sql = (
        "SELECT 1 FROM dbo.proc_lots AS l "
        "/* outer /* inner */ {0} UPDATE dbo.proc_lots SET lot = 0"
    )
    registry = {
        285: ApprovedVariant(
            guiitem=285,
            variant_id="synthetic_nested_v1",
            approved_source_sha256=digest(sql),
            description="Synthetic nested comment variant",
        )
    }

    analysis = analyze_report_sql(sql, guiitem=285, registry=registry)

    assert analysis.readonly_eligible is False
    assert analysis.write_keywords == ()
    assert analysis.active_placeholders == ()
    assert analysis.commented_placeholders == 1
    assert analysis.optimization_status != "verified_available"


def test_matching_registry_never_verifies_non_readonly_eligibility():
    cases = [
        "UPDATE synthetic_table SET x = 1",
        "SELECT 1 FROM synthetic_table;",
        "SELECT 1 FROM synthetic_table /* open",
        "SELECT 'open FROM synthetic_table",
    ]
    for sql in cases:
        registry = {
            42: ApprovedVariant(
                guiitem=42,
                variant_id="synthetic_v1",
                approved_source_sha256=digest(sql),
                description="Synthetic matching variant",
            )
        }

        analysis = analyze_report_sql(sql, guiitem=42, registry=registry)

        assert analysis.readonly_eligible is False
        assert analysis.optimization_status == "not_eligible"
        assert analysis.drift_detected is False
        assert analysis.optimization_status != "verified_available"


def test_cosecha_default_registry_requires_exact_ordered_filter_mapping():
    default_variant = engine.DEFAULT_APPROVED_VARIANTS[285]
    assert default_variant.expected_filters == (
        ("lot", "l", "lot"),
        ("regtime", "r", "Fecha"),
    )

    sql = "SELECT l.lot FROM synthetic_lote AS l WHERE l.lot = 1"
    variant = replace(default_variant, approved_source_sha256=digest(sql))
    registry = {285: variant}
    exact = filters(("lot", "l", "lot"), ("regtime", "r", "Fecha"))

    verified = analyze_report_sql(
        sql, guiitem=285, filters=exact, registry=registry
    )
    assert verified.readonly_eligible is True
    assert verified.optimization_status == "verified_available"
    assert verified.drift_detected is False
    assert verified.approved_variant == variant

    changed_mappings = [
        filters(("regtime", "r", "Fecha"), ("lot", "l", "lot")),
        filters(("lot", "l", "lot"),),
        filters(("lot", "l", "lot"), ("regtime", "r", "lot")),
        filters(("lot", "l", "lot"), ("regtime", "r", "Fecha"), ("extra", "x", "y")),
        (),
    ]
    for observed in changed_mappings:
        drifted = analyze_report_sql(
            sql, guiitem=285, filters=observed, registry=registry
        )
        assert drifted.optimization_status == "drift_detected"
        assert drifted.drift_detected is True


def test_custom_registry_entry_without_expected_filters_keeps_generic_compatibility():
    sql = "SELECT synthetic_col FROM synthetic_table"
    custom = ApprovedVariant(
        guiitem=42,
        variant_id="custom_v1",
        approved_source_sha256=digest(sql),
        description="Custom registry variant without filter restrictions",
    )
    observed_filters = filters(("anything", "synthetic_table", "synthetic_col"))

    analysis = analyze_report_sql(
        sql, guiitem=42, filters=observed_filters, registry={42: custom}
    )

    assert analysis.optimization_status == "verified_available"
    assert analysis.drift_detected is False
    assert analysis.approved_variant == custom


def test_extract_report_excludes_inactive_nodes_from_sql_filters_and_count():
    active_sql = "SELECT active_col FROM dbo.synthetic_active"
    inactive_sql = "SELECT inactive_col FROM dbo.synthetic_inactive"
    nodes = [
        node(
            463,
            payload(active_sql, (("lot", "a", "lot"),)),
            guinode=751,
            active=True,
        ),
        node(
            463,
            payload(inactive_sql, (("regtime", "b", "Fecha"),)),
            guinode=800,
            active=False,
        ),
    ]

    result = extract_report_from_nodes(nodes, guiitem=463)

    assert result.sql == active_sql
    assert result.sql_sha256 == digest(active_sql)
    assert result.node_count == 1
    assert [
        (item.param_name, item.table_name, item.column_name)
        for item in result.filters
    ] == [("lot", "a", "lot")]


def test_extract_report_reports_not_found_when_only_inactive_nodes_exist():
    nodes = [
        node(463, payload("SELECT inactive_col FROM dbo.synthetic_inactive"), active=False),
        node(463, None, guinode=800, active=False),
    ]

    with pytest.raises(ReportEngineError) as caught:
        extract_report_from_nodes(nodes, guiitem=463)

    assert caught.value.code == "not_found"
    assert "synthetic_inactive" not in str(caught.value)

@pytest.mark.parametrize("alias", ["Supplier's weight", "Weight -- kg", "A]]B /* kg"])
def test_bracket_alias_preserves_report_source(alias):
    result = analyze_report_sql(
        f"SELECT p.weight AS [{alias}] FROM dbo.proc_packs p", guiitem=42
    )
    assert result.tables == ("dbo.proc_packs",)
    assert result.readonly_eligible
