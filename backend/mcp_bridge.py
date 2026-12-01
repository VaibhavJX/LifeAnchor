"""Hardened MCP JSON-RPC stdio client with env scoping and read-only Gmail enforcement."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .gmail_contract import (
    GMAIL_ACTOR_META_KEY,
    GMAIL_MODE_ENV,
    LIFEANCHOR_GMAIL_MODE_ENV,
    is_readonly_gmail_tool,
    resolve_gmail_tool_call,
)

ROOT = Path(__file__).resolve().parents[1]
SERVERS: dict[str, str] = {
    "lifeledger": "lifeledger.py",
    "gmail_demo": "gmail_demo.py",
    "gmail": "gmail.py",
}
GMAIL_SERVERS: frozenset[str] = frozenset({"gmail_demo", "gmail"})
DEFAULT_TIMEOUT_SECONDS = 15

_LIVE_GMAIL_ENV_KEYS: tuple[str, ...] = (
    "GMAIL_CLIENT_ID",
    "GMAIL_CLIENT_SECRET",
    "GMAIL_REFRESH_TOKEN",
    "GMAIL_MAILBOX_OWNER_ID",
    "LIFEANCHOR_GMAIL_TEST_MAILBOX",
)

_BASE_RUNTIME_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "SYSTEMROOT",
        "COMSPEC",
        "WINDIR",
        "TEMP",
        "TMP",
        "PATHEXT",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "VIRTUAL_ENV",
    }
)


class MCPBridgeError(RuntimeError):
    """Base error raised for MCP bridge transport, protocol, or policy failures."""


class MCPToolError(MCPBridgeError):
    """Raised when an MCP server returns a JSON-RPC or tool execution error."""


class MCPReadOnlyViolationError(MCPBridgeError):
    """Raised when a blocked or non-read-only Gmail tool is requested."""


def build_server_env(server: str) -> dict[str, str]:
    """Return a minimal environment containing only variables needed by `server`."""
    if server not in SERVERS:
        raise MCPBridgeError(f"Unknown MCP server: {server}")

    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in _BASE_RUNTIME_ENV_KEYS
    }

    if server == "lifeledger":
        db_override = os.environ.get("LIFEANCHOR_DB", "").strip()
        env["LIFEANCHOR_DB"] = db_override or str(ROOT / "data" / "lifeanchor.sqlite3")
    elif server in GMAIL_SERVERS:
        for mode_var in (LIFEANCHOR_GMAIL_MODE_ENV, GMAIL_MODE_ENV):
            val = os.environ.get(mode_var, "").strip()
            if val:
                env[mode_var] = val
        if server == "gmail":
            for key in _LIVE_GMAIL_ENV_KEYS:
                val = os.environ.get(key, "").strip()
                if val:
                    env[key] = val

    return env


def _parse_jsonrpc_lines(stdout: str, server: str) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise MCPBridgeError(
                f"MCP server '{server}' emitted invalid JSON: {stripped[:160]}"
            ) from exc
        if not isinstance(parsed, dict):
            raise MCPBridgeError(f"MCP server '{server}' emitted non-object JSON-RPC message")
        responses.append(parsed)
    return responses


def _run_mcp_session(
    server: str,
    method: str,
    params: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    if server not in SERVERS:
        raise MCPBridgeError(f"Unknown MCP server: {server}")

    path = ROOT / "backend" / "mcp_servers" / SERVERS[server]
    if not path.is_file():
        raise MCPBridgeError(f"MCP server script not found for '{server}': {path}")

    commands = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "LifeAnchor", "version": "0.1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": method,
            "params": params or {},
        },
    ]

    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            input="\n".join(json.dumps(x) for x in commands) + "\n",
            text=True,
            capture_output=True,
            timeout=timeout,
            env=build_server_env(server),
        )
    except subprocess.TimeoutExpired as exc:
        raise MCPBridgeError(f"MCP server '{server}' timed out after {timeout}s") from exc
    except OSError as exc:
        raise MCPBridgeError(f"Failed to start MCP server '{server}': {exc}") from exc

    if proc.returncode:
        detail = (proc.stderr or "").strip()[:300]
        raise MCPBridgeError(detail or f"MCP server '{server}' failed with code {proc.returncode}")

    responses = _parse_jsonrpc_lines(proc.stdout or "", server)

    init_msg = next((x for x in responses if x.get("id") == 1), None)
    if init_msg is None:
        raise MCPBridgeError(f"MCP server '{server}' did not respond to initialize")
    if "error" in init_msg:
        raise MCPToolError(f"MCP initialize error from '{server}': {init_msg['error']}")

    msg = next((x for x in responses if x.get("id") == 2), None)
    if msg is None:
        raise MCPBridgeError(f"MCP server '{server}' returned no response for '{method}'")
    if "error" in msg:
        raise MCPToolError(f"MCP error from '{server}.{method}': {msg['error']}")

    result = msg.get("result")
    if not isinstance(result, dict):
        raise MCPBridgeError(f"MCP server '{server}' returned invalid result for '{method}'")
    return result


def list_mcp_tools(server: str, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> list[dict[str, Any]]:
    """Discover tools exposed by an MCP server, filtering Gmail tools to read-only only."""
    result = _run_mcp_session(server, "tools/list", {}, timeout=timeout)
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise MCPBridgeError(f"MCP server '{server}' returned invalid tools/list payload")

    validated: list[dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
            raise MCPBridgeError(f"MCP server '{server}' returned malformed tool entry")
        if server in GMAIL_SERVERS and not is_readonly_gmail_tool(tool["name"]):
            continue
        validated.append(tool)
    return validated


def call_mcp(
    server: str,
    name: str,
    args: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    *,
    actor_id: str | None = None,
    meta: dict[str, Any] | None = None,
) -> Any:
    """Invoke an MCP tool over stdio, enforcing read-only Gmail rules and metadata."""
    if server not in SERVERS:
        raise MCPBridgeError(f"Unknown MCP server: {server}")
    if args is not None and not isinstance(args, dict):
        raise MCPBridgeError("MCP tool arguments must be a dictionary")
    if meta is not None and not isinstance(meta, dict):
        raise MCPBridgeError("MCP request metadata must be a dictionary")
    if actor_id is not None and not isinstance(actor_id, str):
        raise MCPBridgeError("actor_id must be a string")

    tool_name = name
    tool_args = dict(args or {})

    if server in GMAIL_SERVERS:
        try:
            tool_name, tool_args = resolve_gmail_tool_call(name, tool_args)
        except ValueError as exc:
            raise MCPReadOnlyViolationError(str(exc)) from exc

    request_meta = dict(meta or {})
    if actor_id is not None:
        request_meta[GMAIL_ACTOR_META_KEY] = actor_id

    call_params: dict[str, Any] = {"name": tool_name, "arguments": tool_args}
    if request_meta:
        call_params["_meta"] = request_meta

    result = _run_mcp_session(
        server,
        "tools/call",
        call_params,
        timeout=timeout,
    )

    if result.get("isError"):
        raise MCPToolError(f"MCP tool '{server}.{tool_name}' failed: {result.get('content', [])}")

    content = result.get("content")
    if not isinstance(content, list) or not content or not isinstance(content[0], dict):
        raise MCPBridgeError(f"MCP tool '{server}.{tool_name}' returned empty or invalid content")

    raw_text = content[0].get("text")
    if not isinstance(raw_text, str):
        raise MCPBridgeError(f"MCP tool '{server}.{tool_name}' content is missing text payload")

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise MCPBridgeError(
            f"MCP tool '{server}.{tool_name}' returned non-JSON text payload"
        ) from exc
