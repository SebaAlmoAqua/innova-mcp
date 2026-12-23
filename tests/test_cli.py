import asyncio
import csv
import io
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

GATE_NAMES = {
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
}

INCIDENT_RECORD_ARGS = {
    "case_id": "case_demo_attempt",
    "component": "scale_terminal",
    "operation": "record_unit",
    "error_code": "sql_datetime_conversion",
    "evidence_ref": "ev_demo_attempt",
}


def clean_env(extra=None):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    for key in list(env):
        if key.startswith("INNOVA_"):
            env.pop(key)
    if extra:
        env.update(extra)
    return env


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-B", "-m", "innova_reader.cli", *args],
        cwd=ROOT,
        env=clean_env(env),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def run_cli_inprocess_import_check(*args):
    script = (
        "import sys\n"
        "from innova_reader import cli\n"
        "try:\n"
        "    rc = cli.main(sys.argv[1:])\n"
        "except SystemExit as exc:\n"
        "    rc = int(exc.code or 0)\n"
        "bad = [m for m in sys.modules if m == 'mcp' or m.startswith('mcp.') "
        "or m == 'innova_reader.server']\n"
        "sys.stderr.write('IMPORTED=' + ','.join(sorted(bad)) + '\\n')\n"
        "sys.exit(rc)\n"
    )
    return subprocess.run(
        [sys.executable, "-B", "-c", script, *args],
        cwd=ROOT,
        env=clean_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def demo_call(tool_name, arguments):
    from innova_reader.demo import DemoCatalog
    from innova_reader.server import build_server

    result = asyncio.run(
        build_server(DemoCatalog()).call_tool(tool_name, arguments)
    )
    return result


def test_version_flag_prints_package_version_without_importing_mcp():
    import innova_reader

    for args in (("--version",), ("--demo", "--version")):
        proc = run_cli(*args)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == innova_reader.__version__

    import_proc = run_cli_inprocess_import_check("--version")
    assert "IMPORTED=\n" in import_proc.stderr, import_proc.stderr


def test_describe_exposes_tool_parameter_schemas():
    from innova_reader.demo import DemoCatalog
    from innova_reader.server import build_server

    proc = run_cli("--describe")
    assert proc.returncode == 0, proc.stderr
    described = json.loads(proc.stdout)
    tools = {
        tool.name: tool
        for tool in asyncio.run(build_server(DemoCatalog()).list_tools())
    }
    commands = {command["name"]: command for command in described["commands"]}
    for name, tool in tools.items():
        assert commands[name]["properties"] == tool.input_schema["properties"], name
        assert commands[name]["required"] == tool.input_schema.get("required", []), name


def test_call_tool_help_prints_description_and_parameters_without_importing_mcp():
    proc = run_cli("call", "menu_search", "--help")
    assert proc.returncode == 0, proc.stderr
    output = proc.stdout
    assert "menu_search" in output
    assert "Search active Innova menu nodes by display name or form class." in output
    assert "query" in output
    assert "page" in output
    assert "page_size" in output
    assert "required" in output
    assert "--password" not in output
    assert "--connection-string" not in output

    import_proc = run_cli_inprocess_import_check(
        "call", "menu_search", "--help"
    )
    assert "IMPORTED=\n" in import_proc.stderr, import_proc.stderr


def test_help_describe_and_doctor_do_not_import_mcp_or_server():
    for args in (
        ("--help",),
        ("--describe",),
        ("--demo", "doctor"),
        ("doctor",),
    ):
        proc = run_cli_inprocess_import_check(*args)
        assert "IMPORTED=\n" in proc.stderr, (args, proc.stderr)
        assert "mcp" not in proc.stderr, (args, proc.stderr)


def test_describe_matches_server_tools_and_annotations():
    import innova_reader
    from innova_reader.demo import DemoCatalog
    from innova_reader.server import build_server

    proc = run_cli("--describe")
    assert proc.returncode == 0, proc.stderr
    described = json.loads(proc.stdout)
    assert described["schema"] == "reader.cli/v1"
    assert described["tool"] == "innova"
    assert described["version"] == innova_reader.__version__

    tools = {
        tool.name: tool
        for tool in asyncio.run(build_server(DemoCatalog()).list_tools())
    }
    commands = {command["name"]: command for command in described["commands"]}
    assert len(described["commands"]) == 33
    assert set(commands) == set(tools)
    for name, tool in tools.items():
        expected = tool.annotations.model_dump(by_alias=True, exclude_none=True)
        assert commands[name]["annotations"] == expected, name


def test_demo_call_menu_search_matches_server_json_byte_for_byte():
    proc = run_cli(
        "--demo",
        "--format",
        "json",
        "call",
        "menu_search",
        "--arguments",
        '{"query":"Impresoras"}',
    )
    assert proc.returncode == 0, proc.stderr
    server_result = demo_call("menu_search", {"query": "Impresoras"})
    assert proc.stdout.endswith("\n")
    assert proc.stdout.rstrip("\n") == server_result.content[0].text


def test_call_supports_arg_pairs_and_arguments_file(tmp_path):
    args_file = tmp_path / "args.json"
    args_file.write_text('{"query":"Impresoras"}', encoding="utf-8")

    by_arg = run_cli(
        "--demo", "call", "menu_search", "--arg", "query=Impresoras"
    )
    by_file = run_cli(
        "--demo", "call", "menu_search", "--arguments-file", str(args_file)
    )

    assert by_arg.returncode == 0, by_arg.stderr
    assert by_file.returncode == 0, by_file.stderr
    assert json.loads(by_arg.stdout) == json.loads(by_file.stdout)
    assert json.loads(by_arg.stdout)["items"][0]["name"] == "Impresoras"


def test_demo_call_incident_memory_record_exits_policy_gate():
    proc = run_cli(
        "--demo",
        "call",
        "incident_memory_record",
        "--arguments",
        json.dumps(INCIDENT_RECORD_ARGS),
    )
    assert proc.returncode == 3, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["status"] == "source_unavailable"
    assert payload["demo"] is True


def test_unknown_tool_and_bad_json_exit_usage_error():
    unknown = run_cli("--demo", "call", "no_such_tool", "--arguments", "{}")
    bad_json = run_cli(
        "--demo", "call", "menu_search", "--arguments", "{not json"
    )
    bad_pair = run_cli("--demo", "call", "menu_search", "--arg", "missing")

    assert unknown.returncode == 2
    assert json.loads(unknown.stdout)["error"] == "invalid_tool"
    assert bad_json.returncode == 2
    assert json.loads(bad_json.stdout)["error"] == "invalid_arguments"
    assert bad_pair.returncode == 2
    assert json.loads(bad_pair.stdout)["error"] == "invalid_arguments"


def test_formats_jsonl_csv_table_and_compact():
    arguments = '{"query":"Impresoras"}'
    expected = json.loads(
        demo_call("menu_search", {"query": "Impresoras"}).content[0].text
    )

    jsonl = run_cli(
        "--demo", "--format", "jsonl", "call", "menu_search", "--arguments", arguments
    )
    assert jsonl.returncode == 0, jsonl.stderr
    lines = [json.loads(line) for line in jsonl.stdout.splitlines()]
    assert lines == expected["items"]

    csv_proc = run_cli(
        "--demo", "--format", "csv", "call", "menu_search", "--arguments", arguments
    )
    assert csv_proc.returncode == 0, csv_proc.stderr
    rows = list(csv.DictReader(io.StringIO(csv_proc.stdout)))
    assert rows
    assert any(row["name"] == "Impresoras" for row in rows)

    table_proc = run_cli(
        "--demo", "--format", "table", "call", "menu_search", "--arguments", arguments
    )
    assert table_proc.returncode == 0, table_proc.stderr
    assert "Impresoras" in table_proc.stdout
    assert "name" in table_proc.stdout.splitlines()[0]

    compact = run_cli(
        "--demo", "--compact", "call", "menu_search", "--arguments", arguments
    )
    assert compact.returncode == 0, compact.stderr
    assert compact.stdout.endswith("\n")
    assert "\n" not in compact.stdout.rstrip("\n")
    assert json.loads(compact.stdout) == expected


def test_doctor_reports_local_booleans_without_paths_or_secrets(tmp_path):
    import innova_reader

    memory_db = tmp_path / "memory.db"
    memory_db.write_bytes(b"")
    secret = "secret-host.example.internal"
    env = {
        "INNOVA_SERVER": secret,
        "INNOVA_COSECHA_RUN": "1",
        "INNOVA_REPORT_RUN": "0",
        "INNOVA_INCIDENT_MEMORY_DB": str(memory_db),
        "INNOVA_INCIDENT_MEMORY_WRITE": "yes",
    }

    proc = run_cli("doctor", env=env)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["schema"] == "reader.doctor/v1"
    assert payload["tool"] == "innova"
    assert payload["version"] == innova_reader.__version__
    assert payload["mode"] == "live"
    assert payload["ok"] is True
    assert set(payload["gates"]) == GATE_NAMES
    assert payload["gates"]["INNOVA_SERVER"] is True
    assert payload["gates"]["INNOVA_COSECHA_RUN"] is True
    assert payload["gates"]["INNOVA_REPORT_RUN"] is False
    assert payload["stores"]["graph"]["configured"] is False
    assert payload["stores"]["graph"]["present"] is False
    assert payload["stores"]["memory"]["configured"] is True
    assert payload["stores"]["memory"]["present"] is True
    assert payload["stores"]["memory"]["readable"] is True
    assert payload["stores"]["memory"]["writable"] is True
    assert isinstance(payload["checks"], list)
    assert secret not in proc.stdout
    assert str(memory_db) not in proc.stdout
    assert str(tmp_path) not in proc.stdout


def test_doctor_demo_is_ok_and_unconfigured_is_not_ok():
    demo = run_cli("--demo", "doctor")
    assert demo.returncode == 0
    demo_payload = json.loads(demo.stdout)
    assert demo_payload["mode"] == "demo"
    assert demo_payload["ok"] is True

    unconfigured = run_cli("doctor")
    assert unconfigured.returncode == 1
    unconfigured_payload = json.loads(unconfigured.stdout)
    assert unconfigured_payload["mode"] == "unconfigured"
    assert unconfigured_payload["ok"] is False


def test_help_exposes_no_credential_flags():
    proc = run_cli("call", "--help")
    assert proc.returncode == 0
    assert "--password" not in proc.stdout
    assert "--connection-string" not in proc.stdout


def test_kg_build_subcommand_delegates_to_existing_entrypoint():
    proc = run_cli("kg-build", "--demo")
    assert proc.returncode == 2
    assert "never writes demo data" in proc.stderr.lower()


def test_reconfigure_stdio_tolerates_non_reconfigurable_streams(monkeypatch):
    from innova_reader import cli

    class NoReconfigure:
        pass

    monkeypatch.setattr(cli.sys, "stdout", NoReconfigure())
    monkeypatch.setattr(cli.sys, "stderr", NoReconfigure())
    cli.reconfigure_stdio()
