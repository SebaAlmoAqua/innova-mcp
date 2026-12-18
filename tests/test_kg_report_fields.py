"""Behavioral tests for Knowledge Graph report-field indexing (schema 1.2.0)."""

from __future__ import annotations

import html
import json
import sqlite3

import pytest

from innova_reader import (
    demo,
    kg_build,
    kg_model,
    kg_query,
    kg_sqlite,
    server,
)
from innova_reader.kg_model import (
    ATTRIBUTES_MAX_UTF8_BYTES,
    CoreGraphInputs,
    KnowledgeGraphValidationError,
)


BUILT_AT = "2026-12-18T12:00:00+00:00"


def _escaped_grid_layout(fields: list[tuple[str, str | None]]) -> str:
    items = []
    for idx, (field_name, caption) in enumerate(fields, start=1):
        cap_xml = (
            f'<property name="Caption">{html.escape(caption)}</property>'
            if caption is not None
            else ""
        )
        items.append(
            f'<property name="Item{idx}" isnull="true" iskey="true">'
            f'<property name="Name">field{idx}</property>'
            f'<property name="FieldName">{html.escape(field_name)}</property>'
            f"{cap_xml}"
            '<property name="Area">DataArea</property>'
            "</property>"
        )
    inner = (
        '<XtraSerializer version="1.0" application="PivotGrid">'
        '<property name="Fields" iskey="true">'
        + "".join(items)
        + "</property></XtraSerializer>"
    )
    return f"<GridLayout><GridLayout>{html.escape(inner)}</GridLayout></GridLayout>"


def _report_xml(
    sql: str | None = None,
    *,
    filters: list[tuple[str, str, str]] = (),
    pivot_columns: list[str] = (),
    layout_fields: list[tuple[str, str | None]] = (),
) -> str:
    parts = ["<DataRoot><Setup>"]
    if sql is not None:
        parts.append(f"<Sql>{html.escape(sql, quote=False)}</Sql>")
    for param, table, column in filters:
        parts.append(
            "<Mp5PivotGridGridFilter>"
            f"<ParamName>{html.escape(param)}</ParamName>"
            f"<TableName>{html.escape(table)}</TableName>"
            f"<ColumnName>{html.escape(column)}</ColumnName>"
            "</Mp5PivotGridGridFilter>"
        )
    if pivot_columns:
        parts.append("<GridColumns>")
        for col in pivot_columns:
            parts.append(
                "<PivotGridFieldSetup>"
                f"<PivotGridColumnName>{html.escape(col)}</PivotGridColumnName>"
                "</PivotGridFieldSetup>"
            )
        parts.append("</GridColumns>")
    if layout_fields:
        parts.append(_escaped_grid_layout(layout_fields))
    parts.append("</Setup></DataRoot>")
    return "".join(parts)


def test_schema_version_constants_include_report_fields_1_2_0():
    assert kg_model.SCHEMA_VERSION == "1.0.0"
    assert kg_model.ENRICHED_SCHEMA_VERSION == "1.1.0"
    assert kg_model.REPORT_FIELDS_SCHEMA_VERSION == "1.2.0"
    assert kg_model.READABLE_SCHEMA_VERSIONS == frozenset(
        {"1.0.0", "1.1.0", "1.2.0"}
    )


def test_build_indexes_all_four_report_field_sources_and_matches_camelcase_and_accents(
    tmp_path,
):
    cosecha_xml = _report_xml(
        (
            "SELECT l.lot AS Lote, r.PiezasPlanta, r.KilosRW, "
            "r.[%DifPiezas], r.FechaCreaciónLote, "
            "r.owner AS [Dueño MMPP], p.[Pp_Cali.] "
            "FROM dbo.proc_lots AS l JOIN dbo.proc_packs AS p ON p.lot = l.lot"
        ),
        filters=[("lot", "l", "lot"), ("regtime", "r", "Fecha")],
        pivot_columns=["Kilos_Calibrado"],
        layout_fields=[
            ("PiezasPlanta", "Piezas Planta"),
            ("KilosRW", "Kilos RW"),
        ],
    )
    inputs = CoreGraphInputs(
        tables=(
            {"schema": "dbo", "table": "proc_lots", "approx_rows": 100},
            {"schema": "dbo", "table": "proc_packs", "approx_rows": 200},
        ),
        guiitems=(
            {
                "guiitem": 285,
                "name": "Reporte Cosecha",
                "controllerextclass": "TFrmCosecha",
                "xmldata": cosecha_xml,
            },
        ),
    )

    snapshot, nodes, edges = kg_build.build_core_graph(
        inputs, built_at=BUILT_AT
    )
    assert snapshot.schema_version == "1.2.0"
    assert snapshot.report_field_count > 0

    db_path = tmp_path / "kg_1_2.sqlite"
    kg_sqlite.write_snapshot(db_path, snapshot, nodes, edges)

    status = kg_sqlite.read_graph_status(db_path)
    assert status is not None
    assert status["schema_version"] == "1.2.0"
    assert status["report_field_count"] == snapshot.report_field_count

    for query in (
        "piezas planta",
        "PiezasPlanta",
        "dif piezas",
        "%DifPiezas",
        "FechaCreaciónLote",
        "fecha creacion lote",
        "Dueño MMPP",
        "dueno mmpp",
        "Pp_Cali.",
        "pp cali",
        "kilos calibrado",
        "Kilos_Calibrado",
        "regtime",
    ):
        res = kg_sqlite.search_graph(
            db_path, kg_query.parse_search_request(query=query)
        )
        assert res is not None
        assert res["status"] == "ok", f"query failed: {query!r}"
        form_hits = [
            item for item in res["items"] if item["node_id"] == "form:285"
        ]
        assert len(form_hits) == 1, f"expected deduped form:285 for {query!r}"
        matched = form_hits[0].get("matched_fields")
        assert isinstance(matched, list) and len(matched) >= 1
        assert len(matched) <= 10
        assert all("name" in entry and "source" in entry for entry in matched)

    # Filtering by kind='table' must exclude form report-field hits.
    table_only = kg_sqlite.search_graph(
        db_path,
        kg_query.parse_search_request(query="PiezasPlanta", kind="table"),
    )
    assert table_only is not None
    assert table_only["status"] == "no_matching_evidence"
    assert table_only["items"] == []


def test_privacy_deny_tables_suppress_all_report_fields_for_form():
    for denied_table in ("dbo.base_employees", "base_groupmembers"):
        xml = _report_xml(
            f"SELECT e.FullName AS EmployeeName, e.Salary FROM {denied_table} AS e",
            filters=[("emp", "e", "employee_id")],
            pivot_columns=["Salary"],
            layout_fields=[("EmployeeName", "Employee Name")],
        )
        snapshot, _nodes, _edges = kg_build.build_core_graph(
            CoreGraphInputs(
                guiitems=(
                    {
                        "guiitem": 901,
                        "name": "Restricted Report",
                        "xmldata": xml,
                    },
                )
            ),
            built_at=BUILT_AT,
        )
        assert snapshot.report_field_count == 0
        assert snapshot.report_fields == ()


def test_unsafe_field_text_and_dtd_xml_are_dropped_without_crashing_build(
    tmp_path,
):
    unsafe_xml = _report_xml(
        (
            "SELECT a.SafeCol, "
            "a.x AS [password=secret123], "
            "a.y AS [10.20.30.40], "
            "a.z AS [user@company.example], "
            "a.w AS [SELECT secret FROM dbo.hidden] "
            "FROM dbo.proc_packs AS a"
        ),
        layout_fields=[
            ("SafeLayoutCol", "password=leak"),
            ("C:\\Windows\\System32", "Bad Path"),
        ],
    )
    dtd_xml = (
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        "<DataRoot><Sql>SELECT a.BlockedCol FROM dbo.proc_packs AS a</Sql></DataRoot>"
    )
    snapshot, nodes, edges = kg_build.build_core_graph(
        CoreGraphInputs(
            tables=({"schema": "dbo", "table": "proc_packs", "approx_rows": 10},),
            guiitems=(
                {"guiitem": 601, "name": "Mixed Unsafe Report", "xmldata": unsafe_xml},
                {"guiitem": 602, "name": "DTD Report", "xmldata": dtd_xml},
            ),
        ),
        built_at=BUILT_AT,
    )

    names = [rf.field_name for rf in snapshot.report_fields]
    assert "SafeCol" in names
    assert "SafeLayoutCol" in names
    assert "BlockedCol" not in names

    blob = json.dumps(
        [
            {
                "form": rf.form_node_id,
                "name": rf.field_name,
                "caption": rf.caption,
                "tokens": rf.search_tokens,
            }
            for rf in snapshot.report_fields
        ]
    )
    for forbidden in (
        "password=secret123",
        "password=leak",
        "10.20.30.40",
        "user@company.example",
        "SELECT secret FROM",
        "C:\\Windows",
    ):
        assert forbidden not in blob

    db_path = tmp_path / "safe.sqlite"
    kg_sqlite.write_snapshot(db_path, snapshot, nodes, edges)
    status = kg_sqlite.read_graph_status(db_path)
    assert status is not None
    assert status["report_field_count"] == len(snapshot.report_fields)


def test_large_sixty_column_report_keeps_attributes_under_2048_bytes_and_searchable(
    tmp_path,
):
    select_list = ", ".join(
        f"p.col_{idx:02d} AS MetricColumnNumber{idx:02d}" for idx in range(1, 61)
    )
    xml = _report_xml(f"SELECT {select_list} FROM dbo.proc_packs AS p")
    snapshot, nodes, edges = kg_build.build_core_graph(
        CoreGraphInputs(
            tables=({"schema": "dbo", "table": "proc_packs", "approx_rows": 10},),
            guiitems=(
                {"guiitem": 700, "name": "Wide Report", "xmldata": xml},
            ),
        ),
        built_at=BUILT_AT,
    )

    form_node = next(n for n in nodes if n.node_id == "form:700")
    assert len(form_node.attributes_json.encode("utf-8")) <= ATTRIBUTES_MAX_UTF8_BYTES
    assert "metriccolumnnumber57" not in (form_node.search_text or "")
    assert snapshot.report_field_count == 60

    db_path = tmp_path / "wide.sqlite"
    kg_sqlite.write_snapshot(db_path, snapshot, nodes, edges)
    res = kg_sqlite.search_graph(
        db_path, kg_query.parse_search_request(query="metric column number57")
    )
    assert res is not None
    assert res["status"] == "ok"
    assert res["items"][0]["node_id"] == "form:700"
    assert res["items"][0]["matched_fields"][0]["name"] == "MetricColumnNumber57"


def test_legacy_1_0_0_and_1_1_0_snapshots_without_report_fields_table_degrade_gracefully(
    tmp_path,
):
    for version in ("1.0.0", "1.1.0"):
        snapshot, nodes, edges = kg_build.build_core_graph(
            CoreGraphInputs(
                tables=({"schema": "dbo", "table": "proc_packs", "approx_rows": 5},),
                guiitems=(
                    {"guiitem": 10, "name": "Legacy Form", "xmldata": "<DataRoot/>"},
                ),
            ),
            built_at=BUILT_AT,
        )
        legacy_snapshot = kg_model.build_snapshot_metadata(
            nodes,
            edges,
            built_at=BUILT_AT,
            source_hash=snapshot.source_hash,
            pillars=snapshot.pillars,
            schema_version=version,
        )
        db_path = tmp_path / f"legacy_{version}.sqlite"
        kg_sqlite.write_snapshot(db_path, legacy_snapshot, nodes, edges)

        conn = sqlite3.connect(str(db_path))
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "kg_report_fields" not in tables
        finally:
            conn.close()

        status = kg_sqlite.read_graph_status(db_path)
        assert status is not None
        assert status["schema_version"] == version
        assert status["report_field_count"] == 0

        found = kg_sqlite.search_graph(
            db_path, kg_query.parse_search_request(query="Legacy")
        )
        assert found is not None
        assert found["status"] == "ok"
        assert found["items"][0]["node_id"] == "form:10"
        assert "matched_fields" not in found["items"][0]


def test_demo_graph_exposes_report_fields_in_memory_and_never_falls_back_live(
    tmp_path, monkeypatch
):
    from innova_reader.server import _Unconfigured, build_server

    async def invoke(mcp, tool_name, arguments):
        result = await mcp.call_tool(tool_name, arguments)
        return json.loads(result.content[0].text)

    import asyncio

    # Demo mode: ignores INNOVA_GRAPH_DB and matches synthetic report fields.
    missing = tmp_path / "should_not_exist.sqlite"
    monkeypatch.setenv("INNOVA_GRAPH_DB", str(missing))
    demo_mcp = build_server(demo.DemoCatalog())

    status = asyncio.run(invoke(demo_mcp, "innova_graph_status", {}))
    assert status["status"] == "ok"
    assert status["demo"] is True
    assert status["schema_version"] == "1.2.0"
    assert status["report_field_count"] > 0
    assert not missing.exists()

    for query in ("piezas planta", "PiezasPlanta", "KilosRW"):
        result = asyncio.run(
            invoke(demo_mcp, "innova_graph_search", {"query": query})
        )
        assert result["status"] == "ok"
        assert result["demo"] is True
        form_hits = [
            item for item in result["items"] if item["node_id"] == "form:285"
        ]
        assert len(form_hits) == 1
        assert form_hits[0]["matched_fields"]

    pivot_hit = asyncio.run(
        invoke(demo_mcp, "innova_graph_search", {"query": "Peso Real"})
    )
    assert pivot_hit["status"] == "ok"
    assert any(item["node_id"] == "form:474" for item in pivot_hit["items"])
    assert not missing.exists()

    # Live unconfigured mode: NEVER falls back to demo graph.
    monkeypatch.delenv("INNOVA_GRAPH_DB", raising=False)
    live_mcp = build_server(_Unconfigured())
    live_res = asyncio.run(
        invoke(live_mcp, "innova_graph_search", {"query": "piezas planta"})
    )
    assert live_res["status"] == "source_unavailable"
    assert live_res["demo"] is False
    assert live_res["items"] == []


def test_kg_report_fields_suppress_comma_joins_and_bracketed_deny_filters():
    comma_xml = _report_xml(
        "SELECT e.FullName AS EmployeeName, e.Salary "
        "FROM dbo.proc_packs p WITH (NOLOCK), dbo.base_employees e"
    )
    filter_xml = _report_xml(
        "SELECT p.pack AS PackId FROM dbo.proc_packs AS p",
        filters=(("emp", "[dbo].[base_employees]", "salary"),),
    )
    snapshot, _nodes, _edges = kg_build.build_core_graph(
        CoreGraphInputs(
            tables=(
                {"schema": "dbo", "table": "proc_packs", "approx_rows": 10},
                {"schema": "dbo", "table": "base_employees", "approx_rows": 10},
            ),
            guiitems=(
                {"guiitem": 801, "name": "Comma Deny", "xmldata": comma_xml},
                {"guiitem": 802, "name": "Filter Deny", "xmldata": filter_xml},
            ),
        ),
        built_at=BUILT_AT,
    )

    form_801_fields = [
        f for f in snapshot.report_fields if f.form_node_id == "form:801"
    ]
    assert form_801_fields == []

    form_802_fields = [
        f for f in snapshot.report_fields if f.form_node_id == "form:802"
    ]
    assert [f.field_name for f in form_802_fields] == ["PackId"]
    assert all(f.source != "report_filter" for f in form_802_fields)


def test_sqlite_like_fallback_enforces_token_boundaries_for_report_fields(
    tmp_path,
):
    xml = _report_xml(
        "SELECT r.Kilos_Calibrado, r.PiezasPlanta FROM dbo.proc_lots AS r"
    )
    snapshot, nodes, edges = kg_build.build_core_graph(
        CoreGraphInputs(
            tables=({"schema": "dbo", "table": "proc_lots", "approx_rows": 10},),
            guiitems=(
                {"guiitem": 285, "name": "Reporte Cosecha", "xmldata": xml},
            ),
        ),
        built_at=BUILT_AT,
    )
    db_path = tmp_path / "fallback_parity.sqlite"
    kg_sqlite.write_snapshot(db_path, snapshot, nodes, edges)

    # Force real non-FTS5 LIKE fallback path by dropping the FTS table.
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DROP TABLE kg_report_fields_fts")
        conn.commit()
    finally:
        conn.close()

    partial = kg_sqlite.search_graph(
        db_path, kg_query.parse_search_request(query="cali")
    )
    assert partial is not None
    assert partial["items"] == []

    exact = kg_sqlite.search_graph(
        db_path, kg_query.parse_search_request(query="calibrado")
    )
    assert exact is not None
    assert [item["node_id"] for item in exact["items"]] == ["form:285"]
    assert exact["items"][0]["matched_fields"][0]["name"] == "Kilos_Calibrado"
