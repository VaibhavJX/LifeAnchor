"""LifeAnchor API: MCP calls, read-only Gmail MCP, and optional ElevenLabs/n8n integrations."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from .config import Settings, get_settings, load_dotenv
from .integrations.elevenlabs_client import (
    ElevenLabsNotConfiguredError,
    build_case_summary_text,
    synthesize_voice_summary,
)
from .integrations.email_analyzer import (
    analyze_email_meaning,
    generate_followup_draft,
    interpret_mcp_payload,
    llm_is_configured,
)
from .integrations.n8n_client import N8nNotConfiguredError, trigger_followup_workflow
from .mcp_bridge import call_mcp, list_mcp_tools
from .mcp_plugins import get_plugin, list_plugins, register_plugin, remove_plugin
from .observability import COLLECTOR, RETENTION_SECONDS, ObservabilityMiddleware, bearer_token_matches, reporting_window

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import seller_test_bot
app = FastAPI(title="LifeAnchor — MCP Follow-through", version="0.2")
app.add_middleware(ObservabilityMiddleware)
TRACE: list[dict[str, Any]] = []
OAUTH_STATES: set[str] = set()
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
CALENDAR_READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
GMAIL_SCOPES = f"{GMAIL_READONLY_SCOPE} {GMAIL_COMPOSE_SCOPE} {CALENDAR_READONLY_SCOPE}"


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


def _require_live_gmail(settings: Settings) -> None:
    if settings.gmail_mode != "live" or not settings.gmail_live_configured:
        raise HTTPException(
            status_code=400,
            detail="Gmail is not connected. Click 'Connect Gmail' to authorize OAuth access first.",
        )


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


class DiscoverRequest(BaseModel):
    query: str = Field(default="refund OR return OR order OR invoice", min_length=1, max_length=300)
    max_results: int = Field(default=15, ge=1, le=25)


class FollowupCheckRequest(BaseModel):
    case_id: str
    query: str | None = Field(default=None, max_length=300)


class CaseId(BaseModel):
    case_id: str


class SlaCheckRequest(BaseModel):
    case_id: str | None = None
    as_of: str | None = None
    notify_n8n: bool = False


class DraftRequest(BaseModel):
    case_id: str
    escalation_tier: int | None = Field(default=None, ge=0, le=3)


class DraftDeliveryRequest(BaseModel):
    case_id: str
    action_id: str
    to: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=4000)
    thread_id: str | None = None


class SellerBotSendRequest(BaseModel):
    scenario: str = Field(pattern=r"^(return_accepted|wrong_order|wrong_amount|refund_issued)$")
    order_id: str = seller_test_bot.DEFAULT_ORDER_ID
    wrong_order_id: str = seller_test_bot.DEFAULT_WRONG_ORDER_ID
    amount: str = seller_test_bot.DEFAULT_AMOUNT
    wrong_amount: str = seller_test_bot.DEFAULT_WRONG_AMOUNT
    due_date: str | None = None
    days_offset: int | None = None
    merchant: str = seller_test_bot.DEFAULT_MERCHANT_NAME
    recipient_override: str | None = None
    dry_run: bool = False


class SellerBotAutoReplyRequest(BaseModel):
    amount: str = seller_test_bot.DEFAULT_AMOUNT
    merchant: str = seller_test_bot.DEFAULT_MERCHANT_NAME
    recipient_override: str | None = None
    dry_run: bool = False


class PluginRegisterRequest(BaseModel):
    id: str = Field(min_length=2, max_length=60, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=100)
    description: str = ""
    command: str = Field(min_length=1, max_length=300)
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    default_tool: str | None = None
    default_args: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class PluginSyncRequest(BaseModel):
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)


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
    cases_payload = mcp("lifeledger", "get_cases")
    sla_payload = mcp("lifeledger", "evaluate_sla_drift", {"record_events": False})
    return {
        **cases_payload,
        "sla": sla_payload,
        "trace": TRACE,
        "gmail_mode": settings.gmail_mode,
        "mcp_mode": "JSON-RPC over stdio",
        "integrations": {
            "database_backend": "postgresql" if settings.database_url else "sqlite",
            "gmail_oauth_client_configured": settings.gmail_oauth_client_configured,
            "gmail_read_configured": settings.gmail_live_configured,
            "gmail_connected_email": settings.gmail_connected_email,
            "google_calendar_configured": settings.google_calendar_configured,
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
        "integrations": {
            "gmail_read_configured": settings.gmail_live_configured,
            "google_calendar_configured": settings.google_calendar_configured,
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
        "google_calendar_configured": settings.google_calendar_configured,
        "elevenlabs_enabled": settings.elevenlabs_enabled,
        "n8n_enabled": settings.n8n_enabled,
    }


def require_observability_access(authorization: str | None = Header(default=None)) -> None:
    """Require an operator-supplied bearer token for all observability data."""
    get_settings()  # Load local .env in the same way as other runtime settings.
    configured_token = os.environ.get("OBSERVABILITY_TOKEN", "").strip()
    if not configured_token:
        raise HTTPException(status_code=503, detail="Observability access is not configured")
    if not bearer_token_matches(authorization, configured_token):
        raise HTTPException(
            status_code=401,
            detail="Valid observability bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )


OBSERVABILITY_DEPENDENCIES = [Depends(require_observability_access)]


@app.get("/api/observability/summary", dependencies=OBSERVABILITY_DEPENDENCIES)
def observability_summary(window: str = Query(default="1h", pattern=r"^(15m|1h|24h)$")) -> dict[str, Any]:
    seconds = reporting_window(window)
    summary = COLLECTOR.summary(seconds)
    return {
        "window": window,
        "summary": summary,
        "timeseries": COLLECTOR.timeseries(seconds),
        "status_distribution": summary["status_distribution"],
        "endpoints": COLLECTOR.endpoints(seconds),
        "recent_requests": COLLECTOR.requests(seconds, limit=50)["requests"],
    }


@app.get("/api/observability/timeseries", dependencies=OBSERVABILITY_DEPENDENCIES)
def observability_timeseries(
    window: str = Query(default="1h", pattern=r"^(15m|1h|24h)$"),
    buckets: int = Query(default=60, ge=10, le=120),
) -> dict[str, Any]:
    return COLLECTOR.timeseries(reporting_window(window), buckets=buckets)


@app.get("/api/observability/requests", dependencies=OBSERVABILITY_DEPENDENCIES)
def observability_requests(
    window: str = Query(default="1h", pattern=r"^(15m|1h|24h)$"),
    method: str | None = Query(default=None, min_length=1, max_length=10, pattern=r"^[A-Za-z]+$"),
    status_class: str | None = Query(default=None, pattern=r"^(2xx|3xx|4xx|5xx)$"),
    endpoint: str | None = Query(default=None, min_length=1, max_length=160),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> dict[str, Any]:
    return COLLECTOR.requests(
        reporting_window(window),
        method=method,
        status_class=status_class,
        endpoint=endpoint,
        limit=limit,
        offset=offset,
    )


@app.get("/api/observability/endpoints", dependencies=OBSERVABILITY_DEPENDENCIES)
def observability_endpoints(
    window: str = Query(default="1h", pattern=r"^(15m|1h|24h)$"),
    sort: str = Query(default="requests", pattern=r"^(requests|latency|errors)$"),
) -> dict[str, Any]:
    return {"window": window, "endpoints": COLLECTOR.endpoints(reporting_window(window), sort=sort)}


@app.get("/api/observability/health", dependencies=OBSERVABILITY_DEPENDENCIES)
def observability_health() -> dict[str, Any]:
    settings = get_settings()

    def integration_configured(configured: bool) -> dict[str, str]:
        return {"configuration": "configured" if configured else "not_configured", "health": "not_checked"}

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "application": {"status": "available"},
        "collector": {"status": "available", "retained_request_count": COLLECTOR.summary(RETENTION_SECONDS)["request_count"]},
        "database": {
            "configured_backend": "postgresql" if settings.database_url else "sqlite",
            "health": "not_checked",
        },
        "integrations": {
            "gmail": integration_configured(settings.gmail_live_configured),
            "google_calendar": integration_configured(settings.google_calendar_configured),
            "gemini": integration_configured(bool(os.environ.get("GEMINI_API_KEY", "").strip())),
            "llm": integration_configured(llm_is_configured()),
            "elevenlabs": integration_configured(settings.elevenlabs_enabled),
            "n8n": integration_configured(settings.n8n_enabled),
        },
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
            "scope": GMAIL_SCOPES,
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
                "scope": GMAIL_SCOPES,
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
    _require_live_gmail(get_settings())
    return mcp(
        "gmail_read",
        "search_messages",
        {"query": item.query, "max_results": item.max_results},
    )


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


@app.post("/api/cases/discover")
def discover_from_gmail(item: DiscoverRequest | None = None) -> dict[str, Any]:
    settings = get_settings()
    _require_live_gmail(settings)
    req = item or DiscoverRequest()
    found = mcp("gmail_read", "search_messages", {"query": req.query, "max_results": req.max_results})
    messages = found.get("messages", [])
    existing_cases = mcp("lifeledger", "get_cases").get("cases", [])
    own_email = (settings.gmail_connected_email or "").strip().lower()

    seen_msg_ids: set[str] = set()
    by_sender: dict[str, dict[str, Any]] = {}
    for c in existing_cases:
        if c.get("source_ref"):
            seen_msg_ids.add(str(c["source_ref"]))
        for ev in c.get("evidence", []):
            if ev.get("source_ref"):
                seen_msg_ids.add(str(ev["source_ref"]))
        sender_key = (c.get("merchant") or "").strip().lower()
        if sender_key and sender_key not in by_sender:
            by_sender[sender_key] = c

    created_ids: list[str] = []
    updated_ids: list[str] = []
    results_chrono: list[dict[str, Any]] = []
    skipped = 0

    # Process oldest-first so the earliest email creates the case and newer ones attach as updates
    for msg in reversed(messages):
        msg_id = msg.get("id")
        sender_email_key = (msg.get("sender_email") or "").strip().lower()
        if not msg_id or msg_id in seen_msg_ids or (own_email and sender_email_key == own_email):
            skipped += 1
            results_chrono.append(
                {
                    "id": msg_id,
                    "subject": msg.get("subject", ""),
                    "merchant": msg.get("merchant", ""),
                    "date": msg.get("date", ""),
                    "outcome": "skipped",
                    "summary": "Already processed or outbound email.",
                }
            )
            continue

        merchant = (msg.get("merchant") or msg.get("sender_email") or "Unknown sender").strip()
        sender_key = merchant.lower()
        existing_case = by_sender.get(sender_key) or (by_sender.get(sender_email_key) if sender_email_key else None)

        if existing_case:
            cid = existing_case["id"]
            analysis = analyze_email_meaning(
                subject=msg.get("subject", ""),
                body=msg.get("body", ""),
                snippet=msg.get("snippet", ""),
                case_context=existing_case,
            )
            msg["intent"] = analysis["intent"]
            msg["meaning_summary"] = analysis["summary"]
            msg["analyzer"] = analysis["analyzer"]
            chk = mcp("lifeledger", "record_followup_check", {"case_id": cid, "email": msg})
            if cid not in updated_ids and cid not in created_ids:
                updated_ids.append(cid)
            seen_msg_ids.add(msg_id)
            results_chrono.append(
                {
                    "id": msg_id,
                    "case_id": cid,
                    "subject": msg.get("subject", ""),
                    "merchant": merchant,
                    "date": msg.get("date", ""),
                    "intent": analysis["intent"],
                    "summary": analysis["summary"],
                    "analyzer": analysis["analyzer"],
                    "case_status": chk.get("status"),
                    "outcome": "updated",
                }
            )
            continue

        title = (msg.get("subject") or "Email responsibility")[:160]
        if len(title) < 3:
            title = f"Email from {merchant}"
        analysis = analyze_email_meaning(
            subject=msg.get("subject", ""),
            body=msg.get("body", ""),
            snippet=msg.get("snippet", ""),
            case_context={"title": title, "order_id": msg.get("order_id"), "amount": msg.get("amount"), "merchant": merchant},
        )
        desc = analysis.get("summary") or msg.get("snippet") or ""
        res = mcp(
            "lifeledger",
            "create_life_case",
            {
                "title": title,
                "category": msg.get("category") or "personal",
                "description": desc,
                "source_ref": msg_id,
                "source_type": "Gmail",
                "amount": msg.get("amount"),
                "order_id": msg.get("order_id"),
                "merchant": merchant,
                "due_at": msg.get("due_at"),
            },
        )
        cid = res["case_id"]
        created_ids.append(cid)
        seen_msg_ids.add(msg_id)
        new_case_stub = {
            "id": cid,
            "title": title,
            "order_id": msg.get("order_id"),
            "amount": msg.get("amount"),
            "merchant": merchant,
        }
        by_sender[sender_key] = new_case_stub
        if sender_email_key:
            by_sender[sender_email_key] = new_case_stub
        results_chrono.append(
            {
                "id": msg_id,
                "case_id": cid,
                "subject": msg.get("subject", ""),
                "merchant": merchant,
                "date": msg.get("date", ""),
                "intent": analysis["intent"],
                "summary": desc,
                "analyzer": analysis["analyzer"],
                "case_status": res.get("status"),
                "outcome": "created",
            }
        )

    # Return most recent first for visible display
    results_newest_first = list(reversed(results_chrono))
    return {
        "created_count": len(created_ids),
        "updated_count": len(updated_ids),
        "skipped_count": skipped,
        "created_case_ids": created_ids,
        "updated_case_ids": updated_ids,
        "case_id": (created_ids or updated_ids or [None])[0],
        "scanned": len(messages),
        "results": results_newest_first,
    }


@app.post("/api/cases")
def create_case(item: NewCase) -> dict[str, Any]:
    return mcp("lifeledger", "create_life_case", item.model_dump())


@app.post("/api/cases/check")
def check_case_updates(item: FollowupCheckRequest) -> dict[str, Any]:
    settings = get_settings()
    _require_live_gmail(settings)
    case = _find_case(item.case_id)
    query = (item.query or "").strip()
    if not query:
        parts = [p for p in (case.get("order_id"), case.get("merchant")) if p]
        query = " OR ".join(f'"{p}"' for p in parts) if parts else case.get("title", "refund")
    seen_ids = [case.get("source_ref")] + [e.get("source_ref") for e in case.get("evidence", [])]
    exclude_ids = [str(x) for x in seen_ids if x]
    own_email = (settings.gmail_connected_email or "").strip().lower()

    res = mcp(
        "gmail_read",
        "check_refund_update",
        {
            "order_id": case.get("order_id") or "",
            "query": query,
            "exclude_ids": exclude_ids,
        },
    )
    emails = res.get("emails") or ([res["email"]] if res.get("email") else [])
    emails = [e for e in emails if not (own_email and (e.get("sender_email") or "").strip().lower() == own_email)]

    if not emails:
        res_empty = mcp("lifeledger", "record_followup_check", {"case_id": item.case_id, "email": None})
        return {**res_empty, "inspected_emails": []}

    last_res: dict[str, Any] = {}
    inspected: list[dict[str, Any]] = []
    for email in emails:
        analysis = analyze_email_meaning(
            subject=email.get("subject", ""),
            body=email.get("body", ""),
            snippet=email.get("snippet", ""),
            case_context=case,
        )
        email["intent"] = analysis["intent"]
        email["meaning_summary"] = analysis["summary"]
        email["analyzer"] = analysis["analyzer"]
        last_res = mcp("lifeledger", "record_followup_check", {"case_id": item.case_id, "email": email})
        inspected.append(
            {
                "id": email.get("id"),
                "subject": email.get("subject", ""),
                "date": email.get("date", ""),
                "order_id": email.get("order_id"),
                "amount": email.get("amount"),
                "intent": analysis["intent"],
                "summary": analysis["summary"],
                "analyzer": analysis["analyzer"],
            }
        )
    return {**last_res, "inspected_emails": list(reversed(inspected))}


@app.get("/api/sla/drift")
def sla_drift(as_of: str | None = None) -> dict[str, Any]:
    return mcp("lifeledger", "evaluate_sla_drift", {"as_of": as_of, "record_events": False})


@app.post("/api/sla/check")
def sla_check(item: SlaCheckRequest) -> dict[str, Any]:
    result = mcp(
        "lifeledger",
        "evaluate_sla_drift",
        {
            "case_id": item.case_id,
            "as_of": item.as_of,
            "record_events": True,
        },
    )
    n8n_triggered = 0
    if item.notify_n8n:
        settings = get_settings()
        if not settings.n8n_enabled:
            raise HTTPException(
                status_code=503,
                detail="n8n is not attached. Set N8N_WEBHOOK_URL to enable SLA escalation triggers.",
            )
        all_cases = {c["id"]: c for c in mcp("lifeledger", "get_cases").get("cases", [])}
        for entry in result.get("cases", []):
            if entry.get("escalation_tier", 0) > 0 and entry["case_id"] in all_cases:
                trigger_followup_workflow(
                    all_cases[entry["case_id"]],
                    settings,
                    event=f"sla_tier_{entry['escalation_tier']}_breach",
                )
                n8n_triggered += 1
    return {**result, "n8n_triggered_count": n8n_triggered}


@app.post("/api/cases/draft")
def draft(item: DraftRequest) -> dict[str, Any]:
    get_settings()  # ensure .env is loaded
    payload = item.model_dump(exclude_none=True)
    generator = "template"
    if llm_is_configured():
        case = _find_case(item.case_id)
        tier = item.escalation_tier or 0
        llm_body = generate_followup_draft(case, escalation_tier=tier)
        if llm_body:
            payload["body"] = llm_body
            generator = "openai_compat" if os.environ.get("LLM_BASE_URL", "").strip() and os.environ.get("LLM_PROVIDER", "auto").strip().lower() != "gemini" else "gemini"
    res = mcp("lifeledger", "prepare_followup_draft", payload)
    return {**res, "generator": generator}


@app.post("/api/cases/review")
def review(item: Review) -> dict[str, Any]:
    return mcp("lifeledger", "review_draft", item.model_dump())


def _deliver_draft(item: DraftDeliveryRequest, mode: str) -> dict[str, Any]:
    settings = get_settings()
    if settings.gmail_mode != "live" or not settings.gmail_live_configured:
        raise HTTPException(
            status_code=400,
            detail="Connect Gmail (live OAuth) before creating Gmail drafts or sending emails.",
        )
    state_data = mcp("lifeledger", "get_cases")
    case = next((c for c in state_data.get("cases", []) if c.get("id") == item.case_id), None)
    if not case:
        raise HTTPException(status_code=404, detail=f"Case not found: {item.case_id}")
    act = next(
        (a for a in state_data.get("actions", []) if a.get("id") == item.action_id and a.get("case_id") == item.case_id),
        None,
    )
    if not act:
        raise HTTPException(status_code=404, detail=f"Action not found: {item.action_id}")

    subject = (item.subject or f"Follow-up: {case.get('title', 'LifeAnchor case')}").strip()
    body = (item.body or act.get("body", "")).strip()
    tool_name = "send_message" if mode == "sent" else "create_draft"
    gmail_res = mcp(
        "gmail_write",
        tool_name,
        {
            "to": item.to,
            "subject": subject,
            "body": body,
            "thread_id": item.thread_id,
        },
    )
    ledger_res = mcp(
        "lifeledger",
        "record_draft_delivery",
        {
            "case_id": item.case_id,
            "action_id": item.action_id,
            "mode": mode,
            "to": item.to,
            "draft_id": gmail_res.get("draft_id"),
            "message_id": gmail_res.get("message_id"),
        },
    )
    return {**gmail_res, **ledger_res}


@app.post("/api/drafts/gmail-draft")
def create_gmail_draft(item: DraftDeliveryRequest) -> dict[str, Any]:
    return _deliver_draft(item, mode="draft")


@app.post("/api/drafts/send")
def send_gmail_draft(item: DraftDeliveryRequest) -> dict[str, Any]:
    return _deliver_draft(item, mode="sent")


@app.post("/api/cases/verify")
def verify(item: CaseId) -> dict[str, Any]:
    res = mcp("lifeledger", "verify_completion", {"case_id": item.case_id, "user_confirmed": True})
    if not res.get("verified"):
        raise HTTPException(status_code=400, detail=res.get("reason", "Verification failed"))
    return res


@app.post("/api/cases/reset")
def reset() -> dict[str, Any]:
    TRACE.clear()
    return mcp("lifeledger", "reset_demo")


@app.get("/api/seller-bot/status")
def seller_bot_status() -> dict[str, Any]:
    load_dotenv()
    seller_email = os.environ.get("SELLER_EMAIL", "").strip() or None
    has_pw = bool(os.environ.get("SELLER_APP_PASSWORD", "").strip())
    recipient_email = os.environ.get("TEST_RECIPIENT_EMAIL", "").strip() or None
    if not recipient_email:
        settings = get_settings()
        recipient_email = settings.gmail_connected_email
    return {
        "configured": bool(seller_email and has_pw and recipient_email),
        "seller_email": seller_email,
        "recipient_email": recipient_email,
        "has_app_password": has_pw,
        "default_order_id": seller_test_bot.DEFAULT_ORDER_ID,
        "default_amount": seller_test_bot.DEFAULT_AMOUNT,
        "default_merchant": seller_test_bot.DEFAULT_MERCHANT_NAME,
    }


@app.post("/api/seller-bot/send")
def seller_bot_send(item: SellerBotSendRequest) -> dict[str, Any]:
    load_dotenv()
    try:
        config = seller_test_bot.load_config(
            merchant_name=item.merchant,
            recipient_override=item.recipient_override,
            dry_run=item.dry_run,
        )
    except SystemExit as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    msg = seller_test_bot.build_scenario_email(
        item.scenario,
        config,
        order_id=item.order_id,
        wrong_order_id=item.wrong_order_id,
        amount=item.amount,
        wrong_amount=item.wrong_amount,
        due_date=item.due_date,
        days_offset=item.days_offset,
    )
    preview = seller_test_bot.format_email_preview(msg)
    if not item.dry_run:
        try:
            seller_test_bot.send_email_smtp(msg, config)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"SMTP send failed: {exc}")

    return {
        "sent": not item.dry_run,
        "dry_run": item.dry_run,
        "scenario": item.scenario,
        "from": config.seller_email,
        "to": config.recipient_email,
        "subject": msg["Subject"],
        "preview": preview,
    }


@app.post("/api/seller-bot/auto-reply-once")
def seller_bot_auto_reply(item: SellerBotAutoReplyRequest) -> dict[str, Any]:
    load_dotenv()
    try:
        config = seller_test_bot.load_config(
            merchant_name=item.merchant,
            recipient_override=item.recipient_override,
            dry_run=item.dry_run,
        )
        replied = seller_test_bot.poll_and_reply_once(
            config,
            default_amount=item.amount,
            dry_run=item.dry_run,
        )
    except SystemExit as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"IMAP auto-reply failed: {exc}")

    return {"replied_count": replied, "dry_run": item.dry_run}


@app.get("/api/plugins")
def api_list_plugins() -> dict[str, Any]:
    return {"plugins": list_plugins()}


@app.post("/api/plugins")
def api_register_plugin(item: PluginRegisterRequest) -> dict[str, Any]:
    try:
        plugin = register_plugin(item.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"plugin": plugin}


@app.delete("/api/plugins/{plugin_id}")
def api_remove_plugin(plugin_id: str) -> dict[str, Any]:
    try:
        removed = remove_plugin(plugin_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not removed:
        raise HTTPException(status_code=404, detail=f"Plugin not found: {plugin_id}")
    return {"removed": True, "plugin_id": plugin_id}


@app.get("/api/plugins/{plugin_id}/tools")
def api_plugin_tools(plugin_id: str) -> dict[str, Any]:
    plugin = get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=404, detail=f"Plugin not found: {plugin_id}")
    try:
        tools = list_mcp_tools(plugin_id)
        return {"plugin_id": plugin_id, "tools": tools}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/plugins/{plugin_id}/sync")
def api_sync_plugin(plugin_id: str, item: PluginSyncRequest | None = None) -> dict[str, Any]:
    get_settings()
    plugin = get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=404, detail=f"Plugin not found: {plugin_id}")
    req = item or PluginSyncRequest()

    tool_name = req.tool or plugin.get("default_tool")
    if not tool_name:
        try:
            tools = list_mcp_tools(plugin_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not tools:
            raise HTTPException(status_code=400, detail=f"Plugin '{plugin_id}' exposes no MCP tools")
        tool_name = tools[0]["name"]

    tool_args = {**(plugin.get("default_args") or {}), **(req.arguments or {})}
    raw_payload = mcp(plugin_id, tool_name, tool_args)
    interpreted = interpret_mcp_payload(plugin_id, tool_name, raw_payload)
    items = interpreted.get("items", [])

    existing_cases = mcp("lifeledger", "get_cases").get("cases", [])
    seen_refs: set[str] = {str(c["source_ref"]) for c in existing_cases if c.get("source_ref")}
    for c in existing_cases:
        for ev in c.get("evidence", []):
            if ev.get("source_ref"):
                seen_refs.add(str(ev["source_ref"]))
    by_merchant = {(c.get("merchant") or "").strip().lower(): c for c in existing_cases if c.get("merchant")}

    created_ids: list[str] = []
    updated_ids: list[str] = []
    skipped = 0
    for it in reversed(items):
        ref = str(it.get("source_ref") or "")
        if not ref or ref in seen_refs:
            skipped += 1
            continue
        merchant = (it.get("merchant") or plugin_id).strip()
        mkey = merchant.lower()
        existing = by_merchant.get(mkey)
        if existing:
            cid = existing["id"]
            mcp(
                "lifeledger",
                "record_followup_check",
                {
                    "case_id": cid,
                    "email": {
                        "id": ref,
                        "subject": it["title"],
                        "order_id": it.get("order_id"),
                        "amount": it.get("amount"),
                        "intent": it.get("intent"),
                        "meaning_summary": it.get("summary"),
                    },
                },
            )
            if cid not in updated_ids and cid not in created_ids:
                updated_ids.append(cid)
            seen_refs.add(ref)
        else:
            res = mcp(
                "lifeledger",
                "create_life_case",
                {
                    "title": it["title"],
                    "category": it.get("category") or "personal",
                    "description": it.get("summary") or "",
                    "source_ref": ref,
                    "source_type": f"MCP:{plugin_id}",
                    "amount": it.get("amount"),
                    "order_id": it.get("order_id"),
                    "merchant": merchant,
                    "due_at": it.get("due_at"),
                },
            )
            cid = res["case_id"]
            created_ids.append(cid)
            seen_refs.add(ref)
            by_merchant[mkey] = {"id": cid, "title": it["title"], "order_id": it.get("order_id"), "amount": it.get("amount"), "merchant": merchant}

    return {
        "plugin_id": plugin_id,
        "tool": tool_name,
        "interpreter": interpreted.get("interpreter"),
        "raw_payload": raw_payload,
        "interpreted_items": items,
        "created_count": len(created_ids),
        "updated_count": len(updated_ids),
        "skipped_count": skipped,
        "case_id": (created_ids or updated_ids or [None])[0],
    }


@app.get("/observability", include_in_schema=False)
def observability_page() -> FileResponse:
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "frontend" / "index.html")
