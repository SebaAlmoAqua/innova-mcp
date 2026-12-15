# Scale incident pilot | odd/tasks/scale-incidents.md
Goal: find a reported script error by plant-local time without knowing the scale; return evidence, never an inferred root cause as fact.
Scope: approved SQL MCP read only, Windows session, historico_magallanes, 2026-12-14 12:30-16:35 Puerto Natales. No device probes, raw log storage, other endpoints or publication. Synthetic fixtures only in Git.
Base: local dee3360. Rollback by reverting feature commits. RDD disabled/unmanaged (clone). Delivery: auto-chain, feature-branch-chain, forecast ~650 lines, 2203 committed. Parent verification and commits. No PR this pass.
TDD enabled by user: behavioral RED before production changes, GREEN then refactor. Full check: python -B -m pytest -q -p no:cacheprovider
- [x] S1 Delegated research (multi-source): verify available log schema, time coverage, device attribution and safe failure states. No query adapter without evidence.
- [x] S2 Delegated multi-file writer: bounded event search domain, typed outcomes, safe evidence without device requirement. Offline synthetic verification.
- [x] S3 Delegated multi-file writer: MCP tool and demo, explicit source unavailability, stdio tests and docs. Connect only proven authorized source.
- [x] S4 Delegated multi-file writer: local confirmed-case memory pilot, no raw logs, pending/confirmed/rejected, correction history. Validate locally with isolated storage.
Next: review S1 evidence before connecting any live source. Separate work units S2, S3, S4. Preserve missing evidence; no trained model or autonomous remediation.
S2 e71e38a (582 lines): 25 RED to GREEN. S4 6eb8b17 (640 lines): 44 RED to GREEN. Separate cohesive units include regression fixtures. Parent full offline suite 508 passed. RDD disabled/unmanaged. S3 pending, real log source not verified.
S1 verified dbo.base_log.regtime, obj, message, info, id via SQL MCP; 12 ScriptingError events with date conversion evidence. Device association indirect only. S3 5da2045: RED 15 then 109 focused passed, parent 521 offline passed, RDD disabled. No active live connector yet.
- [x] S5 Delegated multi-file TDD (~300 lines): opt-in historical adapter for proven base_log signature, typed date conversion evidence, no raw logs or guessed device. Offline only; no live adapter invocation under SQL MCP-only grant.
S5 c05fdb7: 587 lines including adapter+contract regression tests. RED 16 failures, 212 focused and 539 full passed independently. RDD disabled. Offline only: no live opt-in. Scope M2200/ScriptingError, no device inference. Follow-ups: adapter timezone strictness, availability exceptions, localized evidence and memory wiring.
