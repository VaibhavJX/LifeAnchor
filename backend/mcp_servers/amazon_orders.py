"""Amazon Order Tracking MCP server (JSON-RPC 2.0 over stdio, live Gmail Amazon filter or order feed)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.mcp_servers.gmail_read import execute as gmail_execute

TOOLS: dict[str, dict[str, Any]] = {
    "list_orders": {
        "description": "Fetch Amazon order, delivery, return, or refund records (most recent first).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_results": {"type": "integer", "minimum": 1, "maximum": 25},
                "query": {"type": "string"},
            },
        },
    }
}


def execute(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name != "list_orders":
        raise ValueError(f"Tool not found: {name}")

    max_results = max(1, min(int(args.get("max_results", 10)), 25))
    feed_url = os.environ.get("AMAZON_ORDERS_FEED_URL", "").strip()
    if feed_url:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(feed_url)
            resp.raise_for_status()
            data = resp.json()
            orders = data if isinstance(data, list) else data.get("orders", [])
            return {"orders": orders[:max_results], "count": len(orders[:max_results]), "source": "amazon_feed"}

    query = str(args.get("query", "")).strip() or "(amazon OR amzn) (order OR shipped OR return OR refund)"
    res = gmail_execute("search_messages", {"query": query, "max_results": max_results})
    orders = [
        {
            "id": m.get("id"),
            "subject": m.get("subject"),
            "merchant": m.get("merchant") or "Amazon",
            "order_id": m.get("order_id"),
            "amount": m.get("amount"),
            "due_at": m.get("due_at"),
            "date": m.get("date"),
            "status_hint": m.get("refund_status"),
            "snippet": m.get("snippet"),
            "body": m.get("body"),
        }
        for m in res.get("messages", [])
    ]
    return {"orders": orders, "count": len(orders), "source": "amazon_via_gmail"}


def respond(msg: dict[str, Any]) -> None:
    mid = msg.get("id")
    if mid is None:
        return
    try:
        method = msg.get("method")
        if method == "initialize":
            r = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "amazon-orders", "version": "0.1"}}
        elif method == "tools/list":
            r = {"tools": [{"name": k, **v} for k, v in TOOLS.items()]}
        elif method == "tools/call":
            p = msg.get("params", {})
            r = {"content": [{"type": "text", "text": json.dumps(execute(p.get("name", ""), p.get("arguments", {})))}]}
        else:
            raise ValueError("Unknown method")
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": r}), flush=True)
    except Exception as exc:
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(exc)}}), flush=True)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            respond(json.loads(line))
        except Exception:
            pass
