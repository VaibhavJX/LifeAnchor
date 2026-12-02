"""Tests for MCP plugin protocol registry, Calendar/Amazon MCPs, AI interpreter, and newest-first mail ordering."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.main import TRACE, app
from backend.mcp_servers import amazon_orders, gmail_read, google_calendar

CUSTOM_MCP_SCRIPT = """import json, sys
TOOLS = [{"name": "fetch_tickets", "description": "Fetch support tickets", "inputSchema": {"type": "object"}}]
for line in sys.stdin:
    msg = json.loads(line)
    mid = msg.get("id")
    if mid is None:
        continue
    m = msg.get("method")
    if m == "initialize":
        res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "custom-tickets", "version": "0.1"}}
    elif m == "tools/list":
        res = {"tools": TOOLS}
    elif m == "tools/call":
        res = {"content": [{"type": "text", "text": json.dumps({"items": [{"id": "TKT-901", "title": "Warranty claim #901", "merchant": "SupportDesk", "due_at": "2026-12-10", "snippet": "Pending review"}]})}]}
    else:
        res = {}
    print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}), flush=True)
"""


class McpPluginsAndOrderingTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.client.post("/api/cases/reset")
        TRACE.clear()

    def tearDown(self):
        self.client.post("/api/cases/reset")

    def test_gmail_search_returns_most_recent_first(self):
        list_resp = MagicMock()
        list_resp.raise_for_status = MagicMock()
        list_resp.json.return_value = {"messages": [{"id": "old-1"}, {"id": "new-2"}]}

        old_resp = MagicMock()
        old_resp.raise_for_status = MagicMock()
        old_resp.json.return_value = {
            "id": "old-1",
            "internalDate": "1700000000000",
            "snippet": "Older mail",
            "payload": {"headers": [{"name": "Subject", "value": "Old Order #1111"}]},
        }

        new_resp = MagicMock()
        new_resp.raise_for_status = MagicMock()
        new_resp.json.return_value = {
            "id": "new-2",
            "internalDate": "1790000000000",
            "snippet": "Newest mail",
            "payload": {"headers": [{"name": "Subject", "value": "New Order #2222"}]},
        }

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.get.side_effect = [list_resp, old_resp, new_resp]

        with patch.dict(os.environ, {"GMAIL_ACCESS_TOKEN": "tok"}):
            with patch("backend.mcp_servers.gmail_read.httpx.Client", return_value=mock_client):
                res = gmail_read.execute("search_messages", {"query": "order", "max_results": 5})

        self.assertEqual([m["id"] for m in res["messages"]], ["new-2", "old-1"])

    def test_google_calendar_and_amazon_orders_mcp_plugins(self):
        ics_body = (
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:cal-1\nSUMMARY:Passport Renewal Appointment\n"
            "DTSTART:20261215T100000Z\nDESCRIPTION:Bring ID\nEND:VEVENT\nEND:VCALENDAR"
        )
        ics_resp = MagicMock()
        ics_resp.raise_for_status = MagicMock()
        ics_resp.text = ics_body
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.get.return_value = ics_resp

        with patch.dict(os.environ, {"GOOGLE_CALENDAR_ICS_URL": "https://cal.example/basic.ics"}):
            with patch("backend.mcp_servers.google_calendar.httpx.Client", return_value=mock_client):
                cal = google_calendar.execute("list_events", {"max_results": 5})
        self.assertEqual(cal["count"], 1)
        self.assertEqual(cal["events"][0]["start"], "2026-12-15")

        feed_resp = MagicMock()
        feed_resp.raise_for_status = MagicMock()
        feed_resp.json.return_value = {"orders": [{"id": "AMZ-1", "title": "Amazon Return #1", "amount": 999}]}
        mock_client.get.return_value = feed_resp

        with patch.dict(os.environ, {"AMAZON_ORDERS_FEED_URL": "https://orders.example/feed.json"}):
            with patch("backend.mcp_servers.amazon_orders.httpx.Client", return_value=mock_client):
                amz = amazon_orders.execute("list_orders", {"max_results": 5})
        self.assertEqual(amz["count"], 1)
        self.assertEqual(amz["orders"][0]["id"], "AMZ-1")

        # Also verify OAuth token fallback for Google Calendar API
        cal_resp = MagicMock()
        cal_resp.status_code = 200
        cal_resp.raise_for_status = MagicMock()
        cal_resp.json.return_value = {
            "items": [
                {"id": "gcal-1", "summary": "Doctor Follow-up", "start": {"date": "2026-12-20"}, "organizer": {"email": "clinic@example.com"}}
            ]
        }
        mock_client.get.return_value = cal_resp
        with patch.dict(os.environ, {"GOOGLE_CALENDAR_ICS_URL": "", "GOOGLE_CALENDAR_ACCESS_TOKEN": "", "GMAIL_ACCESS_TOKEN": "oauth-tok"}):
            with patch("backend.mcp_servers.google_calendar.httpx.Client", return_value=mock_client):
                oauth_cal = google_calendar.execute("list_events", {"max_results": 5})
        self.assertEqual(oauth_cal["source"], "google_calendar")
        self.assertEqual(oauth_cal["events"][0]["summary"], "Doctor Follow-up")

    def test_dynamic_custom_mcp_plugin_discovery_and_ai_sync(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            plugins_file = tmp / "plugins.json"
            script_file = tmp / "custom_mcp.py"
            script_file.write_text(CUSTOM_MCP_SCRIPT, encoding="utf-8")

            with patch.dict(os.environ, {"LIFEANCHOR_PLUGINS_FILE": str(plugins_file), "GEMINI_API_KEY": ""}):
                # Register custom stdio MCP plugin
                reg = self.client.post(
                    "/api/plugins",
                    json={
                        "id": "custom_tickets",
                        "name": "Custom Tickets MCP",
                        "command": sys.executable,
                        "args": [str(script_file)],
                    },
                )
                self.assertEqual(reg.status_code, 200, reg.text)

                # Inspect tools dynamically via MCP tools/list
                tools = self.client.get("/api/plugins/custom_tickets/tools")
                self.assertEqual(tools.status_code, 200, tools.text)
                self.assertEqual(tools.json()["tools"][0]["name"], "fetch_tickets")

                # Sync & interpret raw MCP payload into LifeLedger
                sync = self.client.post("/api/plugins/custom_tickets/sync", json={})
                self.assertEqual(sync.status_code, 200, sync.text)
                data = sync.json()
                self.assertEqual(data["tool"], "fetch_tickets")
                self.assertEqual(data["created_count"], 1)
                self.assertEqual(data["interpreted_items"][0]["source_ref"], "TKT-901")

                # Verify case landed in LifeLedger
                cases = self.client.get("/api/state").json()["cases"]
                self.assertTrue(any(c["source_ref"] == "TKT-901" for c in cases))

                # Clean removal
                rem = self.client.delete("/api/plugins/custom_tickets")
                self.assertEqual(rem.status_code, 200)


if __name__ == "__main__":
    unittest.main()
