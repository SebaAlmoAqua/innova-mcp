"""Standalone command-line interface for the read-only Innova reader.

The CLI stays local-first: ``--help``, ``--describe`` and ``doctor`` never
import the MCP runtime or open a SQL connection. Tool dispatch happens lazily
inside ``call`` so the CLI and the MCP server share the same handlers.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import csv
import io
import json
import os
import platform
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .tool_meta import TOOL_HINTS

_TRUTHY = frozenset({"1", "true", "yes", "on"})

GATE_ENV_VARS = (
    "INNOVA_SERVER",
    "INNOVA_COSECHA_RUN",
    "INNOVA_REPORT_RUN",
    "INNOVA_REPORT_REVEAL_SOURCE",
    "INNOVA_SCALE_LOGS",
    "INNOVA_DEVICES",
    "INNOVA_DEVICE_ADDRESSES",
    "INNOVA_SAP_PACKING",
    "INNOVA_SYSTEM_LOGS",
    "INNOVA_INTEGRATION_LOGS",
    "INNOVA_ALARM_LOGS",
    "INNOVA_SHIFTS",
    "INNOVA_INCIDENT_MEMORY_WRITE",
    "INNOVA_PLAYBOOK_WRITE",
)

ROW_KEYS = (
    "items",
    "events",
    "records",
    "rows",
    "nodes",
    "edges",
    "materials",
    "columns",
    "cases",
    "datasets",
    "checks",
    "routes",
    "shifts",
)

_POLICY_GATE_ERRORS = frozenset(
    {
        "execution_disabled",
        "catalog_unavailable",
        "memory_write_disabled",
        "demo_read_only",
    }
)

_SOURCE_ERROR_STATUSES = frozenset(
    {
        "source_unavailable",
        "source_timeout",
        "source_error",
        "not_found",
        "unavailable",
        "error",
    }
)


def reconfigure_stdio() -> None:
    """Force UTF-8 stdout/stderr when the host streams support it."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _truthy(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name)
    return isinstance(value, str) and value.strip().lower() in _TRUTHY


def _store_path(env: Mapping[str, str], name: str) -> Path | None:
    raw = env.get(name)
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    return Path(stripped)


def _store_state(
    path: Path | None, *, writable: bool | None = None
) -> dict[str, bool]:
    configured = path is not None
    present = False
    readable = False
    if path is not None:
        try:
            present = path.is_file()
            readable = present and os.access(path, os.R_OK)
        except OSError:
            pass
    state: dict[str, bool] = {
        "configured": configured,
        "present": present,
        "readable": readable,
    }
    if writable is not None:
        state["writable"] = bool(configured and writable)
    return state


_TOOL_METADATA_CACHE: dict[str, dict[str, Any]] | None = None
_MODULE_CONSTANTS_CACHE: dict[str, dict[str, Any]] = {}
_SERVER_MODULE_ALIASES: dict[str, str] | None = None


def _server_module_aliases() -> dict[str, str]:
    global _SERVER_MODULE_ALIASES
    if _SERVER_MODULE_ALIASES is not None:
        return _SERVER_MODULE_ALIASES
    path = Path(__file__).with_name("server.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
    _SERVER_MODULE_ALIASES = aliases
    return aliases


def _module_constants(module_name: str) -> dict[str, Any]:
    module_name = _server_module_aliases().get(module_name, module_name)
    cached = _MODULE_CONSTANTS_CACHE.get(module_name)
    if cached is not None:
        return cached
    path = Path(__file__).with_name(f"{module_name}.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants: dict[str, Any] = {}
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        if value is None or not isinstance(value, ast.Constant):
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = value.value
    _MODULE_CONSTANTS_CACHE[module_name] = constants
    return constants


def _resolve_default(node: ast.expr) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _resolve_default(node.operand)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return -value
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        constants = _module_constants(node.value.id)
        if node.attr in constants:
            return constants[node.attr]
    raise ValueError("Unsupported tool parameter default.")


def _annotation_schema(node: ast.expr | None) -> dict[str, Any]:
    if node is None:
        raise ValueError("Missing tool parameter annotation.")
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides = (node.left, node.right)
        none_sides = [
            side
            for side in sides
            if isinstance(side, ast.Constant) and side.value is None
        ]
        if len(none_sides) == 1:
            other = sides[0] if sides[1] is none_sides[0] else sides[1]
            return {"anyOf": [_annotation_schema(other), {"type": "null"}]}
    if isinstance(node, ast.Name):
        types = {
            "str": "string",
            "int": "integer",
            "_ToolInt": "integer",
            "bool": "boolean",
            "_ToolBool": "boolean",
        }
        if node.id in types:
            return {"type": types[node.id]}
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        if node.value.id == "list":
            return {
                "items": _annotation_schema(node.slice),
                "type": "array",
            }
    raise ValueError(f"Unsupported tool parameter annotation: {ast.unparse(node)}")


def _tool_metadata() -> dict[str, dict[str, Any]]:
    global _TOOL_METADATA_CACHE
    if _TOOL_METADATA_CACHE is not None:
        return _TOOL_METADATA_CACHE
    source_path = Path(__file__).with_name("server.py")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    metadata: dict[str, dict[str, Any]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        description: str | None = None
        is_tool = False
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if isinstance(func, ast.Attribute) and func.attr == "tool":
                is_tool = True
                for keyword in decorator.keywords:
                    if (
                        keyword.arg == "description"
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, str)
                    ):
                        description = keyword.value.value
        if not is_tool:
            continue
        positional = node.args.args
        missing = [None] * (len(positional) - len(node.args.defaults))
        defaults = [*missing, *node.args.defaults]
        properties: dict[str, Any] = {}
        required: list[str] = []
        for argument, default in zip(positional, defaults):
            property_schema = _annotation_schema(argument.annotation)
            property_schema["title"] = argument.arg.replace("_", " ").title()
            if default is None:
                required.append(argument.arg)
            else:
                property_schema["default"] = _resolve_default(default)
            properties[argument.arg] = property_schema
        metadata[node.name] = {
            "description": description or "",
            "properties": properties,
            "required": required,
        }
    _TOOL_METADATA_CACHE = metadata
    return metadata


def build_describe_payload() -> dict[str, Any]:
    metadata = _tool_metadata()
    commands = []
    for name, hints in TOOL_HINTS.items():
        tool_metadata = metadata.get(name, {})
        commands.append(
            {
                "name": name,
                "annotations": dict(hints),
                "properties": tool_metadata.get("properties", {}),
                "required": list(tool_metadata.get("required", [])),
            }
        )
    return {
        "schema": "reader.cli/v1",
        "tool": "innova",
        "version": __version__,
        "commands": commands,
    }


def _schema_type_name(schema: Mapping[str, Any]) -> str:
    if "type" in schema:
        return str(schema["type"])
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        names = [
            _schema_type_name(part)
            for part in any_of
            if isinstance(part, Mapping)
        ]
        if names:
            return " | ".join(names)
    return "value"


def _format_tool_help(tool_name: str) -> str | None:
    tool = _tool_metadata().get(tool_name)
    if tool is None:
        return None
    properties = tool["properties"]
    required = list(tool["required"])
    required_set = set(required)
    lines = [tool_name, "", tool["description"], "", "Parameters:"]
    if properties:
        for name, schema in properties.items():
            marker = "required" if name in required_set else "optional"
            details = [_schema_type_name(schema), marker]
            if "default" in schema:
                details.append(
                    "default=" + json.dumps(schema["default"], ensure_ascii=False)
                )
            lines.append(f"  {name} ({', '.join(details)})")
    else:
        lines.append("  (none)")
    lines.extend(["", "Required: " + (", ".join(required) if required else "(none)")])
    return "\n".join(lines)


def _tool_help_request(argv: Sequence[str]) -> str | None:
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--format":
            index += 2
            continue
        if token.startswith("--format="):
            index += 1
            continue
        if token in {"--demo", "--compact", "--describe"}:
            index += 1
            continue
        if token in {"-h", "--help", "--version"}:
            return None
        if token == "call":
            tool_name: str | None = None
            rest = argv[index + 1 :]
            rest_index = 0
            while rest_index < len(rest):
                current = rest[rest_index]
                if current in {"--arguments", "--arguments-file", "--arg"}:
                    rest_index += 2
                    continue
                if current.startswith(
                    ("--arguments=", "--arguments-file=", "--arg=")
                ):
                    rest_index += 1
                    continue
                if current in {"-h", "--help"}:
                    return tool_name
                if not current.startswith("-") and tool_name is None:
                    tool_name = current
                rest_index += 1
            return None
        if not token.startswith("-"):
            return None
        index += 1
    return None


def build_doctor_payload(
    *, demo: bool = False, environ: Mapping[str, str] | None = None
) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    gates: dict[str, bool] = {}
    for name in GATE_ENV_VARS:
        if name == "INNOVA_SERVER":
            raw = env.get(name)
            gates[name] = isinstance(raw, str) and bool(raw.strip())
        else:
            gates[name] = _truthy(env, name)

    if demo:
        mode = "demo"
    elif gates["INNOVA_SERVER"]:
        mode = "live"
    else:
        mode = "unconfigured"

    graph_path = _store_path(env, "INNOVA_GRAPH_DB")
    memory_path = _store_path(env, "INNOVA_INCIDENT_MEMORY_DB")
    playbook_path = _store_path(env, "INNOVA_PLAYBOOK_DB")
    stores = {
        "graph": _store_state(graph_path),
        "memory": _store_state(
            memory_path, writable=gates["INNOVA_INCIDENT_MEMORY_WRITE"]
        ),
        "playbook": _store_state(
            playbook_path, writable=gates["INNOVA_PLAYBOOK_WRITE"]
        ),
    }

    python_ok = sys.version_info >= (3, 11)
    source_ok = mode in {"demo", "live"}
    checks = [
        {"name": "python", "ok": bool(python_ok)},
        {"name": "source", "ok": bool(source_ok)},
    ]
    return {
        "schema": "reader.doctor/v1",
        "tool": "innova",
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "mode": mode,
        "ok": all(check["ok"] for check in checks),
        "gates": gates,
        "stores": stores,
        "checks": checks,
    }


def _extract_rows(payload: Any) -> list[dict[str, Any]] | None:
    if isinstance(payload, list):
        if all(isinstance(item, dict) for item in payload):
            return payload
        return None
    if not isinstance(payload, dict):
        return None
    for key in ROW_KEYS:
        if key not in payload:
            continue
        value = payload[key]
        if isinstance(value, list) and all(
            isinstance(item, dict) for item in value
        ):
            return value
    return None


def _columns(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    return columns


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float, list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _kv_rows(payload: Any) -> list[dict[str, str]]:
    if isinstance(payload, dict):
        return [
            {"key": str(key), "value": _cell(value)}
            for key, value in payload.items()
        ]
    return [{"key": "value", "value": _cell(payload)}]


def _render_csv(rows: Sequence[Mapping[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    columns = _columns(rows)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(column)) for column in columns])
    return buffer.getvalue()


def _render_table(rows: Sequence[Mapping[str, Any]]) -> str:
    columns = _columns(rows)
    if not columns:
        return ""
    matrix = [
        [_cell(row.get(column)) for column in columns] for row in rows
    ]
    widths = []
    for index, column in enumerate(columns):
        widths.append(
            max([len(column)] + [len(row[index]) for row in matrix])
        )
    lines = [
        "  ".join(
            column.ljust(widths[index])
            for index, column in enumerate(columns)
        ).rstrip(),
        "  ".join("-" * width for width in widths).rstrip(),
    ]
    for row in matrix:
        lines.append(
            "  ".join(
                row[index].ljust(widths[index])
                for index in range(len(columns))
            ).rstrip()
        )
    return "\n".join(lines)


def format_payload(
    payload: Any, fmt: str = "json", *, compact: bool = False
) -> str:
    if fmt == "json":
        if compact:
            return json.dumps(
                payload, ensure_ascii=False, separators=(",", ":")
            )
        return json.dumps(payload, ensure_ascii=False, indent=2)
    rows = _extract_rows(payload)
    if fmt == "jsonl":
        if rows is not None:
            return "\n".join(
                json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                for row in rows
            )
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    table_rows = rows if rows else _kv_rows(payload)
    if fmt == "csv":
        return _render_csv(table_rows)
    if fmt == "table":
        return _render_table(table_rows)
    raise ValueError("Unsupported output format.")


def _parse_arg_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _parse_call_arguments(
    args: argparse.Namespace,
) -> tuple[dict[str, Any] | None, str | None]:
    modes = [
        args.arguments_json is not None,
        args.arguments_file is not None,
        bool(args.arg_pairs),
    ]
    if sum(modes) > 1:
        return None, "invalid_arguments"
    if args.arguments_json is not None:
        try:
            parsed = json.loads(args.arguments_json)
        except json.JSONDecodeError:
            return None, "invalid_arguments"
        if not isinstance(parsed, dict):
            return None, "invalid_arguments"
        return parsed, None
    if args.arguments_file is not None:
        try:
            with open(
                args.arguments_file, encoding="utf-8-sig"
            ) as handle:
                parsed = json.load(handle)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None, "invalid_arguments"
        if not isinstance(parsed, dict):
            return None, "invalid_arguments"
        return parsed, None
    parsed_args: dict[str, Any] = {}
    for pair in args.arg_pairs:
        if "=" not in pair:
            return None, "invalid_arguments"
        key, _, raw = pair.partition("=")
        key = key.strip()
        if not key:
            return None, "invalid_arguments"
        parsed_args[key] = _parse_arg_value(raw)
    return parsed_args, None


def _invoke_tool(
    tool_name: str, arguments: dict[str, Any], *, demo: bool
) -> tuple[Any, bool]:
    # ponytail: lazy server dispatch avoids duplicating 33 handlers and keeps
    # CLI/MCP 100% in sync; extract service layer only if startup budget requires it
    from mcp.server.mcpserver.exceptions import ToolError

    from .adapter import SqlCatalog
    from .demo import DemoCatalog
    from .server import _Unconfigured, build_server

    if demo:
        source: Any = DemoCatalog()
    else:
        live = SqlCatalog.from_env()
        source = live if live is not None else _Unconfigured()
    server = build_server(source)
    try:
        result = asyncio.run(server.call_tool(tool_name, arguments))
    except ToolError:
        return {
            "error": "invalid_arguments",
            "detail": "Tool arguments failed validation.",
        }, True

    content = getattr(result, "content", None) or []
    text = getattr(content[0], "text", "") if content else ""
    try:
        payload = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Tool returned a non-JSON payload.") from exc
    return payload, bool(getattr(result, "is_error", False))


def _exit_code(
    payload: Any,
    is_error: bool,
    *,
    tool_name: str,
    demo: bool,
) -> int:
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, str):
        if error in _POLICY_GATE_ERRORS:
            return 3
        if error.startswith("invalid_") or error == "unsafe_statement":
            return 2
        return 1
    if isinstance(payload, dict):
        hints = TOOL_HINTS.get(tool_name, {})
        if (
            demo
            and is_error
            and hints.get("readOnlyHint") is False
            and payload.get("status") == "source_unavailable"
            and payload.get("demo") is True
        ):
            return 3
        status = payload.get("status")
        if isinstance(status, str) and status in _SOURCE_ERROR_STATUSES:
            return 1
        if payload.get("error"):
            return 1
    if is_error:
        return 1
    return 0


def _write_output(text: str) -> None:
    if text and not text.endswith("\n"):
        text += "\n"
    sys.stdout.write(text)


def _write_error(
    code: str, detail: str, fmt: str, compact: bool
) -> None:
    payload = {"error": code, "detail": detail}
    _write_output(format_payload(payload, fmt, compact=compact))


def _handle_call(args: argparse.Namespace) -> int:
    arguments, error = _parse_call_arguments(args)
    if error is not None:
        _write_error(
            error,
            "Arguments must be one JSON object, JSON file, or key=value list.",
            args.format,
            args.compact,
        )
        return 2
    if args.tool_name not in TOOL_HINTS:
        _write_error(
            "invalid_tool",
            "Unknown tool.",
            args.format,
            args.compact,
        )
        return 2
    try:
        payload, is_error = _invoke_tool(
            args.tool_name, arguments or {}, demo=args.demo
        )
    except Exception:
        sys.stderr.write(
            json.dumps(
                {
                    "error": "internal_error",
                    "detail": "Unexpected internal error.",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        return 4
    code = _exit_code(
        payload, is_error, tool_name=args.tool_name, demo=args.demo
    )
    _write_output(format_payload(payload, args.format, compact=args.compact))
    return code


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="innova",
        description=(
            "Command-line access to the read-only Innova catalog and graph "
            "tools without duplicating MCP handlers."
        ),
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use the synthetic catalog and never query live SQL",
    )
    parser.add_argument(
        "--format",
        choices=("json", "jsonl", "table", "csv"),
        default="json",
        help="output format (default: json)",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit compact single-line JSON when --format is json",
    )
    parser.add_argument(
        "--describe",
        action="store_true",
        help="print the CLI/tool catalog and exit",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
        help="print the package version and exit",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser(
        "doctor",
        help="print local-only diagnostics as boolean states",
    )

    kg_build_parser = subparsers.add_parser(
        "kg-build",
        help="delegate to the offline knowledge graph builder",
    )
    kg_build_parser.add_argument("remainder", nargs=argparse.REMAINDER)

    call_parser = subparsers.add_parser(
        "call",
        help="invoke one MCP tool by name",
    )
    call_parser.add_argument("tool_name")
    call_parser.add_argument(
        "--arguments",
        dest="arguments_json",
        default=None,
        help="JSON object passed to the tool",
    )
    call_parser.add_argument(
        "--arguments-file",
        dest="arguments_file",
        default=None,
        help="path to a JSON file containing the arguments object",
    )
    call_parser.add_argument(
        "--arg",
        dest="arg_pairs",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="repeatable key=value argument pair",
    )
    return parser


def _split_kg_build(argv: Sequence[str]) -> tuple[list[str], list[str]] | None:
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in {"--demo", "--compact", "--describe"}:
            index += 1
        elif token == "--format":
            index += 2
        elif token.startswith("--format="):
            index += 1
        elif token.startswith("-"):
            return None
        elif token == "kg-build":
            return list(argv[:index]), list(argv[index + 1 :])
        else:
            return None
    return None


def main(argv: Sequence[str] | None = None) -> int:
    reconfigure_stdio()
    parser = _build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    tool_help = _tool_help_request(raw_args)
    if tool_help is not None:
        help_text = _format_tool_help(tool_help)
        if help_text is None:
            _write_error("invalid_tool", "Unknown tool.", "json", False)
            return 2
        _write_output(help_text)
        return 0
    kg_build = _split_kg_build(raw_args)
    if kg_build is not None:
        prefix, remainder = kg_build
        parser.parse_args(prefix)
        from .kg_build import main as kg_build_main

        return kg_build_main(remainder)
    args = parser.parse_args(raw_args)
    if args.describe:
        _write_output(
            format_payload(
                build_describe_payload(), args.format, compact=args.compact
            )
        )
        return 0
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "doctor":
        payload = build_doctor_payload(demo=args.demo)
        _write_output(
            format_payload(payload, args.format, compact=args.compact)
        )
        return 0 if payload["ok"] else 1
    if args.command == "kg-build":
        from .kg_build import main as kg_build_main

        return kg_build_main(args.remainder)
    if args.command == "call":
        return _handle_call(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
