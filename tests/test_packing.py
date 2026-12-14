import hashlib
import html
from datetime import datetime, timedelta

import pytest

from innova_reader import catalog, packing
from innova_reader.catalog import Node
from innova_reader.report_engine import ReportEngineError, extract_report_from_nodes

PACKING_SQL_SHA256 = (
    "67111db7a45e9927f169bad846642cb605874a87c4f67ded8911b1ea9d0325df"
)
FILTERS = (("regtime", "p", "regtime"),)

PACKING_SQL = (
    "-- synthetic packing header {0} FROM proc_packs p WITH(NOLOCK)\n"
    "SELECT p.pack, ot.code AS Lote, p.nominal AS [Peso Etiqueta], "
    "'{0} FROM proc_packs p WITH(NOLOCK)' AS note\n"
    "FROM proc_packs p WITH(NOLOCK)\n"
    "JOIN proc_orders ot ON ot.[order] = p.[order]\n"
    "LEFT JOIN proc_lots l ON l.lot = p.lot\n"
    "WHERE p.rtype not in (4) {0} -- keep {0}\n"
    "GROUP BY p.pack, ot.code, p.nominal\n"
    "ORDER BY ot.code, p.pack"
)
ANCHOR_TEXT = "\nFROM proc_packs p WITH(NOLOCK)\n"
ANCHOR_INDEX = PACKING_SQL.index(ANCHOR_TEXT) + 1
WINDOW_CLAUSE = "AND p.regtime >= ? AND p.regtime < ?"


def filter_xml(param, table, column):
    return (
        "<Mp5PivotGridGridFilter>"
        f"<ParamName>{param}</ParamName>"
        f"<TableName>{table}</TableName>"
        f"<ColumnName>{column}</ColumnName>"
        "</Mp5PivotGridGridFilter>"
    )


def payload(sql=PACKING_SQL, filters=FILTERS, *, sql_count=1):
    rendered_sql = "".join(
        f"<Sql>{html.escape(sql, quote=False)}</Sql>" for _ in range(sql_count)
    )
    rendered_filters = "".join(filter_xml(*values) for values in filters)
    return (
        "<DataRoot><Setup>"
        f"{rendered_sql}{rendered_filters}"
        "<GridLayout><GridLayout>escaped-layout</GridLayout></GridLayout>"
        "</Setup></DataRoot>"
    )


def node(guiitem=463, xmldata=None, *, guinode=751):
    return Node(
        guinode,
        None,
        catalog.MENU_GUI,
        1,
        True,
        "Synthetic packing report",
        guiitem,
        "TFrmSynthetic",
        payload() if xmldata is None else xmldata,
    )


def digest(sql):
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setattr(packing, "PACKING_SQL_SHA256", digest(PACKING_SQL))


def approve(monkeypatch, sql):
    monkeypatch.setattr(packing, "PACKING_SQL_SHA256", digest(sql))


def prepare_error(monkeypatch, sql, code, **kwargs):
    approve(monkeypatch, sql)
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing([node(xmldata=payload(sql=sql))], **kwargs)
    assert caught.value.code == code
    assert sql not in str(caught.value)
    assert "SELECT" not in str(caught.value)
    return caught.value


def test_pinned_contract_constants_and_default_bounds():
    assert packing.PACKING_GUIITEM == 463
    assert packing.PACKING_SQL_SHA256 == PACKING_SQL_SHA256
    assert packing.DEFAULT_MAX_ROWS == 50
    assert packing.MAX_ROWS_LIMIT == 100
    assert packing.MAX_WINDOW_HOURS == 1


def test_prepare_baseline_replaces_only_active_placeholder_and_binds_naive_datetimes(
    approved,
):
    statement, params = packing.prepare_packing(
        [node(), node(guinode=800)],
        start="2026-11-24T01:00",
        end="2026-11-24 02:00",
    )

    assert params == (
        datetime(2026, 11, 24, 1, 0),
        datetime(2026, 11, 24, 2, 0),
    )
    assert statement.count(WINDOW_CLAUSE) == 1
    assert f"p.rtype not in (4)  {WINDOW_CLAUSE}  -- keep {{0}}" in statement
    assert "SELECT p.pack, ot.code AS Lote, p.nominal AS [Peso Etiqueta]" in statement
    assert "-- synthetic packing header {0} FROM proc_packs p WITH(NOLOCK)" in statement
    assert "'{0} FROM proc_packs p WITH(NOLOCK)'" in statement
    assert "-- keep {0}" in statement
    assert ANCHOR_TEXT.strip() in statement
    assert "JOIN proc_orders ot ON ot.[order] = p.[order]" in statement
    assert "GROUP BY p.pack, ot.code, p.nominal" in statement
    assert "2026-11-24" not in statement


def test_prepare_optimized_replaces_only_top_level_projection_and_keeps_anchor_tail(
    approved,
):
    statement, params = packing.prepare_packing(
        [node()],
        start="2026-11-24T01:00:00",
        end="2026-11-24T02:00:00",
        max_rows=100,
        optimized=True,
    )

    select_keyword_end = PACKING_SQL.index("SELECT") + len("SELECT")
    expected_tail = PACKING_SQL[ANCHOR_INDEX:].replace(
        "{0}", f" {WINDOW_CLAUSE} ", 1
    )
    expected = (
        PACKING_SQL[:select_keyword_end]
        + " "
        + packing.OPTIMIZED_SELECT_LIST
        + " "
        + expected_tail
    )
    assert statement == expected
    assert packing.OPTIMIZED_SELECT_LIST == (
        "ot.code AS Lote, sum(1) as cajas, "
        "sum(round(p.nominal,2)) as [Peso Etiqueta], "
        "sum(round(p.weight,2)) as [Peso Real], sum(p.pieces) AS Piezas"
    )
    assert statement.startswith(
        "-- synthetic packing header {0} FROM proc_packs p WITH(NOLOCK)\n"
        "SELECT ot.code AS Lote, sum(1) as cajas,"
    )
    assert statement.count(ANCHOR_TEXT.strip()) == 2  # one active, one inside string
    assert "JOIN proc_orders ot ON ot.[order] = p.[order]" in statement
    assert "LEFT JOIN proc_lots l ON l.lot = p.lot" in statement
    assert "GROUP BY p.pack, ot.code, p.nominal" in statement
    assert "ORDER BY ot.code, p.pack" in statement
    assert statement.endswith("ORDER BY ot.code, p.pack")
    assert params == (
        datetime(2026, 11, 24, 1, 0, 0),
        datetime(2026, 11, 24, 2, 0, 0),
    )


def test_prepare_anchor_matching_is_case_insensitive_and_preserves_original_case(
    monkeypatch,
):
    sql = PACKING_SQL.replace(
        ANCHOR_TEXT, "\nfrom proc_packs p with(nolock)\n"
    )
    approve(monkeypatch, sql)

    statement, _ = packing.prepare_packing(
        [node(xmldata=payload(sql=sql))],
        start="2026-11-24T01:00",
        end="2026-11-24T01:30",
        optimized=True,
    )

    assert "SELECT " + packing.OPTIMIZED_SELECT_LIST + " from proc_packs p with(nolock)\n" in statement
    assert "from proc_packs p with(nolock)" in statement


def test_prepare_accepts_exact_one_hour_window(approved):
    statement, params = packing.prepare_packing(
        [node()],
        start="2026-11-24T01:00",
        end="2026-11-24T02:00",
    )

    assert WINDOW_CLAUSE in statement
    assert params[1] - params[0] == timedelta(hours=1)


def test_prepare_rejects_hash_drift_without_leaking_sql(approved):
    drifted = PACKING_SQL + " "
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [node(xmldata=payload(sql=drifted))],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
        )

    assert caught.value.code == "definition_drift"
    assert PACKING_SQL not in str(caught.value)
    assert "proc_packs" not in str(caught.value)
    assert "SELECT" not in str(caught.value)


@pytest.mark.parametrize(
    "filters",
    [
        (),
        (("lot", "p", "lot"),),
        (("regtime", "p", "regtime"), ("extra", "p", "id")),
        (("regtime", "r", "regtime"),),
        (("regtime", "p", "Fecha"),),
    ],
)
def test_prepare_rejects_non_exact_filter_mapping(approved, filters):
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [node(xmldata=payload(filters=filters))],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
        )

    assert caught.value.code == "definition_drift"
    assert PACKING_SQL not in str(caught.value)


def test_prepare_rejects_wrong_guiitem(approved):
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [node(guiitem=285)],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
        )

    assert caught.value.code == "malformed_definition"
    assert PACKING_SQL not in str(caught.value)


@pytest.mark.parametrize(
    "sql,code",
    [
        (
            PACKING_SQL.replace(
                "WHERE p.rtype not in (4) {0} -- keep {0}",
                "WHERE p.rtype not in (4) -- keep {0}",
                1,
            ),
            "malformed_definition",
        ),
        (
            PACKING_SQL.replace(
                "WHERE p.rtype not in (4) {0} -- keep {0}",
                "WHERE p.rtype not in (4) {1} -- keep {0}",
                1,
            ),
            "malformed_definition",
        ),
        (
            PACKING_SQL.replace(
                "WHERE p.rtype not in (4) {0} -- keep {0}",
                "WHERE p.rtype not in (4) {0} {0} -- keep {0}",
                1,
            ),
            "ambiguous_definition",
        ),
        (
            PACKING_SQL.replace(
                "WHERE p.rtype not in (4) {0} -- keep {0}",
                "WHERE {0} p.rtype not in (4) -- keep {0}",
                1,
            ),
            "malformed_definition",
        ),
        (
            PACKING_SQL.replace(
                "WHERE p.rtype not in (4) {0} -- keep {0}",
                "WHERE p.rtype not in (4) -- keep {0}",
                1,
            ).replace(
                "GROUP BY p.pack, ot.code, p.nominal",
                "GROUP BY p.pack, ot.code, p.nominal {0}",
                1,
            ),
            "malformed_definition",
        ),
    ],
)
def test_prepare_rejects_missing_wrong_multiple_or_misplaced_placeholders(
    monkeypatch, sql, code
):
    error = prepare_error(
        monkeypatch,
        sql,
        code,
        start="2026-11-24T01:00",
        end="2026-11-24T02:00",
    )
    assert "placeholder" in str(error)


@pytest.mark.parametrize(
    "sql",
    [
        PACKING_SQL.replace(
            "\nFROM proc_packs p WITH(NOLOCK)\n",
            "\nFROM proc_packs AS p\n",
            1,
        ),
        PACKING_SQL.replace(
            "\nJOIN proc_orders ot ON ot.[order] = p.[order]",
            "\nJOIN (SELECT 1 AS x FROM proc_packs p WITH(NOLOCK)) x ON 1 = 1",
            1,
        ),
    ],
)
def test_prepare_rejects_missing_or_duplicate_active_anchor(monkeypatch, sql):
    error = prepare_error(
        monkeypatch,
        sql,
        "malformed_definition",
        start="2026-11-24T01:00",
        end="2026-11-24T02:00",
        optimized=True,
    )
    assert "anchor" in str(error)


def test_prepare_rejects_anchor_only_in_comment_or_string(monkeypatch):
    sql = (
        PACKING_SQL.replace(
            "\nFROM proc_packs p WITH(NOLOCK)\n",
            "\nFROM proc_packs AS p\n",
            1,
        )
    )
    approve(monkeypatch, sql)
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [node(xmldata=payload(sql=sql))],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
        )

    assert caught.value.code == "malformed_definition"
    assert sql not in str(caught.value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start": None, "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T01:00", "end": None},
        {"start": "2026-11-24", "end": "2026-11-25"},
        {"start": "2026-11-24T01:00Z", "end": "2026-11-24T02:00Z"},
        {"start": "2026-11-24T01:00+00:00", "end": "2026-11-24T02:00+00:00"},
        {"start": 123, "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T02:00", "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T03:00", "end": "2026-11-24T02:00"},
        {"start": "2026-11-24T01:00", "end": "2026-11-24T02:00:01"},
        {"start": "2026-02-30T01:00", "end": "2026-02-30T02:00"},
    ],
)
def test_prepare_rejects_invalid_window_inputs(approved, kwargs):
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing([node()], **kwargs)

    assert caught.value.code == "invalid_filter"
    assert PACKING_SQL not in str(caught.value)


@pytest.mark.parametrize("value", [0, -1, 101, True, False, "50", 50.0])
def test_prepare_rejects_invalid_max_rows(approved, value):
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [node()],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
            max_rows=value,
        )

    assert caught.value.code == "invalid_limit"
    assert PACKING_SQL not in str(caught.value)


def test_prepare_accepts_limits_one_and_one_hundred(approved):
    for value in (1, 100):
        statement, params = packing.prepare_packing(
            [node()],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
            max_rows=value,
        )
        assert WINDOW_CLAUSE in statement
        assert len(params) == 2


def test_prepare_uses_existing_extractor_and_never_returns_sql_in_errors(approved):
    extracted = extract_report_from_nodes([node()], guiitem=463)
    assert extracted.sql == PACKING_SQL
    with pytest.raises(ReportEngineError) as caught:
        packing.prepare_packing(
            [
                node(xmldata=payload(sql=PACKING_SQL), guinode=751),
                node(xmldata=payload(sql=PACKING_SQL + " "), guinode=800),
            ],
            start="2026-11-24T01:00",
            end="2026-11-24T02:00",
        )

    assert caught.value.code == "ambiguous_definition"
    assert "proc_" not in str(caught.value)
    assert PACKING_SQL not in str(caught.value)
