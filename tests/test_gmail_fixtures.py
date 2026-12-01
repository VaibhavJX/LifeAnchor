"""Focused tests for Phase 2 Gmail fixture parity, mode resolution, and compatibility."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from backend.gmail_contract import (
    LIFEANCHOR_GMAIL_MODE_ENV,
    GetMessageResult,
    GetThreadResult,
    LiveGmailUnavailableError,
    SearchMessagesResult,
    resolve_gmail_mode,
)
from backend.mcp_bridge import MCPToolError, call_mcp


class GmailFixtureCanonicalTests(unittest.TestCase):
    def test_search_messages_canonical_schema_and_scenarios(self):
        raw = call_mcp("gmail_demo", "search_messages", {"query": ""})
        parsed = SearchMessagesResult.model_validate(raw)
        self.assertEqual(parsed.source_mode, "fixture")
        self.assertTrue(parsed.simulated)
        self.assertEqual(parsed.result_size_estimate, 5)
        ids = {msg.id for msg in parsed.messages}
        self.assertEqual(
            ids,
            {
                "mail-return-1042",
                "mail-1042-issued",
                "mail-1042-bank-credit",
                "mail-other",
                "mail-amount",
            },
        )

        # Query filtering for order 1042 includes return, merchant-issued, bank credit, partial amount
        res_1042 = SearchMessagesResult.model_validate(
            call_mcp("gmail_demo", "search_messages", {"query": "order 1042"})
        )
        self.assertEqual(res_1042.result_size_estimate, 4)
        self.assertNotIn("mail-other", {m.id for m in res_1042.messages})

        # Sender filter locates synthetic bank credit notification
        bank_res = SearchMessagesResult.model_validate(
            call_mcp("gmail_demo", "search_messages", {"query": "from:demo-bank.test 2499"})
        )
        self.assertEqual([m.id for m in bank_res.messages], ["mail-1042-bank-credit"])

    def test_search_messages_pagination(self):
        page1 = SearchMessagesResult.model_validate(
            call_mcp("gmail_demo", "search_messages", {"query": "", "max_results": 2})
        )
        self.assertEqual(len(page1.messages), 2)
        self.assertIsNotNone(page1.next_page_token)

        page2 = SearchMessagesResult.model_validate(
            call_mcp(
                "gmail_demo",
                "search_messages",
                {"query": "", "max_results": 5, "page_token": page1.next_page_token},
            )
        )
        self.assertEqual(len(page2.messages), 3)
        self.assertIsNone(page2.next_page_token)
        combined_ids = [m.id for m in page1.messages] + [m.id for m in page2.messages]
        self.assertEqual(len(set(combined_ids)), 5)

    def test_get_message_and_get_thread_parity(self):
        msg_raw = call_mcp("gmail_demo", "get_message", {"message_id": "mail-return-1042"})
        msg_res = GetMessageResult.model_validate(msg_raw)
        self.assertTrue(msg_res.found)
        self.assertEqual(msg_res.source_mode, "fixture")
        self.assertTrue(msg_res.simulated)
        self.assertIsNotNone(msg_res.message)
        self.assertEqual(msg_res.message.thread_id, "thread-1042")
        self.assertIn("Order #1042", msg_res.message.subject)

        missing_msg = GetMessageResult.model_validate(
            call_mcp("gmail_demo", "get_message", {"message_id": "does-not-exist"})
        )
        self.assertFalse(missing_msg.found)
        self.assertIsNone(missing_msg.message)

        thread_raw = call_mcp("gmail_demo", "get_thread", {"thread_id": "thread-1042"})
        thread_res = GetThreadResult.model_validate(thread_raw)
        self.assertTrue(thread_res.found)
        self.assertEqual(thread_res.source_mode, "fixture")
        self.assertTrue(thread_res.simulated)
        self.assertIsNotNone(thread_res.thread)
        self.assertEqual(thread_res.thread.message_count, 2)
        # Chronological order: initial return before refund issued
        self.assertEqual(
            [m.id for m in thread_res.thread.messages],
            ["mail-return-1042", "mail-1042-issued"],
        )

        missing_thread = GetThreadResult.model_validate(
            call_mcp("gmail_demo", "get_thread", {"thread_id": "no-such-thread"})
        )
        self.assertFalse(missing_thread.found)
        self.assertIsNone(missing_thread.thread)

    def test_bridge_compatibility_aliases_work_end_to_end_against_gmail_demo(self):
        search_alias = SearchMessagesResult.model_validate(
            call_mcp("gmail_demo", "search_emails", {"q": "from:demo-bank.test", "limit": 5})
        )
        self.assertEqual([m.id for m in search_alias.messages], ["mail-1042-bank-credit"])

        msg_alias = GetMessageResult.model_validate(
            call_mcp("gmail_demo", "get_email_details", {"email_id": "mail-1042-issued"})
        )
        self.assertTrue(msg_alias.found)
        self.assertEqual(msg_alias.message.id, "mail-1042-issued")


class GmailLegacyProjectionTests(unittest.TestCase):
    def test_search_return_email_projection(self):
        found = call_mcp("gmail_demo", "search_return_email", {"query": "order 1042"})
        self.assertTrue(found["found"])
        self.assertTrue(found["simulated"])
        email = found["email"]
        self.assertEqual(email["id"], "mail-return-1042")
        self.assertEqual(email["merchant"], "Example Store")
        self.assertEqual(email["order_id"], "1042")
        self.assertEqual(email["amount"], 2499)
        self.assertEqual(email["expected_date"], "2026-11-23")
        self.assertIn("order #1042", email["body"].lower())

    def test_check_refund_update_projections(self):
        none_res = call_mcp("gmail_demo", "check_refund_update", {"scenario": "none"})
        self.assertEqual(none_res, {"email": None, "scenario": "none", "simulated": True})

        wrong_order = call_mcp("gmail_demo", "check_refund_update", {"scenario": "wrong_order"})
        self.assertEqual(
            wrong_order,
            {
                "email": {"id": "mail-other", "order_id": "9999", "amount": 2499, "status": "issued"},
                "scenario": "wrong_order",
                "simulated": True,
            },
        )

        wrong_amount = call_mcp("gmail_demo", "check_refund_update", {"scenario": "wrong_amount"})
        self.assertEqual(
            wrong_amount,
            {
                "email": {"id": "mail-amount", "order_id": "1042", "amount": 1499, "status": "issued"},
                "scenario": "wrong_amount",
                "simulated": True,
            },
        )

        issued = call_mcp("gmail_demo", "check_refund_update", {"scenario": "matching_issued"})
        self.assertEqual(
            issued,
            {
                "email": {
                    "id": "mail-1042-issued",
                    "order_id": "1042",
                    "amount": 2499,
                    "status": "issued",
                },
                "scenario": "matching_issued",
                "simulated": True,
            },
        )

        with self.assertRaises(MCPToolError):
            call_mcp("gmail_demo", "check_refund_update", {"scenario": "invalid"})


class GmailModeResolutionTests(unittest.TestCase):
    def test_default_mode_is_fixture(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(LIFEANCHOR_GMAIL_MODE_ENV, None)
            self.assertEqual(resolve_gmail_mode(live_available=False), "fixture")
            res = call_mcp("gmail_demo", "search_messages", {"query": "1042"})
            self.assertEqual(res["source_mode"], "fixture")
            self.assertTrue(res["simulated"])

    def test_explicit_fixture_mode(self):
        with patch.dict(os.environ, {LIFEANCHOR_GMAIL_MODE_ENV: "fixture"}):
            self.assertEqual(resolve_gmail_mode(live_available=False), "fixture")
            res = call_mcp("gmail_demo", "get_message", {"message_id": "mail-return-1042"})
            self.assertEqual(res["source_mode"], "fixture")
            self.assertTrue(res["simulated"])

    def test_live_mode_fails_closed_when_unavailable(self):
        with patch.dict(os.environ, {LIFEANCHOR_GMAIL_MODE_ENV: "live"}):
            with self.assertRaises(LiveGmailUnavailableError):
                resolve_gmail_mode(live_available=False)
            with self.assertRaises(MCPToolError) as ctx:
                call_mcp("gmail_demo", "search_messages", {"query": "1042"})
            self.assertIn("Live Gmail mode is unavailable", str(ctx.exception))

    def test_auto_mode_falls_back_to_fixture_when_live_unavailable(self):
        with patch.dict(os.environ, {LIFEANCHOR_GMAIL_MODE_ENV: "auto"}):
            self.assertEqual(resolve_gmail_mode(live_available=False), "fixture")
            self.assertEqual(resolve_gmail_mode(live_available=True), "live")
            res = call_mcp("gmail_demo", "search_messages", {"query": "1042"})
            self.assertEqual(res["source_mode"], "fixture")
            self.assertTrue(res["simulated"])

    def test_invalid_mode_is_rejected(self):
        with patch.dict(os.environ, {LIFEANCHOR_GMAIL_MODE_ENV: "invalid_mode"}):
            with self.assertRaises(ValueError):
                resolve_gmail_mode(live_available=False)
            with self.assertRaises(MCPToolError):
                call_mcp("gmail_demo", "search_messages", {"query": "1042"})


if __name__ == "__main__":
    unittest.main()
