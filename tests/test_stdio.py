import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from mcp.types import LATEST_PROTOCOL_VERSION

ROOT = Path(__file__).resolve().parent.parent
REPLY_TIMEOUT = 15

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": LATEST_PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "innova-reader-tests", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
SEARCH = {
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {"name": "menu_search", "arguments": {"query": "Impresoras"}},
}
COSECHA = {
    "jsonrpc": "2.0",
    "id": 4,
    "method": "tools/call",
    "params": {"name": "cosecha_definition", "arguments": {}},
}
COSECHA_RUN = {
    "jsonrpc": "2.0",
    "id": 5,
    "method": "tools/call",
    "params": {
        "name": "cosecha_run",
        "arguments": {"start": "2026-11-24T01:00", "end": "2026-11-24T02:00"},
    },
}
SQL_TABLES = {
    "jsonrpc": "2.0",
    "id": 6,
    "method": "tools/call",
    "params": {
        "name": "sql_tables",
        "arguments": {"query": "demo", "page": 1, "page_size": 2},
    },
}
SQL_COLUMNS = {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {
        "name": "sql_columns",
        "arguments": {"table": "demo_lots", "page": 1, "page_size": 2},
    },
}
SQL_COUNT = {
    "jsonrpc": "2.0",
    "id": 8,
    "method": "tools/call",
    "params": {
        "name": "sql_count",
        "arguments": {"table": "demo_lots"},
    },
}
MATERIAL_LOOKUP = {
    "jsonrpc": "2.0",
    "id": 9,
    "method": "tools/call",
    "params": {
        "name": "material_lookup",
        "arguments": {"query": "raw", "page": 1, "page_size": 1},
    },
}
ORDER_LOOKUP = {
    "jsonrpc": "2.0",
    "id": 10,
    "method": "tools/call",
    "params": {
        "name": "order_lookup",
        "arguments": {"material": 9001, "include_lines": False},
    },
}
LOT_LOOKUP = {
    "jsonrpc": "2.0",
    "id": 11,
    "method": "tools/call",
    "params": {
        "name": "lot_lookup",
        "arguments": {"query": "cert-001"},
    },
}
REPORT_ANALYZE = {
    "jsonrpc": "2.0",
    "id": 12,
    "method": "tools/call",
    "params": {
        "name": "report_analyze",
        "arguments": {"guiitem": 9010},
    },
}
REPORT_ANALYZE_NO_SQL = {
    "jsonrpc": "2.0",
    "id": 13,
    "method": "tools/call",
    "params": {
        "name": "report_analyze",
        "arguments": {"guiitem": 285},
    },
}
LOT_CROSS_REPORT = {
    "jsonrpc": "2.0",
    "id": 14,
    "method": "tools/call",
    "params": {
        "name": "lot_cross_report",
        "arguments": {"lot": 1},
    },
}
SCALE_INCIDENT_SEARCH = {
    "jsonrpc": "2.0",
    "id": 15,
    "method": "tools/call",
    "params": {
        "name": "scale_incident_search",
        "arguments": {
            "start": "2026-12-14T12:30:00-03:00",
            "end": "2026-12-14T16:35:00-03:00",
        },
    },
}
SCALE_INCIDENT_INVALID = {
    "jsonrpc": "2.0",
    "id": 16,
    "method": "tools/call",
    "params": {
        "name": "scale_incident_search",
        "arguments": {
            "start": "2026-12-14T12:30:00",
            "end": "2026-12-14T16:35:00-03:00",
        },
    },
}
DEVICE_INVENTORY = {
    "jsonrpc": "2.0",
    "id": 17,
    "method": "tools/call",
    "params": {
        "name": "device_inventory",
        "arguments": {"query": "Balanza", "max_rows": 2},
    },
}
DEVICE_INVENTORY_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 18,
    "method": "tools/call",
    "params": {"name": "device_inventory", "arguments": {}},
}
DEVICE_STATUS = {
    "jsonrpc": "2.0",
    "id": 19,
    "method": "tools/call",
    "params": {
        "name": "device_status",
        "arguments": {"device_id": 101},
    },
}
DEVICE_STATUS_UNKNOWN = {
    "jsonrpc": "2.0",
    "id": 20,
    "method": "tools/call",
    "params": {
        "name": "device_status",
        "arguments": {"device_id": 999},
    },
}
DEVICE_STATUS_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 21,
    "method": "tools/call",
    "params": {
        "name": "device_status",
        "arguments": {"device_id": 101},
    },
}
SCALE_INCIDENT_CONTEXT_INVALID = {
    "jsonrpc": "2.0",
    "id": 22,
    "method": "tools/call",
    "params": {
        "name": "scale_incident_context",
        "arguments": {"event_ref": "demo-scale-001", "lookback_hours": 24},
    },
}
SCALE_INCIDENT_CONTEXT_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 23,
    "method": "tools/call",
    "params": {
        "name": "scale_incident_context",
        "arguments": {"event_ref": "1042", "lookback_hours": 24},
    },
}
SAP_PACKING_INCIDENTS = {
    "jsonrpc": "2.0",
    "id": 24,
    "method": "tools/call",
    "params": {
        "name": "sap_packing_incidents",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
SAP_PACKING_INCIDENTS_INVALID = {
    "jsonrpc": "2.0",
    "id": 25,
    "method": "tools/call",
    "params": {
        "name": "sap_packing_incidents",
        "arguments": {
            "start": "2026-12-15T10:30:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
SAP_PACKING_INCIDENTS_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 26,
    "method": "tools/call",
    "params": {
        "name": "sap_packing_incidents",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
INCIDENT_MEMORY_SEARCH_DEMO = {
    "jsonrpc": "2.0",
    "id": 27,
    "method": "tools/call",
    "params": {
        "name": "incident_memory_search",
        "arguments": {"component": "scale_terminal"},
    },
}
INCIDENT_MEMORY_RECORD_DEMO = {
    "jsonrpc": "2.0",
    "id": 28,
    "method": "tools/call",
    "params": {
        "name": "incident_memory_record",
        "arguments": {
            "case_id": "case_demo_attempt",
            "component": "scale_terminal",
            "operation": "record_unit",
            "error_code": "sql_datetime_conversion",
            "evidence_ref": "ev_demo_attempt",
        },
    },
}
INCIDENT_MEMORY_SEARCH_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 29,
    "method": "tools/call",
    "params": {"name": "incident_memory_search", "arguments": {}},
}
INCIDENT_MEMORY_RECORD_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 30,
    "method": "tools/call",
    "params": {
        "name": "incident_memory_record",
        "arguments": {
            "case_id": "case_live_attempt",
            "component": "scale_terminal",
            "operation": "record_unit",
            "error_code": "sql_datetime_conversion",
            "evidence_ref": "ev_live_attempt",
        },
    },
}
INNOVA_GRAPH_STATUS_DEMO = {
    "jsonrpc": "2.0",
    "id": 31,
    "method": "tools/call",
    "params": {"name": "innova_graph_status", "arguments": {}},
}
INNOVA_GRAPH_STATUS_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 32,
    "method": "tools/call",
    "params": {"name": "innova_graph_status", "arguments": {}},
}
INNOVA_GRAPH_SEARCH_DEMO = {
    "jsonrpc": "2.0",
    "id": 33,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_search",
        "arguments": {"query": "form:285"},
    },
}
INNOVA_GRAPH_SEARCH_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 34,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_search",
        "arguments": {"query": "form:285"},
    },
}
INNOVA_GRAPH_NEIGHBORS_DEMO = {
    "jsonrpc": "2.0",
    "id": 35,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_neighbors",
        "arguments": {"node_id": "form:285"},
    },
}
INNOVA_GRAPH_IMPACT_DEMO = {
    "jsonrpc": "2.0",
    "id": 36,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_impact",
        "arguments": {
            "node_id": "menu_node:751",
            "target_node_id": "table:dbo.proc_lots",
            "direction": "forward",
            "max_depth": 3,
        },
    },
}
INNOVA_GRAPH_NEIGHBORS_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 37,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_neighbors",
        "arguments": {"node_id": "form:285"},
    },
}
INNOVA_GRAPH_IMPACT_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 38,
    "method": "tools/call",
    "params": {
        "name": "innova_graph_impact",
        "arguments": {"node_id": "table:dbo.proc_packs", "direction": "reverse"},
    },
}
REPORT_PIVOT_INSPECT_DEMO = {
    "jsonrpc": "2.0",
    "id": 39,
    "method": "tools/call",
    "params": {
        "name": "report_pivot_inspect",
        "arguments": {"guiitem": 474},
    },
}
REPORT_PIVOT_INSPECT_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 40,
    "method": "tools/call",
    "params": {
        "name": "report_pivot_inspect",
        "arguments": {"guiitem": 474},
    },
}
REPORT_SCRIPT_ERRORS_DEMO = {
    "jsonrpc": "2.0",
    "id": 41,
    "method": "tools/call",
    "params": {
        "name": "innova_log_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
REPORT_SCRIPT_ERRORS_INVALID = {
    "jsonrpc": "2.0",
    "id": 42,
    "method": "tools/call",
    "params": {
        "name": "innova_log_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
REPORT_SCRIPT_ERRORS_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 43,
    "method": "tools/call",
    "params": {
        "name": "innova_log_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
INTEGRATION_ERRORS_DEMO = {
    "jsonrpc": "2.0",
    "id": 44,
    "method": "tools/call",
    "params": {
        "name": "integration_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
INTEGRATION_ERRORS_INVALID = {
    "jsonrpc": "2.0",
    "id": 45,
    "method": "tools/call",
    "params": {
        "name": "integration_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
DEVICE_ALARM_ERRORS_DEMO = {
    "jsonrpc": "2.0",
    "id": 46,
    "method": "tools/call",
    "params": {
        "name": "device_alarm_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
        },
    },
}
DEVICE_ALARM_ERRORS_INVALID = {
    "jsonrpc": "2.0",
    "id": 47,
    "method": "tools/call",
    "params": {
        "name": "device_alarm_errors",
        "arguments": {
            "start": "2026-12-15T10:30:00-03:00",
            "end": "2026-12-15T10:50:00-03:00",
            "only_active_alarms": "yes",
        },
    },
}
PRODUCT_360_DEMO = {
    "jsonrpc": "2.0",
    "id": 48,
    "method": "tools/call",
    "params": {
        "name": "product_360",
        "arguments": {"code": "SYN-RAW-001", "include_layouts": True},
    },
}
PRODUCT_360_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 49,
    "method": "tools/call",
    "params": {
        "name": "product_360",
        "arguments": {"material_id": 9001},
    },
}
REPORT_RUN_DISABLED = {
    "jsonrpc": "2.0",
    "id": 50,
    "method": "tools/call",
    "params": {
        "name": "report_run",
        "arguments": {"guiitem": 285, "lot": 5},
    },
}
PLAYBOOK_SEARCH_DEMO = {
    "jsonrpc": "2.0",
    "id": 51,
    "method": "tools/call",
    "params": {
        "name": "playbook_search",
        "arguments": {"term": "turnos"},
    },
}
PLAYBOOK_RECORD_DEMO = {
    "jsonrpc": "2.0",
    "id": 52,
    "method": "tools/call",
    "params": {
        "name": "playbook_record",
        "arguments": {
            "route_key": "demo_route",
            "term_code": "turnos",
            "context_code": "general",
            "route_kind": "menu_node",
            "target_ref": "kg:menu_node:470",
            "evidence_ref": "kg:menu_node:470",
        },
    },
}
PLAYBOOK_SEARCH_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 53,
    "method": "tools/call",
    "params": {"name": "playbook_search", "arguments": {}},
}
PLAYBOOK_RECORD_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 54,
    "method": "tools/call",
    "params": {
        "name": "playbook_record",
        "arguments": {
            "route_key": "live_route",
            "term_code": "turnos",
            "context_code": "general",
            "route_kind": "menu_node",
            "target_ref": "kg:menu_node:470",
            "evidence_ref": "kg:menu_node:470",
        },
    },
}
SHIFT_SCHEDULE_DEMO = {
    "jsonrpc": "2.0",
    "id": 55,
    "method": "tools/call",
    "params": {"name": "shift_schedule", "arguments": {}},
}
SHIFT_SCHEDULE_INVALID = {
    "jsonrpc": "2.0",
    "id": 56,
    "method": "tools/call",
    "params": {
        "name": "shift_schedule",
        "arguments": {"section": "x" * 81},
    },
}
SHIFT_SCHEDULE_UNAVAILABLE = {
    "jsonrpc": "2.0",
    "id": 57,
    "method": "tools/call",
    "params": {"name": "shift_schedule", "arguments": {}},
}


def _send(process, message):
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()


def _readline(process, timeout):
    if timeout <= 0:
        raise AssertionError("timed out waiting for server output")
    result = []

    def read():
        try:
            result.append(process.stdout.readline())
        except (OSError, ValueError):
            result.append("")

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(timeout)
    if reader.is_alive():
        raise AssertionError(f"timed out after {timeout:.1f}s waiting for server output")
    return result[0]


def _reply(process, request_id, budget=25, timeout=REPLY_TIMEOUT):
    deadline = time.monotonic() + timeout
    for _ in range(budget):
        line = _readline(process, deadline - time.monotonic())
        if not line:
            raise AssertionError(f"server closed stdout before replying to {request_id}")
        if not line.strip():
            continue
        message = json.loads(line)
        if message.get("id") == request_id:
            return message
    raise AssertionError(f"no reply to {request_id} within {budget} lines")


def _cleanup(process, timeout=2):
    try:
        process.stdin.close()
    except (OSError, ValueError):
        pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout)
    stderr = ""
    try:
        if process.stderr is not None:
            stderr = process.stderr.read()
    except (OSError, ValueError):
        pass
    for stream in (process.stdout, process.stderr):
        try:
            if stream is not None:
                stream.close()
        except (OSError, ValueError):
            pass
    return stderr


def test_reply_timeout_is_bounded_and_process_is_cleaned_up():
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    process = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; sys.stdin.read(); time.sleep(60)"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    started = time.monotonic()
    try:
        with pytest.raises(AssertionError):
            _reply(process, 1, timeout=0.5)
        assert time.monotonic() - started < 5
    finally:
        _cleanup(process, timeout=1)
    assert process.poll() is not None


def test_stdio_server_serves_the_demo_catalog(tmp_path):
    memory_database = tmp_path / "demo-memory.db"
    playbook_database = tmp_path / "demo-playbook.db"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    env.pop("INNOVA_SERVER", None)
    env.pop("INNOVA_COSECHA_RUN", None)
    env.pop("INNOVA_COSECHA_REVEAL_SQL", None)
    env.pop("INNOVA_DEVICES", None)
    env.pop("INNOVA_DEVICE_ADDRESSES", None)
    env.pop("INNOVA_SAP_PACKING", None)
    env.pop("INNOVA_REPORT_REVEAL_SOURCE", None)
    env.pop("INNOVA_SYSTEM_LOGS", None)
    env.pop("INNOVA_INTEGRATION_LOGS", None)
    env.pop("INNOVA_ALARM_LOGS", None)
    env.pop("INNOVA_REPORT_RUN", None)
    env.pop("INNOVA_SHIFTS", None)
    env["INNOVA_INCIDENT_MEMORY_DB"] = str(memory_database)
    env["INNOVA_INCIDENT_MEMORY_WRITE"] = "1"
    env["INNOVA_PLAYBOOK_DB"] = str(playbook_database)
    env["INNOVA_PLAYBOOK_WRITE"] = "1"
    graph_database = tmp_path / "demo-graph.sqlite"
    env["INNOVA_GRAPH_DB"] = str(graph_database)
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "innova_reader", "--demo"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        _send(process, INITIALIZE)
        assert _reply(process, 1)["result"]["serverInfo"]["name"] == "innova-reader"
        _send(process, INITIALIZED)

        _send(process, LIST_TOOLS)
        tools = _reply(process, 2)["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "menu_list",
            "menu_search",
            "form_lookup",
            "cosecha_definition",
            "cosecha_run",
            "sql_tables",
            "sql_columns",
            "sql_count",
            "material_lookup",
            "order_lookup",
            "lot_lookup",
            "product_360",
            "report_analyze",
            "lot_cross_report",
            "scale_incident_search",
            "scale_incident_context",
            "device_inventory",
            "device_status",
            "sap_packing_incidents",
            "report_pivot_inspect",
            "innova_log_errors",
            "integration_errors",
            "device_alarm_errors",
            "incident_memory_search",
            "incident_memory_record",
            "playbook_search",
            "playbook_record",
            "shift_schedule",
            "innova_graph_status",
            "innova_graph_search",
            "innova_graph_neighbors",
            "innova_graph_impact",
            "report_run",
        }
        tools_by_name = {tool["name"]: tool for tool in tools}
        assert all(tool.get("annotations") is not None for tool in tools)
        assert tools_by_name["menu_list"]["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
        assert tools_by_name["incident_memory_record"]["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        }

        _send(process, SEARCH)
        payload = json.loads(_reply(process, 3)["result"]["content"][0]["text"])
        assert [item["guinode"] for item in payload["items"]] == [820]
        assert payload["items"][0]["path"] == ["Configuración", "Impresoras"]

        _send(process, COSECHA)
        payload = json.loads(_reply(process, 4)["result"]["content"][0]["text"])
        assert payload["error"] == "malformed_definition"

        _send(process, COSECHA_RUN)
        payload = json.loads(_reply(process, 5)["result"]["content"][0]["text"])
        assert payload["error"] == "execution_disabled"
        assert "INNOVA_COSECHA_RUN=1" in payload["detail"]

        _send(process, SQL_TABLES)
        payload = json.loads(_reply(process, 6)["result"]["content"][0]["text"])
        assert [item["full_name"] for item in payload["items"]] == [
            "dbo.demo_lots",
            "dbo.demo_orders",
        ]
        assert payload["returned"] == 2
        assert payload["has_more"] is True

        _send(process, SQL_COLUMNS)
        payload = json.loads(_reply(process, 7)["result"]["content"][0]["text"])
        assert payload["full_name"] == "dbo.demo_lots"
        assert payload["total"] == 4
        assert [column["name"] for column in payload["columns"]] == [
            "lot",
            "regtime",
        ]
        assert payload["has_more"] is True

        _send(process, SQL_COUNT)
        payload = json.loads(_reply(process, 8)["result"]["content"][0]["text"])
        assert payload["full_name"] == "dbo.demo_lots"
        assert payload["approximate"] is True
        assert payload["source"] == "sys.partitions"
        assert payload["approx_rows"] > 0

        _send(process, MATERIAL_LOOKUP)
        payload = json.loads(_reply(process, 9)["result"]["content"][0]["text"])
        assert [item["code"] for item in payload["items"]] == ["SYN-RAW-001"]
        assert payload["returned"] == 1
        assert payload["has_more"] is True
        assert len(payload["items"][0]["packaging"]) == 2
        assert "verify live Innova" in payload["warning"]

        _send(process, ORDER_LOOKUP)
        payload = json.loads(_reply(process, 10)["result"]["content"][0]["text"])
        assert [item["order"] for item in payload["items"]] == [9501, 9504]
        assert payload["items"][0]["lines"] == []
        assert payload["items"][0]["lines_truncated"] is False
        assert "verify live Innova" in payload["warning"]

        _send(process, LOT_LOOKUP)
        payload = json.loads(_reply(process, 11)["result"]["content"][0]["text"])
        assert [item["lot"] for item in payload["items"]] == [9701]
        assert payload["filters"]["query"] == "cert-001"
        assert "verify live Innova" in payload["warning"]

        _send(process, REPORT_ANALYZE)
        payload = json.loads(_reply(process, 12)["result"]["content"][0]["text"])
        assert payload["guiitem"] == 9010
        assert payload["tables"] == ["CLIENTES"]
        assert payload["statement_kind"] == "select"
        assert payload["readonly_eligible"] is True
        assert "sql" not in payload
        assert "SELECT COD_CLIENTE" not in json.dumps(payload)

        _send(process, REPORT_ANALYZE_NO_SQL)
        payload = json.loads(_reply(process, 13)["result"]["content"][0]["text"])
        assert payload["error"] == "no_sql_found"

        _send(process, LOT_CROSS_REPORT)
        payload = json.loads(_reply(process, 14)["result"]["content"][0]["text"])
        assert payload["error"] == "execution_disabled"
        assert "INNOVA_COSECHA_RUN=1" in payload["detail"]

        _send(process, SCALE_INCIDENT_SEARCH)
        payload = json.loads(_reply(process, 15)["result"]["content"][0]["text"])
        assert payload["status"] == "ok"
        assert payload["demo"] is True
        assert payload["max_rows"] == 50
        assert payload["events"] == [
            {
                "time": "2026-12-14T12:31:00-03:00",
                "event_ref": "demo-scale-001",
                "asset_code": "BAL-DEMO-01",
                "classification": "script_error",
                "evidence_code": None,
                "cause": "unknown",
            }
        ]
        assert "Error al ejecutar el script" not in json.dumps(payload)

        _send(process, SCALE_INCIDENT_INVALID)
        invalid_reply = _reply(process, 16)["result"]
        assert invalid_reply["isError"] is True
        payload = json.loads(invalid_reply["content"][0]["text"])
        assert payload["error"] == "invalid_datetime"
        assert set(payload) == {"error", "detail"}

        _send(process, SCALE_INCIDENT_CONTEXT_INVALID)
        payload = json.loads(_reply(process, 22)["result"]["content"][0]["text"])
        assert payload["error"] == "invalid_event_ref"
        assert set(payload) == {"error", "detail"}

        _send(process, DEVICE_INVENTORY)
        payload = json.loads(_reply(process, 17)["result"]["content"][0]["text"])
        assert payload["status"] == "ok"
        assert payload["demo"] is True
        assert [item["device_id"] for item in payload["items"]] == [101]
        assert payload["items"][0]["address"] is None
        assert payload["filters"]["query"] == "Balanza"
        assert payload["returned"] == 1
        assert payload["has_more"] is False
        assert "not connectivity" in payload["warning"].lower()
        assert "impresora-demo.local" not in json.dumps(payload)
        inventory_id = payload["items"][0]["device_id"]

        status_request = {
            **DEVICE_STATUS,
            "params": {
                "name": "device_status",
                "arguments": {"device_id": inventory_id},
            },
        }
        _send(process, status_request)
        status = json.loads(_reply(process, 19)["result"]["content"][0]["text"])
        assert status["status"] == "found"
        assert status["demo"] is True
        assert status["device"]["device"] == inventory_id
        assert status["printer"] is None
        assert status["latest_event"]["status_code"] == 1
        assert status["monitor_linkage"]["available"] is False
        warning = " ".join(status["warnings"]).lower()
        assert "does not prove live connectivity" in warning
        assert "10.20.0.11" not in json.dumps(status)

        _send(process, DEVICE_STATUS_UNKNOWN)
        unknown = json.loads(
            _reply(process, 20)["result"]["content"][0]["text"]
        )
        assert unknown["status"] == "not_found"
        assert unknown["demo"] is True
        assert unknown["device"] is None

        _send(process, SAP_PACKING_INCIDENTS)
        sap = json.loads(_reply(process, 24)["result"]["content"][0]["text"])
        assert sap["status"] == "ok"
        assert sap["demo"] is True
        assert sap["classification"] == "sap_service_degradation"
        assert sap["start"] == "2026-12-15T10:30:00-03:00"
        assert sap["end"] == "2026-12-15T10:50:00-03:00"
        assert sap["max_rows"] == 500
        assert sap["total_packs"] > 0
        assert sap["rejected_count"] > 0
        assert sap["affected_lots"] == ["SYN-LOT-901"]
        assert "Historical replica packing integration evidence only" in sap["warning"]
        assert "Error de programa o inconsistencia" not in json.dumps(sap)

        _send(process, SAP_PACKING_INCIDENTS_INVALID)
        invalid_sap = json.loads(
            _reply(process, 25)["result"]["content"][0]["text"]
        )
        assert invalid_sap["error"] == "invalid_window"
        assert set(invalid_sap) == {"error", "detail"}

        _send(process, INCIDENT_MEMORY_SEARCH_DEMO)
        memory = json.loads(
            _reply(process, 27)["result"]["content"][0]["text"]
        )
        assert memory["status"] == "ok"
        assert memory["demo"] is True
        assert memory["truncated"] is False
        assert [item["case_id"] for item in memory["items"]] == [
            "demo-case-001"
        ]
        assert memory["items"][0]["resolution_code"] == "fix_date_script"
        assert "historical precedent only" in memory["warning"]

        _send(process, INCIDENT_MEMORY_RECORD_DEMO)
        refused = json.loads(
            _reply(process, 28)["result"]["content"][0]["text"]
        )
        assert refused["status"] == "source_unavailable"
        assert refused["demo"] is True
        assert refused["revision"] is None
        assert "historical precedent only" in refused["warning"]
        assert not memory_database.exists()

        _send(process, PLAYBOOK_SEARCH_DEMO)
        routes = json.loads(
            _reply(process, 51)["result"]["content"][0]["text"]
        )
        assert routes["status"] == "ok"
        assert routes["demo"] is True
        assert [item["route_key"] for item in routes["items"]] == [
            "turnos_planta"
        ]
        assert "local operational routing hints only" in routes["warning"]

        _send(process, PLAYBOOK_RECORD_DEMO)
        refused_playbook = json.loads(
            _reply(process, 52)["result"]["content"][0]["text"]
        )
        assert refused_playbook["status"] == "source_unavailable"
        assert refused_playbook["demo"] is True
        assert refused_playbook["revision"] is None
        assert "local operational routing hints only" in refused_playbook["warning"]
        assert not playbook_database.exists()

        _send(process, SHIFT_SCHEDULE_DEMO)
        schedule = json.loads(
            _reply(process, 55)["result"]["content"][0]["text"]
        )
        assert schedule["status"] == "ok"
        assert schedule["demo"] is True
        assert {shift["name"] for shift in schedule["shifts"]} == {
            "Turno Dia",
            "Turno Noche",
        }
        assert schedule["day_profiles"][0]["shift_windows"][1][
            "crosses_midnight"
        ] is True
        assert schedule["sections"][0]["weekday_profiles"]["monday"][
            "code"
        ] == "LV"
        assert "historical configuration metadata" in schedule["warning"]

        _send(process, SHIFT_SCHEDULE_INVALID)
        invalid_schedule = json.loads(
            _reply(process, 56)["result"]["content"][0]["text"]
        )
        assert invalid_schedule["error"] == "invalid_filter"
        assert set(invalid_schedule) == {"error", "detail"}

        _send(process, INNOVA_GRAPH_STATUS_DEMO)
        graph = json.loads(
            _reply(process, 31)["result"]["content"][0]["text"]
        )
        assert graph["status"] == "ok"
        assert graph["demo"] is True
        assert graph["node_count"] > 0
        assert graph["edge_count"] > 0
        assert "never proves live" in graph["warning"].lower()
        assert "stale" in graph["stale_warning"].lower()
        assert not graph_database.exists()

        _send(process, INNOVA_GRAPH_SEARCH_DEMO)
        search = json.loads(
            _reply(process, 33)["result"]["content"][0]["text"]
        )
        assert search["status"] == "ok"
        assert search["demo"] is True
        assert search["snapshot_id"] == 1
        assert search["items"][0]["node_id"] == "form:285"
        assert search["items"][0]["incident_evidence_ref"] == "kg:form:285"
        assert search["total_count"] >= 1
        assert search["fts5_used"] is False
        assert "never proves live" in search["warning"].lower()
        assert "stale" in search["stale_warning"].lower()
        assert not graph_database.exists()

        _send(process, INNOVA_GRAPH_NEIGHBORS_DEMO)
        neighbors = json.loads(
            _reply(process, 35)["result"]["content"][0]["text"]
        )
        assert neighbors["status"] == "ok"
        assert neighbors["demo"] is True
        assert neighbors["node"]["node_id"] == "form:285"
        assert [item["node_id"] for item in neighbors["neighbors"]] == [
            "menu_node:751",
            "table:dbo.proc_lots",
            "table:dbo.proc_packs",
        ]
        assert neighbors["truncated"] is False
        assert "never proves live" in neighbors["warning"].lower()
        assert "stale" in neighbors["stale_warning"].lower()
        assert not graph_database.exists()

        _send(process, INNOVA_GRAPH_IMPACT_DEMO)
        impact = json.loads(
            _reply(process, 36)["result"]["content"][0]["text"]
        )
        assert impact["status"] == "ok"
        assert impact["demo"] is True
        assert impact["mode"] == "shortest_path"
        assert impact["path_found"] is True
        assert impact["hop_count"] == 2
        assert [node["node_id"] for node in impact["path_nodes"]] == [
            "menu_node:751",
            "form:285",
            "table:dbo.proc_lots",
        ]
        assert impact["hub_skipped"] == []
        assert "never proves live" in impact["warning"].lower()
        assert "stale" in impact["stale_warning"].lower()
        assert not graph_database.exists()

        _send(process, REPORT_PIVOT_INSPECT_DEMO)
        pivot = json.loads(
            _reply(process, 39)["result"]["content"][0]["text"]
        )
        assert pivot["guiitem"] == 474
        assert pivot["demo"] is True
        assert pivot["shared"] is False
        assert pivot["sql"]["sql_detected"] is True
        assert pivot["sql"]["source_revealed"] is False
        assert "sql_text" not in pivot["sql"]
        assert "totals_script_uses_display_text" in {
            item["code"] for item in pivot["findings"]
        }
        assert "SELECT l.code" not in json.dumps(pivot)
        assert "e.DisplayText = 0" not in json.dumps(pivot)

        _send(process, REPORT_SCRIPT_ERRORS_DEMO)
        script_errors = json.loads(
            _reply(process, 41)["result"]["content"][0]["text"]
        )
        assert script_errors["status"] == "ok"
        assert script_errors["demo"] is True
        assert script_errors["event_count"] == 6
        assert {
            "pivot_script",
            "ws_export",
            "query",
            "ui_criteria",
            "ui_plugin",
            "server_internal",
        } <= set(script_errors["summary_by_category"])
        assert any(
            event["staging_record_id"] == 4821
            for event in script_errors["events"]
        )
        assert any(
            event["application_name"] == "WinUI 5.9.4.0"
            for event in script_errors["events"]
        )
        assert "SENTINEL" not in json.dumps(script_errors)
        assert "HOST01" not in json.dumps(script_errors)
        assert "Failed executing operation set" not in json.dumps(
            script_errors
        )

        _send(process, REPORT_SCRIPT_ERRORS_INVALID)
        invalid_report = json.loads(
            _reply(process, 42)["result"]["content"][0]["text"]
        )
        assert invalid_report["error"] == "invalid_datetime"
        assert set(invalid_report) == {"error", "detail"}

        _send(process, INTEGRATION_ERRORS_DEMO)
        integration = json.loads(
            _reply(process, 44)["result"]["content"][0]["text"]
        )
        assert integration["status"] == "ok"
        assert integration["demo"] is True
        assert integration["truncated"] is False
        assert integration["ws_staging_summary"]
        assert any(
            event["error_code"] == "ws_http_server_error"
            for event in integration["ws_events"]
        )
        assert {
            event["error_code"] for event in integration["import_events"]
        } == {"sap_program_or_inconsistency", "missing_required_element"}
        assert any(
            event.get("missing_element") == "pkweight"
            for event in integration["import_events"]
        )
        assert {
            event["error_code"] for event in integration["export_events"]
        } == {"ws_export_handler_failed"}
        assert "integration log evidence" in integration["warning"]
        assert "SENTINEL" not in json.dumps(integration)
        assert "http://sentinel.example" not in json.dumps(integration)
        assert "Error de programa o inconsistencia" not in json.dumps(
            integration
        )

        _send(process, INTEGRATION_ERRORS_INVALID)
        invalid_integration = json.loads(
            _reply(process, 45)["result"]["content"][0]["text"]
        )
        assert invalid_integration["error"] == "invalid_datetime"
        assert set(invalid_integration) == {"error", "detail"}

        _send(process, DEVICE_ALARM_ERRORS_DEMO)
        alarms = json.loads(
            _reply(process, 46)["result"]["content"][0]["text"]
        )
        assert alarms["status"] == "ok"
        assert alarms["demo"] is True
        assert alarms["truncated"] is False
        assert alarms["alarm_rollups"][0]["flapping_detected"] is True
        assert alarms["alarm_rollups"][0]["alarm_on_count"] >= 3
        assert alarms["alarm_rollups"][0]["alarm_clear_count"] >= 3
        assert "offline" in alarms["alarm_rollups"][0]["state_categories"]
        assert (
            "not_responding"
            in alarms["alarm_rollups"][0]["state_categories"]
        )
        assert alarms["device_rollups"]
        assert alarms["device_events"]
        assert "alarm log evidence" in alarms["warning"]
        assert "SENTINEL" not in json.dumps(alarms)
        assert "printer not responding." not in json.dumps(alarms)

        _send(process, DEVICE_ALARM_ERRORS_INVALID)
        invalid_alarms = json.loads(
            _reply(process, 47)["result"]["content"][0]["text"]
        )
        assert invalid_alarms["error"] == "invalid_only_active_alarms"
        assert set(invalid_alarms) == {"error", "detail"}

        _send(process, PRODUCT_360_DEMO)
        product = json.loads(
            _reply(process, 48)["result"]["content"][0]["text"]
        )
        assert product["status"] == "ok"
        assert product["demo"] is True
        assert product["material"]["material"] == 9001
        assert product["sections"]["packaging"]["returned_count"] == 2
        assert product["sections"]["layouts"]["status"] == "available"
        assert "layoutdata" not in json.dumps(product)

        _send(process, REPORT_RUN_DISABLED)
        report_run = json.loads(
            _reply(process, 50)["result"]["content"][0]["text"]
        )
        assert report_run["error"] == "execution_disabled"
        assert "INNOVA_REPORT_RUN=1" in report_run["detail"]
    finally:
        stderr = _cleanup(process)
        assert process.returncode == 0, stderr


def test_stdio_server_reports_scale_source_unavailable_without_demo_fallback(
    tmp_path,
):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    env.pop("INNOVA_SERVER", None)
    env.pop("INNOVA_DEVICES", None)
    env.pop("INNOVA_SAP_PACKING", None)
    env.pop("INNOVA_REPORT_REVEAL_SOURCE", None)
    env.pop("INNOVA_SYSTEM_LOGS", None)
    env.pop("INNOVA_INTEGRATION_LOGS", None)
    env.pop("INNOVA_ALARM_LOGS", None)
    env.pop("INNOVA_INCIDENT_MEMORY_DB", None)
    env.pop("INNOVA_INCIDENT_MEMORY_WRITE", None)
    env.pop("INNOVA_PLAYBOOK_DB", None)
    env.pop("INNOVA_PLAYBOOK_WRITE", None)
    env.pop("INNOVA_SHIFTS", None)
    env.pop("INNOVA_GRAPH_DB", None)
    env.pop("INNOVA_REPORT_RUN", None)
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "innova_reader"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        _send(process, INITIALIZE)
        assert _reply(process, 1)["result"]["serverInfo"]["name"] == "innova-reader"
        _send(process, INITIALIZED)

        _send(process, SCALE_INCIDENT_SEARCH)
        payload = json.loads(_reply(process, 15)["result"]["content"][0]["text"])
        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["events"] == []
        assert payload["evidence_count"] == 0
        assert "demo-scale-001" not in json.dumps(payload)

        _send(process, DEVICE_INVENTORY_UNAVAILABLE)
        payload = json.loads(_reply(process, 18)["result"]["content"][0]["text"])
        assert payload["status"] == "source_unavailable"
        assert payload["demo"] is False
        assert payload["items"] == []
        assert "demo-scale-001" not in json.dumps(payload)

        _send(process, DEVICE_STATUS_UNAVAILABLE)
        status = json.loads(
            _reply(process, 21)["result"]["content"][0]["text"]
        )
        assert status["status"] == "unavailable"
        assert status["error"]["code"] == "source_unavailable"
        assert status["demo"] is False
        assert status["device"] is None
        assert "Balanza Demo" not in json.dumps(status)

        _send(process, SCALE_INCIDENT_CONTEXT_UNAVAILABLE)
        context = json.loads(
            _reply(process, 23)["result"]["content"][0]["text"]
        )
        assert context["status"] == "source_unavailable"
        assert context["demo"] is False
        assert context["event_ref"] == "1042"
        assert context["lookback_hours"] == 24
        assert context["correlation"] is None
        assert "indirect" in context["warning"].lower()
        assert "demo-scale-001" not in json.dumps(context)

        _send(process, SAP_PACKING_INCIDENTS_UNAVAILABLE)
        sap = json.loads(
            _reply(process, 26)["result"]["content"][0]["text"]
        )
        assert sap["status"] == "source_unavailable"
        assert sap["demo"] is False
        assert sap["classification"] == "unavailable"
        assert sap["total_packs"] == 0
        assert "SYN-LOT-901" not in json.dumps(sap)

        _send(process, INCIDENT_MEMORY_SEARCH_UNAVAILABLE)
        memory_search = json.loads(
            _reply(process, 29)["result"]["content"][0]["text"]
        )
        assert memory_search["status"] == "source_unavailable"
        assert memory_search["demo"] is False
        assert memory_search["items"] == []
        assert memory_search["history"] == []
        assert memory_search["truncated"] is False
        assert "historical precedent only" in memory_search["warning"]
        assert "demo-case-001" not in json.dumps(memory_search)

        _send(process, INCIDENT_MEMORY_RECORD_UNAVAILABLE)
        memory_record = json.loads(
            _reply(process, 30)["result"]["content"][0]["text"]
        )
        assert memory_record["status"] == "source_unavailable"
        assert memory_record["demo"] is False
        assert memory_record["revision"] is None
        assert "historical precedent only" in memory_record["warning"]

        _send(process, PLAYBOOK_SEARCH_UNAVAILABLE)
        playbook_search = json.loads(
            _reply(process, 53)["result"]["content"][0]["text"]
        )
        assert playbook_search["status"] == "source_unavailable"
        assert playbook_search["demo"] is False
        assert playbook_search["items"] == []
        assert playbook_search["total"] == 0
        assert playbook_search["truncated"] is False
        assert (
            "local operational routing hints only"
            in playbook_search["warning"]
        )
        assert "turnos_planta" not in json.dumps(playbook_search)

        _send(process, PLAYBOOK_RECORD_UNAVAILABLE)
        playbook_record = json.loads(
            _reply(process, 54)["result"]["content"][0]["text"]
        )
        assert playbook_record["status"] == "source_unavailable"
        assert playbook_record["demo"] is False
        assert playbook_record["revision"] is None
        assert (
            "local operational routing hints only" in playbook_record["warning"]
        )

        _send(process, SHIFT_SCHEDULE_UNAVAILABLE)
        schedule = json.loads(
            _reply(process, 57)["result"]["content"][0]["text"]
        )
        assert schedule["status"] == "source_unavailable"
        assert schedule["demo"] is False
        assert schedule["shifts"] == []
        assert schedule["day_profiles"] == []
        assert schedule["sections"] == []
        assert schedule["truncated"] is False
        assert "historical configuration metadata" in schedule["warning"]
        assert "Turno Dia" not in json.dumps(schedule)

        _send(process, INNOVA_GRAPH_STATUS_UNAVAILABLE)
        graph = json.loads(
            _reply(process, 32)["result"]["content"][0]["text"]
        )
        assert graph == {
            "status": "source_unavailable",
            "demo": False,
            "warning": (
                "The Innova Knowledge Graph is a derived historical "
                "structural index that may be stale relative to live Innova; "
                "it never proves live runtime state or root cause."
            ),
        }
        _send(process, INNOVA_GRAPH_SEARCH_UNAVAILABLE)
        search = json.loads(
            _reply(process, 34)["result"]["content"][0]["text"]
        )
        assert search["status"] == "source_unavailable"
        assert search["demo"] is False
        assert search["items"] == []
        assert search["total_count"] == 0
        assert search["fts5_used"] is False
        assert "form:285" not in json.dumps(search)

        _send(process, INNOVA_GRAPH_NEIGHBORS_UNAVAILABLE)
        neighbors = json.loads(
            _reply(process, 37)["result"]["content"][0]["text"]
        )
        assert neighbors["status"] == "source_unavailable"
        assert neighbors["demo"] is False
        assert neighbors["node"] is None
        assert neighbors["edges"] == []
        assert neighbors["neighbors"] == []
        assert "form:285" not in json.dumps(neighbors)

        _send(process, INNOVA_GRAPH_IMPACT_UNAVAILABLE)
        impact = json.loads(
            _reply(process, 38)["result"]["content"][0]["text"]
        )
        assert impact["status"] == "source_unavailable"
        assert impact["demo"] is False
        assert impact["impacted_nodes"] == []
        assert impact["counts_by_kind"] == {}
        assert "table:dbo.proc_packs" not in json.dumps(impact)

        _send(process, REPORT_PIVOT_INSPECT_UNAVAILABLE)
        pivot = json.loads(
            _reply(process, 40)["result"]["content"][0]["text"]
        )
        assert pivot["error"] == "catalog_unavailable"
        assert "INNOVA_SERVER" in pivot["detail"]

        _send(process, REPORT_SCRIPT_ERRORS_UNAVAILABLE)
        script_errors = json.loads(
            _reply(process, 43)["result"]["content"][0]["text"]
        )
        assert script_errors["status"] == "source_unavailable"
        assert script_errors["demo"] is False
        assert script_errors["event_count"] == 0
        assert script_errors["events"] == []
        assert script_errors["truncated"] is False
        assert "SENTINEL" not in json.dumps(script_errors)
        assert "HOST01" not in json.dumps(script_errors)

        _send(process, INTEGRATION_ERRORS_DEMO)
        integration = json.loads(
            _reply(process, 44)["result"]["content"][0]["text"]
        )
        assert integration["status"] == "source_unavailable"
        assert integration["demo"] is False
        assert integration["ws_staging_summary"] == []
        assert integration["ws_events"] == []
        assert integration["import_events"] == []
        assert integration["export_events"] == []
        assert integration["truncated"] is False
        assert "SENTINEL" not in json.dumps(integration)
        assert "integration log evidence" in integration["warning"]

        _send(process, DEVICE_ALARM_ERRORS_DEMO)
        alarms = json.loads(
            _reply(process, 46)["result"]["content"][0]["text"]
        )
        assert alarms["status"] == "source_unavailable"
        assert alarms["demo"] is False
        assert alarms["alarm_rollups"] == []
        assert alarms["alarm_events"] == []
        assert alarms["device_rollups"] == []
        assert alarms["device_events"] == []
        assert alarms["truncated"] is False
        assert "SENTINEL" not in json.dumps(alarms)
        assert "alarm log evidence" in alarms["warning"]

        _send(process, PRODUCT_360_UNAVAILABLE)
        product = json.loads(
            _reply(process, 49)["result"]["content"][0]["text"]
        )
        assert product["error"] == "catalog_unavailable"
        assert "INNOVA_SERVER" in product["detail"]
        assert "SYN-RAW-001" not in json.dumps(product)

        _send(process, REPORT_RUN_DISABLED)
        report_run = json.loads(
            _reply(process, 50)["result"]["content"][0]["text"]
        )
        assert report_run["error"] == "execution_disabled"
        assert "INNOVA_REPORT_RUN=1" in report_run["detail"]

        assert list(tmp_path.glob("*.db")) == []
        assert list(tmp_path.glob("*.sqlite*")) == []
        assert list(tmp_path.iterdir()) == []
        assert list(ROOT.glob("*.db")) == []
        assert list(ROOT.glob("*.sqlite*")) == []
    finally:
        stderr = _cleanup(process)
        assert process.returncode == 0, stderr
