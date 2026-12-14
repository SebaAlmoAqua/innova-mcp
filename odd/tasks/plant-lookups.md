# Plant operational lookups (v0.7) | odd/tasks/plant-lookups.md
Goal: add bounded, parameterized, read-only operational lookups (`material_lookup`, `order_lookup`, `lot_lookup`) to `innova-reader` so operators and agents can inspect materials, packaging configuration, associated production orders, and lots in < 2s without arbitrary SQL.
Base: `main` (`f889147`, v0.6.0, 236 tests passing). User authorized sequential execution with OpenCode Go DeepSeek V4.1 Flash and TDD.
Delivery: feature branch `feat/plant-lookups`, PR into `main` after independent verification and live `historico_magallanes` checks. Rollback: revert PR or checkout `main` (`f889147`).
TDD enabled: `python -B -m pytest -q -p no:cacheprovider`. Observe behavioral RED before production code, then GREEN and refactor. Delegated multi-file writer (`opencode-go/deepseek-v4.1-flash`) + independent read-only verifier.

- [x] P01 `feat/plant-lookups`: pure request/view module (`innova_reader/plant_lookups.py`), bounded parameterized adapter reads (`material_lookup` with `proc_packagingl` lines, `order_lookup` with `proc_orderl` lines and material filtering, `lot_lookup`), synthetic `DemoCatalog` fixtures, MCP tools in `server.py`, version `0.7.0`, README, and full TDD tests.
- [x] P02 Verification & live checks: independent read-only verifier PASS + live `historico_magallanes` latency & correctness checks (< 2s warm) + commit, PR, merge to `main`.

Verified schema evidence (`historico_magallanes`, read-only metadata probe):
- `dbo.proc_materials` (10,254 rows, 142 cols): PK `material`, `code`, `name`, `shname`, `extcode`, `active`, `systemtype`, `materialtype` (-> `dbo.proc_materialtypes`), `bom` (-> `dbo.proc_boms`), `pkweight`, `pieceweight`, `packsize`, `stacksize`, `palletpsize`, `palletssize`, `pklength`, `pkwidth`, `pkheight`, `barcode`, `itlabels`, `pklabels`, `stlabels`, `palabels`, `expire1`, `expire2`, `expire3`, `modified`.
- `dbo.proc_packagingl` (6,743 rows, 7 cols): `id`, `parent` (-> `proc_materials.material`), `sequence`, `packaging` (-> `proc_materials.material`), `count`, `custom_pkweight`, `custom_istare`. Verified 6,743/6,743 match `proc_materials` on both `parent` and `packaging`; `proc_materials.{it,pk,st,pa}packaging` are 100% NULL in Magallanes.
- `dbo.proc_orders` (143,247 rows, 65 cols): PK `[order]`, `code`, `name`, `extcode`, `active`, `orderstatus`, `ordertype`, `priority`, `validfrom`, `validto`, `begtime`, `endtime`, `dispatchtime`, `amount`, `curamount`, `pndamount`, `completepercentage`, `modified`.
- `dbo.proc_orderl` (161,108 rows, 112 cols): `id`, `[order]`, `sequence`, `material`, `olstatus`, `amount`, `curamount`, `pndamount`, `completepercentage`, `bom`, `sourcelot`, `prdaymin`, `prdaymax`, `expire1`, `packsize`, `cuaq_optype`, `cuaq_rutaproc`.
- `dbo.proc_lots` (4,489 rows, 79 cols): PK `lot`, `code`, `name`, `shname`, `extcode`, `active`, `lotstatus`, `lottype`, `created`, `modified`, `begtime`, `endtime`, `validfrom`, `validto`, `bom`, `expectedcount`, `currentcount`, `cus_ncert`, `plot`.

Verification evidence:
- Delegated writer (`opencode-go/deepseek-v4.1-flash`, multi-file trigger): TDD RED 3 collection errors -> GREEN 311 passed (`git diff --check` exit 0).
- Independent read-only verifier (`v07-verifier`): PASS (0 blocking, 3 minor non-blocking observations, 311 passed in 28.60s).
- Live `historico_magallanes` MCP checks (all < 2s): `material_lookup` list 1440.7 ms, text search 730.3 ms, material with 4 real `proc_packagingl` lines 511.2 ms; `order_lookup` recent 1810.8 ms, filtered by material 1643.8 ms; `lot_lookup` recent 251.0 ms; negative bool rejection `material=True` 1.0 ms (`invalid_filter`, zero DB calls).

Route: delegated direct writer (`opencode-go/deepseek-v4.1-flash`, multi-file trigger) + independent read-only verifier.
Next: Paso 3 (`v0.8` SQL query optimizer with equivalence testing + multi-node semantic joins).
