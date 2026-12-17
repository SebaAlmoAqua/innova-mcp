# ODD Task: S12 — Product 360 (`product_360`) & Shared Bounded Execution Primitive (Slice 0)

## Status
- Branch: `feat/product-360` (stacked on `feat/innova-kg-winforms-bindings` `e720093`)
- State: Completed locally (verified; awaiting user authorization for GitHub push/PR)

## Goal
Deliver a curated, independently bounded read-only `product_360` MCP capability answering the real operational product prompt (material master + BOM header + packaging lines + customer product parameters `proc_materialc` + content specifications `proc_contentspecs` + label layout summaries `proc_layouts`), built on a shared transport-containment execution primitive (Slice 0) following strict TDD and Ponytail anti-bloat discipline.

## Scope & Safety Boundaries
- Repository: `C:\Users\SEBASTIAN.ALMONACID\Desktop\Innova MCP` only (`Flujo Materiales` untouched).
- **Slice 0 (`innova_reader/bounded_sql.py`):** transport containment ONLY (explicit approved timeout, parameterized execution, strict `fetchmany(max_rows + 1)` with zero `fetchall()` fallback, raw `cursor.description` verification even on 0 rows, `Decimal`-safe JSON serialization, JSON array framing byte ceiling `max_bytes >= 2`, redacted metadata/serialization/driver errors).
- **S12A (`innova_reader/product_360.py`):** reuses `MaterialRecord` and `PackagingLine` from `plant_lookups.py`; validates exact selectors (`material_id` XOR `code`, Unicode control-char rejection), refuses uniqueness whenever `candidates_truncated=True`, returns bounded candidates on ambiguity without reading children, preserves inactive materials, keeps child sections independent (zero cartesian multiplication), distinguishes `not_requested` vs `empty` vs `unverified` vs `unavailable`, propagates upstream `customer_overrides` truncation/unavailability (including after final byte trimming) into dependent sections, enforces monotonic MCP `indent=2` UTF-8 payload byte ceiling (including `demo` flag and `candidates`), and emits static zero-I/O `kg:` structural refs.
- **S12B (`adapter.py`, `demo.py`, `server.py`, `README.md`):** fixed parameterized `WITH (NOLOCK)` queries with `PRODUCT_360_QUERY_TIMEOUT = 3`, cross-source candidate deduplication before `TOP` across `proc_materials` (`code`/`extcode`) and `proc_materialc` (`custom_sapdescription1`/`extcode`), metadata-only layout/company projections (zero `xmldata`/`layoutdata`/`designerdata`/`layoutfile`/`email`/`telephone`/`prlogo`), cleared embedded `material.packaging` in `--demo`, MCP tool #29 `product_360`, zero regressions to `material_lookup`.

## Authorization
- User explicitly authorized read-only `sys.columns` schema verification and live replay against `historico_magallanes`.
- Push, PR, merge to `main`, and persistent MCP config changes remain gated on explicit authorization.

## Milestones
- [x] **M1 (Slice 0 + S12A):** Implemented `bounded_sql.py`, `product_360.py`, `test_bounded_sql.py`, `test_product_360.py` with TDD (`69 passed`, full suite `1,626 passed`).
- [x] **M2 (Authorized Live Schema Verification):** Verified `sys.columns` and clustered PKs on `historico_magallanes` for `proc_materials`, `proc_materialc`, `proc_contentspecs`, `proc_layouts`, and `base_companies`.
- [x] **M3 (S12B):** Implemented `SqlCatalog.product_360`, `DemoCatalog.product_360`, MCP tool #29 `product_360`, `README.md`, and `test_product_360_adapter.py` (`30 failed` RED -> `1,652 passed` GREEN).
- [x] **M4 (GPT-6.3 Astra Audit, Remediation, Live Replay & Local Close):**
  - First Astra audit caught 12 findings (4 P1, 4 P2, 4 P3); all 12 remediated with TDD (`22+2 failed` RED -> `1,674 passed` GREEN).
  - Astra re-check isolated 4 residual edge cases (truncated single-candidate uniqueness in core, post-byte-trim upstream propagation, MCP `indent=2` + monotonic ambiguity budget, `max_bytes=1` rejection); all 4 fixed directly with TDD (`4 failed` RED -> GREEN).
  - Live read-only MCP replay on `historico_magallanes`:
    - `code="1411173"` (`958ms`, `2,334` MCP bytes): `status="ambiguous"` returning both `[47, "SF750PR184", "custom_sapdescription1"]` and `[9965, "PK1411173", "extcode"]` with zero child reads.
    - `code="SF750PR184"` (`626ms`, `15,554` MCP bytes) & `material_id=47` (`401ms`): `customer_overrides` truncated (`row_limit`, 20) cleanly propagating `upstream_truncated` + `narrow_by=["customer_id"]` to `content_specs` (5) and `layouts` (11).
    - `code="1112523"` (`468ms`, `6,056` MCP bytes): resolved to `SF765PR192` (`material_id=703`), 6 overrides, 2 content specs, 1 layout (`available`), zero forbidden XML/PII.
  - Hygiene scan: zero IPs, hostnames, credentials, or `Co-Authored-By`.

## Verification Commands
- `python -B -m pytest -q -p no:cacheprovider` -> `1678 passed, 1 warning`
- `git diff --check` -> clean

## Rollback
- Revert branch `feat/product-360` to `feat/innova-kg-winforms-bindings` (`e720093`). Existing `material_lookup` and `order_lookup` remain unchanged.
