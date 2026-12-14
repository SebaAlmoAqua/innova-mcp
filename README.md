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
    C --> F["Catalog logic: hierarchy, shared IDs and report fields"]
    D --> F
    E --> F
    F --> G{"Configured source"}
    G -->|"--demo"| H["Synthetic data in memory"]
    G -->|"INNOVA_SERVER set"| I["Fixed read-only queries via ODBC"]
    G -->|"Neither"| J["catalog_unavailable"]
    I --> K[("Historical SQL Server catalog")]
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

## Safety boundaries

Use the demo first. For historical access use an authorized Windows identity
with SELECT-only permissions. Read-only connection flags are **not** a
substitute for database permissions. Only connect approved clients: menu
names and field metadata may be confidential. Never commit connection
settings, extracted XML, business data or logs.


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
the later bounded runner.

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
disclosure gating by environment plus explicit request, and a bounded
end-to-end stdio handshake (`initialize`, `tools/list`, `tools/call`) against
`--demo` with timed reads and process cleanup.

The tests never open a database connection.

## Layout

```
innova_reader/catalog.py   pure tree, search, paging and XtraSerializer parsing
innova_reader/cosecha.py   pure verified Cosecha definition parser and disclosure
innova_reader/adapter.py   read-only pyodbc seam, fixed historical reads
innova_reader/demo.py      synthetic catalog for --demo and tests
innova_reader/server.py    MCP stdio server and tool contracts
tests/                     unit, adapter and stdio integration checks
```

## Out of scope

Executing the verified Cosecha statement (the separate bounded runner),
operational records (lots, catches, weights), live device actions, exports and
schema changes are deferred until each is validated separately. This tool is a
catalog reader, not an Innova client.
