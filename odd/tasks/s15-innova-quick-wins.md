# ODD Task: S15 — Innova Quick Wins (`QW1`–`QW4`)

## Status
- Branch: `feat/innova-quick-wins` (branched from `main` `fb84d0f`)
- State: Completed locally and independently verified (`2057 passed, 1 warning`, `git diff --check` clean).
- Push, PR, merge and release remain gated on explicit user authorization.

## Goal
Apply the four highest-ROI post-hardening quick wins with strict TDD + Ponytail (`full`): CLI version/parameter discovery, static instruction token budget reduction, opt-in redacted stderr audit log, and Knowledge Graph manifest/pruning hygiene.

## Slices

| Slice | Commit | Summary |
|---|---|---|
| `QW1` | `d7f707b` | `feat(cli): add --version and tool parameter discovery` — global `--version`, `--describe` exposes per-tool `properties`/`required`, `call <tool> --help` renders name/description/parameters; schemas read from `server.py` via stdlib AST with zero `mcp` import. |
| `QW2` | `618018d` | `perf(mcp): trim server instructions under static byte budget` — `INSTRUCTIONS` reduced from 11,491 to 3,164 bytes (-72.5%) keeping safety contract, opt-ins and skill pointers; `tests/test_instructions.py` enforces 4096-byte budget and required phrases. |
| `QW3` | `e749bd1` | `feat(observability): add opt-in redacted stderr audit log` — `INNOVA_AUDIT_LOG=1` writes one compact stderr JSON line (`event`, `tool`, `ok`) with allowlisted tool names, no args/SQL/paths/secrets, fail-open; documented in README. |
| `QW4` | `55278c8` | `fix(kg): validate manifest hash on read and prune obsolete generations` — manifest `schema_version`/`source_hash` validated against `kg_snapshots` before reads (redacted fail-closed errors), and `publish_generation` prunes stale `innova_graph-<version>-<16hex>.sqlite` files/sidecars keeping the current generation and any generation explicitly referenced by `INNOVA_GRAPH_DB`. |

## Verification Evidence
- `python -B -m pytest -q -p no:cacheprovider -m "not live_sql and not browser"` -> `2057 passed, 1 warning in 97.18s`
- `git diff --check` -> clean
- Editable CLI smoke (from `Desktop\Flujo Materiales`): `python -B -m innova_reader.cli --version` -> `1.2.0`; `python -B -m innova_reader.cli call menu_search --help` -> parameter list with `query` required.

## Rollback
- Revert individual slice commits; no read-path persistence changes.
