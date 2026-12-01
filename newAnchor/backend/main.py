"""LifeAnchor API: MCP calls, read-only Gmail MCP, and optional ElevenLabs/n8n integrations."""
from __future__ import annotations

import hmac
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .integrations.elevenlabs_client import (
    ElevenLabsNotConfiguredError,
    build_case_summary_text,
    synthesize_voice_summary,
)
from .integrations.n8n_client import N8nNotConfiguredError, trigger_followup_workflow
from .mcp_bridge import call_mcp

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="LifeAnchor — MCP Follow-through", version="0.2")
TRACE: list[dict[str, Any]] = []
OAUTH_STATES: set[str] = set()
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def mcp(server: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke an MCP server tool over stdio and record a bounded trace entry."""
    try:
        result = call_mcp(server, tool, args or {})
        TRACE.insert(
            0,
            {
                "at": datetime.now().isoformat(timespec="seconds"),
                "server": server,
                "tool": tool,
                "status": "ok",
                "fixture": server == "gmail_demo",
            },
        )
        del TRACE[40:]
        return result
    except Exception as exc:
        TRACE.insert(
            0,
            {
                "at": datetime.now().isoformat(timespec="seconds"),
                "server": server,
                "tool": tool,
                "status": "error",
            },
        )
        raise HTTPException(status_code=400, detail=str(exc))


def _active_gmail_server(settings: Settings) -> str:
    if settings.gmail_mode == "live":
        return "gmail_read"
    return "gmail_demo"


def _find_case(case_id: str) -> dict[str, Any]:
    cases = mcp("lifeledger", "get_cases").get("cases", [])
    match = next((c for c in cases if c.get("id") == case_id), None)
    if not match:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
    return match


class NewCase(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    category: str = "personal"
    description: str = ""
    due_at: str | None = None


class Followup(BaseModel):
    case_id: str
    scenario: str


class CaseId(BaseModel):
    case_id: str


class Review(BaseModel):
    case_id: str
    action_id: str
    decision: str


class GmailSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    max_results: int = Field(default=5, ge=1, le=20)


class ElevenLabsSummaryRequest(BaseModel):
    case_id: str
    voice_id: str | None = None


class N8nTriggerRequest(BaseModel):
    case_id: str
    event: str = "followup_requested"


class N8nCallbackRequest(BaseModel):
    case_id: str
    email: dict[str, Any] | None = None


@app.get("/api/state")
def state() -> dict[str, Any]:
    settings = get_settings()
    return {
        **mcp("lifeledger", "get_cases"),
        "trace": TRACE,
        "gmail_mode": settings.gmail_mode,
        "mcp_mode": "JSON-RPC over stdio",
        "integrations": {
            "database_backend": "postgresql" if settings.database_url else "sqlite",
            "gmail_oauth_client_configured": settings.gmail_oauth_client_configured,
            "gmail_read_configured": settings.gmail_live_configured,
            "gmail_connected_email": settings.gmail_connected_email,
            "elevenlabs_enabled": settings.elevenlabs_enabled,
            "n8n_enabled": settings.n8n_enabled,
        },
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "ok": True,
        "database_backend": "postgresql" if settings.database_url else "sqlite",
        "gmail_mode": settings.gmail_mode,
        "gmail_simulated": settings.gmail_mode != "live",
        "integrations": {
            "gmail_read_configured": settings.gmail_live_configured,
            "elevenlabs_enabled": settings.elevenlabs_enabled,
            "n8n_enabled": settings.n8n_enabled,
        },
    }


@app.get("/api/integrations/status")
def integrations_status() -> dict[str, Any]:
    settings = get_settings()
    return {
        "database_backend": "postgresql" if settings.database_url else "sqlite",
        "gmail_mode": settings.gmail_mode,
        "gmail_oauth_client_configured": settings.gmail_oauth_client_configured,
        "gmail_live_configured": settings.gmail_live_configured,
        "gmail_connected_email": settings.gmail_connected_email,
        "elevenlabs_enabled": settings.elevenlabs_enabled,
        "n8n_enabled": settings.n8n_enabled,
    }


@app.get("/api/auth/gmail/start")
def gmail_oauth_start() -> RedirectResponse:
    settings = get_settings()
    if not settings.gmail_oauth_client_configured:
        raise HTTPException(
            status_code=400,
            detail="Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env before connecting Gmail.",
        )
    state_token = secrets.token_urlsafe(24)
    OAUTH_STATES.add(state_token)
    if len(OAUTH_STATES) > 100:
        OAUTH_STATES.clear()
        OAUTH_STATES.add(state_token)
    params = urlencode(
        {
            "client_id": settings.gmail_client_id,
            "redirect_uri": settings.gmail_redirect_uri,
            "response_type": "code",
            "scope": GMAIL_READONLY_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state_token,
        }
    )
    return RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@app.get("/api/auth/gmail/callback")
def gmail_oauth_callback(code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    if error:
        raise HTTPException(status_code=400, detail=f"Google OAuth error: {error}")
    if not state or state not in OAUTH_STATES:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    OAUTH_STATES.discard(state)
    if not code:
        raise HTTPException(status_code=400, detail="Missing authorization code")

    settings = get_settings()
    if not settings.gmail_oauth_client_configured:
        raise HTTPException(status_code=400, detail="Gmail OAuth client is not configured")

    with httpx.Client(timeout=15.0) as client:
        token_resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.gmail_client_id,
                "client_secret": settings.gmail_client_secret,
                "redirect_uri": settings.gmail_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        token_resp.raise_for_status()
        tokens = token_resp.json()
        access_token = tokens.get("access_token")
        refresh_token = tokens.get("refresh_token") or settings.gmail_refresh_token
        if not access_token or not refresh_token:
            raise HTTPException(
                status_code=400,
                detail="Google did not return a refresh_token. Revoke app access and retry with prompt=consent.",
            )

        prof_resp = client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        prof_resp.raise_for_status()
        email_address = prof_resp.json().get("emailAddress")

    settings.gmail_token_file.parent.mkdir(parents=True, exist_ok=True)
    settings.gmail_token_file.write_text(
        json.dumps(
            {
                "email": email_address,
                "refresh_token": refresh_token,
                "scope": GMAIL_READONLY_SCOPE,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    os.environ["GMAIL_MODE"] = "live"
    return RedirectResponse(url="/?gmail=connected")


@app.post("/api/auth/gmail/disconnect")
def gmail_oauth_disconnect() -> dict[str, Any]:
    settings = get_settings()
    if settings.gmail_token_file.is_file():
        settings.gmail_token_file.unlink()
    os.environ["GMAIL_MODE"] = "fixture"
    return {"disconnected": True, "gmail_mode": "fixture"}


@app.post("/api/gmail/search")
def gmail_search(item: GmailSearchRequest) -> dict[str, Any]:
    settings = get_settings()
    server = _active_gmail_server(settings)
    if server == "gmail_read":
        return mcp(
            "gmail_read",
            "search_messages",
            {"query": item.query, "max_results": item.max_results},
        )
    found = mcp("gmail_demo", "search_return_email", {"query": item.query})
    email = found.get("email")
    return {
        "messages": [email] if email else [],
        "count": 1 if email else 0,
        "scope": "fixture",
        "simulated": True,
    }


@app.post("/api/integrations/elevenlabs/summarize")
def elevenlabs_summarize(item: ElevenLabsSummaryRequest) -> dict[str, Any]:
    settings = get_settings()
    case = _find_case(item.case_id)
    text = build_case_summary_text(case)
    try:
        return synthesize_voice_summary(text, settings, voice_id=item.voice_id)
    except ElevenLabsNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"ElevenLabs request failed: {exc}")


@app.post("/api/integrations/n8n/trigger")
def n8n_trigger(item: N8nTriggerRequest) -> dict[str, Any]:
    settings = get_settings()
    case = _find_case(item.case_id)
    try:
        return trigger_followup_workflow(case, settings, event=item.event)
    except N8nNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"n8n trigger failed: {exc}")


@app.post("/api/integrations/n8n/callback")
def n8n_callback(
    item: N8nCallbackRequest,
    x_n8n_secret: str | None = Header(default=None),
) -> dict[str, Any]:
    settings = get_settings()
    if settings.n8n_webhook_secret:
        if not x_n8n_secret or not hmac.compare_digest(x_n8n_secret, settings.n8n_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid n8n webhook secret")
    return mcp(
        "lifeledger",
        "record_followup_check",
        {"case_id": item.case_id, "email": item.email},
    )


@app.post("/api/demo/discover")
def discover() -> dict[str, Any]:
    found = mcp("gmail_demo", "search_return_email", {"query": "order 1042"})
    email = found["email"]
    old = mcp("lifeledger", "get_cases")["cases"]
    for c in old:
        if c["source_ref"] == email["id"]:
            return {"case_id": c["id"], "already_existing": True}
    r = mcp(
        "lifeledger",
        "create_life_case",
        {
            "title": "Track ₹2,499 headphone refund",
            "category": "refund",
            "description": "Awaiting refund from " + email["merchant"],
            "source_ref": email["id"],
            "source_type": "Gmail fixture",
            "amount": email["amount"],
            "order_id": email["order_id"],
            "merchant": email["merchant"],
            "due_at": email["expected_date"],
        },
    )
    return {**r, "source": email, "simulated": True}


@app.post("/api/cases")
def create_case(item: NewCase) -> dict[str, Any]:
    return mcp("lifeledger", "create_life_case", item.model_dump())


@app.post("/api/demo/check")
def check(item: Followup) -> dict[str, Any]:
    email = mcp("gmail_demo", "check_refund_update", {"scenario": item.scenario})["email"]
    return mcp("lifeledger", "record_followup_check", {"case_id": item.case_id, "email": email})


@app.post("/api/demo/draft")
def draft(item: CaseId) -> dict[str, Any]:
    return mcp("lifeledger", "prepare_followup_draft", item.model_dump())


@app.post("/api/demo/review")
def review(item: Review) -> dict[str, Any]:
    return mcp("lifeledger", "review_draft", item.model_dump())


@app.post("/api/demo/verify")
def verify(item: CaseId) -> dict[str, Any]:
    return mcp("lifeledger", "verify_completion", {"case_id": item.case_id, "user_confirmed": True})


@app.post("/api/demo/reset")
def reset() -> dict[str, Any]:
    TRACE.clear()
    return mcp("lifeledger", "reset_demo")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "frontend" / "index.html")
