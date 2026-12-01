"""MCP server with TEST FIXTURES implementing the read-only Gmail contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.gmail_contract import (
    CANONICAL_GMAIL_TOOL_SCHEMAS,
    DEFAULT_SEARCH_RESULTS,
    GMAIL_ALIAS_TOOL_SCHEMAS,
    resolve_gmail_mode,
    resolve_gmail_tool_call,
)
from backend.mcp_servers.gmail_fixtures import (
    fixture_check_refund_update,
    fixture_get_message,
    fixture_get_thread,
    fixture_search_messages,
    fixture_search_return_email,
)

TOOLS: dict[str, dict[str, Any]] = {
    **CANONICAL_GMAIL_TOOL_SCHEMAS,
    **GMAIL_ALIAS_TOOL_SCHEMAS,
    "search_return_email": {
        "description": "Find a demonstration return email (legacy demo compatibility)",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
    },
    "check_refund_update": {
        "description": "Test refund follow-up with simulated outcomes (legacy demo compatibility)",
        "inputSchema": {
            "type": "object",
            "properties": {"scenario": {"type": "string"}},
        },
    },
}


def execute(
    name: str | None,
    args: dict[str, Any] | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a read-only fixture Gmail tool after validating LIFEANCHOR_GMAIL_MODE."""
    if not isinstance(name, str) or name not in TOOLS:
        raise ValueError("Tool not found")

    resolve_gmail_mode(live_available=False)
    canonical_name, params = resolve_gmail_tool_call(name, args)

    if canonical_name == "search_messages":
        return fixture_search_messages(
            query=params.get("query", ""),
            max_results=params.get("max_results", DEFAULT_SEARCH_RESULTS),
            page_token=params.get("page_token"),
            include_spam_trash=bool(params.get("include_spam_trash", False)),
        )
    if canonical_name == "get_message":
        return fixture_get_message(message_id=params.get("message_id", ""))
    if canonical_name == "get_thread":
        return fixture_get_thread(thread_id=params.get("thread_id", ""))
    if canonical_name == "search_return_email":
        return fixture_search_return_email(query=params.get("query", ""))
    if canonical_name == "check_refund_update":
        return fixture_check_refund_update(scenario=params.get("scenario", "none"))
    raise ValueError("Tool not found")


def respond(msg: dict[str, Any]) -> None:
    """Handle one JSON-RPC 2.0 request over stdio."""
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:
        return
    try:
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "gmail-fixture", "version": "0.2"},
            }
        elif method == "tools/list":
            result = {"tools": [{"name": k, **v} for k, v in TOOLS.items()]}
        elif method == "tools/call":
            p = msg.get("params", {})
            value = execute(p.get("name"), p.get("arguments", {}), meta=p.get("_meta"))
            result = {"content": [{"type": "text", "text": json.dumps(value)}]}
        else:
            raise ValueError("Unknown method")
        print(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}), flush=True)
    except Exception as exc:
        print(
            json.dumps(
                {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": str(exc)}}
            ),
            flush=True,
        )


def main() -> None:
    for line in sys.stdin:
        try:
            respond(json.loads(line))
        except Exception:
            pass


if __name__ == "__main__":
    main()
