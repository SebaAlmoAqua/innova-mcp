import hashlib
import html
import json
from datetime import datetime, timedelta

import pytest

from innova_reader import catalog, cosecha
from innova_reader.catalog import Node

SYNTHETIC_SQL = (
    "  SELECT l.lot, r.Fecha\u00a0FROM synthetic_lote "
    "WHERE x < 5 AND y & 1 = 1  "
)
SYNTHETIC_SHA = hashlib.sha256(SYNTHETIC_SQL.encode("utf-8")).hexdigest()
FILTERS = (
    ("lot", "l", "lot"),
    ("regtime", "r", "Fecha"),
)


def filter_xml(param="lot", table="l", column="lot"):
    return (
        "<Mp5PivotGridGridFilter>"
        f"<ParamName>{param}</ParamName>"
        f"<TableName>{table}</TableName>"
        f"<ColumnName>{column}</ColumnName>"
        "</Mp5PivotGridGridFilter>"
    )


def default_filters():
    return "".join(filter_xml(*values) for values in FILTERS)


def synthetic_payload(sql=SYNTHETIC_SQL, filters=None, *, sql_count=1, extra=""):
    rendered_filters = default_filters() if filters is None else filters
    rendered_sql = "".join(
        f"<Sql>{html.escape(sql, quote=False)}</Sql>" for _ in range(sql_count)
    )
    return (
        "<DataRoot><Branch><Deep>"
        f"{rendered_sql}{rendered_filters}{extra}"
        "</Deep></Branch></DataRoot>"
    )


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", SYNTHETIC_SHA)


def test_parser_extracts_untrimmed_sql_and_typed_filters(approved):
    definition = cosecha.parse_verified_definition(synthetic_payload())

    assert definition.sql == SYNTHETIC_SQL
    assert definition.sql_sha256 == SYNTHETIC_SHA
    assert [
        (item.param_name, item.table_name, item.column_name)
        for item in definition.filters
    ] == list(FILTERS)


def test_parser_finds_filters_through_an_escaped_layout_layer(approved):
    inner = html.escape(
        '<XtraSerializer version="1.0"><property name="Root">'
        f"{default_filters()}</property></XtraSerializer>",
        quote=False,
    )
    payload = (
        "<DataRoot><Setup><Sql>"
        f"{html.escape(SYNTHETIC_SQL, quote=False)}</Sql>"
        "<GridLayout><GridLayout>"
        f"{inner}</GridLayout></GridLayout></Setup></DataRoot>"
    )

    definition = cosecha.parse_verified_definition(payload)

    assert [
        (item.param_name, item.table_name, item.column_name)
        for item in definition.filters
    ] == list(FILTERS)


def test_metadata_hides_sql_by_default_and_only_reveals_with_both_controls(approved):
    definition = cosecha.parse_verified_definition(synthetic_payload())

    metadata = cosecha.definition_metadata(definition)
    assert metadata["guiitem"] == 285
    assert metadata["sql_sha256"] == SYNTHETIC_SHA
    assert metadata["sql_length"] == len(SYNTHETIC_SQL)
    assert metadata["filters"] == [
        {"param_name": "lot", "table_name": "l", "column_name": "lot"},
        {"param_name": "regtime", "table_name": "r", "column_name": "Fecha"},
    ]
    assert metadata["sql_included"] is False
    assert "sql" not in metadata
    assert SYNTHETIC_SQL not in json.dumps(metadata)

    requested = cosecha.definition_metadata(
        definition, include_sql=True, exposure_allowed=False
    )
    assert "sql" not in requested
    assert requested["sql_included"] is False
    assert requested["sql_omitted"] == "env_opt_in_required"

    revealed = cosecha.definition_metadata(
        definition, include_sql=True, exposure_allowed=True
    )
    assert revealed["sql"] == SYNTHETIC_SQL
    assert revealed["sql_included"] is True
    assert "sql_omitted" not in revealed


def test_sql_disclosure_env_requires_an_explicit_truthy_opt_in():
    for value in ("1", "true", "TRUE", " yes ", "on"):
        assert cosecha.sql_disclosure_allowed({"INNOVA_COSECHA_REVEAL_SQL": value})
    for value in ("", "0", "false", "no"):
        assert not cosecha.sql_disclosure_allowed(
            {cosecha.SQL_DISCLOSURE_ENV: value}
        )
    assert not cosecha.sql_disclosure_allowed({})


def test_parser_rejects_hash_drift_without_leaking_sql(monkeypatch):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", "0" * 64)

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(synthetic_payload())

    assert caught.value.code == "definition_drift"
    assert SYNTHETIC_SQL not in str(caught.value)
    assert "SELECT" not in str(caught.value)


def test_parser_hash_covers_untrimmed_sql(approved):
    trimmed = SYNTHETIC_SQL.strip()
    assert hashlib.sha256(trimmed.encode("utf-8")).hexdigest() != SYNTHETIC_SHA

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(synthetic_payload(sql=trimmed))

    assert caught.value.code == "definition_drift"


def test_parser_rejects_wrong_filters_as_drift(approved):
    filters = filter_xml() + filter_xml("regtime", "r", "FechaHora")

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(synthetic_payload(filters=filters))

    assert caught.value.code == "definition_drift"
    assert SYNTHETIC_SQL not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "<DataRoot><Branch>",
        "<OtherRoot><Sql>x</Sql></OtherRoot>",
        "<DataRoot><Branch></Branch></DataRoot>",
        "<DataRoot><Branch><Sql>text<Extra/></Sql>"
        f"{default_filters()}</Branch></DataRoot>",
        synthetic_payload(extra=filter_xml("extra", "x", "y")),
    ],
)
def test_parser_rejects_malformed_or_extra_filter_payloads(approved, payload):
    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(payload)

    assert caught.value.code in {"malformed_definition", "ambiguous_definition"}
    assert SYNTHETIC_SQL not in str(caught.value)


def test_parser_rejects_multiple_sql_elements_as_ambiguous(approved):
    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(synthetic_payload(sql_count=2))

    assert caught.value.code == "ambiguous_definition"


def test_parser_rejects_nested_filter_fields_as_malformed(approved):
    nested_filter = (
        "<Mp5PivotGridGridFilter><Wrapper><ParamName>lot</ParamName>"
        "<TableName>l</TableName><ColumnName>lot</ColumnName></Wrapper>"
        "</Mp5PivotGridGridFilter>"
    )
    filters = nested_filter + filter_xml("regtime", "r", "Fecha")

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.parse_verified_definition(synthetic_payload(filters=filters))

    assert caught.value.code == "malformed_definition"


def test_resolver_accepts_identical_references_and_rejects_conflicts(approved):
    def node(number, payload):
        return Node(
            number,
            200,
            catalog.MENU_GUI,
            20,
            True,
            "Cosecha",
            285,
            "TFrmCosecha",
            payload,
        )

    identical = cosecha.resolve_verified_definition(
        (node(493, synthetic_payload()), node(692, synthetic_payload()))
    )
    assert identical.sql == SYNTHETIC_SQL

    conflict = synthetic_payload(
        filters=filter_xml() + filter_xml("regtime", "r", "FechaAlta")
    )
    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.resolve_verified_definition(
            (node(493, synthetic_payload()), node(692, conflict))
        )
    assert caught.value.code == "definition_drift"


def test_resolver_rejects_missing_payload(approved):
    empty = Node(493, 200, catalog.MENU_GUI, 20, True, "Cosecha", 285, "TFrmCosecha", None)

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.resolve_verified_definition((empty,))

    assert caught.value.code == "malformed_definition"


def test_resolver_rejects_nodes_with_another_form_item(approved):
    wrong = Node(
        493,
        200,
        catalog.MENU_GUI,
        20,
        True,
        "Not Cosecha",
        463,
        "TFrmCosecha",
        synthetic_payload(),
    )

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.resolve_verified_definition((wrong,))

    assert caught.value.code == "malformed_definition"
    assert "285" in str(caught.value)


def test_sql_execution_env_is_independent_from_sql_disclosure():
    for value in ("1", "true", "TRUE", " yes ", "on"):
        assert cosecha.sql_execution_allowed({cosecha.SQL_EXECUTION_ENV: value})
    for value in ("", "0", "false", "no"):
        assert not cosecha.sql_execution_allowed({cosecha.SQL_EXECUTION_ENV: value})
    assert not cosecha.sql_execution_allowed({})
    assert not cosecha.sql_execution_allowed(
        {cosecha.SQL_DISCLOSURE_ENV: "1"}
    )
    assert not cosecha.sql_disclosure_allowed(
        {cosecha.SQL_EXECUTION_ENV: "1"}
    )


TEMPLATE_SQL = (
    "  SELECT l.lot, r.Fecha\u00a0FROM synthetic_lote l "
    "JOIN synthetic_reg r ON r.id = l.id "
    "where l.lot not in(1028)  {0} \n"
    "UNION ALL SELECT l.lot, r.Fecha FROM synthetic_lote l "
    "JOIN synthetic_reg r ON r.id = l.id\n"
    "UNION ALL SELECT l.lot, r.Fecha FROM synthetic_lote l "
    "JOIN synthetic_reg r ON r.id = l.id\n"
    "--1=1{0} trailing comment\n"
    "  "
)
TEMPLATE_SHA = hashlib.sha256(TEMPLATE_SQL.encode("utf-8")).hexdigest()


@pytest.fixture
def approved_template(monkeypatch):
    monkeypatch.setattr(cosecha, "COSECHA_SQL_SHA256", TEMPLATE_SHA)


def template_definition():
    return cosecha.parse_verified_definition(synthetic_payload(sql=TEMPLATE_SQL))


def approve_sql(monkeypatch, sql):
    monkeypatch.setattr(
        cosecha, "COSECHA_SQL_SHA256", hashlib.sha256(sql.encode("utf-8")).hexdigest()
    )


def prepare_expect_error(monkeypatch, sql, code, request=None):
    approve_sql(monkeypatch, sql)
    definition = cosecha.parse_verified_definition(synthetic_payload(sql=sql))
    if request is None:
        request = cosecha.parse_query_request(
            start="2026-11-24T01:00", end="2026-11-24T02:00"
        )
    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.prepare_verified_query(definition, request)
    assert caught.value.code == code
    assert sql not in str(caught.value)
    assert "SELECT" not in str(caught.value)


def test_parse_query_request_accepts_window_and_lot_defaults():
    request = cosecha.parse_query_request(
        start="2026-11-24T01:00", end="2026-11-24 02:00", lot=77
    )

    assert request.start == datetime(2026, 11, 24, 1, 0)
    assert request.end == datetime(2026, 11, 24, 2, 0)
    assert request.lot == 77
    assert request.max_rows == cosecha.DEFAULT_MAX_ROWS
    assert cosecha.DEFAULT_MAX_ROWS == 100
    assert cosecha.MAX_ROWS_LIMIT == 500
    assert cosecha.MAX_WINDOW_DAYS == 31


def test_parse_query_request_accepts_seconds_and_lot_only():
    request = cosecha.parse_query_request(
        start="2026-11-24T01:00:30", end="2026-11-24T01:01:00"
    )
    assert request.start.second == 30
    assert request.lot is None

    lot_only = cosecha.parse_query_request(lot=5, max_rows=500)
    assert lot_only.lot == 5
    assert lot_only.start is None and lot_only.end is None
    assert lot_only.max_rows == 500


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start": "2026-11-24T01:00"},
        {"end": "2026-11-24T02:00"},
        {},
        {"start": "2026-11-24", "end": "2026-11-25"},
        {"start": "2026-11-24T01:00Z", "end": "2026-11-24T02:00Z"},
        {"start": "2026-11-24T01:00+00:00", "end": "2026-11-24T02:00+00:00"},
        {"start": 123, "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T02:00", "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T03:00", "end": "2026-11-24T02:00"},
        {
            "start": "2026-11-24T00:00",
            "end": (datetime(2026, 11, 24, 0, 0) + timedelta(days=32)).isoformat(),
        },
        {"lot": 0},
        {"lot": -3},
        {"lot": True},
        {"lot": "7"},
    ],
)
def test_parse_query_request_rejects_invalid_filters(kwargs):
    with pytest.raises(cosecha.CosechaQueryError) as caught:
        cosecha.parse_query_request(**kwargs)

    assert caught.value.code == "invalid_filter"
    assert isinstance(caught.value, ValueError)


def test_parse_query_request_allows_exact_max_window():
    request = cosecha.parse_query_request(
        start="2026-11-01T00:00",
        end=(datetime(2026, 11, 1, 0, 0) + timedelta(days=31)).isoformat(),
    )
    assert request.end - request.start == timedelta(days=31)


@pytest.mark.parametrize("value", [0, -1, 501, True, False, "10", 1.5])
def test_parse_query_request_rejects_invalid_limits(value):
    with pytest.raises(cosecha.CosechaQueryError) as caught:
        cosecha.parse_query_request(lot=1, max_rows=value)

    assert caught.value.code == "invalid_limit"


def test_prepare_verified_query_rejects_drift_before_normalizing(approved_template):
    definition = template_definition()
    tampered = cosecha.CosechaDefinition(
        sql=definition.sql + " ",
        sql_sha256=definition.sql_sha256,
        filters=definition.filters,
    )
    request = cosecha.parse_query_request(lot=1)

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.prepare_verified_query(tampered, request)

    assert caught.value.code == "definition_drift"
    assert TEMPLATE_SQL not in str(caught.value)


def test_prepare_verified_query_rejects_mismatched_digest_field(approved_template):
    definition = template_definition()
    wrong = cosecha.CosechaDefinition(
        sql=definition.sql,
        sql_sha256="0" * 64,
        filters=definition.filters,
    )

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.prepare_verified_query(wrong, cosecha.parse_query_request(lot=1))

    assert caught.value.code == "definition_drift"


def test_prepare_verified_query_check_hash_covers_raw_nbsp_sql(approved_template):
    definition = template_definition()
    assert "\u00a0" in definition.sql
    assert hashlib.sha256(definition.sql.encode("utf-8")).hexdigest() == TEMPLATE_SHA

    request = cosecha.parse_query_request(
        start="2026-11-24T01:00", end="2026-11-24T02:00", lot=77, max_rows=10
    )
    prepared = cosecha.prepare_verified_query(definition, request)

    assert prepared.sql_sha256 == TEMPLATE_SHA
    assert prepared.request == request
    assert "\u00a0" not in prepared.sql
    assert "\u00a0" in definition.sql
    assert prepared.params == (
        datetime(2026, 11, 24, 1, 0),
        datetime(2026, 11, 24, 2, 0),
        77,
    )
    assert "AND r.Fecha >= ? AND r.Fecha < ? AND l.lot = ?" in prepared.sql
    assert prepared.sql.count("AND r.Fecha >= ?") == 1
    assert prepared.sql.count("AND l.lot = ?") == 1
    assert "--1=1{0} trailing comment" in prepared.sql
    assert prepared.sql.count("UNION ALL") == 2
    assert "2026-11-24" not in prepared.sql
    assert "77" not in prepared.sql.replace("1028", "")
    assert prepared.sql.count("{0}") == 1  # only the commented occurrence remains


def test_prepare_verified_query_supports_window_only_and_lot_only(approved_template):
    definition = template_definition()
    window = cosecha.prepare_verified_query(
        definition,
        cosecha.parse_query_request(start="2026-11-24T01:00", end="2026-11-24T02:00"),
    )
    assert "AND r.Fecha >= ? AND r.Fecha < ?" in window.sql
    assert "AND l.lot = ?" not in window.sql
    assert len(window.params) == 2

    lot = cosecha.prepare_verified_query(
        definition, cosecha.parse_query_request(lot=9)
    )
    assert "AND l.lot = ?" in lot.sql
    assert "AND r.Fecha" not in lot.sql
    assert lot.params == (9,)


def test_prepare_verified_query_rejects_wrong_filter_mapping(approved_template):
    definition = template_definition()
    wrong = cosecha.CosechaDefinition(
        sql=definition.sql,
        sql_sha256=definition.sql_sha256,
        filters=(
            cosecha.CosechaFilter("lot", "l;drop", "lot"),
            definition.filters[1],
        ),
    )

    with pytest.raises(cosecha.CosechaDefinitionError) as caught:
        cosecha.prepare_verified_query(wrong, cosecha.parse_query_request(lot=1))

    assert caught.value.code in {"malformed_definition", "definition_drift"}
    assert "DROP" not in str(caught.value)


def test_prepare_verified_query_scanner_handles_comments_and_strings(monkeypatch):
    sql = (
        "/* lead */ -- comment\n"
        "SELECT ';' AS semi, 'it''s {0}' AS quoted, '--' AS dash {0}"
        " -- active semicolons here ; ;\n"
        "/* ; {0} */"
    )
    approve_sql(monkeypatch, sql)
    definition = cosecha.parse_verified_definition(synthetic_payload(sql=sql))

    prepared = cosecha.prepare_verified_query(
        definition, cosecha.parse_query_request(lot=1)
    )

    assert "AND l.lot = ?" in prepared.sql
    assert "'it''s {0}'" in prepared.sql
    assert prepared.params == (1,)


@pytest.mark.parametrize(
    "sql, code",
    [
        ("UPDATE synthetic SET x = 1 {0}", "unsafe_statement"),
        ("DELETE synthetic WHERE id = 1 {0}", "unsafe_statement"),
        ("SELECT 1 {0}; DROP TABLE synthetic", "unsafe_statement"),
        ("SELECT 1 -- only commented 1=1{0}\n", "malformed_definition"),
        ("SELECT 1 {0} {0}", "ambiguous_definition"),
        ("SELECT 1 {0} /* unclosed", "malformed_definition"),
        ("SELECT 'unclosed {0}", "malformed_definition"),
    ],
)
def test_prepare_verified_query_rejects_unsafe_or_malformed_template(
    monkeypatch, sql, code
):
    prepare_expect_error(monkeypatch, sql, code)


def test_prepare_verified_query_accepts_leading_comment_before_select(monkeypatch):
    sql = "-- header\n/* note */\nSELECT 1 AS one {0}"
    approve_sql(monkeypatch, sql)
    definition = cosecha.parse_verified_definition(synthetic_payload(sql=sql))

    prepared = cosecha.prepare_verified_query(
        definition, cosecha.parse_query_request(lot=2)
    )

    assert "SELECT 1 AS one  AND l.lot = ? " in prepared.sql
    assert prepared.params == (2,)


def test_prepare_verified_query_rejects_only_commented_placeholder(monkeypatch):
    sql = "SELECT 1 AS one --1=1{0}\n"
    prepare_expect_error(monkeypatch, sql, "malformed_definition")


def test_definition_metadata_exposes_approved_output_columns_without_sql(approved):
    definition = cosecha.parse_verified_definition(synthetic_payload())
    metadata = cosecha.definition_metadata(definition)

    assert "approved_output_columns" in metadata
    assert "PiezasPlanta" in metadata["approved_output_columns"]
    assert "KilosRW" in metadata["approved_output_columns"]
    assert "%DifPiezas" in metadata["approved_output_columns"]
    assert metadata["sql_included"] is False
    assert "sql" not in metadata
    assert SYNTHETIC_SQL not in json.dumps(metadata)
