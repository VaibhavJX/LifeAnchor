"""Authentication and route authorization against isolated PostgreSQL."""

import os
import unittest
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import UUID, uuid4

from auth_test_support import bearer, delete_account, new_account

import jwt
from fastapi.testclient import TestClient

from backend.db import User, get_session_factory, transaction
from backend.main import app
from backend.mcp_bridge import call_mcp


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.credentials, self.account = new_account(self.client)
        self.addCleanup(self.client.close)
        self.addCleanup(delete_account, self.account)
        self.auth = bearer(self.account)

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["code"], code)
        self.assertEqual(response.json()["error"]["request_id"], response.headers["x-request-id"])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def make_case(self, headers=None, *, fixture=False):
        response = self.client.post(
            "/api/demo/discover" if fixture else "/api/cases",
            json={} if fixture else {"title": "Private test responsibility"},
            headers=headers or self.auth,
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["case_id"]

    def test_register_and_login_with_argon2id(self):
        self.assertEqual(set(self.account), {"user", "access_token", "expires_in", "token_type"})
        self.assertEqual(self.account["token_type"], "bearer")
        self.assertEqual(self.account["expires_in"], 900)
        user_id = UUID(self.account["user"]["id"])
        with get_session_factory()() as session:
            password_hash = session.get(User, user_id).password_hash
        self.assertTrue(password_hash.startswith("$argon2id$"))
        self.assertNotIn(self.credentials["password"], password_hash)

        credentials = {**self.credentials, "email": self.credentials["email"].upper()}
        response = self.client.post("/api/auth/login", json=credentials)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user"]["id"], str(user_id))
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assert_error(self.client.post("/api/auth/register", json=credentials), 409, "registration_conflict")

    def test_invalid_login_and_validation_hide_submitted_data(self):
        marker = token_urlsafe(24)
        wrong = self.client.post("/api/auth/login", json={**self.credentials, "password": marker})
        unknown = self.client.post("/api/auth/login", json={"email": "missing@example.com", "password": marker})
        for response in (wrong, unknown):
            self.assert_error(response, 401, "invalid_credentials")
            self.assertNotIn(marker, response.text)
        self.assertEqual(wrong.json()["error"]["message"], unknown.json()["error"]["message"])

        invalid = self.client.post("/api/auth/register", json={**self.credentials, "password": marker * 16})
        self.assert_error(invalid, 422, "invalid_request")
        self.assertNotIn(marker, invalid.text)

    def test_protected_routes_require_bearer(self):
        routes = [
            ("GET", "/api/state", None), ("GET", "/api/cases", None),
            ("GET", "/api/cases/unknown", None), ("POST", "/api/cases", {"title": "Private case"}),
            ("POST", "/api/demo/discover", {}),
            ("POST", "/api/demo/check", {"case_id": "unknown", "scenario": "none"}),
            ("POST", "/api/demo/draft", {"case_id": "unknown"}),
            ("POST", "/api/demo/review", {"case_id": "unknown", "action_id": "unknown", "decision": "approve"}),
            ("POST", "/api/demo/verify", {"case_id": "unknown"}), ("POST", "/api/demo/reset", {}),
        ]
        for method, path, payload in routes:
            with self.subTest(path=path, method=method):
                response = self.client.request(method, path, json=payload)
                self.assert_error(response, 401, "invalid_credentials")
                self.assertEqual(response.headers["www-authenticate"], "Bearer")

    def test_jwt_signature_expiry_claims_and_disabled_user(self):
        now = datetime.now(timezone.utc)
        claims = {
            "sub": self.account["user"]["id"], "iat": now, "exp": now + timedelta(minutes=1),
            "iss": os.environ["JWT_ISSUER"], "aud": os.environ["JWT_AUDIENCE"], "token_use": "access",
        }
        key = os.environ["JWT_SECRET"]
        expired = {**claims, "iat": now - timedelta(minutes=2), "exp": now - timedelta(minutes=1)}
        ordinary_cases = (
            (claims, token_urlsafe(48)),
            (expired, key),
            ({**claims, "iss": "invalid"}, key),
            ({**claims, "aud": "invalid"}, key),
            ({**claims, "exp": "invalid"}, key),
            ({k: v for k, v in claims.items() if k != "exp"}, key),
        )
        for payload, signing_key in ordinary_cases:
            token = jwt.encode(payload, signing_key, algorithm="HS256")
            response = self.client.get("/api/state", headers={"Authorization": "Bearer " + token})
            self.assert_error(response, 401, "invalid_credentials")

        with transaction() as session:
            session.get(User, UUID(self.account["user"]["id"])).is_active = False
        self.assert_error(self.client.get("/api/state", headers=self.auth), 401, "invalid_credentials")

    def test_ownership_covers_cases_evidence_approvals_traces_and_reset(self):
        _, other = new_account(self.client)
        self.addCleanup(delete_account, other)
        other_auth = bearer(other)
        first = self.make_case(fixture=True)
        own_manual = self.make_case()
        second = self.make_case(other_auth, fixture=True)
        evidence = self.client.post("/api/demo/check", headers=self.auth,
                                    json={"case_id": first, "scenario": "matching_issued"})
        self.assertEqual(evidence.status_code, 200)
        approval = self.client.post("/api/demo/draft", headers=self.auth, json={"case_id": first})
        self.assertEqual(approval.status_code, 200)
        approval_id = approval.json()["action_id"]

        self.assert_error(self.client.get(f"/api/cases/{first}", headers=other_auth), 403, "forbidden")
        self.assert_error(self.client.get("/api/cases/unknown", headers=other_auth), 404, "not_found")
        with patch("backend.main.call_mcp", wraps=call_mcp) as tool:
            response = self.client.post("/api/demo/check", headers=other_auth,
                                        json={"case_id": first, "scenario": "matching_issued"})
            self.assert_error(response, 403, "forbidden")
            self.assertEqual([(call.args[0], call.args[1]) for call in tool.call_args_list],
                             [("lifeledger", "get_case")])
        for route, payload in (
            ("draft", {"case_id": first}),
            ("verify", {"case_id": first}),
            ("review", {"case_id": first, "action_id": approval_id, "decision": "approve"}),
            ("review", {"case_id": second, "action_id": approval_id, "decision": "approve"}),
        ):
            response = self.client.post(f"/api/demo/{route}", headers=other_auth, json=payload)
            self.assert_error(response, 403, "forbidden")

        detail = self.client.get(f"/api/cases/{first}", headers=self.auth)
        self.assertTrue(detail.json()["case"]["evidence"])
        state = self.client.get("/api/state", headers=other_auth).json()
        self.assertEqual([case["id"] for case in state["cases"]], [second])
        self.assertEqual(state["actions"], [])
        self.assertTrue(any(log["server"] == "gmail_demo" for log in state["trace"]))
        self.assertFalse(any(log["tool"] == "record_followup_check" for log in state["trace"]))

        self.assertEqual(self.client.post("/api/demo/reset", headers=self.auth).status_code, 200)
        self.assertEqual(self.client.get(f"/api/cases/{second}", headers=other_auth).status_code, 200)
        self.assertEqual(self.client.get(f"/api/cases/{own_manual}", headers=self.auth).status_code, 200)
        self.assert_error(self.client.get(f"/api/cases/{first}", headers=self.auth), 404, "not_found")

    def test_request_identity_cannot_override_bearer(self):
        identity = {"user_id": self.account["user"]["id"]}
        for route, payload in (
            ("/api/cases", {"title": "Injected owner"}),
            ("/api/demo/discover", {}),
            ("/api/demo/reset", {}),
        ):
            response = self.client.post(route, headers=self.auth, json={**payload, **identity})
            self.assert_error(response, 422, "invalid_request")

    def test_service_credentials_and_user_jwts_are_separate(self):
        url = "/api/internal/followups/run"
        payload = {"request_id": f"test-run-{uuid4().hex}"}
        service_token = os.environ["INTERNAL_SERVICE_TOKEN"]
        for headers in ({}, self.auth, {"X-Service-Token": self.account["access_token"]}):
            self.assert_error(self.client.post(url, headers=headers, json=payload), 401, "invalid_service_token")
        response = self.client.post(url, headers={"X-Service-Token": service_token}, json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["jobs"], [])
        response = self.client.get("/api/cases", headers={"Authorization": "Bearer " + service_token})
        self.assert_error(response, 401, "invalid_credentials")
        with patch.dict(os.environ, {"INTERNAL_SERVICE_TOKEN": self.account["access_token"]}):
            self.assert_error(self.client.get("/api/cases", headers=self.auth), 401, "invalid_credentials")

    def test_unexpected_errors_hide_internal_details(self):
        marker = token_urlsafe(24)
        with patch("backend.main.call_mcp", side_effect=RuntimeError(marker)):
            response = self.client.get("/api/cases", headers=self.auth)
        self.assert_error(response, 500, "internal_error")
        self.assertNotIn(marker, response.text)

    def test_live_gmail_guard_never_invokes_a_provider(self):
        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_MAILBOX_OWNER_ID": str(UUID(int=1))}), \
                patch("backend.main.call_mcp") as tool:
            response = self.client.post("/api/demo/discover", headers=self.auth, json={})
            self.assert_error(response, 403, "forbidden")
            tool.assert_not_called()
        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_MAILBOX_OWNER_ID": self.account["user"]["id"]}), \
                patch("backend.main.call_mcp") as tool:
            response = self.client.post("/api/demo/discover", headers=self.auth, json={})
            self.assert_error(response, 503, "gmail_unavailable")
            tool.assert_not_called()

    def test_restricted_cors_and_public_health(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(set(health.json()), {"ok", "gmail_simulated"})
        headers = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Authorization"}
        cors = self.client.options("/api/cases", headers={**headers, "Origin": "https://frontend.example.com"})
        self.assertEqual(cors.status_code, 200)
        self.assertEqual(cors.headers["access-control-allow-origin"], "https://frontend.example.com")
        denied = self.client.options("/api/cases", headers={**headers, "Origin": "https://untrusted.example.com"})
        self.assertEqual(denied.status_code, 400)
        self.assertNotIn("access-control-allow-origin", denied.headers)
