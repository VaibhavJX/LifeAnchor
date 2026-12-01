"""Unit tests for seller_test_bot.py."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

import seller_test_bot as bot


class SellerTestBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = bot.BotConfig(
            seller_email="seller@example.com",
            seller_app_password="app-password",
            recipient_email="witness@example.com",
        )

    def test_format_order_ref_normalizes_variants(self) -> None:
        self.assertEqual(bot.format_order_ref("4821"), "Order #4821")
        self.assertEqual(bot.format_order_ref("#4821"), "Order #4821")
        self.assertEqual(bot.format_order_ref("ORD-4821"), "Order ID: ORD-4821")
        self.assertEqual(bot.format_order_ref("Invoice #9012"), "Invoice #9012")

    def test_return_accepted_has_due_date_and_no_issued_keywords(self) -> None:
        msg = bot.build_scenario_email(
            "return_accepted",
            self.config,
            order_id="#4821",
            amount="₹2,499",
            due_date="2026-11-20",
        )
        combined = f"{msg['Subject']}\n{msg.get_content()}"
        self.assertIn("Acme Audio Support", msg["From"])
        self.assertIn("Order #4821", combined)
        self.assertIn("₹2,499", combined)
        self.assertIn("2026-11-20", combined)
        self.assertIn("return", combined.lower())
        for premature_kw in ("issued", "processed", "initiated", "credited", "deposited"):
            self.assertNotIn(premature_kw, combined.lower())

    def test_wrong_order_uses_different_order_and_same_amount(self) -> None:
        msg = bot.build_scenario_email("wrong_order", self.config)
        combined = f"{msg['Subject']}\n{msg.get_content()}"
        self.assertIn("Order #9999", combined)
        self.assertNotIn("#4821", combined)
        self.assertIn(bot.DEFAULT_AMOUNT, combined)
        self.assertIn("issued", combined.lower())

    def test_wrong_amount_uses_matching_order_and_partial_amount(self) -> None:
        msg = bot.build_scenario_email("wrong_amount", self.config)
        combined = f"{msg['Subject']}\n{msg.get_content()}"
        self.assertIn("Order #4821", combined)
        self.assertIn("₹1,499", combined)
        self.assertNotIn(bot.DEFAULT_AMOUNT, combined)
        self.assertIn("issued", combined.lower())

    def test_refund_issued_matches_order_and_amount(self) -> None:
        msg = bot.build_scenario_email("refund_issued", self.config)
        combined = f"{msg['Subject']}\n{msg.get_content()}"
        self.assertIn("Order #4821", combined)
        self.assertIn(bot.DEFAULT_AMOUNT, combined)
        self.assertIn("refund", combined.lower())
        self.assertIn("issued", combined.lower())

    def test_build_auto_reply_extracts_order_and_amount_and_threads(self) -> None:
        incoming = EmailMessage()
        incoming["From"] = "witness@example.com"
        incoming["To"] = "seller@example.com"
        incoming["Subject"] = "Follow-up on Order #4821"
        incoming["Message-ID"] = "<orig-123@example.com>"
        incoming.set_content("Hi, checking on my refund of ₹2,499 for Order #4821.")

        reply = bot.build_auto_reply(incoming, self.config)
        self.assertIsNotNone(reply)
        assert reply is not None
        self.assertEqual(reply["Subject"], "Re: Follow-up on Order #4821")
        self.assertEqual(reply["In-Reply-To"], "<orig-123@example.com>")
        self.assertIn("Order #4821", reply.get_content())
        self.assertIn("₹2,499", reply.get_content())
        self.assertIn("issued", reply.get_content().lower())

    def test_build_auto_reply_skips_without_order_id(self) -> None:
        incoming = EmailMessage()
        incoming["Subject"] = "General inquiry"
        incoming.set_content("Hello, what are your store hours?")
        self.assertIsNone(bot.build_auto_reply(incoming, self.config))

    def test_load_env_file_fallback_parses_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text(
                "# comment\nSELLER_EMAIL='bot@example.com'\nTEST_RECIPIENT_EMAIL=user@example.com\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                bot.load_env_file(env_path)
                self.assertEqual(os.environ.get("SELLER_EMAIL"), "bot@example.com")
                self.assertEqual(os.environ.get("TEST_RECIPIENT_EMAIL"), "user@example.com")

    def test_cli_dry_run_prints_without_sending(self) -> None:
        buf = io.StringIO()
        with mock.patch("seller_test_bot.send_email_smtp") as mock_send:
            with contextlib.redirect_stdout(buf):
                rc = bot.main(
                    [
                        "--scenario",
                        "return_accepted",
                        "--due-date",
                        "2026-11-25",
                        "--dry-run",
                    ]
                )
        self.assertEqual(rc, 0)
        mock_send.assert_not_called()
        out = buf.getvalue()
        self.assertIn("[DRY RUN] Scenario: return_accepted", out)
        self.assertIn("Order #4821", out)
        self.assertIn("2026-11-25", out)

    def test_seller_bot_api_status_and_send(self) -> None:
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from backend.main import app

        client = TestClient(app)
        with patch.dict(
            os.environ,
            {
                "SELLER_EMAIL": "seller@example.com",
                "SELLER_APP_PASSWORD": "abcd efgh ijkl mnop",
                "TEST_RECIPIENT_EMAIL": "buyer@example.com",
            },
            clear=False,
        ):
            st = client.get("/api/seller-bot/status")
            self.assertEqual(st.status_code, 200)
            self.assertTrue(st.json()["configured"])
            self.assertEqual(st.json()["seller_email"], "seller@example.com")

            dry = client.post(
                "/api/seller-bot/send",
                json={"scenario": "return_accepted", "order_id": "#5555", "days_offset": -10, "dry_run": True},
            )
            self.assertEqual(dry.status_code, 200, dry.text)
            self.assertTrue(dry.json()["dry_run"])
            self.assertFalse(dry.json()["sent"])
            self.assertIn("Order #5555", dry.json()["preview"])

            with patch("seller_test_bot.send_email_smtp") as mock_send:
                live = client.post(
                    "/api/seller-bot/send",
                    json={"scenario": "refund_issued", "order_id": "#5555", "dry_run": False},
                )
            self.assertEqual(live.status_code, 200, live.text)
            self.assertTrue(live.json()["sent"])
            mock_send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
