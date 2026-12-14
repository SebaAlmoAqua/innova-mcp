import pytest

from innova_reader.demo import DemoCatalog
from innova_reader.sql_catalog import (
    APPROX_COUNT_WARNING,
    DEFAULT_COLUMNS_PAGE_SIZE,
    DEFAULT_SCHEMA,
    DEFAULT_TABLES_PAGE_SIZE,
    MAX_IDENTIFIER_LENGTH,
    MAX_PAGE_SIZE,
    MAX_QUERY_LENGTH,
    ColumnsRequest,
    SqlCatalogError,
    SqlColumn,
    SqlRowCount,
    SqlTable,
    TableTarget,
    TablesRequest,
    columns_view,
    count_view,
    escape_like,
    parse_columns_request,
    parse_table_target,
    parse_tables_request,
    tables_view,
    validate_identifier,
)


def test_constants_match_the_catalog_contract():
    assert DEFAULT_SCHEMA == "dbo"
    assert DEFAULT_TABLES_PAGE_SIZE == 25
    assert DEFAULT_COLUMNS_PAGE_SIZE == 100
    assert MAX_PAGE_SIZE == 200
    assert MAX_IDENTIFIER_LENGTH == 128
    assert MAX_QUERY_LENGTH == 128
    assert APPROX_COUNT_WARNING == (
        "Approximate row count from sys.partitions (index_id IN (0, 1)); "
        "not a transactional exact COUNT(*)."
    )


def test_validate_identifier_accepts_simple_sql_identifiers():
    assert validate_identifier("dbo", field="schema") == "dbo"
    assert validate_identifier("base_guiitems", field="table") == "base_guiitems"
    assert validate_identifier("_x1", field="table") == "_x1"


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        True,
        b"dbo",
        "",
        "   ",
        "dbo; DROP TABLE x",
        "a b",
        "1abc",
        "a-b",
        "dbo\n",
        "a" * (MAX_IDENTIFIER_LENGTH + 1),
    ],
)
def test_validate_identifier_rejects_invalid_values(value):
    with pytest.raises(SqlCatalogError) as caught:
        validate_identifier(value, field="schema")

    assert caught.value.code == "invalid_identifier"
    assert "schema" in str(caught.value)


def test_validate_identifier_accepts_the_maximum_length():
    value = "a" + "b" * (MAX_IDENTIFIER_LENGTH - 1)
    assert validate_identifier(value, field="table") == value


def test_parse_tables_request_defaults():
    request = parse_tables_request()

    assert request == TablesRequest(
        query=None, schema=None, page=1, page_size=DEFAULT_TABLES_PAGE_SIZE
    )


def test_parse_tables_request_trims_query_and_validates_schema():
    request = parse_tables_request(
        query="  demo  ", schema="dbo", page=2, page_size=200
    )

    assert request == TablesRequest(
        query="demo", schema="dbo", page=2, page_size=200
    )


@pytest.mark.parametrize("value", ["", "   "])
def test_parse_tables_request_rejects_blank_schema(value):
    with pytest.raises(SqlCatalogError) as caught:
        parse_tables_request(schema=value)

    assert caught.value.code == "invalid_identifier"


@pytest.mark.parametrize("value", ["", "   "])
def test_parse_tables_request_treats_blank_query_as_no_filter(value):
    assert parse_tables_request(query=value).query is None


@pytest.mark.parametrize("value", [1, True, b"demo"])
def test_parse_tables_request_rejects_non_string_query(value):
    with pytest.raises(SqlCatalogError) as caught:
        parse_tables_request(query=value)

    assert caught.value.code == "invalid_query"


@pytest.mark.parametrize(
    "value",
    ["x" * (MAX_QUERY_LENGTH + 1), "bad\x00query", "line\nbreak", "del\x7f"],
)
def test_parse_tables_request_rejects_invalid_query_content(value):
    with pytest.raises(SqlCatalogError) as caught:
        parse_tables_request(query=value)

    assert caught.value.code == "invalid_query"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": 0},
        {"page": -1},
        {"page": True},
        {"page": False},
        {"page": "1"},
        {"page": 1.0},
        {"page_size": 0},
        {"page_size": -1},
        {"page_size": MAX_PAGE_SIZE + 1},
        {"page_size": True},
        {"page_size": "25"},
    ],
)
def test_parse_tables_request_rejects_invalid_pagination(kwargs):
    with pytest.raises(SqlCatalogError) as caught:
        parse_tables_request(**kwargs)

    assert caught.value.code == "invalid_pagination"


def test_parse_columns_request_uses_schema_default_and_bounds():
    request = parse_columns_request(table="demo_lots")

    assert request == ColumnsRequest(
        schema=DEFAULT_SCHEMA,
        table="demo_lots",
        page=1,
        page_size=DEFAULT_COLUMNS_PAGE_SIZE,
    )


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"table": "dbo; DROP TABLE x"}, "invalid_identifier"),
        ({"table": "demo_lots", "schema": "a b"}, "invalid_identifier"),
        ({"table": "demo_lots", "page": 0}, "invalid_pagination"),
        ({"table": "demo_lots", "page": True}, "invalid_pagination"),
        ({"table": "demo_lots", "page_size": 0}, "invalid_pagination"),
        ({"table": "demo_lots", "page_size": MAX_PAGE_SIZE + 1}, "invalid_pagination"),
    ],
)
def test_parse_columns_request_rejects_invalid_values(kwargs, code):
    with pytest.raises(SqlCatalogError) as caught:
        parse_columns_request(**kwargs)

    assert caught.value.code == code


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"table": "demo_lots", "schema": "dbo; DROP TABLE x"}, "invalid_identifier"),
        ({"table": "bad table"}, "invalid_identifier"),
        ({"table": ""}, "invalid_identifier"),
    ],
)
def test_parse_table_target_rejects_invalid_identifiers(kwargs, code):
    with pytest.raises(SqlCatalogError) as caught:
        parse_table_target(**kwargs)

    assert caught.value.code == code


def test_parse_table_target_applies_default_schema():
    assert parse_table_target(table="demo_lots") == TableTarget(
        schema=DEFAULT_SCHEMA, table="demo_lots"
    )


def test_escape_like_escapes_wildcards_and_backslash():
    assert escape_like("plain") == "plain"
    assert escape_like("100%") == "100\\%"
    assert escape_like("a_b") == "a\\_b"
    assert escape_like("a\\b") == "a\\\\b"
    assert escape_like("a%_[]\\b") == "a\\%\\_\\[]\\\\b"


def test_sql_table_exposes_full_name():
    assert SqlTable(schema="rpt", table="demo_summary").full_name == "rpt.demo_summary"


def test_tables_view_projects_request_and_items():
    request = parse_tables_request(query="demo", schema="dbo", page=2, page_size=2)
    tables = [SqlTable("dbo", "demo_lots"), SqlTable("dbo", "demo_orders")]

    payload = tables_view(tables, request, has_more=True)

    assert payload == {
        "page": 2,
        "page_size": 2,
        "schema": "dbo",
        "query": "demo",
        "items": [
            {
                "schema": "dbo",
                "table": "demo_lots",
                "full_name": "dbo.demo_lots",
            },
            {
                "schema": "dbo",
                "table": "demo_orders",
                "full_name": "dbo.demo_orders",
            },
        ],
        "returned": 2,
        "has_more": True,
    }


def test_columns_view_raises_table_not_found_for_an_empty_column_list():
    request = parse_columns_request(table="missing_table")

    with pytest.raises(SqlCatalogError) as caught:
        columns_view([], request)

    assert caught.value.code == "table_not_found"
    assert "dbo.missing_table" in str(caught.value)


def test_columns_view_paginates_in_memory_and_reports_has_more():
    columns = [
        SqlColumn(index, f"col_{index}", "int", 4, 10, 0, index % 2 == 0, index == 1)
        for index in range(1, 6)
    ]
    request = parse_columns_request(table="demo_lots", page=2, page_size=2)

    payload = columns_view(columns, request)

    assert payload == {
        "schema": "dbo",
        "table": "demo_lots",
        "full_name": "dbo.demo_lots",
        "page": 2,
        "page_size": 2,
        "total": 5,
        "columns": [
            {
                "position": 3,
                "name": "col_3",
                "data_type": "int",
                "max_length": 4,
                "precision": 10,
                "scale": 0,
                "nullable": False,
                "is_identity": False,
            },
            {
                "position": 4,
                "name": "col_4",
                "data_type": "int",
                "max_length": 4,
                "precision": 10,
                "scale": 0,
                "nullable": True,
                "is_identity": False,
            },
        ],
        "has_more": True,
    }

    last = columns_view(
        columns, parse_columns_request(table="demo_lots", page=3, page_size=2)
    )
    assert [column["position"] for column in last["columns"]] == [5]
    assert last["has_more"] is False


def test_count_view_raises_table_not_found_when_missing():
    target = parse_table_target(table="missing_table")

    with pytest.raises(SqlCatalogError) as caught:
        count_view(None, target)

    assert caught.value.code == "table_not_found"
    assert "dbo.missing_table" in str(caught.value)


def test_count_view_marks_approximate_sys_partitions_source_and_warning():
    target = parse_table_target(schema="rpt", table="demo_summary")

    payload = count_view(SqlRowCount("rpt", "demo_summary", 42), target)

    assert payload == {
        "schema": "rpt",
        "table": "demo_summary",
        "full_name": "rpt.demo_summary",
        "approx_rows": 42,
        "approximate": True,
        "source": "sys.partitions",
        "warning": APPROX_COUNT_WARNING,
    }


def test_demo_catalog_lists_synthetic_tables_with_paging_and_filters():
    catalog = DemoCatalog()

    tables, has_more = catalog.sql_tables()
    assert [table.full_name for table in tables] == [
        "dbo.base_guiitems",
        "dbo.base_guinodes",
        "dbo.demo_lots",
        "dbo.demo_orders",
        "rpt.demo_summary",
    ]
    assert has_more is False

    first_page, more = catalog.sql_tables(page=1, page_size=2)
    assert [table.table for table in first_page] == ["base_guiitems", "base_guinodes"]
    assert more is True

    last_page, more = catalog.sql_tables(page=3, page_size=2)
    assert [table.table for table in last_page] == ["demo_summary"]
    assert more is False

    schema_tables, _ = catalog.sql_tables(schema="rpt")
    assert [table.full_name for table in schema_tables] == ["rpt.demo_summary"]

    query_tables, _ = catalog.sql_tables(query="DEMO")
    assert [table.full_name for table in query_tables] == [
        "dbo.demo_lots",
        "dbo.demo_orders",
        "rpt.demo_summary",
    ]

    missing, has_more = catalog.sql_tables(query="no_such_table")
    assert (missing, has_more) == ([], False)


def test_demo_catalog_exposes_columns_and_approximate_counts():
    catalog = DemoCatalog()

    columns = catalog.sql_columns(schema="dbo", table="demo_lots")
    assert [column.name for column in columns] == [
        "lot",
        "regtime",
        "species",
        "net_weight_kg",
    ]
    assert columns[0].is_identity is True
    assert catalog.sql_columns(schema="dbo", table="missing_table") == []

    row_count = catalog.sql_count(schema="dbo", table="demo_lots")
    assert row_count == SqlRowCount("dbo", "demo_lots", 900)
    assert catalog.sql_count(schema="dbo", table="missing_table") is None
