# Innova MCP | odd/tasks/innova-reader.md
Goal: independent read-only historical catalog for agents. Avoid conflating shared menu links, operational permissions and live device actions.
Authorized: local project, TDD and OpenCode Go DeepSeek V4.1 Flash. No remote deployment, registration, live DB test via new credentials, exports, mutations or raw SQL tool.
- [ ] T1 Deliver a stdio reader with paged menu/search, shared forms and report field inspection. Include module lookup for production orders, customer parameters, printers, layouts, menu editor. Prove against synthetic data and check stdio. Operational records and live controls deferred until separately validated.
Route: delegated preparation + writer (multiple nontrivial files). TDD on per user and AGENTS.md. Runner: python -B -m pytest -q -p no:cacheprovider. RED behavioral before functional changes, GREEN, refactor. Isolate MCP, domain and read-only adapter. No production data in tests.
Delivery: ask-on-risk, forecast 300 lines, actual 0. RDD on (global). Branch feat/innova-reader. Rollback: stop server; revert feature commit. Next: implement T1 and verify. No remote changes.
