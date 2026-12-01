"""Gmail write/send MCP server (OAuth2 gmail.compose + JSON-RPC over stdio)."""
from __future__ import annotations

import base64
import json
import sys
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.mcp_servers.gmail_read import GMAIL_API_BASE, get_access_token

COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"

TOOLS: dict[str, dict[str, Any]] = {
    "create_draft": {
        "description": "Create an email draft in the user's Gmail Drafts folder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "thread_id": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    },
    "send_message": {
        "description": "Send an approved follow-up email via the user's Gmail account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "thread_id": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    },
}


def _build_raw_message(to_addr: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def execute(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a Gmail draft/send MCP tool call."""
    if name not in TOOLS:
        raise ValueError(f"Tool not found: {name}")

    to_addr = str(args.get("to", "")).strip()
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", "")).strip()
    thread_id = str(args.get("thread_id") or "").strip() or None
    if not (to_addr and subject and body):
        raise ValueError("to, subject, and body are required")

    raw_b64 = _build_raw_message(to_addr, subject, body)
    message_obj: dict[str, Any] = {"raw": raw_b64}
    if thread_id:
        message_obj["threadId"] = thread_id

    with httpx.Client(timeout=15.0) as client:
        token = get_access_token(client)
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        if name == "create_draft":
            resp = client.post(
                f"{GMAIL_API_BASE}/drafts",
                headers=headers,
                json={"message": message_obj},
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "draft_id": data.get("id"),
                "message_id": (data.get("message") or {}).get("id"),
                "to": to_addr,
                "subject": subject,
                "sent": False,
                "scope": COMPOSE_SCOPE,
            }

        if name == "send_message":
            resp = client.post(
                f"{GMAIL_API_BASE}/messages/send",
                headers=headers,
                json=message_obj,
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "message_id": data.get("id"),
                "thread_id": data.get("threadId"),
                "to": to_addr,
                "subject": subject,
                "sent": True,
                "scope": COMPOSE_SCOPE,
            }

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
                "serverInfo": {"name": "gmail-write", "version": "0.1"},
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
