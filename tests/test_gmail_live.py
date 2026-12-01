"""Mocked unit tests for the live read-only Gmail adapter and `gmail` MCP server."""

from __future__ import annotations

import base64
import os
import unittest
from unittest.mock import patch

import httpx

from backend.gmail_contract import (
    GMAIL_ACTOR_META_KEY,
    GMAIL_READONLY_SCOPE,
    GetMessageResult,
    GetThreadResult,
    LiveGmailUnavailableError,
    SearchMessagesResult,
)
from backend.mcp_bridge import MCPToolError, call_mcp
from backend.mcp_servers import gmail as gmail_server
from backend.mcp_servers.gmail_fixtures import (
    fixture_get_message,
    fixture_get_thread,
    fixture_search_messages,
)
from backend.mcp_servers.gmail_live import (
    GmailAuthError,
    GmailPermissionError,
    GmailProviderError,
    GmailRateLimitError,
    LiveGmailClient,
    LiveGmailConfig,
    has_live_gmail_config,
)

OWNER_UUID = "11111111-2222-3333-4444-555555555555"
OTHER_UUID = "99999999-8888-7777-6666-555555555555"


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _mock_env(**overrides: str) -> dict[str, str]:
    base = {
        "GMAIL_CLIENT_ID": "mock-client-id",
        "GMAIL_CLIENT_SECRET": "mock-client-secret-value",
        "GMAIL_REFRESH_TOKEN": "mock-refresh-token-value",
        "GMAIL_MAILBOX_OWNER_ID": OWNER_UUID,
        "LIFEANCHOR_GMAIL_TEST_MAILBOX": "test-mailbox@example.test",
    }
    base.update(overrides)
    return base


def _oauth_or_tokeninfo(request: httpx.Request, *, scope: str | None = GMAIL_READONLY_SCOPE) -> httpx.Response | None:
    if request.url.host != "oauth2.googleapis.com":
        return None
    if request.url.path.endswith("/tokeninfo"):
        payload = {"scope": scope} if scope is not None else {}
        return httpx.Response(200, json=payload)
    return httpx.Response(
        200,
        json={
            "access_token": "mock-access",
            "expires_in": 3600,
            "scope": GMAIL_READONLY_SCOPE,
            "token_type": "Bearer",
        },
    )


def _sample_raw_message(
    *,
    msg_id: str = "live-msg-1",
    thread_id: str = "live-thr-1",
    sender: str = "returns@example-store.test",
    subject: str = "Return accepted — Order #1042",
    internal_ms: str = "1763287200000",
    body_text: str = "Refund expected by 23 Nov for order #1042.",
    html_only: bool = False,
    with_attachment: bool = False,
) -> dict:
    parts = []
    if html_only:
        parts.append(
            {
                "mimeType": "text/html",
                "body": {"data": _b64(f"<p>{body_text}</p>")},
            }
        )
    else:
        parts.append(
            {
                "mimeType": "text/plain",
                "body": {"data": _b64(body_text)},
            }
        )
    if with_attachment:
        parts.append(
            {
                "filename": "receipt.pdf",
                "mimeType": "application/pdf",
                "body": {"attachmentId": "att-1", "size": 1234},
            }
        )

    return {
        "id": msg_id,
        "threadId": thread_id,
        "labelIds": ["INBOX"],
        "snippet": body_text[:60],
        "internalDate": internal_ms,
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": "test-mailbox@example.test"},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": "Sun, 16 Nov 2025 10:00:00 +0000"},
            ],
            "parts": parts,
        },
    }


class LiveGmailConfigAndSafeguardTests(unittest.TestCase):
    def test_missing_owner_binding_mailbox_or_oauth_vars_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(has_live_gmail_config())
            with self.assertRaises(LiveGmailUnavailableError) as ctx:
                LiveGmailConfig.from_env()
            self.assertIn("GMAIL_MAILBOX_OWNER_ID", str(ctx.exception))
            self.assertIn("LIFEANCHOR_GMAIL_TEST_MAILBOX", str(ctx.exception))

        for required_key in ("GMAIL_MAILBOX_OWNER_ID", "LIFEANCHOR_GMAIL_TEST_MAILBOX"):
            with self.subTest(missing=required_key):
                partial = _mock_env()
                partial.pop(required_key)
                with patch.dict(os.environ, partial, clear=True):
                    self.assertFalse(has_live_gmail_config())
                    with self.assertRaises(LiveGmailUnavailableError) as ctx:
                        LiveGmailConfig.from_env()
                    self.assertIn(required_key, str(ctx.exception))

    def test_missing_or_mismatched_actor_uuid_fails_closed_before_http_calls(self):
        called_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_urls.append(str(request.url))
            return httpx.Response(500)

        with patch.dict(os.environ, _mock_env(), clear=True):
            for bad_actor in (None, "", "   ", OTHER_UUID):
                with self.subTest(actor_id=bad_actor):
                    client = LiveGmailClient(
                        LiveGmailConfig.from_env(),
                        actor_id=bad_actor,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                    )
                    with self.assertRaises(GmailPermissionError):
                        client.search_messages("order 1042")
        self.assertEqual(called_urls, [])

    def test_mailbox_profile_email_mismatch_is_rejected(self):
        def handler(request: httpx.Request) -> httpx.Response:
            oauth_resp = _oauth_or_tokeninfo(request)
            if oauth_resp is not None:
                return oauth_resp
            if request.url.path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": "wrong-person@example.test"})
            raise AssertionError(f"Unexpected path: {request.url}")

        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
            with self.assertRaises(GmailPermissionError) as ctx:
                client.search_messages("order 1042")
            self.assertIn("LIFEANCHOR_GMAIL_TEST_MAILBOX", str(ctx.exception))


class LiveGmailOAuthScopeAndErrorTests(unittest.TestCase):
    def test_oauth_refresh_and_separate_tokeninfo_verify_readonly_scope(self):
        captured: dict[str, str] = {}
        seen_paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_paths.append(f"{request.url.host}{request.url.path}")
            if request.url.host == "oauth2.googleapis.com":
                if request.url.path.endswith("/tokeninfo"):
                    return httpx.Response(200, json={"scope": GMAIL_READONLY_SCOPE})
                captured["body"] = request.content.decode("utf-8")
                # Even if /token omits "scope", /tokeninfo must verify it independently
                return httpx.Response(
                    200,
                    json={"access_token": "mock-access-token", "expires_in": 3600, "token_type": "Bearer"},
                )
            if request.url.path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
            if request.url.path.endswith("/messages"):
                return httpx.Response(200, json={"resultSizeEstimate": 0})
            raise AssertionError(f"Unexpected request: {request.url}")

        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
            res = client.search_messages("order 1042")

        self.assertIn("grant_type=refresh_token", captured["body"])
        self.assertIn("client_id=mock-client-id", captured["body"])
        self.assertEqual(
            seen_paths,
            [
                "oauth2.googleapis.com/token",
                "oauth2.googleapis.com/tokeninfo",
                "gmail.googleapis.com/gmail/v1/users/me/profile",
                "gmail.googleapis.com/gmail/v1/users/me/messages",
            ],
        )
        self.assertEqual(res["messages"], [])
        self.assertEqual(res["source_mode"], "live")
        self.assertFalse(res["simulated"])

    def test_tokeninfo_missing_or_broad_scope_fails_closed(self):
        bad_scopes = [
            None,
            "",
            "openid email",
            f"{GMAIL_READONLY_SCOPE} https://www.googleapis.com/auth/gmail.send",
            f"{GMAIL_READONLY_SCOPE} https://www.googleapis.com/auth/gmail.modify",
            "https://mail.google.com/",
        ]
        for bad_scope in bad_scopes:
            with self.subTest(scope=bad_scope):
                def handler(request: httpx.Request, s=bad_scope) -> httpx.Response:
                    if request.url.host == "oauth2.googleapis.com":
                        if request.url.path.endswith("/tokeninfo"):
                            return httpx.Response(200, json={"scope": s} if s is not None else {})
                        return httpx.Response(200, json={"access_token": "mock-access"})
                    raise AssertionError(f"Profile/Gmail must not be called on failed scope: {request.url}")

                with patch.dict(os.environ, _mock_env(), clear=True):
                    client = LiveGmailClient(
                        LiveGmailConfig.from_env(),
                        actor_id=OWNER_UUID,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                    )
                    with self.assertRaises(GmailPermissionError):
                        client.search_messages("order 1042")

    def test_tokeninfo_http_errors_fail_closed(self):
        for status_code, expected_exc in (
            (400, GmailAuthError),
            (401, GmailAuthError),
            (403, GmailPermissionError),
            (429, GmailRateLimitError),
            (500, GmailProviderError),
        ):
            with self.subTest(status=status_code):
                def handler(request: httpx.Request, sc=status_code) -> httpx.Response:
                    if request.url.path.endswith("/tokeninfo"):
                        return httpx.Response(sc, json={"error": "rejected"})
                    return httpx.Response(200, json={"access_token": "mock-access"})

                with patch.dict(os.environ, _mock_env(), clear=True):
                    client = LiveGmailClient(
                        LiveGmailConfig.from_env(),
                        actor_id=OWNER_UUID,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                    )
                    with self.assertRaises(expected_exc):
                        client.search_messages("order 1042")

    def test_oauth_auth_failure_does_not_leak_secrets(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "invalid_grant"})

        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
            with self.assertRaises(GmailAuthError) as ctx:
                client.get_message("live-msg-1")
            self.assertNotIn("mock-client-secret-value", str(ctx.exception))
            self.assertNotIn("mock-refresh-token-value", str(ctx.exception))

    def test_provider_http_errors_auth_permission_ratelimit_timeout(self):
        cases = [
            (401, {"error": {"message": "Invalid Credentials"}}, GmailAuthError),
            (
                403,
                {"error": {"errors": [{"reason": "insufficientPermissions"}]}},
                GmailPermissionError,
            ),
            (
                403,
                {"error": {"errors": [{"reason": "rateLimitExceeded"}]}},
                GmailRateLimitError,
            ),
            (429, {"error": {"message": "Too Many Requests"}}, GmailRateLimitError),
            (502, {"error": {"message": "Bad Gateway"}}, GmailProviderError),
        ]

        for status_code, body, expected_exc in cases:
            with self.subTest(status=status_code, expected=expected_exc.__name__):
                def handler(request: httpx.Request, sc=status_code, payload=body) -> httpx.Response:
                    oauth_resp = _oauth_or_tokeninfo(request)
                    if oauth_resp is not None:
                        return oauth_resp
                    if request.url.path.endswith("/profile"):
                        return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
                    return httpx.Response(sc, json=payload)

                with patch.dict(os.environ, _mock_env(), clear=True):
                    client = LiveGmailClient(
                        LiveGmailConfig.from_env(),
                        actor_id=OWNER_UUID,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                    )
                    with self.assertRaises(expected_exc):
                        client.search_messages("refund")

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(timeout_handler)),
            )
            with self.assertRaises(GmailProviderError):
                client.search_messages("refund")


class LiveGmailMessagesThreadsAndMalformedTests(unittest.TestCase):
    def test_search_message_and_thread_shapes_match_fixture_contract(self):
        msg1 = _sample_raw_message(
            msg_id="live-msg-1",
            thread_id="live-thr-1",
            internal_ms="1763287200000",
            body_text="Return accepted for order #1042.",
            with_attachment=True,
        )
        msg2 = _sample_raw_message(
            msg_id="live-msg-2",
            thread_id="live-thr-1",
            sender="billing@example-store.test",
            subject="Refund issued — Order #1042",
            internal_ms="1763649000000",
            body_text="Refund issued for order #1042.",
            html_only=True,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            oauth_resp = _oauth_or_tokeninfo(request)
            if oauth_resp is not None:
                return oauth_resp
            path = request.url.path
            if path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
            if path.endswith("/messages"):
                return httpx.Response(
                    200,
                    json={
                        "messages": [{"id": "live-msg-1"}, {"id": "live-msg-2"}],
                        "resultSizeEstimate": 2,
                        "nextPageToken": "tok-2",
                    },
                )
            if path.endswith("/messages/live-msg-1"):
                return httpx.Response(200, json=msg1)
            if path.endswith("/messages/live-msg-2"):
                return httpx.Response(200, json=msg2)
            if path.endswith("/messages/missing-id"):
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            if path.endswith("/threads/live-thr-1"):
                return httpx.Response(200, json={"id": "live-thr-1", "messages": [msg2, msg1]})
            if path.endswith("/threads/missing-thr"):
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            raise AssertionError(f"Unexpected path: {path}")

        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            )
            live_search = client.search_messages("order 1042", max_results=2)
            live_msg = client.get_message("live-msg-1")
            missing_msg = client.get_message("missing-id")
            live_thread = client.get_thread("live-thr-1")
            missing_thread = client.get_thread("missing-thr")

        parsed_search = SearchMessagesResult.model_validate(live_search)
        self.assertEqual(parsed_search.source_mode, "live")
        self.assertFalse(parsed_search.simulated)
        self.assertEqual(parsed_search.next_page_token, "tok-2")
        self.assertTrue(parsed_search.messages[0].has_attachments)
        self.assertEqual(parsed_search.messages[0].attachments[0].filename, "receipt.pdf")
        self.assertEqual(parsed_search.messages[1].body_text, "Refund issued for order #1042.")

        fix_search = fixture_search_messages("order 1042", max_results=2)
        self.assertEqual(set(live_search.keys()), set(fix_search.keys()))
        self.assertEqual(set(live_search["messages"][0].keys()), set(fix_search["messages"][0].keys()))

        parsed_msg = GetMessageResult.model_validate(live_msg)
        self.assertTrue(parsed_msg.found)
        fix_msg = fixture_get_message("mail-return-1042")
        self.assertEqual(set(live_msg.keys()), set(fix_msg.keys()))
        self.assertEqual(set(live_msg["message"].keys()), set(fix_msg["message"].keys()))

        self.assertFalse(GetMessageResult.model_validate(missing_msg).found)

        parsed_thread = GetThreadResult.model_validate(live_thread)
        self.assertTrue(parsed_thread.found)
        self.assertEqual([m.id for m in parsed_thread.thread.messages], ["live-msg-1", "live-msg-2"])
        fix_thread = fixture_get_thread("thread-1042")
        self.assertEqual(set(live_thread.keys()), set(fix_thread.keys()))
        self.assertEqual(set(live_thread["thread"].keys()), set(fix_thread["thread"].keys()))

        self.assertFalse(GetThreadResult.model_validate(missing_thread).found)

    def test_malformed_or_missing_provider_payloads_raise_provider_error(self):
        malformed_cases = [
            ("missing_profile_email", "/profile", {"messagesTotal": 1}),
            ("messages_not_a_list", "/messages", {"messages": "bad"}),
            ("message_item_missing_id", "/messages", {"messages": [{"threadId": "t1"}]}),
            ("msg_missing_thread_id", "/messages/live-msg-1", {"id": "live-msg-1"}),
            ("thread_missing_messages", "/threads/live-thr-1", {"id": "live-thr-1"}),
        ]
        for label, bad_path, bad_payload in malformed_cases:
            with self.subTest(case=label):
                def handler(request: httpx.Request, target=bad_path, payload=bad_payload) -> httpx.Response:
                    oauth_resp = _oauth_or_tokeninfo(request)
                    if oauth_resp is not None:
                        return oauth_resp
                    if request.url.path.endswith(target):
                        return httpx.Response(200, json=payload)
                    if request.url.path.endswith("/profile"):
                        return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
                    if request.url.path.endswith("/messages"):
                        return httpx.Response(200, json={"messages": [{"id": "live-msg-1"}]})
                    raise AssertionError(f"Unexpected path: {request.url.path}")

                with patch.dict(os.environ, _mock_env(), clear=True):
                    client = LiveGmailClient(
                        LiveGmailConfig.from_env(),
                        actor_id=OWNER_UUID,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                    )
                    with self.assertRaises(GmailProviderError):
                        if bad_path == "/threads/live-thr-1":
                            client.get_thread("live-thr-1")
                        elif bad_path == "/messages/live-msg-1":
                            client.get_message("live-msg-1")
                        else:
                            client.search_messages("order")

    def test_resource_id_path_traversal_is_rejected(self):
        with patch.dict(os.environ, _mock_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500))),
            )
            with self.assertRaises(ValueError):
                client.get_message("../profile")
            with self.assertRaises(ValueError):
                client.get_thread("thr/123")


class GmailServerModeIntegrationTests(unittest.TestCase):
    def test_gmail_server_uses_fixture_in_demo_and_auto_fallback_and_fails_closed_in_live(self):
        with patch.dict(os.environ, {"GMAIL_MODE": "demo"}):
            res = call_mcp("gmail", "search_messages", {"query": "order 1042"})
            self.assertEqual(res["source_mode"], "fixture")
            self.assertTrue(res["simulated"])
            self.assertEqual(res["result_size_estimate"], 4)

        with patch.dict(os.environ, {"LIFEANCHOR_GMAIL_MODE": "auto"}):
            res = call_mcp("gmail", "get_message", {"message_id": "mail-return-1042"})
            self.assertEqual(res["source_mode"], "fixture")
            self.assertTrue(res["simulated"])

        with patch.dict(os.environ, {"LIFEANCHOR_GMAIL_MODE": "live"}):
            with self.assertRaises(MCPToolError) as ctx:
                call_mcp("gmail", "search_messages", {"query": "order 1042"})
            self.assertIn("Live Gmail mode is unavailable", str(ctx.exception))

    def test_gmail_server_live_mode_requires_matching_actor_uuid_over_mcp_subprocess(self):
        with patch.dict(os.environ, _mock_env(LIFEANCHOR_GMAIL_MODE="live"), clear=False):
            # Missing actor_id fails closed
            with self.assertRaises(MCPToolError) as missing_ctx:
                call_mcp("gmail", "search_messages", {"query": "order 1042"})
            self.assertIn("lifeanchor/actor_id", str(missing_ctx.exception))

            # Mismatched actor_id fails closed
            with self.assertRaises(MCPToolError) as bad_ctx:
                call_mcp("gmail", "search_messages", {"query": "order 1042"}, actor_id=OTHER_UUID)
            self.assertIn("GMAIL_MAILBOX_OWNER_ID", str(bad_ctx.exception))

    def test_gmail_server_execute_dispatches_to_live_client_with_actor_meta_and_aliases(self):
        fake_live_response = {
            "query": "order 1042",
            "messages": [],
            "result_size_estimate": 0,
            "next_page_token": None,
            "source_mode": "live",
            "simulated": False,
        }
        with patch.dict(os.environ, _mock_env(LIFEANCHOR_GMAIL_MODE="live"), clear=True):
            with patch.object(
                gmail_server.LiveGmailClient,
                "search_messages",
                return_value=fake_live_response,
            ) as mock_search:
                out = gmail_server.execute(
                    "search_emails",
                    {"q": "order 1042", "limit": 5},
                    meta={GMAIL_ACTOR_META_KEY: OWNER_UUID},
                )

        mock_search.assert_called_once_with(
            query="order 1042",
            max_results=5,
            page_token=None,
            include_spam_trash=False,
        )
        self.assertEqual(out["source_mode"], "live")
        self.assertFalse(out["simulated"])


if __name__ == "__main__":
    unittest.main()
