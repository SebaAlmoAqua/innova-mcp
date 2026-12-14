import json
import os
import subprocess
import sys
from pathlib import Path

from mcp.types import LATEST_PROTOCOL_VERSION

ROOT = Path(__file__).resolve().parent.parent

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": LATEST_PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "innova-reader-tests", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
SEARCH = {
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {"name": "menu_search", "arguments": {"query": "Impresoras"}},
}


def _send(process, message):
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()


def _reply(process, request_id, budget=25):
    for _ in range(budget):
        line = process.stdout.readline()
        if not line:
            raise AssertionError(f"server closed stdout before replying to {request_id}")
        if not line.strip():
            continue
        message = json.loads(line)
        if message.get("id") == request_id:
            return message
    raise AssertionError(f"no reply to {request_id} within {budget} lines")


def test_stdio_server_serves_the_demo_catalog():
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    env.pop("INNOVA_SERVER", None)
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "innova_reader", "--demo"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        _send(process, INITIALIZE)
        assert _reply(process, 1)["result"]["serverInfo"]["name"] == "innova-reader"
        _send(process, INITIALIZED)

        _send(process, LIST_TOOLS)
        tools = _reply(process, 2)["result"]["tools"]
        assert {tool["name"] for tool in tools} == {"menu_list", "menu_search", "form_lookup"}

        _send(process, SEARCH)
        payload = json.loads(_reply(process, 3)["result"]["content"][0]["text"])
        assert [item["guinode"] for item in payload["items"]] == [820]
        assert payload["items"][0]["path"] == ["Configuración", "Impresoras"]
    finally:
        process.stdin.close()
        process.wait(timeout=60)
        assert process.returncode == 0, process.stderr.read()
