"""Require an explicitly isolated PostgreSQL database before importing the app."""

import os

from sqlalchemy.engine import make_url


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError("Set TEST_DATABASE_URL to an isolated PostgreSQL database ending in _test")

test_url = make_url(TEST_DATABASE_URL)
if test_url.get_backend_name() != "postgresql" or not (test_url.database or "").endswith("_test"):
    raise RuntimeError("Tests refuse to run unless TEST_DATABASE_URL is PostgreSQL and database name ends in _test")

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
