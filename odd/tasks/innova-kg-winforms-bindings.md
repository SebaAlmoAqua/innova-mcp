# ODD Task: KG-5 — Static WinForms Assembly Metadata Bindings

## Status
- Branch: `feat/innova-kg-winforms-bindings` (from `main` `5403d95`)
- State: Completed locally (verified; awaiting user authorization for snapshot rebuild and GitHub push/PR)

## Goal
Enrich the derived Innova Knowledge Graph (`innova_graph`) with deterministic, build-time static WinForms controller-to-table bindings extracted from local Marel `.NET` assemblies (PE/CLI metadata and IL decoding only, zero CLR execution, zero live SQL execution authorization), while fixing hub-gating degree semantics (`traversal_degree`), enforcing pre-publication privacy suppression (`base_employees`, `base_groupmembers`), and preserving `1.0.0` snapshot read compatibility alongside `1.1.0` enriched snapshots.

## Scope & Safety Boundaries
- Repository: `C:\Users\SEBASTIAN.ALMONACID\Desktop\Innova MCP` only (`Flujo Materiales` untouched).
- Pure hexagonal boundaries:
  - `innova_reader/kg_forms.py`: pure descriptor facts, inheritance-aware binding resolution, transitive privacy suppression, allowlisted diagnostics (zero I/O).
  - `innova_reader/kg_pe.py`: bounded pure-Python PE/CLI metadata & IL decoder over bytes with signature/instruction budgets, full-range RVA validation, `InfoJoinDescriptor`/`OneToOneJoinDescriptor` extraction, and `MemoryError` containment (zero filesystem/CLR execution).
  - `innova_reader/kg_gac.py`: Windows trusted-root GAC inventory discovery (`GAC_MSIL`, `GAC_32`, `GAC_64`), ancestor symlink/junction checks, explicit version selection, SHA-256 hashing (zero `mps.config` access, graceful `source_unavailable` when absent).
  - `innova_reader/kg_model.py`, `kg_build.py`, `kg_sqlite.py`, `kg_traversal.py`, `demo.py`, `README.md`: schema `1.1.0` (`READABLE_SCHEMA_VERSIONS = {"1.0.0", "1.1.0"}`), strict form-only `assembly_version` validation, `primary_table` / `detail_table` / `info_join` / `one_to_one_join` / `lookup_table` edges with `confidence = "static_parse"` and `wf:<digest>` evidence refs, `traversal_degree` hub-gating separation, zero FTS pollution, per-assembly failure isolation, fail-closed unresolved explicit assembly IDs, optional `--winforms-gac-version` CLI enrichment.
- Zero vendor DLL binaries committed to Git. Zero raw IL/SQL/XML blobs or PII persisted in graph SQLite.
- KG-5 is discovery/impact metadata ONLY; never authorizes SQL execution.

## Authorization
- User authorized implementation of KG-5 -> S12 -> S13 using OpenCode Go DeepSeek V4.1 Flash (TDD) + GPT-6.3 Astra (independent adversarial review) + parent verification.
- Push, PR, merge to `main`, live snapshot rebuild (`~/.innova-mcp/graph/current.json`), and persistent MCP config edits remain gated on explicit authorization.

## Milestones
- [x] **M1 (KG-5A + KG-5B):** Implemented `kg_forms.py`, `kg_pe.py`, `kg_gac.py` + `tests/test_kg_forms.py`, `tests/test_kg_pe.py`, `tests/test_kg_gac.py` with TDD (`36 passed`; full suite `1,521 passed`).
- [x] **M2 (KG-5C):** Integrated KG-5 into `kg_model.py`, `kg_build.py`, `kg_sqlite.py`, `kg_traversal.py`, `demo.py`, `README.md` + `tests/test_kg_winforms_integration.py` with TDD (`12 failed` RED -> `1,533 passed` GREEN).
- [x] **M3 (GPT-6.3 Astra Adversarial Audit & Remediation):**
  - First audit surfaced 11 concrete findings (5 P1, 4 P2, 2 P3); all 11 addressed with TDD (`1,554 passed`).
  - Re-check confirmed 9/11 fixed and isolated 2 remaining P1 edge cases (transitive privacy orphans in multi-hop detail chains; explicit unresolved/malformed `controllerassemblyid` fallback).
  - Both remaining P1 edge cases fixed directly with strict TDD (3 behavioral RED failures -> `236 passed` focused KG suites).
- [x] **M4 (Parent Independent Verification & Local Close):**
  - `python -B -m pytest -q -p no:cacheprovider`: **`1557 passed, 1 warning in 57.44s`**.
  - `git diff --check`: clean (exit 0).
  - Read-only in-memory local GAC `5.9.4.0` verification against real `1.0.0` snapshot (`8,180` nodes / `21,952` edges): `form:156` mutated `controllerassemblyid=999999` fails closed (`source_unavailable`, 0 bindings); `form:80`/`81` yield 0 bindings and zero `dbo.base_employees` leaks; `form:390` extracts real `info_join` -> `dbo.base_devices` and `dbo.base_systems`; `form:126` -> `dbo.proc_materialc`; `form:127` -> `dbo.proc_contentspecs`; `form:274`/`160` -> `dbo.proc_orders`; `form:125` -> `dbo.proc_materials`; hub-gating verified (`proc_orders`/`base_devices`/`proc_pos` remain `hub=False`).
  - Production hygiene scan: zero IPs, hostnames, credentials, or `Co-Authored-By`.

## Verification Commands
- `python -B -m pytest -q -p no:cacheprovider` -> `1557 passed, 1 warning in 57.44s`
- `git diff --check` -> clean

## Rollback
- Revert commit on `feat/innova-kg-winforms-bindings` to `main` (`5403d95`). Existing `1.0.0` graph snapshots remain untouched and readable via atomic `current.json` pointer.
