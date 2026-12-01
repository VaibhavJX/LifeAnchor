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
from backend.mcp_servers import gmail_read


class IntegrationsAndGmailReadTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.client.post("/api/demo/reset")
        TRACE.clear()

    def tearDown(self):
        self.client.post("/api/demo/reset")

    def test_integrations_status_defaults_disabled(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GMAIL_MODE", None)
            os.environ.pop("ELEVENLABS_API_KEY", None)
            os.environ.pop("N8N_WEBHOOK_URL", None)
            r = self.client.get("/api/integrations/status")
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertEqual(data["gmail_mode"], "fixture")
            self.assertFalse(data["elevenlabs_enabled"])
            self.assertFalse(data["n8n_enabled"])

    def test_gmail_search_fixture_fallback(self):
        r = self.client.post("/api/gmail/search", json={"query": "order 1042", "max_results": 5})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["simulated"])
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["messages"][0]["order_id"], "1042")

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
                self.assertEqual(qs["scope"][0], "https://www.googleapis.com/auth/gmail.readonly")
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

                disc = self.client.post("/api/auth/gmail/disconnect")
                self.assertEqual(disc.status_code, 200)
                self.assertFalse(token_path.is_file())
                self.assertEqual(self.client.get("/api/integrations/status").json()["gmail_mode"], "fixture")


if __name__ == "__main__":
    unittest.main()
