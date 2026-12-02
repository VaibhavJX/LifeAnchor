"""Read-only Gmail MCP server (OAuth2 gmail.readonly + JSON-RPC over stdio)."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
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
        "internal_date": int(raw.get("internalDate") or 0),
        "subject": hdrs.get("subject", ""),
        "from": hdrs.get("from", ""),
        "to": hdrs.get("to", ""),
        "date": hdrs.get("date", ""),
        "snippet": raw.get("snippet", ""),
        "body": body,
    }


def _search(client: httpx.Client, headers: dict[str, str], query: str, max_results: int = 10) -> list[dict[str, Any]]:
    capped = max(1, min(int(max_results), 25))
    scoped_query = query if "in:" in query.lower() else f"({query}) -in:sent -in:drafts"
    resp = client.get(
        f"{GMAIL_API_BASE}/messages",
        headers=headers,
        params={"q": scoped_query, "maxResults": capped},
    )
    resp.raise_for_status()
    refs = resp.json().get("messages", [])
    msgs = [_fetch_message(client, headers, item["id"]) for item in refs if item.get("id")]
    return sorted(msgs, key=lambda m: m.get("internal_date", 0), reverse=True)


def _parse_amount(text: str) -> int | None:
    match = re.search(r"(?:₹|Rs\.?|INR|USD|\$|EUR|€|£)\s*([0-9][0-9,]*)", text, re.IGNORECASE)
    if not match:
        return None
    return int(match.group(1).replace(",", ""))


def _parse_order_id(text: str) -> str | None:
    match = re.search(
        r"\b(?:order|ref(?:erence)?|ticket|booking|invoice)\b\s*(?:id|no\.?|number|#|:)?\s*#?\s*([A-Z0-9-]*\d[A-Z0-9-]*)",
        text,
        re.IGNORECASE,
    )
    if match:
        return match.group(1)
    hash_match = re.search(r"#([0-9]{4,12})\b", text)
    return hash_match.group(1) if hash_match else None


def _parse_merchant(from_header: str) -> str:
    if "<" in from_header:
        name = from_header.split("<", 1)[0].strip().strip('"')
        if name:
            return name
    return from_header.strip() or "Unknown sender"


def _parse_due_date(text: str) -> str | None:
    iso = re.search(r"\b(20[2-9][0-9]-[01][0-9]-[0-3][0-9])\b", text)
    if iso:
        return iso.group(1)
    days = re.search(r"(?:within|in)\s+(\d{1,2})\s+(?:business\s+|working\s+)?days?", text, re.IGNORECASE)
    if days:
        target = datetime.now(timezone.utc).date() + timedelta(days=int(days.group(1)))
        return target.isoformat()
    return None


def _infer_category(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("refund", "return", "reimburse", "chargeback")):
        return "refund"
    if any(k in low for k in ("application", "interview", "offer", "internship", "job")):
        return "application"
    if any(k in low for k in ("appointment", "booking", "reservation", "schedule")):
        return "appointment"
    return "personal"


def _infer_refund_status(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("denied", "rejected", "declined", "not eligible", "ineligible", "cannot issue")):
        return "refund_denied"
    if any(k in low for k in ("credited to your account", "bank credited", "deposited to your", "amount credited")):
        return "bank_credited"
    if (
        any(k in low for k in ("refund issued", "refund has been issued", "refund processed", "refund initiated", "status: issued"))
        and "not yet issued" not in low
        and "once the refund is complete" not in low
    ):
        return "merchant_refund_issued"
    if any(k in low for k in ("delay", "delayed", "still under review", "investigating")):
        return "delayed_or_pending"
    if any(k in low for k in ("return approved", "return accepted", "refund expected by")):
        return "return_accepted"
    return "general_update"


def _parse_sender_email(from_header: str) -> str:
    match = re.search(r"<([^>]+)>", from_header)
    if match:
        return match.group(1).strip().lower()
    return from_header.strip().lower()


def _enrich_message(msg: dict[str, Any]) -> dict[str, Any]:
    combined = f"{msg.get('subject', '')}\n{msg.get('snippet', '')}\n{msg.get('body', '')}"
    msg["merchant"] = _parse_merchant(msg.get("from", ""))
    msg["sender_email"] = _parse_sender_email(msg.get("from", ""))
    msg["order_id"] = _parse_order_id(combined)
    msg["amount"] = _parse_amount(combined)
    msg["due_at"] = _parse_due_date(combined)
    msg["category"] = _infer_category(combined)
    msg["refund_status"] = _infer_refund_status(combined)
    return msg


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
            messages = [_enrich_message(m) for m in _search(client, auth_headers, query, max_results=max_results)]
            return {"messages": messages, "count": len(messages), "scope": READONLY_SCOPE, "simulated": False}

        if name == "get_message":
            msg_id = str(args.get("message_id", "")).strip()
            if not msg_id:
                raise ValueError("message_id is required")
            return {"message": _enrich_message(_fetch_message(client, auth_headers, msg_id)), "scope": READONLY_SCOPE, "simulated": False}

        if name == "search_return_email":
            query = str(args.get("query", "return OR refund")).strip()
            messages = _search(client, auth_headers, query, max_results=1)
            if not messages:
                return {"found": False, "email": None, "simulated": False}
            return {"found": True, "email": _enrich_message(messages[0]), "simulated": False}

        if name == "check_refund_update":
            order_id = str(args.get("order_id", "")).strip()
            query = str(args.get("query", "")).strip() or (f"refund {order_id}".strip() if order_id else "refund")
            messages = _search(client, auth_headers, query, max_results=15)
            exclude_ids = set(args.get("exclude_ids") or [])
            if args.get("exclude_id"):
                exclude_ids.add(str(args["exclude_id"]).strip())
            candidates = [_enrich_message(m) for m in reversed(messages) if m.get("id") not in exclude_ids]
            if not candidates:
                return {"email": None, "emails": [], "simulated": False}
            return {"email": candidates[-1], "emails": candidates, "simulated": False}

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
