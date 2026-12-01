"""Unsafe reset configurations must be rejected before opening PostgreSQL."""

import os
import unittest
from unittest.mock import patch

from scripts.reset_synthetic_demo import ResetRefused, reset_demo


class DemoResetGuardTests(unittest.TestCase):
    def test_only_dedicated_loopback_demo_can_connect(self):
        demo_url = "postgresql://demo@127.0.0.1:5432/lifeanchor_synthetic_demo"
        settings = {"APP_ENV": "demo", "GMAIL_MODE": "demo", "LIFEANCHOR_DEMO_DATABASE_URL": demo_url}
        for label, override in {
            "production environment": {"APP_ENV": "production"},
            "live Gmail": {"GMAIL_MODE": "live"},
            "live Gmail adapter override": {"LIFEANCHOR_GMAIL_MODE": "live"},
            "other database": {"LIFEANCHOR_DEMO_DATABASE_URL": demo_url.replace("synthetic_demo", "production")},
            "remote server": {"LIFEANCHOR_DEMO_DATABASE_URL": demo_url.replace("127.0.0.1", "db.example.com")},
            "redirect option": {"LIFEANCHOR_DEMO_DATABASE_URL": demo_url + "?hostaddr=192.0.2.1"},
            "application DSN only": {"LIFEANCHOR_DEMO_DATABASE_URL": "", "DATABASE_URL": demo_url},
        }.items():
            with (
                self.subTest(label=label),
                patch.dict(os.environ, settings | override, clear=True),
                patch("scripts.reset_synthetic_demo.psycopg.connect") as connect,
            ):
                with self.assertRaises(ResetRefused):
                    reset_demo(apply=True)
                connect.assert_not_called()
