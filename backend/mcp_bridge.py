"""MCP JSON-RPC client for built-in servers and dynamically registered MCP stdio plugins."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from backend.mcp_plugins import get_plugin

ROOT = Path(__file__).resolve().parents[1]
SERVERS = {
    "lifeledger": "lifeledger.py",
    "gmail_read": "gmail_read.py",
    "gmail_write": "gmail_write.py",
    "google_calendar": "google_calendar.py",
    "amazon_orders": "amazon_orders.py",
}


def _resolve_command(target: str) -> tuple[list[str], dict[str, str]]:
    if target in SERVERS:
        path = ROOT / "backend" / "mcp_servers" / SERVERS[target]
        return [sys.executable, str(path)], {}
    plugin = get_plugin(target)
    if plugin:
        if not plugin.get("enabled", True):
            raise ValueError(f"MCP plugin '{target}' is disabled")
        cmd = [plugin["command"], *[str(a) for a in plugin.get("args", [])]]
        extra_env = {str(k): str(v) for k, v in (plugin.get("env") or {}).items()}
        return cmd, extra_env
    raise ValueError(f"Unknown MCP server or plugin: {target}")


def _run_mcp_session(target: str, rpc_method: str, rpc_params: dict[str, Any] | None = None) -> dict[str, Any]:
    cmd, extra_env = _resolve_command(target)
    commands = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "LifeAnchor", "version": "0.3"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": rpc_method, "params": rpc_params or {}},
    ]
    env = dict(os.environ)
    env.setdefault("LIFEANCHOR_DB", str(ROOT / "data" / "lifeanchor.sqlite3"))
    env.update(extra_env)
    proc = subprocess.run(
        cmd,
        input="\n".join(json.dumps(x) for x in commands) + "\n",
        text=True,
        capture_output=True,
        timeout=25,
        env=env,
    )
    if proc.returncode:
        raise RuntimeError(proc.stderr[:300] or f"MCP server '{target}' failed")
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    msg = next((x for x in responses if x.get("id") == 2), {})
    if "error" in msg:
        raise RuntimeError(str(msg["error"]))
    return msg.get("result", {})


def list_mcp_tools(target: str) -> list[dict[str, Any]]:
    """Discover tools exposed by an MCP server or plugin via tools/list."""
    result = _run_mcp_session(target, "tools/list", {})
    return list(result.get("tools", []))


def call_mcp(server: str, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a tool on an MCP server or plugin via tools/call."""
    result = _run_mcp_session(server, "tools/call", {"name": name, "arguments": args or {}})
    if result.get("isError"):
        raise RuntimeError(str(result.get("content", [])))
    text = result["content"][0]["text"]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"items": parsed}
    except (ValueError, TypeError):
        return {"raw_text": text}
