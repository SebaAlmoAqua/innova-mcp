# ODD Task: S13 — Guarded Report Runner (`report_run` with Four Independent Safety Gates)

## Status
- Branch: `feat/guarded-report-runner` (stacked on `feat/product-360` `d624eba`)
- State: Completed locally (verified; awaiting user authorization for GitHub push/PR, live graph `1.1.0` rebuild, and persistent T3 MCP env var activation)

## Goal
Add a guarded, approved-registry read-only report execution MCP tool (`report_run`, #30) built on Slice 0's `bounded_sql.execute_bounded_cursor` and `cosecha.py`'s verified definition/preparation path, enforcing four independent safety gates while keeping `cosecha_run` 100% intact and preserving Ponytail discipline (starting with `guiitem 285` only).

## Scope & Safety Boundaries
- Repository: `C:\Users\SEBASTIAN.ALMONACID\Desktop\Innova MCP` only (`Flujo Materiales` untouched).
- **Gate 1 (Activation & Registry):** Independent env opt-in `INNOVA_REPORT_RUN` (zero DB reads when disabled); explicit `ApprovedExecutionSpec` registry starting solely with `guiitem 285` (`cosecha_verified_template_v1`). Unregistered `guiitem`s (even `readonly_eligible=True`), raw SQL, and `original_only` variants fail closed before touching SQL Server.
- **Gate 2 (Definition Integrity):** Bounded `form_definition_bounded` (`SELECT TOP (51)` + `fetchmany(51)` rejecting overflow with `definition_drift`, zero unbounded `source.form()` fallback); re-verifies exact `source_sql_sha256`, filter mapping, duplicate-definition conflicts, and parameter binding before preparing execution via `cosecha.py`.
- **Gate 3 (Strict MCP Boundary & Workload Bounds):** Raw MCP argument guard strictly rejects unknown keys (`sql`, `extra_params`), string-to-int / `"null"` coercion (`guiitem="285"`, `lot="77"`, `lot="null"`, `variant_id="null"`, `max_rows="1"`), bools-as-ints, missing selective predicates, oversized windows, `max_rows > 500`, and impossible minimum `max_payload_bytes` BEFORE definition fetch or SQL execution — never echoing rejected input values.
- **Gate 4 (Execution Containment):** Per-variant timeout (`25s` empirically verified for `guiitem 285`, `10s` default), `execute_bounded_cursor` strict `fetchmany(max_rows + 1)` (zero `fetchall()`), raw `cursor.description` schema verification against pinned 22 columns (including 0-row results), exact `Decimal` preservation, monotonic MCP `indent=2` UTF-8 byte ceiling, fixed redacted errors (zero SQL/params/driver diagnostics), strict `--demo` execution refusal.
- **Non-regression:** `cosecha_run` and `lot_cross_report` keep their exact existing behavior and independent `INNOVA_COSECHA_RUN` gate; `server.py` `INSTRUCTIONS` updated consistently.

## Authorization
- User explicitly authorized S13 (`report_run` with the 4 safety gates) and read-only `guiitem 285` verification/equivalence replay on `historico_magallanes`.
- Push, PR, merge to `main`, live graph `1.1.0` rebuild, and persistent T3 MCP env var activation remain gated on explicit authorization.

## Milestones
- [x] **M1 (Empirical Live Schema & Latency Check):** Verified exact 22 raw `cursor.description` columns and selective-lot latency (`15.9s` cold, `2.16–4.96s` warm) for `guiitem 285` on `historico_magallanes`.
- [x] **M2 (S13A + S13B Implementation via DeepSeek TDD):** Implemented `innova_reader/report_runner.py`, `adapter.py`, `demo.py`, `server.py`, `README.md`, `tests/test_report_runner.py`, `tests/test_server.py`, `tests/test_stdio.py` (`45` new tests; `1,723 passed`).
- [x] **M3 (GPT-6.3 Astra Adversarial Audit & Remediation):**
  - Astra swept 16,800 single-byte budget combinations (100% pass) and isolated 5 concrete findings (3 P1: MCP raw coercion, unknown argument bypass, `TOP (50)` overflow sentinel + unbounded fallback; 2 P2: echoed validation/catalog errors, late impossible budget rejection).
  - Fixed all 5 directly with strict TDD (`11 failed` RED -> `56 passed` in `test_report_runner.py`).
- [x] **M4 (Parent Independent Verification, Live Equivalence Replay & Local Close):**
  - `python -B -m pytest -q -p no:cacheprovider`: **`1734 passed, 1 warning in 59.16s`**.
  - `git diff --check`: clean.
  - Authorized live non-empty MCP equivalence replay on `historico_magallanes` (`lot=4686`): `report_run(guiitem=285, lot=4686, max_rows=5)` matched `cosecha_run` identically (`1` row, `22` exact columns, `2.16s`, `1,997` MCP bytes, zero SQL leaks; `"SELECT MARKER"` and extra `sql` key rejected redacted with zero leaks).
  - Hygiene scan: zero IPs, hostnames, credentials, or `Co-Authored-By`.

## Verification Commands
- `python -B -m pytest -q -p no:cacheprovider` -> `1734 passed, 1 warning in 59.16s`
- `git diff --check` -> clean

## Rollback
- Revert branch `feat/guarded-report-runner` to `feat/product-360` (`d624eba`). `cosecha_run` and `report_analyze` remain unaffected.
