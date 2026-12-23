# ODD Task: S14 — Innova Reader Hardening & Standalone CLI (`I1`–`I11`)

## Status
- Branch: `feat/innova-hardening` (branched from `main` `68f0a7c`)
- State: Completed locally and independently verified (`2041 passed, 1 warning in 100.08s`, `git diff --check` clean).
- Push, PR, merge to `main`, and live SQL verification remain gated on explicit user authorization.

## Goal
Resolve P0/P1 reliability, protocol, SQL safety, and concurrency defects identified in the cross-MCP audit using strict TDD + Ponytail (`full`) vertical slices, and add a zero-dependency standalone `innova` `argparse` CLI (`pyproject.toml`).

## Slices & Commits

| Slice | Commit | Summary |
|---|---|---|
| `I1` | `4ee5000` | `feat(mcp): declare tool annotations and signal tool errors` — stdlib `tool_meta.py` (25 DB-RO, 6 local-RO, 2 local-append), `ToolAnnotations` on all 33 tools, payload-preserving `CallToolResult(..., is_error=True)`. |
| `I3` | `84d6dff` | `fix(incident-memory): serialize append revisions with immediate transaction` — `BEGIN IMMEDIATE`, `busy_timeout=5000`, `journal_mode=DELETE`, `synchronous=FULL`, `no_replace` trigger. |
| `I4` | `57588b2` | `fix(observability): preserve safe labels and cap alarm rollups` — preserve interior `-`/`.`/`/` plant names while keeping host/URL/IPv4 redaction; cap `alarm_rollups`/`device_rollups` to `max_rows`. |
| `I8` | `eda84e8` | `fix(report-engine): scan double-quoted SQL identifiers` — blank `"..."` (and `""` escapes) in keyword/semicolon scan view. |
| `I9` | `a6120dd` | `fix(catalog): reject DTD and entity declarations in catalog XML` — case-insensitive `<!DOCTYPE`/`<!ENTITY` guard before `ET.fromstring`. |
| `I2` | `d995f09` | `fix(playbook): detect KG staleness by source hash` — nullable `verified_source_hash` column + read-only legacy fallback + write migration + active KG `source_hash` comparison. |
| `I5` | `3e4c425` | `fix(adapter): escape log LIKE input and detect truncation with lookahead` — `escape_like` + `ESCAPE '\'` on `obj_contains`; `scan_limit + 1` lookahead on system/alarm/device logs. |
| `I6` | `7493b09` | `fix(adapter): close read-only ODBC connections` — `_managed_connection` closes all 11 `pyodbc.connect` sites in `finally`. |
| `I7` | `925fd33` | `fix(pivot): pass menu ancestry and preserve safe application names` — `report_pivot_inspect` merges `menu_index()`/`menu()` ancestry; `_looks_like_host` preserves hyphenated app names. |
| `I10` | `303f4ac` | `fix(adapter): bound scale event reads by clustered id window` — `scale_events` routes through `find_regtime_id_bounds` before querying `dbo.base_log`. |
| `I11` | `61096f9` | `feat(cli): add standalone read-only innova argparse CLI` — `pyproject.toml`, `cli.py` (`doctor`, `--describe`, `kg-build`, `call`, `--demo`, `--format json|jsonl|table|csv`, `--compact`, Windows `reconfigure_stdio()`, exit codes `0/1/2/3/4`), parity tests. |

## Verification Evidence
- `python -B -m pytest -q -p no:cacheprovider -m "not live_sql and not browser"` -> `2041 passed, 1 warning in 100.08s`
- `git diff --check` -> clean
- Live CLI smoke tests (`--demo doctor`, `--demo --format table call menu_search --arg query=Impresoras`) -> verified clean UTF-8 output and trailing newline.

## Rollback
- Revert `feat/innova-hardening` to `main` (`68f0a7c`) or revert individual slice commits cleanly. No persistent SQLite migrations occur on read paths.
