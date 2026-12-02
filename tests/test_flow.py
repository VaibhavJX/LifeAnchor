"""Integration tests for LifeAnchor case lifecycle using mocked live Gmail MCP."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import TRACE, app
from backend.mcp_bridge import call_mcp as real_call_mcp


class LifeAnchorFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.sqlite3"
        self.client = TestClient(app)
        result = self.client.post("/api/cases/reset")
        self.assertEqual(result.status_code, 200, result.text)
        TRACE.clear()

    def tearDown(self):
        self.client.post("/api/cases/reset")
        self.tmp.cleanup()

    def test_refund_lifecycle_from_live_gmail(self):
        discovered_msg = {
            "id": "gmail-msg-101",
            "subject": "Return accepted for Order #8841",
            "merchant": "Acme Audio",
            "order_id": "8841",
            "amount": 1999,
            "due_at": "2026-11-23",
            "category": "refund",
            "snippet": "Refund of ₹1,999 expected by 2026-11-23.",
        }

        def mcp_router(server, tool, args=None):
            if server == "gmail_read" and tool == "search_messages":
                return {"messages": [discovered_msg], "count": 1, "simulated": False}
            if server == "gmail_read" and tool == "check_refund_update":
                q = (args or {}).get("query", "")
                if q == "none":
                    return {"email": None, "simulated": False}
                if q == "wrong_order":
                    return {"email": {"id": "m-other", "order_id": "9999", "amount": 1999}, "simulated": False}
                if q == "wrong_amount":
                    return {"email": {"id": "m-amt", "order_id": "8841", "amount": 500}, "simulated": False}
                return {"email": {"id": "m-issued", "order_id": "8841", "amount": 1999, "refund_status": "merchant_refund_issued", "subject": "Refund issued"}, "simulated": False}
            return real_call_mcp(server, tool, args)

        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_ACCESS_TOKEN": "tok"}):
            with patch("backend.main.call_mcp", side_effect=mcp_router):
                r = self.client.post("/api/cases/discover", json={"query": "refund"})
                self.assertEqual(r.status_code, 200, r.text)
                cid = r.json()["case_id"]
                self.assertEqual(r.json()["created_count"], 1)

                # Mismatched or missing emails must not resolve the case
                for q in ("none", "wrong_order", "wrong_amount"):
                    chk = self.client.post("/api/cases/check", json={"case_id": cid, "query": q})
                    self.assertEqual(chk.status_code, 200, chk.text)
                    self.assertNotEqual(chk.json()["status"], "resolved")

                # Matching email moves to awaiting_user_confirmation
                chk = self.client.post("/api/cases/check", json={"case_id": cid, "query": "8841"})
                self.assertEqual(chk.json()["status"], "awaiting_user_confirmation")

        # Draft, approve locally, verify
        aid = self.client.post("/api/cases/draft", json={"case_id": cid}).json()["action_id"]
        rev = self.client.post("/api/cases/review", json={"case_id": cid, "action_id": aid, "decision": "approve"})
        self.assertEqual(rev.json()["status"], "approved_not_sent")
        self.assertFalse(rev.json()["sent"])

        ver = self.client.post("/api/cases/verify", json={"case_id": cid})
        self.assertTrue(ver.json()["verified"])
        self.assertEqual(ver.json()["status"], "resolved")

    def test_manual_responsibility(self):
        result = self.client.post("/api/cases", json={"title": "Submit internship application", "category": "application"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["case_id"].startswith("LA-"))

    def test_discover_requires_connected_gmail(self):
        with patch.dict(
            os.environ,
            {
                "GMAIL_MODE": "",
                "GMAIL_ACCESS_TOKEN": "",
                "GMAIL_REFRESH_TOKEN": "",
                "GMAIL_TOKEN_FILE": "__nonexistent_token__.json",
            },
        ):
            r = self.client.post("/api/cases/discover", json={"query": "refund"})
            self.assertEqual(r.status_code, 400)

    def test_discover_groups_same_sender_into_single_case(self):
        # Gmail returns newest first: [followup_msg, initial_msg]
        initial_msg = {
            "id": "m-init-1",
            "subject": "Return Approved for Order #4821",
            "merchant": "Acme Audio Support",
            "sender_email": "seller@example.com",
            "order_id": "4821",
            "amount": 1000,
            "due_at": "2026-12-06",
            "category": "refund",
            "snippet": "Your return request for Order #4821 has been accepted.",
            "body": "Your return request for Order #4821 in the amount of ₹1000 has been accepted.",
        }
        followup_msg = {
            "id": "m-upd-2",
            "subject": "Refund Issued for Order #4821",
            "merchant": "Acme Audio Support",
            "sender_email": "seller@example.com",
            "order_id": "4821",
            "amount": 1000,
            "category": "refund",
            "snippet": "Your refund of ₹1000 for Order #4821 has been issued.",
            "body": "Good news! Your refund of ₹1000 for Order #4821 has been issued.",
        }

        def mcp_router(server, tool, args=None):
            if server == "gmail_read" and tool == "search_messages":
                return {"messages": [followup_msg, initial_msg], "count": 2, "simulated": False}
            return real_call_mcp(server, tool, args)

        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_ACCESS_TOKEN": "tok", "GEMINI_API_KEY": ""}):
            with patch("backend.main.call_mcp", side_effect=mcp_router):
                res = self.client.post("/api/cases/discover", json={"query": "refund"})
                self.assertEqual(res.status_code, 200, res.text)
                data = res.json()
                self.assertEqual(data["created_count"], 1)
                self.assertEqual(len(self.client.get("/api/state").json()["cases"]), 1)
                case = self.client.get("/api/state").json()["cases"][0]
                self.assertEqual(case["status"], "awaiting_user_confirmation")
                self.assertEqual(len(case["evidence"]), 1)

    def test_order_id_ignores_refund_word_and_mismatch_does_not_block_match(self):
        from backend.mcp_servers import gmail_read

        self.assertIsNone(gmail_read._parse_order_id("Follow-up: Track vendor refund"))
        self.assertEqual(gmail_read._parse_order_id("Order #4821"), "4821")

        cid = self.client.post(
            "/api/cases",
            json={"title": "Return Approved for Order #4821", "category": "refund"},
        ).json()["case_id"]

        # Mismatch alone must not allow verify_completion
        mismatch = {"id": "m-bad", "order_id": "9999", "amount": 500, "subject": "Wrong order", "snippet": "Refund issued"}
        good = {"id": "m-good", "order_id": "4821", "amount": 1000, "subject": "Refund Issued for Order #4821", "snippet": "Your refund has been issued.", "body": "Refund issued."}

        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_ACCESS_TOKEN": "tok", "GEMINI_API_KEY": ""}):
            with patch(
                "backend.main.call_mcp",
                side_effect=lambda s, t, a=None: (
                    {"email": good, "emails": [mismatch, good], "simulated": False}
                    if s == "gmail_read" and t == "check_refund_update"
                    else real_call_mcp(s, t, a)
                ),
            ):
                chk = self.client.post("/api/cases/check", json={"case_id": cid})
                self.assertEqual(chk.status_code, 200, chk.text)
                self.assertEqual(chk.json()["status"], "awaiting_user_confirmation")

        ver = self.client.post("/api/cases/verify", json={"case_id": cid})
        self.assertEqual(ver.status_code, 200, ver.text)
        self.assertEqual(ver.json()["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
