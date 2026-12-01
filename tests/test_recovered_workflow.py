"""Exercise the integrated release through authenticated HTTP and real fixture MCP."""

import os
import unittest
from copy import deepcopy
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from auth_test_support import bearer, delete_account, new_account
from backend import main
from backend.workflow_fixtures import fixture_evidence


class RecoveredWorkflowTests(unittest.TestCase):
    def setUp(self):
        settings = patch.dict(os.environ, {"GMAIL_MODE": "demo", "LIFEANCHOR_INTENT_MODE": "fixture",
                                          "LIFEANCHOR_EVIDENCE_MODE": "fixture", "S3_BUCKET": ""})
        settings.start()
        self.addCleanup(settings.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        _, self.owner = new_account(self.client)
        self.addCleanup(delete_account, self.owner)
        self.auth = bearer(self.owner)

    def create_case(self, prompt="Track my INR 2499 refund for order #1042."):
        response = self.client.post("/api/cases", headers=self.auth, json={"prompt": prompt})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        return "/api/cases/" + result["case_id"], result

    def test_scheduled_synthetic_credit_needs_an_independent_matching_reference(self):
        endpoint, initial = self.create_case()
        self.assertEqual(initial["verification_status"], "RETURN_ACKNOWLEDGED")
        self.assertEqual(initial["case"]["promised_at"], "2026-11-23T00:00:00+00:00")
        claimed = self.client.post(endpoint + "/evidence/check", headers=self.auth, json={}).json()
        self.assertEqual(claimed["verification_status"], "CLAIMED_PROCESSING")
        self.assertIn("mail-credit-unrelated", {item["source"]["source_ref"] for item in claimed["proofgap"]["rejected_evidence"]})
        self.assertTrue(claimed["proofgap"]["case_open"])
        scheduled = self.client.post(endpoint + "/followups", headers=self.auth | {"Idempotency-Key": uuid4().hex},
                                     json={"query_hint": "matching bank credit"})
        self.assertEqual(scheduled.status_code, 202)
        tick = {"request_id": uuid4().hex, "limit": 5}
        service = {"X-Service-Token": os.environ["INTERNAL_SERVICE_TOKEN"]}
        result = self.client.post("/api/internal/followups/run", headers=service, json=tick)
        self.assertEqual(result.status_code, 200, result.text)
        job = next(item for item in result.json()["jobs"] if item["job_id"] == scheduled.json()["job_id"])
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(self.client.post("/api/internal/followups/run", headers=service, json=tick).json(), result.json())
        detail = self.client.get(endpoint, headers=self.auth).json()
        self.assertEqual(detail["verification_status"], "CREDIT_CORROBORATED", detail["proofgap"]["reasons"])
        self.assertFalse(detail["proofgap"]["case_open"])
        self.assertFalse(detail["proofgap"]["real_case_can_close"])
        self.assertTrue(detail["simulated"])
        self.assertIsNone(detail["due_job"])
        after_confirmation = self.client.post(endpoint + "/confirm-receipt", headers=self.auth, json={"confirmed": True})
        self.assertEqual(after_confirmation.json()["verification_status"], "CREDIT_CORROBORATED")
        self.assertEqual(after_confirmation.json()["timeline"], detail["timeline"])
        ids = {row["source_ref"]: row["evidence_id"] for row in detail["evidence"]}
        checked = self.client.post(endpoint + "/evidence/" + ids["mail-credit-matching"] + "/verify", headers=self.auth)
        self.assertEqual(checked.json()["decision"], "CREDIT_CORROBORATED")
        traces = {entry["tool"] for entry in detail["trace"] if entry["status"] == "ok"}
        self.assertTrue({"search_emails", "get_email_details", "finish_followup_attempt"} <= traces)
        audio = self.client.post(endpoint + "/explain-audio", headers=self.auth, json={}).json()
        self.assertFalse(audio["audio_available"])
        self.assertRegex(audio["text"].casefold(), "simulat")

    def test_live_dispatch_requires_owner_and_observed_headers_do_not_verify_a_sender(self):
        _, other = new_account(self.client)
        self.addCleanup(delete_account, other)
        live_settings = {
            "GMAIL_MODE": "live", "GMAIL_MAILBOX_OWNER_ID": self.owner["user"]["id"],
            "GMAIL_CLIENT_ID": "fixture-client", "GMAIL_CLIENT_SECRET": "fixture-secret",
            "GMAIL_REFRESH_TOKEN": "fixture-token", "LIFEANCHOR_GMAIL_TEST_MAILBOX": "fixture@lifeanchor.example.com",
            "LIFEANCHOR_EVIDENCE_MODE": "gemini",
        }
        real_call = main.call_mcp
        calls = []

        def gmail_boundary(server, tool, args=None, *, actor_id=None):
            if server != "gmail_live":
                return real_call(server, tool, args, actor_id=actor_id)
            calls.append((tool, actor_id))
            if tool == "search_messages":
                args = {**args, "query": "order #1042 return accepted"}
            reply = deepcopy(real_call("gmail", tool, args, actor_id=actor_id))
            reply.update(source_mode="live", simulated=False)
            messages = reply.get("messages", [reply.get("message")])
            for message in messages:
                message.update(source_mode="live", simulated=False,
                               authentication_results="mx.google.com; dkim=pass; dmarc=pass")
            return reply

        with patch.dict(os.environ, live_settings), patch("backend.main.call_mcp", side_effect=gmail_boundary), \
                patch("backend.main.extract_email_evidence", new=AsyncMock(side_effect=lambda e: fixture_evidence(e["message_id"]))):
            denied = self.client.post("/api/cases", headers=bearer(other), json={"prompt": "Track INR 2499 for order #1042."})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(calls, [])
            _, saved = self.create_case()
            self.assertEqual(saved["source_mode"], "live_gmail")
            self.assertTrue(saved["simulated"])
            self.assertEqual(saved["verification_status"], "INSUFFICIENT_EVIDENCE")
            self.assertFalse(saved["proofgap"]["real_case_can_close"])
            self.assertEqual(calls, [(tool, self.owner["user"]["id"]) for tool in ("search_messages", "get_message")])

    def test_integration_health_does_not_mark_configured_providers_connected(self):
        self.assertEqual(self.client.get("/api/integrations/status").status_code, 401)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fixture-key", "GEMINI_MODEL": "fixture-model",
                                     "ELEVENLABS_API_KEY": "fixture-key", "ELEVENLABS_VOICE_ID": "fixture-voice",
                                     "LIFEANCHOR_INTENT_MODE": "gemini"}), patch.dict(main._provider_observations, clear=True):
            result = self.client.get("/api/integrations/status", headers=self.auth)
        self.assertEqual(result.status_code, 200)
        states = result.json()["services"]
        self.assertEqual(states["lifeledger"], "connected")
        self.assertEqual(states["database"], "connected")
        self.assertEqual(states["gmail"], "demo")
        self.assertEqual(states["gemini"], "pending")
        self.assertEqual(states["elevenlabs"], "pending")
        self.assertNotIn("fixture-key", result.text)

    def test_application_is_saved_without_refund_evidence(self):
        _, saved = self.create_case("Follow up on my internship application by 2026-12-05.")
        self.assertEqual(saved["case"]["category"], "application")
        self.assertTrue(saved["case"]["due_at"].startswith("2026-12-05"))
        self.assertEqual(saved["evidence"], [])
        self.assertFalse(any(entry["server"].startswith("gmail") for entry in saved["trace"]))
