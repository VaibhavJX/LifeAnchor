"""Phase 4+ QA verification tests for Gmail MCP parity, read-only guards, aliases, and bounds."""

from __future__ import annotations

import base64
import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from backend.gmail_contract import (
    CANONICAL_GMAIL_TOOLS,
    DEFAULT_SEARCH_RESULTS,
    GMAIL_READONLY_SCOPE,
    GMAIL_TOOL_ALIASES,
    MAX_SEARCH_RESULTS,
    GeminiEmailEnvelope,
    GetMessageResult,
    GetThreadResult,
    NormalizedEmail,
    SearchMessagesResult,
    adapt_gmail_result_for_gemini,
    extract_sender_domain,
    to_gemini_email_envelope,
    to_gemini_source_mode,
)
from backend.mcp_bridge import (
    MCPReadOnlyViolationError,
    MCPToolError,
    call_mcp,
    list_mcp_tools,
)
from backend.mcp_servers.gmail_live import LiveGmailClient, LiveGmailConfig

OWNER_UUID = "11111111-2222-3333-4444-555555555555"


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _mock_live_env() -> dict[str, str]:
    return {
        "GMAIL_CLIENT_ID": "mock-client-id",
        "GMAIL_CLIENT_SECRET": "mock-client-secret",
        "GMAIL_REFRESH_TOKEN": "mock-refresh-token",
        "GMAIL_MAILBOX_OWNER_ID": OWNER_UUID,
        "LIFEANCHOR_GMAIL_TEST_MAILBOX": "test-mailbox@example.test",
    }


def _mock_gmail_transport() -> httpx.MockTransport:
    raw_msg = {
        "id": "qa-msg-1",
        "threadId": "qa-thr-1",
        "labelIds": ["INBOX"],
        "snippet": "Refund expected by 23 Nov for order #1042.",
        "internalDate": "1763287200000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "returns@example-store.test"},
                {"name": "To", "value": "test-mailbox@example.test"},
                {"name": "Subject", "value": "Return accepted — Order #1042"},
            ],
            "body": {"data": _b64("Refund expected by 23 Nov for order #1042.")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            if request.url.path.endswith("/tokeninfo"):
                return httpx.Response(200, json={"scope": GMAIL_READONLY_SCOPE})
            return httpx.Response(
                200,
                json={"access_token": "mock-access", "scope": GMAIL_READONLY_SCOPE},
            )
        path = request.url.path
        if path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
        if path.endswith("/messages"):
            return httpx.Response(
                200,
                json={"messages": [{"id": "qa-msg-1"}], "resultSizeEstimate": 1},
            )
        if path.endswith("/messages/qa-msg-1"):
            return httpx.Response(200, json=raw_msg)
        if path.endswith("/threads/qa-thr-1"):
            return httpx.Response(200, json={"id": "qa-thr-1", "messages": [raw_msg]})
        return httpx.Response(404, json={"error": {"message": "Not found"}})

    return httpx.MockTransport(handler)


class GmailQAToolAndSchemaParityTests(unittest.TestCase):
    def test_live_and_demo_servers_expose_identical_canonical_and_alias_schemas(self):
        live_tools = {t["name"]: t for t in list_mcp_tools("gmail")}
        demo_tools = {t["name"]: t for t in list_mcp_tools("gmail_demo")}

        expected_shared = set(CANONICAL_GMAIL_TOOLS) | set(GMAIL_TOOL_ALIASES.keys())
        self.assertEqual(set(live_tools.keys()), expected_shared)
        for tool_name in expected_shared:
            self.assertIn(tool_name, demo_tools)
            self.assertEqual(live_tools[tool_name]["inputSchema"], demo_tools[tool_name]["inputSchema"])

        search_props = live_tools["search_messages"]["inputSchema"]["properties"]
        self.assertEqual(search_props["max_results"]["default"], 5)
        self.assertEqual(search_props["max_results"]["maximum"], 5)
        self.assertEqual(DEFAULT_SEARCH_RESULTS, 5)
        self.assertEqual(MAX_SEARCH_RESULTS, 5)

    def test_live_and_demo_servers_produce_identical_response_shapes(self):
        demo_search = call_mcp("gmail_demo", "search_messages", {"query": "order 1042"})
        gmail_fixture_search = call_mcp("gmail", "search_messages", {"query": "order 1042"})
        demo_msg = call_mcp("gmail_demo", "get_message", {"message_id": "mail-return-1042"})
        gmail_fixture_msg = call_mcp("gmail", "get_message", {"message_id": "mail-return-1042"})
        demo_thread = call_mcp("gmail_demo", "get_thread", {"thread_id": "thread-1042"})
        gmail_fixture_thread = call_mcp("gmail", "get_thread", {"thread_id": "thread-1042"})

        with patch.dict(os.environ, _mock_live_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=_mock_gmail_transport()),
            )
            live_search = client.search_messages("order 1042")
            live_msg = client.get_message("qa-msg-1")
            live_thread = client.get_thread("qa-thr-1")
            live_missing_msg = client.get_message("does-not-exist")
            live_missing_thread = client.get_thread("does-not-exist")

        for payload in (demo_search, gmail_fixture_search, live_search):
            SearchMessagesResult.model_validate(payload)
            self.assertEqual(set(payload.keys()), set(live_search.keys()))
            self.assertEqual(set(payload["messages"][0].keys()), set(live_search["messages"][0].keys()))

        for payload in (demo_msg, gmail_fixture_msg, live_msg):
            GetMessageResult.model_validate(payload)
            self.assertEqual(set(payload.keys()), set(live_msg.keys()))
            self.assertEqual(set(payload["message"].keys()), set(live_msg["message"].keys()))

        for payload in (demo_thread, gmail_fixture_thread, live_thread):
            GetThreadResult.model_validate(payload)
            self.assertEqual(set(payload.keys()), set(live_thread.keys()))
            self.assertEqual(set(payload["thread"].keys()), set(live_thread["thread"].keys()))

        self.assertEqual(
            set(live_missing_msg.keys()),
            set(call_mcp("gmail", "get_message", {"message_id": "none"}).keys()),
        )
        self.assertEqual(
            set(live_missing_thread.keys()),
            set(call_mcp("gmail", "get_thread", {"thread_id": "none"}).keys()),
        )

    def test_alias_parity_across_gmail_and_gmail_demo(self):
        for server in ("gmail", "gmail_demo"):
            canonical_search = call_mcp(server, "search_messages", {"query": "order 1042", "max_results": 5})
            alias_search = call_mcp(server, "search_emails", {"q": "order 1042", "limit": 5})
            self.assertEqual(alias_search, canonical_search)

            canonical_msg = call_mcp(server, "get_message", {"message_id": "mail-return-1042"})
            alias_msg = call_mcp(server, "get_email_details", {"email_id": "mail-return-1042"})
            self.assertEqual(alias_msg, canonical_msg)


class GmailQAReadOnlyAndBoundsTests(unittest.TestCase):
    def test_no_write_or_send_tools_exposed_or_callable_on_either_server(self):
        forbidden = (
            "send_email",
            "send_message",
            "create_draft",
            "update_draft",
            "delete_message",
            "trash_message",
            "modify_labels",
            "reply_email",
        )
        for server in ("gmail", "gmail_demo"):
            exposed = {t["name"] for t in list_mcp_tools(server)}
            self.assertTrue(exposed.isdisjoint(forbidden))
            with patch("backend.mcp_bridge.subprocess.run") as mock_run:
                for tool_name in forbidden:
                    with self.subTest(server=server, tool=tool_name):
                        with self.assertRaises(MCPReadOnlyViolationError):
                            call_mcp(server, tool_name, {})
            mock_run.assert_not_called()

    def test_conservative_max_results_5_bound_enforced_in_demo_and_live(self):
        for server in ("gmail", "gmail_demo"):
            ok = call_mcp(server, "search_messages", {"query": "", "max_results": 5})
            self.assertLessEqual(len(ok["messages"]), 5)
            for bad_max in (0, -1, 6, 11, 25, True):
                with self.subTest(server=server, max_results=bad_max):
                    with self.assertRaises(MCPToolError):
                        call_mcp(server, "search_messages", {"query": "", "max_results": bad_max})

        with patch.dict(os.environ, _mock_live_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=_mock_gmail_transport()),
            )
            ok_live = client.search_messages("order", max_results=5)
            self.assertEqual(len(ok_live["messages"]), 1)
            for bad_max in (0, -1, 6, 11, 25, True):
                with self.subTest(mode="live", max_results=bad_max):
                    with self.assertRaises(ValueError):
                        client.search_messages("order", max_results=bad_max)

    def test_legacy_gmail_demo_tools_remain_working_under_demo_and_auto_modes(self):
        for env_patch in ({"GMAIL_MODE": "demo"}, {"LIFEANCHOR_GMAIL_MODE": "auto"}):
            with patch.dict(os.environ, env_patch):
                found = call_mcp("gmail_demo", "search_return_email", {"query": "order 1042"})
                self.assertTrue(found["found"])
                self.assertEqual(found["email"]["id"], "mail-return-1042")
                update = call_mcp("gmail_demo", "check_refund_update", {"scenario": "matching_issued"})
                self.assertEqual(update["email"]["status"], "issued")


class GmailMember1ContractAdapterTests(unittest.TestCase):
    EXPECTED_GEMINI_FIELDS = {
        "message_id",
        "from",
        "sender_domain",
        "subject",
        "date",
        "snippet",
        "body",
        "authentication_results",
        "source_mode",
    }

    def test_id_maps_to_message_id_and_fixture_has_null_auth_results(self):
        fix_res = call_mcp("gmail", "get_email_details", {"message_id": "mail-return-1042"})
        msg = fix_res["message"]
        self.assertEqual(msg["id"], "mail-return-1042")
        self.assertEqual(msg["message_id"], "mail-return-1042")
        self.assertEqual(msg["sender_domain"], "example-store.test")
        self.assertIsNone(msg["authentication_results"])
        self.assertEqual(msg["body"], msg["body_text"])

        adapted = adapt_gmail_result_for_gemini(fix_res)
        self.assertEqual(adapted["source_mode"], "fixture_demo")
        envelope = adapted["message"]
        GeminiEmailEnvelope.model_validate(envelope)
        self.assertEqual(set(envelope.keys()), self.EXPECTED_GEMINI_FIELDS)
        self.assertEqual(envelope["message_id"], "mail-return-1042")
        self.assertEqual(envelope["from"], "returns@example-store.test")
        self.assertEqual(envelope["sender_domain"], "example-store.test")
        self.assertIsNone(envelope["authentication_results"])
        self.assertEqual(envelope["source_mode"], "fixture_demo")

    def test_live_authentication_results_preserved_only_when_present_and_parity_holds(self):
        def handler_with_and_without_auth(request: httpx.Request) -> httpx.Response:
            if request.url.host == "oauth2.googleapis.com":
                if request.url.path.endswith("/tokeninfo"):
                    return httpx.Response(200, json={"scope": GMAIL_READONLY_SCOPE})
                return httpx.Response(200, json={"access_token": "mock-access", "scope": GMAIL_READONLY_SCOPE})
            path = request.url.path
            if path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": "test-mailbox@example.test"})
            if path.endswith("/messages/msg-with-auth"):
                return httpx.Response(
                    200,
                    json={
                        "id": "msg-with-auth",
                        "threadId": "thr-auth",
                        "labelIds": ["INBOX"],
                        "snippet": "Refund issued.",
                        "internalDate": "1763287200000",
                        "payload": {
                            "mimeType": "text/plain",
                            "headers": [
                                {"name": "From", "value": "Example Store <billing@example-store.test>"},
                                {"name": "Subject", "value": "Refund issued"},
                                {"name": "Authentication-Results", "value": "mx.google.com; dkim=pass; spf=pass"},
                            ],
                            "body": {"data": _b64("Refund issued for #1042.")},
                        },
                    },
                )
            if path.endswith("/messages/msg-no-auth"):
                return httpx.Response(
                    200,
                    json={
                        "id": "msg-no-auth",
                        "threadId": "thr-no-auth",
                        "labelIds": ["INBOX"],
                        "snippet": "",
                        "payload": {
                            "mimeType": "text/plain",
                            "headers": [{"name": "From", "value": "unknown-sender"}],
                            "body": {},
                        },
                    },
                )
            return httpx.Response(404, json={"error": {"message": "Not found"}})

        with patch.dict(os.environ, _mock_live_env(), clear=True):
            client = LiveGmailClient(
                LiveGmailConfig.from_env(),
                actor_id=OWNER_UUID,
                http_client=httpx.Client(transport=httpx.MockTransport(handler_with_and_without_auth)),
            )
            with_auth = client.get_message("msg-with-auth")
            without_auth = client.get_message("msg-no-auth")

        adapted_with = adapt_gmail_result_for_gemini(with_auth)
        self.assertEqual(adapted_with["source_mode"], "live_gmail")
        env_with = adapted_with["message"]
        self.assertEqual(set(env_with.keys()), self.EXPECTED_GEMINI_FIELDS)
        self.assertEqual(env_with["message_id"], "msg-with-auth")
        self.assertEqual(env_with["sender_domain"], "example-store.test")
        self.assertEqual(env_with["authentication_results"], "mx.google.com; dkim=pass; spf=pass")
        self.assertEqual(env_with["source_mode"], "live_gmail")

        # Missing subject/snippet/body normalize to "", while date/sender_domain/auth remain None
        adapted_without = adapt_gmail_result_for_gemini(without_auth)
        env_without = adapted_without["message"]
        self.assertEqual(set(env_without.keys()), self.EXPECTED_GEMINI_FIELDS)
        self.assertEqual(env_without["message_id"], "msg-no-auth")
        self.assertIsNone(env_without["sender_domain"])
        self.assertEqual(env_without["subject"], "")
        self.assertIsNone(env_without["date"])
        self.assertEqual(env_without["snippet"], "")
        self.assertEqual(env_without["body"], "")
        self.assertIsNone(env_without["authentication_results"])
        self.assertEqual(env_without["source_mode"], "live_gmail")

        # Fixture vs live Gemini envelope parity
        fix_env = to_gemini_email_envelope(
            call_mcp("gmail_demo", "get_message", {"message_id": "mail-return-1042"})["message"]
        )
        self.assertEqual(set(fix_env.keys()), set(env_with.keys()))
        self.assertEqual(fix_env["source_mode"], "fixture_demo")

    def test_missing_subject_snippet_body_normalize_to_empty_and_invalid_rejected(self):
        env = to_gemini_email_envelope(
            {
                "id": "msg-missing-texts",
                "from": "returns@example-store.test",
                "subject": None,
                "snippet": None,
                "body": None,
                "source_mode": "fixture",
                "simulated": True,
            }
        )
        self.assertEqual(env["subject"], "")
        self.assertEqual(env["snippet"], "")
        self.assertEqual(env["body"], "")
        self.assertIsNone(env["date"])
        self.assertIsNone(env["authentication_results"])

        invalid_cases = [
            {"subject": 123},
            {"snippet": ["bad"]},
            {"body": {"bad": 1}},
            {"subject": "bad\x00subject"},
            {"body": "bad\x07body"},
            {"from": 999},
            {"sender_domain": "not a domain"},
            {"authentication_results": 42},
        ]
        for bad_fields in invalid_cases:
            with self.subTest(bad_fields=bad_fields):
                payload = {
                    "id": "msg-invalid",
                    "from": "returns@example-store.test",
                    "subject": "ok",
                    "snippet": "ok",
                    "body": "ok",
                    "source_mode": "fixture",
                    "simulated": True,
                    **bad_fields,
                }
                with self.assertRaises(ValueError):
                    to_gemini_email_envelope(payload)

    def test_source_mode_and_simulated_valid_and_conflicting_combinations(self):
        for mode, sim, expected in (
            ("fixture", True, "fixture_demo"),
            ("fixture_demo", True, "fixture_demo"),
            ("fixture", None, "fixture_demo"),
            (None, True, "fixture_demo"),
            ("live", False, "live_gmail"),
            ("live_gmail", False, "live_gmail"),
            ("live", None, "live_gmail"),
            (None, False, "live_gmail"),
        ):
            with self.subTest(mode=mode, simulated=sim):
                self.assertEqual(to_gemini_source_mode(mode, simulated=sim), expected)

        for bad_mode, bad_sim in (
            ("fixture", False),
            ("fixture_demo", False),
            ("live", True),
            ("live_gmail", True),
            ("fixture", "true"),
            ("unknown", True),
            (None, None),
        ):
            with self.subTest(bad_mode=bad_mode, bad_sim=bad_sim):
                with self.assertRaises(ValueError):
                    to_gemini_source_mode(bad_mode, simulated=bad_sim)
                with self.assertRaises(ValueError):
                    to_gemini_email_envelope(
                        {
                            "id": "msg-conflict",
                            "subject": "Test",
                            "body": "Test",
                            "source_mode": bad_mode,
                            "simulated": bad_sim,
                        }
                    )

        # Pydantic models also reject conflicting source_mode/simulated combinations
        for bad_mode, bad_sim in (("fixture", False), ("live", True)):
            with self.assertRaises(ValidationError):
                NormalizedEmail.model_validate(
                    {
                        "id": "msg-1",
                        "thread_id": "thr-1",
                        "from": "returns@example-store.test",
                        "source_mode": bad_mode,
                        "simulated": bad_sim,
                    }
                )
            with self.assertRaises(ValidationError):
                SearchMessagesResult(
                    query="",
                    messages=[],
                    result_size_estimate=0,
                    source_mode=bad_mode,
                    simulated=bad_sim,
                )

        # Result wrapper cannot mix fixture outer mode with live inner item
        with self.assertRaises(ValueError):
            adapt_gmail_result_for_gemini(
                {
                    "source_mode": "fixture",
                    "simulated": True,
                    "messages": [
                        {
                            "id": "msg-1",
                            "subject": "Refund",
                            "body": "Refund body",
                            "source_mode": "live",
                            "simulated": False,
                        }
                    ],
                }
            )

    def test_adapter_output_accepted_by_member1_prepare_email(self):
        try:
            from backend.ai.email_envelope import EnvelopeError, prepare_email
        except ImportError:
            repo_root = Path(__file__).resolve().parents[1]
            schemas_proc = subprocess.run(
                ["git", "show", "origin/feat/m1-gemini-voice:backend/ai/schemas.py"],
                cwd=repo_root,
                text=True,
                capture_output=True,
            )
            envelope_proc = subprocess.run(
                ["git", "show", "origin/feat/m1-gemini-voice:backend/ai/email_envelope.py"],
                cwd=repo_root,
                text=True,
                capture_output=True,
            )
            if schemas_proc.returncode != 0 or envelope_proc.returncode != 0:
                self.skipTest("Member 1 backend/ai/email_envelope.py unavailable locally")

            with tempfile.TemporaryDirectory() as tmpdir:
                pkg = Path(tmpdir) / "m1_ai_pkg"
                pkg.mkdir()
                (pkg / "__init__.py").write_text("", encoding="utf-8")
                (pkg / "schemas.py").write_text(schemas_proc.stdout, encoding="utf-8")
                (pkg / "email_envelope.py").write_text(envelope_proc.stdout, encoding="utf-8")
                sys.path.insert(0, tmpdir)
                try:
                    mod = importlib.import_module("m1_ai_pkg.email_envelope")
                    prepare_email = mod.prepare_email
                    EnvelopeError = mod.EnvelopeError
                    self._assert_prepare_email_compatibility(prepare_email, EnvelopeError)
                finally:
                    sys.path.remove(tmpdir)
                    for name in list(sys.modules):
                        if name == "m1_ai_pkg" or name.startswith("m1_ai_pkg."):
                            del sys.modules[name]
            return

        self._assert_prepare_email_compatibility(prepare_email, EnvelopeError)

    def _assert_prepare_email_compatibility(self, prepare_email, EnvelopeError):
        # 1. All 5 synthetic fixtures via adapt_gmail_result_for_gemini
        fix_search = call_mcp("gmail", "search_messages", {"query": "", "max_results": 5})
        adapted_search = adapt_gmail_result_for_gemini(fix_search)
        self.assertEqual(len(adapted_search["messages"]), 5)
        for item in adapted_search["messages"]:
            prepared = prepare_email(item)
            self.assertEqual(prepared.provenance.source_mode, "fixture_demo")
            self.assertIsNone(prepared.provenance.authentication_results)
            self.assertIsInstance(prepared.subject, str)
            self.assertIsInstance(prepared.snippet, str)
            self.assertIsInstance(prepared.body, str)

        # 2. Mocked live email with missing snippet & body (None -> "") + present subject
        live_minimal = to_gemini_email_envelope(
            {
                "id": "live-min-1",
                "from": "Example Store <billing@example-store.test>",
                "subject": "Refund issued — Order #1042",
                "date": "2026-11-20T14:30:00Z",
                "snippet": None,
                "body": None,
                "authentication_results": "mx.google.com; dkim=pass; spf=pass",
                "source_mode": "live",
                "simulated": False,
            }
        )
        prepared_live = prepare_email(live_minimal)
        self.assertEqual(prepared_live.snippet, "")
        self.assertEqual(prepared_live.body, "")
        self.assertEqual(prepared_live.sender_domain, "example-store.test")
        self.assertEqual(prepared_live.provenance.source_mode, "live_gmail")
        self.assertEqual(
            prepared_live.provenance.authentication_results,
            "mx.google.com; dkim=pass; spf=pass",
        )

        # 3. Missing authentication metadata in live email stays None in prepare_email()
        live_no_auth = to_gemini_email_envelope(
            {
                "id": "live-no-auth-1",
                "from": None,
                "subject": "",
                "snippet": None,
                "body": "Refund processed for order #1042.",
                "authentication_results": None,
                "source_mode": "live",
                "simulated": False,
            }
        )
        prepared_no_auth = prepare_email(live_no_auth)
        self.assertEqual(prepared_no_auth.subject, "")
        self.assertEqual(prepared_no_auth.snippet, "")
        self.assertIsNone(prepared_no_auth.sender_domain)
        self.assertIsNone(prepared_no_auth.provenance.authentication_results)
        self.assertEqual(prepared_no_auth.provenance.source_mode, "live_gmail")

        # 4. Empty subject + empty body still rejected by prepare_email() itself
        empty_both = to_gemini_email_envelope(
            {
                "id": "live-empty-1",
                "subject": None,
                "snippet": None,
                "body": None,
                "source_mode": "fixture",
                "simulated": True,
            }
        )
        with self.assertRaises(EnvelopeError):
            prepare_email(empty_both)

    def test_sender_domain_extraction_handles_invalid_inputs_safely(self):
        self.assertEqual(extract_sender_domain("Alerts <alerts@demo-bank.test>"), "demo-bank.test")
        self.assertIsNone(extract_sender_domain(None))
        self.assertIsNone(extract_sender_domain(""))
        self.assertIsNone(extract_sender_domain("user@localhost"))
        self.assertIsNone(extract_sender_domain("https://example.test"))


if __name__ == "__main__":
    unittest.main()
