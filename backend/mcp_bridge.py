"""MCP JSON-RPC client for LifeLedger and Gmail read/write servers over stdio."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVERS = {
    "lifeledger": "lifeledger.py",
    "gmail_read": "gmail_read.py",
    "gmail_write": "gmail_write.py",
}


def call_mcp(server, name, args=None):
    if server not in SERVERS:
        raise ValueError(f"Unknown MCP server: {server}")
    path = ROOT / "backend" / "mcp_servers" / SERVERS[server]
    commands = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "LifeAnchor", "version": "0.2"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args or {}}},
    ]
    env = dict(os.environ)
    env.setdefault("LIFEANCHOR_DB", str(ROOT / "data" / "lifeanchor.sqlite3"))
    proc = subprocess.run(
        [sys.executable, str(path)],
        input="\n".join(json.dumps(x) for x in commands) + "\n",
        text=True,
        capture_output=True,
        timeout=20,
        env=env,
    )
    if proc.returncode:
        raise RuntimeError(proc.stderr[:300] or "MCP server failed")
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    msg = next((x for x in responses if x.get("id") == 2), {})
    if "error" in msg:
        raise RuntimeError(str(msg["error"]))
    result = msg.get("result", {})
    if result.get("isError"):
        raise RuntimeError(str(result.get("content", [])))
    return json.loads(result["content"][0]["text"])
