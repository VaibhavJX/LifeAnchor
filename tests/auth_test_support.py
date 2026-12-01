"""Create isolated test accounts and runtime-only authentication settings."""

import os
import uuid
from secrets import token_urlsafe

import database_test_support  # noqa: F401
from sqlalchemy import delete

from backend.db import Case, McpToolLog, User, transaction


os.environ["JWT_SECRET"] = token_urlsafe(48)
os.environ["INTERNAL_SERVICE_TOKEN"] = token_urlsafe(48)
os.environ["JWT_ISSUER"] = "lifeanchor-test"
os.environ["JWT_AUDIENCE"] = "lifeanchor-test-api"
os.environ["JWT_ACCESS_TOKEN_MINUTES"] = "15"
os.environ["CORS_ALLOW_ORIGINS"] = "https://frontend.example.com"
os.environ["GMAIL_MODE"] = "demo"


def new_account(client):
    credentials = {"email": f"test-{uuid.uuid4().hex}@example.com", "password": token_urlsafe(24)}
    response = client.post("/api/auth/register", json=credentials)
    if response.status_code != 201:
        raise AssertionError(f"Test account registration returned HTTP {response.status_code}")
    return credentials, response.json()


def bearer(account):
    return {"Authorization": "Bearer " + account["access_token"]}


def delete_account(account):
    user_id = uuid.UUID(account["user"]["id"])
    with transaction() as session:
        session.execute(delete(McpToolLog).where(McpToolLog.user_id == user_id))
        session.execute(delete(Case).where(Case.user_id == user_id))
        session.execute(delete(User).where(User.id == user_id))
