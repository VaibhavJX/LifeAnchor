"""Run the real cross-member HTTP, Gmail MCP, grounding and PostgreSQL paths."""

import asyncio
import json
import os
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from auth_test_support import bearer, delete_account, new_account
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import main
from backend.ai.schemas import EmailEvidenceExtraction, UserIntentExtraction
from backend.db import Case, EvidenceItem, transaction, utc_now
from backend.mcp_servers.lifeledger import _fixture_proof
from test_member1_evidence import response


PROMPT = "Track my ₹2,499 headphone refund for order #1042"


class CombinedManualWorkflowTests(unittest.TestCase):
    def setUp(self):
        flags = patch.dict(os.environ, {"GMAIL_MODE": "demo", "LIFEANCHOR_EVIDENCE_MODE": "gemini",
                                        "LIFEANCHOR_INTENT_MODE": "gemini", "S3_BUCKET": ""})
        flags.start()
        self.addCleanup(flags.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        _, account = new_account(self.client)
        self.addCleanup(delete_account, account)
        self.headers = bearer(account)
        self.sent_to_gemini = []

    async def provider(self, user_prompt="", *, config=None, contents=None):
        if user_prompt:
            return response(dict.fromkeys(UserIntentExtraction.model_fields) | {
                "responsibility_type": "refund", "item_name": "headphone", "expected_amount": "2499",
                "order_id": "#1042", "gmail_search_query": "headphone refund",
            })
        payload = json.loads(contents)
        self.sent_to_gemini.append(payload)
        if "authoritative_proofgap_plan" in payload:
            return response(payload["authoritative_proofgap_plan"])
        mail = payload["untrusted_email_content"]
        self.assertEqual(set(mail), {"subject", "snippet", "body"})
        body = mail["body"]
        kind = ("return_accepted" if "Return accepted" in body else
                "bank_credit_alert" if "Demo Bank Alert" in body else "merchant_refund_issued")
        return response(dict.fromkeys(EmailEvidenceExtraction.model_fields) | {
            "email_type": kind, "order_id": "1042", "amount": "2499", "currency": "INR",
            "promised_date": "2026-11-23" if kind == "return_accepted" else None,
            "evidence_quote": body,
        })

    def assert_status(self, http, expected):
        self.assertEqual(http.status_code, 200, http.text)
        result = http.json()
        self.assertEqual(result["verification_status"], expected, result["proofgap"]["reasons"])
        self.assertTrue(result["simulated"])
        self.assertFalse(result["proofgap"]["real_case_can_close"])
        return result

    def test_manual_refund_through_canonical_mcp_and_persisted_result(self):
        actors = []
        call_mcp = main.call_mcp

        def traced(server, tool, args, *, actor_id):
            if server == "gmail":
                actors.append(actor_id)
                self.assertIsInstance(actor_id, str)
                self.assertNotIn("actor_id", args)
            return call_mcp(server, tool, args, actor_id=actor_id)

        with patch("backend.ai.gemini_client._generate_response", side_effect=self.provider), \
                patch("backend.main.call_mcp", side_effect=traced):
            opened = self.assert_status(self.client.post("/api/cases", headers=self.headers, json={"prompt": PROMPT}),
                                        "RETURN_ACKNOWLEDGED")
            case_id = opened["case_id"]
            path = f"/api/cases/{case_id}"
            self.assertEqual(opened["case"]["amount_minor"], 249900)
            self.assertEqual(opened["case"]["promised_at"], "2026-11-23T00:00:00+00:00")
            self.assertEqual(opened["integrations"], {"intent": "gemini", "evidence": "gemini", "explanation": "member1"})
            self.assertEqual({entry["tool"] for entry in opened["trace"] if entry["server"] == "gmail"},
                             {"search_messages", "get_message"})
            claimed = self.assert_status(self.client.post(path + "/evidence/check", headers=self.headers),
                                         "CLAIMED_PROCESSING")
            self.assertIn("does not establish receipt", claimed["explanation"])
            bank = self.assert_status(self.client.post(path + "/evidence/check", headers=self.headers,
                                                      json={"query_hint": "credited"}), "CLAIMED_PROCESSING")
            bank_evidence = next(row for row in bank["evidence"] if row["source_ref"] == "mail-1042-bank-credit")
            self.assertIsNone(bank_evidence["txn_ref"])
            self.assertTrue(bank["proofgap"]["case_open"])
            preview = self.client.post(path + "/approvals", headers=self.headers)
            self.assertEqual(preview.status_code, 201)
            self.assertIn("₹2,499.00", preview.json()["draft_text"])
            self.assertIn("promised by 2026-11-23", preview.json()["draft_text"])
            self.assertTrue(preview.json()["subject"])
            self.assertFalse(preview.json()["sent"])
            self.assert_status(self.client.post(path + "/confirm-receipt", headers=self.headers, json={"confirmed": True}),
                               "USER_CONFIRMED_RESOLVED")
        self.assertTrue(actors and len(set(actors)) == 1)
        with transaction() as session:
            case = session.scalar(select(Case).where(Case.case_ref == case_id))
            rows = session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case.id)).all()
            self.assertEqual(len(rows), 3)
            for row in rows:
                self.assertEqual(row.gmail_provenance["message_id"], row.source_ref)
                self.assertEqual(row.gmail_provenance["source_mode"], "fixture_demo")
                self.assertIsNone(row.gmail_provenance["authentication_results"])
                self.assertNotIn("body", row.gmail_provenance)
            with patch("backend.mcp_servers.lifeledger.now", return_value=utc_now() - timedelta(hours=1)):
                proof, _ = _fixture_proof(session, case)
            self.assertNotIn("observation_time_conflict", proof.reasons)
            self.assertEqual(proof.verification_status.value, "USER_CONFIRMED_RESOLVED", proof.reasons)

    def test_overall_deadline_cancels_a_stalled_provider_without_writing_a_case(self):
        async def stall(_):
            await asyncio.sleep(10)

        with patch("backend.main.MANUAL_WORKFLOW_TIMEOUT", 0.10), \
                patch("backend.main.extract_user_intent", new=AsyncMock(side_effect=stall)):
            result = self.client.post("/api/cases", headers=self.headers, json={"prompt": PROMPT})
        self.assertEqual(result.status_code, 504, result.text)
        self.assertEqual(result.json()["error"]["code"], "workflow_timeout")
        self.assertEqual(self.client.get("/api/cases", headers=self.headers).json()["cases"], [])

    def test_nested_message_with_conflicting_mode_fails_before_extraction(self):
        call_mcp = main.call_mcp

        def conflicting(server, tool, args, *, actor_id):
            result = call_mcp(server, tool, args, actor_id=actor_id)
            if server == "gmail" and tool == "get_message":
                result["message"].update(source_mode="live", simulated=False)
            return result

        with patch("backend.ai.gemini_client._generate_response", side_effect=self.provider), \
                patch("backend.main.call_mcp", side_effect=conflicting), \
                patch("backend.main.extract_email_evidence", new_callable=AsyncMock) as extract:
            result = self.client.post("/api/cases", headers=self.headers, json={"prompt": PROMPT})
            extract.assert_not_awaited()
        self.assertEqual(result.status_code, 502, result.text)
        self.assertEqual(result.json()["error"]["code"], "gmail_invalid_output")
        self.assertEqual(self.client.get("/api/cases", headers=self.headers).json()["cases"], [])
