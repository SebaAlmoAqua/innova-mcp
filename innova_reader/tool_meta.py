"""Static MCP tool annotation hints.

Stdlib-only metadata so tool annotations stay independent of the MCP SDK.
"""

from __future__ import annotations

_DB_READ_ONLY_HINT = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}
_LOCAL_READ_ONLY_HINT = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_LOCAL_APPEND_HINT = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}

_DB_READ_ONLY_TOOLS = (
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
    "shift_schedule",
    "report_run",
)
_LOCAL_READ_ONLY_TOOLS = (
    "incident_memory_search",
    "playbook_search",
    "innova_graph_status",
    "innova_graph_search",
    "innova_graph_neighbors",
    "innova_graph_impact",
)
_LOCAL_APPEND_TOOLS = (
    "incident_memory_record",
    "playbook_record",
)

TOOL_HINTS: dict[str, dict[str, bool]] = {
    **{name: dict(_DB_READ_ONLY_HINT) for name in _DB_READ_ONLY_TOOLS},
    **{name: dict(_LOCAL_READ_ONLY_HINT) for name in _LOCAL_READ_ONLY_TOOLS},
    **{name: dict(_LOCAL_APPEND_HINT) for name in _LOCAL_APPEND_TOOLS},
}
