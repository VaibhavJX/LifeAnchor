"""Persistence, transaction, money, timezone, and ownership checks for PostgreSQL."""

import database_test_support  # noqa: F401 - sets and validates TEST_DATABASE_URL before app import
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from backend.db import Base, Case, EvidenceItem, User, _database_url, get_engine, get_session_factory, health_check, transaction


class HostedDatabaseUrlTests(unittest.TestCase):
    @patch.dict("os.environ", {"APP_ENV": "production"})
    def test_managed_postgres_url_uses_psycopg_and_requires_tls(self):
        for scheme in ("postgres", "postgresql"):
            with self.subTest(scheme=scheme):
                url = make_url(_database_url(f"{scheme}://demo:p%40ss@db.example/lifeanchor"))
                self.assertEqual(url.drivername, "postgresql+psycopg")
                self.assertEqual(url.password, "p@ss")
                self.assertEqual(url.query["sslmode"], "require")

    @patch.dict("os.environ", {"APP_ENV": "production"})
    def test_insecure_production_and_unverified_rds_urls_are_rejected(self):
        with self.assertRaises(RuntimeError):
            _database_url("postgresql://db.example/lifeanchor?sslmode=disable")
        with self.assertRaises(RuntimeError):
            _database_url("postgresql://db.region.rds.amazonaws.com/lifeanchor")


class PostgreSQLDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not health_check()["ok"]:
            raise RuntimeError("TEST_DATABASE_URL is not reachable")
        Base.metadata.create_all(get_engine())

    def setUp(self):
        self.user_id = uuid.uuid4()
        self.case_ref = "TEST-" + uuid.uuid4().hex[:12]
        with transaction() as session:
            self.user = User(
                id=self.user_id,
                email=f"{self.user_id}@example.invalid",
                email_normalized=f"{self.user_id}@example.invalid",
                password_hash="test-only-disabled",
            )
            session.add(self.user)
            session.flush()
            self.case = Case(
                case_ref=self.case_ref,
                user_id=self.user_id,
                title="Persistence test",
                category="refund",
                description="O'Brien; SELECT * FROM users; --",
                amount_minor=249900,
                currency="INR",
                promised_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                timeline=[{"label": "Created", "time": datetime.now(timezone.utc).isoformat()}],
            )
            session.add(self.case)
            session.flush()
            self.case_id = self.case.id

    def tearDown(self):
        with transaction() as session:
            session.execute(delete(EvidenceItem).where(EvidenceItem.user_id == self.user_id))
            session.execute(delete(Case).where(Case.user_id == self.user_id))
            session.execute(delete(User).where(User.id == self.user_id))

    def test_amount_timestamp_and_data_survive_new_sessions(self):
        # New SQLAlchemy sessions (as used by subsequent MCP subprocesses) see committed data.
        with get_session_factory()() as session:
            case = session.scalar(select(Case).where(Case.case_ref == self.case_ref))
            self.assertEqual(case.amount_minor, 249900)
            self.assertEqual(case.currency, "INR")
            self.assertEqual(case.description, "O'Brien; SELECT * FROM users; --")
            self.assertEqual(case.promised_at.tzinfo.utcoffset(case.promised_at).total_seconds(), 0)
            self.assertEqual(session.execute(text("SELECT current_setting('TimeZone')")).scalar_one(), "UTC")

    def test_composite_foreign_key_rejects_cross_owner_evidence(self):
        other_id = uuid.uuid4()
        with transaction() as session:
            session.add(
                User(
                    id=other_id,
                    email=f"{other_id}@example.invalid",
                    email_normalized=f"{other_id}@example.invalid",
                    password_hash="test-only-disabled",
                )
            )
        with self.assertRaises(IntegrityError):
            with transaction() as session:
                session.add(
                    EvidenceItem(
                        case_id=self.case_id,
                        user_id=other_id,
                        evidence_type="bank_credit_alert",
                        source_mode="fixture_demo",
                        source_ref="cross-owner",
                    )
                )
        with transaction() as session:
            session.execute(delete(User).where(User.id == other_id))

    def test_transaction_rolls_back_on_error(self):
        rollback_ref = "ROLLBACK-" + uuid.uuid4().hex[:12]
        with self.assertRaisesRegex(RuntimeError, "force rollback"):
            with transaction() as session:
                session.add(
                    Case(
                        case_ref=rollback_ref,
                        user_id=self.user_id,
                        title="Must roll back",
                        category="personal",
                        description="",
                        status="open",
                    )
                )
                raise RuntimeError("force rollback")
        with get_session_factory()() as session:
            self.assertIsNone(session.scalar(select(Case.id).where(Case.case_ref == rollback_ref)))

    def test_health_check_reports_database_without_credentials(self):
        result = health_check()
        self.assertTrue(result["ok"])
        self.assertEqual(result["database"], "lifeanchor_test")
        self.assertEqual(result["timezone"], "UTC")


if __name__ == "__main__":
    unittest.main()
