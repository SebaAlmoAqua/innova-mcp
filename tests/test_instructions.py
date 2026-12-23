"""Static MCP server contract: INSTRUCTIONS stays compact and safety-complete.

Budget is bytes (UTF-8), documented here as the single source of truth for the
static instruction token budget. Tool descriptions carry per-tool details; the
server-level INSTRUCTIONS must keep the shared safety contract and skill
pointer without repeating every tool signature.
"""

from innova_reader.server import INSTRUCTIONS

MAX_INSTRUCTIONS_BYTES = 4096

REQUIRED_SAFETY_PHRASES = (
    "Read-only historical Innova catalog (historico_magallanes)",
    "no arbitrary SQL endpoint",
    "never accepts arbitrary SQL",
    "SQL text is never returned",
    "grain fan-out",
    "source_unavailable",
    "demo=false",
    "never fall back to demo",
    "demo=true",
    "secrets or PII",
    "never selected or returned",
    "allowlisted structured fields",
    "validated IPv4",
    "never create or modify files",
    "FTS5 MATCH",
    "source_error",
    "schema_incompatible",
    "decided_by=human",
    "proves live connectivity",
    "never proof of current root cause",
    "verifies SHA-256",
    "pinned individually approved report_run variants",
)

REQUIRED_SKILL_POINTERS = (
    "innova-cli-vs-mcp",
    "innova-magallanes-ops",
    "python -B -m innova_reader.cli",
)


def test_instructions_stay_within_static_byte_budget():
    assert len(INSTRUCTIONS.encode("utf-8")) <= MAX_INSTRUCTIONS_BYTES


def test_instructions_keep_safety_contract_and_skill_pointers():
    for phrase in REQUIRED_SAFETY_PHRASES + REQUIRED_SKILL_POINTERS:
        assert phrase in INSTRUCTIONS, phrase
