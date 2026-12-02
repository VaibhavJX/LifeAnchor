"""Tests for read-only Gmail MCP, optional ElevenLabs/n8n integrations, and config."""
import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.main import OAUTH_STATES, TRACE, app
from backend.mcp_servers import gmail_read, gmail_write


class IntegrationsAndGmailReadTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.client.post("/api/cases/reset")
        TRACE.clear()

    def tearDown(self):
        self.client.post("/api/cases/reset")

    def test_integrations_status_defaults_unconfigured(self):
        with patch.dict(
            os.environ,
            {
                "GMAIL_MODE": "",
                "GMAIL_ACCESS_TOKEN": "",
                "GMAIL_REFRESH_TOKEN": "",
                "GMAIL_TOKEN_FILE": "__nonexistent_token__.json",
                "ELEVENLABS_API_KEY": "",
                "N8N_WEBHOOK_URL": "",
            },
            clear=False,
        ):
            r = self.client.get("/api/integrations/status")
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertEqual(data["gmail_mode"], "unconfigured")
            self.assertFalse(data["elevenlabs_enabled"])
            self.assertFalse(data["n8n_enabled"])

    def test_gmail_search_requires_connected_gmail(self):
        with patch.dict(
            os.environ,
            {
                "GMAIL_MODE": "",
                "GMAIL_ACCESS_TOKEN": "",
                "GMAIL_REFRESH_TOKEN": "",
                "GMAIL_TOKEN_FILE": "__nonexistent_token__.json",
            },
        ):
            r = self.client.post("/api/gmail/search", json={"query": "refund", "max_results": 5})
            self.assertEqual(r.status_code, 400)

    def test_gmail_read_mcp_search_messages(self):
        encoded_body = base64.urlsafe_b64encode(b"Refund for order 1042 processed.").decode("ascii")
        list_resp = MagicMock()
        list_resp.raise_for_status = MagicMock()
        list_resp.json.return_value = {"messages": [{"id": "msg-1"}]}

        msg_resp = MagicMock()
        msg_resp.raise_for_status = MagicMock()
        msg_resp.json.return_value = {
            "id": "msg-1",
            "threadId": "thr-1",
            "snippet": "Refund for order 1042",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Refund issued"},
                    {"name": "From", "value": "support@example.com"},
                    {"name": "Date", "value": "2026-11-23"},
                ],
                "body": {"data": encoded_body},
            },
        }

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.get.side_effect = [list_resp, msg_resp]

        with patch.dict(os.environ, {"GMAIL_ACCESS_TOKEN": "test-token"}):
            with patch("backend.mcp_servers.gmail_read.httpx.Client", return_value=mock_client):
                res = gmail_read.execute("search_messages", {"query": "refund", "max_results": 3})

        self.assertFalse(res["simulated"])
        self.assertEqual(res["scope"], gmail_read.READONLY_SCOPE)
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["messages"][0]["subject"], "Refund issued")
        self.assertIn("order 1042", res["messages"][0]["body"])

    def test_elevenlabs_disabled_returns_503_and_enabled_synthesizes(self):
        created = self.client.post("/api/cases", json={"title": "Track laptop warranty"}).json()
        cid = created["case_id"]

        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}):
            r = self.client.post("/api/integrations/elevenlabs/summarize", json={"case_id": cid})
            self.assertEqual(r.status_code, 503)

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.content = b"FAKE_MP3_BYTES"

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp

        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "el-test-key"}):
            with patch("backend.integrations.elevenlabs_client.httpx.Client", return_value=mock_client):
                r = self.client.post("/api/integrations/elevenlabs/summarize", json={"case_id": cid})
                self.assertEqual(r.status_code, 200, r.text)
                data = r.json()
                self.assertTrue(data["enabled"])
                self.assertEqual(data["content_type"], "audio/mpeg")
                self.assertEqual(base64.b64decode(data["audio_base64"]), b"FAKE_MP3_BYTES")

    def test_n8n_trigger_and_callback_secret(self):
        created = self.client.post("/api/cases", json={"title": "Follow up on deposit"}).json()
        cid = created["case_id"]

        with patch.dict(os.environ, {"N8N_WEBHOOK_URL": ""}):
            r = self.client.post("/api/integrations/n8n/trigger", json={"case_id": cid})
            self.assertEqual(r.status_code, 503)

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"queued": True}

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp

        with patch.dict(os.environ, {"N8N_WEBHOOK_URL": "https://n8n.example/webhook/lifeanchor"}):
            with patch("backend.integrations.n8n_client.httpx.Client", return_value=mock_client):
                r = self.client.post("/api/integrations/n8n/trigger", json={"case_id": cid})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["triggered"])

        with patch.dict(os.environ, {"N8N_WEBHOOK_SECRET": "top-secret"}):
            bad = self.client.post(
                "/api/integrations/n8n/callback",
                json={"case_id": cid, "email": None},
                headers={"X-N8N-Secret": "wrong"},
            )
            self.assertEqual(bad.status_code, 401)

            ok = self.client.post(
                "/api/integrations/n8n/callback",
                json={"case_id": cid, "email": None},
                headers={"X-N8N-Secret": "top-secret"},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["status"], "waiting")

    def test_gmail_oauth_start_callback_and_disconnect(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            token_path = Path(tmpdir) / "gmail_oauth_token.json"
            env_patch = {
                "GMAIL_CLIENT_ID": "test-client-id",
                "GMAIL_CLIENT_SECRET": "test-client-secret",
                "GMAIL_TOKEN_FILE": str(token_path),
                "GMAIL_MODE": "fixture",
            }
            with patch.dict(os.environ, env_patch, clear=False):
                OAUTH_STATES.clear()
                start_resp = self.client.get("/api/auth/gmail/start", follow_redirects=False)
                self.assertEqual(start_resp.status_code, 307)
                loc = start_resp.headers["location"]
                qs = parse_qs(urlparse(loc).query)
                self.assertEqual(
                    qs["scope"][0],
                    "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose https://www.googleapis.com/auth/calendar.readonly",
                )
                state = qs["state"][0]

                # Invalid state must fail
                bad_cb = self.client.get("/api/auth/gmail/callback?code=abc&state=invalid", follow_redirects=False)
                self.assertEqual(bad_cb.status_code, 400)

                token_resp = MagicMock()
                token_resp.raise_for_status = MagicMock()
                token_resp.json.return_value = {"access_token": "ya29.test", "refresh_token": "1//refresh-test"}

                prof_resp = MagicMock()
                prof_resp.raise_for_status = MagicMock()
                prof_resp.json.return_value = {"emailAddress": "real.user@gmail.com"}

                mock_client = MagicMock()
                mock_client.__enter__.return_value = mock_client
                mock_client.post.return_value = token_resp
                mock_client.get.return_value = prof_resp

                with patch("backend.main.httpx.Client", return_value=mock_client):
                    cb = self.client.get(
                        f"/api/auth/gmail/callback?code=auth-code&state={state}",
                        follow_redirects=False,
                    )
                self.assertEqual(cb.status_code, 307)
                self.assertTrue(token_path.is_file())

                status = self.client.get("/api/integrations/status").json()
                self.assertEqual(status["gmail_mode"], "live")
                self.assertEqual(status["gmail_connected_email"], "real.user@gmail.com")
                self.assertTrue(status["gmail_live_configured"])
                self.assertTrue(status["google_calendar_configured"])

                disc = self.client.post("/api/auth/gmail/disconnect")
                self.assertEqual(disc.status_code, 200)
                self.assertFalse(token_path.is_file())
                self.assertEqual(self.client.get("/api/integrations/status").json()["gmail_mode"], "unconfigured")

    def test_sla_drift_tiers_and_escalated_drafts(self):
        cid = self.client.post(
            "/api/cases",
            json={"title": "Track vendor refund", "category": "refund", "due_at": "2026-11-23"},
        ).json()["case_id"]

        # Tier 0: on_track
        r0 = self.client.get("/api/sla/drift?as_of=2026-11-23")
        self.assertEqual(r0.status_code, 200)
        self.assertEqual(r0.json()["cases"][0]["sla_state"], "on_track")
        self.assertEqual(r0.json()["cases"][0]["escalation_tier"], 0)

        # Tier 1: 2 days overdue (soft_breach)
        r1 = self.client.get("/api/sla/drift?as_of=2026-11-25")
        self.assertEqual(r1.json()["cases"][0]["sla_state"], "soft_breach")
        self.assertEqual(r1.json()["cases"][0]["escalation_tier"], 1)

        # Tier 2: 5 days overdue (escalation_needed)
        r2 = self.client.get("/api/sla/drift?as_of=2026-11-28")
        self.assertEqual(r2.json()["cases"][0]["sla_state"], "escalation_needed")
        self.assertEqual(r2.json()["cases"][0]["escalation_tier"], 2)

        # Tier 3: 10 days overdue (dispute_warning) + record_events + n8n notify
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True}
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp

        with patch.dict(os.environ, {"N8N_WEBHOOK_URL": "https://n8n.example/webhook/sla"}):
            with patch("backend.integrations.n8n_client.httpx.Client", return_value=mock_client):
                r3 = self.client.post(
                    "/api/sla/check",
                    json={"case_id": cid, "as_of": "2026-12-03", "notify_n8n": True},
                )
        self.assertEqual(r3.status_code, 200, r3.text)
        data = r3.json()
        self.assertEqual(data["cases"][0]["sla_state"], "dispute_warning")
        self.assertEqual(data["cases"][0]["escalation_tier"], 3)
        self.assertEqual(data["n8n_triggered_count"], 1)

        # Tier 3 escalated draft remains approval-gated (sent=False)
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            d = self.client.post("/api/cases/draft", json={"case_id": cid, "escalation_tier": 3}).json()
        self.assertIn("FINAL NOTICE", d["body"])
        self.assertFalse(d["sent"])

    def test_gmail_write_create_draft_and_send_message(self):
        draft_resp = MagicMock()
        draft_resp.raise_for_status = MagicMock()
        draft_resp.json.return_value = {"id": "draft-123", "message": {"id": "msg-draft-123"}}

        send_resp = MagicMock()
        send_resp.raise_for_status = MagicMock()
        send_resp.json.return_value = {"id": "msg-sent-456", "threadId": "thr-456"}

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.side_effect = [draft_resp, send_resp]

        with patch.dict(os.environ, {"GMAIL_ACCESS_TOKEN": "test-token"}):
            with patch("backend.mcp_servers.gmail_write.httpx.Client", return_value=mock_client):
                d_res = gmail_write.execute(
                    "create_draft",
                    {"to": "support@example.com", "subject": "Order 1042", "body": "Checking status."},
                )
                s_res = gmail_write.execute(
                    "send_message",
                    {"to": "support@example.com", "subject": "Order 1042", "body": "Checking status."},
                )

        self.assertEqual(d_res["draft_id"], "draft-123")
        self.assertFalse(d_res["sent"])
        self.assertEqual(s_res["message_id"], "msg-sent-456")
        self.assertTrue(s_res["sent"])

    def test_draft_delivery_routes_require_live_gmail_and_record_status(self):
        cid = self.client.post("/api/cases", json={"title": "Track vendor refund", "category": "refund"}).json()["case_id"]
        aid = self.client.post("/api/cases/draft", json={"case_id": cid}).json()["action_id"]

        # Unconfigured mode must block sending
        with patch.dict(
            os.environ,
            {
                "GMAIL_MODE": "",
                "GMAIL_ACCESS_TOKEN": "",
                "GMAIL_REFRESH_TOKEN": "",
                "GMAIL_TOKEN_FILE": "__nonexistent_token__.json",
            },
        ):
            blocked = self.client.post(
                "/api/drafts/send",
                json={"case_id": cid, "action_id": aid, "to": "support@example.com"},
            )
            self.assertEqual(blocked.status_code, 400)

        # Live mode creates draft & sends via gmail_write MCP
        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_ACCESS_TOKEN": "live-tok"}):
            with patch(
                "backend.main.call_mcp",
                side_effect=[
                    {"cases": [{"id": cid, "title": "Track refund"}], "actions": [{"id": aid, "case_id": cid, "body": "Hello"}]},
                    {"message_id": "msg-live-1", "thread_id": "thr-1", "to": "support@example.com", "subject": "Follow-up", "sent": True},
                    {"status": "sent", "sent": True, "case_status": "waiting"},
                ],
            ):
                sent = self.client.post(
                    "/api/drafts/send",
                    json={"case_id": cid, "action_id": aid, "to": "support@example.com"},
                )
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertTrue(sent.json()["sent"])
        self.assertEqual(sent.json()["message_id"], "msg-live-1")

    def test_email_meaning_prevents_premature_confirm_receipt(self):
        cid = self.client.post(
            "/api/cases",
            json={"title": "Track Order #4821 refund", "category": "refund"},
        ).json()["case_id"]

        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_ACCESS_TOKEN": "tok", "GEMINI_API_KEY": ""}):
            # Delayed email must NOT show awaiting_user_confirmation
            with patch(
                "backend.main.call_mcp",
                side_effect=[
                    {"cases": [{"id": cid, "title": "Track Order #4821", "source_ref": "orig-1", "evidence": []}]},
                    {"email": {"id": "m-delay", "subject": "Update on Order #4821", "snippet": "Your refund is delayed and still under review.", "body": ""}},
                    {"status": "waiting", "intent": "delayed_or_pending", "summary": "Merchant reports a delay or ongoing review; refund not issued yet.", "message": "Email update (delayed or pending): Merchant reports a delay or ongoing review; refund not issued yet."},
                ],
            ):
                r_delay = self.client.post("/api/cases/check", json={"case_id": cid})
                self.assertEqual(r_delay.status_code, 200, r_delay.text)
                self.assertEqual(r_delay.json()["status"], "waiting")
                self.assertEqual(r_delay.json()["intent"], "delayed_or_pending")

            # Denied email must NOT show awaiting_user_confirmation
            from backend.mcp_bridge import call_mcp as real_call_mcp

            def real_check_router(server, tool, args=None):
                if server == "gmail_read":
                    return {"email": {"id": "m-deny", "subject": "Refund Request Denied", "snippet": "Your refund request was rejected.", "body": "We cannot issue a refund."}}
                return real_call_mcp(server, tool, args)

            with patch("backend.main.call_mcp", side_effect=real_check_router):
                r_deny = self.client.post("/api/cases/check", json={"case_id": cid})
                self.assertEqual(r_deny.status_code, 200, r_deny.text)
                self.assertEqual(r_deny.json()["status"], "waiting")
                self.assertEqual(r_deny.json()["intent"], "refund_denied")

    def test_openai_compat_qwen_email_analyzer_draft_and_mcp_sync(self) -> None:
        from backend.integrations.email_analyzer import (
            analyze_email_meaning,
            generate_followup_draft,
            interpret_mcp_payload,
        )

        class FakeResp:
            def __init__(self, status_code: int, payload: dict) -> None:
                self.status_code = status_code
                self._payload = payload

            def json(self) -> dict:
                return self._payload

        calls: list[dict] = []

        class FakeHttpxClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                pass

            def post(self, url, headers=None, json=None, **kwargs):
                calls.append({"url": url, "headers": headers, "json": json})
                # Simulate a local server rejecting response_format once, then succeeding
                if json and "response_format" in json and len(calls) == 1:
                    return FakeResp(400, {"error": "response_format unsupported"})
                prompt_text = json["messages"][0]["content"]
                if "universal MCP data interpreter" in prompt_text:
                    content = '```json\n{"items": [{"source_ref": "ord-9", "title": "Order #991", "category": "refund", "merchant": "Acme", "order_id": "991", "amount": 500, "due_at": null, "intent": "refund_issued", "summary": "Refund issued."}]}\n```'
                elif "follow-up email body" in prompt_text:
                    content = "Hello Acme Support, please confirm the status of refund for order #991."
                else:
                    content = '```json\n{"intent": "delayed_or_pending", "summary": "Refund is delayed by 3 business days."}\n```'
                return FakeResp(200, {"choices": [{"message": {"content": content}}]})

        env_patch = {
            "LLM_PROVIDER": "openai_compat",
            "LLM_BASE_URL": "http://localhost:11434/v1",
            "LLM_MODEL": "qwen2.5:7b-instruct",
            "LLM_API_KEY": "",
            "GEMINI_API_KEY": "",
        }
        with patch.dict(os.environ, env_patch), patch("backend.integrations.email_analyzer.httpx.Client", FakeHttpxClient):
            meaning = analyze_email_meaning("Refund update", "Your refund is delayed by 3 days.")
            self.assertEqual(meaning["intent"], "delayed_or_pending")
            self.assertEqual(meaning["analyzer"], "openai_compat:qwen2.5:7b-instruct")

            draft_body = generate_followup_draft({"title": "Acme refund", "order_id": "991", "amount": 500}, escalation_tier=1)
            self.assertIn("order #991", draft_body or "")

            interpreted = interpret_mcp_payload("custom", "list_items", {"items": [{"id": "ord-9"}]})
            self.assertEqual(interpreted["interpreter"], "openai_compat:qwen2.5:7b-instruct")
            self.assertEqual(interpreted["items"][0]["order_id"], "991")


if __name__ == "__main__":
    unittest.main()
