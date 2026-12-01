"""Member 3 HTTP boundary tests. Run in its detached checkout with local PostgreSQL."""

import asyncio
import importlib
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from test_member1_integration import INTENT, PROMPT, model_response


@unittest.skipUnless(os.environ.get("LIFEANCHOR_PHASE4_M3_API") == "1", "Requires the isolated M3 API checkout")
class Member3ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sqlalchemy.engine import make_url

        m3 = Path(os.environ["LIFEANCHOR_PHASE4_M3_ROOT"]).resolve(strict=True)
        m2 = Path(os.environ["LIFEANCHOR_PHASE4_M2_ROOT"]).resolve(strict=True)
        if Path.cwd() != m3 or not (m3 / "backend" / "db.py").is_file():
            raise RuntimeError("Run these tests from the Member 3 checkout")
        url = make_url(os.environ["TEST_DATABASE_URL"])
        if (url.get_backend_name() != "postgresql" or url.host != "127.0.0.1"
                or url.database not in {"lifeanchor_test", "lifeanchor_phase4_test"}):
            raise RuntimeError("Use only a disposable loopback LifeAnchor test database")

        import backend
        import backend.ai as ai_package
        from fastapi.testclient import TestClient

        member1_ai = Path(__file__).resolve().parents[1] / "backend" / "ai"
        cls.enterClassContext(patch.object(backend, "__path__", [*backend.__path__, str(m2 / "backend")]))
        cls.enterClassContext(patch.object(ai_package, "__path__", [str(member1_ai), *ai_package.__path__]))
        # The shared test's fixture helper imports M3's AI client early under its regular name.
        # Reload with the Member 1 package path before importing the app's function references.
        cls.ai = importlib.reload(importlib.import_module("backend.ai.gemini_client"))
        cls.enterClassContext(patch.object(sys, "path", [str(m3 / "tests"), *sys.path]))
        cls.support = importlib.import_module("auth_test_support")
        cls.main = importlib.import_module("backend.main")
        cls.client_type = TestClient
        cls.contract = importlib.import_module("backend.gmail_contract")
        bridge_spec = importlib.util.spec_from_file_location(
            "backend._phase4_api_fixture_bridge", m2 / "backend" / "mcp_bridge.py"
        )
        cls.bridge = importlib.util.module_from_spec(bridge_spec)
        bridge_spec.loader.exec_module(cls.bridge)

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "GMAIL_MODE": "demo", "LIFEANCHOR_GMAIL_MODE": "fixture", "PYTHONUTF8": "1",
            "LIFEANCHOR_INTENT_MODE": "fixture", "LIFEANCHOR_EVIDENCE_MODE": "fixture",
            "S3_BUCKET": "", "ELEVENLABS_API_KEY": "",
        }))
        self.client = self.enterContext(self.client_type(self.main.app))
        _, self.account = self.support.new_account(self.client)
        self.addCleanup(self.support.delete_account, self.account)
        self.auth_headers = self.support.bearer(self.account)

    def create(self, prompt):
        return self.client.post("/api/cases", headers=self.auth_headers, json={"prompt": prompt})

    def test_actual_http_route_awaits_member1_and_keeps_no_order_case_unresolved(self):
        with patch.dict(os.environ, {"LIFEANCHOR_INTENT_MODE": "gemini"}), patch.object(
            self.ai, "_generate_response", side_effect=[
                model_response(INTENT),
                model_response("{invalid json"),
                self.ai.AIConfigurationError("Unavailable."),
            ],
        ) as provider:
            response = self.create(PROMPT)
            self.assertEqual(response.status_code, 200, response.text)
            opened = response.json()
            self.assertIsNone(opened["case"]["order_id"])
            self.assertEqual(opened["case"]["amount_minor"], 249900)
            self.assertEqual(opened["verification_status"], "INSUFFICIENT_EVIDENCE")
            self.assertEqual(opened["evidence"], [])
            self.assertFalse(any(tool["server"] == "gmail_demo" for tool in opened["trace"]))
            self.assertFalse(opened["proofgap"]["real_case_can_close"])
            for expected in (502, 503):
                self.assertEqual(self.create(PROMPT).status_code, expected)
            self.assertEqual(provider.await_count, 3)
        cases = self.client.get("/api/cases", headers=self.auth_headers).json()["cases"]
        self.assertEqual([case["id"] for case in cases], [opened["case_id"]])

    def test_actual_m2_stdio_shapes_fail_closed_at_m3_manual_route(self):
        original = self.main.call_mcp
        for stringify_actor, projected, expected_tools, status, code in (
            (False, False, ["search_emails"], 500, "internal_error"),
            (True, False, ["search_emails"], 502, "gmail_invalid_output"),
            (True, True, ["search_emails", "get_email_details"], 502, "gmail_invalid_output"),
        ):
            seen = []

            def fixture_boundary(server, name, args, *, actor_id):
                if server != "gmail_demo":
                    return original(server, name, args, actor_id=actor_id)
                seen.append(name)
                actor = str(actor_id) if stringify_actor else actor_id
                result = self.bridge.call_mcp(server, name, args, actor_id=actor)
                return self.contract.adapt_gmail_result_for_gemini(result) if projected else result

            with self.subTest(stringify_actor=stringify_actor, projected=projected), patch.object(
                self.main, "call_mcp", side_effect=fixture_boundary
            ):
                response = self.create(PROMPT + " for order #1042")
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.json()["error"]["code"], code)
                self.assertEqual(seen, expected_tools)
        self.assertEqual(self.client.get("/api/cases", headers=self.auth_headers).json()["cases"], [])

    def test_real_persisted_case_and_proofgap_feed_narrator_and_editable_unsent_draft(self):
        with patch.dict(os.environ, {"LIFEANCHOR_EVIDENCE_MODE": "gemini"}), patch.object(
            self.main, "extract_email_evidence", new_callable=AsyncMock
        ) as extraction:
            response = self.create(PROMPT + " for order #1042")
            self.assertEqual(response.status_code, 200, response.text)
            extraction.assert_not_called()  # Current manual route uses fixture evidence even in this mode.

        path = f"/api/cases/{response.json()['case_id']}"
        response = self.client.get(path, headers=self.auth_headers)
        self.assertEqual(response.status_code, 200, response.text)
        persisted = response.json()
        case, proofgap = persisted["case"], persisted["proofgap"]
        self.assertTrue({"id", "order_id", "status", "amount_minor", "currency", "merchant",
                         "promised_at", "due_at"} <= case.keys())
        self.assertTrue({"verification_status", "reasons", "missing_proof", "next_recommended_action",
                         "residual_uncertainty", "case_open", "simulated", "real_case_can_close",
                         "matched_evidence", "rejected_evidence", "source_references"} <= proofgap.keys())
        self.assertEqual(proofgap["verification_status"], "RETURN_ACKNOWLEDGED", proofgap["reasons"])
        self.assertTrue(proofgap["case_open"] and proofgap["simulated"])
        self.assertFalse(proofgap["real_case_can_close"])
        self.assertEqual(proofgap["source_references"][0]["source_ref"], "mail-return-1042")

        with patch.object(self.ai, "_generate_response", side_effect=self.ai.AIConfigurationError("Offline.")):
            text = asyncio.run(self.ai.explain_proofgap(case, proofgap))
        self.assertIn("simulated evidence", text.lower())
        self.assertIn("simulated", self.ai.generate_case_narration_text(case, proofgap).lower())
        draft = asyncio.run(self.ai.draft_support_followup(case, proofgap["missing_proof"]))
        self.assertIn("₹2,499.00", draft.body)
        preview = self.client.post(path + "/approvals", headers=self.auth_headers, json={"draft_text": draft.body})
        self.assertEqual(preview.status_code, 201, preview.text)
        self.assertEqual(preview.json()["draft_text"], draft.body)
        self.assertFalse(preview.json()["sent"])
