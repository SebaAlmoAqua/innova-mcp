# Innova Reader MCP

Explore a historical Innova menu without opening the desktop client. Before
editing a report, check whether a second menu entry points to the same form.
Two different names do **not** guarantee independent configurations.

## How it works

```mermaid
flowchart TD
    A["Agent or MCP client"] <-->|"JSON-RPC over stdio"| B["Innova Reader"]
    B --> C["menu_list: browse paths"]
    B --> D["menu_search: find a node"]
    B --> E["form_lookup: inspect shared forms"]
    B --> Z["report_analyze: generic embedded SQL analysis for any form"]
    B --> L["cosecha_definition: verified item 285 metadata"]
    B --> M["cosecha_run: opt-in bounded historical SELECT"]
    B --> AA["lot_cross_report: opt-in lot-grain cross report"]
    B --> BZ["report_run: opt-in guarded approved report execution"]
    B --> R["sql_tables: page table metadata"]
    B --> S["sql_columns: table column metadata"]
    B --> T["sql_count: approximate row count"]
    B --> V["material_lookup: bounded materials and packaging"]
    B --> W["order_lookup: bounded orders and lines"]
    B --> X["lot_lookup: bounded lots"]
    B --> BX["product_360: curated bounded product view"]
    B --> AC["scale_incident_search: bounded scale script-error evidence"]
    B --> AG["scale_incident_context: bounded single-event historical context"]
    B --> AE["device_inventory: bounded passive device configuration"]
    B --> AI["sap_packing_incidents: bounded SAP packing integration rejections"]
    B --> BM["report_pivot_inspect: read-only PivotGrid report diagnostics"]
    B --> BN["innova_log_errors: bounded system error and warning signatures"]
    B --> BS["integration_errors: bounded integration log evidence and redaction"]
    B --> BT["device_alarm_errors: bounded alarm and device log rollups"]
    B --> AK["incident_memory_search: gated local SQLite precedent lookup"]
    B --> AL["incident_memory_record: gated append-only incident revision write"]
    B --> BA["innova_graph_status: read-only derived structural graph status"]
    B --> BG["innova_graph_search: read-only derived structural graph search"]
    B --> BH["innova_graph_neighbors: bounded 1-hop graph adjacency"]
    B --> BJ["innova_graph_impact: bounded directed impact and shortest path"]
    C --> F["Catalog logic: hierarchy, shared IDs and report fields"]
    D --> F
    E --> F
    Z --> AB["Generic report engine: static analysis, SHA-256 drift, equivalence, grain-safe joins"]
    L --> N["Cosecha verification: pinned SHA-256, filters, disclosure gate"]
    M --> N
    AA --> N
    AA --> AB
    BZ --> CA["Report runner policy: approved registry, four safety gates, schema and byte ceiling"]
    CA --> N
    CA --> G
    R --> U["SQL catalog validation: identifiers, filters, bounded paging"]
    S --> U
    T --> U
    V --> Y["Plant lookup validation: typed filters, LIKE escaping, bounded paging"]
    W --> Y
    X --> Y
    BX --> BY["Product 360 domain: exact selector, independent sections, bounded byte budget"]
    BY --> G
    AC --> AD["Scale incident domain: typed validation, half-open window, safe evidence"]
    F --> G{"Configured source"}
    N --> G
    AB --> G
    U --> G
    Y --> G
    G -->|"--demo"| H["Synthetic data in memory"]
    G -->|"INNOVA_SERVER set"| I["Fixed read-only queries via ODBC"]
    G -->|"Neither"| J["catalog_unavailable"]
    AD -->|"--demo"| H
    AD -->|"INNOVA_SCALE_LOGS=1 historical adapter"| I
    AD -->|"not opted in or no source"| AF["source_unavailable"]
    AG --> AH["Scale correlation domain: indirect historical evidence only"]
    AH -->|"--demo"| H
    AH -->|"INNOVA_SCALE_LOGS=1 and INNOVA_DEVICES=1 historical adapter"| I
    AH -->|"not opted in or no source"| AF
    AE --> AFE["Device inventory domain: validation, keyset paging, IPv4-only exposure"]
    AFE -->|"--demo"| H
    AFE -->|"INNOVA_DEVICES=1 historical adapter"| I
    AFE -->|"not opted in or no source"| AF
    AI --> AJ["SAP packing domain: typed window, allowlisted reasons, station/minute summaries"]
    AJ -->|"--demo"| H
    AJ -->|"INNOVA_SAP_PACKING=1 historical adapter"| I
    AJ -->|"not opted in or no source"| AF
    BM --> BO["Pivot diagnostics domain: hardened XML, opt-in source reveal, static findings"]
    BO -->|"--demo"| H
    BO -->|"source.form historical catalog"| I
    BO -->|"DTD/ENTITY or malformed XML"| BP["invalid_xml (raw XML never echoed)"]
    BN --> BQ["System log domain: half-open window, safe signatures, hostname stripping, redaction"]
    BQ -->|"--demo"| H
    BQ -->|"INNOVA_SYSTEM_LOGS=1 historical adapter (O(log N) id bounds)"| I
    BQ -->|"not opted in or no source"| AF
    BS --> BU["Integration log domain: half-open window, safe events, strict redaction"]
    BU -->|"--demo"| H
    BU -->|"INNOVA_INTEGRATION_LOGS=1 historical adapter (O(log N) id bounds)"| I
    BU -->|"not opted in or no source"| AF
    BT --> BV["Device alarm domain: safe state categories, flapping detection, strict redaction"]
    BV -->|"--demo"| H
    BV -->|"INNOVA_ALARM_LOGS=1 historical adapter (O(log N) id bounds)"| I
    BV -->|"not opted in or no source"| AF
    BM -->|"include_source=false or INNOVA_REPORT_REVEAL_SOURCE not truthy"| P
    BM -->|"INNOVA_REPORT_REVEAL_SOURCE truthy and include_source=true"| BR["SQL and script text included (never executed)"]
    AK --> AM["Incident memory domain: structured codes, read-only URI, precedent warning"]
    AL --> AM
    AM -->|"--demo"| H
    AM -->|"INNOVA_INCIDENT_MEMORY_DB configured"| AN[("Local SQLite incident memory")]
    AM -->|"unset, invalid, or write not opted in"| AF
    BA --> BB["Knowledge Graph domain: strict allowlists, redaction, canonical metadata"]
    BG --> BI["Graph search domain: literal FTS5 tokens, exact lookup, tier/active ranking, LIKE fallback"]
    BI --> BB
    BH --> BK["Graph traversal domain: deterministic edge order, self-loop reporting, hub gating, directed BFS"]
    BJ --> BK
    BK --> BB
    BB -->|"--demo"| H
    BB -->|"INNOVA_GRAPH_DB configured"| BC[("Derived local SQLite graph snapshot")]
    BB -->|"unset, invalid, or missing"| AF
    BB -->|"directory, symlink, corrupt, or bad manifest"| BD["source_error (redacted)"]
    BB -->|"schema mismatch"| BE["schema_incompatible"]
    I --> K[("Historical SQL Server catalog")]
    L -->|"INNOVA_COSECHA_REVEAL_SQL not truthy or include_sql=false"| P["SQL text omitted (metadata only)"]
    L -->|"INNOVA_COSECHA_REVEAL_SQL truthy and include_sql=true"| Q["SQL text included (never executed)"]
    M -->|"INNOVA_COSECHA_RUN not truthy"| O["execution_disabled"]
    BZ -->|"INNOVA_REPORT_RUN not truthy"| CB["execution_disabled"]
    BZ -->|"--demo"| H
```

The diagram shows the request path. Results flow back as JSON through the
same stdio session. There is no HTTP listener or desktop automation.
A menu entry describes a screen, not its underlying production records,
the current user's permissions or the live state of a printer.

## Quick start on Windows

From the repository root, with Python 3.14 and an approved package source:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m innova_reader --demo
```

The last command waits for MCP messages, not interactive commands. To
use it from an MCP client, set the working directory to the repository
root, select the virtual environment's Python executable and pass
`["-B", "-m", "innova_reader", "--demo"]` as arguments.

1. Call `menu_list` to explore the synthetic menu.
2. Call `menu_search` with `{"query":"Producción"}` to find a node.
3. Call `form_lookup` with `{"guiitem":463}` or `{"guinode":800}`. Look for
   nodes 751 and 800 sharing configuration 463. Check both before treating
   either as a copy.
4. Call `cosecha_definition` with `{}` to inspect the verified item 285 Cosecha
   metadata. Full SQL text stays hidden unless local opt-in and
   `{"include_sql":true}` are both present.
5. Call `cosecha_run` without local opt-in; it returns `execution_disabled`.
   Demo mode refuses execution even when opted in (synthetic demo fixtures have
   no verified Cosecha SQL and `DemoCatalog.execute_readonly` raises
   `catalog_unavailable`). With an approved historical connection and
   `INNOVA_COSECHA_RUN` truthy, pass a server-local registration window such as
   `{"start":"2026-11-24T01:00","end":"2026-11-24T02:00"}` and/or a positive
   `lot`, plus an optional `max_rows` (default `100`, maximum `500`).
6. Call `sql_tables` to page synthetic table metadata, optionally filtered by
   `schema` and case-insensitive `query` over table names.
7. Call `sql_columns` with `{"table":"demo_lots"}` to page column metadata from
   the synthetic catalog.
8. Call `sql_count` with `{"table":"demo_lots"}` for an approximate row count
   from `sys.partitions`.
9. Call `material_lookup` with `{"query":"raw"}` to page synthetic active
   materials with their synthetic packaging lines.
10. Call `order_lookup` with `{"material":9001}` to page synthetic active
    orders that reference material `9001`, with bounded order lines.
11. Call `lot_lookup` with `{"query":"CERT-001"}` to page synthetic lots by
    code, name, external code or certificate substring.
12. Call `report_analyze` with `{"guiitem":9010}` or `{"guinode":810}` to
    inspect generic SQL metadata, tables and findings without returning SQL
    text. In demo mode item 285 carries no embedded SQL and returns
    `no_sql_found`.
13. Call `lot_cross_report` without local opt-in; it returns
    `execution_disabled`. With an approved historical connection and
    `INNOVA_COSECHA_RUN` truthy, it executes the verified item 285 template
    and joins Cosecha rows one-to-one by lot with lot master rows and
    pre-aggregated order lines.
14. Call `scale_incident_search` with
    `{"start":"2026-12-14T12:30:00-03:00","end":"2026-12-14T16:35:00-03:00"}`
    to search bounded scale script-error evidence. Historical reads require
    the explicit local `INNOVA_SCALE_LOGS=1` opt-in; by default outside
    `--demo` it returns `source_unavailable` with no database read and never
    falls back to demo data. In `--demo` it returns deterministic synthetic
    Spanish script-error evidence marked `demo: true`.
15. Call `device_inventory` with `{"query":"Balanza"}` or no arguments to page
    deterministic synthetic device configuration. Historical reads require
    local `INNOVA_DEVICES=1`; without it outside `--demo` the tool returns
    `status: "source_unavailable"` and `demo: false`, never synthetic rows.
    `active` is a configuration flag, not connectivity, and no device is
    contacted. Device addresses stay `null` unless local
    `INNOVA_DEVICE_ADDRESSES=1` is set; even then only validated IPv4 values
    are exposed, never raw addresses or hostnames.
16. Call `device_status` with `{"device_id":101}` to read passive historical
    evidence for one device: device master row, allowlisted untimestamped
    printer snapshot category and latest event log entry. Historical reads
    require local `INNOVA_DEVICES=1`; otherwise the tool returns
    `status: "unavailable"` with `error.code: "source_unavailable"` and
    `demo: false`, never synthetic evidence. Results never prove live
    connectivity, event codes are never diagnosed, and raw printer text,
    event info and addresses are never returned.
17. Call `scale_incident_context` with
    `{"event_ref":"1042","lookback_hours":24}` to correlate one numeric scale
    event with bounded historical station and device evidence. Outside
    `--demo` it requires both `INNOVA_SCALE_LOGS=1` and `INNOVA_DEVICES=1`;
    without both it returns `status: "source_unavailable"` and `demo: false`,
    never synthetic rows. In `--demo` the explicit synthetic numeric event
    example `1042` links deterministic synthetic evidence; the existing
    nonnumeric search event refs are rejected. Results are indirect historical
    evidence only and never assert a specific box, successful print, cable
    fault or root cause.
18. Call `sap_packing_incidents` with
    `{"start":"2026-12-15T10:30:00-03:00","end":"2026-12-15T10:50:00-03:00"}`
    to detect, summarize minute-by-minute and classify SAP packing integration
    rejections from `dbo.proc_packs`. Historical reads require local
    `INNOVA_SAP_PACKING=1`; otherwise the tool returns
    `status: "source_unavailable"` with `demo: false` and never falls back to
    demo data. In `--demo` it returns a synthetic multi-station
    `sap_service_degradation` episode marked `demo: true`. Raw status text,
    SOAP XML, barcodes and usernames are never returned, and no result proves
    a hardware or cable fault.
19. Call `incident_memory_search` with `{}` or filters such as
    `{"component":"scale_terminal"}` to read deterministic synthetic
    confirmed precedent in `--demo`. Outside `--demo` it reads only the local
    SQLite path in `INNOVA_INCIDENT_MEMORY_DB`, returns
    `source_unavailable` with `demo: false` when unset or invalid, and returns
    `no_matching_evidence` without creating the file when the configured path
    does not exist.
20. Call `incident_memory_record` with
    `{"case_id":"case_001","component":"scale_terminal","operation":"record_unit","error_code":"sql_datetime_conversion","evidence_ref":"ev_001"}`
    to append a pending revision. Outside `--demo` writes require BOTH
    `INNOVA_INCIDENT_MEMORY_DB` and truthy `INNOVA_INCIDENT_MEMORY_WRITE`;
    `--demo` always refuses writes with `source_unavailable` and
    `demo: true` without touching disk. `confirmed` and `rejected` decisions
    require structured `cause_code` and `resolution_code` plus
    `decided_by: "human"`.
21. Call `innova_graph_status` with `{}` to read read-only status of the
    derived Innova Knowledge Graph snapshot. In `--demo` it returns a
    deterministic synthetic structural snapshot marked `demo: true` without
    reading `INNOVA_GRAPH_DB`. Outside `--demo` it reads only the local
    absolute SQLite graph file or `current.json` pointer manifest configured
    in `INNOVA_GRAPH_DB`; unset, invalid or missing paths return
    `source_unavailable` with `demo: false` without creating files, corrupt or
    unsafe sources return redacted `source_error`, and schema mismatch returns
    `schema_incompatible`.
22. Call `innova_graph_search` with `{"query":"form:285"}` or filters such as
    `{"kind":"form","subsystem":"ui","tier":"core","active_only":true,"page":1,"page_size":25}`
    to search the derived Innova Knowledge Graph snapshot read-only. In
    `--demo` it searches the deterministic synthetic mini-graph in memory
    marked `demo: true` without reading `INNOVA_GRAPH_DB`. Outside `--demo`
    it reads the local absolute SQLite graph file or `current.json` pointer
    manifest configured in `INNOVA_GRAPH_DB`; unset, invalid or missing paths
    return `source_unavailable` with `demo: false` without creating files,
    corrupt or unsafe sources return redacted `source_error`, and schema
    mismatch returns `schema_incompatible`.
23. Call `innova_graph_neighbors` with `{"node_id":"form:285"}` or options
    such as
    `{"node_id":"form:285","direction":"out","rel_types":["reads"],"include_inactive":false,"max_edges":50}`
    to read bounded 1-hop adjacency around one node. Direction is `out`, `in`
    or `both` (default `both`); `rel_types` filters at most 20 safe relation
    type identifiers; edges are deduplicated and ordered deterministically;
    self-loops are reported once with `self_loop: true`. The focus node reports
    `degree` and `hub`; a missing node returns `not_found` with a rebuild hint.
    In `--demo` it runs over the synthetic mini-graph in memory marked
    `demo: true` without touching `INNOVA_GRAPH_DB`.
24. Call `innova_graph_impact` with `{"node_id":"table:dbo.proc_packs"}`
    (reverse blast radius) or
    `{"node_id":"menu_node:751","target_node_id":"table:dbo.proc_lots","direction":"forward","max_depth":3}`
    (directed shortest path). Direction is `reverse` (default, follows
    `impact_reverse` edges) or `forward` (follows `impact_forward` edges);
    `both` is rejected. Without `target_node_id` the tool returns bounded
    impacted nodes with depth, hub flag and first-hop evidence, plus
    `hub_skipped`, `traversed_edges`, `counts_by_kind`, `truncated`,
    `nodes_omitted` and `edges_examined`. Generic hubs (`department`,
    `application`, `assembly` or degree >= 50) are never expanded as
    intermediates unless `allow_hubs: true`; the start node itself is never
    hub-blocked. With `target_node_id` it searches shortest paths on
    `path_allowed` edges only, never undirected shortcuts, and allows an
    inactive target to match with `active: false`. In `--demo` it runs the
    pure traversal over the synthetic mini-graph marked `demo: true` without
    touching `INNOVA_GRAPH_DB`.
25. Call `report_pivot_inspect` with `{"guiitem":474}` to inspect synthetic
    PivotGrid/StandardReport metadata, layout fields, GridColumns, script setup
    metadata and deterministic static findings without returning SQL or script
    text. Raw SQL and script text require BOTH `{"include_source":true}` and
    local `INNOVA_REPORT_REVEAL_SOURCE=1`; report XML with DTD/ENTITY
    declarations is rejected with `status: "invalid_xml"` without echoing raw
    XML.
26. Call `innova_log_errors` with
    `{"start":"2026-12-15T10:30:00-03:00","end":"2026-12-15T10:50:00-03:00"}`
    to classify bounded system error and warning signatures from
    `dbo.base_log` across allowlisted categories (`all`, `pivot_script`,
    `ws_export`, `query`, `ui_criteria`, `ui_plugin`, `server_internal`,
    `scale_script`, `other`) and log types (`all`, `error`, `warning`,
    `info`). Historical reads require local `INNOVA_SYSTEM_LOGS=1`; otherwise
    the tool returns `status: "source_unavailable"` with `demo: false` and
    never falls back to demo data. Raw messages, raw info stack traces,
    computer, username and workstation hostnames are never selected or
    returned.
27. Call `integration_errors` with
    `{"start":"2026-12-15T10:30:00-03:00","end":"2026-12-15T10:50:00-03:00"}`
    to classify synthetic bounded integration log evidence from
    `dbo.itgr_wsstaging`, `dbo.itgr_importlogs` and `dbo.itgr_exportlogs`
    (sources `all`, `ws_staging`, `import_logs`, `export_logs`), with
    allowlisted `ws_*`, `import_*`, `sap_program_or_inconsistency`,
    `missing_required_element`, `data_error_not_halted`,
    `ws_export_handler_failed` and generic codes plus remediation hints.
    Historical reads require local `INNOVA_INTEGRATION_LOGS=1`; otherwise
    the tool returns `status: "source_unavailable"` with `demo: false` and
    never falls back to demo data. Raw errortext, lasterror, response
    payloads, request parameters, URLs, IPs and hostnames are never echoed.
28. Call `device_alarm_errors` with the same window to inspect synthetic
    flapping printer alarms and device log transitions from
    `dbo.base_alarmevents` and `dbo.base_devicelog` (sources `all`,
    `alarms`, `device_log`). Historical reads require local
    `INNOVA_ALARM_LOGS=1`; otherwise the tool returns
    `status: "source_unavailable"` with `demo: false` and never falls back
    to demo data. Raw state descriptions, parameter values, device log
    `info`, addresses, IPs and hostnames are never echoed, and no result
    proves live connectivity or root cause.
29. Call `product_360` with `{"code":"SYN-RAW-001"}` or
    `{"material_id":9001}` to build a curated bounded product view with
    packaging lines, separate customer overrides, content specifications and
    (when `include_layouts=true`) layout metadata summaries. Ambiguous codes
    return candidate materials without child reads, and inactive materials
    selected by `material_id` stay visible with `active: false`.
30. Call `report_run` without local opt-in; it returns `execution_disabled`.
    Demo mode refuses execution with `catalog_unavailable` even when
    `INNOVA_REPORT_RUN` is truthy. With an approved historical connection and
    `INNOVA_REPORT_RUN` truthy (independent from `INNOVA_COSECHA_RUN`), call
    `report_run` with `{"guiitem":285,"start":"2026-11-24T01:00",
    "end":"2026-11-24T02:00","lot":77}` (or a lot-only request) to run the
    only approved variant, `cosecha_verified_template_v1`.

## Safety boundaries

Use the demo first. For historical access use an authorized Windows identity
with SELECT-only permissions. Read-only connection flags are **not** a
substitute for database permissions. Only connect approved clients: menu
names and field metadata may be confidential. Never commit connection
settings, extracted XML, business data or logs.

`cosecha_run` is disabled until the local `INNOVA_COSECHA_RUN` environment
variable is truthy (`1`, `true`, `yes` or `on`). It is independent from
`INNOVA_COSECHA_REVEAL_SQL`. The runner accepts only the pinned verified item
285 template, validates filters before reading the catalog, binds dates and
lot with `?` placeholders, limits windows to 31 days and rows to 500, and
applies the connection and query timeouts. Responses and errors never include
SQL text, even when SQL disclosure is enabled. The historical query uses
`NOLOCK`: it is not a transactional snapshot and does not guarantee UI parity.
Demo mode refuses historical execution.

`report_run` requires its own local `INNOVA_REPORT_RUN` opt-in, independent
from `INNOVA_COSECHA_RUN`, `INNOVA_COSECHA_REVEAL_SQL` and
`INNOVA_REPORT_REVEAL_SOURCE`. Four independent gates apply before any result
is returned: (1) activation and a pinned approved-variant registry containing
only `guiitem 285` (`cosecha_verified_template_v1`); (2) exact definition
SHA-256 and filter-mapping re-verification through `cosecha.py`, rejecting
drift, conflicting duplicates and malformed or non-SELECT templates without
echoing SQL; (3) selective-predicate, 31-day window, lot-only, strict integer
and `max_rows <= 500` validation before reading the definition; and (4)
bounded `fetchmany(max_rows + 1)` execution through
`bounded_sql.execute_bounded_cursor` with a 25-second per-variant timeout for
`guiitem 285`, raw `cursor.description` verification against the 22 pinned
output columns (including zero-row results), exact `Decimal` string
preservation, redacted errors and a 128 KiB MCP `indent=2` UTF-8 byte ceiling
that trims tail rows monotonically. Responses carry `status`, `demo`,
`guiitem`, `variant_id`, `sql_sha256`, `policy`, `applied_filters`, `columns`,
`rows`, `returned_count`, `truncated`, `truncation_reason`, `elapsed_ms`,
`graph_refs` and `warnings`; SQL text and parameters never appear. `--demo`
always refuses execution (`execution_disabled` without opt-in,
`catalog_unavailable` when opted in). `cosecha_run` and `lot_cross_report`
keep their independent `INNOVA_COSECHA_RUN` behavior unchanged.

`report_analyze` is static and metadata-only. It parses the stored XML
payload for any `guiitem`, hashes the exact raw untrimmed `Sql` text and
analyzes a comment- and string-literal-aware view without executing or
returning the statement. Its response never includes raw SQL text, and error
details from extraction or comparison never echo SQL text.

`lot_cross_report` requires the same local `INNOVA_COSECHA_RUN` opt-in as
`cosecha_run`, validates parameters before reading the catalog, and uses only
the pinned verified item 285 template plus the bounded `lots_by_ids` and
`orders_by_source_lots` adapter reads (parameterized and chunked at 200 ids).
It refuses grain fan-out when Cosecha rows contain duplicate non-null lot keys.
Its response never includes SQL text even when `INNOVA_COSECHA_REVEAL_SQL` is
truthy.

`sql_tables`, `sql_columns` and `sql_count` are metadata-only. There is **no**
arbitrary SQL endpoint; the separate `sql-mcp` server remains independent.
Each tool validates identifiers, filters and pagination before reading the
source and runs only fixed `?`-parameterized statements with the shared
connection and query timeouts. `sql_count` reads approximate counts from
`sys.partitions` (`index_id IN (0, 1)`), never `COUNT(*)`, and labels the
result with `approximate: true`, `source: "sys.partitions"` and a warning.
Errors are redacted and never echo server names or SQL text.

`material_lookup`, `order_lookup` and `lot_lookup` are bounded, parameterized
read-only lookups against the historical replica. Every response carries the
warning `"Read-only historical replica data; verify live Innova before
operational changes."` Replica data may lag live Innova, so verify before any
operational change. They never accept arbitrary SQL, never cache across calls,
apply the shared read-only connection and query timeouts, bracket-quote
reserved identifiers (`[order]`, `[count]`), bind every filter with `?`
placeholders and escape `LIKE` wildcards with `ESCAPE '\'`. Validation failures
map to `invalid_filter` or `invalid_pagination` before any source read;
connection and query failures map to `catalog_unavailable` with redacted
details.

`sap_packing_incidents` is opt-in only (`INNOVA_SAP_PACKING=1`) and runs one
fixed, parameterized, index-backed `dbo.proc_packs` read. It never touches
`dbo.itgr_wsstaging` or `dbo.proc_unitoplog` and never selects
`cus_SAPBarcode`, raw `custom_itgrstatusinfo`, XML, usernames or IP addresses.
A SQL `CASE` allowlists reason codes and Python normalizes unknown text to
`other_sap_rejection`, so raw status text, SOAP XML, barcodes and usernames
never leave the adapter. Responses are bounded historical replica evidence
only and never prove a hardware or cable fault; outside `--demo` a disabled or
unconfigured source returns `source_unavailable` with `demo: false` and no
demo fallback.

`report_pivot_inspect` is static and metadata-only. It reads stored report XML
through `source.form(guiitem)`, rejects `DOCTYPE`/`ENTITY` declarations before
parsing with `status: "invalid_xml"` and never echoes raw XML, and never
returns SQL or IronPython script text unless BOTH `include_source: true` and a
truthy local `INNOVA_REPORT_REVEAL_SOURCE` are present. Static findings such
as `DisplayText` misuse in `TotalsCalculation` still run on the in-memory script
without echoing it. `innova_log_errors` is opt-in only (`INNOVA_SYSTEM_LOGS=1`)
and runs a bounded, parameterized `dbo.base_log WITH (NOLOCK)` read selecting
only `id, regtime, logtype, application, obj, message, info` (never `computer`
or `username`) inside an `O(log N)` clustered primary-key `id` range found by
`find_regtime_id_bounds` (the log tables have no `regtime` index). Responses
expose only allowlisted structured fields, extracted safe tokens, hostname-
stripped `application_name` values and remediation hints; raw messages, raw
info stack traces, computers, usernames, workstation hostnames and
non-allowlisted fields never leave the adapter, and outside `--demo` a
disabled or unconfigured source returns `source_unavailable` with `demo: false`
and no demo fallback.

`integration_errors` is opt-in only (`INNOVA_INTEGRATION_LOGS=1`) and reads
bounded historical replica evidence from `dbo.itgr_wsstaging`,
`dbo.itgr_importlogs` and `dbo.itgr_exportlogs` with `WITH (NOLOCK)` after an
`O(log N)` clustered primary-key `id` bound search via
`find_regtime_id_bounds`. It never selects staging `data`, `response` or
`queryparams`, import `sourcename`, `errorinfo` or `internaldata`, or export
`errorinfo` or `rawdata`. Responses contain only allowlisted structured
fields, bounded safe identifiers (`dest_kind`, `field_name`, extracted
`missing_element`), numeric HTTP status codes `100-599` and remediation hints;
raw errortext, lasterror, responsestatus text, URLs, IPs and hostnames never
leave the adapter. Outside `--demo` a disabled or unconfigured source returns
`source_unavailable` with `demo: false` and no demo fallback.

`device_alarm_errors` is opt-in only (`INNOVA_ALARM_LOGS=1`) and reads bounded
historical replica evidence from `dbo.base_alarmevents` and
`dbo.base_devicelog` with `WITH (NOLOCK)` after the same clustered primary-key
`id` bound search, joining only allowlisted `base_alarms` metadata and passive
`base_devices` names/types. It never selects alarm `statedescription`,
`stateparamvalues` or `usercommentid`, device log `l.info` or device
`d.address`. Output classifies alarm state descriptions into allowlisted
categories (`offline`, `not_responding`, `ok_recovered`, `error_fault`,
`warning_state`, `other_state`), detects flapping rollups and reports passive
device transitions; raw descriptions, parameter values, info text, addresses,
IPs and hostnames never leave the adapter, and no result proves live
connectivity or root cause. Outside `--demo` a disabled or unconfigured source
returns `source_unavailable` with `demo: false` and no demo fallback.

`incident_memory_search` and `incident_memory_record` are the only tools that
write a local SQLite file, and only after explicit local configuration. The
store is append-only (database triggers reject updates and deletes) and accepts
only normalized structured codes plus opaque evidence references; raw logs and
free text are rejected. Both tools validate requests before checking disk or
environment, always include the warning that prior incident memory is
historical precedent only and never proves the current root cause, and list
only human-confirmed latest revisions as solutions. `incident_memory_search`
opens existing databases through an SQLite read-only URI and never creates a
missing file; `incident_memory_record` requires both
`INNOVA_INCIDENT_MEMORY_DB` and truthy `INNOVA_INCIDENT_MEMORY_WRITE`
(`1`, `true`, `yes` or `on`). In `--demo` search serves synthetic confirmed
precedent marked `demo: true` and record always refuses with
`source_unavailable` and zero disk writes. SQLite files (`*.db`, `*.db-wal`,
`*.db-shm`, `*.sqlite`, `*.sqlite3`, `*.sqlite-wal`, `*.sqlite-shm`) are
git-ignored so local operational memory stays out of Git. SQLite and OS
failures map to a redacted `status: "source_error"` without leaking paths or
exception details.

`innova_graph_status` is strictly read-only: it never creates, modifies or
migrates any file on disk. Outside `--demo`, `INNOVA_GRAPH_DB` must point to a
local absolute SQLite graph file or a `current.json` pointer manifest; `:memory:`,
`file:` URIs, relative paths, UNC paths and symlinks are rejected. Unset,
invalid or missing configured paths return `status: "source_unavailable"` with
`demo: false` and no demo fallback, directories, corrupt files and malformed
manifests map to redacted `status: "source_error"` without leaking paths or
exception details, and an incompatible stored `schema_version` returns
`status: "schema_incompatible"`. The graph is a derived historical structural
index that may be stale relative to live Innova and never proves live runtime
state or root cause. Nodes, edges and attributes are restricted to frozen
allowlists and fail-closed deny patterns that exclude secrets, IPv4 addresses,
UNC/drive paths, raw SQL/XML, emails and control characters; attributes are
canonically serialized within 2,048 UTF-8 bytes and FTS5 shadow tables index
only normalized search text. In `--demo` the tool serves a deterministic
synthetic mini-graph marked `demo: true` and never reads `INNOVA_GRAPH_DB`.

`innova_graph_search` is strictly read-only: it validates arguments before
any disk or environment access and never creates, modifies or migrates files.
Raw user text is never passed to FTS5 `MATCH`: the query is diacritic-folded
into bounded literal alphanumeric tokens (at most 12) quoted into an `AND`
expression, and exact `node_id`/`code` matches rank first. Spanish diacritics
(`Producción`/`produccion`, `Órdenes`/`ordenes`, `Guías`/`guias`, `ñ`) match
through the folded search text. Ranking is deterministic by exact-match flag,
tier priority (`core > layout > column`), active flag, relevance (`bm25` when
FTS5 is used) and node identity; `kind`, `subsystem`, `tier`, `active_only`
and bounded pagination (`page`, `page_size` 1-100, default 25) filter results.
When `kg_nodes_fts` is absent the search automatically falls back to escaped
`LIKE` matching over `search_text` with `ESCAPE '\'`. Responses echo snapshot
metadata (`snapshot_id`, `schema_version`, `builder_version`, `built_at`,
`source_hash`), `fts5_used`, `stale_warning` and `warning`, and never leak
paths or exception details. `--demo` searches the synthetic mini-graph in
memory without touching `INNOVA_GRAPH_DB`.

`innova_graph_neighbors` is strictly read-only and validates its request
before any disk or environment access; unset, invalid or missing configured
paths return `status: "source_unavailable"` with `demo: false` and no demo
fallback, schema mismatch returns `schema_incompatible`, and corrupt, unsafe or
unreadable sources return redacted `source_error` without leaking paths or
exception details. It reads only indexed incident edges for the focus node and
the referenced neighbor rows, reports multi-edge duplicates with
`evidence_count`, excludes inactive neighbors unless `include_inactive: true`,
reports an inactive focus node honestly with `active: false`, marks hubs by
kind or total degree, caps edges to `max_edges` (1-200, default 50) and reports
`total_edges` plus `truncated` without creating or modifying files. `--demo`
uses the synthetic mini-graph in memory and never reads `INNOVA_GRAPH_DB`.

`innova_graph_impact` is strictly read-only and validates its request before
any disk or environment access; it uses the same safe status mapping and
snapshot metadata as `innova_graph_search`. Impact traversal is always
directed (`direction` is `reverse` or `forward`, never undirected `both`),
cycle-safe, skips self-loops in breadth-first search, skips inactive
intermediates unless `include_inactive: true`, and applies hub gating:
generic hub kinds (`department`, `application`, `assembly`) and high-degree
nodes (degree >= 50) are included when discovered but not expanded unless
`allow_hubs: true`, and are recorded in `hub_skipped`. The start node is never
hub-blocked. Depth (1-4, default 2), returned nodes (1-200, default 100),
per-node fan-out (100) and total examined edges (5,000) are bounded; the
response reports `truncated` and exact `nodes_omitted` when a cap drops work.
Shortest-path mode requires `direction` too, traverses only `path_allowed`
edges, never crosses edges backwards or connects nodes through a shared table
undirected, and allows an inactive target node to match while reporting
`active: false`. Missing start or target nodes return `status: "not_found"`
with `missing_node_ids` and a rebuild hint. Outside `--demo` it reads only
indexed frontier edges from the configured local SQLite snapshot and never
loads the whole edge table; `--demo` runs the pure traversal in memory and
never touches `INNOVA_GRAPH_DB`.

## Incident memory

`incident_memory_search(case_id?, component?, operation?, error_code?,
include_history=false, max_rows=50)` searches local append-only incident
memory through the pure `innova_reader/incident_memory.py` domain. Optional
filters use normalized structured codes; `include_history=true` requires
`case_id` and returns every revision for that case (pending, confirmed and
rejected) alongside `items`. `max_rows` is a strict integer from 1 to 200,
default 50; truncated result sets set `truncated: true` and
`status: "truncated"`.

- Validation runs before any disk or environment access and invalid input
  returns only `error: "invalid_request"` plus a safe `detail`.
- Outside `--demo`, `INNOVA_INCIDENT_MEMORY_DB` selects one explicit local
  file path (`:memory:` and `file:` URIs are rejected). Unset, blank or invalid
  paths return `status: "source_unavailable"` with `demo: false`, empty
  `items`/`history`, `truncated: false` and no demo fallback.
- If the configured path does not exist or is not a file, the tool returns
  `status: "no_matching_evidence"` with empty results and never creates the
  database. Existing files are opened with a read-only SQLite URI
  (`?mode=ro`), so lookups do not modify the file even on schema or corruption
  errors.
- Responses include `status`, `demo`, `items`, `history`, `truncated` and
  `warning`. Each item is `{case_id, revision, status, component, operation,
  error_code, evidence_ref, cause_code, resolution_code, decided_by,
  recorded_at}`. Only the latest revision per case is listed as a solution,
  and only when it is `confirmed`; a later `rejected` revision hides the case
  from confirmed results while preserving full history.
- SQLite and OS failures map to redacted `status: "source_error"` without
  leaking file paths or exception details.

`incident_memory_record(case_id, component, operation, error_code,
evidence_ref, status="pending", cause_code?, resolution_code?, decided_by?)`
appends one revision. It validates structured codes, status and decision rules
before any disk or environment access. A `pending` revision rejects
`cause_code`, `resolution_code` and `decided_by`; `confirmed` and `rejected`
require structured `cause_code` and `resolution_code` plus
`decided_by: "human"`. In `--demo` it always returns
`status: "source_unavailable"` with `demo: true` and `revision: null` without
touching disk. Outside `--demo` it requires both `INNOVA_INCIDENT_MEMORY_DB`
and truthy `INNOVA_INCIDENT_MEMORY_WRITE`; missing opt-in returns
`source_unavailable` with `demo: false` and `revision: null`. Successful
writes return `status: "ok"`, `demo: false`, the new revision and the
precedent warning. SQLite and OS failures map to redacted
`status: "source_error"` without leaking paths or exception details.

## Knowledge graph

The derived Innova Knowledge Graph core lives in `innova_reader/kg_model.py`
(pure frozen dataclasses, allowlists, diacritic-folded search text, S9-compatible
`kg:<node_id>` evidence references and fail-closed text validation),
`innova_reader/kg_query.py` (pure search request validation, safe FTS5 literal
tokenization, `LIKE` escaping, ranking and in-memory search),
`innova_reader/kg_build.py` (hardened pure core graph builder and gated offline
CLI), `innova_reader/kg_sql_loader.py` (bounded read-only SQL Server input
loader), `innova_reader/kg_traversal.py` (pure bounded 1-hop adjacency,
deterministic edge ordering, hub-gated directed impact and shortest-path
traversal with shared validation) and `innova_reader/kg_sqlite.py` (immutable
SQLite snapshot writes with `journal_mode=DELETE`, `synchronous=FULL`,
integrity checks and zero-sidecar atomic publication plus a plain
`current.json` manifest, and indexed read-only traversal queries).
The server exposes 30 MCP tools total, including four Knowledge Graph tools:
`innova_graph_status`, `innova_graph_search`, `innova_graph_neighbors` and
`innova_graph_impact`. They open existing snapshots
read-only per call (`?mode=ro` for direct files and `?mode=ro&immutable=1` for
manifest generations), verify the required tables, the single snapshot row
invariant and stored counts, and never create or modify files.

The builder covers the core pillars with PK-based immutable ASCII node IDs:
Pillar 1 UI, menus, forms, reports, dashboards and criteria; Pillar 2 SQL schema
tables, approximate row counts, `base_objects` metadata, `base_excolumns` plus
live `sys.columns` registry drift (`aligned`, `unregistered`,
`stale_registry`); and Pillar 3 plant topology, material flow
(`proc_xactpaths` including self-loops), devices, device types/families,
services, alarms, interfaces, unit operations, unit operation sets and scripts.
Real Innova joins only are emitted, including `base_devices.router ->
base_sysprograms` and `device -> assembly`; it never fabricates `station ->
unitop` or `prunit -> device` edges. SQL text from `guiitems.xmldata`,
criteria, criteria dependencies and `excolumns.lookupquery` is analyzed only
statically: the graph stores a SHA-256 digest and table count, never raw SQL.
Raw XML, script bodies, `ScriptFile` paths, credentials (`dbpassword`,
`dbuser`, `DatabaseConnectionString`, `EncryptionPassword`), hosts/URLs/ports,
IPv4 addresses, `base_devices.address/serial/xmldata`,
`base_xmldatastore`, `base_persistentdata` and unsafe text are never stored.
The XML parser rejects `DOCTYPE` and `ENTITY` declarations and enforces byte,
depth and element caps; the SQL table-reference extractor is comment- and
string-aware, excludes CTEs and temporary tables, and classifies three-part
external database references as `external_table` and unknown one/two-part
references as `unresolved_object`.

Pillars 4-6 extend the same deterministic graph with full structural coverage:
Pillar 4 layouts (`proc_layouts` with `tier="layout"`, media types, label
macros, GS1 macros, printer-status media links and `next_layout` chains plus
self-links); Pillar 5 integrations (`itgr_extsystems`,
`itgr_importprocesses`, `itgr_importhandlers`, `itgr_importprocessd`,
`itgr_syncprofiles`, `itgr_syncdatapoints` and `base_servicerepository` with
assembly, script, unit-operation, process-unit and table edges); and Pillar 6
operations (Grader systems/graders/programs/gates/grades/algorithms,
`pack_productlists`, `proc_yieldpointp`, `proc_inventories`,
`proc_invlocations`, `proc_dayprofiles` and structural master headers
`proc_materialtypes` and `proc_boms` without bulk material rows). Layout
`layoutdata` XML is reduced to numeric `process.script.<id>`,
`process.macro.<id>` and `process.gs1macro.<id>` references plus a
`StoredProcedureName` count; integration XML uses a strict allowlist
(`ScriptId`, `UnitOperationToRun`, `DefaultProcessUnit`,
`DefaultDestinationProcessUnit`, `TableName`) and never inspects
`DatabaseConnectionString` or `EncryptionPassword`. Nodes carry deterministic
advisory S9 `incident_hints` normalized against the incident-memory code
contract, enabling a closed loop from the Knowledge Graph to the 20 live plant
read tools and S9 `incident_memory` precedent search without mutating memory.

The offline builder CLI is strictly opt-in. Set `INNOVA_GRAPH_BUILD=1` and
point to an existing absolute output directory (or set
`INNOVA_GRAPH_OUT_DIR`). Select pillars with `--pillars all`, `core` (default),
`layouts`, `integrations`, `operations`, or a comma-separated subset:

```powershell
$env:INNOVA_GRAPH_BUILD = "1"
python -B -m innova_reader.kg_build --out-dir "C:\graph-output" --pillars all
```

The CLI refuses `--demo` writes with a non-zero exit, loads bounded
`SELECT ... WITH (NOLOCK)` configuration rows through
`kg_sql_loader.load_graph_inputs_from_env(pillars=...)` (with
`load_core_graph_inputs_from_env()` preserving the core default) using the same
`INNOVA_SERVER`/`INNOVA_DATABASE`/`INNOVA_ODBC_DRIVER` environment contract as
the read-only adapter (`Trusted_Connection=yes`,
`ApplicationIntent=ReadOnly`, 15-second timeout), publishes an immutable
generation and `current.json` pointer with `publish_generation`, and prints a
redacted JSON summary with counts and `source_hash` only. `dbo.proc_layouts` is
streamed in bounded keyset batches (`LAYOUT_BATCH_SIZE = 100`,
`WHERE layout > ? ORDER BY layout ASC`); `layoutdata` XML is parsed per batch
and discarded immediately, so large XML never stays in memory or reaches the
snapshot. The loader never selects sensitive device, program, interface, XML
store, persistent data, printer status/printersettings, sync source/snapshot or
service host/port/url/protocol columns and never runs `COUNT(*)` on user
tables; approximate counts come from `sys.partitions` and small configuration
line counts are computed in Python. `itgr_importhandlers` and
`itgr_importprocessd` XML is allowlist-parsed; `base_servicerepository` and
`itgr_syncprofiles` secrets and `proc_printerstatus` free text are never
stored. `innova_graph_search` reads the resulting snapshot through safe
literal FTS5 tokens with automatic escaped `LIKE` fallback, exact
`node_id`/`code` ranking, tier/active ordering, filters and bounded pagination.
The graph remains a derived historical structural index that may be stale and
never proves live runtime state or root cause.

### Static WinForms bindings (KG-5)

The optional `--winforms-gac-version <version>` builder flag (still gated by
`INNOVA_GRAPH_BUILD=1`) enriches non-SQL forms with deterministic static
controller-to-table bindings extracted from trusted local Windows GAC assembly
metadata. Discovery reads only explicit GAC roots with explicit version
selection, hashes assembly bytes with SHA-256 and never executes CLR code or
Innova binaries, never loads assemblies and never reads `mps.config`. PE/CLI
metadata and IL decoding run in pure Python over bounded bytes, and WinForms
metadata is discovery and impact integration only; it never authorizes SQL
execution.

Snapshots without WinForms metadata remain schema `1.0.0`; enriched snapshots
emit schema `1.1.0`, add the `winforms` pillar and include normalized assembly
identities in `source_hash` so digest drift changes the hash deterministically.
Existing `1.0.0` and `1.1.0` snapshots stay readable through the same
read-only transport, unknown versions fail closed with `schema_incompatible`,
and `kg_nodes_fts` remains unpolluted because form binding attributes are stored
only in `attributes_json`. SQL-bearing forms keep their `reads` edges and never
receive duplicate WinForms edges. Bindings emit
`primary_table`/`detail_table` (`dependency`, `static_parse`, bidirectional
impact and path allowed) plus `info_join`/`one_to_one_join`/`lookup_table`
(`reference`, `static_parse`, no impact or path traversal), each with its
`wf:<digest>` evidence reference and only toward existing catalog table nodes.
Pre-publication privacy suppression drops `dbo.base_employees` and
`dbo.base_groupmembers` before edges are created.

Hub gating uses `traversal_degree`, which excludes informational
`lookup_table`, `info_join` and `one_to_one_join` edges, while payloads keep
total `degree` for compatibility. Informational lookup edges therefore cannot
promote heavily referenced tables to hubs or block blast-radius and
shortest-path traversal; pure traversal and SQLite-backed traversal keep
identical results.

## Operational plant lookups

- `material_lookup(query?, code?, material?, active_only=true,
  include_packaging=true, page=1, page_size=25)` reads `dbo.proc_materials`
  joined to `dbo.proc_materialtypes` and `dbo.proc_boms`, ordered by `code` and
  `material`. `code` matches `code` or `extcode`; `query` matches a substring
  over `code`, `name`, `shname` or `extcode`. With `include_packaging=true`
  and at least one returned material, one bounded parameterized query reads
  `dbo.proc_packagingl` lines (chunked at 200 parent ids) joined to
  `dbo.proc_materials` and attaches them as `packaging`. The secondary query is
  skipped when `include_packaging=false` or the page is empty.
- `order_lookup(code?, order?, material?, material_code?, query?,
  active_only=true, include_lines=true, page=1, page_size=25)` reads
  `dbo.proc_orders` ordered by `modified` descending and `[order]`
  descending. `material` filters orders whose `dbo.proc_orderl` lines
  reference that material; `material_code` filters orders with a line whose
  material `code` or `extcode` matches. With `include_lines=true` and at least
  one returned order, one bounded parameterized query reads `dbo.proc_orderl`
  lines (chunked at 200 order ids), attaches at most 100 lines per order and
  sets `lines_truncated: true` when an order has more. The secondary query is
  skipped when `include_lines=false` or the page is empty.
- `lot_lookup(lot?, code?, query?, active_only=false, page=1, page_size=25)`
  reads `dbo.proc_lots` ordered by `created` descending and `lot` descending.
  `query` matches a substring over `code`, `name`, `extcode` or `cus_ncert`.

Positive integer ids reject booleans and values below 1. Text filters must be
strings, reject ASCII control characters before trimming, trim surrounding
whitespace, map blank input to `None` and are limited to 128 characters after
trimming. `page` is at least 1 and `page_size` is between 1 and 100; pages are
fetched with `page_size + 1` rows to compute `has_more`. Responses include
`page`, `page_size`, echoed `filters`, `items`, `returned`, `has_more` and the
replica warning. Demo mode serves deterministic synthetic materials, packaging
lines, orders, order lines (including a truncated 105-line synthetic order) and
lots; no production rows are embedded.

## Product 360

`product_360(material_id?, code?, customer_id?, include_packaging=true,
include_content_specs=true, include_layouts=false, max_children=50)` builds
one curated read-only product view for exactly one selector: `material_id` or
exact `code`. The bounded SQL adapter runs with a dedicated 3-second query
timeout, `WITH (NOLOCK)` read-only queries and the shared bounded cursor
primitive (`fetchmany(max_rows + 1)` only, `?` parameters, raw
`cursor.description` verification, capped bytes and redacted errors).

- Material resolution reads `dbo.proc_materials` joined to
  `dbo.proc_materialtypes` and `dbo.proc_boms`. `material_id` never filters
  `active = 1`, so an inactive historical material returns `status: "ok"` with
  `active: false` instead of `not_found`.
- An exact `code` resolves candidates across both `proc_materials`
  (`code` or `extcode`) and `proc_materialc` (`custom_sapdescription1` or
  `extcode`) in the same step. Candidates are deduplicated by material with
  deterministic `matched_field` precedence `code > extcode >
  custom_sapdescription1 > customer_extcode`. More than one distinct material,
  or a truncated candidate read, returns `status: "ambiguous"` with bounded
  candidates (`candidates_truncated: true` when the sentinel read exceeds the
  candidate cap) and **zero child queries**.
- Child sections are independent bounded reads and never multiply into a
  cartesian product: `packaging` (`proc_packagingl`), `customer_overrides`
  (`proc_materialc` joined only for `base_companies.code` and `name`),
  `content_specs` (`proc_contentspecs`) and `layouts` (`proc_layouts`
  metadata only: `layout`, `code`, `name`, `active`, `mediatype`). No query
  selects `layoutdata`, `designerdata`, `xmldata`, `layoutfile` or company
  contact/logo columns. A failing optional child section degrades to
  `unavailable` without erasing the verified material root. Because
  `content_specs` and `layouts` collect foreign keys from both the material
  root and the returned `customer_overrides`, a truncated or unavailable
  `customer_overrides` section marks those requested dependent sections
  `truncated` with `upstream_truncated` or `upstream_unavailable`, preserving
  verified items and emitting a warning that they reflect only the returned
  subset of customer overrides.
- Responses carry `query`, `material`, `candidates`, `sections`, `warnings`,
  static `kg:` `graph_refs` and `incident_hints`. Demo mode serves deterministic
  synthetic product fixtures, including an inactive material, an ambiguous
  duplicate code and a SAP-code override match, marked `demo: true`.

## Scale incident search

`scale_incident_search(start, end, max_rows=50)` finds bounded scale
script-error evidence through the pure `innova_reader/incidents.py` domain.
The server calls `source.scale_events` only when the configured source
exposes a callable with that name and, when present, its availability gate
allows it. The historical `SqlCatalog.scale_events` read is disabled by
default: it requires the explicit local `INNOVA_SCALE_LOGS=1` opt-in and
without it raises `CatalogUnavailable` without any database read, so the tool
returns `status: "source_unavailable"` with empty events and `demo: false`.
The unconfigured source and opt-out path never fall back to demo data. No
device probes, raw log storage, memory writes or SQL text are involved, and
this offline change makes no live-execution claim.

When opted in, the adapter runs one fixed parameterized read against the
verified `dbo.base_log(id, regtime, obj, message, info)` signature:
`TOP (?)` rows in the half-open `regtime >= ?` / `regtime < ?` window, scoped
to `obj LIKE '%M2200TerminalController.%'` and
`message LIKE '%ScriptingError%'`, ordered by `regtime, id`. The window is
converted to naive plant-local `-03:00` datetimes for `regtime`. A SQL `CASE`
maps `info` containing
`Conversion failed when converting date and/or time from character string` to
the safe typed evidence code `sql_datetime_conversion`; raw `message` and
`info` text are never selected or returned. `event_ref` is the stringified
`base_log.id`, `asset_code` stays `null` (unknown; the controller name is not
a guessed device), and `cause` is always `unknown`. Reads use the shared
bounded `fetchmany(limit)` cap (limit 1-101), connection/query timeouts and
redacted `CatalogUnavailable` failures.

- `start` and `end` are required ISO-8601 datetimes with an explicit plant
  offset of `-03:00` (for example `2026-12-14T12:30:00-03:00`). Naive
  datetimes, `Z`, UTC or other offsets fail with `error: "invalid_datetime"`.
- The window is half-open `[start, end)`, `start` must be earlier than `end`,
  and it may not exceed 6 hours; violations fail with `error: "invalid_range"`.
- `max_rows` is an integer from 1 to 100, default 50; booleans and out-of-range
  values fail with `error: "invalid_limit"`.
- Validation runs before any source read and returns only `error` plus a safe
  `detail` string. Source failures map to `source_timeout` or `source_error`
  without echoing exception details. The source receives aware `start`/`end`
  datetimes and `max_rows + 1` as its limit; at most `max_rows` evidence events
  are returned.
- Successful responses include `status`, `start`, `end`, `max_rows`,
  `half_open`, `events`, `evidence_count`, `truncated`, `multiple_devices`,
  `asset_codes`, `unknown_asset_events` and `demo`. Status is `ok`,
  `no_matching_evidence`, `truncated`, `source_unavailable`, `source_timeout`
  or `source_error`. Events carry only `time`, `event_ref`, `asset_code`,
  `classification` (`script_error`), `evidence_code` (`sql_datetime_conversion`
  or `null`) and `cause` (`unknown`); raw English or Spanish messages are
  matched in memory and never echoed. The matcher recognizes the historical
  `Failed executing operation set, result is ScriptingError` phrase in
  addition to English and Spanish script-error wording.
- In `--demo` mode the synthetic deterministic source provides one Spanish
  script-error event at `2026-12-14T12:31:00-03:00` on `BAL-DEMO-01` plus a
  routine weighing event; demo responses are always marked `demo: true`.

Example MCP arguments for the demo window:

```json
{
  "name": "scale_incident_search",
  "arguments": {
    "start": "2026-12-14T12:30:00-03:00",
    "end": "2026-12-14T16:35:00-03:00",
    "max_rows": 50
  }
}
```

## Scale incident context

`scale_incident_context(event_ref, lookback_hours)` correlates one scale
script-error event with bounded historical station initialization and device
evidence through the pure `innova_reader/scale_correlation.py` domain. Both
arguments are required.

- `event_ref` must be a canonical positive SQL integer string as returned by
  `scale_incident_search` (`"1"` to `"2147483647"` with no sign, whitespace,
  leading zero or non-ASCII digits). Other values fail with
  `error: "invalid_event_ref"`.
- `lookback_hours` must be a strict integer from 1 to 24; booleans and values
  outside the range fail with `error: "invalid_lookback_hours"`. Validation
  runs before any source read and returns only `error` and a safe `detail`.
- The server calls optional `source.scale_context(int(event_ref),
  lookback_hours)` only. Outside `--demo`, the source must also expose both
  `scale_events_available` and `device_status_available` callables returning
  truthy; missing, disabled or unconfigured sources return
  `status: "source_unavailable"` with `correlation: null`, `demo: false` and
  no demo fallback. No implicit window expansion, device probe, raw log
  storage or memory write occurs.
- A source returning `None` yields `status: "not_found"`. Otherwise the
  returned kwargs mapping is passed to `correlate_scale(**mapping)` and never
  returned itself: the response holds the domain correlation under a separate
  `correlation` key together with `status`, `demo`, `event_ref`,
  `lookback_hours` and an indirect-historical-only warning. Status is `ok`,
  `not_found`, `source_unavailable`, `source_timeout` or `source_error`;
  source and domain failures map to redacted `source_timeout`/`source_error`
  without echoing exception details.
- In `--demo` mode event_ref `"1042"` links a deterministic synthetic
  initialization on station 1 from controller 105 and exact synthetic
  `M2200 Empaque 1` (devicetype 177) and `Impresora Empaque 1` (devicetype
  156) device rows at the synthetic `2026-12-14T12:31:00-03:00` event time.
  The existing nonnumeric `demo-scale-001` search event ref is left unchanged
  and is not accepted by this tool; use the explicit numeric example `1042`.
  Unknown numeric refs return `not_found`, and demo responses are marked
  `demo: true`.

Example MCP arguments for the demo:

```json
{
  "name": "scale_incident_context",
  "arguments": {
    "event_ref": "1042",
    "lookback_hours": 24
  }
}
```

## Passive device inventory

`device_inventory(query?, device_id?, include_inactive=false, after_id=0,
max_rows=25)` reads bounded passive configuration rows from
`dbo.base_devices` (`device`, `name`, `active`, `devicetype`, `address`)
ordered by `d.device` with keyset pagination. It is read-only and makes no
connectivity claims: `active` is a configuration flag, not live device
status, and no probe or device is contacted.

- `query` is an optional trimmed name fragment (no ASCII control characters,
  at most 128 characters after trimming, blank maps to `None`). Matching uses
  the literal `CHARINDEX(?, d.name) > 0` predicate, not wildcard `LIKE`.
- `device_id` is an optional exact positive integer; booleans and values below
  1 fail with `error: "invalid_filter"`.
- `include_inactive` is a boolean (default `false`); non-boolean values fail
  with `error: "invalid_filter"`.
- `after_id` is a non-negative keyset cursor (default `0`) and `max_rows` is
  an integer from 1 to 100 (default `25`); invalid values fail with
  `error: "invalid_pagination"` before any source read.
- The adapter runs one fixed parameterized statement with `SELECT TOP (?)`,
  `d.device > ?`, optional `d.device = ?`, optional `d.active = 1`, optional
  `CHARINDEX(?, d.name) > 0`, and `ORDER BY d.device`, fetching
  `max_rows + 1` rows with `fetchmany` to compute `has_more`. Responses include
  `status`, `demo`, echoed `filters`, `items`, `returned`, `max_rows`,
  `has_more`, `next_after_id` and the configuration-only warning.
- Historical reads require local `INNOVA_DEVICES=1` (or another truthy
  opt-in). Outside `--demo`, opt-out, missing `INNOVA_SERVER` or an
  unavailable source returns `status: "source_unavailable"` with `demo:
  false`, empty `items` and no demo fallback. Adapter failures map to
  `source_timeout` or `source_error` without echoing raw exception details.
- Device addresses stay `null` unless local `INNOVA_DEVICE_ADDRESSES` is
  truthy. Even when enabled, only plain validated IPv4 values are exposed;
  hostnames, IPv6, ports, paths, malformed values and raw addresses are never
  returned.
- In `--demo` mode deterministic synthetic devices include an inactive entry
  and a hostname entry that is never exposed; demo responses are marked
  `demo: true`.

## Passive device status

`device_status(device_id)` reads passive historical evidence for one positive
SQL integer id from `dbo.base_devices` with optional allowlisted
`dbo.proc_printerstatus` snapshot text and the latest `dbo.base_devicelog`
entry (`ORDER BY regtime DESC, id DESC`). It is read-only and makes no live
connectivity or fault-diagnosis claims.

- `device_id` must be a positive SQL integer; booleans, zero, negatives and
  values above 2147483647 fail with `error: "invalid_device_id"` before any
  source read. Unknown devices return `status: "not_found"`.
- The adapter runs one fixed parameterized statement gated by local
  `INNOVA_DEVICES=1`, fetching at most two rows with `fetchmany(2)` to reject
  duplicate join output. Raw printer text, event `info`, addresses and XML are
  never selected or returned; printer text collapses to allowlisted snapshot
  categories (`ok`, `offline`, `online_printer_not_responding`, `unknown`).
- Responses include `status`, `demo`, `device`, `printer`, `events`,
  `latest_event`, `monitor_linkage` (`available: false`, linkage unverified),
  `error` and `warnings`. Printer rows carry no timestamp
  (`timestamp_available: false`); event timestamps are reported in replica
  local time UTC-03:00 with `age` (`missing`, `future`, `recent` or `old`
  after 24 hours). Event `status_meaning` is always `unknown`.
- Outside `--demo`, opt-out, missing `INNOVA_SERVER`, unavailable sources and
  duplicate/malformed payloads return `status: "unavailable"` with an
  allowlisted safe error code and never fall back to demo data. Source
  timeouts map to `source_timeout`; other failures map to `source_error`
  without echoing raw exception details.
- In `--demo` mode synthetic devices include an active scale with an event, a
  printer with an allowlisted `ok` category, an inactive device and a device
  with no status evidence; responses are marked `demo: true`.

## SAP packing incidents

`sap_packing_incidents(start, end, max_rows=500)` detects, summarizes
minute-by-minute, and classifies SAP packing integration rejections through
the pure `innova_reader/sap_packing.py` domain and the fixed parameterized
`innova_reader/sap_packing_sql.py` reader.

- `start` and `end` are required strict ISO-8601 datetimes with an explicit
  plant offset of `-03:00`. Naive timestamps, `Z`, UTC or other offsets fail
  with `error: "invalid_window"`. The window is half-open `[start, end)`,
  `start` must be earlier than `end`, and it may not exceed 6 hours.
- `max_rows` is a strict integer from 1 to 2000, default 500; booleans and
  out-of-range values fail with `error: "invalid_limit"`. Validation runs
  before any source read and returns only `error` and a safe `detail`.
- The server calls optional
  `source.sap_packing_records(start, end, max_rows)` only when the configured
  source exposes that callable and, outside `--demo`, its
  `sap_packing_available()` gate returns truthy. Historical reads require the
  explicit local `INNOVA_SAP_PACKING=1` opt-in; opt-out, missing
  `INNOVA_SERVER`, unconfigured sources or a disabled gate return
  `status: "source_unavailable"` with `demo: false`, `classification:
  "unavailable"`, `total_packs: 0` and no demo fallback. Source timeouts map to
  `source_timeout` and other failures to `source_error` without echoing raw
  exception details.
- The adapter runs one fixed, parameterized, index-backed statement against
  `dbo.proc_packs` joined left to `dbo.proc_stations`, `dbo.proc_lots` and
  `dbo.proc_materials`, selecting only `p.id`, `p.regtime`, `p.station`,
  `s.name`, `p.lot`, `l.code`, `p.material`, `m.code`, `p.rtype`,
  `p.custom_itgrstatus` and a SQL `CASE` allowlist over
  `p.custom_itgrstatusinfo`. It never touches `dbo.itgr_wsstaging` or
  `dbo.proc_unitoplog` and never selects `cus_SAPBarcode`, raw
  `custom_itgrstatusinfo`, XML, usernames or IP addresses. The query uses
  `SELECT TOP (?)` with `max_rows + 1`, the half-open
  `p.regtime >= ? AND p.regtime < ?` predicate, `ORDER BY p.regtime, p.id`,
  naive plant-local parameter datetimes and a bounded `fetchmany` read. A
  timeout `pyodbc.OperationalError` with `HYT00`/timeout maps to `TimeoutError`;
  other `pyodbc.Error` failures map to redacted `CatalogUnavailable`.
- Allowlisted reason codes are `empty`, `ok`, `sap_program_or_inconsistency`,
  `weight_out_of_range`, `units_mismatch` and `other_sap_rejection`. Raw
  status text matching the known Spanish program/weight/unit messages maps to
  the canonical code; any other non-empty text becomes `other_sap_rejection`
  and is never echoed. Rejected records with `empty` or `ok` reasons are
  normalized to `other_sap_rejection`.
- Response fields are `status`, `start`, `end`, `half_open`, `max_rows`,
  `truncated`, `classification`, `total_packs`, `ok_count`, `rejected_count`,
  `other_count`, `rejection_rate`, `by_reason` (sorted by count descending
  then code ascending), `by_station` (`station_id`, `station_name`,
  `ok_count`, `rejected_count`, `pending_count`, `first_rejection`,
  `last_rejection`; sorted by rejected count descending then station id
  ascending with `null` last; includes stations with OK-only activity),
  `by_minute` (`minute` in `YYYY-MM-DDTHH:MM-03:00`, `ok`, `rejected`,
  `other`; chronological, only minutes with activity), `affected_lots` (sorted
  unique non-empty rejected lot codes capped at 50 with
  `affected_lots_truncated`), `affected_materials_count`,
  `overlapping_ok_and_rejected_pairs`, `warning` and `demo`. `status` is
  `ok`, `no_matching_evidence`, `truncated` or a safe source failure status.
- Classification is `no_activity` when `total_packs` is zero, `healthy` when
  no pack was rejected, `sap_service_degradation` when a
  `sap_program_or_inconsistency` rejection exists and either at least two
  stations rejected packs or at least one `(lot_id, material_id)` pair inside
  the window has both an OK and a rejected pack,
  `business_validation_rejection` when all rejection reasons are
  `weight_out_of_range`/`units_mismatch`, and `isolated_sap_rejection`
  otherwise.
- Reviewers read only historical replica data. Results never expose raw SOAP
  XML, raw status text, barcodes or usernames and never prove a hardware or
  cable fault.
- In `--demo` mode a deterministic synthetic episode on lot `SYN-LOT-901`
  with synthetic materials `SYN-MAT-A`/`SYN-MAT-B` and synthetic stations
  `Empaque Demo 1`/`Empaque Demo 2` shows prior OK packs at
  `2026-12-15T10:35:00-03:00`..`10:36:30-03:00` followed by multi-station
  `sap_program_or_inconsistency` rejections through `10:45:00-03:00`, which
  classifies as `sap_service_degradation` with `demo: true`.

Example MCP arguments for the demo window:

```json
{
  "name": "sap_packing_incidents",
  "arguments": {
    "start": "2026-12-15T10:30:00-03:00",
    "end": "2026-12-15T10:50:00-03:00",
    "max_rows": 500
  }
}
```

## PivotGrid report diagnostics

`report_pivot_inspect(guiitem, include_source=false)` reads read-only
PivotGrid/StandardReport metadata through the pure
`innova_reader/pivot_diagnostics.py` domain and the existing `source.form`
seam. `guiitem` must be a positive SQL integer (`1` to `2147483647`); booleans,
zero, negatives, out-of-range values and non-boolean `include_source` values
fail with `error` before any source read. Unknown `guiitem` values return
`not_found`. Report XML is parsed with hardened limits (maximum 2,000,000
UTF-8 bytes, nesting depth 32, element cap 50,000) and rejects
`DOCTYPE`/`ENTITY` declarations before parsing with `status: "invalid_xml"`;
details never echo raw XML.

- `shared` is true when more than one menu node references the form item and
  `menu_paths` lists each node's `guinode`, `code`, `name` and ancestry
  `path`.
- Top-level SQL metadata includes `sql_detected`, `sql_length`, `sql_sha256`
  of the raw untrimmed `<Sql>` text, comment/string-aware `tables` and
  `filters` as safe strings; the nested `sql` object also reports
  `is_stored_procedure_report` and `execute_sql_on_startup`. `sql_text` is
  included only when `include_source` is true AND local
  `INNOVA_REPORT_REVEAL_SOURCE` is truthy; otherwise an `include_source` request
  carries `source_redacted: true` and `source_reveal_env`. The statement is
  never executed.
- `layout_fields` extracts escaped `XtraSerializer` GridLayout items with
  `item_name`, `name`, `field_name`, `caption`, `area`, `area_explicit` (a
  missing or blank `Area` defaults to DevExpress `FilterArea`), `area_index`,
  `visible`, `summary_type`, `format_string` and `format_type`.
- `grid_columns` extracts each `PivotGridFieldSetup`: summary metadata,
  format fields, optional booleans, `yield_calculations`
  (`total_yield_column`, `divider_column`, `multiplication_factor`,
  `addition_constant`, `summarize_divider`, `summarize_yield`, `configured`)
  and `cell_calculation` / `totals_calculation` (`is_active`, `has_script`,
  `script_length`, `script_sha256`; `script_text` only when BOTH
  `include_source: true` and `INNOVA_REPORT_REVEAL_SOURCE` are set).
- Deterministic static findings use `{code, severity, field, detail}` and never
  contain raw SQL or script source: `shared_guiitem`, `empty_guiitem`,
  `totals_script_uses_display_text`, `cell_script_uses_custom_value`,
  `active_script_empty`, `grid_column_missing_from_layout`,
  `grid_column_in_filter_area` and `data_field_missing_grid_column`.
- In `--demo` mode a deterministic synthetic PivotGrid form item (474) returns
  metadata and findings marked `demo: true`.

## System log errors

`innova_log_errors(start, end, category="all", logtype="all",
obj_contains=None, max_rows=50)` classifies bounded structured `dbo.base_log`
signatures through `parse_system_log_errors_request` and
`classify_system_log_errors` in `innova_reader/pivot_diagnostics.py`.

- `start` and `end` are required strict ISO-8601 datetimes with explicit
  `-03:00` offset; other formats fail with `error: "invalid_datetime"`. The
  half-open window `[start, end)` requires `start < end` and at most 6 hours
  (`error: "invalid_window"`). `max_rows` is a strict integer 1-100, default
  50 (`error: "invalid_limit"`). `category` and `logtype` must be allowlisted
  (`invalid_category`, `invalid_logtype`) and optional `obj_contains` is a
  non-empty string of at most 120 characters (`invalid_obj_contains`).
  Validation runs before any source read and returns only `error` and a safe
  `detail`.
- The server calls optional `source.system_log_errors(start, end, max_rows,
  logtype=..., obj_contains=...)` only when the source exposes it and, outside
  `--demo`, its `system_log_errors_available()` gate returns truthy. Historical
  reads require local `INNOVA_SYSTEM_LOGS=1`; opt-out, missing
  `INNOVA_SERVER`, unconfigured sources or a disabled gate return
  `status: "source_unavailable"` with `demo: false`, `event_count: 0`,
  `events: []`, `truncated: false` and no demo fallback. Source timeouts map to
  `source_timeout` and other failures to `source_error` without echoing
  exception details.
- The adapter calls `find_regtime_id_bounds(cursor, "dbo.base_log", start,
  end)` (allowlisted tables only) to run one `MIN/MAX(id)` aggregate plus an
  `O(log N)` binary search on the clustered primary key; the allowlisted log
  tables have no `regtime` index. It then runs one fixed parameterized
  statement against `dbo.base_log WITH (NOLOCK)` selecting only
  `id, regtime, logtype, application, obj, message, info` (never `computer` or
  `username`) inside `id BETWEEN ? AND ? AND regtime >= ? AND regtime < ?` with
  optional `logtype = ?` and `obj LIKE ?`, ordered by `id DESC`, capped by
  `TOP (min(max(max_rows * 4, max_rows + 1), 500))` for category-filtering
  headroom, with a 15-second timeout and naive plant-local parameters.
- Events are returned newest-first and carry only `log_id`, ISO `-03:00`
  `time`, `logtype`, `severity`, `category`, `error_code`,
  hostname-stripped `application_name`, safe `obj_component`, `exception_type`,
  `event_args_type`, `missing_attribute`, `staging_record_id` and deterministic
  `remediation_hint`, plus `summary_by_category` and `summary_by_error_code`.
  Raw `message`, raw `info` stack traces, `computer`, `username` and
  workstation hostnames are never echoed. Recognized families include
  `pivot_totals_missing_display_text`, `pivot_script_missing_member`,
  `pivot_script_exception`, `ws_export_web_exception`,
  `query_execution_exception`, `ui_missing_criteria`,
  `ui_assembly_loader_exception`, `server_internal_error`,
  `scale_scripting_error` and generic error/warning/info signatures.
- In `--demo` mode deterministic synthetic records cover the main categories
  with synthetic hostname-prefixed application values and marked
  `demo: true`.

## Integration log errors

`integration_errors(start, end, source="all", only_failures=true,
export_type=None, handler_id=None, max_rows=50)` classifies bounded
`dbo.itgr_wsstaging`, `dbo.itgr_importlogs` and `dbo.itgr_exportlogs` evidence
through `parse_integration_errors_request` and
`analyze_integration_errors` in `innova_reader/observability.py`.

- `start` and `end` are required strict ISO-8601 datetimes with explicit
  `-03:00` offset (`invalid_datetime`). The half-open window `[start, end)`
  requires `start < end` and at most 6 hours (`invalid_window`). `source` must
  be one of `all`, `ws_staging`, `import_logs` or `export_logs`
  (`invalid_source`), `only_failures` must be a strict boolean
  (`invalid_only_failures`), optional `export_type` and `handler_id` are
  positive SQL integers (`invalid_export_type`, `invalid_handler_id`), and
  `max_rows` is a strict integer 1-100, default 50 (`invalid_limit`).
  Validation runs before any source read and returns only `error` and a safe
  `detail`.
- Historical reads require local `INNOVA_INTEGRATION_LOGS=1` (truthy `1`,
  `true`, `yes` or `on`). Outside `--demo` a disabled or unconfigured source
  returns `status: "source_unavailable"` with `demo: false` and empty lists,
  never falling back to demo data. Timeouts map to `source_timeout` and other
  failures to `source_error` without echoing exception details.
- The adapter starts every requested sub-source with
  `find_regtime_id_bounds(cursor, table, start, end)`; missing bounds skip that
  sub-source cleanly with no full-table `regtime` scan. Staging selects
  `id, exporttype, regtime, status, retrycount, lastretry, transfertime,
  LEFT(responsestatus, 64), LEFT(lasterror, 512)` (never `data`, `response` or
  `queryparams`), import logs never select `sourcename`, `errorinfo` or
  `internaldata`, and export logs never select `errorinfo` or `rawdata`. All
  statements use `WITH (NOLOCK)`, `?` placeholders, `TOP (max_rows + 1)` for
  newest-first event lists and a 15-second timeout.
- Events expose only allowlisted fields and remediation hints. Staging error
  families are `ws_http_server_error`, `ws_http_client_error`, `ws_timeout`,
  `ws_connection_error`, `ws_web_exception`, `ws_retry_pending`, `ws_ok` and
  `ws_unknown_error`, with only an allowlisted numeric HTTP status code
  `100-599`. Import families are `sap_program_or_inconsistency`,
  `missing_required_element` (with a bounded safe `missing_element` token),
  `data_error_not_halted`, `import_validation_error` and
  `import_generic_error`; export families are `ws_export_handler_failed` and
  `export_generic_error`. Raw errortext, lasterror, responsestatus text, URLs,
  IPs, hostnames and payloads are never echoed. Responses include
  `ws_staging_summary`, `ws_events`, `import_events`, `export_events`,
  `import_summary_by_error_code`, `import_summary_by_handler`,
  `export_summary_by_error_code`, `totals`, `truncated` and a warning.

## Device and alarm errors

`device_alarm_errors(start, end, source="all", only_active_alarms=false,
device_id=None, alarm_id=None, max_rows=50)` classifies bounded
`dbo.base_alarmevents` and `dbo.base_devicelog` evidence through
`parse_device_alarm_errors_request` and `analyze_device_alarm_errors` in
`innova_reader/observability.py`.

- `start` and `end` follow the same strict `-03:00` half-open window rules;
  `source` is one of `all`, `alarms` or `device_log` (`invalid_source`),
  `only_active_alarms` is a strict boolean (`invalid_only_active_alarms`),
  optional `device_id` and `alarm_id` are positive SQL integers
  (`invalid_device_id`, `invalid_alarm_id`), and `max_rows` is 1-100, default
  50 (`invalid_limit`).
- Historical reads require local `INNOVA_ALARM_LOGS=1`. Outside `--demo` a
  disabled or unconfigured source returns `status: "source_unavailable"` with
  `demo: false` and empty lists, never falling back to demo. Timeouts map to
  `source_timeout` and other failures to `source_error` without leaking detail.
- Both sub-sources start with `find_regtime_id_bounds`; alarm reads join
  allowlisted `dbo.base_alarms` metadata and device reads join passive
  `dbo.base_devices` names/types only. Statements use `WITH (NOLOCK)`,
  `?` placeholders, a bounded `TOP (min(max(max_rows * 4, max_rows + 1),
  500))` headroom for rollups and a 15-second timeout. Alarm
  `statedescription`, `stateparamvalues` and `usercommentid`, device log
  `l.info` and device `d.address` are never selected or returned.
- Responses expose `alarm_rollups` (`alarm_on_count`, `alarm_clear_count`,
  `flapping_detected`, allowlisted `state_categories`, latest values),
  `alarm_events`, `device_rollups` (stringified status counts), `device_events`,
  `totals`, `truncated`, `status` and a warning. State descriptions are
  classified into `offline`, `not_responding`, `ok_recovered`, `error_fault`,
  `warning_state` and `other_state`; raw descriptions, parameter values, info
  text, addresses, IPs and hostnames are never echoed, and no result proves
  live connectivity or root cause.

## SQL Server catalog metadata

- `sql_tables(query?, schema?, page=1, page_size=25)` pages non-system tables
  from `sys.tables` joined only to `sys.schemas` (never `sys.partitions`). The
  optional `query` is trimmed, limited to 128 characters without control
  characters, and matched case-insensitively as a table-name substring with
  `LIKE` wildcards escaped. `schema` is an exact identifier filter. Results are
  ordered by schema and table, fetched with `page_size + 1` rows to compute
  `has_more`, and returned as `items` of `{schema, table, full_name}`.
- `sql_columns(table, schema="dbo", page=1, page_size=100)` reads
  `sys.columns` joined to `sys.tables`, `sys.schemas` and `sys.types` in one
  bounded `fetchmany(1025)` per read and pages the result in pure Python.
  Each column reports `position`, `name`, `data_type`, `max_length`,
  `precision`, `scale`, `nullable` and `is_identity`. Unknown tables return
  `table_not_found`.
- `sql_count(table, schema="dbo")` sums `sys.partitions.rows` for heap or
  clustered indexes (`index_id IN (0, 1)`), returning `approx_rows`,
  `approximate: true`, `source: "sys.partitions"` and the approximation
  warning. Unknown tables return `table_not_found`.

Identifiers must match `^[A-Za-z_][A-Za-z0-9_]*\Z` and be at most 128
characters. `page` is at least 1 and `page_size` is between 1 and 200. Invalid
requests map to `invalid_identifier`, `invalid_query` or `invalid_pagination`
before any source read; unavailable catalogs map to `catalog_unavailable`.
Demo mode serves deterministic synthetic tables (`dbo.base_guiitems`,
`dbo.base_guinodes`, `dbo.demo_lots`, `dbo.demo_orders`, `rpt.demo_summary`)
with invented columns and counts; no production rows are embedded.


## Catalog model

- `gui` is the row category. Every main menu row shares `gui = 1`, so it never
  identifies a form.
- `guinode` identifies an entry in the menu tree. Its parent determines its path.
- `guiitem` identifies a form configuration. Multiple entries can reference it,
  and folder rows have none, so they never match a lookup.

The reader links `dbo.base_guinodes` to `dbo.base_guiitems` through
`guiitem`: nodes `751` and `800` share `guiitem = 463` and open the same form,
while node `493` carries `285` and stays unrelated. The menu read selects
`gui = 1` and keeps inactive rows so their flag stays honest, but listings hide
them. A form lookup keeps `nodes` as the list of matching guinode ids and adds
`references` with per-node `active`, `gui`, `parent`, `form` and `name` flags,
including inactive nodes and rows outside the main menu category; the menu
listing itself still shows only active `gui = 1` entries. Report fields are
read from the serialized `DataRoot/Setup` layout, each control's `CellFormat`
stays scoped to that control instead of leaking from nested controls, and SQL
presence is reported without returning or executing the embedded statement.
Cycle paths are deterministic regardless of input order. Not every form has a
layout, a SQL query or even configuration XML.

Menu paging and search use a two-stage read for fast navigation. The adapter
first loads a narrow menu index without XML payloads, slices the visible page
in memory, and only then fetches stored XML for the page's unique non-null
`guiitem` values in bounded parameterized chunks. Off-page XML is never read or
parsed, folder-only or empty pages skip the XML query entirely, and there is no
cross-call cache: every request reflects live catalog state. The resulting
`menu_list` and `menu_search` payloads are identical to the single-stage read.

## Cosecha definition inspection

`cosecha_definition` only reads historical form item `285` through
`source.form(285)` and accepts no caller-supplied hash, query or form id. It
parses the exact decoded, untrimmed `Sql` text under `DataRoot` at any depth,
verifies its UTF-8 SHA-256 against the pinned approved digest, and requires the
two direct `Mp5PivotGridGridFilter` mappings `lot`/`l`/`lot` and
`regtime`/`r`/`Fecha`. Malformed payloads, duplicate or extra definitions, and
drifted SQL or filter metadata are rejected. Errors never include SQL text.

By default the tool returns metadata only: `guiitem`, `sql_sha256`,
`sql_length`, typed `filters` (`param_name`, `table_name`, `column_name`) and
`sql_included: false`. Full SQL text is returned only when the local
`INNOVA_COSECHA_REVEAL_SQL` environment variable is truthy and the caller passes
`include_sql: true`; otherwise a request reports
`sql_omitted: env_opt_in_required`. The statement is never logged or executed.
The reusable pure parser and resolver live in `innova_reader/cosecha.py` for
the bounded runner.

## Bounded Cosecha runner

`cosecha_run` requires `INNOVA_COSECHA_RUN` to be truthy before reading the
definition or executing anything. Parameters are validated first:

- `start` and `end` must be provided together as server-local ISO-8601
  datetimes with a time component and no timezone offset; `start` must precede
  `end` and the window may not exceed 31 days.
- At least one of the registration window or a positive integer `lot` is
  required.
- `max_rows` is an integer from 1 to 500, defaulting to 100.

The runner resolves form item 285, verifies the raw untrimmed SQL SHA-256 and
approved filter mapping, then normalizes NBSP only on the execution copy. It
replaces the single active `{0}` placeholder with parameterized `AND` clauses,
ignoring commented or string-literal placeholders, and rejects drifted,
ambiguous, malformed or non-SELECT templates. Execution is a single bounded
read-only `fetchmany(max_rows + 1)` with column names derived from cursor
metadata and JSON-safe cell values. A truncated result sets `truncated: true`.
The response returns `guiitem`, `sql_sha256`, `filters`, `columns`, `rows`,
`row_count`, `max_rows`, `truncated` and the NOLOCK/UI-parity warning, never
SQL text. Demo mode refuses execution (`malformed_definition` on the synthetic
demo fixture, or `catalog_unavailable` if `DemoCatalog.execute_readonly` is
reached directly). Errors map
to `execution_disabled`, `invalid_filter`, `invalid_limit`, `definition_drift`,
`malformed_definition`, `ambiguous_definition`, `unsafe_statement` or
`catalog_unavailable` without leaking SQL, server or credential details.

## Generic report engine, equivalence and grain-safe joins

`innova_reader/report_engine.py` is pure and zero-I/O. It works across any
Innova form item, with Reporte Cosecha (`guiitem 285`) as the first verified
pilot:

- **Generic XML extraction** (`extract_report_from_nodes`) accepts any
  `guiitem`, rejects nodes with a mismatched `guiitem`, scans all non-empty
  node payloads for non-empty `<Sql>` elements, rejects conflicting SQL across
  shared nodes with `ambiguous_definition`, and extracts zero, one or more
  `Mp5PivotGridGridFilter` mappings while skipping malformed filters
  gracefully. It hashes the exact raw untrimmed UTF-8 text.
- **Static SQL analyzer** (`analyze_report_sql`) strips `--` line comments,
  `/* ... */` block comments and `'...'` string literals (including `''`
  escapes) while preserving offsets and word boundaries. It reports statement
  kind, semicolon count, write keywords, read-only eligibility, active and
  commented `{N}` placeholders, NBSP count, referenced tables (excluding CTE
  aliases, subqueries and strings/comments, with bracket normalization), and
  metrics for `UNION` branches, `NOLOCK`, wildcard projection, grouping,
  ordering, non-sargable predicates and leading-wildcard `LIKE`. Findings are
  typed `(code, severity, summary, recommendation)` records and never contain
  raw SQL text.
- **SHA-256 drift-aware registry** pins `ApprovedVariant` entries by `guiitem`
  and exact source digest; `DEFAULT_APPROVED_VARIANTS` registers the Cosecha
  digest. Status is `verified_available`, `drift_detected`, `original_only`
  or `not_eligible`. `analysis_view` emits JSON-safe metadata with
  `sql_included: false` and never raw SQL.
- **Differential equivalence** (`compare_result_sets`) indexes rows by
  `key_columns`, detects duplicate keys on each side, compares column sets,
  missing/extra keys and cells (exact for `None`/`bool`/`int`/`str`,
  tolerance-based for numeric pairs while keeping booleans distinct from
  integers), computes per-numeric-column totals and deltas, and exposes
  `to_dict()`. `equivalent` is true only for unique keys with no differences.
- **Grain-safe cross-node joins** (`join_by_grain`) validate `full`, `left` or
  `inner` joins and structurally refuse duplicate non-null join keys on either
  side with `grain_fanout_risk`, preventing silent piece or kilo multiplication.
  Combined output rows carry `has_<left>`/`has_<right>` flags and nested row
  dicts in deterministic key order. `aggregate_orders_by_lot` collapses flat
  order-line rows into one row per `sourcelot` with order and line counts,
  sorted unique order codes capped at 20 (`order_codes_truncated` flags the
  cap) and bounded numeric totals.

`report_analyze(guiitem?, guinode?)` resolves a shared form item or active
menu node and returns the generic analysis view for all matching nodes with
`optimization_status`, `drift_detected`, filters, tables, metrics and
findings. Missing SQL maps to `no_sql_found`; invalid targets map to
`invalid_request`, `not_found` or `not_a_form` before touching the source.

`lot_cross_report(start?, end?, lot?, max_rows=100)` reuses the verified
Cosecha query request validation and opt-in gate, executes the pinned template
only when `INNOVA_COSECHA_RUN` is truthy, extracts positive integer lot ids
from the rows, loads lot master and order-line rows through the bounded adapter
helpers, pre-aggregates orders per lot, and joins left-to-right by `lot` so
each Cosecha row stays one-to-one. The response includes `guiitem`,
`sql_sha256`, `filters`, `grain: "lot"`, `row_count`, `max_rows`,
`truncated`, `summary` (`matched_lot_master`, `lots_with_orders`), `rows` and
a combined `NOLOCK`/replica/UI-parity warning, never SQL text.

## Historical mode

Only after approval, install the appropriate SQL Server ODBC driver and
set `INNOVA_SERVER` locally. The default driver is ODBC Driver 17 for SQL
Server; use `INNOVA_ODBC_DRIVER` for a supported alternative. Run without
`--demo` to select the historical adapter. The connection uses a distinct
login timeout (`CONNECTION_TIMEOUT`) and query timeout (`QUERY_TIMEOUT`); the
query timeout is applied to the connection before any statement executes.
Without a configured server, requests return `catalog_unavailable`; the reader
never silently falls back to synthetic data.

## Tests

```bash
python -B -m pytest -q -p no:cacheprovider
```

The suite covers menu paging and ancestry, search by name and form class,
node activation flags, the `gui = 1` menu restriction, the shared `guiitem`
`751`/`800` → `463` with `493` → `285` kept apart, folder rows never matching,
inactive and non-main form references with per-node flags, nested `CellFormat`
isolation, deterministic cycle paths, an empty demo catalog, report field
extraction from the real `DataRoot/Setup` payload (direct `<FieldName>` grids
included), SQL detection without leakage, the adapter's fixed parameterized
statements, separate login and query timeouts, error mapping via a fake
`pyodbc`, verified Cosecha definition parsing with synthetic SQL and a
monkeypatched synthetic digest only, drift/malformed/ambiguity rejection, SQL
disclosure gating by environment plus explicit request, typed query filter and
limit validation, raw-hash-before-NBSP normalization, scanner handling of
comments/strings/placeholders, parameterized binding, bounded read-only
execution with truncation, JSON-safe cell serialization, error redaction,
demo execution refusal, SQL catalog identifier/query/pagination validation
and `LIKE` escaping, bounded `sys.tables`/`sys.columns`/`sys.partitions`
adapter queries without `sys.partitions` in table listings or `COUNT(*)` in
counts, parameter-before-source checks, approximate count views, demo catalog
metadata, and a bounded end-to-end stdio handshake (`initialize`, `tools/list`,
`tools/call`) against `--demo` with timed reads, tool discovery, SQL metadata
round-trips, plant lookup round-trips and disabled-runner refusal plus process
cleanup. Plant lookup coverage includes typed filter and pagination
validation (including boolean rejection and control characters before
trimming), `LIKE` escaping, bracket-quoted `[order]` and `[count]`, parameter
binding, chunked secondary queries at 200 ids, skipping packaging and line
queries when disabled or empty, per-order line truncation at 100, JSON-safe
date and decimal serialization, redacted adapter failures, demo fixtures and
unconfigured-source errors. Report engine coverage includes generic extraction
for arbitrary `guiitem` values with zero, one, two or malformed filters,
conflicting-SQL rejection, comment/string-aware static analysis, table
extraction excluding CTE aliases and subqueries, active versus commented
placeholders, NBSP and anti-pattern findings, SHA-256 drift and ineligibility
statuses, zero SQL leakage in views and errors, differential equivalence with
float tolerance, bool-versus-int strictness, duplicates, key/column mismatches
and numeric totals, grain-safe `full`/`left`/`inner` joins with structural
fan-out refusal, order-line pre-aggregation with code capping, bounded
`lots_by_ids` and `orders_by_source_lots` reads with chunking and redaction,
28-tool discovery and `report_analyze`/`lot_cross_report` round-trips. Incident
memory coverage includes environment gating, zero-create read-only lookups,
strict request validation before disk access, deterministic demo precedent and
write refusal, configured live pending-confirmed-rejected round-trips, history
preservation, corrupted-database error redaction, and stdio calls in demo and
unconfigured modes. Knowledge Graph coverage includes model allowlists, Spanish
diacritic folding, S9 `kg:<node_id>` reference compatibility, fail-closed deny
patterns, canonical 2,048-byte attributes, path validation, clean DELETE-journal
writes, direct and manifest read-only status reads on Windows paths with spaces
and `#`, zero-create missing-file semantics, schema/count/drift corruption
errors, symlink/manifest traversal rejection, full-file sentinel scans, demo
determinism and redacted server/stdio states. Knowledge Graph builder and
search coverage includes hardened XML DTD/ENTITY rejection and caps,
comment/string-aware SQL extraction with CTEs and external databases,
Pillars 1-3 nodes and edges, registry drift, self-loop material flow, unit
operation opdef parsing, orphan unit sets, script classification, Pillars 4-6
layouts/macros/integrations/Grader/plant masters and S9 `incident_hints`,
hardened layout and integration XML extraction with secret exclusion,
keyset-batched layout streaming, full-SQLite-byte Pillar 4-6 sentinel scans,
gated CLI publication with `--pillars all`, static SQL loader safety across
all six pillars, search request validation, exact lookup ranking, Spanish
diacritic folding, FTS5 operator injection safety, tier/active pagination, and
automatic escaped `LIKE` fallback when FTS5 tables are absent. SAP
packing coverage includes strict half-open `-03:00` window and limit
validation before source reads, opt-in `INNOVA_SAP_PACKING=1` gating without
reads, allowlist redaction of raw status/XML/barcode/username sentinels, all
classifications, minute/station aggregation and lot capping, the fixed
parameterized `dbo.proc_packs` query excluding staging, unit-oplog and barcode
tables, timeout/error redaction, and demo plus unconfigured stdio round-trips.
Pivot diagnostics and system log coverage includes hardened XML DTD/ENTITY
and malformed rejection with `status: "invalid_xml"` without raw XML leakage,
shared menu paths, GridLayout default `FilterArea` handling, full
GridColumns/YieldColumnCalculations/ScriptSetup extraction, all eight static
findings without script/SQL echo, strict dual-gate source reveal
(`include_source` AND `INNOVA_REPORT_REVEAL_SOURCE`), strict `-03:00` window,
category, log type, filter and limit validation, allowlisted structured
classification across all recognized error families with remediation hints,
hostname-stripped application names, sentinel redaction of raw
message/info/application/computer/username text, the allowlisted
`find_regtime_id_bounds` binary search and `dbo.base_log WITH (NOLOCK)` adapter
query excluding `computer` and `username`, `INNOVA_SYSTEM_LOGS=1` gating,
deterministic demo fixtures and 28-tool stdio discovery/round-trips.
Integration and alarm log coverage includes strict window, source, boolean,
identifier and limit validation before source reads, opt-in
`INNOVA_INTEGRATION_LOGS=1` and `INNOVA_ALARM_LOGS=1` gating without reads,
indexed `find_regtime_id_bounds` reads for all five log tables, exclusion of
`data`, `response`, `queryparams`, `rawdata`, `internaldata`, `errorinfo`,
`sourcename`, `statedescription`, `stateparamvalues`, `l.info` and
`d.address`, allowlisted HTTP statuses and event classifications, safe
destination and missing-element extraction, strict redaction of raw error
text and state descriptions plus URLs/IPs/hostnames, alarm flapping rollups,
device rollups, timeout/error redaction, deterministic demo fixtures and
stdio discovery/round-trips.
Scale
incident coverage includes the MCP tool contract, deterministic demo Spanish
script-error evidence marked `demo: true`, no-source `source_unavailable`
without demo fallback, typed invalid-window/limit validation before source
reads, optional `scale_events` invocation, timeout redaction, opt-in
`INNOVA_SCALE_LOGS=1` gating without reads, the fixed parameterized
`base_log` adapter query, plant-time window conversion, allowlisted evidence
codes, redacted adapter failures, and end-to-end stdio calls in demo and
unconfigured modes. Scale incident context coverage includes required
arguments and canonical numeric event-ref validation, strict 1-24 hour
validation before source reads, both-gate non-demo availability,
`source_unavailable` without demo fallback, controlled domain-stub
transport, separate `correlation` key with no raw mapping or raw device
names, redacted source and domain timeout/error failures, deterministic
demo linking for synthetic numeric event `1042`, `not_found` handling, and
offline stdio discovery/invalid-input/unconfigured calls. Device inventory coverage includes typed filter and
keyset validation before source reads, env opt-in gates without reads,
fixed `TOP (?)`/`CHARINDEX` parameterized `base_devices` SQL, `fetchmany`
`max_rows + 1` pagination, IPv4-only address validation with
`INNOVA_DEVICE_ADDRESSES` gating, redacted source failures, deterministic
demo fixtures, `source_unavailable` without demo fallback, and end-to-end
stdio discovery and calls. Device status coverage includes strict id
validation before source reads, `INNOVA_DEVICES` opt-in gating without reads,
the fixed parameterized latest-event query with `fetchmany(2)` duplicate
rejection, printer-text masking, redacted adapter failures, timeout and source
error mapping without raw details, unconfigured `source_unavailable` without
demo fallback, synthetic demo evidence, and stdio inventory-to-status
round-trips plus unknown-device handling.

The tests never open a live SQL Server connection; Knowledge Graph tests use
isolated temporary SQLite files only.

## Layout

```
innova_reader/catalog.py       pure tree, search, paging and XtraSerializer parsing
innova_reader/cosecha.py       pure verified Cosecha parser, preparation and opt-in gates
innova_reader/report_runner.py pure approved report registry, four safety gates and safe view
innova_reader/report_engine.py pure generic report analysis, equivalence and grain-safe joins
innova_reader/sql_catalog.py   pure SQL metadata validation, escaping and response views
innova_reader/plant_lookups.py pure plant lookup validation, records and response views
innova_reader/incident_memory.py append-only local SQLite incident memory, validation and gating
innova_reader/kg_model.py       pure Knowledge Graph domain, allowlists, redaction and metadata
innova_reader/kg_query.py       pure graph search validation, FTS5 tokenization and ranking
innova_reader/kg_build.py       hardened pure core graph builder and gated offline CLI
innova_reader/kg_sql_loader.py  bounded read-only SQL Server configuration input loader
innova_reader/kg_sqlite.py      immutable SQLite + FTS5 publishing, read-only status and search
innova_reader/incidents.py     pure scale incident validation, matching and safe evidence
innova_reader/scale_correlation.py pure historical scale correlation domain
innova_reader/devices.py       pure passive device validation, keyset view and IPv4 exposure
innova_reader/device_status.py pure passive device status view, freshness and safe codes
innova_reader/device_status_sql.py fixed parameterized device status evidence reader
innova_reader/sap_packing.py   pure SAP packing rejection validation, redaction and summaries
innova_reader/sap_packing_sql.py fixed parameterized SAP packing evidence reader
innova_reader/pivot_diagnostics.py pure PivotGrid report metadata, findings and system log classification
innova_reader/observability.py pure integration and device/alarm log validation, classification and redaction
innova_reader/adapter.py       read-only pyodbc seam, fixed and bounded historical reads
innova_reader/demo.py          synthetic catalog for --demo and tests
innova_reader/server.py        MCP stdio server and tool contracts
tests/                         unit, adapter and stdio integration checks
```

## Out of scope

Arbitrary SQL, catch and weight reports, live device actions, writes, exports
and schema changes are deferred until each is validated separately. Plant
lookups are read-only, bounded previews of the historical replica and must be
verified against live Innova before operational use. Historical scale log
reads are opt-in only (`INNOVA_SCALE_LOGS=1`) and this offline pilot makes no
live-query claim; `scale_incident_search` returns synthetic evidence in demo
mode and `source_unavailable` when not opted in, and
`scale_incident_context` is indirect historical evidence only, requiring both
`INNOVA_SCALE_LOGS=1` and `INNOVA_DEVICES=1` outside demo and never proving a
specific box, successful print, cable fault or root cause. Passive device inventory is
opt-in configuration evidence only (`INNOVA_DEVICES=1`, optional validated
IPv4 exposure via `INNOVA_DEVICE_ADDRESSES=1`) plus opt-in passive historical
device status evidence (`device_status`, same `INNOVA_DEVICES=1` gate); it
never contacts devices, probes connectivity or reports live status. SAP
packing integration rejection diagnostics are opt-in historical replica
evidence only (`INNOVA_SAP_PACKING=1`), summarized from indexed `dbo.proc_packs`
rows without exposing raw status text, SOAP XML, barcodes or usernames and
without proving a hardware or cable fault. PivotGrid report diagnostics are
read-only historical replica metadata and system log diagnostics
(`report_pivot_inspect` with opt-in `INNOVA_REPORT_REVEAL_SOURCE=1` source
reveal, and `innova_log_errors` with opt-in `INNOVA_SYSTEM_LOGS=1` log reads)
and must be verified against live Innova before editing or
sharing/unsharing reports; they never execute SQL or report scripts and never
expose raw log text, hostnames or PII. Integration and device/alarm log
diagnostics (`integration_errors` with opt-in `INNOVA_INTEGRATION_LOGS=1`,
`device_alarm_errors` with opt-in `INNOVA_ALARM_LOGS=1`) are bounded
historical replica evidence only, never echo raw error text, state
descriptions, response payloads or device info/addresses, and never prove
live connectivity or root cause.
This tool is a catalog reader
with read-only schema metadata tools, bounded plant lookups and one verified,
bounded historical Cosecha query with an opt-in lot cross-report pilot and an
opt-in guarded approved report runner, not an Innova client or a general SQL
console.

### Verification boundaries (0.8)

- Only active references participate in report analysis. For Cosecha,
  `verified_available` checks the source digest, ordered filter mapping and
  static read eligibility. It does not certify equivalent or faster execution.
- The lot cross-report refuses more than 2,000 total source order lines across
  all chunks (`order_line_limit`). Narrow the time window; no partial totals
  are returned.
- Packing 463 is an internal preparation experiment, not an MCP execution tool.
  Its five-column candidate preserves the original grouping. Compare the same
  fields and duplicate counts on a nonempty, untruncated window before rollout.
  No live packing equivalence or performance claim is made.
