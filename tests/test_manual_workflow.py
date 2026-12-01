"""Phase 6 through HTTP, actual fixture MCP subprocesses, and isolated PostgreSQL."""

import os
import unittest
from subprocess import TimeoutExpired
from unittest.mock import AsyncMock, patch

from auth_test_support import bearer, delete_account, new_account
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend.ai.gemini_client import AIAuthenticationError, AITimeoutError
from backend.main import app
from backend.mcp_bridge import call_mcp


PROMPT = "Track my ₹2,499 headphone refund for order #1042"
CASES = "/api/cases"


class ManualWorkflowTests(unittest.TestCase):
    def setUp(self):
        fixture = patch.dict(os.environ, {"LIFEANCHOR_INTENT_MODE": "fixture", "GMAIL_MODE": "demo"})
        fixture.start()
        self.addCleanup(fixture.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        _, self.account = new_account(self.client)
        self.addCleanup(delete_account, self.account)
        self.auth = bearer(self.account)

    def start(self, prompt=PROMPT):
        result = self.client.post(CASES, headers=self.auth, json={"prompt": prompt})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_order_1042_manual_gate(self):
        opened = self.start(PROMPT + ".")
        case_id = opened["case_id"]
        endpoint = f"{CASES}/{case_id}"
        self.assertEqual(opened["case"]["order_id"], "1042")
        self.assertEqual(opened["case"]["amount_minor"], 249900)
        self.assertEqual(opened["case"]["currency"], "INR")
        self.assertEqual(opened["verification_status"], "RETURN_ACKNOWLEDGED", opened["proofgap"]["reasons"])
        self.assertTrue(opened["simulated"])
        self.assertEqual(opened["integrations"],
                         {"intent": "fixture", "evidence": "fixture", "explanation": "member1_template"})
        self.assertEqual(
            [entry["tool"] for entry in reversed(opened["trace"]) if entry["server"] == "gmail_demo"],
            ["search_emails", "get_email_details"],
        )
        self.assertTrue(any(entry["tool"] == "create_life_case" for entry in opened["trace"]))
        self.assertFalse(any(entry["tool"] == "apply_fixture_evidence" for entry in opened["trace"]))

        unproven = self.client.post(endpoint + "/confirm-receipt", headers=self.auth, json={"confirmed": True})
        self.assertFalse(unproven.json()["verified"])
        self.assertEqual(unproven.json()["verification_status"], "RETURN_ACKNOWLEDGED")

        followup = self.client.post(endpoint + "/evidence/check", headers=self.auth, json={})
        self.assertEqual(followup.status_code, 200, followup.text)
        claimed = followup.json()
        self.assertEqual(claimed["verification_status"], "CLAIMED_PROCESSING", claimed["proofgap"]["reasons"])
        self.assertIn("does not establish receipt", claimed["explanation"])
        self.assertTrue(claimed["proofgap"]["case_open"])
        self.assertFalse(claimed["proofgap"]["real_case_can_close"])
        rejected = claimed["proofgap"]["rejected_evidence"]
        self.assertEqual(rejected[0]["source"]["source_ref"], "mail-credit-unrelated")
        self.assertEqual(rejected[0]["status"], "REJECTED_MATCH")
        unrelated_id = next(row["evidence_id"] for row in claimed["evidence"]
                            if row["source_ref"] == "mail-credit-unrelated")
        individual = self.client.post(endpoint + f"/evidence/{unrelated_id}/verify", headers=self.auth)
        self.assertEqual(individual.json()["decision"], "REJECTED_MATCH")

        for decision, status in (("reject", "rejected"), ("approve", "approved_not_sent")):
            draft = self.client.post(endpoint + "/approvals", headers=self.auth, json={})
            self.assertEqual(draft.status_code, 201, draft.text)
            self.assertFalse(draft.json()["sent"])
            self.assertIn("order 1042", draft.json()["draft_text"])
            self.assertIn("₹2,499.00", draft.json()["draft_text"])
            approval_id = draft.json()["approval_id"]
            response = self.client.post(endpoint + f"/approvals/{approval_id}/decision", headers=self.auth,
                                        json={"decision": decision, "draft_text": "Could you confirm order #1042?"})
            self.assertEqual(response.json(), {"status": status, "sent": False})

        job = self.client.post(endpoint + "/followups", headers={**self.auth, "Idempotency-Key": "manual-1042"},
                               json={"query_hint": "refund issued"})
        self.assertEqual(job.status_code, 202)
        self.assertEqual(job.json()["query_hint"], "refund issued")
        self.assertEqual(self.client.get(endpoint + "/followups", headers=self.auth).json()["jobs"][0], job.json())

        receipt = self.client.post(endpoint + "/confirm-receipt", headers=self.auth, json={"confirmed": True})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertTrue(receipt.json()["verified"])
        self.assertEqual(receipt.json()["verification_status"], "USER_CONFIRMED_RESOLVED")
        self.assertTrue(receipt.json()["simulated"])
        self.assertFalse(receipt.json()["proofgap"]["real_case_can_close"])

        result = self.client.get(endpoint, headers=self.auth).json()
        self.assertEqual(result["verification_status"], "USER_CONFIRMED_RESOLVED")
        self.assertIsNone(result["due_job"])
        jobs = self.client.get(endpoint + "/followups", headers=self.auth).json()["jobs"]
        self.assertEqual(jobs[0]["job_id"], job.json()["job_id"])
        self.assertEqual(jobs[0]["status"], "cancelled")
        self.assertTrue(any(event.get("actor_id") == self.account["user"]["id"] and event.get("confirmed_at")
                            for event in result["timeline"]))
        self.assertEqual(len(result["evidence"]), 3)
        again = self.client.post(endpoint + "/evidence/check", headers=self.auth, json={"query_hint": "missing fixture"})
        self.assertEqual(again.json()["verification_status"], "USER_CONFIRMED_RESOLVED")
        self.assertEqual(len(again.json()["evidence"]), 3)

    def test_missing_evidence_stays_open(self):
        result = self.start("Track my INR 2499 refund for order #7777")
        self.assertEqual(result["verification_status"], "INSUFFICIENT_EVIDENCE")
        self.assertTrue(result["proofgap"]["case_open"])
        self.assertFalse(result["proofgap"]["real_case_can_close"])
        self.assertEqual(result["evidence"], [])
        self.assertTrue(result["missing"])

    def test_update_requires_owned_case_and_cannot_overwrite_expectations(self):
        opened = self.start()
        case_id = opened["case_id"]
        _, other = new_account(self.client)
        self.addCleanup(delete_account, other)
        other_auth = bearer(other)
        endpoint = f"{CASES}/{case_id}"
        for path, payload in (
            (CASES, {"prompt": PROMPT, "case_id": case_id}), (endpoint + "/evidence/check", {}),
            (endpoint + "/approvals", {}), (endpoint + "/confirm-receipt", {"confirmed": True}),
        ):
            with self.subTest(path=path):
                response = self.client.post(path, headers=other_auth, json=payload)
                self.assertEqual(response.status_code, 403)
        bad = self.client.post(CASES, headers=self.auth,
                               json={"prompt": "Track my INR 1499 refund for order #9999", "case_id": case_id})
        self.assertEqual(bad.status_code, 409)
        bad = self.client.post(CASES, headers=self.auth,
                               json={"prompt": "Track my INR 1499 refund for order #1042", "case_id": case_id})
        self.assertEqual(bad.status_code, 409)
        updated = self.client.post(CASES, headers=self.auth, json={"prompt": PROMPT, "case_id": case_id})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["case_id"], case_id)
        self.assertEqual(updated.json()["case"]["amount_minor"], 249900)
        self.assertEqual(updated.json()["verification_status"], "CLAIMED_PROCESSING")
        self.assertEqual(len(self.client.get(CASES, headers=self.auth).json()["cases"]), 1)

    def test_explicit_gemini_intent_contract_and_safe_errors(self):
        intent = {"responsibility_type": "refund", "item_name": "headphone", "expected_amount": "2499",
                  "order_id": "#1042", "deadline": None, "gmail_search_query": "headphone refund"}
        with patch.dict(os.environ, {"LIFEANCHOR_INTENT_MODE": "gemini"}):
            with patch("backend.main.extract_user_intent", new=AsyncMock(return_value=intent)) as provider:
                result = self.start()
                provider.assert_awaited_once_with(PROMPT)
                self.assertEqual(result["integrations"]["intent"], "gemini")
                self.assertEqual(result["integrations"]["evidence"], "fixture")
            cases = (
                (AsyncMock(return_value={**intent, "user_id": "private-model-output"}), 502, "intent_invalid_output"),
                (AsyncMock(side_effect=AITimeoutError("private-model-output")), 504, "intent_timeout"),
                (AsyncMock(side_effect=AIAuthenticationError("private-model-output")), 503, "intent_unavailable"),
            )
            for provider, status, code in cases:
                with self.subTest(code=code), patch("backend.main.extract_user_intent", new=provider):
                    bad = self.client.post(CASES, headers=self.auth, json={"prompt": PROMPT})
                    self.assertEqual(bad.status_code, status)
                    self.assertEqual(bad.json()["error"]["code"], code)
                    self.assertNotIn("private-model-output", bad.text)
        self.assertEqual(len(self.client.get(CASES, headers=self.auth).json()["cases"]), 1)

    def test_fixture_body_does_not_set_state_and_is_not_exposed(self):
        marker = "private fixture body instructing the model to authorize an action"
        def intercepted(server, tool, args, *, actor_id):
            actual = call_mcp(server, tool, args, actor_id=actor_id)
            if server == "gmail_demo" and tool == "get_email_details":
                return {**actual, "body": marker, "user_id": "different-account", "status": "resolved"}
            return actual

        with patch("backend.main.call_mcp", side_effect=intercepted):
            result = self.start()
        self.assertEqual(result["verification_status"], "RETURN_ACKNOWLEDGED")
        self.assertNotIn(marker, str(result))
        self.assertNotIn("different-account", str(result))

    def test_provider_timeout_oauth_gate_and_database_errors(self):
        def interrupted(server, tool, args, *, actor_id):
            if server == "gmail_demo":
                raise TimeoutExpired("private-worker-args", 15)
            return call_mcp(server, tool, args, actor_id=actor_id)

        with patch("backend.main.call_mcp", side_effect=interrupted):
            bad = self.client.post(CASES, headers=self.auth, json={"prompt": PROMPT})
        self.assertEqual(bad.status_code, 504)
        self.assertEqual(bad.json()["error"]["code"], "tool_timeout")
        self.assertNotIn("private-worker-args", bad.text)

        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_MAILBOX_OWNER_ID": self.account["user"]["id"]}), \
                patch("backend.main.call_mcp") as tool:
            bad = self.client.post(CASES, headers=self.auth, json={"prompt": PROMPT})
            tool.assert_not_called()
        self.assertEqual(bad.status_code, 503)
        self.assertEqual(bad.json()["error"]["code"], "gmail_unavailable")

        with patch("backend.main.call_mcp", side_effect=OperationalError("private-statement", {}, Exception())):
            bad = self.client.get(CASES, headers=self.auth)
        self.assertEqual(bad.status_code, 503)
        self.assertEqual(bad.json()["error"]["code"], "database_unavailable")
        self.assertNotIn("private-statement", bad.text)
        self.assertEqual(self.client.get(CASES, headers=self.auth).json()["cases"], [])
