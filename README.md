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
    B --> L["cosecha_definition: verified item 285 metadata"]
    B --> M["cosecha_run: opt-in bounded historical SELECT"]
    C --> F["Catalog logic: hierarchy, shared IDs and report fields"]
    D --> F
    E --> F
    L --> N["Cosecha verification: pinned SHA-256, filters, disclosure gate"]
    M --> N
    F --> G{"Configured source"}
    N --> G
    G -->|"--demo"| H["Synthetic data in memory"]
    G -->|"INNOVA_SERVER set"| I["Fixed read-only queries via ODBC"]
    G -->|"Neither"| J["catalog_unavailable"]
    I --> K[("Historical SQL Server catalog")]
    L -->|"INNOVA_COSECHA_REVEAL_SQL not truthy or include_sql=false"| P["SQL text omitted (metadata only)"]
    L -->|"INNOVA_COSECHA_REVEAL_SQL truthy and include_sql=true"| Q["SQL text included (never executed)"]
    M -->|"INNOVA_COSECHA_RUN not truthy"| O["execution_disabled"]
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
demo execution refusal, and a bounded end-to-end stdio handshake
(`initialize`, `tools/list`, `tools/call`) against `--demo` with timed reads,
tool discovery and disabled-runner refusal plus process cleanup.

The tests never open a database connection.

## Layout

```
innova_reader/catalog.py   pure tree, search, paging and XtraSerializer parsing
innova_reader/cosecha.py   pure verified Cosecha parser, preparation and opt-in gates
innova_reader/adapter.py   read-only pyodbc seam, fixed and bounded historical reads
innova_reader/demo.py      synthetic catalog for --demo and tests
innova_reader/server.py    MCP stdio server and tool contracts
tests/                     unit, adapter and stdio integration checks
```

## Out of scope

Arbitrary SQL, operational records (lots, catches, weights), live device
actions, writes, exports and schema changes are deferred until each is
validated separately. This tool is a catalog reader with one verified,
bounded historical Cosecha query, not an Innova client.
