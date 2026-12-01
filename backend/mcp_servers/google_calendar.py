"""Google Calendar MCP server (JSON-RPC 2.0 over stdio, live Calendar API or ICS feed)."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

import httpx

GCAL_API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"

TOOLS: dict[str, dict[str, Any]] = {
    "list_events": {
        "description": "List upcoming Google Calendar events from primary calendar or configured ICS feed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_results": {"type": "integer", "minimum": 1, "maximum": 25},
                "query": {"type": "string"},
            },
        },
    }
}


def _parse_ics(ics_text: str, max_results: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", ics_text, re.DOTALL)
    for idx, block in enumerate(blocks[:max_results]):
        uid = (re.search(r"UID:(.+)", block) or [None, f"ics-{idx}"])[1].strip()
        summary = (re.search(r"SUMMARY:(.+)", block) or [None, "Calendar Event"])[1].strip()
        dtstart = (re.search(r"DTSTART[^:]*:(\d{4})(\d{2})(\d{2})", block))
        due = f"{dtstart.group(1)}-{dtstart.group(2)}-{dtstart.group(3)}" if dtstart else None
        desc_m = re.search(r"DESCRIPTION:(.+)", block)
        events.append(
            {
                "id": uid,
                "summary": summary,
                "start": due,
                "description": desc_m.group(1).strip() if desc_m else "",
                "source": "google_calendar_ics",
            }
        )
    return events


def execute(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name != "list_events":
        raise ValueError(f"Tool not found: {name}")

    max_results = max(1, min(int(args.get("max_results", 10)), 25))
    query = str(args.get("query", "")).strip() or None
    ics_url = os.environ.get("GOOGLE_CALENDAR_ICS_URL", "").strip()
    token = os.environ.get("GOOGLE_CALENDAR_ACCESS_TOKEN", "").strip()

    if ics_url:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(ics_url)
            resp.raise_for_status()
            events = _parse_ics(resp.text, max_results)
        return {"events": events, "count": len(events), "source": "google_calendar_ics"}

    if not token:
        raise RuntimeError(
            "Google Calendar MCP is not configured. Set GOOGLE_CALENDAR_ACCESS_TOKEN or GOOGLE_CALENDAR_ICS_URL in .env."
        )

    params: dict[str, Any] = {
        "maxResults": max_results,
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": datetime.now(timezone.utc).isoformat(),
    }
    if query:
        params["q"] = query

    with httpx.Client(timeout=15.0) as client:
        resp = client.get(GCAL_API, headers={"Authorization": f"Bearer {token}"}, params=params)
        resp.raise_for_status()
        items = resp.json().get("items", [])

    events = [
        {
            "id": ev.get("id"),
            "summary": ev.get("summary", "Untitled event"),
            "start": (ev.get("start") or {}).get("date") or ((ev.get("start") or {}).get("dateTime") or "")[:10] or None,
            "organizer": ((ev.get("organizer") or {}).get("displayName") or (ev.get("organizer") or {}).get("email")),
            "description": (ev.get("description") or "")[:1000],
            "htmlLink": ev.get("htmlLink"),
        }
        for ev in items
    ]
    return {"events": events, "count": len(events), "source": "google_calendar"}


def respond(msg: dict[str, Any]) -> None:
    mid = msg.get("id")
    if mid is None:
        return
    try:
        method = msg.get("method")
        if method == "initialize":
            r = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "google-calendar", "version": "0.1"}}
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
