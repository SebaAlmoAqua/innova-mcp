# S7.1 - Scale correlation
Locator: odd/tasks/scale-correlation.md
Goal: explain a missing label using historical scale script evidence without equating controller IDs to devices or inferring a specific box, successful print or cable failure.
Scope: local feat/scale-correlation from 1f441b4. No publication, probes, raw logs, addresses, persistent configuration or plant writes. Previously authorized SQL MCP Windows historical replica reads only for known device/log sources and incident window. Additional sources or time require approval.
User TDD: behavioral RED, GREEN, refactor. Runner: python -B -m pytest -q -p no:cacheprovider. Parent verifies. RDD disabled/unmanaged (clone_local). Auto-chain, feature-branch-chain; estimate 850 authored lines, 0 so far. ~400 per task advisory only. Rollback: return to passive-devices, leave optional reads off.
- [ ] C1 Delegated research (multi-file preparation and evidence): verify safe keys, ambiguity, gaps and temporal limits. Documentation RED/GREEN N/A.
- [ ] C2 Delegated writer (domain + tests): distinguish missing, ambiguous and indirect station/device/companion printer matches. Require prior initialization from same controller, bounded evidence and exact equipment names; never assert a box or print.
- [ ] C3 Delegated writer (adapter + server + demo + tests/docs): gated parameterized bounded historical context, typed failures, no raw messages; offline stdio and regression tests. No implicit window expansion.
Parent check: historical DB identity confirmed. All 12 matching controller records in the authorized interval were errors; zero initialization rows. Prior-day evidence requires an explicit separate window. No box linkage from this check. C1 awaits research reconciliation.
