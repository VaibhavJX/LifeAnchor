"""Focused HTTP retest against the pinned combined checkout and disposable PostgreSQL."""

import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from test_member1_integration import INTENT, PROMPT, evidence_fields, model_response

ORDER_PROMPT = PROMPT + " for order #1042"
ORDER_INTENT = INTENT | {"order_id": "1042"}
RUN_HTTP = os.getenv("LIFEANCHOR_PHASE4_M3_API") == "1"


class ApiHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sqlalchemy.engine import make_url

        m3 = Path(os.environ["LIFEANCHOR_PHASE4_M3_ROOT"]).resolve(strict=True)
        if Path.cwd() != m3:
            raise RuntimeError("Run the HTTP retest from the isolated Member 3 worktree")
        url = make_url(os.environ["TEST_DATABASE_URL"])
        if (url.get_backend_name() != "postgresql" or url.host != "127.0.0.1" or url.port != 55479
                or url.database != "lifeanchor_phase4_retest_test" or url.query):
            raise RuntimeError("Use the disposable Phase 4 loopback PostgreSQL database")

        from fastapi.testclient import TestClient

        cls.enterClassContext(patch.object(sys, "path", [str(m3 / "tests"), *sys.path]))
        cls.support = importlib.import_module("auth_test_support")
        cls.main = importlib.import_module("backend.main")
        cls.client_type = TestClient

    def setUp(self):
        self.ai = importlib.import_module("backend.ai.gemini_client")
        self.enterContext(patch.dict(os.environ, {
            "APP_ENV": "test", "GMAIL_MODE": "demo", "LIFEANCHOR_GMAIL_MODE": "fixture", "PYTHONUTF8": "1",
            "LIFEANCHOR_INTENT_MODE": "gemini", "LIFEANCHOR_EVIDENCE_MODE": "gemini",
            "S3_BUCKET": "", "ELEVENLABS_API_KEY": "", "AWS_EC2_METADATA_DISABLED": "true",
        }))
        self.client = self.enterContext(self.client_type(self.main.app))
        _, self.account = self.support.new_account(self.client)
        self.addCleanup(self.support.delete_account, self.account)
        self.headers = self.support.bearer(self.account)

    def create(self, prompt=ORDER_PROMPT):
        return self.client.post("/api/cases", headers=self.headers, json={"prompt": prompt})

    def check(self, path, hint=None):
        return self.client.post(path + "/evidence/check", headers=self.headers,
                                json={"query_hint": hint} if hint else None)

    def proof(self, http, status):
        self.assertEqual(http.status_code, 200, http.text)
        payload = http.json()
        self.assertEqual(payload["verification_status"], status, payload["proofgap"]["reasons"])
        self.assertTrue(payload["simulated"])
        self.assertFalse(payload["proofgap"]["real_case_can_close"])
        self.assertIn("simulated", payload["explanation"].lower())
        return payload

    def assert_persisted(self, case_ref, expected_messages):
        from sqlalchemy import select

        from backend.db import Case, EvidenceItem, transaction

        with transaction() as session:
            case = session.scalar(select(Case).where(Case.case_ref == case_ref))
            self.assertEqual((case.amount_minor, case.currency), (249900, "INR"))
            rows = session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case.id)).all()
            self.assertEqual({row.source_ref for row in rows}, expected_messages)
            for row in rows:
                self.assertEqual(row.gmail_provenance["message_id"], row.source_ref)
                self.assertEqual(row.gmail_provenance["source_mode"], "fixture_demo")
                self.assertIsNone(row.gmail_provenance["authentication_results"])
                self.assertTrue({"subject", "snippet", "body", "evidence_quote"}.isdisjoint(row.gmail_provenance))


@unittest.skipUnless(RUN_HTTP, "Requires the isolated combined HTTP checkout and PostgreSQL")
class Member3ApiTests(ApiHarness):
    async def provider(self, user_prompt="", *, config=None, contents=None):
        # Called at the SDK boundary, including when explanation consumes the saved result.
        from sqlalchemy import text

        from backend.db import get_engine

        with get_engine().connect() as conn:
            self.assertEqual(conn.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
            )), 0, "A database transaction remained open during a provider call")
        if user_prompt:
            return model_response(ORDER_INTENT)
        payload = json.loads(contents)
        if "authoritative_proofgap_plan" in payload:
            return model_response(payload["authoritative_proofgap_plan"])
        self.assertEqual(set(payload["untrusted_email_content"]), {"subject", "snippet", "body"})
        body = payload["untrusted_email_content"]["body"]
        kind = ("return_accepted" if "Return accepted" in body else
                "bank_credit_alert" if "Demo Bank Alert" in body else "merchant_refund_issued")
        return model_response(evidence_fields(
            email_type=kind, order_id="9999" if "#9999" in body else "1042",
            amount="1499" if "INR 1499" in body else "2499", currency="INR",
            evidence_quote=body, promised_date="2026-11-23" if kind == "return_accepted" else None,
        ))

    def test_actual_http_route_awaits_member1_and_keeps_no_order_case_unresolved(self):
        with patch.object(self.ai, "_generate_response", side_effect=[
            model_response(INTENT),
            model_response("{invalid json"), self.ai.AIConfigurationError("Unavailable."),
        ]) as provider, patch.dict(os.environ, {"LIFEANCHOR_EVIDENCE_MODE": "fixture"}):
            opened = self.proof(self.create(PROMPT), "INSUFFICIENT_EVIDENCE")
            self.assertIsNone(opened["case"]["order_id"])
            self.assertEqual(opened["case"]["amount_minor"], 249900)
            self.assertEqual(opened["evidence"], [])
            self.assertFalse(any(tool["server"] in {"gmail", "gmail_demo"} for tool in opened["trace"]))
            for expected in (502, 503):
                self.assertEqual(self.create(PROMPT).status_code, expected)
            self.assertEqual(provider.await_count, 3)
        cases = self.client.get("/api/cases", headers=self.headers).json()["cases"]
        self.assertEqual([case["id"] for case in cases], [opened["case_id"]])

    def test_canonical_actor_envelope_persisted_explanation_and_edited_unsent_draft(self):
        original = self.main.call_mcp
        calls = []

        def traced(server, tool, args, *, actor_id):
            self.assertIsInstance(actor_id, str)
            self.assertEqual(actor_id, self.account["user"]["id"])
            self.assertNotIn("actor_id", args or {})
            result = original(server, tool, args, actor_id=actor_id)
            if server == "gmail":
                calls.append(tool)
                if tool == "get_message":
                    self.assertIsInstance(result["message"], dict)
            return result

        with patch.object(self.main, "call_mcp", side_effect=traced), \
                patch.object(self.main, "adapt_gmail_result_for_gemini",
                             wraps=self.main.adapt_gmail_result_for_gemini) as adapt, \
                patch.object(self.main, "extract_email_evidence",
                             wraps=self.main.extract_email_evidence) as extract, \
                patch.object(self.main, "explain_proofgap", wraps=self.main.explain_proofgap) as explain, \
                patch.object(self.ai, "_generate_response", side_effect=self.provider):
            opened = self.proof(self.create(), "RETURN_ACKNOWLEDGED")
            self.assertEqual(opened["case"]["order_id"], "1042")
            self.assertEqual(calls, ["search_messages", "get_message"])
            adapt.assert_called_once()
            extract.assert_awaited_once()
            self.assertEqual(extract.await_args.args[0]["source_mode"], "fixture_demo")
            path = f"/api/cases/{opened['case_id']}"
            claimed = self.proof(self.check(path), "CLAIMED_PROCESSING")
            read = self.proof(self.client.get(path, headers=self.headers), "CLAIMED_PROCESSING")
            self.assertEqual(read["proofgap"], claimed["proofgap"])
            self.assertEqual(explain.await_args.args, (read["case"], read["proofgap"]))
            self.assertIn("does not establish receipt", read["explanation"])

            bank = self.proof(self.check(path, "credited"), "CLAIMED_PROCESSING")
            credit = next(row for row in bank["evidence"] if row["source_ref"] == "mail-1042-bank-credit")
            self.assertEqual(credit["amount_minor"], 249900)
            self.assertIsNone(credit["txn_ref"])
            self.assertTrue(bank["proofgap"]["case_open"])
            self.assertIn("matching_independent_transaction_reference", bank["proofgap"]["missing_proof"])

            preview = self.client.post(path + "/approvals", headers=self.headers)
            self.assertEqual(preview.status_code, 201, preview.text)
            draft = preview.json()
            self.assertIn("₹2,499.00", draft["draft_text"])
            self.assertIn("1042", draft["draft_text"])
            self.assertFalse(draft["sent"])
            edited = draft["draft_text"] + "\nPlease reply when convenient."
            review = self.client.post(path + f"/approvals/{draft['approval_id']}/decision",
                                      headers=self.headers, json={"decision": "approve", "draft_text": edited})
            self.assertEqual(review.status_code, 200, review.text)
            self.assertFalse(review.json()["sent"])
            state = self.client.get("/api/state", headers=self.headers)
            self.assertEqual(state.status_code, 200)
            saved = next(row for row in state.json()["actions"] if row["id"] == draft["approval_id"])
            self.assertEqual(saved["body"], edited)
            resolved = self.proof(self.client.post(path + "/confirm-receipt", headers=self.headers,
                                                   json={"confirmed": True}), "USER_CONFIRMED_RESOLVED")
            self.assertFalse(resolved["proofgap"]["case_open"])

        self.assert_persisted(opened["case_id"], {"mail-return-1042", "mail-1042-issued", "mail-1042-bank-credit"})

    def test_http_ignores_wrong_order_and_flags_actual_partial_fixture(self):
        original = self.main.call_mcp

        def include_unrelated_match(server, tool, args, *, actor_id):
            result = original(server, tool, args, actor_id=actor_id)
            if server == "gmail" and tool == "search_messages" and args["query"].endswith("issued"):
                # Simulate a noisy search hit. The detail is fetched from the real fixture server.
                self.assertNotIn("mail-other", {row["message_id"] for row in result["messages"]})
                result["messages"].append({"message_id": "mail-other"})
            return result

        with patch.object(self.ai, "_generate_response", side_effect=self.provider):
            opened = self.proof(self.create(), "RETURN_ACKNOWLEDGED")
            path = f"/api/cases/{opened['case_id']}"
            with patch.object(self.main, "call_mcp", side_effect=include_unrelated_match):
                checked = self.proof(self.check(path, "issued"), "DISCREPANCY_FLAGGED")
            result = checked["proofgap"]
            self.assertTrue(result["case_open"])
            for reason in ("order_mismatch", "amount_mismatch"):
                self.assertTrue(any(reason in row["reasons"] for row in result["rejected_evidence"]))

    def test_simulated_evidence_cannot_update_an_ordinary_case(self):
        response = self.client.post("/api/cases", headers=self.headers,
                                    json={"title": "Ordinary refund", "category": "refund", "order_id": "1042"})
        self.assertEqual(response.status_code, 200, response.text)
        path = f"/api/cases/{response.json()['case_id']}"
        self.assertEqual(self.client.get(path).status_code, 401)
        _, other = self.support.new_account(self.client)
        self.addCleanup(self.support.delete_account, other)
        self.assertIn(self.client.get(path, headers=self.support.bearer(other)).status_code, {403, 404})
        for action, payload in (("evidence/check", {}), ("confirm-receipt", {"confirmed": True})):
            result = self.client.post(path + "/" + action, headers=self.headers, json=payload)
            self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(self.client.get(path, headers=self.headers).json()["evidence"], [])

    def test_http_never_rounds_inexact_minor_units(self):
        intent = INTENT | {"expected_amount": "2499.001"}
        with patch.object(self.ai, "_generate_response", return_value=model_response(intent)), \
                patch.dict(os.environ, {"LIFEANCHOR_EVIDENCE_MODE": "fixture"}):
            opened = self.proof(self.create("Track my INR 2499.001 headphone refund"), "INSUFFICIENT_EVIDENCE")
        self.assertIsNone(opened["case"]["amount_minor"])
        self.assertIsNone(opened["case"]["currency"])

    def test_invalid_or_unavailable_evidence_provider_does_not_create_case(self):
        for value, expected in ((model_response("{invalid json"), 502),
                                (self.ai.AIConfigurationError("Unavailable."), 503)):
            with self.subTest(http_status=expected), patch.object(
                self.ai, "_generate_response", side_effect=[model_response(ORDER_INTENT), value],
            ) as provider:
                self.assertEqual(self.create().status_code, expected)
                self.assertEqual(provider.await_count, 2)
        self.assertEqual(self.client.get("/api/cases", headers=self.headers).json()["cases"], [])


@unittest.skipUnless(RUN_HTTP and os.getenv("LIFEANCHOR_RUN_LIVE_HTTP_INTEGRATION") == "1",
                     "Opt-in live Gemini with fixture Gmail and isolated PostgreSQL")
class LiveGeminiHttpSmoke(ApiHarness):
    def test_live_fixture_http_creation(self):
        from backend.ai.narration import ProofGapNarrationPlan, expected_plan, prepare_gap

        self.assertTrue(os.getenv("GEMINI_API_KEY") and os.getenv("GEMINI_MODEL"),
                        "Set GEMINI_API_KEY and GEMINI_MODEL in this PowerShell session")
        generate = self.ai._generate_response
        responses = []

        async def record(*args, **kwargs):
            result = await generate(*args, **kwargs)
            responses.append(result)
            return result

        with patch.object(self.ai, "_generate_response", new=AsyncMock(side_effect=record)):
            opened = self.proof(self.create(), "RETURN_ACKNOWLEDGED")
        self.assertEqual(opened["case"]["order_id"], "1042")
        self.assertEqual(len(responses), 3)
        plan = ProofGapNarrationPlan.model_validate_json(self.ai._response_text(responses[-1]))
        self.assertEqual(plan, expected_plan(prepare_gap(opened["proofgap"])))
        self.assert_persisted(opened["case_id"], {"mail-return-1042"})
