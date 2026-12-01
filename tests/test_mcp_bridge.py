"""Focused unit tests for the Gmail MCP contract and hardened MCP bridge."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.gmail_contract import (
    GetMessageResult,
    GetThreadResult,
    NormalizedEmail,
    SearchMessagesResult,
)
from backend.mcp_bridge import (
    MCPBridgeError,
    MCPReadOnlyViolationError,
    MCPToolError,
    ROOT,
    build_server_env,
    call_mcp,
    list_mcp_tools,
)


def _jsonrpc_stdout(*messages: dict) -> str:
    return "\n".join(json.dumps(m) for m in messages) + "\n"


def _init_ok() -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}},
    }


class GmailContractTests(unittest.TestCase):
    def test_normalized_email_and_result_schemas(self):
        email = NormalizedEmail.model_validate(
            {
                "id": "msg-1",
                "thread_id": "thr-1",
                "from": "merchant@example.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Return accepted",
                "date": "2026-11-16T10:00:00Z",
                "snippet": "Refund expected",
                "body_text": "Refund expected by 23 Nov.",
                "labels": ["INBOX"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        )
        dumped = email.model_dump(by_alias=True)
        self.assertEqual(dumped["from"], "merchant@example.test")
        self.assertNotIn("sender", dumped)

        search_res = SearchMessagesResult(
            query="order 1042",
            messages=[email],
            result_size_estimate=1,
            next_page_token=None,
            source_mode="fixture",
            simulated=True,
        )
        self.assertEqual(len(search_res.messages), 1)

        msg_res = GetMessageResult(found=True, message=email, source_mode="fixture", simulated=True)
        self.assertTrue(msg_res.found)

        thread_res = GetThreadResult(
            found=True,
            thread={
                "id": "thr-1",
                "subject": "Return accepted",
                "message_count": 1,
                "messages": [email],
            },
            source_mode="fixture",
            simulated=True,
        )
        self.assertEqual(thread_res.thread.message_count, 1)


class MCPBridgeDiscoveryAndReadOnlyTests(unittest.TestCase):
    def test_list_mcp_tools_real_servers(self):
        gmail_tools = list_mcp_tools("gmail_demo")
        self.assertEqual(
            {t["name"] for t in gmail_tools},
            {
                "search_messages",
                "get_message",
                "get_thread",
                "search_emails",
                "get_email_details",
                "search_return_email",
                "check_refund_update",
            },
        )
        canonical_gmail_tools = list_mcp_tools("gmail")
        self.assertEqual(
            {t["name"] for t in canonical_gmail_tools},
            {
                "search_messages",
                "get_message",
                "get_thread",
                "search_emails",
                "get_email_details",
            },
        )
        ledger_tools = list_mcp_tools("lifeledger")
        self.assertIn("get_cases", {t["name"] for t in ledger_tools})

    def test_list_mcp_tools_filters_non_readonly_gmail_tools(self):
        fake_stdout = _jsonrpc_stdout(
            _init_ok(),
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "tools": [
                        {"name": "search_messages", "description": "Read search"},
                        {"name": "get_message", "description": "Read message"},
                        {"name": "send_email", "description": "Blocked write tool"},
                        {"name": "create_draft", "description": "Blocked draft tool"},
                        {"name": "delete_message", "description": "Blocked delete tool"},
                    ]
                },
            },
        )
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=fake_stdout, stderr="")
        with patch("backend.mcp_bridge.subprocess.run", return_value=completed):
            tools = list_mcp_tools("gmail_demo")

        self.assertEqual([t["name"] for t in tools], ["search_messages", "get_message"])

    def test_call_mcp_blocks_write_or_unapproved_gmail_tools_before_spawn(self):
        blocked = ("send_email", "create_draft", "delete_message", "modify_labels", "unknown_tool")
        with patch("backend.mcp_bridge.subprocess.run") as mock_run:
            for tool_name in blocked:
                with self.subTest(tool=tool_name):
                    with self.assertRaises(MCPReadOnlyViolationError):
                        call_mcp("gmail_demo", tool_name, {})
        mock_run.assert_not_called()


class MCPBridgeAliasCompatibilityTests(unittest.TestCase):
    def test_legacy_demo_tools_still_work_against_gmail_demo(self):
        found = call_mcp("gmail_demo", "search_return_email", {"query": "order 1042"})
        self.assertTrue(found["found"])
        self.assertTrue(found["simulated"])
        self.assertEqual(found["email"]["order_id"], "1042")

        update = call_mcp("gmail_demo", "check_refund_update", {"scenario": "matching_issued"})
        self.assertEqual(update["email"]["status"], "issued")

    def test_compatibility_aliases_translate_tool_names_and_arguments(self):
        def fake_run(cmd, input, text, capture_output, timeout, env):
            lines = [json.loads(line) for line in input.splitlines() if line.strip()]
            call_params = lines[2]["params"]
            stdout = _jsonrpc_stdout(
                _init_ok(),
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "called_name": call_params["name"],
                                        "called_args": call_params["arguments"],
                                    }
                                ),
                            }
                        ]
                    },
                },
            )
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=stdout, stderr="")

        with patch("backend.mcp_bridge.subprocess.run", side_effect=fake_run):
            search_res = call_mcp("gmail_demo", "search_emails", {"q": "refund", "limit": 5})
            self.assertEqual(search_res["called_name"], "search_messages")
            self.assertEqual(search_res["called_args"], {"query": "refund", "max_results": 5})

            details_res = call_mcp("gmail_demo", "get_email_details", {"email_id": "msg-42"})
            self.assertEqual(details_res["called_name"], "get_message")
            self.assertEqual(details_res["called_args"], {"message_id": "msg-42"})

            id_res = call_mcp("gmail_demo", "get_email_details", {"id": "msg-99"})
            self.assertEqual(id_res["called_name"], "get_message")
            self.assertEqual(id_res["called_args"], {"message_id": "msg-99"})

            thread_res = call_mcp("gmail_demo", "get_thread", {"id": "thr-7"})
            self.assertEqual(thread_res["called_name"], "get_thread")
            self.assertEqual(thread_res["called_args"], {"thread_id": "thr-7"})

    def test_actor_id_propagated_in_meta_outside_arguments_without_env_spoofing(self):
        captured_params: list[dict] = []

        def fake_run(cmd, input, text, capture_output, timeout, env):
            lines = [json.loads(line) for line in input.splitlines() if line.strip()]
            captured_params.append(lines[2]["params"])
            stdout = _jsonrpc_stdout(
                _init_ok(),
                {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "{}"}]}},
            )
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=stdout, stderr="")

        actor_uuid = "11111111-2222-3333-4444-555555555555"
        with patch.dict(os.environ, {"GMAIL_MAILBOX_OWNER_ID": actor_uuid}):
            with patch("backend.mcp_bridge.subprocess.run", side_effect=fake_run):
                call_mcp("gmail", "search_messages", {"query": "refund"}, actor_id=actor_uuid)
                call_mcp("gmail", "search_messages", {"query": "refund"})

        self.assertEqual(captured_params[0]["arguments"], {"query": "refund"})
        self.assertNotIn("actor_id", captured_params[0]["arguments"])
        self.assertNotIn("_meta", captured_params[0]["arguments"])
        self.assertEqual(captured_params[0]["_meta"], {"lifeanchor/actor_id": actor_uuid})
        # When caller omits actor_id, bridge must NOT auto-fill from GMAIL_MAILBOX_OWNER_ID
        self.assertNotIn("_meta", captured_params[1])


class MCPBridgeEnvScopingTests(unittest.TestCase):
    def test_env_scoping_isolates_secrets_and_database_vars(self):
        fake_env = {
            "PATH": os.environ.get("PATH", ""),
            "GMAIL_OAUTH_TOKEN": "super-secret-token",
            "GMAIL_CLIENT_ID": "mock-client-id",
            "GMAIL_CLIENT_SECRET": "mock-client-secret",
            "GMAIL_REFRESH_TOKEN": "mock-refresh-token",
            "GMAIL_MAILBOX_OWNER_ID": "11111111-2222-3333-4444-555555555555",
            "LIFEANCHOR_GMAIL_TEST_MAILBOX": "test-mailbox@example.test",
            "API_SECRET_KEY": "do-not-leak",
            "DATABASE_URL": "postgres://secret",
            "LIFEANCHOR_GMAIL_MODE": "auto",
            "GMAIL_MODE": "demo",
        }
        with patch.dict(os.environ, fake_env, clear=True):
            gmail_demo_env = build_server_env("gmail_demo")
            self.assertNotIn("GMAIL_OAUTH_TOKEN", gmail_demo_env)
            self.assertNotIn("GMAIL_CLIENT_ID", gmail_demo_env)
            self.assertNotIn("GMAIL_CLIENT_SECRET", gmail_demo_env)
            self.assertNotIn("GMAIL_REFRESH_TOKEN", gmail_demo_env)
            self.assertNotIn("GMAIL_MAILBOX_OWNER_ID", gmail_demo_env)
            self.assertNotIn("LIFEANCHOR_GMAIL_TEST_MAILBOX", gmail_demo_env)
            self.assertNotIn("API_SECRET_KEY", gmail_demo_env)
            self.assertNotIn("DATABASE_URL", gmail_demo_env)
            self.assertNotIn("LIFEANCHOR_DB", gmail_demo_env)
            self.assertEqual(gmail_demo_env["LIFEANCHOR_GMAIL_MODE"], "auto")

            gmail_live_env = build_server_env("gmail")
            self.assertEqual(gmail_live_env["GMAIL_CLIENT_ID"], "mock-client-id")
            self.assertEqual(gmail_live_env["GMAIL_CLIENT_SECRET"], "mock-client-secret")
            self.assertEqual(gmail_live_env["GMAIL_REFRESH_TOKEN"], "mock-refresh-token")
            self.assertEqual(
                gmail_live_env["GMAIL_MAILBOX_OWNER_ID"],
                "11111111-2222-3333-4444-555555555555",
            )
            self.assertEqual(
                gmail_live_env["LIFEANCHOR_GMAIL_TEST_MAILBOX"],
                "test-mailbox@example.test",
            )
            self.assertNotIn("API_SECRET_KEY", gmail_live_env)
            self.assertNotIn("DATABASE_URL", gmail_live_env)
            self.assertNotIn("LIFEANCHOR_DB", gmail_live_env)

            ledger_env = build_server_env("lifeledger")
            self.assertNotIn("GMAIL_OAUTH_TOKEN", ledger_env)
            self.assertNotIn("GMAIL_CLIENT_SECRET", ledger_env)
            self.assertNotIn("GMAIL_REFRESH_TOKEN", ledger_env)
            self.assertNotIn("API_SECRET_KEY", ledger_env)
            self.assertNotIn("LIFEANCHOR_GMAIL_MODE", ledger_env)
            self.assertEqual(
                ledger_env["LIFEANCHOR_DB"],
                str(ROOT / "data" / "lifeanchor.sqlite3"),
            )

    def test_lifeledger_honors_optional_lifeanchor_db_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            isolated_db = str(Path(tmpdir) / "isolated.sqlite3")
            with patch.dict(os.environ, {"LIFEANCHOR_DB": isolated_db}):
                self.assertEqual(build_server_env("lifeledger")["LIFEANCHOR_DB"], isolated_db)
                created = call_mcp(
                    "lifeledger",
                    "create_life_case",
                    {"title": "Isolated DB test", "category": "refund"},
                )
                self.assertTrue(created["case_id"].startswith("LA-"))
                cases = call_mcp("lifeledger", "get_cases")["cases"]
                self.assertEqual(len(cases), 1)
                self.assertEqual(cases[0]["title"], "Isolated DB test")
                self.assertTrue(Path(isolated_db).exists())


class MCPBridgeErrorHandlingTests(unittest.TestCase):
    def test_unknown_server_and_non_dict_args(self):
        with self.assertRaises(MCPBridgeError):
            call_mcp("unknown_server", "anything")
        with self.assertRaises(MCPBridgeError):
            list_mcp_tools("unknown_server")
        with self.assertRaises(MCPBridgeError):
            call_mcp("gmail_demo", "search_return_email", ["not-a-dict"])  # type: ignore[arg-type]

    def test_real_server_jsonrpc_error_raises_mcp_tool_error(self):
        with self.assertRaises(MCPToolError):
            call_mcp("gmail_demo", "check_refund_update", {"scenario": "invalid_scenario"})

    def test_timeout_nonzero_exit_and_malformed_responses(self):
        with patch(
            "backend.mcp_bridge.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["python"], timeout=15),
        ):
            with self.assertRaises(MCPBridgeError):
                call_mcp("gmail_demo", "search_return_email", {})

        bad_exit = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom")
        with patch("backend.mcp_bridge.subprocess.run", return_value=bad_exit):
            with self.assertRaises(MCPBridgeError) as ctx:
                list_mcp_tools("gmail_demo")
            self.assertIn("boom", str(ctx.exception))

        bad_json = subprocess.CompletedProcess(args=[], returncode=0, stdout="{not-json\n", stderr="")
        with patch("backend.mcp_bridge.subprocess.run", return_value=bad_json):
            with self.assertRaises(MCPBridgeError):
                list_mcp_tools("gmail_demo")

        missing_id2 = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=_jsonrpc_stdout(_init_ok()), stderr=""
        )
        with patch("backend.mcp_bridge.subprocess.run", return_value=missing_id2):
            with self.assertRaises(MCPBridgeError):
                call_mcp("gmail_demo", "search_return_email", {})

        is_error_resp = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=_jsonrpc_stdout(
                _init_ok(),
                {"jsonrpc": "2.0", "id": 2, "result": {"isError": True, "content": [{"type": "text", "text": "fail"}]}},
            ),
            stderr="",
        )
        with patch("backend.mcp_bridge.subprocess.run", return_value=is_error_resp):
            with self.assertRaises(MCPToolError):
                call_mcp("gmail_demo", "search_return_email", {})

        bad_tools_list = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=_jsonrpc_stdout(_init_ok(), {"jsonrpc": "2.0", "id": 2, "result": {"tools": "nope"}}),
            stderr="",
        )
        with patch("backend.mcp_bridge.subprocess.run", return_value=bad_tools_list):
            with self.assertRaises(MCPBridgeError):
                list_mcp_tools("gmail_demo")

        bad_tool_json = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=_jsonrpc_stdout(
                _init_ok(),
                {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "not-json"}]}},
            ),
            stderr="",
        )
        with patch("backend.mcp_bridge.subprocess.run", return_value=bad_tool_json):
            with self.assertRaises(MCPBridgeError):
                call_mcp("gmail_demo", "search_return_email", {})


if __name__ == "__main__":
    unittest.main()
