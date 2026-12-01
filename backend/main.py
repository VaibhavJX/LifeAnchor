"""LifeAnchor API for account-owned cases and the synthetic Gmail demo."""

import logging
import os
from pathlib import Path
from subprocess import SubprocessError
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from .auth import ApiError, CurrentUser, require_service_token, router as auth_router
from .db import health_check, utc_now
from .mcp_bridge import ToolError, call_mcp

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger(__name__)
app = FastAPI(title="LifeAnchor — MCP Follow-through Prototype", version="0.1")
app.include_router(auth_router)


def _cors_origins():
    origins = [entry.strip() for entry in os.getenv("CORS_ALLOW_ORIGINS", "").split(",") if entry.strip()]
    for origin in origins:
        url = urlsplit(origin)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username
                or origin != f"{url.scheme}://{url.netloc}" or "*" in origin):
            raise RuntimeError("CORS_ALLOW_ORIGINS must contain explicit HTTP origins.")
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


def _error(request, status, code, message, headers=None):
    return JSONResponse(
        status_code=status,
        headers=headers,
        content={"error": {"code": code, "message": message, "request_id": request.state.request_id}},
    )


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = uuid4().hex
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error("Request %s failed with %s", request.state.request_id, type(exc).__name__)
        response = _error(request, 500, "internal_error", "The request could not be completed.")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(ApiError)
async def api_error(request, exc):
    return _error(request, exc.status_code, exc.code, exc.detail, exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, _exc):
    # Validation errors can contain submitted passwords or other request inputs.
    return _error(request, 422, "invalid_request", "Check the request fields and try again.")


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return _error(request, exc.status_code, "http_error", "The request is unavailable.", exc.headers)


@app.exception_handler(SQLAlchemyError)
async def database_error(request, _exc):
    return _error(request, 503, "database_unavailable", "The database is unavailable.")


def _resource_error(status):
    if status == 403:
        return ApiError(403, "forbidden", "Access to this resource is forbidden.")
    return ApiError(404, "not_found", "The requested resource was not found.")


def _mcp(server, tool, user_id, args=None):
    try:
        return call_mcp(server, tool, args, actor_id=user_id)
    except ToolError as exc:
        if exc.code in {-32003, -32004}:
            raise _resource_error(403 if exc.code == -32003 else 404) from None
        if exc.code == -32001:
            raise ApiError(401, "invalid_credentials", "Valid credentials are required.",
                           {"WWW-Authenticate": "Bearer"}) from None
        if exc.code == -32602:
            raise ApiError(400, "invalid_tool_input", "The tool request is invalid.") from None
        if exc.code == -32009:
            raise ApiError(409, "conflict", "The requested change conflicts with an existing record.") from None
        raise ApiError(503, "tool_unavailable", "The requested tool is unavailable.") from None
    except (ValueError, KeyError, IndexError, OSError, SubprocessError):
        raise ApiError(503, "tool_unavailable", "The requested tool is unavailable.") from None


def _fixture_mail(request, user_id, tool, args, *, case_id=None):
    mode = os.getenv("GMAIL_MODE", "demo")
    if mode == "live" and str(user_id) != os.getenv("GMAIL_MAILBOX_OWNER_ID"):
        raise ApiError(403, "forbidden", "Access to this mailbox is forbidden.")
    if mode != "demo":
        raise ApiError(503, "gmail_unavailable", "Live Gmail is unavailable.")
    start = monotonic()
    log_args = {"server": "gmail_demo", "tool": tool, "case_id": case_id,
                "request_id": request.state.request_id}
    try:
        result = _mcp("gmail_demo", tool, user_id, args)
    except ApiError:
        try:
            _mcp("lifeledger", "record_mcp_tool_log", user_id, {
                **log_args, "status": "error", "duration_ms": int((monotonic() - start) * 1000),
            })
        except ApiError:
            logger.warning("MCP log unavailable for request %s", request.state.request_id)
        raise
    _mcp("lifeledger", "record_mcp_tool_log", user_id, {
        **log_args, "status": "ok", "duration_ms": int((monotonic() - start) * 1000),
    })
    return result


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewCase(StrictRequest):
    title: str = Field(min_length=3, max_length=160)
    category: str = Field(default="personal", max_length=40)
    description: str = Field(default="", max_length=10000)
    due_at: str | None = Field(default=None, max_length=64)


class CaseId(StrictRequest):
    case_id: str = Field(min_length=1, max_length=40)


class Followup(CaseId):
    scenario: str = Field(max_length=40)


class Review(CaseId):
    action_id: str = Field(min_length=1, max_length=40)
    decision: Literal["approve", "reject"]
    draft_text: str | None = Field(default=None, min_length=1, max_length=8000)


class SchedulerRun(StrictRequest):
    request_id: str = Field(min_length=1, max_length=160)
    limit: int = Field(default=25, ge=1, le=100)


@app.get("/api/health")
def health():
    ok = health_check()["ok"]
    return JSONResponse(status_code=200 if ok else 503,
                        content={"ok": ok, "gmail_simulated": True})


@app.get("/api/state")
def state(user_id: CurrentUser):
    return {**_mcp("lifeledger", "get_cases", user_id),
            "gmail_mode": "fixture", "mcp_mode": "JSON-RPC over stdio"}


@app.get("/api/cases")
def list_cases(user_id: CurrentUser):
    return {"cases": _mcp("lifeledger", "get_cases", user_id)["cases"]}


@app.get("/api/cases/{case_id}")
def get_case(case_id: str, user_id: CurrentUser):
    return _mcp("lifeledger", "get_case", user_id, {"case_id": case_id})


@app.post("/api/cases")
def create_case(item: NewCase, user_id: CurrentUser):
    return _mcp("lifeledger", "create_life_case", user_id, item.model_dump())


@app.post("/api/demo/discover")
def discover(request: Request, user_id: CurrentUser, _item: StrictRequest | None = None):
    found = _fixture_mail(request, user_id, "search_return_email", {"query": "order 1042"})
    email = found["email"]
    for case in _mcp("lifeledger", "get_cases", user_id)["cases"]:
        if case["source_ref"] == email["id"]:
            return {"case_id": case["id"], "already_existing": True}
    result = _mcp("lifeledger", "create_life_case", user_id, {
        "title": "Track ₹2,499 headphone refund", "category": "refund",
        "description": "Awaiting refund from " + email["merchant"], "source_ref": email["id"],
        "source_type": "Gmail fixture", "amount": email["amount"], "order_id": email["order_id"],
        "merchant": email["merchant"], "due_at": email["expected_date"],
        "initial_evidence": {
            "evidence_type": "return_accepted", "source_mode": "fixture_demo", "source_ref": email["id"],
            "order_id": email["order_id"], "amount_minor": email["amount"] * 100, "currency": "INR",
        },
    })
    return {**result, "source": email, "simulated": True}


@app.post("/api/demo/check")
def check(request: Request, item: Followup, user_id: CurrentUser):
    _mcp("lifeledger", "get_case", user_id, {"case_id": item.case_id})
    email = _fixture_mail(request, user_id, "check_refund_update", {"scenario": item.scenario},
                          case_id=item.case_id)["email"]
    return _mcp("lifeledger", "record_followup_check", user_id,
                {"case_id": item.case_id, "email": email})


@app.post("/api/demo/draft")
def draft(item: CaseId, user_id: CurrentUser):
    return _mcp("lifeledger", "prepare_followup_draft", user_id, item.model_dump())


@app.post("/api/demo/review")
def review(item: Review, user_id: CurrentUser):
    return _mcp("lifeledger", "review_draft", user_id, item.model_dump())


@app.post("/api/demo/verify")
def verify(item: CaseId, user_id: CurrentUser):
    return _mcp("lifeledger", "verify_completion", user_id,
                {"case_id": item.case_id, "user_confirmed": True})


@app.post("/api/demo/reset")
def reset(user_id: CurrentUser, _item: StrictRequest | None = None):
    return _mcp("lifeledger", "reset_demo", user_id)


@app.post("/api/cases/{case_id}/followups", status_code=202)
def queue_followup(
    case_id: str, user_id: CurrentUser,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")],
    _item: StrictRequest | None = None,
):
    return _mcp("lifeledger", "create_followup_job", user_id, {
        "case_id": case_id, "idempotency_key": key, "next_check_at": utc_now().isoformat(),
    })


@app.get("/api/cases/{case_id}/followups")
def list_followups(case_id: str, user_id: CurrentUser):
    return _mcp("lifeledger", "get_followup_jobs", user_id, {"case_id": case_id})


@app.post("/api/internal/followups/run", dependencies=[Depends(require_service_token)])
def run_followups(_item: SchedulerRun):
    raise ApiError(501, "scheduler_unavailable", "Scheduled follow-ups are not enabled.")


@app.get("/")
def index():
    return FileResponse(ROOT / "frontend" / "index.html")
