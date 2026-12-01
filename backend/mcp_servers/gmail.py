"""Mode-aware read-only Gmail MCP server supporting live OAuth/REST and fixture fallback."""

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
    GMAIL_ACTOR_META_KEY,
    GMAIL_ALIAS_TOOL_SCHEMAS,
    resolve_gmail_mode,
    resolve_gmail_tool_call,
)
from backend.mcp_servers.gmail_fixtures import (
    fixture_get_message,
    fixture_get_thread,
    fixture_search_messages,
)
from backend.mcp_servers.gmail_live import (
    LiveGmailClient,
    LiveGmailConfig,
    has_live_gmail_config,
)

TOOLS: dict[str, dict[str, Any]] = {
    **CANONICAL_GMAIL_TOOL_SCHEMAS,
    **GMAIL_ALIAS_TOOL_SCHEMAS,
}


def execute(
    name: str | None,
    args: dict[str, Any] | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one read-only Gmail tool in either live or fixture mode."""
    if not isinstance(name, str) or name not in TOOLS:
        raise ValueError("Tool not found")

    canonical_name, params = resolve_gmail_tool_call(name, args)
    live_available = has_live_gmail_config()
    mode = resolve_gmail_mode(live_available=live_available)

    if mode == "fixture":
        if canonical_name == "search_messages":
            return fixture_search_messages(
                query=params.get("query", ""),
                max_results=params.get("max_results", DEFAULT_SEARCH_RESULTS),
                page_token=params.get("page_token"),
                include_spam_trash=bool(params.get("include_spam_trash", False)),
            )
        if canonical_name == "get_message":
            return fixture_get_message(message_id=params.get("message_id", ""))
        return fixture_get_thread(thread_id=params.get("thread_id", ""))

    # mode == "live": enforce authenticated actor UUID + live config before any network call.
    config = LiveGmailConfig.from_env()
    actor_id = meta.get(GMAIL_ACTOR_META_KEY) if isinstance(meta, dict) else None
    with LiveGmailClient(config, actor_id=actor_id) as client:
        client._ensure_actor_authorized()
        if canonical_name == "search_messages":
            return client.search_messages(
                query=params.get("query", ""),
                max_results=params.get("max_results", DEFAULT_SEARCH_RESULTS),
                page_token=params.get("page_token"),
                include_spam_trash=bool(params.get("include_spam_trash", False)),
            )
        if canonical_name == "get_message":
            return client.get_message(message_id=params.get("message_id", ""))
        return client.get_thread(thread_id=params.get("thread_id", ""))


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
                "serverInfo": {"name": "gmail-mcp", "version": "0.1"},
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
