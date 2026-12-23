import hashlib
import html
import json

import pytest

from innova_reader import catalog, cosecha, report_engine as engine
from innova_reader.catalog import Node
from innova_reader.report_engine import (
    ApprovedVariant,
    ReportEngineError,
    aggregate_orders_by_lot,
    analysis_view,
    analyze_report_sql,
    compare_result_sets,
    extract_report_from_nodes,
    join_by_grain,
)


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
        "<GridLayout><GridLayout>escaped-layout</GridLayout></GridLayout>"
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


def digest(sql):
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def test_extract_report_supports_any_guiitem_with_no_sql_text_leaks_in_digest():
    sql = "  SELECT a.lot FROM synthetic_lots AS a  "
    result = extract_report_from_nodes([node(777, payload(sql))], guiitem=777)

    assert result.guiitem == 777
    assert result.sql == sql
    assert result.sql_sha256 == digest(sql)
    assert result.sql_length == len(sql)
    assert result.filters == ()
    assert result.node_count == 1
    assert sql not in repr(
        ReportEngineError("no_sql_found", "Synthetic report has no SQL")
    )


def test_extract_report_parses_zero_one_and_two_filters_and_skips_malformed():
    one = extract_report_from_nodes(
        [
            node(
                10,
                payload(
                    "SELECT 1 FROM synthetic_a",
                    (("only", "a", "id"),),
                ),
            )
        ],
        guiitem=10,
    )
    assert [(f.param_name, f.table_name, f.column_name) for f in one.filters] == [
        ("only", "a", "id")
    ]

    two_payload = payload(
        "SELECT 2 FROM synthetic_b",
        (("first", "b", "lot"), ("second", "b", "created")),
    ).replace(
        "</Setup>",
        "<Mp5PivotGridGridFilter><ParamName>broken</ParamName>"
        "</Mp5PivotGridGridFilter></Setup>",
    )
    two = extract_report_from_nodes([node(11, two_payload)], guiitem=11)
    assert [(f.param_name, f.table_name, f.column_name) for f in two.filters] == [
        ("first", "b", "lot"),
        ("second", "b", "created"),
    ]

    zero = extract_report_from_nodes(
        [node(12, payload("SELECT 3 FROM synthetic_c"))], guiitem=12
    )
    assert zero.filters == ()


def test_extract_report_merges_identical_sql_across_shared_nodes():
    sql = "SELECT x FROM synthetic_shared"
    result = extract_report_from_nodes(
        [
            node(463, payload(sql, (("p", "t", "c"),)), guinode=751),
            node(463, payload(sql, (("p", "t", "c"),)), guinode=800),
        ],
        guiitem=463,
    )

    assert result.node_count == 2
    assert result.sql == sql
    assert len(result.filters) == 1


def test_extract_report_rejects_conflicting_sql_across_nodes():
    with pytest.raises(ReportEngineError) as caught:
        extract_report_from_nodes(
            [
                node(463, payload("SELECT alpha FROM synthetic_one"), guinode=751),
                node(463, payload("SELECT beta FROM synthetic_two"), guinode=800),
            ],
            guiitem=463,
        )

    assert caught.value.code == "ambiguous_definition"
    message = str(caught.value)
    assert "synthetic_one" not in message
    assert "synthetic_two" not in message


def test_extract_report_requires_matching_guiitem():
    with pytest.raises(ReportEngineError) as caught:
        extract_report_from_nodes(
            [node(285, payload("SELECT 1 FROM synthetic_a"))], guiitem=286
        )

    assert caught.value.code == "malformed_definition"


def test_extract_report_reports_missing_or_empty_sql():
    cases = [
        [],
        [node(20, None)],
        [node(20, payload(None))],
        [node(20, payload("   \n  "))],
    ]
    for nodes in cases:
        with pytest.raises(ReportEngineError) as caught:
            extract_report_from_nodes(nodes, guiitem=20)
        assert caught.value.code == "no_sql_found"


def test_analyzer_strips_comments_and_string_literals_and_reports_metrics():
    sql = (
        "SELECT l.lot, r.Fecha\u00a0"
        "FROM dbo.proc_lots AS l WITH (NOLOCK) "
        "JOIN [dbo].[proc_reg] AS r ON r.alias = 'FROM fake_table' "
        "-- FROM hidden_table {1}\n"
        "WHERE l.lot > 0 AND YEAR(r.Fecha) = 2026 AND r.name LIKE '%abc%' "
        "ORDER BY l.lot"
    )
    analysis = analyze_report_sql(sql, guiitem=42)

    assert analysis.guiitem == 42
    assert analysis.sql_sha256 == digest(sql)
    assert analysis.sql_length == len(sql)
    assert analysis.nbsp_count == 1
    assert analysis.statement_kind == "select"
    assert analysis.semicolon_count == 0
    assert analysis.write_keywords == ()
    assert analysis.readonly_eligible is True
    assert analysis.active_placeholders == ()
    assert analysis.commented_placeholders == 1
    assert analysis.tables == ("dbo.proc_lots", "dbo.proc_reg")
    assert analysis.union_count == 0
    assert analysis.has_nolock is True
    assert analysis.has_select_star is False
    assert analysis.has_group_by is False
    assert analysis.has_order_by is True
    assert analysis.has_non_sargable_where is True
    assert analysis.has_leading_wildcard_like is True
    metrics = analysis.metrics
    assert metrics["union_count"] == 0
    assert metrics["has_nolock"] is True
    assert metrics["has_non_sargable_where"] is True
    codes = {finding.code: finding for finding in analysis.findings}
    assert codes["nbsp_characters"].severity == "warning"
    assert codes["non_sargable_predicate"].severity == "warning"
    assert codes["leading_wildcard_like"].severity == "warning"
    assert codes["nolock_hint"].severity == "info"
    assert codes["commented_placeholder"].severity == "info"


def test_analyzer_handles_cte_union_select_star_and_excludes_cte_alias():
    sql = (
        "WITH recent AS (SELECT * FROM dbo.base_orders WHERE id = 1) "
        "SELECT o.id FROM recent AS o "
        "UNION ALL SELECT o.id FROM (SELECT id FROM dbo.extra_orders) AS o"
    )
    analysis = analyze_report_sql(sql, guiitem=43)

    assert analysis.statement_kind == "select"
    assert analysis.tables == ("dbo.base_orders", "dbo.extra_orders")
    assert analysis.union_count == 1
    assert analysis.has_select_star is True
    assert analysis.has_group_by is False
    assert analysis.has_order_by is False
    codes = {finding.code for finding in analysis.findings}
    assert "union_branches" in codes
    assert "select_star" in codes


@pytest.mark.parametrize(
    "sql, expected_keywords",
    [
        ("  INSERT INTO dbo.log VALUES (1); -- trailing\n", ["INSERT"]),
        ("DELETE FROM dbo.log", ["DELETE"]),
        ("UPDATE dbo.log SET x = 1", ["UPDATE"]),
        ("EXEC dbo.synthetic_proc", ["EXEC"]),
        ("SELECT a INTO dbo.snapshot FROM dbo.source", ["INTO"]),
    ],
)
def test_analyzer_flags_non_select_and_write_statements(sql, expected_keywords):
    analysis = analyze_report_sql(sql, guiitem=44)

    assert analysis.readonly_eligible is False
    for keyword in expected_keywords:
        assert keyword in analysis.write_keywords
    codes = {finding.code for finding in analysis.findings}
    assert "write_keyword_detected" in codes
    if not sql.lstrip().upper().startswith("SELECT"):
        assert "non_select_statement" in codes
    assert any(
        finding.code == "write_keyword_detected" and finding.severity == "high"
        for finding in analysis.findings
    )


def test_analyzer_flags_semicolon_and_multiple_statements_and_unclosed_tokens():
    multiple = analyze_report_sql("SELECT 1 FROM synthetic_a;", guiitem=45)
    assert multiple.semicolon_count == 1
    assert multiple.readonly_eligible is False
    assert any(
        finding.code == "multiple_statements" and finding.severity == "high"
        for finding in multiple.findings
    )

    unclosed_comment = analyze_report_sql(
        "SELECT 1 FROM synthetic_a /* open", guiitem=45
    )
    assert unclosed_comment.readonly_eligible is False

    unclosed_string = analyze_report_sql(
        "SELECT 'open FROM synthetic_a", guiitem=45
    )
    assert unclosed_string.readonly_eligible is False


def test_analyzer_counts_active_and_commented_placeholders_separately():
    sql = (
        "SELECT {1}, {0}, '{3}' FROM synthetic_t "
        "-- {2}\n/* {0} */ WHERE x = 1"
    )
    analysis = analyze_report_sql(sql, guiitem=46)

    assert analysis.active_placeholders == ("{0}", "{1}")
    assert analysis.commented_placeholders == 2
    assert "commented_placeholder" in {f.code for f in analysis.findings}
    assert "placeholder" not in {f.code for f in analysis.findings
                                 if f.severity == "high"}


def test_analyzer_optimization_registry_reports_verified_drift_original_and_ineligible():
    sql = "SELECT synthetic_col FROM synthetic_table"
    matching = {
        42: ApprovedVariant(
            guiitem=42,
            variant_id="synthetic_v1",
            approved_source_sha256=digest(sql),
            description="Synthetic approved variant",
        )
    }

    verified = analyze_report_sql(sql, guiitem=42, registry=matching)
    assert verified.optimization_status == "verified_available"
    assert verified.drift_detected is False
    assert verified.approved_variant == matching[42]

    drifted = analyze_report_sql(sql + " ", guiitem=42, registry=matching)
    assert drifted.optimization_status == "drift_detected"
    assert drifted.drift_detected is True

    original = analyze_report_sql(sql, guiitem=99)
    assert original.optimization_status == "original_only"
    assert original.drift_detected is False
    assert original.approved_variant is None

    ineligible = analyze_report_sql("UPDATE synthetic_table SET x = 1", guiitem=100)
    assert ineligible.optimization_status == "not_eligible"
    assert ineligible.drift_detected is False


def test_default_registry_pins_cosecha_and_detects_synthetic_drift():
    variant = engine.DEFAULT_APPROVED_VARIANTS[285]
    assert variant.guiitem == 285
    assert variant.variant_id == "cosecha_verified_template_v1"
    assert variant.approved_source_sha256 == cosecha.COSECHA_SQL_SHA256

    synthetic = analyze_report_sql(
        "SELECT synthetic_col FROM synthetic_table", guiitem=285
    )
    assert synthetic.optimization_status == "drift_detected"
    assert synthetic.drift_detected is True


def test_analysis_view_never_includes_raw_sql_text():
    sql = "SELECT synthetic_secret_column FROM synthetic_secret_table WHERE secret_pred = 'secret_val'"
    extracted = extract_report_from_nodes([node(55, payload(sql))], guiitem=55)
    analysis = analyze_report_sql(
        extracted.sql, guiitem=55, filters=extracted.filters
    )
    view = analysis_view(analysis, nodes=(101, 202))

    blob = json.dumps(view)
    assert sql not in blob
    assert "SELECT" not in blob
    assert "secret_pred" not in blob
    assert "secret_val" not in blob
    assert "sql" not in view
    assert view["guiitem"] == 55
    assert view["nodes"] == [101, 202]
    assert view["sql_sha256"] == digest(sql)
    assert view["tables"] == ["synthetic_secret_table"]
    assert view["output_columns"] == ["synthetic_secret_column"]
    assert view["optimization_status"] == "original_only"


def test_compare_result_sets_reports_exact_equivalence_and_json_output():
    baseline = [
        {"lot": 1, "amount": 10.5, "name": "alpha", "flag": True},
        {"lot": 2, "amount": 4.5, "name": "beta", "flag": False},
    ]
    candidate = [dict(row) for row in baseline]

    report = compare_result_sets(
        baseline, candidate, key_columns=("lot",), float_tolerance=1e-6
    )

    assert report.equivalent is True
    assert report.matched_key_count == 2
    assert report.baseline_duplicate_keys == 0
    assert report.candidate_duplicate_keys == 0
    assert report.missing_columns == ()
    assert report.extra_columns == ()
    assert report.missing_keys == ()
    assert report.extra_keys == ()
    assert report.mismatched_cells == ()
    assert report.numeric_totals["amount"]["baseline"] == 15.0
    assert report.numeric_totals["amount"]["candidate"] == 15.0
    serialized = report.to_dict()
    assert serialized["equivalent"] is True
    assert json.loads(json.dumps(serialized)) == serialized


def test_compare_result_sets_uses_float_tolerance_and_keeps_bool_distinct():
    tolerance_ok = compare_result_sets(
        [{"lot": 1, "amount": 1.0}],
        [{"lot": 1, "amount": 1.0000005}],
        key_columns=("lot",),
        float_tolerance=1e-6,
    )
    assert tolerance_ok.equivalent is True

    tolerance_fail = compare_result_sets(
        [{"lot": 1, "amount": 1.0}],
        [{"lot": 1, "amount": 1.01}],
        key_columns=("lot",),
        float_tolerance=1e-6,
    )
    assert tolerance_fail.equivalent is False
    assert len(tolerance_fail.mismatched_cells) == 1
    mismatch = tolerance_fail.mismatched_cells[0]
    assert mismatch["column"] == "amount"
    assert mismatch["baseline"] == 1.0
    assert mismatch["candidate"] == 1.01

    bool_mismatch = compare_result_sets(
        [{"lot": 1, "flag": True}],
        [{"lot": 1, "flag": 1}],
        key_columns=("lot",),
        float_tolerance=10.0,
    )
    assert bool_mismatch.equivalent is False
    assert bool_mismatch.mismatched_cells[0]["column"] == "flag"


def test_compare_result_sets_detects_key_column_and_duplicate_differences():
    report = compare_result_sets(
        [
            {"lot": 1, "a": 1, "only_left": 1},
            {"lot": 2, "a": 2, "only_left": 2},
            {"lot": 2, "a": 3, "only_left": 3},
        ],
        [
            {"lot": 2, "a": 2, "only_right": 2},
            {"lot": 3, "a": 3, "only_right": 3},
            {"lot": 3, "a": 4, "only_right": 4},
        ],
        key_columns=("lot",),
    )

    assert report.equivalent is False
    assert report.baseline_duplicate_keys == 1
    assert report.candidate_duplicate_keys == 1
    assert report.missing_columns == ("only_left",)
    assert report.extra_columns == ("only_right",)
    assert report.missing_keys == ((1,),)
    assert report.extra_keys == ((3,),)
    data = report.to_dict()
    assert data["missing_keys"] == [{"lot": 1}]
    assert data["extra_keys"] == [{"lot": 3}]


def test_compare_result_sets_reports_mismatched_cells_and_totals_delta():
    report = compare_result_sets(
        [{"lot": 1, "amount": 10}, {"lot": 2, "amount": 5}],
        [{"lot": 1, "amount": 10}, {"lot": 2, "amount": 7}],
        key_columns=("lot",),
        float_tolerance=1e-9,
    )

    assert report.equivalent is False
    assert report.matched_key_count == 2
    assert [(c["key"], c["column"]) for c in report.mismatched_cells] == [
        ({"lot": 2}, "amount")
    ]
    assert report.numeric_totals["amount"] == {
        "baseline": 15,
        "candidate": 17,
        "delta": 2,
    }


def test_compare_result_sets_rejects_invalid_arguments():
    with pytest.raises(ReportEngineError) as caught:
        compare_result_sets([], [], key_columns=())
    assert caught.value.code == "invalid_comparison"

    with pytest.raises(ReportEngineError) as caught:
        compare_result_sets([], [], key_columns=("lot",), float_tolerance=-0.1)
    assert caught.value.code == "invalid_comparison"

    with pytest.raises(ReportEngineError) as caught:
        compare_result_sets(
            [], [], key_columns=("lot",), float_tolerance=True
        )
    assert caught.value.code == "invalid_comparison"


def test_join_by_grain_full_join_is_deterministic_and_one_to_one():
    left = [{"lot": 1, "v": "a"}, {"lot": 2, "v": "b"}]
    right = [{"lot": 2, "w": "x"}, {"lot": 3, "w": "y"}]

    result = join_by_grain(left, right, key_column="lot")

    assert result.key_column == "lot"
    assert result.join_type == "full"
    assert result.matched_count == 1
    assert result.left_only_count == 1
    assert result.right_only_count == 1
    assert [row["lot"] for row in result.rows] == [1, 2, 3]
    assert result.rows[0] == {
        "lot": 1,
        "has_left": True,
        "has_right": False,
        "left": {"lot": 1, "v": "a"},
        "right": None,
    }
    assert result.rows[1] == {
        "lot": 2,
        "has_left": True,
        "has_right": True,
        "left": {"lot": 2, "v": "b"},
        "right": {"lot": 2, "w": "x"},
    }
    assert result.rows[2]["has_right"] is True
    assert result.rows[2]["left"] is None


def test_join_by_grain_left_and_inner_modes_and_custom_names():
    left = [{"id": 1}, {"id": 2}]
    right = [{"parent": 2}, {"parent": 3}]

    left_join = join_by_grain(
        left,
        right,
        key_column="id",
        right_key_column="parent",
        join_type="left",
        left_name="cosecha",
        right_name="lot_master",
    )
    assert [row["id"] for row in left_join.rows] == [1, 2]
    assert left_join.right_only_count == 1
    assert set(left_join.rows[0]) == {
        "id",
        "has_cosecha",
        "has_lot_master",
        "cosecha",
        "lot_master",
    }

    inner = join_by_grain(left, right, key_column="id", right_key_column="parent", join_type="inner")
    assert [row["id"] for row in inner.rows] == [2]


def test_join_by_grain_rejects_duplicate_keys_on_either_side():
    with pytest.raises(ReportEngineError) as caught:
        join_by_grain(
            [{"lot": 1}, {"lot": 1}], [{"lot": 1}], key_column="lot"
        )
    assert caught.value.code == "grain_fanout_risk"
    assert "left" in str(caught.value)

    with pytest.raises(ReportEngineError) as caught:
        join_by_grain(
            [{"lot": 1}], [{"lot": 1}, {"lot": 1}], key_column="lot"
        )
    assert caught.value.code == "grain_fanout_risk"
    assert "right" in str(caught.value)


def test_join_by_grain_rejects_invalid_join_type():
    with pytest.raises(ReportEngineError) as caught:
        join_by_grain([], [], key_column="lot", join_type="outer")
    assert caught.value.code == "invalid_join"


def test_aggregate_orders_by_lot_collapses_lines_and_orders_per_lot():
    rows = [
        {"sourcelot": 10, "order": 1, "order_code": "C2", "amount": 10, "curamount": 2, "pndamount": 8},
        {"sourcelot": 10, "order": 1, "order_code": "C2", "amount": 5, "curamount": 1, "pndamount": 4},
        {"sourcelot": 10, "order": 2, "order_code": "C1", "amount": 7, "curamount": 0, "pndamount": 7},
        {"sourcelot": 11, "order": 3, "order_code": "C3", "amount": 1, "curamount": 1, "pndamount": 0},
        {"sourcelot": None, "order": 4, "order_code": "C4", "amount": 99, "curamount": 0, "pndamount": 99},
    ]

    aggregated = aggregate_orders_by_lot(rows)

    assert [row["lot"] for row in aggregated] == [10, 11]
    first = aggregated[0]
    assert first["lot"] == 10
    assert first["line_count"] == 3
    assert first["order_count"] == 2
    assert first["order_codes"] == ["C1", "C2"]
    assert first["order_codes_truncated"] is False
    assert first["total_amount"] == 22
    assert first["total_curamount"] == 3
    assert first["total_pndamount"] == 19
    assert aggregated[1]["line_count"] == 1
    assert aggregated[1]["order_count"] == 1


def test_aggregate_orders_by_lot_caps_sorted_unique_order_codes_at_twenty():
    rows = [
        {
            "sourcelot": 20,
            "order": index,
            "order_code": f"CODE-{index:02d}",
            "amount": 1,
            "curamount": 0,
            "pndamount": 1,
        }
        for index in range(1, 26)
    ]

    aggregated = aggregate_orders_by_lot(rows)

    assert len(aggregated) == 1
    row = aggregated[0]
    assert row["order_count"] == 25
    assert len(row["order_codes"]) == 20
    assert row["order_codes"] == sorted(row["order_codes"])
    assert row["order_codes"][0] == "CODE-01"
    assert row["order_codes_truncated"] is True


def test_compare_result_sets_rejects_large_integer_precision_loss():
    big = 2**53
    report = compare_result_sets(
        [{"lot": 1, "amount": big}],
        [{"lot": 1, "amount": big + 1}],
        key_columns=("lot",),
        float_tolerance=0,
    )
    assert report.equivalent is False
    assert report.mismatched_cells == (
        {
            "key": {"lot": 1},
            "column": "amount",
            "baseline": big,
            "candidate": big + 1,
        },
    )

    mixed_baseline = compare_result_sets(
        [{"lot": 1, "amount": big}],
        [{"lot": 1, "amount": float(big)}],
        key_columns=("lot",),
        float_tolerance=0,
    )
    assert mixed_baseline.equivalent is True

    mixed_int_candidate = compare_result_sets(
        [{"lot": 1, "amount": float(big)}],
        [{"lot": 1, "amount": big + 1}],
        key_columns=("lot",),
        float_tolerance=0,
    )
    assert mixed_int_candidate.equivalent is False

    mixed_float_candidate = compare_result_sets(
        [{"lot": 1, "amount": big + 1}],
        [{"lot": 1, "amount": float(big)}],
        key_columns=("lot",),
        float_tolerance=0,
    )
    assert mixed_float_candidate.equivalent is False


def test_compare_result_sets_preserves_float_tolerance_for_large_values():
    big = 2**53
    within = compare_result_sets(
        [{"lot": 1, "amount": float(big)}],
        [{"lot": 1, "amount": float(big) + 1024.0}],
        key_columns=("lot",),
        float_tolerance=1024.0,
    )
    assert within.equivalent is True

    outside = compare_result_sets(
        [{"lot": 1, "amount": float(big)}],
        [{"lot": 1, "amount": float(big) + 1024.0}],
        key_columns=("lot",),
        float_tolerance=512.0,
    )
    assert outside.equivalent is False


def test_compare_result_sets_distinguishes_missing_cell_from_explicit_null():
    missing_cell = compare_result_sets(
        [{"lot": 1, "amount": None}, {"lot": 2, "amount": 2}],
        [{"lot": 1}, {"lot": 2, "amount": 2}],
        key_columns=("lot",),
    )
    assert missing_cell.equivalent is False
    assert len(missing_cell.mismatched_cells) == 1
    cell = missing_cell.mismatched_cells[0]
    assert cell["key"] == {"lot": 1}
    assert cell["column"] == "amount"
    assert cell["baseline"] is None
    assert cell["candidate"] is not None
    serialized = missing_cell.to_dict()
    assert serialized["mismatched_cells"][0]["baseline"] is None
    assert serialized["mismatched_cells"][0]["candidate"] != None  # noqa: E711
    assert json.loads(json.dumps(serialized)) == serialized

    both_missing = compare_result_sets(
        [{"lot": 1}, {"lot": 2, "amount": 2}],
        [{"lot": 1}, {"lot": 2, "amount": 2}],
        key_columns=("lot",),
    )
    assert both_missing.equivalent is True


def test_compare_result_sets_distinguishes_missing_key_from_explicit_null_key():
    report = compare_result_sets(
        [{"lot": None, "value": 1}, {"lot": 2, "value": 2}],
        [{"value": 1}, {"lot": 2, "value": 2}],
        key_columns=("lot",),
    )

    assert report.equivalent is False
    assert report.baseline_duplicate_keys == 0
    assert report.candidate_duplicate_keys == 0
    assert len(report.missing_keys) == 1
    assert len(report.extra_keys) == 1
    assert report.missing_keys[0] != report.extra_keys[0]


def test_compare_result_sets_fails_closed_on_duplicate_null_keys():
    report = compare_result_sets(
        [{"lot": None, "value": 1}, {"lot": None, "value": 1}],
        [{"lot": None, "value": 1}, {"lot": None, "value": 1}],
        key_columns=("lot",),
    )

    assert report.equivalent is False
    assert report.baseline_duplicate_keys == 1
    assert report.candidate_duplicate_keys == 1


def test_join_by_grain_fails_closed_on_duplicate_nan_keys():
    nan = float("nan")
    with pytest.raises(ReportEngineError) as caught:
        join_by_grain(
            [{"lot": nan}, {"lot": float("nan")}],
            [{"lot": 1}],
            key_column="lot",
        )
    assert caught.value.code == "grain_fanout_risk"
    assert "left" in str(caught.value)


def test_join_by_grain_keeps_large_integer_keys_distinct():
    big = 2**53
    result = join_by_grain(
        [{"lot": big, "v": "lower"}, {"lot": big + 1, "v": "upper"}],
        [{"lot": big + 1, "w": "matched"}],
        key_column="lot",
    )

    assert result.matched_count == 1
    assert [row["lot"] for row in result.rows] == [big, big + 1]
    assert result.rows[0]["right"] is None
    assert result.rows[1]["right"] == {"lot": big + 1, "w": "matched"}


def test_analysis_view_declares_equivalence_and_performance_unverified():
    analysis = analyze_report_sql(
        "SELECT synthetic_col FROM synthetic_table", guiitem=55
    )
    view = analysis_view(analysis)

    assert view["equivalence_verified"] is False
    assert view["performance_verified"] is False
    assert view["optimization_status"] == "original_only"

def test_absent_key_on_both_sides_is_not_a_match():
    rows = [{"value": 1}]
    with pytest.raises(ReportEngineError, match="missing key"):
        compare_result_sets(rows, rows, key_columns=("lot",))


def test_sql_sha256_matches_raw_utf8_and_is_consistent_across_modules():
    from innova_reader import kg_build, kg_model, pivot_diagnostics

    sql = "\n  SELECT l.lot AS Lote, r.PiezasPlanta FROM dbo.proc_lots AS l  \n"
    expected = digest(sql)
    xml_payload = payload(sql, (("lot", "l", "lot"),))
    report_node = node(777, xml_payload, guinode=901)

    assert engine.sql_sha256(sql) == expected

    extracted = extract_report_from_nodes([report_node], guiitem=777)
    assert extracted.sql_sha256 == expected

    analyzed = analyze_report_sql(sql, guiitem=777)
    assert analyzed.sql_sha256 == expected

    inspected = pivot_diagnostics.inspect_pivot_report(
        [report_node], guiitem=777
    )
    assert inspected["sql_sha256"] == expected
    assert inspected["sql"]["sql_sha256"] == expected

    _snapshot, nodes, _edges = kg_build.build_core_graph(
        kg_model.CoreGraphInputs(
            tables=({"table": "dbo.proc_lots", "approx_rows": 10},),
            guiitems=(
                {
                    "guiitem": 777,
                    "name": "Synthetic Report",
                    "controllerextclass": "TFrmSynthetic",
                    "xmldata": xml_payload,
                },
            ),
        ),
        built_at="2026-04-01T00:00:00Z",
    )
    form_node = next(n for n in nodes if n.node_id == "form:777")
    assert form_node.attributes["sql_sha256"] == expected


def test_bracket_quoted_write_keywords_do_not_trigger_false_positives():
    sql = (
        "SELECT [Delete] AS DeletedFlag, [Update], [Drop]]Table] AS SafeCol, "
        "[Into], [Exec] AS RunMode "
        "FROM dbo.proc_packs AS p"
    )
    analysis = analyze_report_sql(sql, guiitem=55)

    assert analysis.write_keywords == ()
    assert analysis.readonly_eligible is True
    assert analysis.tables == ("dbo.proc_packs",)
    assert "write_keyword_detected" not in {f.code for f in analysis.findings}

    real_delete = analyze_report_sql(
        "DELETE FROM [dbo].[proc_packs] WHERE [Delete] = 1", guiitem=55
    )
    assert "DELETE" in real_delete.write_keywords
    assert real_delete.readonly_eligible is False

    real_select_into = analyze_report_sql(
        "SELECT [Into] INTO [dbo].[tmp_packs] FROM dbo.proc_packs", guiitem=55
    )
    assert "INTO" in real_select_into.write_keywords
    assert real_select_into.readonly_eligible is False


def test_double_quoted_identifiers_do_not_trigger_false_positives():
    analysis = analyze_report_sql(
        'SELECT "delete", "update;drop" FROM dbo.example', guiitem=56
    )

    assert analysis.write_keywords == ()
    assert analysis.semicolon_count == 0
    assert analysis.readonly_eligible is True
    assert analysis.tables == ("dbo.example",)
    codes = {finding.code for finding in analysis.findings}
    assert "write_keyword_detected" not in codes
    assert "multiple_statements" not in codes

    escaped = analyze_report_sql(
        'SELECT "a""delete""b" FROM dbo.example', guiitem=56
    )
    assert escaped.write_keywords == ()
    assert escaped.readonly_eligible is True

    unclosed = analyze_report_sql(
        'SELECT "open FROM dbo.example', guiitem=56
    )
    assert unclosed.readonly_eligible is False

    real_delete = analyze_report_sql(
        'DELETE FROM "dbo"."example" WHERE "Delete" = 1', guiitem=56
    )
    assert "DELETE" in real_delete.write_keywords
    assert real_delete.readonly_eligible is False


def test_extract_select_columns_handles_aliases_qualified_ctes_and_union():
    sql = (
        ";WITH cte_base AS (SELECT a, b FROM dbo.source_a), "
        "cte_extra (x) AS (SELECT x FROM dbo.source_b) "
        "SELECT DISTINCT TOP (25) PERCENT WITH TIES "
        "t.PiezasPlanta, "
        "l.lot AS Lote, "
        "CASE WHEN p.weight > 0 THEN p.weight ELSE 0 END AS [Peso Etiqueta], "
        'SUM(p.nominal) AS "Peso Nominal", '
        "AVG(p.weight) AS 'Peso Promedio', "
        "COUNT(*) cajas, "
        "SUM(p.pieces) [Total Piezas], "
        "[Dueño MMPP] = MAX(o.name), "
        "p.[Pp_Cali.], "
        "r.[%DifPiezas], "
        "r.FechaCreaciónLote, "
        "(SELECT MAX(z.code) FROM dbo.other AS z) AS SubMax "
        "FROM cte_base AS t "
        "JOIN dbo.proc_packs AS p ON p.id = t.a "
        "UNION ALL "
        "SELECT 1 AS SecondBranchOnly, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12 "
        "FROM cte_extra"
    )
    extracted = engine.extract_select_columns(sql)

    assert extracted.has_wildcard is False
    assert extracted.has_ambiguous is False
    assert extracted.column_names == (
        "PiezasPlanta",
        "Lote",
        "Peso Etiqueta",
        "Peso Nominal",
        "Peso Promedio",
        "cajas",
        "Total Piezas",
        "Dueño MMPP",
        "Pp_Cali.",
        "%DifPiezas",
        "FechaCreaciónLote",
        "SubMax",
    )
    assert "SecondBranchOnly" not in extracted.column_names


def test_extract_select_columns_flags_wildcards_and_unaliased_expressions():
    sql = (
        "SELECT TOP 10 *, p.*, l.lot, SUM(p.weight), a + b, "
        "CASE WHEN p.x = 1 THEN 1 ELSE 0 END, 42, 'literal', "
        "p.weight\u00a0AS\u00a0[Peso\u00a0Neto] "
        "-- trailing comment\n"
        "/* nested /* comment */ */ "
        "FROM dbo.proc_packs AS p"
    )
    extracted = engine.extract_select_columns(sql)

    assert extracted.has_wildcard is True
    assert extracted.has_ambiguous is True
    assert extracted.column_names == ("lot", "Peso Neto")
    kinds = [col.kind for col in extracted.columns]
    assert kinds.count("wildcard") == 2
    assert kinds.count("unknown") == 5
    assert kinds.count("column") == 1
    assert kinds.count("alias") == 1


def test_extract_select_columns_handles_escaped_brackets_and_non_select():
    escaped = engine.extract_select_columns(
        "SELECT p.val AS [A]]B] FROM dbo.proc_packs AS p"
    )
    assert escaped.column_names == ("A]B",)
    assert escaped.has_wildcard is False
    assert escaped.has_ambiguous is False

    non_select = engine.extract_select_columns("EXEC dbo.sp_run")
    assert non_select.columns == ()
    assert non_select.column_names == ()
    assert non_select.has_wildcard is False


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("PiezasPlanta", "piezasplanta piezas planta"),
        ("%DifPiezas", "difpiezas dif piezas"),
        ("Kilos_Calibrado", "kilos calibrado"),
        ("KilosRW", "kilosrw kilos rw"),
        ("FechaCreaciónLote", "fechacreacionlote fecha creacion lote"),
        ("Dueño MMPP", "dueno mmpp"),
        ("Pp_Cali.", "pp cali"),
        ("Peso\u00a0Etiqueta", "peso etiqueta"),
    ],
)
def test_tokenize_search_field_splits_camelcase_punctuation_and_accents(
    raw, expected
):
    assert engine.tokenize_search_field(raw) == expected


def test_analysis_view_exposes_sanitized_output_columns_wildcard_and_truncation():
    sql = (
        "SELECT *, l.lot AS Lote, r.PiezasPlanta, "
        "r.x AS [password=secret123], r.y AS [10.0.0.1] "
        "FROM dbo.proc_lots AS l WHERE secret_filter = 'hidden_token_999'"
    )
    analysis = analyze_report_sql(sql, guiitem=55)
    view = analysis_view(
        analysis,
        nodes=(101,),
        approved_output_columns=("Lote", "PiezasPlanta"),
    )

    assert view["output_columns"] == ["Lote", "PiezasPlanta"]
    assert view["output_columns_has_wildcard"] is True
    assert view["output_columns_truncated"] is False
    assert view["approved_output_columns"] == ["Lote", "PiezasPlanta"]
    assert view["sql_included"] is False
    blob = json.dumps(view)
    assert "password=secret123" not in blob
    assert "10.0.0.1" not in blob
    assert "hidden_token_999" not in blob
    assert "WHERE" not in blob

    # Suppress output_columns when SQL references PRIVACY_DENY_TABLES.
    denied_analysis = analyze_report_sql(
        "SELECT e.FullName, e.Salary FROM dbo.base_employees AS e", guiitem=56
    )
    denied_view = analysis_view(denied_analysis)
    assert denied_view["output_columns"] == []
    assert "FullName" not in json.dumps(denied_view)
    assert "Salary" not in json.dumps(denied_view)

    # Truncates large column projections cleanly.
    wide_cols = ", ".join(f"t.col_{i:03d}" for i in range(1, 115))
    wide_analysis = analyze_report_sql(
        f"SELECT {wide_cols} FROM dbo.proc_packs AS t", guiitem=57
    )
    wide_view = analysis_view(wide_analysis)
    assert len(wide_view["output_columns"]) == 100
    assert wide_view["output_columns_truncated"] is True


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT e.FullName AS EmployeeName, e.Salary FROM dbo.proc_packs p, dbo.base_employees e",
        "SELECT e.FullName AS EmployeeName, e.Salary FROM dbo.proc_packs p WITH (NOLOCK), dbo.base_groupmembers gm",
        "SELECT e.FullName AS Name, e.Salary FROM historico_magallanes.dbo.base_employees e",
        "SELECT e.FullName AS Name, e.Salary FROM [historico_magallanes].[dbo].[base_employees] e",
        'SELECT e.FullName AS Name, e.Salary FROM "dbo"."base_employees" e',
        "SELECT e.FullName AS Name, e.Salary FROM[dbo].[base_employees] e",
    ],
)
def test_privacy_deny_tables_suppress_output_columns_across_join_and_identifier_forms(
    sql,
):
    analysis = analyze_report_sql(sql, guiitem=58)
    view = analysis_view(analysis)

    assert analysis.output_columns == ()
    assert view["output_columns"] == []
    blob = json.dumps(view)
    assert "EmployeeName" not in blob
    assert "Salary" not in blob
    assert "Name" not in blob
