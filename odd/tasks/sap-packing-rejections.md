# S7.2 - SAP packing rejection diagnostics | odd/tasks/sap-packing-rejections.md
Locator: odd/tasks/sap-packing-rejections.md
Goal: enable agents using `innova-reader` to automatically detect, time-series summarize, and classify SAP packing integration rejections (`Error de programa o inconsistencia`, `Peso está fuera de rango`, `unidades no corresponden a caja`) in < 1s without scanning unindexed staging tables or exposing raw SOAP XML, usernames, or barcodes.
Scope: local branch `feat/sap-packing-rejections` from `feat/scale-correlation` (`85b1c62`). Opt-in gated via `INNOVA_SAP_PACKING=1` (returns `source_unavailable` with `demo: false` when disabled). No publication, no persistent MCP config changes, no plant writes.
User TDD: behavioral RED, GREEN, refactor via OpenCode Go DeepSeek V4.1 Flash (`opencode-go/deepseek-v4.1-flash`); parent verifies independently. Runner: `python -B -m pytest -q -p no:cacheprovider`. RDD disabled clone-local. Rollback: return to `feat/scale-correlation` (`85b1c62`).

- [x] P1 Research & index verification: delegated codebase convention mapping (`s72-research-v1`) + parent DB index verification on `historico_magallanes`.
- [x] P2 Delegated TDD implementation (`opencode-go/deepseek-v4.1-flash`): pure domain (`innova_reader/sap_packing.py`), fixed indexed parameterized SQL reader (`innova_reader/sap_packing_sql.py`), adapter gate (`SqlCatalog.sap_packing_available` / `sap_packing_records`), synthetic `DemoCatalog` episode, MCP tool `sap_packing_incidents` (18 tools total), README, and full TDD tests.
- [x] P3 Independent verification & live replay: parent runs full pytest suite, reviews diff for security/redaction, replays Dec 15 10:30–10:56 SAP degradation incident via temporary `INNOVA_SAP_PACKING=1` process (confirming `sap_service_degradation`, `< 1s`, and disabled `source_unavailable`), commits locally, updates Engram.

Verified DB index & timing evidence (`historico_magallanes`, read-only):
- `dbo.itgr_wsstaging` (6.5M rows) has ONLY clustered PK `id` — `WHERE regtime >= ?` times out at 30s. Must NOT scan `itgr_wsstaging` by `regtime`.
- `dbo.proc_packs` has `ix_proc_packs_regtime`, `IX_proc_packs_regtime_rtype`, and `IX_proc_packs_rtype_custom_itgrstatus_custom_sapid_regtime_cus_SAPBarcode`.
- Indexed window query on `dbo.proc_packs` (`2026-12-15 10:30..10:56`) returned 189 rows in 128.4 ms (`(rtype=1, custom_itgrstatus=2)`: 113 OK; `(rtype=3, custom_itgrstatus=5)`: 76 rejected with `Error de programa o inconsistencia`).
- 4-hour minute aggregation (`07:00..11:00`) ran in 204.8 ms (198 minute buckets).

Verification evidence (P2 + P3):
- Delegated implementation (`s72-sap-packing-impl-v1`, `opencode-go/deepseek-v4.1-flash`): TDD RED -> GREEN `948 passed`.
- Independent parent code audit caught a bug in `sap_packing.py:259-271` where `station["pending_count"]` incremented in `else:` (`is_other`) instead of `record.rtype == 3`. Delegated TDD regression fix (`s72-pending-count-fix-v1`, RED 2 failed -> GREEN `951 passed`); parent independently re-ran `python -B -m pytest -q -p no:cacheprovider` -> `951 passed in 19.86s`, `git diff --check` clean.
- Live temporary-process replay on `historico_magallanes` (no persistent config changes):
  - Disabled opt-in: `status=source_unavailable`, `demo=False`, `classification=unavailable`, `total_packs=0`.
  - Dec 15 `10:30–11:00` (`846 ms`): `classification=sap_service_degradation`, `225` total (`126` OK, `99` rejected, `44%`), `7` overlapping OK+rejected `(lot, material)` pairs, 4 affected stations, `by_reason={'sap_program_or_inconsistency': 99}`, `pending_count=0` after all 99 packs transitioned from `rtype=3` to `rtype=4`.
  - Dec 15 `09:10–09:40` (`374 ms`): `classification=business_validation_rejection` (`weight_out_of_range=2`, `units_mismatch=1`).
  - Dec 15 `11:00–11:20` (`253 ms`): `classification=healthy` (`168` total, `164` OK, `0` rejected).

Route: delegated research (`s72-research-v1`) + delegated multi-file writer (`opencode-go/deepseek-v4.1-flash`) + independent parent verification.
Next: enable authorized opt-ins in T3 Code and/or publish v0.9 (`feat/passive-devices` -> `feat/scale-correlation` -> `feat/sap-packing-rejections`) upon user authorization, or proceed to S8 / S9.
