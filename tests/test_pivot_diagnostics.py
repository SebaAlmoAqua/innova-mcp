import hashlib
import html
import json
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from innova_reader import adapter, pivot_diagnostics
from innova_reader.adapter import CatalogUnavailable
from innova_reader.catalog import Node
from innova_reader.demo import DemoCatalog
from innova_reader.incidents import SourceUnavailable
from innova_reader.pivot_diagnostics import (
    REPORT_REVEAL_SOURCE_ENV,
    SYSTEM_LOG_CATEGORIES,
    SYSTEM_LOG_TYPES,
    SYSTEM_LOGS_ENV,
    PivotDiagnosticsQueryError,
    SystemLogRecord,
    classify_system_log_errors,
    inspect_pivot_report,
    parse_system_log_errors_request,
    report_source_reveal_allowed,
    sanitize_application_name,
    system_logs_allowed,
)

TZ = timezone(timedelta(hours=-3))
START = "2026-12-15T10:30:00-03:00"
END = "2026-12-15T10:50:00-03:00"
RAW_SQL = (
    "  SELECT l.code, r.peso FROM dbo.synthetic_lots AS l"
    " JOIN dbo.synthetic_rows AS r ON r.lot = l.lot"
    " -- RAW_SQL_SENTINEL_123\n"
)
HOST_SENTINEL = "WORKSTATION-SENTINEL-01"


def _script_block(name, active, script):
    script_xml = html.escape(script, quote=False)
    return (
        f"<{name}><IsActive>{'true' if active else 'false'}</IsActive>"
        f"<Script>{script_xml}</Script></{name}>"
    )


def _layout_property(item):
    tag = item.get("item_name", "Item1")
    parts = [
        f'<property name="Name">{html.escape(item.get("name", "field"))}</property>',
        f'<property name="FieldName">{html.escape(item["field_name"])}</property>',
    ]
    if item.get("caption") is not None:
        parts.append(
            f'<property name="Caption">{html.escape(item["caption"])}</property>'
        )
    if item.get("area") is not None:
        parts.append(
            f'<property name="Area">{html.escape(item["area"])}</property>'
        )
    if item.get("area_index") is not None:
        parts.append(
            f'<property name="AreaIndex">{item["area_index"]}</property>'
        )
    if item.get("visible") is not None:
        text = "true" if item["visible"] else "false"
        parts.append(f'<property name="Visible">{text}</property>')
    if item.get("summary_type") is not None:
        parts.append(
            f'<property name="SummaryType">{html.escape(item["summary_type"])}</property>'
        )
    if item.get("format_string") is not None or item.get("format_type") is not None:
        inner = []
        if item.get("format_string") is not None:
            inner.append(
                '<property name="FormatString">'
                f'{html.escape(item["format_string"])}</property>'
            )
        if item.get("format_type") is not None:
            inner.append(
                '<property name="FormatType">'
                f'{html.escape(item["format_type"])}</property>'
            )
        parts.append(
            f'<property name="CellFormat">{"".join(inner)}</property>'
        )
    return f'<property name="{tag}">{"".join(parts)}</property>'


def _grid_column_xml(column):
    parts = []
    simple = (
        ("PivotGridColumnName", "column_name"),
        ("SummaryType", "summary_type"),
        ("SummaryDisplayType", "summary_display_type"),
        ("CellFormatFormatString", "format_string"),
        ("CellFormatFormatType", "format_type"),
        ("AllowedAreas", "allowed_areas"),
        ("TotalsVisibility", "totals_visibility"),
    )
    for tag, key in simple:
        if key in column:
            parts.append(
                f"<{tag}>{html.escape(str(column[key]), quote=False)}</{tag}>"
            )
    for key, tag in (
        ("running_total", "RunningTotal"),
        ("show_values", "ShowValues"),
        ("show_totals", "ShowTotals"),
        ("show_grand_total", "ShowGrandTotal"),
        ("show_custom_totals", "ShowCustomTotals"),
    ):
        if key in column and column[key] is not None:
            parts.append(
                f"<{tag}>{'true' if column[key] else 'false'}</{tag}>"
            )
    yield_cfg = column.get("yield_calculations")
    if yield_cfg is not None:
        mapping = (
            ("total_yield_column", "TotalYieldColumn"),
            ("divider_column", "DividerColumn"),
            ("multiplication_factor", "MultiplicationFactor"),
            ("addition_constant", "AdditionConstant"),
            ("summarize_divider", "SummarizeDivider"),
            ("summarize_yield", "SummarizeYield"),
        )
        yield_parts = []
        for key, tag in mapping:
            if key in yield_cfg and yield_cfg[key] is not None:
                value = yield_cfg[key]
                if isinstance(value, bool):
                    value = "true" if value else "false"
                yield_parts.append(
                    f"<{tag}>{html.escape(str(value), quote=False)}</{tag}>"
                )
        parts.append(
            f"<YieldColumnCalculations>{''.join(yield_parts)}"
            "</YieldColumnCalculations>"
        )
    if any(
        key in column
        for key in (
            "cell_script",
            "cell_active",
            "totals_script",
            "totals_active",
        )
    ):
        parts.append(
            "<ScriptSetup>"
            + _script_block(
                "CellCalculation",
                bool(column.get("cell_active", False)),
                column.get("cell_script", ""),
            )
            + _script_block(
                "TotalsCalculation",
                bool(column.get("totals_active", False)),
                column.get("totals_script", ""),
            )
            + "</ScriptSetup>"
        )
    return f"<PivotGridFieldSetup>{''.join(parts)}</PivotGridFieldSetup>"


def build_payload(
    *,
    sql=RAW_SQL,
    layout=None,
    grid_columns=None,
    filters=(("lot", "l", "code"),),
):
    if layout is None:
        layout = [
            {
                "item_name": "Item1",
                "name": "fieldLot",
                "field_name": "lot_code",
                "area": "DataArea",
                "area_index": 0,
            }
        ]
    if grid_columns is None:
        grid_columns = [
            {
                "column_name": "lot_code",
                "summary_type": "Sum",
                "yield_calculations": {
                    "total_yield_column": "peso_base",
                    "divider_column": "peso_premium",
                    "multiplication_factor": 100,
                    "addition_constant": 0,
                    "summarize_divider": True,
                    "summarize_yield": False,
                },
                "cell_active": True,
                "cell_script": "e.DisplayText = str(e.Value)",
                "totals_active": True,
                "totals_script": "e.DisplayText = 0",
            }
        ]
    properties = "".join(_layout_property(item) for item in layout)
    serializer = (
        '<XtraSerializer version="1.0"><property name="Root">'
        f"{properties}</property></XtraSerializer>"
    )
    sql_xml = (
        f"<Sql>{html.escape(sql, quote=False)}</Sql>"
        if sql is not None
        else ""
    )
    filters_xml = "".join(
        "<Mp5PivotGridGridFilter>"
        f"<ParamName>{html.escape(param)}</ParamName>"
        f"<TableName>{html.escape(table)}</TableName>"
        f"<ColumnName>{html.escape(column)}</ColumnName>"
        "</Mp5PivotGridGridFilter>"
        for param, table, column in filters
    )
    if sql_xml:
        sql_xml = f"<Setup>{sql_xml}</Setup>"
    columns_xml = (
        "<GridColumns>"
        + "".join(_grid_column_xml(column) for column in grid_columns)
        + "</GridColumns>"
    )
    return (
        "<DataRoot>"
        "<Setup>"
        f"{sql_xml}{filters_xml}"
        "<GridLayout><GridLayout>"
        f"{html.escape(serializer, quote=False)}"
        "</GridLayout></GridLayout>"
        "</Setup>"
        f"{columns_xml}"
        "</DataRoot>"
    )


def _node(
    guinode=10,
    *,
    guiitem=474,
    parent=None,
    active=True,
    sequence=10,
    name=None,
    code="TFrmPivotReport",
    xmldata=None,
):
    return Node(
        guinode,
        parent,
        7,
        sequence,
        active,
        name or f"Form {guinode}",
        guiitem,
        code,
        xmldata,
    )


def _json_no_sentinels(payload, *sentinels):
    blob = json.dumps(payload)
    for sentinel in sentinels:
        assert sentinel not in blob


# --- domain constants and env gates -------------------------------------


def test_domain_constants_and_env_gates():
    assert REPORT_REVEAL_SOURCE_ENV == "INNOVA_REPORT_REVEAL_SOURCE"
    assert SYSTEM_LOGS_ENV == "INNOVA_SYSTEM_LOGS"
    assert SYSTEM_LOG_CATEGORIES == (
        "all",
        "pivot_script",
        "ws_export",
        "query",
        "ui_criteria",
        "ui_plugin",
        "server_internal",
        "scale_script",
        "other",
    )
    assert SYSTEM_LOG_TYPES == ("all", "error", "warning", "info")
    assert report_source_reveal_allowed({}) is False
    assert system_logs_allowed({}) is False
    for value in ("1", "true", "TRUE", " yes ", "on", "On"):
        assert report_source_reveal_allowed(
            {REPORT_REVEAL_SOURCE_ENV: value}
        ) is True
        assert system_logs_allowed({SYSTEM_LOGS_ENV: value}) is True
    for value in ("0", "false", "", " off", "no", "enabled"):
        assert report_source_reveal_allowed(
            {REPORT_REVEAL_SOURCE_ENV: value}
        ) is False
        assert system_logs_allowed({SYSTEM_LOGS_ENV: value}) is False


# --- inspect_pivot_report -----------------------------------------------


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"guiitem": True}, "invalid_guiitem"),
        ({"guiitem": 0}, "invalid_guiitem"),
        ({"guiitem": -5}, "invalid_guiitem"),
        ({"guiitem": 2_147_483_648}, "invalid_guiitem"),
        ({"guiitem": 474, "include_source": "yes"}, "invalid_request"),
        ({"guiitem": 474, "reveal_source": 1}, "invalid_request"),
    ],
)
def test_inspect_validates_arguments(arguments, code):
    with pytest.raises(pivot_diagnostics.PivotDiagnosticsError) as exc:
        inspect_pivot_report(
            [_node(xmldata=build_payload())], **arguments
        )
    assert exc.value.code == code


def test_inspect_not_found_has_no_nodes():
    with pytest.raises(pivot_diagnostics.PivotDiagnosticsError) as exc:
        inspect_pivot_report(
            [_node(guinode=20, guiitem=999, xmldata=build_payload())],
            guiitem=474,
        )
    assert exc.value.code == "not_found"


def test_inspect_shared_and_unshared_menu_paths():
    payload = build_payload()
    root = _node(guinode=1, guiitem=None, name="Informes", xmldata=None)
    report_folder = _node(
        guinode=2, guiitem=None, parent=1, name="Reportes", xmldata=None
    )
    first = _node(
        guinode=10,
        parent=2,
        name="Pivot Uno",
        xmldata=payload,
    )
    second = _node(
        guinode=11,
        parent=2,
        name="Pivot Dos",
        code="TFrmPivotOther",
        xmldata=payload,
    )

    solo = inspect_pivot_report(
        [first], guiitem=474, include_source=False, reveal_source=False
    )
    assert solo["status"] == "ok"
    assert solo["shared"] is False
    assert solo["menu_paths"] == [
        {
            "guinode": 10,
            "code": "TFrmPivotReport",
            "name": "Pivot Uno",
            "path": ["Pivot Uno"],
        }
    ]

    shared = inspect_pivot_report(
        [root, report_folder, first, second],
        guiitem=474,
        include_source=False,
        reveal_source=False,
    )
    assert shared["shared"] is True
    assert shared["menu_paths"] == [
        {
            "guinode": 10,
            "code": "TFrmPivotReport",
            "name": "Pivot Uno",
            "path": ["Informes", "Reportes", "Pivot Uno"],
        },
        {
            "guinode": 11,
            "code": "TFrmPivotOther",
            "name": "Pivot Dos",
            "path": ["Informes", "Reportes", "Pivot Dos"],
        },
    ]
    assert any(
        finding["code"] == "shared_guiitem"
        for finding in shared["findings"]
    )


def test_inspect_extracts_sql_layout_grid_columns_without_source():
    payload = build_payload(
        layout=[
            {
                "item_name": "Item1",
                "name": "fieldLot",
                "field_name": "lot_code",
                "caption": "Lote",
                "area": "DataArea",
                "area_index": 0,
                "visible": True,
                "summary_type": "Count",
                "format_string": "n2",
                "format_type": "Numeric",
            },
            {
                "item_name": "Item2",
                "name": "fieldPeso",
                "field_name": "peso",
                "area": None,
                "area_index": 1,
                "visible": False,
            },
        ],
        grid_columns=[
            {
                "column_name": "lot_code",
                "summary_type": "Sum",
                "summary_display_type": "Text",
                "format_string": "n2",
                "format_type": "Numeric",
                "show_values": True,
                "show_totals": True,
                "show_grand_total": False,
                "show_custom_totals": True,
                "running_total": False,
                "totals_visibility": "All",
                "allowed_areas": "DataArea",
                "yield_calculations": {
                    "total_yield_column": "peso_base",
                    "divider_column": "peso_premium",
                    "multiplication_factor": 100,
                    "addition_constant": 0,
                    "summarize_divider": True,
                    "summarize_yield": False,
                },
                "cell_active": True,
                "cell_script": "e.DisplayText = str(e.Value)",
                "totals_active": True,
                "totals_script": "e.DisplayText = 0",
            }
        ],
    )
    result = inspect_pivot_report(
        [_node(xmldata=payload)],
        guiitem=474,
        include_source=False,
        reveal_source=False,
    )

    assert result["status"] == "ok"
    assert result["guiitem"] == 474
    assert result["source_revealed"] is False
    assert "source_redacted" not in result
    assert result["sql_detected"] is True
    assert result["sql_length"] == len(RAW_SQL)
    assert result["sql_sha256"] == hashlib.sha256(
        RAW_SQL.encode("utf-8")
    ).hexdigest()
    assert result["tables"] == ["dbo.synthetic_lots", "dbo.synthetic_rows"]
    assert result["filters"] == ["lot:l.code"]
    assert result["sql"]["sql_detected"] is True
    assert result["sql"]["source_revealed"] is False
    assert "sql_text" not in result
    assert "sql_text" not in result["sql"]

    fields = {item["field_name"]: item for item in result["layout_fields"]}
    assert fields["lot_code"] == {
        "item_name": "Item1",
        "name": "fieldLot",
        "field_name": "lot_code",
        "caption": "Lote",
        "area": "DataArea",
        "area_explicit": True,
        "area_index": 0,
        "visible": True,
        "summary_type": "Count",
        "format_string": "n2",
        "format_type": "Numeric",
    }
    assert fields["peso"]["area"] == "FilterArea"
    assert fields["peso"]["area_explicit"] is False
    assert fields["peso"]["visible"] is False

    column = result["grid_columns"][0]
    assert column["column_name"] == "lot_code"
    assert column["summary_type"] == "Sum"
    assert column["summary_display_type"] == "Text"
    assert column["format_string"] == "n2"
    assert column["format_type"] == "Numeric"
    assert column["show_values"] is True
    assert column["show_totals"] is True
    assert column["show_grand_total"] is False
    assert column["show_custom_totals"] is True
    assert column["running_total"] is False
    assert column["totals_visibility"] == "All"
    assert column["allowed_areas"] == "DataArea"
    assert column["yield_calculations"] == {
        "total_yield_column": "peso_base",
        "divider_column": "peso_premium",
        "multiplication_factor": 100,
        "addition_constant": 0,
        "summarize_divider": True,
        "summarize_yield": False,
        "configured": True,
    }
    cell = column["cell_calculation"]
    totals = column["totals_calculation"]
    assert cell["is_active"] is True
    assert cell["has_script"] is True
    assert cell["script_length"] == len("e.DisplayText = str(e.Value)")
    assert cell["script_sha256"] == hashlib.sha256(
        b"e.DisplayText = str(e.Value)"
    ).hexdigest()
    assert "script_text" not in cell
    assert totals["is_active"] is True
    assert "script_text" not in totals
    _json_no_sentinels(result, "RAW_SQL_SENTINEL_123", "e.DisplayText = 0")


def test_inspect_source_reveal_gating_and_redaction_metadata():
    payload = build_payload()
    node = _node(xmldata=payload)

    requested_only = inspect_pivot_report(
        [node], guiitem=474, include_source=True, reveal_source=False
    )
    assert requested_only["source_revealed"] is False
    assert requested_only["source_redacted"] is True
    assert requested_only["source_reveal_env"] == "INNOVA_REPORT_REVEAL_SOURCE"
    assert "sql_text" not in requested_only
    assert "script_text" not in requested_only["grid_columns"][0][
        "totals_calculation"
    ]
    _json_no_sentinels(
        requested_only, "RAW_SQL_SENTINEL_123", "e.DisplayText = 0"
    )

    reveal_only = inspect_pivot_report(
        [node], guiitem=474, include_source=False, reveal_source=True
    )
    assert reveal_only["source_revealed"] is False
    assert "sql_text" not in reveal_only
    _json_no_sentinels(reveal_only, "RAW_SQL_SENTINEL_123", "e.DisplayText = 0")

    revealed = inspect_pivot_report(
        [node], guiitem=474, include_source=True, reveal_source=True
    )
    assert revealed["source_revealed"] is True
    assert revealed["sql_text"] == RAW_SQL
    totals = revealed["grid_columns"][0]["totals_calculation"]
    assert totals["script_text"] == "e.DisplayText = 0"
    cell = revealed["grid_columns"][0]["cell_calculation"]
    assert cell["script_text"] == "e.DisplayText = str(e.Value)"


def test_inspect_detects_all_static_findings_without_leaking_scripts():
    payload = build_payload(
        layout=[
            {
                "item_name": "Item1",
                "name": "fieldData",
                "field_name": "data_only",
                "area": "DataArea",
                "area_index": 0,
            },
            {
                "item_name": "Item2",
                "name": "fieldFiltered",
                "field_name": "filtered_col",
                "area": None,
                "area_index": 0,
            },
        ],
        grid_columns=[
            {
                "column_name": "filtered_col",
                "summary_type": "Sum",
                "cell_active": True,
                "cell_script": "e.CustomValue = 1",
                "totals_active": True,
                "totals_script": "e.DisplayText = 0",
            },
            {
                "column_name": "missing_layout",
                "summary_type": "Sum",
                "cell_active": True,
                "cell_script": "   ",
                "totals_active": False,
                "totals_script": "",
            },
        ],
    )
    nodes = [
        _node(guinode=10, xmldata=payload),
        _node(guinode=11, xmldata=payload),
        _node(guinode=12, guiitem=474, xmldata=None),
    ]
    # Only same guiitem nodes are considered; node 12 adds an empty payload
    # but the report payload from node 10/11 is used.
    result = inspect_pivot_report(
        nodes, guiitem=474, include_source=False, reveal_source=False
    )
    codes = [finding["code"] for finding in result["findings"]]
    for expected in (
        "shared_guiitem",
        "totals_script_uses_display_text",
        "cell_script_uses_custom_value",
        "active_script_empty",
        "grid_column_missing_from_layout",
        "grid_column_in_filter_area",
        "data_field_missing_grid_column",
    ):
        assert expected in codes
    for finding in result["findings"]:
        assert set(finding) == {"code", "severity", "field", "detail"}
        assert isinstance(finding["detail"], str) and finding["detail"]
    _json_no_sentinels(
        result, "e.DisplayText = 0", "e.CustomValue = 1", "RAW_SQL_SENTINEL_123"
    )


def test_inspect_reports_empty_guiitem_when_layout_and_grid_columns_absent():
    payload = (
        "<DataRoot><Setup><Sql>"
        + html.escape("SELECT RAW_EMPTY_SENTINEL FROM dbo.t", quote=False)
        + "</Sql></Setup></DataRoot>"
    )
    result = inspect_pivot_report(
        [_node(xmldata=payload)], guiitem=474
    )
    assert result["status"] == "ok"
    assert any(
        finding["code"] == "empty_guiitem" for finding in result["findings"]
    )
    assert result["layout_fields"] == []
    assert result["grid_columns"] == []
    _json_no_sentinels(result, "RAW_EMPTY_SENTINEL")

    missing = inspect_pivot_report([_node(xmldata=None)], guiitem=474)
    assert any(
        finding["code"] == "empty_guiitem" for finding in missing["findings"]
    )


@pytest.mark.parametrize(
    "payload",
    [
        "<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]>"
        "<DataRoot>&xxe;RAW_DTD_SENTINEL</DataRoot>",
        "<DataRoot><!ENTITY RAW_ENTITY_SENTINEL 'x'></DataRoot>",
    ],
)
def test_inspect_rejects_dtd_entity_with_invalid_xml_without_leaking(payload):
    result = inspect_pivot_report(
        [_node(xmldata=payload)],
        guiitem=474,
        include_source=True,
        reveal_source=True,
    )
    assert result["status"] == "invalid_xml"
    _json_no_sentinels(
        result, "RAW_DTD_SENTINEL", "RAW_ENTITY_SENTINEL", "file:///etc/passwd"
    )


def test_inspect_rejects_malformed_xml_as_invalid_xml_without_leaking():
    payload = "<DataRoot><Setup>RAW_MALFORMED_SENTINEL"
    result = inspect_pivot_report([_node(xmldata=payload)], guiitem=474)
    assert result["status"] == "invalid_xml"
    _json_no_sentinels(result, "RAW_MALFORMED_SENTINEL")


# --- system log request parsing ----------------------------------------


@pytest.mark.parametrize(
    "start, end",
    [
        ("2026-12-15T10:30:00", END),
        ("2026-12-15T10:30:00Z", END),
        ("2026-12-15T10:30:00+00:00", END),
        (START, "2026-12-15T10:50:00"),
        (START, ""),
        (None, END),
        (START, 123),
    ],
)
def test_parse_system_log_request_rejects_invalid_datetimes(start, end):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(start, end)
    assert exc.value.code == "invalid_datetime"


@pytest.mark.parametrize(
    "start, end",
    [
        (END, START),
        (START, START),
        ("2026-12-15T10:00:00-03:00", "2026-12-15T16:00:01-03:00"),
    ],
)
def test_parse_system_log_request_rejects_invalid_windows(start, end):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(start, end)
    assert exc.value.code == "invalid_window"


@pytest.mark.parametrize("value", [0, -1, 101, True, False, "10", 1.5])
def test_parse_system_log_request_rejects_invalid_max_rows(value):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(START, END, max_rows=value)
    assert exc.value.code == "invalid_limit"


@pytest.mark.parametrize("value", ["bogus", "PIVOT_SCRIPT", "", None])
def test_parse_system_log_request_rejects_invalid_category(value):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(START, END, category=value)
    assert exc.value.code == "invalid_category"


@pytest.mark.parametrize("value", ["bogus", "ERROR", "", None, 3])
def test_parse_system_log_request_rejects_invalid_logtype(value):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(START, END, logtype=value)
    assert exc.value.code == "invalid_logtype"


@pytest.mark.parametrize("value", ["", "   ", "x" * 121, 12, ["a"]])
def test_parse_system_log_request_rejects_invalid_obj_contains(value):
    with pytest.raises(PivotDiagnosticsQueryError) as exc:
        parse_system_log_errors_request(START, END, obj_contains=value)
    assert exc.value.code == "invalid_obj_contains"


def test_parse_system_log_request_accepts_boundaries():
    request = parse_system_log_errors_request(
        START,
        END,
        category="pivot_script",
        logtype="error",
        obj_contains="  CustomSummary  ",
        max_rows=100,
    )
    assert request.start == datetime(2026, 12, 15, 10, 30, tzinfo=TZ)
    assert request.end == datetime(2026, 12, 15, 10, 50, tzinfo=TZ)
    assert request.category == "pivot_script"
    assert request.logtype == "error"
    assert request.obj_contains == "CustomSummary"
    assert request.max_rows == 100

    six_hours = parse_system_log_errors_request(
        "2026-12-15T08:00:00-03:00",
        "2026-12-15T14:00:00-03:00",
        max_rows=1,
    )
    assert six_hours.end - six_hours.start == timedelta(hours=6)


# --- application sanitization and log classification --------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("HOST01-WinUI/0 5.9.4.0", "WinUI 5.9.4.0"),
        (
            "HOST01-WsExportHandlerApplication/42 1.0",
            "WsExportHandlerApplication 1.0",
        ),
        (f"{HOST_SENTINEL}-WinUI/0 5.9.4.0", "WinUI 5.9.4.0"),
        ("WinUI/0 5.9.4.0", "WinUI 5.9.4.0"),
        ("Innova", "Innova"),
        ("HOST01-Innova/7", "Innova"),
    ],
)
def test_sanitize_application_name_strips_hostname_and_instance(raw, expected):
    assert sanitize_application_name(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Line-Controller 5.9.4.0", "Line-Controller 5.9.4.0"),
        ("My-App", "My-App"),
        ("HOST01-WinUI/0", "WinUI"),
        ("PLANT-PC-01-WinUI", "WinUI"),
    ],
)
def test_sanitize_application_name_preserves_normal_hyphenated_names(raw, expected):
    assert sanitize_application_name(raw) == expected


def test_sanitize_application_name_is_bounded_and_drops_unsafe_text():
    raw = f"{HOST_SENTINEL}-" + "A" * 300 + "/1 2.0"
    sanitized = sanitize_application_name(raw)
    assert sanitized is not None
    assert len(sanitized) <= 80
    assert HOST_SENTINEL not in sanitized
    assert sanitize_application_name("bad/app/../../etc 1.0") is not None
    assert "/" not in sanitize_application_name("bad/app/../../etc 1.0")


def _record(
    log_id,
    *,
    minute=36,
    second=0,
    logtype=3,
    application="HOST01-WinUI/0 5.9.4.0",
    obj=None,
    message=None,
    info=None,
    time=None,
):
    return SystemLogRecord(
        log_id=log_id,
        time=time or datetime(2026, 12, 15, 10, minute, second, tzinfo=TZ),
        logtype=logtype,
        application=application,
        obj=obj,
        message=message,
        info=info,
    )


def test_classify_all_real_innova_families_and_redacts_raw_text():
    raw_sentinel = "RAW_LOG_SENTINEL_9981"
    records = [
        _record(
            1,
            obj=(
                "Marel.Mp5.Base.UI.Windows.StandardReport.Pivot.Scripting."
                "CustomSummaryExecuter"
            ),
            message=f"Failed executing operation set, result is ScriptingError {raw_sentinel}",
            info=(
                "Exception type is System.MissingMemberException:"
                " 'PivotGridCustomSummaryEventArgs' object has no attribute"
                f" 'DisplayText' {raw_sentinel}"
            ),
        ),
        _record(
            2,
            obj="Marel.Mp5.Base.UI.Windows.StandardReport.Pivot.Scripting.Runner",
            message=f"Failed executing operation set, result is ScriptingError {raw_sentinel}",
            info=f"KeyError: 'missing_column' {raw_sentinel}",
        ),
        _record(
            3,
            obj="Marel.Mp5.Integration.ExportToWebServiceHandler",
            message=(
                "WebException occurred while posting staging record to web"
                f" service. Staging Record Id: 4821 {raw_sentinel}"
            ),
            info=f"System.Net.WebException: The remote server returned {raw_sentinel}",
        ),
        _record(
            4,
            obj="Marel.Mp5.Data.QueryThread",
            message=f"Query exception while running report {raw_sentinel}",
            info=f"System.Data.SqlClient.SqlException {raw_sentinel}",
        ),
        _record(
            5,
            obj="Marel.Mp5.Base.UI.CriteriaHandler",
            message=f"Form is trying to use a missing criteria {raw_sentinel}",
            info=f"System.ArgumentException {raw_sentinel}",
        ),
        _record(
            6,
            obj="Marel.Mp5.Base.UI.GridControl",
            message=f"Unable to load one or more of the requested types {raw_sentinel}",
            info=(
                "System.Reflection.ReflectionTypeLoadException: Retrieve the"
                f" LoaderExceptions property {raw_sentinel}"
            ),
        ),
        _record(
            7,
            obj="Marel.Mp5.Base.Data.ExtDataSet",
            message=(
                "Server encountered an internal error. For more information,"
                f" turn off customErrors {raw_sentinel}"
            ),
            info=f"System.Exception {raw_sentinel}",
        ),
        _record(
            8,
            logtype=3,
            obj="Marel.Mp5.OptiPack.Services.Stations.M2200TerminalController.1",
            message=f"Failed executing operation set, result is ScriptingError {raw_sentinel}",
            info=f"System.Exception {raw_sentinel}",
        ),
    ]
    request = parse_system_log_errors_request(START, END, max_rows=50)
    result = classify_system_log_errors(records, request)

    assert result["status"] == "ok"
    assert result["event_count"] == 8
    assert result["truncated"] is False
    by_id = {event["log_id"]: event for event in result["events"]}
    assert by_id[1]["error_code"] == "pivot_totals_missing_display_text"
    assert by_id[1]["category"] == "pivot_script"
    assert by_id[1]["severity"] == "error"
    assert by_id[1]["application_name"] == "WinUI 5.9.4.0"
    assert by_id[1]["obj_component"] == "CustomSummaryExecuter"
    assert by_id[1]["exception_type"] == "System.MissingMemberException"
    assert by_id[1]["event_args_type"] == "PivotGridCustomSummaryEventArgs"
    assert by_id[1]["missing_attribute"] == "DisplayText"
    assert by_id[1]["staging_record_id"] is None
    assert by_id[1]["remediation_hint"]

    assert by_id[2]["error_code"] == "pivot_script_exception"
    assert by_id[2]["category"] == "pivot_script"
    assert by_id[3]["error_code"] == "ws_export_web_exception"
    assert by_id[3]["category"] == "ws_export"
    assert by_id[3]["staging_record_id"] == 4821
    assert by_id[3]["exception_type"] == "System.Net.WebException"
    assert by_id[4]["error_code"] == "query_execution_exception"
    assert by_id[4]["category"] == "query"
    assert by_id[5]["error_code"] == "ui_missing_criteria"
    assert by_id[5]["category"] == "ui_criteria"
    assert by_id[6]["error_code"] == "ui_assembly_loader_exception"
    assert by_id[6]["category"] == "ui_plugin"
    assert by_id[7]["error_code"] == "server_internal_error"
    assert by_id[7]["category"] == "server_internal"
    assert by_id[8]["error_code"] == "scale_scripting_error"
    assert by_id[8]["category"] == "scale_script"

    for event in result["events"]:
        assert set(event) == {
            "log_id",
            "time",
            "logtype",
            "severity",
            "category",
            "error_code",
            "application_name",
            "obj_component",
            "exception_type",
            "event_args_type",
            "missing_attribute",
            "staging_record_id",
            "remediation_hint",
        }
        assert event["time"].endswith("-03:00")
        assert event["application_name"] == "WinUI 5.9.4.0"
    _json_no_sentinels(result, raw_sentinel, HOST_SENTINEL, "HOST01")
    assert result["summary_by_error_code"] == {
        "pivot_script_exception": 1,
        "pivot_totals_missing_display_text": 1,
        "query_execution_exception": 1,
        "scale_scripting_error": 1,
        "server_internal_error": 1,
        "ui_assembly_loader_exception": 1,
        "ui_missing_criteria": 1,
        "ws_export_web_exception": 1,
    }
    assert result["summary_by_category"] == {
        "pivot_script": 2,
        "query": 1,
        "scale_script": 1,
        "server_internal": 1,
        "ui_criteria": 1,
        "ui_plugin": 1,
        "ws_export": 1,
    }


def test_classify_pivot_missing_member_and_generic_levels():
    records = [
        _record(
            1,
            obj="Marel.Mp5.Base.UI.Windows.StandardReport.Pivot.Scripting.Runner",
            message="Script failure",
            info="'PivotGridCustomSummaryEventArgs' object has no attribute 'MissingThing'",
        ),
        _record(
            2,
            logtype=2,
            application="HOST01-WinUI/0 5.9.4.0",
            obj="Marel.Mp5.Other",
            message="Generic warning text RAW",
            info="",
        ),
        _record(
            3,
            logtype=1,
            application="HOST01-WinUI/0 5.9.4.0",
            obj="Marel.Mp5.Other",
            message="Generic info text RAW",
            info="",
        ),
    ]
    request = parse_system_log_errors_request(START, END)
    result = classify_system_log_errors(records, request)
    events = {event["log_id"]: event for event in result["events"]}
    assert events[1]["error_code"] == "pivot_script_missing_member"
    assert events[1]["missing_attribute"] == "MissingThing"
    assert events[2]["error_code"] == "generic_warning"
    assert events[2]["category"] == "other"
    assert events[2]["severity"] == "warning"
    assert events[3]["error_code"] == "generic_info"
    assert events[3]["severity"] == "info"
    _json_no_sentinels(result, "Generic warning text", "Generic info text")


def test_classify_filters_window_category_logtype_obj_and_limit():
    records = [
        _record(
            10,
            minute=30,
            obj="Marel.Mp5.StandardReport.CustomSummaryExecuter",
            message="Pivot error",
            info="'PivotGridCustomSummaryEventArgs' object has no attribute 'DisplayText'",
        ),
        _record(
            11,
            minute=36,
            obj="Marel.Mp5.QueryThread",
            message="Query exception",
            info="System.Exception",
        ),
        _record(
            12,
            minute=40,
            logtype=2,
            obj="Marel.Mp5.QueryThread",
            message="Query exception warning",
            info="System.Exception",
        ),
        _record(
            13,
            minute=50,
            obj="Marel.Mp5.QueryThread",
            message="Query exception outside half-open end",
            info="System.Exception",
        ),
        _record(
            14,
            minute=45,
            obj="Marel.Mp5.StandardReport.CustomSummaryExecuter",
            message="Pivot error 2",
            info="'PivotGridCustomSummaryEventArgs' object has no attribute 'DisplayText'",
        ),
    ]
    all_request = parse_system_log_errors_request(START, END)
    result = classify_system_log_errors(records, all_request)
    assert [event["log_id"] for event in result["events"]] == [14, 12, 11, 10]
    assert result["status"] == "ok"

    category_request = parse_system_log_errors_request(
        START, END, category="pivot_script"
    )
    category_result = classify_system_log_errors(records, category_request)
    assert [event["log_id"] for event in category_result["events"]] == [14, 10]
    assert category_result["summary_by_category"] == {"pivot_script": 2}

    logtype_request = parse_system_log_errors_request(
        START, END, logtype="warning"
    )
    logtype_result = classify_system_log_errors(records, logtype_request)
    assert [event["log_id"] for event in logtype_result["events"]] == [12]

    obj_request = parse_system_log_errors_request(
        START, END, obj_contains="customsummary"
    )
    obj_result = classify_system_log_errors(records, obj_request)
    assert [event["log_id"] for event in obj_result["events"]] == [14, 10]

    limit_request = parse_system_log_errors_request(START, END, max_rows=2)
    limit_result = classify_system_log_errors(records, limit_request)
    assert [event["log_id"] for event in limit_result["events"]] == [14, 12]
    assert limit_result["truncated"] is True

    empty_request = parse_system_log_errors_request(
        START, END, obj_contains="does-not-exist"
    )
    empty_result = classify_system_log_errors(records, empty_request)
    assert empty_result["status"] == "no_matching_evidence"
    assert empty_result["events"] == []
    assert empty_result["summary_by_category"] == {}
    assert empty_result["summary_by_error_code"] == {}
    assert empty_result["truncated"] is False


def test_classify_handles_string_times_and_untrusted_application_and_obj():
    record = SystemLogRecord(
        log_id=1,
        time="2026-12-15T10:35:00-03:00",
        logtype=3,
        application="HOST01-WinUI/0 5.9.4.0",
        obj="C:\\private\\path WORKSTATION-SENTINEL-01",
        message="Query exception RAW_MSG_SENTINEL",
        info="System.Exception RAW_INFO_SENTINEL",
    )
    request = parse_system_log_errors_request(START, END)
    result = classify_system_log_errors([record], request)
    event = result["events"][0]
    assert event["time"] == "2026-12-15T10:35:00-03:00"
    assert event["obj_component"] == "unknown"
    assert event["application_name"] == "WinUI 5.9.4.0"
    assert event["category"] == "query"
    _json_no_sentinels(
        result, "RAW_MSG_SENTINEL", "RAW_INFO_SENTINEL", "HOST01", "WORKSTATION"
    )


# --- adapter: clustered PK bounds and safe fixed read -------------------


class FakeLogCursor:
    """In-memory cursor honoring the fixed allowlisted statements."""

    def __init__(self, rows=()):
        self.rows = sorted(rows, key=lambda row: row[0])
        self.executed = []
        self._last = []
        self.fetchmany_limits = []

    def execute(self, statement, params=None):
        params = list(params or [])
        self.executed.append((statement, params))
        rows = self.rows
        if statement.startswith("SELECT MIN(id), MAX(id) FROM "):
            if rows:
                self._last = [(rows[0][0], rows[-1][0])]
            else:
                self._last = [(None, None)]
            return
        if "WHERE id >= ? ORDER BY id ASC" in statement:
            mid = params[0]
            match = next((row for row in rows if row[0] >= mid), None)
            self._last = [match] if match is not None else []
            return
        if "WHERE id <= ? ORDER BY id DESC" in statement:
            mid = params[0]
            match = next(
                (row for row in reversed(rows) if row[0] <= mid), None
            )
            self._last = [match] if match is not None else []
            return
        if "SELECT TOP (?) id, regtime, logtype, application, obj, message, info" in statement:
            lo, hi = params[1], params[2]
            start, end = params[3], params[4]
            index = 5
            source_rows = [
                row
                for row in rows
                if lo <= row[0] <= hi and start <= row[1] < end
            ]
            if "AND logtype = ?" in statement:
                wanted = params[index]
                index += 1
                source_rows = [
                    row for row in source_rows if row[2] == wanted
                ]
            if "AND obj LIKE ?" in statement:
                pattern = params[index].strip("%")
                source_rows = [
                    row
                    for row in source_rows
                    if isinstance(row[4], str) and pattern.lower() in row[4].lower()
                ]
            # Final query is ordered by id DESC and capped by TOP (?).
            source_rows.sort(key=lambda row: row[0], reverse=True)
            self._last = source_rows[: params[0]]
            return
        self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchmany(self, size):
        self.fetchmany_limits.append(size)
        return self._last[:size]

    def fetchall(self):
        return list(self._last)


def _log_row(
    log_id,
    regtime,
    *,
    logtype=3,
    application="HOST01-WinUI/0 5.9.4.0",
    obj="Marel.Mp5.Data.QueryThread",
    message="Query exception",
    info="System.Exception",
):
    return (
        log_id,
        regtime,
        logtype,
        application,
        obj,
        message,
        info,
    )


def test_find_regtime_id_bounds_rejects_non_allowlisted_tables():
    cursor = FakeLogCursor()
    for table in (
        "dbo.base_guinodes",
        "dbo.base_log; DROP TABLE x",
        "",
        "base_log",
    ):
        with pytest.raises(ValueError):
            adapter.find_regtime_id_bounds(
                cursor,
                table,
                datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
                datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
            )
    assert cursor.executed == []


def test_find_regtime_id_bounds_binary_search_and_timezone_conversion():
    base = datetime(2026, 12, 15, 10, 0, 0)
    rows = [
        (1000 + index, base + timedelta(minutes=index))
        for index in range(60)
    ]
    cursor = FakeLogCursor(rows)
    start = datetime(2026, 12, 15, 10, 20, tzinfo=TZ)
    end = datetime(2026, 12, 15, 10, 40, tzinfo=TZ)

    bounds = adapter.find_regtime_id_bounds(
        cursor, "dbo.base_log", start, end, margin=5
    )

    assert bounds == (1015, 1044)
    first_statement, first_params = cursor.executed[0]
    assert first_statement == (
        "SELECT MIN(id), MAX(id) FROM dbo.base_log WITH (NOLOCK)"
    )
    assert first_params == []
    assert all("WITH (NOLOCK)" in statement for statement, _ in cursor.executed)
    # Binary search is bounded, not a linear scan.
    assert len(cursor.executed) < 40
    # Any datetime parameter is naive plant-local; bound probes use id ints.
    assert all(
        isinstance(param, int)
        or (isinstance(param, datetime) and param.tzinfo is None)
        for _, params in cursor.executed
        for param in params
    )


def test_find_regtime_id_bounds_returns_none_for_empty_or_outside():
    start = datetime(2026, 12, 15, 10, 20, tzinfo=TZ)
    end = datetime(2026, 12, 15, 10, 40, tzinfo=TZ)
    assert adapter.find_regtime_id_bounds(FakeLogCursor([]), "dbo.base_log", start, end) is None

    base = datetime(2026, 12, 15, 8, 0)
    earlier = [
        (1, base),
        (2, base + timedelta(minutes=1)),
    ]
    assert adapter.find_regtime_id_bounds(
        FakeLogCursor(earlier), "dbo.base_log", start, end
    ) is None

    later = [
        (1, datetime(2026, 12, 15, 12, 0)),
        (2, datetime(2026, 12, 15, 12, 1)),
    ]
    assert adapter.find_regtime_id_bounds(
        FakeLogCursor(later), "dbo.base_log", start, end
    ) is None


def test_find_regtime_id_bounds_supports_all_allowlisted_tables():
    base = datetime(2026, 12, 15, 10, 30)
    start = datetime(2026, 12, 15, 10, 0, tzinfo=TZ)
    end = datetime(2026, 12, 15, 11, 0, tzinfo=TZ)
    for table in (
        "dbo.base_log",
        "dbo.itgr_wsstaging",
        "dbo.itgr_importlogs",
        "dbo.itgr_exportlogs",
        "dbo.base_devicelog",
        "dbo.base_alarmevents",
    ):
        cursor = FakeLogCursor([(10, base), (20, base + timedelta(minutes=10))])
        assert adapter.find_regtime_id_bounds(cursor, table, start, end) is not None
        assert table in cursor.executed[0][0]


def _install_fake_log_pyodbc(monkeypatch, cursor, *, connect_error=None):
    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})
    calls = []

    class Connection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            return cursor

    def connect(connection_string, **kwargs):
        calls.append((connection_string, kwargs))
        if connect_error is not None:
            raise connect_error
        return Connection()

    module.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    return calls


def test_adapter_system_log_errors_requires_system_logs_opt_in(monkeypatch):
    monkeypatch.delenv("INNOVA_SYSTEM_LOGS", raising=False)
    cursor = FakeLogCursor()
    calls = _install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    assert source.system_log_errors_available() is False
    with pytest.raises(SourceUnavailable):
        source.system_log_errors(
            datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
            datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
            50,
        )
    assert calls == []
    assert cursor.executed == []


def test_adapter_system_log_errors_uses_bounds_and_fixed_safe_columns(monkeypatch):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    base = datetime(2026, 12, 15, 10, 30)
    rows = [
        _log_row(
            501,
            base + timedelta(minutes=6),
            application="HOST01-WinUI/0 5.9.4.0",
            obj="Marel.Mp5.Data.QueryThread",
            message="RAW_MESSAGE_SENTINEL",
            info="RAW_INFO_SENTINEL",
        ),
        _log_row(
            502,
            base + timedelta(minutes=10),
            logtype=2,
            obj="Marel.Mp5.Other",
        ),
        _log_row(
            503,
            base + timedelta(minutes=12),
            obj="Marel.Mp5.Other",
        ),
    ]
    cursor = FakeLogCursor(rows)
    calls = _install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    assert source.system_log_errors_available() is True

    records, truncated = source.system_log_errors(
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
        2,
        logtype="warning",
        obj_contains="Other",
    )

    assert truncated is False
    assert [record.log_id for record in records] == [502]
    assert records[0].application == "HOST01-WinUI/0 5.9.4.0"
    assert records[0].message is not None
    assert calls and calls[0][1].get("readonly") is True
    final_statement, final_params = next(
        (statement, params)
        for statement, params in cursor.executed
        if "SELECT TOP (?) id, regtime, logtype, application, obj, message, info"
        in statement
    )
    assert "FROM dbo.base_log WITH (NOLOCK)" in final_statement
    assert "id BETWEEN ? AND ?" in final_statement
    assert "regtime >= ? AND regtime < ?" in final_statement
    assert "logtype = ?" in final_statement
    assert "obj LIKE ?" in final_statement
    assert "ORDER BY id DESC" in final_statement
    assert "computer" not in final_statement.lower()
    assert "username" not in final_statement.lower()
    assert len(final_params) == 7
    assert all(
        isinstance(value, datetime) and value.tzinfo is None
        for value in final_params[3:5]
    )
    assert cursor.fetchmany_limits[-1] == min(max(2 * 4, 2 + 1), 500) + 1


def test_adapter_system_log_errors_returns_empty_without_final_query_when_no_bounds(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")
    cursor = FakeLogCursor([])
    _install_fake_log_pyodbc(monkeypatch, cursor)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=s")
    records, truncated = source.system_log_errors(
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
        50,
    )
    assert records == []
    assert truncated is False
    assert all("SELECT TOP (?) id" not in statement for statement, _ in cursor.executed)


def test_adapter_system_log_errors_maps_timeout_and_errors_without_leaking(
    monkeypatch,
):
    monkeypatch.setenv("INNOVA_SYSTEM_LOGS", "1")

    class TimeoutErrorModule(types.ModuleType):
        pass

    module = types.ModuleType("pyodbc")
    module.Error = type("Error", (Exception,), {})
    module.OperationalError = type("OperationalError", (module.Error,), {})

    class TimeoutConnection:
        timeout = None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def cursor(self):
            raise module.OperationalError("HYT00 timeout secret host")

    module.connect = lambda connection_string, **kwargs: TimeoutConnection()
    monkeypatch.setitem(sys.modules, "pyodbc", module)
    source = adapter.SqlCatalog("DRIVER={x};SERVER=secret host")
    with pytest.raises(TimeoutError) as exc:
        source.system_log_errors(
            datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
            datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
            50,
        )
    assert "secret host" not in str(exc.value)

    module.OperationalError = type("OperationalError", (module.Error,), {})

    class BrokenConnection(TimeoutConnection):
        def cursor(self):
            raise module.Error("raw server detail secret host")

    module.connect = lambda connection_string, **kwargs: BrokenConnection()
    with pytest.raises(CatalogUnavailable) as exc:
        source.system_log_errors(
            datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
            datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
            50,
        )
    assert "secret host" not in str(exc.value)
    assert "raw server" not in str(exc.value)


def test_demo_catalog_system_log_errors_cover_categories_and_strip_hosts():
    source = DemoCatalog()
    assert source.system_log_errors_available() is True
    records, truncated = source.system_log_errors(
        datetime(2026, 12, 15, 10, 30, tzinfo=TZ),
        datetime(2026, 12, 15, 10, 50, tzinfo=TZ),
        50,
    )
    assert truncated is False
    request = parse_system_log_errors_request(START, END)
    result = classify_system_log_errors(records, request)
    assert result["status"] == "ok"
    assert set(result["summary_by_category"]) >= {
        "pivot_script",
        "ws_export",
        "query",
        "ui_criteria",
        "ui_plugin",
        "server_internal",
    }
    assert any(
        event["application_name"] == "WinUI 5.9.4.0"
        for event in result["events"]
    )
    _json_no_sentinels(result, "HOST01", "SENTINEL_DEMO_HOST")


def test_sanitize_application_name_strips_multi_hyphen_host_without_slash():
    assert sanitize_application_name("PLANT-PC-01-WinUI 5.9.4.0") == "WinUI 5.9.4.0"


def test_classify_scripting_error_message_without_scale_obj_name():
    request = parse_system_log_errors_request(START, END)
    record = _record(
        99,
        obj="Marel.Mp5.Process.ScriptingEngine",
        message="Failed executing operation set, result is ScriptingError",
    )
    result = classify_system_log_errors([record], request)
    assert result["event_count"] == 1
    assert result["events"][0]["error_code"] == "scale_scripting_error"
    assert result["events"][0]["category"] == "scale_script"

