import hashlib
import html
import json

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
