"""MCP stdio server exposing the read-only Innova catalog.

Thirty tools, no arbitrary SQL: paged menu, menu search, form/report field
lookup, generic report SQL analysis, verified Cosecha definition inspection,
opt-in bounded Cosecha execution, opt-in lot cross-report pilot, opt-in guarded
approved report execution with four independent safety gates, read-only SQL
Server table, column and approximate row-count metadata, bounded read-only
plant lookups for materials, orders and lots, bounded scale incident
evidence search with opt-in historical log reads, bounded single-event scale
historical context with opt-in log and device reads, bounded passive device
inventory with opt-in historical configuration reads, passive device status
evidence with opt-in historical reads, bounded SAP packing integration
rejection diagnostics with opt-in historical reads, read-only PivotGrid report
inspection with opt-in source reveal and deterministic static findings,
bounded report/PivotGrid script-error diagnostics with opt-in historical log
reads, gated local SQLite incident memory precedent search and recording with
strict structured-code validation and explicit write opt-in, read-only derived
Knowledge Graph snapshot status, read-only derived Knowledge Graph search,
bounded 1-hop graph neighbors, and bounded directed graph impact and
shortest-path traversal. Run with ``--demo`` for the synthetic catalog.
"""

from __future__ import annotations

import argparse
import functools
import inspect
import json
import time
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Callable, Protocol, Sequence

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BeforeValidator, WithJsonSchema

from . import (
    __version__,
    catalog,
    cosecha,
    devices,
    incident_memory,
    incidents,
    kg_model,
    kg_query,
    kg_sqlite,
    kg_traversal,
    observability,
    plant_lookups,
    pivot_diagnostics,
    playbook,
    product_360 as product_360_domain,
    report_engine,
    report_runner,
    sap_packing,
    scale_correlation,
    shifts,
    sql_catalog,
)
from .adapter import (
    MAX_ORDER_LINE_ROWS,
    CatalogUnavailable,
    OrderLineLimitError,
    QueryResult,
    SqlCatalog,
)
from .catalog import Node, XmlLoader
from .demo import (
    DemoCatalog,
    demo_graph_data,
    demo_graph_status,
    search_demo_incident_memory,
)
from .device_status import SQL_INT_MAX, DeviceStatusError, get_device_status
from .sql_catalog import SqlColumn, SqlRowCount, SqlTable
from .tool_meta import TOOL_HINTS

CROSS_REPORT_WARNING = (
    "Read-only historical NOLOCK query against the replica; not a transactional "
    "snapshot, UI parity is pending, and verify live Innova before operational "
    "changes."
)
MAX_SCALE_CONTEXT_LOOKBACK_HOURS = 24
SCALE_CONTEXT_WARNING = (
    "Indirect historical correlation only; never proves a specific box, a "
    "successful print, live connectivity or root cause."
)

INSTRUCTIONS = (
    "Read-only historical Innova catalog (historico_magallanes). "
    "Use menu_list to page the active menu tree with ancestry, menu_search to "
    "find a node by name or form class, form_lookup to resolve the shared "
    "form item identified by guiitem (or by guinode) and its report fields, "
    "and report_analyze to statically analyze any form's embedded SQL metadata, "
    "tables, filters, findings and SHA-256 optimization status without "
    "returning or executing SQL text. "
    "cosecha_definition inspects the verified item 285 Cosecha filters and "
    "SQL hash metadata, and cosecha_run executes the verified item 285 "
    "SELECT with validated parameterized filters and row bounds. "
    "lot_cross_report runs the same verified item 285 SELECT after opt-in and "
    "joins it one-to-one by lot with lot master rows and pre-aggregated order "
    "lines, refusing grain fan-out. "
    "report_run executes only individually approved report variants from a "
    "pinned registry (currently guiitem 285 cosecha_verified_template_v1) "
    "after independent local INNOVA_REPORT_RUN opt-in; it verifies definition "
    "SHA-256 and filter integrity, selective predicates and workload bounds "
    "before execution with a per-variant timeout, raw schema verification and "
    "response byte ceiling, and never accepts arbitrary SQL or returns SQL "
    "text. "
    "Use sql_tables, sql_columns and sql_count for bounded read-only SQL "
    "Server schema metadata; sql_count returns an approximate row count from "
    "sys.partitions, not an exact COUNT(*). There is no arbitrary SQL "
    "endpoint. Embedded SQL is never executed except through cosecha_run, "
    "lot_cross_report and report_run after their local env opt-ins "
    "(INNOVA_COSECHA_RUN for cosecha_run and lot_cross_report; "
    "INNOVA_REPORT_RUN for report_run); none returns SQL text, and cosecha SQL "
    "text is only returned by cosecha_definition with local env opt-in plus an "
    "explicit request. "
    "Use material_lookup, order_lookup and lot_lookup for bounded, "
    "parameterized read-only plant lookups against the historical replica; "
    "verify live Innova before operational changes. "
    "product_360 assembles one curated read-only product view for an exact "
    "material_id or code from material master, BOM, packaging lines, separate "
    "customer product parameters, content specifications and layout metadata "
    "summaries only; ambiguous codes return candidates without child reads, "
    "and layout metadata never includes XML or binary data. "
    "scale_incident_search finds bounded plant-local script-error evidence; "
    "historical reads require INNOVA_SCALE_LOGS opt-in and otherwise return "
    "source_unavailable instead of falling back to demo data. In --demo it "
    "returns synthetic deterministic events marked demo=true. Raw log "
    "messages are never echoed. "
    "scale_incident_context correlates one numeric event_ref from "
    "scale_incident_search with bounded historical station and device "
    "evidence up to 24 hours before the event; outside --demo it requires both "
    "INNOVA_SCALE_LOGS and INNOVA_DEVICES opt-ins and otherwise returns "
    "source_unavailable. It returns indirect historical evidence only, never "
    "raw source mapping, raw messages, a specific box, a successful print or "
    "root cause. "
    "device_inventory pages passive historical device configuration from "
    "dbo.base_devices with keyset pagination; historical reads require "
    "INNOVA_DEVICES opt-in and otherwise return source_unavailable without "
    "demo fallback. active is configuration, not connectivity; no device is "
    "contacted. Device addresses are omitted unless INNOVA_DEVICE_ADDRESSES "
    "opt-in is set, and only validated IPv4 values are ever exposed. "
    "device_status reads passive historical evidence for one positive "
    "device_id with INNOVA_DEVICES opt-in and otherwise returns unavailable "
    "with source_unavailable without demo fallback; printer categories are "
    "untimestamped snapshots, event codes are never diagnosed, and no result "
    "proves live connectivity. "
    "sap_packing_incidents detects, summarizes minute-by-minute, and classifies "
    "SAP packing integration rejections from dbo.proc_packs in a bounded "
    "plant-local half-open window (at most 6 hours); historical reads require "
    "INNOVA_SAP_PACKING opt-in and otherwise return source_unavailable with "
    "demo=false without demo fallback. Reason codes are allowlisted and raw "
    "status text, SOAP XML, barcodes or usernames are never returned; no "
    "result proves a hardware or cable fault. "
    "report_pivot_inspect reads read-only PivotGrid/StandardReport metadata "
    "and deterministic static findings for one guiitem: shared menu paths, SQL "
    "metadata hashes/tables/filters, GridLayout fields where a missing Area "
    "defaults to FilterArea, GridColumns/PivotGridFieldSetup, "
    "YieldColumnCalculations and ScriptSetup. Raw SQL and script text are "
    "returned only when BOTH include_source=true and local "
    "INNOVA_REPORT_REVEAL_SOURCE opt-in are set; report XML with DOCTYPE or "
    "ENTITY declarations is rejected with status invalid_xml without echoing "
    "raw XML. innova_log_errors classifies bounded structured error and "
    "warning signatures from dbo.base_log in a plant-local half-open window "
    "(at most 6 hours, max_rows 1-100, allowlisted category and logtype) using "
    "an O(log N) clustered primary-key id-bound seek; historical reads require "
    "INNOVA_SYSTEM_LOGS opt-in and otherwise return source_unavailable with "
    "demo=false without demo fallback. Raw messages, raw info stack traces, "
    "computer, username and workstation hostnames are never selected or "
    "returned; only allowlisted structured fields, safe identifiers and "
    "remediation hints are exposed. In --demo both tools return deterministic "
    "synthetic data marked demo=true. "
    "integration_errors classifies bounded integration log evidence from "
    "dbo.itgr_wsstaging, dbo.itgr_importlogs and dbo.itgr_exportlogs in a "
    "plant-local half-open window (at most 6 hours, max_rows 1-100) using "
    "O(log N) clustered primary-key id bounds; historical reads require "
    "INNOVA_INTEGRATION_LOGS opt-in and otherwise return source_unavailable "
    "with demo=false without demo fallback. Raw error text, response payloads, "
    "query parameters, URLs, IPs and hostnames are never selected or returned; "
    "only allowlisted structured fields, safe identifiers and remediation "
    "hints are exposed. device_alarm_errors classifies bounded alarm and "
    "device log evidence from dbo.base_alarmevents and dbo.base_devicelog "
    "(including flapping alarm rollups) in a bounded half-open window; "
    "historical reads require INNOVA_ALARM_LOGS opt-in and otherwise return "
    "source_unavailable with demo=false without demo fallback. Raw state "
    "descriptions, parameter values, device log info and addresses are never "
    "selected or returned, and no result proves live connectivity or root "
    "cause. In --demo both tools return deterministic synthetic data marked "
    "demo=true. "
    "incident_memory_search reads local append-only SQLite incident precedent "
    "from the path in INNOVA_INCIDENT_MEMORY_DB; outside --demo an unset or "
    "invalid path returns source_unavailable with demo=false and never falls "
    "back to demo, and a missing configured file returns no_matching_evidence "
    "without creating it. In --demo it returns deterministic synthetic "
    "confirmed precedent marked demo=true. incident_memory_record requires "
    "both INNOVA_INCIDENT_MEMORY_DB and truthy INNOVA_INCIDENT_MEMORY_WRITE; "
    "it refuses writes in --demo (source_unavailable, demo=true) and requires "
    "decided_by=human for confirmed or rejected decisions. Both tools warn "
    "that prior incident memory is historical precedent only, never proof of "
    "current root cause. "
    "playbook_search reads local append-only SQLite operational routing hints "
    "from INNOVA_PLAYBOOK_DB (latest human-confirmed revisions, with snapshot "
    "staleness when INNOVA_GRAPH_DB is readable) and never creates the file; "
    "outside --demo unset, invalid or missing sources return "
    "source_unavailable with demo=false without demo fallback. playbook_record "
    "requires both INNOVA_PLAYBOOK_DB and truthy INNOVA_PLAYBOOK_WRITE, "
    "refuses writes in --demo, and requires decided_by=human for confirmed or "
    "rejected decisions. Routes are local routing hints only and never prove "
    "live Innova state or authorize SQL execution. "
    "shift_schedule reads bounded historical shift and day-profile "
    "configuration metadata from dbo.proc_shifts, dbo.proc_dayprofiles, "
    "dbo.proc_dayprofilel and dbo.proc_sections; historical reads require "
    "INNOVA_SHIFTS opt-in and otherwise return source_unavailable with "
    "demo=false without demo fallback. In --demo it returns synthetic "
    "schedules marked demo=true. Output derives contiguous 24-hour shift "
    "windows and weekday section profiles and must be verified in live Innova "
    "before operational decisions. "
    "innova_graph_status reads read-only status of the local derived Innova "
    "Knowledge Graph snapshot from INNOVA_GRAPH_DB (local absolute SQLite file "
    "or current.json pointer manifest); it is strictly read-only and never "
    "creates or modifies files. Outside --demo unset, invalid, or missing "
    "sources return status source_unavailable with demo=false without demo "
    "fallback, directories/symlinks/corrupt or malformed sources return "
    "redacted source_error, and schema mismatch returns schema_incompatible. "
    "In --demo it returns a deterministic synthetic structural snapshot marked "
    "demo=true and never touches INNOVA_GRAPH_DB. The graph is a derived "
    "historical structural index that may be stale and never proves live "
    "runtime state or root cause. "
    "innova_graph_search searches the same local derived Innova Knowledge "
    "Graph snapshot read-only by bounded literal tokens and exact node_id or "
    "code lookup with kind, subsystem, tier, active_only and paging filters; "
    "it validates arguments before disk or environment access, never passes "
    "raw user text to FTS5 MATCH, never creates or modifies files, and echoes "
    "snapshot metadata with staleness warnings. In --demo it searches the "
    "deterministic synthetic mini-graph in memory marked demo=true and never "
    "touches INNOVA_GRAPH_DB. Outside --demo unset, invalid or missing "
    "sources return status source_unavailable with demo=false without demo "
    "fallback, schema mismatch returns schema_incompatible, and corrupt or "
    "unsafe sources return redacted source_error. "
    "innova_graph_neighbors returns bounded 1-hop adjacency around one node "
    "with out, in or both direction, relation type filters, inactive handling, "
    "deterministic edge ordering, self-loop reporting and max_edges bounds; it "
    "validates arguments before disk or environment access, never creates or "
    "modifies files, never leaves the local derived snapshot path or exception "
    "details in output, marks generic hubs by kind or degree, and reports a "
    "rebuild hint when the node is absent. In --demo it uses the synthetic "
    "mini-graph in memory marked demo=true without touching INNOVA_GRAPH_DB. "
    "innova_graph_impact runs bounded, cycle-safe, hub-gated directed "
    "multi-hop impact (reverse on impact_reverse edges or forward on "
    "impact_forward edges) or directed shortest-path search (with "
    "target_node_id on path_allowed edges); it never defaults to undirected, "
    "never expands generic hub kinds or high-degree hubs unless allow_hubs=true, "
    "records skipped hubs, caps depth, nodes, per-node fan-out and examined "
    "edges, reports nodes_omitted and truncated honestly, validates arguments "
    "before disk or environment access, never creates or modifies files, and "
    "returns the same read-only snapshot context and safety statuses as "
    "innova_graph_search. In --demo it runs the pure traversal over the "
    "synthetic mini-graph without touching INNOVA_GRAPH_DB. The graph is a "
    "derived historical structural index that may be stale and never proves "
    "live runtime state or root cause. For CLI vs MCP routing, preflight "
    "doctor, and export recipes (python -B -m innova_reader.cli), consult the "
    "innova-cli-vs-mcp and innova-magallanes-ops skills."
)


def _reject_boolean_as_invalid_int(value: Any) -> Any:
    # MCP argument models coerce booleans to integers; map them to an invalid
    # integer so typed validation rejects them instead of executing.
    return -1 if isinstance(value, bool) else value


_ToolInt = Annotated[int, BeforeValidator(_reject_boolean_as_invalid_int)]
# Preserve the raw JSON value so the tool validates booleans strictly instead
# of accepting pydantic's lax string/int-to-bool coercion.
_ToolBool = Annotated[Any, WithJsonSchema({"type": "boolean"})]

# ponytail: annotations + payload-preserving isError only; add outputSchema/structuredContent only when a typed client requires it
_ERROR_STATUSES = frozenset(
    {"source_error", "source_timeout", "source_unavailable", "unavailable", "error"}
)


def _wrap_tool_result(payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload
    is_error = bool(payload.get("error")) or (
        payload.get("status") in _ERROR_STATUSES
    )
    if not is_error:
        return payload
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=json.dumps(payload, indent=2, ensure_ascii=False),
            )
        ],
        is_error=True,
    )


def _tool_result(func: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return _wrap_tool_result(func(*args, **kwargs))

    return wrapper


def _accepts_log_filters(callable_obj: Callable[..., Any]) -> bool:
    try:
        parameters = inspect.signature(callable_obj).parameters.values()
    except (TypeError, ValueError):
        return True
    if any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    ):
        return True
    names = {parameter.name for parameter in parameters}
    return {"logtype", "obj_contains"} <= names


class Source(Protocol):
    def menu(self) -> Sequence[Node]: ...

    def form(self, guiitem: int | None) -> Sequence[Node]: ...

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]: ...

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]: ...

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None: ...

    def execute_readonly(
        self, statement: str, params: Sequence[Any] = (), *, max_rows: int = 100
    ) -> QueryResult: ...

    def material_lookup(
        self, request: plant_lookups.MaterialLookupRequest
    ) -> tuple[list[plant_lookups.MaterialRecord], bool]: ...

    def order_lookup(
        self, request: plant_lookups.OrderLookupRequest
    ) -> tuple[list[plant_lookups.OrderRecord], bool]: ...

    def lot_lookup(
        self, request: plant_lookups.LotLookupRequest
    ) -> tuple[list[plant_lookups.LotRecord], bool]: ...

    def product_360(
        self, request: product_360_domain.Product360Request
    ) -> dict[str, Any]: ...

    def lots_by_ids(
        self, lot_ids: Sequence[int]
    ) -> list[plant_lookups.LotRecord]: ...

    def orders_by_source_lots(
        self, lot_ids: Sequence[int]
    ) -> list[dict[str, Any]]: ...


class _Unconfigured:
    """Used when the operator did not opt in to a live database."""

    _detail = (
        "INNOVA_SERVER is not set; set it to read historico_magallanes, "
        "or start the server with --demo for synthetic data"
    )

    def menu(self) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def menu_index(self) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def item_xml(self, guiitems: Sequence[int]) -> dict[int, str | None]:
        raise CatalogUnavailable(self._detail)

    def form(self, guiitem: int | None) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]:
        raise CatalogUnavailable(self._detail)

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]:
        raise CatalogUnavailable(self._detail)

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None:
        raise CatalogUnavailable(self._detail)

    def execute_readonly(
        self, statement: str, params: Sequence[Any] = (), *, max_rows: int = 100
    ) -> QueryResult:
        raise CatalogUnavailable(self._detail)

    def material_lookup(
        self, request: plant_lookups.MaterialLookupRequest
    ) -> tuple[list[plant_lookups.MaterialRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def order_lookup(
        self, request: plant_lookups.OrderLookupRequest
    ) -> tuple[list[plant_lookups.OrderRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def lot_lookup(
        self, request: plant_lookups.LotLookupRequest
    ) -> tuple[list[plant_lookups.LotRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def product_360(
        self, request: product_360_domain.Product360Request
    ) -> dict[str, Any]:
        raise CatalogUnavailable(self._detail)

    def form_definition_bounded(self, guiitem: int) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def execute_approved_report(
        self, prepared: report_runner.PreparedReportRun
    ) -> Any:
        raise CatalogUnavailable(self._detail)

    def lots_by_ids(
        self, lot_ids: Sequence[int]
    ) -> list[plant_lookups.LotRecord]:
        raise CatalogUnavailable(self._detail)

    def orders_by_source_lots(
        self, lot_ids: Sequence[int]
    ) -> list[dict[str, Any]]:
        raise CatalogUnavailable(self._detail)

    def sap_packing_available(self) -> bool:
        return False

    def sap_packing_records(
        self, start: datetime, end: datetime, max_rows: int
    ) -> tuple[tuple[sap_packing.PackingIntegrationRecord, ...], bool]:
        raise CatalogUnavailable(self._detail)

    def system_log_errors_available(self) -> bool:
        return False

    def system_log_errors(
        self,
        start: datetime,
        end: datetime,
        max_rows: int,
        *,
        logtype: str = "all",
        obj_contains: str | None = None,
    ) -> tuple[list[pivot_diagnostics.SystemLogRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def integration_logs_available(self) -> bool:
        return False

    def integration_errors(
        self, request: observability.IntegrationErrorsRequest
    ) -> dict[str, Any]:
        raise CatalogUnavailable(self._detail)

    def alarm_logs_available(self) -> bool:
        return False

    def device_alarm_errors(
        self, request: observability.DeviceAlarmErrorsRequest
    ) -> dict[str, Any]:
        raise CatalogUnavailable(self._detail)

    def shift_schedule(self) -> dict[str, Any]:
        raise CatalogUnavailable(self._detail)


def _current_kg_snapshot_identity() -> tuple[int | None, str | None]:
    """Return the active local graph snapshot id and source hash, or Nones."""
    try:
        path = kg_model.resolve_graph_path()
    except Exception:
        return None, None
    if path is None:
        return None, None
    try:
        status = kg_sqlite.read_graph_status(path)
    except Exception:
        return None, None
    if not isinstance(status, Mapping):
        return None, None
    snapshot_id = status.get("snapshot_id")
    if (
        isinstance(snapshot_id, bool)
        or not isinstance(snapshot_id, int)
        or snapshot_id < 1
    ):
        snapshot_id = None
    source_hash = status.get("source_hash")
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(character not in "0123456789abcdef" for character in source_hash)
    ):
        source_hash = None
    return snapshot_id, source_hash


def build_server(source: Source) -> MCPServer:
    server = MCPServer(
        name="innova-reader", version=__version__, instructions=INSTRUCTIONS
    )
    observability_catalog = source

    def safe(action: Callable[[], dict]) -> dict:
        try:
            return action()
        except CatalogUnavailable as exc:
            return {"error": "catalog_unavailable", "detail": str(exc)}

    def menu_source() -> tuple[Sequence[Node], XmlLoader | None]:
        menu_index = getattr(source, "menu_index", None)
        item_xml = getattr(source, "item_xml", None)
        if callable(menu_index) and callable(item_xml):
            return menu_index(), item_xml
        return source.menu(), None

    def index_nodes() -> Sequence[Node]:
        menu_index = getattr(source, "menu_index", None)
        if callable(menu_index):
            return menu_index()
        return source.menu()

    @server.tool(
        description="Page the active Innova menu tree in display order, with depth and ancestry path.",
        annotations=ToolAnnotations(**TOOL_HINTS["menu_list"]),
    )
    @_tool_result
    def menu_list(page: int = 1, page_size: int = 25) -> dict:
        def action() -> dict:
            nodes, xml_loader = menu_source()
            return catalog.menu_page(
                nodes, page, page_size, xml_loader=xml_loader
            )

        return safe(action)

    @server.tool(
        description="Search active Innova menu nodes by display name or form class.",
        annotations=ToolAnnotations(**TOOL_HINTS["menu_search"]),
    )
    @_tool_result
    def menu_search(query: str, page: int = 1, page_size: int = 25) -> dict:
        def action() -> dict:
            nodes, xml_loader = menu_source()
            return catalog.menu_search(
                nodes, query, page, page_size, xml_loader=xml_loader
            )

        return safe(action)

    @server.tool(
        description=(
            "Resolve a shared form and its report fields from a form item id "
            "(guiitem) or a menu node id (guinode). gui is the row category "
            "and is not a form id."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["form_lookup"]),
    )
    @_tool_result
    def form_lookup(guiitem: int | None = None, guinode: int | None = None) -> dict:
        def resolve() -> dict:
            target = guiitem
            if target is None:
                if guinode is None:
                    return {
                        "error": "invalid_request",
                        "detail": "provide guiitem or guinode",
                    }
                nodes = [n for n in index_nodes() if n.guinode == guinode and n.active]
                if not nodes:
                    return {
                        "error": "not_found",
                        "detail": f"menu node {guinode} not found",
                    }
                if nodes[0].guiitem is None:
                    return {
                        "error": "not_a_form",
                        "detail": f"menu node {guinode} has no form",
                    }
                target = nodes[0].guiitem
            return catalog.form_view(source.form(target), target)

        return safe(resolve)

    @server.tool(
        description=(
            "Inspect the verified historical Cosecha definition for guiitem 285: "
            "typed lot and registration filters plus SQL SHA-256 and length. "
            "Full SQL requires local opt-in and include_sql=true; it is never executed."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["cosecha_definition"]),
    )
    @_tool_result
    def cosecha_definition(include_sql: bool = False) -> dict:
        def inspect() -> dict:
            try:
                definition = cosecha.resolve_verified_definition(
                    source.form(cosecha.COSECHA_GUIITEM)
                )
            except cosecha.CosechaDefinitionError as exc:
                return {"error": exc.code, "detail": str(exc)}
            spec = report_runner.APPROVED_EXECUTION_SPECS.get(
                cosecha.COSECHA_GUIITEM
            )
            return cosecha.definition_metadata(
                definition,
                include_sql=include_sql,
                exposure_allowed=cosecha.sql_disclosure_allowed(),
                approved_output_columns=(
                    spec.approved_output_columns if spec is not None else None
                ),
            )

        return safe(inspect)

    @server.tool(
        description=(
            "Execute the verified historical item 285 Cosecha SELECT with "
            "validated parameterized filters. Requires local INNOVA_COSECHA_RUN "
            "opt-in; accepts a server-local registration window and/or a lot, "
            "with a bounded row limit. Never returns SQL text."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["cosecha_run"]),
    )
    @_tool_result
    def cosecha_run(
        start: str | None = None,
        end: str | None = None,
        lot: _ToolInt | None = None,
        max_rows: _ToolInt = cosecha.DEFAULT_MAX_ROWS,
    ) -> dict:
        if not cosecha.sql_execution_allowed():
            return {
                "error": "execution_disabled",
                "detail": (
                    "Set INNOVA_COSECHA_RUN=1 to enable verified historical "
                    "Cosecha execution."
                ),
            }
        try:
            request = cosecha.parse_query_request(
                start=start, end=end, lot=lot, max_rows=max_rows
            )
        except cosecha.CosechaQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def execute() -> dict:
            try:
                definition = cosecha.resolve_verified_definition(
                    source.form(cosecha.COSECHA_GUIITEM)
                )
                prepared = cosecha.prepare_verified_query(definition, request)
            except cosecha.CosechaDefinitionError as exc:
                return {"error": exc.code, "detail": str(exc)}
            result = source.execute_readonly(
                prepared.sql, prepared.params, max_rows=request.max_rows
            )
            return {
                "guiitem": cosecha.COSECHA_GUIITEM,
                "sql_sha256": prepared.sql_sha256,
                "filters": {
                    "start": (
                        request.start.isoformat()
                        if request.start is not None
                        else None
                    ),
                    "end": (
                        request.end.isoformat() if request.end is not None else None
                    ),
                    "lot": request.lot,
                    "timezone": "server_local",
                },
                "columns": list(result.columns),
                "rows": [dict(row) for row in result.rows],
                "row_count": len(result.rows),
                "max_rows": request.max_rows,
                "truncated": result.truncated,
                "warning": (
                    "Read-only historical NOLOCK query; not a transactional "
                    "snapshot and UI parity is pending."
                ),
            }

        return safe(execute)

    @server.tool(
        description=(
            "Page read-only SQL Server table metadata from sys.tables with "
            "optional schema and table-name filters. Metadata only; there is "
            "no arbitrary SQL endpoint."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["sql_tables"]),
    )
    @_tool_result
    def sql_tables(
        query: str | None = None,
        schema: str | None = None,
        page: _ToolInt = 1,
        page_size: _ToolInt = sql_catalog.DEFAULT_TABLES_PAGE_SIZE,
    ) -> dict:
        try:
            request = sql_catalog.parse_tables_request(
                query=query, schema=schema, page=page, page_size=page_size
            )
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            tables, has_more = source.sql_tables(
                schema=request.schema,
                query=request.query,
                page=request.page,
                page_size=request.page_size,
            )
            return sql_catalog.tables_view(tables, request, has_more=has_more)

        return safe(action)

    @server.tool(
        description=(
            "Read read-only SQL Server column metadata for one table from "
            "sys.columns, with bounded pagination."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["sql_columns"]),
    )
    @_tool_result
    def sql_columns(
        table: str,
        schema: str = sql_catalog.DEFAULT_SCHEMA,
        page: _ToolInt = 1,
        page_size: _ToolInt = sql_catalog.DEFAULT_COLUMNS_PAGE_SIZE,
    ) -> dict:
        try:
            request = sql_catalog.parse_columns_request(
                schema=schema, table=table, page=page, page_size=page_size
            )
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            columns = source.sql_columns(schema=request.schema, table=request.table)
            try:
                return sql_catalog.columns_view(columns, request)
            except sql_catalog.SqlCatalogError as exc:
                return {"error": exc.code, "detail": str(exc)}

        return safe(action)

    @server.tool(
        description=(
            "Return an approximate row count for one table from "
            "sys.partitions (index_id IN (0, 1)), not an exact COUNT(*)."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["sql_count"]),
    )
    @_tool_result
    def sql_count(
        table: str,
        schema: str = sql_catalog.DEFAULT_SCHEMA,
    ) -> dict:
        try:
            target = sql_catalog.parse_table_target(schema=schema, table=table)
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            row_count = source.sql_count(schema=target.schema, table=target.table)
            try:
                return sql_catalog.count_view(row_count, target)
            except sql_catalog.SqlCatalogError as exc:
                return {"error": exc.code, "detail": str(exc)}

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica materials with optional "
            "packaging lines. Bounded, parameterized lookup; verify live "
            "Innova before operational changes."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["material_lookup"]),
    )
    @_tool_result
    def material_lookup(
        query: str | None = None,
        code: str | None = None,
        material: _ToolInt | None = None,
        active_only: bool = True,
        include_packaging: bool = True,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_material_request(
                material=material,
                code=code,
                query=query,
                active_only=active_only,
                include_packaging=include_packaging,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.material_lookup(request)
            return plant_lookups.materials_view(
                records, request, has_more=has_more
            )

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica production orders with "
            "optional bounded order lines. Bounded, parameterized lookup; "
            "verify live Innova before operational changes."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["order_lookup"]),
    )
    @_tool_result
    def order_lookup(
        code: str | None = None,
        order: _ToolInt | None = None,
        material: _ToolInt | None = None,
        material_code: str | None = None,
        query: str | None = None,
        active_only: bool = True,
        include_lines: bool = True,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_order_request(
                order=order,
                code=code,
                material=material,
                material_code=material_code,
                query=query,
                active_only=active_only,
                include_lines=include_lines,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.order_lookup(request)
            return plant_lookups.orders_view(
                records, request, has_more=has_more
            )

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica lots, newest first. Bounded, "
            "parameterized lookup; verify live Innova before operational "
            "changes."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["lot_lookup"]),
    )
    @_tool_result
    def lot_lookup(
        lot: _ToolInt | None = None,
        code: str | None = None,
        query: str | None = None,
        active_only: bool = False,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_lot_request(
                lot=lot,
                code=code,
                query=query,
                active_only=active_only,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.lot_lookup(request)
            return plant_lookups.lots_view(records, request, has_more=has_more)

        return safe(action)

    @server.tool(
        description=(
            "Build a curated read-only Product 360 view for one material "
            "selected by material_id or exact code: material master and BOM "
            "header, bounded packaging lines, separate customer product "
            "overrides (proc_materialc), content specifications "
            "(proc_contentspecs) and label layout metadata summaries "
            "(proc_layouts; metadata only, never XML or binary). Ambiguous "
            "codes return candidates without reading children. Verify live "
            "Innova before operational changes."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["product_360"]),
    )
    @_tool_result
    def product_360(
        material_id: _ToolInt | None = None,
        code: str | None = None,
        customer_id: _ToolInt | None = None,
        include_packaging: _ToolBool = True,
        include_content_specs: _ToolBool = True,
        include_layouts: _ToolBool = False,
        max_children: _ToolInt = product_360_domain.DEFAULT_MAX_CHILDREN,
    ) -> dict:
        try:
            request = product_360_domain.validate_product_360_request(
                material_id=material_id,
                code=code,
                customer_id=customer_id,
                include_packaging=include_packaging,
                include_content_specs=include_content_specs,
                include_layouts=include_layouts,
                max_children=max_children,
            )
        except product_360_domain.Product360ValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        def action() -> dict:
            return source.product_360(request)

        return safe(action)

    @server.tool(
        description=(
            "Statically analyze the embedded SQL definition of a shared form "
            "item (guiitem) or menu node (guinode): statement kind, tables, "
            "filters, metrics, findings and SHA-256 optimization status. "
            "Generic across forms; never returns or executes SQL text."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["report_analyze"]),
    )
    @_tool_result
    def report_analyze(
        guiitem: _ToolInt | None = None, guinode: _ToolInt | None = None
    ) -> dict:
        def resolve() -> dict:
            target = guiitem
            if target is None:
                if guinode is None:
                    return {
                        "error": "invalid_request",
                        "detail": "provide guiitem or guinode",
                    }
                if (
                    isinstance(guinode, bool)
                    or not isinstance(guinode, int)
                    or guinode < 1
                ):
                    return {
                        "error": "invalid_request",
                        "detail": "guinode must be a positive integer",
                    }
                nodes = [
                    n for n in index_nodes() if n.guinode == guinode and n.active
                ]
                if not nodes:
                    return {
                        "error": "not_found",
                        "detail": f"menu node {guinode} not found",
                    }
                if nodes[0].guiitem is None:
                    return {
                        "error": "not_a_form",
                        "detail": f"menu node {guinode} has no form",
                    }
                target = nodes[0].guiitem
            elif (
                isinstance(target, bool)
                or not isinstance(target, int)
                or target < 1
            ):
                return {
                    "error": "invalid_request",
                    "detail": "guiitem must be a positive integer",
                }
            resolved_nodes = list(source.form(target))
            try:
                extracted = report_engine.extract_report_from_nodes(
                    resolved_nodes, guiitem=target
                )
                analysis = report_engine.analyze_report_sql(
                    extracted.sql,
                    guiitem=target,
                    filters=extracted.filters,
                )
            except report_engine.ReportEngineError as exc:
                return {"error": exc.code, "detail": str(exc)}
            spec = report_runner.APPROVED_EXECUTION_SPECS.get(target)
            approved_columns = (
                spec.approved_output_columns
                if (
                    spec is not None
                    and analysis.approved_variant is not None
                    and analysis.optimization_status == "verified_available"
                    and analysis.sql_sha256 == spec.approved_source_sha256
                )
                else None
            )
            return report_engine.analysis_view(
                analysis,
                nodes=[node.guinode for node in resolved_nodes],
                approved_output_columns=approved_columns,
            )

        return safe(resolve)

    @server.tool(
        description=(
            "Run the verified historical item 285 Cosecha SELECT after local "
            "INNOVA_COSECHA_RUN opt-in and join its rows one-to-one by lot with "
            "lot master records and pre-aggregated order lines. Refuses grain "
            "fan-out; never returns SQL text."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["lot_cross_report"]),
    )
    @_tool_result
    def lot_cross_report(
        start: str | None = None,
        end: str | None = None,
        lot: _ToolInt | None = None,
        max_rows: _ToolInt = cosecha.DEFAULT_MAX_ROWS,
    ) -> dict:
        if not cosecha.sql_execution_allowed():
            return {
                "error": "execution_disabled",
                "detail": (
                    "Set INNOVA_COSECHA_RUN=1 to enable verified historical "
                    "Cosecha execution."
                ),
            }
        try:
            request = cosecha.parse_query_request(
                start=start, end=end, lot=lot, max_rows=max_rows
            )
        except cosecha.CosechaQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def execute() -> dict:
            try:
                definition = cosecha.resolve_verified_definition(
                    source.form(cosecha.COSECHA_GUIITEM)
                )
                prepared = cosecha.prepare_verified_query(definition, request)
            except cosecha.CosechaDefinitionError as exc:
                return {"error": exc.code, "detail": str(exc)}
            result = source.execute_readonly(
                prepared.sql, prepared.params, max_rows=request.max_rows
            )
            cosecha_rows = [dict(row) for row in result.rows]
            lot_ids: list[int] = []
            for row in cosecha_rows:
                value = row.get("lot")
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value > 0
                    and value not in lot_ids
                ):
                    lot_ids.append(value)
            lot_rows = [
                asdict(record) for record in source.lots_by_ids(lot_ids)
            ]
            try:
                source_order_rows = source.orders_by_source_lots(lot_ids)
                if len(source_order_rows) > MAX_ORDER_LINE_ROWS:
                    raise OrderLineLimitError()
                order_rows = report_engine.aggregate_orders_by_lot(
                    source_order_rows
                )
            except OrderLineLimitError as exc:
                return {"error": exc.code, "detail": str(exc)}
            try:
                joined_lots = report_engine.join_by_grain(
                    cosecha_rows,
                    lot_rows,
                    key_column="lot",
                    join_type="left",
                    left_name="cosecha",
                    right_name="lot_master",
                )
                joined_orders = report_engine.join_by_grain(
                    joined_lots.rows,
                    order_rows,
                    key_column="lot",
                    join_type="left",
                    left_name="cosecha_lot",
                    right_name="orders",
                )
            except report_engine.ReportEngineError as exc:
                return {"error": exc.code, "detail": str(exc)}

            rows: list[dict] = []
            matched_lot_master = 0
            lots_with_orders = 0
            for row in joined_orders.rows:
                base = row["cosecha_lot"]
                lot_master = base.get("lot_master")
                orders = row.get("orders")
                if lot_master is not None:
                    matched_lot_master += 1
                if orders is not None:
                    lots_with_orders += 1
                rows.append(
                    {
                        "lot": row["lot"],
                        "cosecha": base.get("cosecha"),
                        "lot_master": lot_master,
                        "orders": orders,
                        "has_cosecha": bool(base.get("has_cosecha")),
                        "has_lot_master": bool(base.get("has_lot_master")),
                        "has_orders": bool(row.get("has_orders")),
                    }
                )
            return {
                "guiitem": cosecha.COSECHA_GUIITEM,
                "sql_sha256": prepared.sql_sha256,
                "filters": {
                    "start": (
                        request.start.isoformat()
                        if request.start is not None
                        else None
                    ),
                    "end": (
                        request.end.isoformat()
                        if request.end is not None
                        else None
                    ),
                    "lot": request.lot,
                    "timezone": "server_local",
                },
                "grain": "lot",
                "row_count": len(rows),
                "max_rows": request.max_rows,
                "truncated": result.truncated,
                "summary": {
                    "matched_lot_master": matched_lot_master,
                    "lots_with_orders": lots_with_orders,
                },
                "rows": rows,
                "warning": CROSS_REPORT_WARNING,
            }

        return safe(execute)

    @server.tool(
        description=(
            "Search bounded plant-local scale script-error evidence in a "
            "half-open ISO-8601 window with explicit -03:00 offset (start < "
            "end, at most 6 hours). max_rows is 1-100, default 50. Historical "
            "base_log reads require INNOVA_SCALE_LOGS opt-in; otherwise "
            "returns source_unavailable and never falls back to demo. In "
            "--demo returns deterministic synthetic Spanish script-error "
            "evidence marked demo=true. Raw messages and SQL are never "
            "returned."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["scale_incident_search"]),
    )
    @_tool_result
    def scale_incident_search(
        start: str,
        end: str,
        max_rows: _ToolInt = incidents.DEFAULT_MAX_ROWS,
    ) -> dict:
        scale_events = getattr(source, "scale_events", None)
        source_callable = scale_events if callable(scale_events) else None
        if source_callable is not None:
            availability = getattr(source, "scale_events_available", None)
            if callable(availability) and not availability():
                source_callable = None
        try:
            result = incidents.search_incidents(
                source_callable, start, end, max_rows
            )
        except incidents.IncidentQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}
        result["demo"] = bool(getattr(source, "is_demo", False))
        return result

    @server.tool(
        description=(
            "Correlate one scale script-error event_ref (canonical positive "
            "SQL integer string from scale_incident_search) with bounded "
            "historical station initialization and device evidence up to "
            "lookback_hours (integer 1-24) before the event. Outside --demo it "
            "requires both scale log and device historical opt-ins and "
            "otherwise returns status source_unavailable without demo "
            "fallback. Returns the domain correlation under a separate key as "
            "indirect historical evidence only; never returns the raw source "
            "mapping, raw messages, a specific box, a successful print, live "
            "connectivity or root cause. In --demo links the explicit "
            "synthetic numeric event example 1042."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["scale_incident_context"]),
    )
    @_tool_result
    def scale_incident_context(
        event_ref: str,
        lookback_hours: _ToolInt,
    ) -> dict:
        if (
            not isinstance(event_ref, str)
            or not event_ref
            or len(event_ref) > 10
            or not event_ref.isascii()
            or not event_ref.isdigit()
            or event_ref[0] == "0"
        ):
            return {
                "error": "invalid_event_ref",
                "detail": (
                    "event_ref must be a canonical positive SQL integer string"
                ),
            }
        event_ref_number = int(event_ref)
        if not 1 <= event_ref_number <= SQL_INT_MAX:
            return {
                "error": "invalid_event_ref",
                "detail": (
                    "event_ref must be a canonical positive SQL integer string"
                ),
            }
        if (
            isinstance(lookback_hours, bool)
            or not isinstance(lookback_hours, int)
            or not 1 <= lookback_hours <= MAX_SCALE_CONTEXT_LOOKBACK_HOURS
        ):
            return {
                "error": "invalid_lookback_hours",
                "detail": (
                    "lookback_hours must be an integer between 1 and "
                    f"{MAX_SCALE_CONTEXT_LOOKBACK_HOURS}"
                ),
            }
        demo = bool(getattr(source, "is_demo", False))

        def result(
            status: str, correlation: dict | None = None
        ) -> dict:
            return {
                "status": status,
                "demo": demo,
                "event_ref": event_ref,
                "lookback_hours": lookback_hours,
                "correlation": correlation,
                "warning": SCALE_CONTEXT_WARNING,
            }

        context_callable = getattr(source, "scale_context", None)
        if not callable(context_callable):
            return result("source_unavailable")
        if not demo:
            for gate_name in (
                "scale_events_available",
                "device_status_available",
            ):
                gate = getattr(source, gate_name, None)
                if not callable(gate):
                    return result("source_unavailable")
                try:
                    allowed = bool(gate())
                except Exception:
                    return result("source_unavailable")
                if not allowed:
                    return result("source_unavailable")
        try:
            mapping = context_callable(
                event_ref_number, lookback_hours
            )
        except TimeoutError:
            return result("source_timeout")
        except Exception:
            return result("source_error")
        if mapping is None:
            return result("not_found")
        if not isinstance(mapping, Mapping):
            return result("source_error")
        try:
            correlation = scale_correlation.correlate_scale(**mapping)
            if not isinstance(correlation, Mapping):
                return result("source_error")
            normalized = dict(correlation)
        except TimeoutError:
            return result("source_timeout")
        except Exception:
            return result("source_error")
        return result("ok", normalized)

    @server.tool(
        description=(
            "List passive historical device configuration from dbo.base_devices "
            "with optional name fragment (query), exact positive device_id, "
            "include_inactive (default false), keyset after_id (default 0) and "
            "max_rows 1-100 (default 25). Historical reads require "
            "INNOVA_DEVICES opt-in; otherwise returns source_unavailable and "
            "never falls back to demo. active is configuration, not "
            "connectivity; no device is contacted. Addresses are omitted "
            "unless INNOVA_DEVICE_ADDRESSES opt-in is set, and only validated "
            "IPv4 values are ever exposed."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["device_inventory"]),
    )
    @_tool_result
    def device_inventory(
        query: str | None = None,
        device_id: _ToolInt | None = None,
        include_inactive: bool = False,
        after_id: _ToolInt = 0,
        max_rows: _ToolInt = devices.DEFAULT_MAX_ROWS,
    ) -> dict:
        source_callable = getattr(source, "device_inventory", None)
        if callable(source_callable):
            availability = getattr(source, "device_inventory_available", None)
            if callable(availability) and not availability():
                source_callable = None
        else:
            source_callable = None
        try:
            return devices.device_inventory(
                source_callable,
                query=query,
                device_id=device_id,
                include_inactive=include_inactive,
                after_id=after_id,
                max_rows=max_rows,
                expose_addresses=devices.device_addresses_allowed(),
                demo=bool(getattr(source, "is_demo", False)),
            )
        except devices.DeviceInventoryError as exc:
            return {"error": exc.code, "detail": str(exc)}

    @server.tool(
        description=(
            "Read passive historical evidence for one device_id (positive SQL "
            "integer) from the replica: device master row, allowlisted "
            "untimestamped printer snapshot category and latest event log "
            "entry. Historical reads require INNOVA_DEVICES opt-in; otherwise "
            "returns status unavailable with error code source_unavailable and "
            "never falls back to demo. Unknown devices return not_found; no "
            "device is contacted and no result proves live connectivity or "
            "diagnoses fault codes. In --demo returns synthetic evidence "
            "marked demo=true. Raw printer text, event info and addresses are "
            "never returned."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["device_status"]),
    )
    @_tool_result
    def device_status(device_id: _ToolInt) -> dict:
        source_callable = getattr(source, "device_status", None)
        if callable(source_callable):
            availability = getattr(source, "device_status_available", None)
            if callable(availability) and not availability():
                source_callable = None
        else:
            source_callable = None
        try:
            result = get_device_status(source_callable, device_id)
        except DeviceStatusError as exc:
            return {"error": exc.code, "detail": str(exc)}
        result["demo"] = bool(getattr(source, "is_demo", False))
        return result

    @server.tool(
        description=(
            "Detect, summarize minute-by-minute, and classify SAP packing "
            "integration rejections from dbo.proc_packs in a bounded "
            "plant-local half-open ISO-8601 window with explicit -03:00 "
            "offset (start < end, at most 6 hours). max_rows is 1-2000, "
            "default 500. Summarizes OK, rejected and other packs by reason, "
            "station and minute without exposing raw status text, SOAP XML, "
            "barcodes or usernames. Historical reads require INNOVA_SAP_PACKING "
            "opt-in; otherwise returns source_unavailable with demo=false and "
            "never falls back to demo. Does not prove a hardware or cable "
            "fault."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["sap_packing_incidents"]),
    )
    @_tool_result
    def sap_packing_incidents(
        start: str,
        end: str,
        max_rows: _ToolInt = sap_packing.DEFAULT_MAX_ROWS,
    ) -> dict:
        try:
            request = sap_packing.parse_sap_packing_request(
                start=start, end=end, max_rows=max_rows
            )
        except sap_packing.SapPackingError as exc:
            return {"error": exc.code, "detail": str(exc)}

        demo = bool(getattr(source, "is_demo", False))

        def failure(status: str, demo_value: bool) -> dict:
            return {
                "status": status,
                "demo": demo_value,
                "classification": "unavailable",
                "total_packs": 0,
                "warning": sap_packing.SAP_PACKING_WARNING,
            }

        records_callable = getattr(source, "sap_packing_records", None)
        if not callable(records_callable):
            return failure("source_unavailable", False)
        if not demo:
            availability = getattr(source, "sap_packing_available", None)
            if not callable(availability):
                return failure("source_unavailable", False)
            try:
                allowed = bool(availability())
            except Exception:
                return failure("source_unavailable", False)
            if not allowed:
                return failure("source_unavailable", False)
        try:
            records, truncated = records_callable(
                request.start, request.end, request.max_rows
            )
            result = sap_packing.analyze_sap_packing(
                records, request=request, truncated=truncated
            )
        except TimeoutError:
            return failure("source_timeout", demo)
        except Exception:
            return failure("source_error", demo)
        result["demo"] = demo
        return result

    @server.tool(
        description=(
            "Inspect read-only PivotGrid/StandardReport metadata for one "
            "positive SQL integer guiitem: shared menu nodes, SQL metadata "
            "(hashes, tables, filters), GridLayout fields where a missing "
            "Area defaults to FilterArea, GridColumns/PivotGridFieldSetup, "
            "YieldColumnCalculations, ScriptSetup and deterministic static "
            "findings. Raw SQL and script text are returned only when BOTH "
            "include_source=true and local INNOVA_REPORT_REVEAL_SOURCE opt-in "
            "are set. DTD/ENTITY XML is rejected; errors never echo raw XML."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["report_pivot_inspect"]),
    )
    @_tool_result
    def report_pivot_inspect(
        guiitem: _ToolInt, include_source: _ToolBool = False
    ) -> dict:
        try:
            pivot_diagnostics.validate_inspect_arguments(
                guiitem=guiitem, include_source=include_source
            )
        except pivot_diagnostics.PivotDiagnosticsError as exc:
            return {"error": exc.code, "detail": str(exc)}
        reveal_source = pivot_diagnostics.report_source_reveal_allowed()

        def action() -> dict:
            form_nodes = list(source.form(guiitem))
            menu_index = getattr(source, "menu_index", None)
            menu = getattr(source, "menu", None)
            if callable(menu_index):
                menu_loader = menu_index
            elif callable(menu):
                menu_loader = menu
            else:
                menu_loader = None
            menu_nodes: list[Node] = []
            if menu_loader is not None:
                try:
                    menu_nodes = list(menu_loader())
                except AttributeError:
                    menu_nodes = []
            combined = list(
                {
                    node.guinode: node
                    for node in [*menu_nodes, *form_nodes]
                }.values()
            )
            result = pivot_diagnostics.inspect_pivot_report(
                combined,
                guiitem=guiitem,
                include_source=include_source,
                reveal_source=reveal_source,
            )
            result["demo"] = bool(getattr(source, "is_demo", False))
            result["warning"] = pivot_diagnostics.PIVOT_DIAGNOSTICS_WARNING
            return result

        try:
            return safe(action)
        except pivot_diagnostics.PivotDiagnosticsError as exc:
            return {"error": exc.code, "detail": str(exc)}

    @server.tool(
        description=(
            "Classify bounded Innova system error and warning signatures from "
            "dbo.base_log in a plant-local half-open ISO-8601 window with "
            "explicit -03:00 offset (start < end, at most 6 hours). category "
            "is one of all, pivot_script, ws_export, query, ui_criteria, "
            "ui_plugin, server_internal, scale_script or other; logtype is "
            "one of all, error, warning or info; optional obj_contains is 1-"
            "120 characters; max_rows is 1-100, default 50. Returns only "
            "allowlisted structured fields (severity, category, error_code, "
            "hostname-stripped application_name, safe obj_component, exception "
            "and event args tokens, missing attribute, staging record id and "
            "remediation hint); raw message, raw info stack traces, computer, "
            "username and workstation hostnames are never selected or "
            "returned. Historical reads use an O(log N) clustered-PK id-bound "
            "seek and require INNOVA_SYSTEM_LOGS opt-in; otherwise they "
            "return source_unavailable with demo=false without demo fallback."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["innova_log_errors"]),
    )
    @_tool_result
    def innova_log_errors(
        start: str,
        end: str,
        category: str = "all",
        logtype: str = "all",
        obj_contains: str | None = None,
        max_rows: _ToolInt = pivot_diagnostics.DEFAULT_ERROR_MAX_ROWS,
    ) -> dict:
        try:
            request = pivot_diagnostics.parse_system_log_errors_request(
                start=start,
                end=end,
                category=category,
                logtype=logtype,
                obj_contains=obj_contains,
                max_rows=max_rows,
            )
        except pivot_diagnostics.PivotDiagnosticsQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        demo = bool(getattr(source, "is_demo", False))

        def failure(status: str, demo_value: bool) -> dict:
            return {
                "status": status,
                "demo": demo_value,
                "start": request.start.isoformat(),
                "end": request.end.isoformat(),
                "category": request.category,
                "logtype": request.logtype,
                "obj_contains": request.obj_contains,
                "max_rows": request.max_rows,
                "half_open": True,
                "event_count": 0,
                "events": [],
                "truncated": False,
                "summary_by_category": {},
                "summary_by_error_code": {},
                "warning": pivot_diagnostics.SYSTEM_LOG_WARNING,
            }

        records_callable = getattr(source, "system_log_errors", None)
        if not callable(records_callable):
            return failure("source_unavailable", False)
        if not demo:
            availability = getattr(source, "system_log_errors_available", None)
            if not callable(availability):
                return failure("source_unavailable", False)
            try:
                allowed = bool(availability())
            except Exception:
                return failure("source_unavailable", False)
            if not allowed:
                return failure("source_unavailable", False)
        try:
            if _accepts_log_filters(records_callable):
                records, truncated = records_callable(
                    request.start,
                    request.end,
                    request.max_rows,
                    logtype=request.logtype,
                    obj_contains=request.obj_contains,
                )
            else:
                records, truncated = records_callable(
                    request.start, request.end, request.max_rows
                )
            result = pivot_diagnostics.classify_system_log_errors(
                records, request, truncated=truncated
            )
        except TimeoutError:
            return failure("source_timeout", demo)
        except Exception:
            return failure("source_error", demo)
        result["demo"] = demo
        return result

    @server.tool(
        description=(
            "Classify bounded Innova integration log evidence from "
            "dbo.itgr_wsstaging, dbo.itgr_importlogs and dbo.itgr_exportlogs "
            "in a plant-local half-open ISO-8601 window with explicit -03:00 "
            "offset (start < end, at most 6 hours). source is one of all, "
            "ws_staging, import_logs or export_logs; only_failures defaults to "
            "true; optional export_type and handler_id are positive SQL "
            "integers; max_rows is 1-100, default 50. Returns allowlisted "
            "structured summaries, safe classified events and remediation "
            "hints; raw error text, response payloads, query parameters, "
            "URLs, IPs and hostnames are never selected or returned. "
            "Historical reads use O(log N) clustered-PK id bounds and require "
            "INNOVA_INTEGRATION_LOGS opt-in; otherwise they return "
            "source_unavailable with demo=false without demo fallback."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["integration_errors"]),
    )
    @_tool_result
    def integration_errors(
        start: str,
        end: str,
        source: str = "all",
        only_failures: _ToolBool = True,
        export_type: _ToolInt | None = None,
        handler_id: _ToolInt | None = None,
        max_rows: _ToolInt = observability.DEFAULT_MAX_ROWS,
    ) -> dict:
        try:
            request = observability.parse_integration_errors_request(
                start=start,
                end=end,
                source=source,
                only_failures=only_failures,
                export_type=export_type,
                handler_id=handler_id,
                max_rows=max_rows,
            )
        except observability.ObservabilityQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        demo = bool(getattr(observability_catalog, "is_demo", False))

        def failure(status: str, demo_value: bool) -> dict:
            return {
                "status": status,
                "demo": demo_value,
                "start": request.start.isoformat(),
                "end": request.end.isoformat(),
                "source": request.source,
                "only_failures": request.only_failures,
                "export_type": request.export_type,
                "handler_id": request.handler_id,
                "max_rows": request.max_rows,
                "half_open": True,
                "ws_staging_summary": [],
                "ws_events": [],
                "import_events": [],
                "export_events": [],
                "import_summary_by_error_code": {},
                "import_summary_by_handler": {},
                "export_summary_by_error_code": {},
                "totals": {
                    "ws_summary_rows": 0,
                    "ws_events": 0,
                    "import_events": 0,
                    "export_events": 0,
                    "events": 0,
                },
                "truncated": False,
                "warning": observability.INTEGRATION_LOG_WARNING,
            }

        reader = getattr(observability_catalog, "integration_errors", None)
        if not callable(reader):
            return failure("source_unavailable", False)
        if not demo:
            availability = getattr(
                observability_catalog,
                "integration_logs_available",
                None,
            )
            if not callable(availability):
                return failure("source_unavailable", False)
            try:
                allowed = bool(availability())
            except Exception:
                return failure("source_unavailable", False)
            if not allowed:
                return failure("source_unavailable", False)
        try:
            payload = reader(request)
            if not isinstance(payload, Mapping):
                return failure("source_error", demo)
            result = observability.analyze_integration_errors(
                ws_summary=payload.get("ws_summary") or (),
                ws_records=payload.get("ws_records") or (),
                import_records=payload.get("import_records") or (),
                export_records=payload.get("export_records") or (),
                request=request,
                truncated=bool(payload.get("truncated", False)),
            )
        except TimeoutError:
            return failure("source_timeout", demo)
        except Exception:
            return failure("source_error", demo)
        result["demo"] = demo
        return result

    @server.tool(
        description=(
            "Classify bounded Innova device and alarm log evidence from "
            "dbo.base_alarmevents and dbo.base_devicelog in a plant-local "
            "half-open ISO-8601 window with explicit -03:00 offset (start < "
            "end, at most 6 hours). source is one of all, alarms or "
            "device_log; only_active_alarms defaults to false; optional "
            "device_id and alarm_id are positive SQL integers; max_rows is "
            "1-100, default 50. Returns allowlisted alarm rollups with "
            "flapping detection, allowlisted state categories, device "
            "rollups and bounded events; raw state descriptions, parameter "
            "values, device log info, addresses, IPs and hostnames are never "
            "selected or returned, and no result proves live connectivity or "
            "root cause. Historical reads use O(log N) clustered-PK id bounds "
            "and require INNOVA_ALARM_LOGS opt-in; otherwise they return "
            "source_unavailable with demo=false without demo fallback."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["device_alarm_errors"]),
    )
    @_tool_result
    def device_alarm_errors(
        start: str,
        end: str,
        source: str = "all",
        only_active_alarms: _ToolBool = False,
        device_id: _ToolInt | None = None,
        alarm_id: _ToolInt | None = None,
        max_rows: _ToolInt = observability.DEFAULT_MAX_ROWS,
    ) -> dict:
        try:
            request = observability.parse_device_alarm_errors_request(
                start=start,
                end=end,
                source=source,
                only_active_alarms=only_active_alarms,
                device_id=device_id,
                alarm_id=alarm_id,
                max_rows=max_rows,
            )
        except observability.ObservabilityQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        demo = bool(getattr(observability_catalog, "is_demo", False))

        def failure(status: str, demo_value: bool) -> dict:
            return {
                "status": status,
                "demo": demo_value,
                "start": request.start.isoformat(),
                "end": request.end.isoformat(),
                "source": request.source,
                "only_active_alarms": request.only_active_alarms,
                "device_id": request.device_id,
                "alarm_id": request.alarm_id,
                "max_rows": request.max_rows,
                "half_open": True,
                "alarm_rollups": [],
                "alarm_events": [],
                "device_rollups": [],
                "device_events": [],
                "totals": {
                    "alarms": 0,
                    "alarm_events": 0,
                    "devices": 0,
                    "device_events": 0,
                },
                "truncated": False,
                "warning": observability.ALARM_LOG_WARNING,
            }

        reader = getattr(observability_catalog, "device_alarm_errors", None)
        if not callable(reader):
            return failure("source_unavailable", False)
        if not demo:
            availability = getattr(
                observability_catalog, "alarm_logs_available", None
            )
            if not callable(availability):
                return failure("source_unavailable", False)
            try:
                allowed = bool(availability())
            except Exception:
                return failure("source_unavailable", False)
            if not allowed:
                return failure("source_unavailable", False)
        try:
            payload = reader(request)
            if not isinstance(payload, Mapping):
                return failure("source_error", demo)
            result = observability.analyze_device_alarm_errors(
                alarm_records=payload.get("alarm_records") or (),
                device_records=payload.get("device_records") or (),
                request=request,
                truncated=bool(payload.get("truncated", False)),
            )
        except TimeoutError:
            return failure("source_timeout", demo)
        except Exception:
            return failure("source_error", demo)
        result["demo"] = demo
        return result

    @server.tool(
        description=(
            "Search local append-only SQLite incident memory precedent for "
            "human-confirmed latest revisions by optional case_id, component, "
            "operation or error_code; include_history=true (requires case_id) "
            "also lists all revisions for that case. max_rows is 1-200, "
            "default 50. Read-only and never creates the database file. "
            "Outside --demo requires INNOVA_INCIDENT_MEMORY_DB and returns "
            "source_unavailable without demo fallback when unset or invalid. "
            "In --demo returns deterministic synthetic confirmed precedent "
            "marked demo=true. Prior precedent is historical only and never "
            "proves the current root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["incident_memory_search"]),
    )
    @_tool_result
    def incident_memory_search(
        case_id: str | None = None,
        component: str | None = None,
        operation: str | None = None,
        error_code: str | None = None,
        include_history: bool = False,
        max_rows: _ToolInt = incident_memory.DEFAULT_SEARCH_LIMIT,
    ) -> dict:
        try:
            request = incident_memory.parse_search_request(
                case_id=case_id,
                component=component,
                operation=operation,
                error_code=error_code,
                include_history=include_history,
                max_rows=max_rows,
            )
        except incident_memory.IncidentMemoryValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = incident_memory.INCIDENT_MEMORY_WARNING
        demo = bool(getattr(source, "is_demo", False))

        def view(payload: dict, *, demo_value: bool) -> dict:
            return {
                "status": payload["status"],
                "demo": demo_value,
                "items": payload["items"],
                "history": payload["history"],
                "truncated": payload["truncated"],
                "warning": warning,
            }

        if demo:
            return view(search_demo_incident_memory(request), demo_value=True)

        try:
            db_path = incident_memory.incident_memory_db_path()
        except incident_memory.IncidentMemoryValidationError:
            db_path = None
        if db_path is None:
            return {
                "status": "source_unavailable",
                "demo": False,
                "items": [],
                "history": [],
                "truncated": False,
                "warning": warning,
            }
        try:
            result = incident_memory.search_store_readonly(db_path, request)
        except Exception:
            return {
                "status": "source_error",
                "demo": False,
                "items": [],
                "history": [],
                "truncated": False,
                "warning": warning,
            }
        return view(result, demo_value=False)

    @server.tool(
        description=(
            "Append one pending hypothesis or human-confirmed/rejected "
            "decision revision to local append-only SQLite incident memory "
            "for a structured symptom signature. Requires BOTH "
            "INNOVA_INCIDENT_MEMORY_DB and truthy "
            "INNOVA_INCIDENT_MEMORY_WRITE; always refuses writes in --demo "
            "with source_unavailable and demo=true and never touches disk. "
            "pending rejects cause_code, resolution_code and decided_by; "
            "confirmed/rejected require structured cause_code and "
            "resolution_code plus decided_by=human. Prior precedent is "
            "historical only and never proves current root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["incident_memory_record"]),
    )
    @_tool_result
    def incident_memory_record(
        case_id: str,
        component: str,
        operation: str,
        error_code: str,
        evidence_ref: str,
        status: str = "pending",
        cause_code: str | None = None,
        resolution_code: str | None = None,
        decided_by: str | None = None,
    ) -> dict:
        try:
            request = incident_memory.parse_record_request(
                case_id=case_id,
                component=component,
                operation=operation,
                error_code=error_code,
                evidence_ref=evidence_ref,
                status=status,
                cause_code=cause_code,
                resolution_code=resolution_code,
                decided_by=decided_by,
            )
        except incident_memory.IncidentMemoryValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = incident_memory.INCIDENT_MEMORY_WARNING
        demo = bool(getattr(source, "is_demo", False))

        def unavailable(*, demo_value: bool) -> dict:
            return {
                "status": "source_unavailable",
                "demo": demo_value,
                "revision": None,
                "warning": warning,
            }

        if demo:
            return unavailable(demo_value=True)

        try:
            db_path = incident_memory.incident_memory_db_path()
        except incident_memory.IncidentMemoryValidationError:
            db_path = None
        if db_path is None or not incident_memory.incident_memory_write_allowed():
            return unavailable(demo_value=False)

        try:
            with incident_memory.IncidentMemory(db_path) as memory:
                if request.status == "pending":
                    revision = memory.record_pending(
                        request.case_id,
                        request.signature,
                        request.evidence_ref,
                    )
                else:
                    revision = memory.record_decision(
                        request.case_id,
                        request.signature,
                        request.evidence_ref,
                        status=request.status,
                        cause_code=request.cause_code,
                        resolution_code=request.resolution_code,
                        decided_by=request.decided_by,
                    )
        except Exception:
            return {
                "status": "source_error",
                "demo": False,
                "revision": None,
                "warning": warning,
            }
        return {
            "status": "ok",
            "demo": False,
            "revision": incident_memory.revision_to_dict(revision),
            "warning": warning,
        }

    @server.tool(
        description=(
            "Search local append-only SQLite operational routing playbook for "
            "latest human-confirmed routes by optional normalized term, "
            "context or route_kind; limit is 1-50, default 20. Read-only and "
            "never creates the database file. Outside --demo requires "
            "INNOVA_PLAYBOOK_DB and returns source_unavailable without demo "
            "fallback when unset, invalid, missing or lacking the schema "
            "table. When a readable INNOVA_GRAPH_DB snapshot exists, routes "
            "are compared against its snapshot_id for staleness. In --demo "
            "returns deterministic synthetic confirmed routes marked "
            "demo=true without touching INNOVA_PLAYBOOK_DB. Routes are local "
            "operational routing hints only and never prove live Innova state "
            "or authorize SQL execution."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["playbook_search"]),
    )
    @_tool_result
    def playbook_search(
        term: str | None = None,
        context: str | None = None,
        route_kind: str | None = None,
        limit: _ToolInt = playbook.DEFAULT_SEARCH_LIMIT,
    ) -> dict:
        try:
            validated = playbook.validate_search_request(
                term=term,
                context=context,
                route_kind=route_kind,
                limit=limit,
            )
        except playbook.PlaybookValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = playbook.PLAYBOOK_WARNING
        demo = bool(getattr(source, "is_demo", False))

        if demo:
            try:
                return playbook.search_demo_playbook_routes(**validated)
            except playbook.PlaybookValidationError as exc:
                return {"error": "invalid_request", "detail": str(exc)}

        def unavailable(status: str) -> dict:
            return {
                "status": status,
                "demo": False,
                "items": [],
                "total": 0,
                "truncated": False,
                "warning": warning,
            }

        try:
            db_path = playbook.configured_playbook_db_path()
        except playbook.PlaybookValidationError:
            db_path = None
        if db_path is None:
            return unavailable("source_unavailable")
        try:
            current_snapshot_id, current_source_hash = (
                _current_kg_snapshot_identity()
            )
            result = playbook.search_playbook_routes(
                db_path,
                **validated,
                current_snapshot_id=current_snapshot_id,
                current_source_hash=current_source_hash,
            )
        except playbook.PlaybookValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}
        except Exception:
            return unavailable("source_error")
        if result is None:
            return unavailable("source_unavailable")
        payload = dict(result)
        payload["demo"] = False
        return payload

    @server.tool(
        description=(
            "Append one pending route revision or human-confirmed/rejected "
            "decision to local append-only SQLite operational routing "
            "playbook. Requires BOTH INNOVA_PLAYBOOK_DB and truthy "
            "INNOVA_PLAYBOOK_WRITE; always refuses writes in --demo with "
            "source_unavailable and demo=true and never touches disk. "
            "confirmed/rejected require decided_by=human. Routes are local "
            "operational routing hints only and never prove live Innova state "
            "or authorize SQL execution."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["playbook_record"]),
    )
    @_tool_result
    def playbook_record(
        route_key: str,
        term_code: str,
        context_code: str,
        route_kind: str,
        target_ref: str,
        evidence_ref: str,
        status: str = "pending",
        target_field: str | None = None,
        verified_sql_sha256: str | None = None,
        verified_source_hash: str | None = None,
        verified_snapshot_id: _ToolInt | None = None,
        decided_by: str | None = None,
    ) -> dict:
        try:
            validated = playbook.validate_record_request(
                route_key=route_key,
                term_code=term_code,
                context_code=context_code,
                route_kind=route_kind,
                target_ref=target_ref,
                evidence_ref=evidence_ref,
                status=status,
                target_field=target_field,
                verified_sql_sha256=verified_sql_sha256,
                verified_source_hash=verified_source_hash,
                verified_snapshot_id=verified_snapshot_id,
                decided_by=decided_by,
            )
        except playbook.PlaybookValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = playbook.PLAYBOOK_WARNING
        demo = bool(getattr(source, "is_demo", False))

        def unavailable(*, demo_value: bool) -> dict:
            return {
                "status": "source_unavailable",
                "demo": demo_value,
                "revision": None,
                "warning": warning,
            }

        if demo:
            return unavailable(demo_value=True)

        try:
            db_path = playbook.configured_playbook_db_path()
        except playbook.PlaybookValidationError:
            db_path = None
        if db_path is None or not playbook.playbook_write_allowed():
            return unavailable(demo_value=False)

        try:
            result = playbook.record_playbook_route(
                db_path, **validated, write_allowed=True
            )
        except playbook.PlaybookValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}
        except Exception:
            return {
                "status": "source_error",
                "demo": False,
                "revision": None,
                "warning": warning,
            }
        payload = dict(result)
        payload["demo"] = False
        return payload

    @server.tool(
        description=(
            "Read bounded historical shift and day-profile configuration "
            "metadata from dbo.proc_shifts, dbo.proc_dayprofiles, "
            "dbo.proc_dayprofilel and dbo.proc_sections with optional section "
            "or dayprofile filter and include_inactive (default false). "
            "Historical reads require INNOVA_SHIFTS opt-in; otherwise returns "
            "source_unavailable with demo=false and never falls back to demo. "
            "In --demo returns synthetic schedules marked demo=true. Output "
            "derives contiguous 24-hour shift windows and weekday section "
            "profiles; schedules are historical configuration metadata and "
            "must be verified in live Innova before operational decisions."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["shift_schedule"]),
    )
    @_tool_result
    def shift_schedule(
        section: str | None = None,
        dayprofile: str | None = None,
        include_inactive: _ToolBool = False,
    ) -> dict:
        try:
            request = shifts.parse_shift_schedule_request(
                section=section,
                dayprofile=dayprofile,
                include_inactive=include_inactive,
            )
        except shifts.ShiftScheduleValidationError as exc:
            return {"error": exc.code, "detail": str(exc)}

        demo = bool(getattr(source, "is_demo", False))

        def failure(status: str, demo_value: bool) -> dict:
            return {
                "status": status,
                "demo": demo_value,
                "shifts": [],
                "day_profiles": [],
                "sections": [],
                "truncated": False,
                "warning": shifts.SHIFTS_WARNING,
            }

        if demo:
            try:
                raw = source.shift_schedule()
                return shifts.build_shift_schedule_payload(
                    raw, request=request, demo=True
                )
            except Exception:
                return failure("source_error", True)

        if not shifts.shifts_read_allowed():
            return failure("source_unavailable", False)
        reader = getattr(source, "shift_schedule", None)
        if not callable(reader):
            return failure("source_unavailable", False)
        try:
            raw = reader()
            if not isinstance(raw, Mapping):
                return failure("source_error", False)
            return shifts.build_shift_schedule_payload(
                raw, request=request, demo=False
            )
        except TimeoutError:
            return failure("source_timeout", False)
        except CatalogUnavailable:
            return failure("source_unavailable", False)
        except shifts.ShiftScheduleValidationError:
            return failure("source_error", False)
        except Exception:
            return failure("source_error", False)

    @server.tool(
        description=(
            "Read read-only status of the local derived Innova Knowledge Graph "
            "snapshot. Strictly read-only and never creates or modifies files; "
            "returns structural metadata, counts and pillars only. Outside "
            "--demo requires INNOVA_GRAPH_DB to point to a local absolute "
            "SQLite graph file or current.json pointer manifest; unset, "
            "invalid or missing returns status source_unavailable with "
            "demo=false without demo fallback. Directories, symlinks, corrupt "
            "files and malformed manifests return redacted source_error; "
            "schema mismatch returns schema_incompatible. In --demo returns a "
            "deterministic synthetic structural snapshot marked demo=true and "
            "never touches INNOVA_GRAPH_DB. The graph is a derived historical "
            "structural index that may be stale and never proves live runtime "
            "state or root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["innova_graph_status"]),
    )
    @_tool_result
    def innova_graph_status() -> dict:
        warning = kg_model.GRAPH_WARNING
        if bool(getattr(source, "is_demo", False)):
            return demo_graph_status()

        def failure(status: str) -> dict:
            return {"status": status, "demo": False, "warning": warning}

        try:
            path = kg_model.resolve_graph_path()
        except kg_model.KnowledgeGraphValidationError:
            return failure("source_unavailable")
        if path is None:
            return failure("source_unavailable")
        try:
            status = kg_sqlite.read_graph_status(path)
        except kg_model.KnowledgeGraphSchemaError:
            return failure("schema_incompatible")
        except Exception:
            return failure("source_error")
        if status is None:
            return failure("source_unavailable")
        return {
            "status": "ok",
            "demo": False,
            "snapshot_id": status["snapshot_id"],
            "schema_version": status["schema_version"],
            "builder_version": status["builder_version"],
            "built_at": status["built_at"],
            "source_hash": status["source_hash"],
            "node_count": status["node_count"],
            "edge_count": status["edge_count"],
            "report_field_count": status["report_field_count"],
            "counts_by_kind": status["counts_by_kind"],
            "counts_by_subsystem": status["counts_by_subsystem"],
            "pillars": status["pillars"],
            "fts5_available": status["fts5_available"],
            "stale_warning": kg_model.GRAPH_STALE_WARNING,
            "warning": warning,
        }

    @server.tool(
        description=(
            "Search the local derived Innova Knowledge Graph snapshot "
            "read-only by bounded literal tokens and exact node_id or code "
            "lookup with kind, subsystem, tier, active_only and paging "
            "filters. Validates arguments before disk or environment access, "
            "never passes raw user text to FTS5 MATCH and never creates or "
            "modifies files. Outside --demo requires INNOVA_GRAPH_DB to point "
            "to a local absolute SQLite graph file or current.json pointer "
            "manifest; unset, invalid or missing sources return status "
            "source_unavailable with demo=false without demo fallback. Schema "
            "mismatch returns schema_incompatible; corrupt or unsafe sources "
            "return redacted source_error. In --demo it searches the "
            "deterministic synthetic mini-graph in memory marked demo=true "
            "and never touches INNOVA_GRAPH_DB. The graph is a derived "
            "historical structural index that may be stale and never proves "
            "live runtime state or root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["innova_graph_search"]),
    )
    @_tool_result
    def innova_graph_search(
        query: str | None = None,
        kind: str | None = None,
        subsystem: str | None = None,
        tier: str | None = None,
        active_only: bool = True,
        page: _ToolInt = 1,
        page_size: _ToolInt = kg_query.DEFAULT_SEARCH_PAGE_SIZE,
    ) -> dict:
        try:
            request = kg_query.parse_search_request(
                query=query,
                kind=kind,
                subsystem=subsystem,
                tier=tier,
                active_only=active_only,
                page=page,
                page_size=page_size,
            )
        except kg_model.KnowledgeGraphValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = kg_model.GRAPH_WARNING
        stale_warning = kg_model.GRAPH_STALE_WARNING
        if bool(getattr(source, "is_demo", False)):
            snapshot, nodes, _ = demo_graph_data()
            result = kg_query.search_graph_nodes(
                nodes, request, report_fields=snapshot.report_fields
            )
            return {
                "status": result["status"],
                "demo": True,
                "snapshot_id": 1,
                "schema_version": snapshot.schema_version,
                "builder_version": snapshot.builder_version,
                "built_at": snapshot.built_at,
                "source_hash": snapshot.source_hash,
                "items": result["items"],
                "total_count": result["total_count"],
                "has_more": result["has_more"],
                "page": result["page"],
                "page_size": result["page_size"],
                "fts5_used": False,
                "stale_warning": stale_warning,
                "warning": warning,
            }

        def failure(status: str) -> dict:
            return {
                "status": status,
                "demo": False,
                "items": [],
                "total_count": 0,
                "has_more": False,
                "page": request.page,
                "page_size": request.page_size,
                "fts5_used": False,
                "stale_warning": stale_warning,
                "warning": warning,
            }

        try:
            path = kg_model.resolve_graph_path()
        except kg_model.KnowledgeGraphValidationError:
            return failure("source_unavailable")
        if path is None:
            return failure("source_unavailable")
        try:
            result = kg_sqlite.search_graph(path, request)
        except kg_model.KnowledgeGraphSchemaError:
            return failure("schema_incompatible")
        except Exception:
            return failure("source_error")
        if result is None:
            return failure("source_unavailable")
        return {
            "status": result["status"],
            "demo": False,
            "snapshot_id": result["snapshot_id"],
            "schema_version": result["schema_version"],
            "builder_version": result["builder_version"],
            "built_at": result["built_at"],
            "source_hash": result["source_hash"],
            "items": result["items"],
            "total_count": result["total_count"],
            "has_more": result["has_more"],
            "page": result["page"],
            "page_size": result["page_size"],
            "fts5_used": result["fts5_used"],
            "stale_warning": stale_warning,
            "warning": warning,
        }

    @server.tool(
        description=(
            "Return bounded 1-hop adjacency around one node in the local "
            "derived Innova Knowledge Graph snapshot. direction is out, in or "
            "both (default both); rel_types optionally filters relation types "
            "(at most 20 safe identifiers); include_inactive controls inactive "
            "neighbors; max_edges is 1-200 (default 50). Edges are deduplicated "
            "and ordered deterministically; self-loops are reported once with "
            "self_loop=true. The focus node reports total degree and hub flag; "
            "a missing node returns not_found with a rebuild hint. Validates "
            "arguments before disk or environment access and never creates or "
            "modifies files. Outside --demo requires INNOVA_GRAPH_DB (local "
            "absolute SQLite file or current.json manifest); unset, invalid or "
            "missing sources return status source_unavailable with demo=false "
            "without demo fallback, schema mismatch returns schema_incompatible, "
            "and corrupt or unsafe sources return redacted source_error. In "
            "--demo it reads the synthetic mini-graph in memory marked "
            "demo=true and never touches INNOVA_GRAPH_DB. The graph is a "
            "derived historical structural index that may be stale and never "
            "proves live runtime state or root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["innova_graph_neighbors"]),
    )
    @_tool_result
    def innova_graph_neighbors(
        node_id: str,
        direction: str = "both",
        rel_types: list[str] | None = None,
        include_inactive: bool = False,
        max_edges: _ToolInt = kg_traversal.DEFAULT_MAX_EDGES,
    ) -> dict:
        try:
            request = kg_traversal.parse_neighbors_request(
                node_id=node_id,
                direction=direction,
                rel_types=rel_types,
                include_inactive=include_inactive,
                max_edges=max_edges,
            )
        except kg_model.KnowledgeGraphValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = kg_model.GRAPH_WARNING
        stale_warning = kg_model.GRAPH_STALE_WARNING
        if bool(getattr(source, "is_demo", False)):
            snapshot, nodes, edges = demo_graph_data()
            result = kg_traversal.compute_neighbors(nodes, edges, request)
            return {
                **result,
                "demo": True,
                "snapshot_id": 1,
                "schema_version": snapshot.schema_version,
                "builder_version": snapshot.builder_version,
                "built_at": snapshot.built_at,
                "source_hash": snapshot.source_hash,
                "stale_warning": stale_warning,
                "warning": warning,
            }

        def failure(status: str) -> dict:
            return {
                "status": status,
                "demo": False,
                "node": None,
                "edges": [],
                "neighbors": [],
                "total_edges": 0,
                "truncated": False,
                "stale_warning": stale_warning,
                "warning": warning,
            }

        try:
            path = kg_model.resolve_graph_path()
        except kg_model.KnowledgeGraphValidationError:
            return failure("source_unavailable")
        if path is None:
            return failure("source_unavailable")
        try:
            result = kg_sqlite.read_graph_neighbors(path, request)
        except kg_model.KnowledgeGraphSchemaError:
            return failure("schema_incompatible")
        except Exception:
            return failure("source_error")
        if result is None:
            return failure("source_unavailable")
        result["demo"] = False
        result["stale_warning"] = stale_warning
        result["warning"] = warning
        return result

    @server.tool(
        description=(
            "Run bounded, cycle-safe, hub-gated directed traversal on the "
            "local derived Innova Knowledge Graph snapshot. direction is "
            "reverse (default, follows impact_reverse edges) or forward "
            "(follows impact_forward edges); both is never accepted. Without "
            "target_node_id it returns the bounded blast radius or forward "
            "lineage: nodes carry depth, hub flag and first-hop evidence, "
            "generic hub kinds (department, application, assembly) or "
            "degree >= 50 hubs are discovered at depth but not expanded "
            "unless allow_hubs=true and are listed in hub_skipped, start node "
            "is never hub-blocked, max_depth is 1-4 (default 2), max_nodes is "
            "1-200 (default 100), nodes_omitted and truncated report caps "
            "honestly. With target_node_id it runs directed shortest-path "
            "search on path_allowed edges only, never undirected shortcuts, "
            "allowing an inactive target to match with active=false. Validates "
            "arguments before disk or environment access and never creates or "
            "modifies files. Outside --demo requires INNOVA_GRAPH_DB (local "
            "absolute SQLite file or current.json manifest); unset, invalid or "
            "missing sources return status source_unavailable with demo=false "
            "without demo fallback, schema mismatch returns schema_incompatible, "
            "and corrupt or unsafe sources return redacted source_error. In "
            "--demo it runs the pure traversal over the synthetic mini-graph "
            "marked demo=true and never touches INNOVA_GRAPH_DB. The graph is "
            "a derived historical structural index that may be stale and never "
            "proves live runtime state or root cause."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["innova_graph_impact"]),
    )
    @_tool_result
    def innova_graph_impact(
        node_id: str,
        direction: str = "reverse",
        target_node_id: str | None = None,
        max_depth: _ToolInt = kg_traversal.DEFAULT_IMPACT_DEPTH,
        max_nodes: _ToolInt = kg_traversal.DEFAULT_IMPACT_NODES,
        rel_types: list[str] | None = None,
        allow_hubs: bool = False,
        include_inactive: bool = False,
    ) -> dict:
        try:
            request = kg_traversal.parse_impact_request(
                node_id=node_id,
                direction=direction,
                target_node_id=target_node_id,
                max_depth=max_depth,
                max_nodes=max_nodes,
                rel_types=rel_types,
                allow_hubs=allow_hubs,
                include_inactive=include_inactive,
            )
        except kg_model.KnowledgeGraphValidationError as exc:
            return {"error": "invalid_request", "detail": str(exc)}

        warning = kg_model.GRAPH_WARNING
        stale_warning = kg_model.GRAPH_STALE_WARNING
        if bool(getattr(source, "is_demo", False)):
            snapshot, nodes, edges = demo_graph_data()
            result = kg_traversal.compute_impact(nodes, edges, request)
            return {
                **result,
                "demo": True,
                "snapshot_id": 1,
                "schema_version": snapshot.schema_version,
                "builder_version": snapshot.builder_version,
                "built_at": snapshot.built_at,
                "source_hash": snapshot.source_hash,
                "stale_warning": stale_warning,
                "warning": warning,
            }

        def failure(status: str) -> dict:
            payload = {
                "status": status,
                "demo": False,
                "mode": (
                    "shortest_path"
                    if request.target_node_id is not None
                    else "impact"
                ),
                "direction": request.direction,
                "start_node": None,
                "hub_skipped": [],
                "truncated": False,
                "edges_examined": 0,
                "stale_warning": stale_warning,
                "warning": warning,
            }
            if request.target_node_id is not None:
                payload.update(
                    {
                        "target_node": None,
                        "path_found": False,
                        "hop_count": None,
                        "path_nodes": [],
                        "path_edges": [],
                    }
                )
            else:
                payload.update(
                    {
                        "max_depth": request.max_depth,
                        "max_nodes": request.max_nodes,
                        "impacted_nodes": [],
                        "counts_by_kind": {},
                        "traversed_edges": [],
                        "nodes_omitted": 0,
                    }
                )
            return payload

        try:
            path = kg_model.resolve_graph_path()
        except kg_model.KnowledgeGraphValidationError:
            return failure("source_unavailable")
        if path is None:
            return failure("source_unavailable")
        try:
            result = kg_sqlite.read_graph_impact(path, request)
        except kg_model.KnowledgeGraphSchemaError:
            return failure("schema_incompatible")
        except Exception:
            return failure("source_error")
        if result is None:
            return failure("source_unavailable")
        result["demo"] = False
        result["stale_warning"] = stale_warning
        result["warning"] = warning
        return result

    @server.tool(
        description=(
            "Execute one individually approved historical report variant from "
            "a pinned registry (currently guiitem 285 "
            "cosecha_verified_template_v1 only) with four independent safety "
            "gates: independent local INNOVA_REPORT_RUN opt-in before any "
            "catalog read, exact definition SHA-256 and filter integrity, "
            "selective predicate and bounded workload validation before "
            "definition fetch, and bounded fetchmany execution with per-variant "
            "timeout, raw cursor.description schema verification against "
            "pinned columns, MCP response byte ceiling and redacted errors. "
            "Never accepts arbitrary SQL or returns SQL text; independent from "
            "cosecha_run's INNOVA_COSECHA_RUN gate. Demo mode refuses "
            "execution."
        ),
        annotations=ToolAnnotations(**TOOL_HINTS["report_run"]),
    )
    @_tool_result
    def report_run(
        guiitem: _ToolInt,
        variant_id: str | None = None,
        start: str | None = None,
        end: str | None = None,
        lot: _ToolInt | None = None,
        max_rows: _ToolInt = report_runner.DEFAULT_MAX_ROWS,
    ) -> dict:
        try:
            request = report_runner.validate_report_run_request(
                guiitem=guiitem,
                variant_id=variant_id,
                start=start,
                end=end,
                lot=lot,
                max_rows=max_rows,
                registry=report_runner.APPROVED_EXECUTION_SPECS,
            )
        except report_runner.ReportRunnerError as exc:
            return {"error": exc.code, "detail": str(exc)}

        if bool(getattr(source, "is_demo", False)):
            return {
                "error": "catalog_unavailable",
                "detail": "report_run is disabled in demo mode",
            }

        def execute() -> dict:
            try:
                bounded_fetch = getattr(
                    source, "form_definition_bounded", None
                )
                if not callable(bounded_fetch):
                    return {
                        "error": "catalog_unavailable",
                        "detail": (
                            "Approved report definition fetch is not supported "
                            "by the configured source"
                        ),
                    }
                nodes = bounded_fetch(request.guiitem)
                prepared = report_runner.prepare_approved_report(
                    nodes,
                    request,
                    registry=report_runner.APPROVED_EXECUTION_SPECS,
                )
            except report_runner.ReportRunnerError as exc:
                return {"error": exc.code, "detail": str(exc)}
            except CatalogUnavailable:
                return {
                    "error": "catalog_unavailable",
                    "detail": (
                        "Approved report execution failed against the "
                        "historical catalog"
                    ),
                }
            executor = getattr(source, "execute_approved_report", None)
            if not callable(executor):
                return {
                    "error": "catalog_unavailable",
                    "detail": (
                        "Approved report execution is not supported by the "
                        "configured source"
                    ),
                }
            started = time.perf_counter()
            try:
                result = executor(prepared)
            except report_runner.ReportRunnerError as exc:
                return {"error": exc.code, "detail": str(exc)}
            except CatalogUnavailable:
                return {
                    "error": "catalog_unavailable",
                    "detail": (
                        "Approved report execution failed against the "
                        "historical catalog"
                    ),
                }
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            try:
                return report_runner.format_report_run_result(
                    prepared,
                    result,
                    elapsed_ms=elapsed_ms,
                    demo=False,
                )
            except report_runner.ReportRunnerError as exc:
                return {"error": exc.code, "detail": str(exc)}

        return execute()

    _report_run_allowed_args = frozenset(
        {"guiitem", "variant_id", "start", "end", "lot", "max_rows"}
    )
    report_run_tool = server._tool_manager.get_tool("report_run")
    if report_run_tool is not None:

        async def _strict_report_run(
            arguments: dict[str, Any],
            context: Any,
            convert_result: bool = False,
        ) -> Any:
            if not isinstance(arguments, Mapping):
                payload: dict[str, Any] = {
                    "error": "invalid_request",
                    "detail": "report_run arguments must be a JSON object",
                }
            elif set(arguments) - _report_run_allowed_args:
                payload = {
                    "error": "invalid_request",
                    "detail": "report_run received unexpected arguments",
                }
            else:
                payload = report_run(
                    guiitem=arguments.get("guiitem"),  # type: ignore[arg-type]
                    variant_id=arguments.get("variant_id"),
                    start=arguments.get("start"),
                    end=arguments.get("end"),
                    lot=arguments.get("lot"),
                    max_rows=arguments.get(
                        "max_rows", report_runner.DEFAULT_MAX_ROWS
                    ),
                )
            payload = _wrap_tool_result(payload)
            if convert_result:
                return report_run_tool.fn_metadata.convert_result(payload)
            return payload

        object.__setattr__(report_run_tool, "run", _strict_report_run)

    return server


def main(argv: Sequence[str] | None = None) -> int:
    from .cli import reconfigure_stdio

    reconfigure_stdio()
    parser = argparse.ArgumentParser(prog="innova-reader", description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="serve the synthetic catalog instead of reading Innova",
    )
    args = parser.parse_args(argv)

    if args.demo:
        build_server(DemoCatalog()).run()
        return 0

    live = SqlCatalog.from_env()
    build_server(live if live is not None else _Unconfigured()).run()
    return 0
