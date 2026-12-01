"""Read-only Gmail MCP server (OAuth2 gmail.readonly + JSON-RPC over stdio)."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

TOOLS: dict[str, dict[str, Any]] = {
    "search_messages": {
        "description": "Search Gmail messages (read-only) using a Gmail search query.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
        },
    },
    "get_message": {
        "description": "Fetch read-only headers, snippet, and plain-text body for a Gmail message ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"message_id": {"type": "string"}},
            "required": ["message_id"],
        },
    },
    "search_return_email": {
        "description": "Search Gmail for a return or order confirmation email (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
    },
    "check_refund_update": {
        "description": "Search Gmail for a refund update matching an order or merchant (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "order_id": {"type": "string"},
            },
        },
    },
}


def get_access_token(client: httpx.Client) -> str:
    """Resolve a Gmail OAuth2 access token from env or refresh token."""
    direct = os.environ.get("GMAIL_ACCESS_TOKEN", "").strip()
    if direct:
        return direct

    client_id = os.environ.get("GMAIL_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("GMAIL_REFRESH_TOKEN", "").strip()
    if not refresh_token:
        token_file = Path(os.environ.get("GMAIL_TOKEN_FILE", str(ROOT / "data" / "gmail_oauth_token.json")))
        if token_file.is_file():
            try:
                refresh_token = str(json.loads(token_file.read_text(encoding="utf-8")).get("refresh_token", "")).strip()
            except Exception:
                refresh_token = ""
    if not (client_id and client_secret and refresh_token):
        raise RuntimeError(
            "Gmail read-only MCP requires GMAIL_ACCESS_TOKEN or "
            "GMAIL_CLIENT_ID + GMAIL_CLIENT_SECRET + GMAIL_REFRESH_TOKEN."
        )

    resp = client.post(
        OAUTH_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("OAuth token refresh did not return an access_token.")
    return str(token)


def _extract_headers(payload: dict[str, Any]) -> dict[str, str]:
    wanted = {"subject", "from", "to", "date"}
    out: dict[str, str] = {}
    for header in payload.get("headers", []):
        name = str(header.get("name", "")).lower()
        if name in wanted:
            out[name] = str(header.get("value", ""))
    return out


def _decode_body(payload: dict[str, Any]) -> str:
    data = payload.get("body", {}).get("data")
    if data:
        padded = data + "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain":
            text = _decode_body(part)
            if text:
                return text
    return ""


def _fetch_message(client: httpx.Client, headers: dict[str, str], msg_id: str) -> dict[str, Any]:
    resp = client.get(
        f"{GMAIL_API_BASE}/messages/{msg_id}",
        headers=headers,
        params={"format": "full"},
    )
    resp.raise_for_status()
    raw = resp.json()
    payload = raw.get("payload", {})
    hdrs = _extract_headers(payload)
    body = _decode_body(payload)[:4000]
    return {
        "id": raw.get("id"),
        "thread_id": raw.get("threadId"),
        "subject": hdrs.get("subject", ""),
        "from": hdrs.get("from", ""),
        "to": hdrs.get("to", ""),
        "date": hdrs.get("date", ""),
        "snippet": raw.get("snippet", ""),
        "body": body,
    }


def _search(client: httpx.Client, headers: dict[str, str], query: str, max_results: int = 5) -> list[dict[str, Any]]:
    capped = max(1, min(int(max_results), 20))
    resp = client.get(
        f"{GMAIL_API_BASE}/messages",
        headers=headers,
        params={"q": query, "maxResults": capped},
    )
    resp.raise_for_status()
    refs = resp.json().get("messages", [])
    return [_fetch_message(client, headers, item["id"]) for item in refs if item.get("id")]


def _parse_amount(text: str) -> int | None:
    match = re.search(r"(?:₹|INR|USD|\$)\s*([0-9][0-9,]*)", text)
    if not match:
        return None
    return int(match.group(1).replace(",", ""))


def execute(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a read-only Gmail MCP tool call."""
    if name not in TOOLS:
        raise ValueError(f"Tool not found: {name}")

    with httpx.Client(timeout=15.0) as client:
        token = get_access_token(client)
        auth_headers = {"Authorization": f"Bearer {token}"}

        if name == "search_messages":
            query = str(args.get("query", "")).strip()
            if not query:
                raise ValueError("query is required")
            max_results = int(args.get("max_results", 5))
            messages = _search(client, auth_headers, query, max_results=max_results)
            return {"messages": messages, "count": len(messages), "scope": READONLY_SCOPE, "simulated": False}

        if name == "get_message":
            msg_id = str(args.get("message_id", "")).strip()
            if not msg_id:
                raise ValueError("message_id is required")
            return {"message": _fetch_message(client, auth_headers, msg_id), "scope": READONLY_SCOPE, "simulated": False}

        if name == "search_return_email":
            query = str(args.get("query", "return OR refund")).strip()
            messages = _search(client, auth_headers, query, max_results=1)
            if not messages:
                return {"found": False, "email": None, "simulated": False}
            msg = messages[0]
            msg["amount"] = _parse_amount(f"{msg.get('subject', '')} {msg.get('snippet', '')}")
            return {"found": True, "email": msg, "simulated": False}

        if name == "check_refund_update":
            order_id = str(args.get("order_id", "")).strip()
            query = str(args.get("query", "")).strip() or (f"refund {order_id}".strip() if order_id else "refund")
            messages = _search(client, auth_headers, query, max_results=1)
            if not messages:
                return {"email": None, "simulated": False}
            msg = messages[0]
            msg["order_id"] = order_id or None
            msg["amount"] = _parse_amount(f"{msg.get('subject', '')} {msg.get('snippet', '')}")
            return {"email": msg, "simulated": False}

    raise ValueError(f"Tool not found: {name}")


def respond(msg: dict[str, Any]) -> None:
    """Handle a single JSON-RPC 2.0 request line."""
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:
        return
    try:
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "gmail-read", "version": "0.1"},
            }
        elif method == "tools/list":
            result = {"tools": [{"name": k, **v} for k, v in TOOLS.items()]}
        elif method == "tools/call":
            params = msg.get("params", {})
            value = execute(params.get("name", ""), params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(value)}]}
        else:
            raise ValueError("Unknown method")
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}), flush=True)
    except Exception as exc:
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(exc)}}), flush=True)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            respond(json.loads(line))
        except Exception:
            pass
