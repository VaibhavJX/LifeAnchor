"""LifeAnchor API for account-owned cases and refund verification."""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import timezone
from hashlib import sha256
from pathlib import Path
from subprocess import SubprocessError, TimeoutExpired
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url
from starlette.exceptions import HTTPException
from starlette.concurrency import run_in_threadpool

from .auth import ApiError, CurrentUser, require_service_token, router as auth_router
from .ai.gemini_client import (
    AIAuthenticationError,
    AIConfigurationError,
    AIError,
    AIInputValidationError,
    AIModelUnavailableError,
    AIOutputValidationError,
    AITimeoutError,
    TOTAL_TIMEOUT_SECONDS,
    draft_support_followup,
    explain_proofgap,
    extract_email_evidence,
    extract_user_intent,
    generate_case_narration_text,
    get_email_provenance,
)
from .ai.schemas import EmailEvidenceExtraction, FollowupDraftOutput, UserIntentExtraction
from .db import health_check, is_rds_host, utc_now
from .followups import FINAL_CASE_STATES, GMAIL_CASE_SOURCES, claim_due, claim_is_active, run_result, settle_failure, start_run
from .gmail_contract import adapt_gmail_result_for_gemini, to_gemini_email_envelope, to_gemini_source_mode
from .mcp_bridge import ToolError, call_mcp
from .mcp_servers.gmail_live import has_live_gmail_config
from .proofgap.engine import MoneyFormatError, normalize_money
from .services.aws_storage import CaseStorage, StorageError, evidence_snapshot_json
from .services.elevenlabs_service import SpeechError, VoiceSettings, synthesize_narration
from .workflow_fixtures import fixture_evidence, fixture_explanation, fixture_intent, prompt_money

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger(__name__)
app = FastAPI(title="LifeAnchor", version="1.0")
app.include_router(auth_router)
MANUAL_WORKFLOW_TIMEOUT = 115
_provider_observations = {}


def _observe(service, succeeded):
    _provider_observations[service] = (succeeded, monotonic())


def _provider_status(service, configured):
    if not configured:
        return "unconfigured"
    observation = _provider_observations.get(service)
    if observation is None or monotonic() - observation[1] > 600:
        return "pending"
    return "connected" if observation[0] else "degraded"


@asynccontextmanager
async def _manual_workflow():
    try:
        async with asyncio.timeout(MANUAL_WORKFLOW_TIMEOUT) as budget:
            yield budget
    except TimeoutError:
        raise ApiError(504, "workflow_timeout", "The case workflow exceeded its time limit.") from None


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
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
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
    response.headers["X-Content-Type-Options"] = "nosniff"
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
        return call_mcp(server, tool, args, actor_id=str(user_id))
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
    except TimeoutExpired:
        raise ApiError(504, "tool_timeout", "The requested tool timed out. Try again.") from None
    except (ValueError, KeyError, IndexError, OSError, SubprocessError):
        raise ApiError(503, "tool_unavailable", "The requested tool is unavailable.") from None


def _archive_case(user_id, case_id, *, detail=None):
    if not os.getenv("S3_BUCKET", "").strip():
        return
    try:
        if detail is None:
            detail = _mcp("lifeledger", "get_case", user_id, {"case_id": case_id})
        case = detail["case"]
        digest = CaseStorage.open(user_id, case["id"]).archive_evidence_snapshot(case)
        if digest:
            _observe("s3", True)
    except (ApiError, StorageError):
        # Verification is already committed. An owned provenance request can
        # reconstruct the snapshot from PostgreSQL when storage is available.
        logger.warning("Evidence archive unavailable for case %s", case_id)
        _observe("s3", False)


def _require_demo_mail(user_id):
    mode = os.getenv("GMAIL_MODE", "demo")
    if mode == "live" and str(user_id) != os.getenv("GMAIL_MAILBOX_OWNER_ID"):
        raise ApiError(403, "forbidden", "Access to this mailbox is forbidden.")
    if mode != "demo":
        raise ApiError(503, "gmail_unavailable", "Live Gmail is unavailable.")


def _mail_mode(user_id):
    mode = os.getenv("GMAIL_MODE", "demo")
    if mode == "demo":
        return mode
    if mode == "live":
        if str(user_id) != os.getenv("GMAIL_MAILBOX_OWNER_ID"):
            raise ApiError(403, "forbidden", "Access to this mailbox is forbidden.")
        if has_live_gmail_config() and _evidence_mode() == "gemini":
            return mode
    raise ApiError(503, "gmail_unavailable", "The Gmail integration is unavailable.")


def _fixture_mail(request, user_id, tool, args, *, case_id=None, server="gmail_demo"):
    if server == "gmail_live":
        if _mail_mode(user_id) != "live":
            raise ApiError(503, "gmail_unavailable", "Live Gmail is unavailable.")
    else:
        _require_demo_mail(user_id)
    start = monotonic()
    log_args = {"server": server, "tool": tool, "case_id": case_id,
                "request_id": request.state.request_id, "source_ref": args.get("message_id")}
    try:
        result = _mcp(server, tool, user_id, args)
    except ApiError:
        try:
            _mcp("lifeledger", "record_mcp_tool_log", user_id, {
                **log_args, "status": "error", "duration_ms": int((monotonic() - start) * 1000),
            })
        except ApiError:
            logger.warning("MCP log unavailable for request %s", request.state.request_id)
        raise
    messages = result.get("messages") if isinstance(result, dict) else None
    _mcp("lifeledger", "record_mcp_tool_log", user_id, {
        **log_args, "status": "ok", "duration_ms": int((monotonic() - start) * 1000),
        "returned_count": len(messages) if isinstance(messages, list) and len(messages) <= 8 else None,
    })
    return result


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewCase(StrictRequest):
    title: str = Field(min_length=3, max_length=160)
    category: str = Field(default="personal", max_length=40)
    description: str = Field(default="", max_length=10000)
    due_at: str | None = Field(default=None, max_length=64)
    promised_at: str | None = Field(default=None, max_length=64)
    amount_minor: int | None = Field(default=None, strict=True, ge=0, le=2**63 - 1)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    order_id: str | None = Field(default=None, max_length=160)
    merchant: str | None = Field(default=None, max_length=240)
    source_type: Literal["manual"] = "manual"
    source_ref: str = Field(default="user", min_length=1, max_length=512)


class NaturalCase(StrictRequest):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=4000)]
    case_id: str | None = Field(default=None, min_length=1, max_length=40)


class CaseId(StrictRequest):
    case_id: str = Field(min_length=1, max_length=40)


class Followup(CaseId):
    scenario: str = Field(max_length=40)


class Review(CaseId):
    action_id: str = Field(min_length=1, max_length=40)
    decision: Literal["approve", "reject"]
    draft_text: str | None = Field(default=None, min_length=1, max_length=8000)


class FollowupQuery(StrictRequest):
    query_hint: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                                 pattern=r"^[A-Za-z0-9 ._-]+$")] | None = None


class FollowupSchedule(FollowupQuery):
    next_check_at: AwareDatetime | None = None


class DraftPreview(StrictRequest):
    draft_text: str | None = Field(default=None, min_length=1, max_length=8000)


class ApprovalDecision(DraftPreview):
    decision: Literal["approve", "reject"]


class ReceiptConfirmation(StrictRequest):
    confirmed: StrictBool


class SchedulerRun(StrictRequest):
    request_id: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
    limit: int = Field(default=25, strict=True, ge=1, le=100)


@app.get("/api/health")
def health():
    ok = health_check()["ok"]
    return JSONResponse(status_code=200 if ok else 503,
                        content={"ok": ok, "gmail_simulated": os.getenv("GMAIL_MODE", "demo") == "demo"})


@app.get("/api/state")
def state(user_id: CurrentUser):
    try:
        mail_mode = _mail_mode(user_id)
    except ApiError:
        mail_mode = "unavailable"
    mode = {"demo": ("fixture", "fixture_demo"), "live": ("live", "live_gmail"),
            "unavailable": ("unavailable", None)}[mail_mode]
    return {**_mcp("lifeledger", "get_cases", user_id),
            "gmail_mode": mode[0], "source_mode": mode[1],
            "mcp_mode": "JSON-RPC over stdio"}


@app.get("/api/integrations/status")
def integration_status(user_id: CurrentUser):
    try:
        activity = _mcp("lifeledger", "get_integration_activity", user_id)
    except ApiError:
        activity = None
    try:
        host = make_url(os.getenv("DATABASE_URL", "")).host
    except (ValueError, SQLAlchemyError):
        host = None
    rds = is_rds_host(host)
    database_ok = health_check()["ok"]
    mode = os.getenv("GMAIL_MODE", "demo")
    if mode == "demo":
        gmail = "demo"
    elif mode != "live" or not has_live_gmail_config():
        gmail = "unconfigured"
    elif str(user_id) != os.getenv("GMAIL_MAILBOX_OWNER_ID"):
        gmail = "restricted"
    else:
        last = (activity or {}).get("gmail_last_status")
        gmail = {"ok": "connected", "error": "degraded"}.get(last, "pending")
    gemini_configured = all(os.getenv(key) for key in ("GEMINI_API_KEY", "GEMINI_MODEL"))
    voice_configured = all(os.getenv(key) for key in ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"))
    scheduler_configured = len(os.getenv("INTERNAL_SERVICE_TOKEN", "").encode()) >= 32
    scheduled = bool((activity or {}).get("scheduled_attempt_observed"))
    return {"services": {
        "gemini": ("demo" if all(os.getenv(key, "fixture") == "fixture"
                                 for key in ("LIFEANCHOR_INTENT_MODE", "LIFEANCHOR_EVIDENCE_MODE"))
                   else _provider_status("gemini", gemini_configured)),
        "gmail": gmail, "lifeledger": "connected" if activity is not None else "degraded",
        "database": "connected" if database_ok else "degraded",
        "s3": _provider_status("s3", bool(os.getenv("S3_BUCKET"))),
        "n8n": ("connected" if scheduled else "pending") if scheduler_configured else "unconfigured",
        "elevenlabs": _provider_status("elevenlabs", voice_configured),
    }, "database_target": "aws_rds" if rds else "postgresql"}


@app.get("/api/cases")
def list_cases(user_id: CurrentUser):
    return {"cases": _mcp("lifeledger", "get_cases", user_id)["cases"]}


@app.get("/api/cases/{case_id}")
async def get_case(case_id: str, user_id: CurrentUser):
    async with _manual_workflow() as budget:
        detail = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": case_id})
        return await _manual_response(detail, budget)


@app.post("/api/cases/{case_id}/provenance")
def case_provenance(case_id: str, user_id: CurrentUser, _item: StrictRequest | None = None):
    case = _mcp("lifeledger", "get_case", user_id, {"case_id": case_id})["case"]
    if not os.getenv("S3_BUCKET", "").strip():
        snapshot = evidence_snapshot_json(case)
        if snapshot is None:
            raise ApiError(404, "provenance_missing", "This case has no evidence or verification snapshot.")
        return {"snapshot_json": snapshot, "sha256": sha256(snapshot.encode("utf-8")).hexdigest()}
    try:
        storage = CaseStorage.open(user_id, case["id"])
        digest = storage.archive_evidence_snapshot(case)
        if digest is None:
            raise ApiError(404, "provenance_missing", "This case has no evidence or verification snapshot.")
        download = storage.provenance_url(digest)
    except StorageError:
        _observe("s3", False)
        raise ApiError(503, "storage_unavailable", "Evidence storage is unavailable.") from None
    _observe("s3", True)
    return {"provenance_url": download.url, "sha256": digest, "expires_in": download.expires_in}


@app.post("/api/cases/{case_id}/explain-audio")
def explain_audio(case_id: str, user_id: CurrentUser, _item: StrictRequest | None = None):
    detail = _mcp("lifeledger", "get_case", user_id, {"case_id": case_id})
    case, proof = detail["case"], detail["proofgap"]
    simulated = case["source_type"] in GMAIL_CASE_SOURCES.values() or bool(proof and proof.get("simulated"))
    status = proof.get("verification_status") if proof else None
    response = {"audio_available": False, "verification_status": status, "simulated": simulated}
    if proof is None:
        return {**response, "text": "No verification result is available for this case yet.",
                "error_code": "proofgap_unavailable"}
    # Only the saved deterministic decision and the case category determine the
    # spoken explanation. No request text, raw evidence, or provider claims enter TTS.
    narration_proof = {**proof, "simulated": simulated,
                       "real_case_can_close": proof.get("real_case_can_close", False) and not simulated}
    try:
        text = generate_case_narration_text({"category": case["category"]}, narration_proof)
    except AIInputValidationError:
        return {**response, "text": "The saved verification result is available in the case details.",
                "error_code": "audio_unavailable"}
    try:
        voice = VoiceSettings.from_env()
        storage = CaseStorage.open(user_id, case["id"])
        narration_hash = voice.narration_hash(text)
        download = storage.cached_audio(narration_hash)
        _observe("s3", True)
        cached = download is not None
        if not cached:
            audio = synthesize_narration(text, voice)
            _observe("elevenlabs", True)
            download = storage.upload_audio_and_sign(narration_hash, audio)
    except (SpeechError, StorageError) as exc:
        if isinstance(exc, SpeechError):
            _observe("elevenlabs", False)
        else:
            _observe("s3", False)
        return {**response, "text": text, "error_code": "audio_unavailable"}
    return {**response, "audio_available": True, "audio_url": download.url, "text": text,
            "expires_in": download.expires_in, "cached": cached}


@app.post("/api/cases")
async def create_case(request: Request, item: NewCase | NaturalCase, user_id: CurrentUser):
    async with _manual_workflow() as budget:
        if isinstance(item, NewCase):
            return await run_in_threadpool(_mcp, "lifeledger", "create_life_case", user_id, item.model_dump())
        mode = _mail_mode(user_id)
        existing = None
        if item.case_id:
            existing = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": item.case_id})
            _require_case_mail_mode(existing["case"], mode)
        intent, intent_source = await _extract_intent(item.prompt)
        return await _track_request(request, item, user_id, intent, intent_source, existing, budget, mode)


async def _extract_intent(prompt: str):
    mode = os.getenv("LIFEANCHOR_INTENT_MODE", "fixture")
    if mode == "fixture":
        return fixture_intent(prompt), "fixture"
    if mode != "gemini":
        raise ApiError(503, "intent_unavailable", "The intent provider is unavailable.")
    try:
        extraction = UserIntentExtraction.model_validate(await extract_user_intent(prompt))
        _observe("gemini", True)
        return extraction, "gemini"
    except AIInputValidationError:
        raise ApiError(422, "invalid_prompt", "Enter a valid responsibility request.") from None
    except (AIOutputValidationError, ValidationError):
        _observe("gemini", False)
        raise ApiError(502, "intent_invalid_output", "The intent provider returned an invalid result.") from None
    except AITimeoutError:
        _observe("gemini", False)
        raise ApiError(504, "intent_timeout", "Intent extraction timed out. Try again.") from None
    except AIError:
        _observe("gemini", False)
        raise ApiError(503, "intent_unavailable", "The intent provider is unavailable.") from None


def _require_case_mail_mode(case, mode):
    if case["source_type"] != GMAIL_CASE_SOURCES[mode]:
        raise ApiError(409, "source_mode_conflict", "The mailbox mode does not match the saved case.")


def _order(raw):
    # A leading # in a numeric order mention is a presentation marker in this fixture.
    return raw[1:] if raw and re.fullmatch(r"#[0-9]+", raw) else raw


async def _evidence_row(envelope, extraction):
    try:
        provenance = get_email_provenance(envelope)
    except AIInputValidationError:
        raise ApiError(502, "gmail_invalid_output", "The Gmail message provenance is invalid.") from None
    try:
        if extraction == "gemini":
            claim = EmailEvidenceExtraction.model_validate(await extract_email_evidence(envelope))
            _observe("gemini", True)
        else:
            claim = fixture_evidence(provenance.message_id)
        money = normalize_money(claim.amount, claim.currency) if claim.amount is not None and claim.currency else None
    except (AIInputValidationError, AIOutputValidationError, ValidationError, KeyError, MoneyFormatError):
        if extraction == "gemini":
            _observe("gemini", False)
        raise ApiError(502, "evidence_invalid_output", "The evidence did not match the extraction contract.") from None
    except AITimeoutError:
        _observe("gemini", False)
        raise ApiError(504, "evidence_timeout", "Evidence extraction timed out.") from None
    except (AIAuthenticationError, AIConfigurationError, AIModelUnavailableError):
        _observe("gemini", False)
        raise ApiError(503, "evidence_configuration", "The evidence provider is unavailable.") from None
    except AIError:
        _observe("gemini", False)
        raise ApiError(503, "evidence_unavailable", "The evidence provider is unavailable.") from None
    kind = {
        "merchant_refund_issued": "merchant_refund_claim",
        "return_accepted": "return_accepted",
        "bank_credit_alert": "bank_credit_alert",
    }.get(claim.email_type, "other")
    return {
        "source_mode": provenance.source_mode, "source_ref": provenance.message_id,
        "sender_domain": provenance.sender_domain, "gmail_provenance": provenance.to_dict(),
        "evidence_type": kind, "order_id": _order(claim.order_id),
        "amount_minor": money.minor_units if money else None, "currency": money.currency if money else None,
        "txn_ref": claim.txn_ref, "event_at": f"{claim.event_date.isoformat()}T00:00:00Z" if claim.event_date else None,
        "promised_date": claim.promised_date.isoformat() if claim.promised_date else None,
    }


def _evidence_mode():
    mode = os.getenv("LIFEANCHOR_EVIDENCE_MODE", "fixture")
    if mode not in {"fixture", "gemini"}:
        raise ApiError(503, "evidence_configuration", "The evidence provider is unavailable.")
    return mode


def _mail_result(result, mode):
    if (not isinstance(result, dict) or result.get("simulated") is not (mode == "fixture_demo")
            or to_gemini_source_mode(result.get("source_mode"), simulated=result["simulated"]) != mode):
        raise ValueError("Mailbox source mismatch")
    return result


async def _collect_evidence(request, user_id, order, *, followup, case_id=None, query_hint=None,
                            extraction="fixture", server="gmail_demo", saved_refs=()):
    if not order or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._#/-]{0,127}", order):
        return []
    live = server == "gmail_live"
    mode = "live_gmail" if live else "fixture_demo"
    canonical = server != "gmail_demo"
    search, read = ("search_messages", "get_message") if canonical else ("search_emails", "get_email_details")
    if live:
        query = f'"{order}"'
    elif canonical:
        query = f"order #{order}" + ("" if followup else " return accepted")
    else:
        purpose = "refund followup" if followup else "return accepted"
        query = f"order {order} {purpose}"
    if query_hint:
        query += f" {query_hint}"
    found = await run_in_threadpool(_fixture_mail, request, user_id, search,
                                    {"query": query, "max_results": 5}, case_id=case_id, server=server)
    try:
        messages = _mail_result(found, mode).get("messages")
        if not isinstance(messages, list) or len(messages) > 5 or not all(isinstance(hit, dict) for hit in messages):
            raise ValueError("Invalid search results")
        if canonical and not live and followup and not query_hint:
            # Continue the saved return conversation. A supplied hint searches
            # the rest of the anchored demo corpus, including partial refunds.
            thread_id = next((hit.get("thread_id") for hit in messages if hit.get("message_id") in saved_refs
                              and hit.get("thread_id")), None)
            if thread_id:
                messages = [hit for hit in messages if hit.get("thread_id") == thread_id]
        refs = list(dict.fromkeys(hit.get("message_id") for hit in messages))
        if not all(isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", ref) for ref in refs):
            raise ValueError("Invalid message reference")
    except (ValueError, TypeError):
        raise ApiError(502, "gmail_invalid_output", "The Gmail tool returned an invalid search result.") from None
    envelopes = []
    for ref in refs:
        detail = await run_in_threadpool(_fixture_mail, request, user_id, read,
                                         {"message_id": ref}, case_id=case_id, server=server)
        try:
            _mail_result(detail, mode)
            if canonical:
                if detail.get("found") is not True or not isinstance(detail.get("message"), dict):
                    raise ValueError("Message missing")
                envelope = adapt_gmail_result_for_gemini(detail)["message"]
            else:
                envelope = to_gemini_email_envelope(detail)
            if envelope["message_id"] != ref or envelope["source_mode"] != mode:
                raise ValueError("Source mismatch")
        except (ValueError, TypeError):
            raise ApiError(502, "gmail_invalid_output", "The Gmail tool returned invalid message details.") from None
        envelopes.append(envelope)

    # The bounded batch spends one Gemini retry window. Cancel siblings if the
    # request expires or a message fails validation so partial claims never write.
    tasks = [asyncio.create_task(_evidence_row(envelope, extraction)) for envelope in envelopes]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _collect_fixture_evidence(request, user_id, order, **options):
    """The scheduler keeps its existing synchronous worker and demo mailbox."""
    return asyncio.run(_collect_evidence(request, user_id, order, **options))


async def _manual_evidence(request, user_id, order, *, case=None, case_id=None, query_hint=None, extraction, mode):
    refs = {row["source_ref"] for row in case["evidence"] if row["type"] == "return_accepted"} if case else ()
    server = "gmail_live" if mode == "live" else ("gmail" if extraction == "gemini" else "gmail_demo")
    return await _collect_evidence(request, user_id, order, followup=case is not None, case_id=case_id,
                                   query_hint=query_hint, extraction=extraction, server=server, saved_refs=refs)


def _workflow_response(detail, *, intent_source=None):
    proof = detail.get("proofgap")
    case = detail["case"]
    if proof and "observation_time_conflict" in proof["reasons"]:
        logger.warning("ProofGap clock discrepancy for %s: %s", case["id"], proof["reasons"])
    simulated = case["source_type"] in GMAIL_CASE_SOURCES.values() or bool(proof and proof["simulated"])
    source_modes = {GMAIL_CASE_SOURCES["demo"]: "fixture_demo", GMAIL_CASE_SOURCES["live"]: "live_gmail"}
    return {
        **detail, "case_id": case["id"], "status": case["status"],
        "case_status": case["status"], "verification_status": proof["verification_status"] if proof else None,
        "decision": proof["verification_status"] if proof else None, "missing": proof["missing_proof"] if proof else [],
        "evidence": case["evidence"], "timeline": case["timeline"],
        "source_mode": source_modes.get(case["source_type"]),
        "simulated": simulated,
        "explanation": fixture_explanation(proof),
        "integrations": {"intent": intent_source, "evidence": "fixture" if proof else None,
                         "explanation": "fixture_template" if proof else None},
    }


async def _manual_response(detail, budget, *, intent_source=None, evidence_source=None):
    response = _workflow_response(detail, intent_source=intent_source)
    proof = detail.get("proofgap")
    if not proof:
        return response
    if evidence_source:
        response["integrations"]["evidence"] = evidence_source
    use_provider = os.getenv("LIFEANCHOR_EVIDENCE_MODE", "fixture") == "gemini"
    remaining = budget.when() - asyncio.get_running_loop().time() - 0.25
    try:
        if use_provider and remaining > 0:
            async with asyncio.timeout(min(remaining, TOTAL_TIMEOUT_SECONDS)):
                response["explanation"] = await explain_proofgap(detail["case"], proof)
            response["integrations"]["explanation"] = "member1"
        else:
            response["explanation"] = await explain_proofgap(detail["case"], proof, use_provider=False)
            response["integrations"]["explanation"] = "member1_template"
    except (AIError, TimeoutError):
        pass  # The persisted result already has a deterministic explanation.
    return response


async def _apply_mail_check(request, user_id, case_id, evidence, mode):
    tool = "apply_live_evidence" if mode == "live" else "apply_fixture_evidence"
    detail = await run_in_threadpool(_mcp, "lifeledger", tool, user_id, {
        "case_id": case_id, "evidence": evidence, "request_id": request.state.request_id,
    })
    await run_in_threadpool(_archive_case, user_id, case_id, detail=detail)
    return detail


async def _track_request(request, item, user_id, intent, intent_source, existing, budget, mode):
    category = intent.responsibility_type if intent.responsibility_type in {"refund", "application"} else "personal"
    order = _order(intent.order_id)
    money = prompt_money(item.prompt, intent.expected_amount) if intent.expected_amount is not None else None
    if existing:
        case = existing["case"]
        if order and order != case["order_id"]:
            raise ApiError(409, "case_intent_conflict", "The request refers to a different order.")
        if (money is not None and case["amount_minor"] is not None
                and (money.minor_units, money.currency) != (case["amount_minor"], case["currency"])):
            raise ApiError(409, "case_intent_conflict", "The request conflicts with the saved refund amount.")
        order, category = case["order_id"], case["category"]
        if case["verification_status"] in FINAL_CASE_STATES:
            return await _manual_response(existing, budget, intent_source=intent_source)
    extraction = _evidence_mode()
    evidence = await _manual_evidence(request, user_id, order, case=existing["case"] if existing else None,
                                      case_id=item.case_id, extraction=extraction, mode=mode) if category == "refund" else []
    if existing:
        detail = await _apply_mail_check(request, user_id, item.case_id, evidence, mode)
    else:
        field = "live_evidence" if mode == "live" else "fixture_evidence"
        detail = await run_in_threadpool(_mcp, "lifeledger", "create_life_case", user_id, {
            "title": item.prompt[:160], "category": category, "order_id": order,
            "amount_minor": money.minor_units if money else None, "currency": money.currency if money else None,
            "due_at": intent.deadline.isoformat() if intent.deadline else None,
            "source_type": GMAIL_CASE_SOURCES[mode], "source_ref": "user",
            field: evidence, "request_id": request.state.request_id,
        })
        await run_in_threadpool(_archive_case, user_id, detail["case"]["id"], detail=detail)
    return await _manual_response(detail, budget, intent_source=intent_source,
                                  evidence_source=extraction if evidence else None)


@app.post("/api/cases/{case_id}/evidence/check")
async def check_case_evidence(request: Request, case_id: str, user_id: CurrentUser, item: FollowupQuery | None = None):
    async with _manual_workflow() as budget:
        detail = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": case_id})
        case = detail["case"]
        mode = _mail_mode(user_id)
        _require_case_mail_mode(case, mode)
        if case["verification_status"] in FINAL_CASE_STATES:
            return await _manual_response(detail, budget)
        extraction = _evidence_mode()
        evidence = await _manual_evidence(request, user_id, case["order_id"], case=case, case_id=case_id,
                                          query_hint=item.query_hint if item else None,
                                          extraction=extraction, mode=mode) if case["category"] == "refund" else []
        detail = await _apply_mail_check(request, user_id, case_id, evidence, mode)
        return await _manual_response(detail, budget, evidence_source=extraction if evidence else None)


@app.post("/api/cases/{case_id}/evidence/{evidence_id}/verify")
def verify_case_evidence(case_id: str, evidence_id: str, user_id: CurrentUser, _item: StrictRequest | None = None):
    case = _mcp("lifeledger", "get_case", user_id, {"case_id": case_id})["case"]
    tool = "verify_live_evidence" if case["source_type"] == GMAIL_CASE_SOURCES["live"] else "verify_fixture_evidence"
    result = _mcp("lifeledger", tool, user_id, {"case_id": case_id, "evidence_id": evidence_id})
    _archive_case(user_id, case_id)
    return result


@app.post("/api/cases/{case_id}/approvals", status_code=201)
async def create_approval(case_id: str, user_id: CurrentUser, item: DraftPreview | None = None):
    async with _manual_workflow():
        draft_text = item.draft_text if item else None
        subject = None
        source = "user" if draft_text else "fixture_template"
        if draft_text is None:
            detail = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": case_id})
            proof = detail.get("proofgap")
            if proof:
                try:
                    draft = FollowupDraftOutput.model_validate(
                        await draft_support_followup(detail["case"], proof["missing_proof"]),
                    )
                except (AIError, ValidationError):
                    raise ApiError(503, "draft_unavailable", "The case draft could not be prepared.") from None
                if draft.body is None:
                    raise ApiError(409, "draft_unavailable", "There is no follow-up draft for this case.")
                subject, draft_text, source = draft.subject, draft.body, "member1"
        result = await run_in_threadpool(_mcp, "lifeledger", "prepare_followup_draft", user_id,
                                         {"case_id": case_id, "draft_text": draft_text})
        return {**result, "approval_id": result["action_id"], "draft_text": result["body"],
                "draft_source": source, "subject": subject}


@app.post("/api/cases/{case_id}/approvals/{approval_id}/decision")
def decide_approval(case_id: str, approval_id: str, item: ApprovalDecision, user_id: CurrentUser):
    return _mcp("lifeledger", "review_draft", user_id,
                {"case_id": case_id, "action_id": approval_id, **item.model_dump()})


@app.post("/api/cases/{case_id}/confirm-receipt")
async def confirm_receipt(case_id: str, item: ReceiptConfirmation, user_id: CurrentUser):
    if item.confirmed is not True:
        raise ApiError(422, "confirmation_required", "Explicit confirmation is required.")
    async with _manual_workflow() as budget:
        detail = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": case_id})
        if detail["case"]["source_type"] not in GMAIL_CASE_SOURCES.values():
            raise ApiError(409, "source_mode_conflict", "This case has no linked mailbox evidence.")
        result = await run_in_threadpool(_mcp, "lifeledger", "verify_completion", user_id,
                                         {"case_id": case_id, "user_confirmed": True})
        detail = await run_in_threadpool(_mcp, "lifeledger", "get_case", user_id, {"case_id": case_id})
        if result["verified"]:
            await run_in_threadpool(_archive_case, user_id, case_id, detail=detail)
        return {**await _manual_response(detail, budget), "verified": result["verified"]}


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
    _archive_case(user_id, result["case_id"])
    return {**result, "source": email, "simulated": True}


@app.post("/api/demo/check")
def check(request: Request, item: Followup, user_id: CurrentUser):
    _mcp("lifeledger", "get_case", user_id, {"case_id": item.case_id})
    email = _fixture_mail(request, user_id, "check_refund_update", {"scenario": item.scenario},
                          case_id=item.case_id)["email"]
    result = _mcp("lifeledger", "record_followup_check", user_id,
                  {"case_id": item.case_id, "email": email})
    _archive_case(user_id, item.case_id)
    return result


@app.post("/api/demo/draft")
def draft(item: CaseId, user_id: CurrentUser):
    return _mcp("lifeledger", "prepare_followup_draft", user_id, item.model_dump())


@app.post("/api/demo/review")
def review(item: Review, user_id: CurrentUser):
    return _mcp("lifeledger", "review_draft", user_id, item.model_dump())


@app.post("/api/demo/verify")
def verify(item: CaseId, user_id: CurrentUser):
    result = _mcp("lifeledger", "verify_completion", user_id, {"case_id": item.case_id, "user_confirmed": True})
    if result["verified"]:
        _archive_case(user_id, item.case_id)
    return result


@app.post("/api/demo/reset")
def reset(user_id: CurrentUser, _item: StrictRequest | None = None):
    return _mcp("lifeledger", "reset_demo", user_id)


@app.post("/api/cases/{case_id}/followups", status_code=202)
def queue_followup(
    case_id: str, user_id: CurrentUser,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")],
    item: FollowupSchedule | None = None,
):
    due_at = item.next_check_at if item and item.next_check_at else utc_now()
    return _mcp("lifeledger", "create_followup_job", user_id, {
        "case_id": case_id, "idempotency_key": key, "next_check_at": due_at.astimezone(timezone.utc).isoformat(),
        "query_hint": item.query_hint if item else None,
    })


@app.get("/api/cases/{case_id}/followups")
def list_followups(case_id: str, user_id: CurrentUser):
    return _mcp("lifeledger", "get_followup_jobs", user_id, {"case_id": case_id})


@app.post("/api/cases/{case_id}/followups/{job_id}/cancel")
def cancel_followup(case_id: str, job_id: UUID, user_id: CurrentUser):
    return _mcp("lifeledger", "cancel_followup_job", user_id, {"case_id": case_id, "job_id": str(job_id)})


def _run_followup_job(request, claim, mode="demo"):
    try:
        if not claim_is_active(claim):
            settle_failure(claim, "job_error")
            return
        extraction = _evidence_mode()
        options = {"followup": True, "case_id": claim.case_ref, "query_hint": claim.query_hint, "extraction": extraction}
        if mode == "live":
            evidence = asyncio.run(_collect_evidence(request, claim.user_id, claim.order_id, server="gmail_live", **options))
        else:
            evidence = _collect_fixture_evidence(request, claim.user_id, claim.order_id, **options)
        result = _mcp("lifeledger", "finish_followup_attempt", claim.user_id, {
            "case_id": claim.case_ref, "job_id": str(claim.job_id), "attempt_id": str(claim.attempt_id),
            "request_id": request.state.request_id, "evidence": evidence, "extraction": extraction,
        })
        if result["status"] == "succeeded":
            _archive_case(claim.user_id, claim.case_ref)
    except ApiError as exc:
        settle_failure(claim, exc.code)
    except SQLAlchemyError:
        settle_failure(claim, "database_unavailable")
    except Exception as exc:
        logger.error("Follow-up %s failed with %s", claim.job_id, type(exc).__name__)
        settle_failure(claim, "job_error")


def _run_followup_batch(request, item, mode, owner_id):
    run_id, inserted = start_run(item.request_id)
    if inserted:
        start = monotonic()
        for _ in range(item.limit):
            found, claim = claim_due(run_id, source=GMAIL_CASE_SOURCES[mode], owner_id=owner_id)
            if not found:
                break
            if claim is not None:
                _run_followup_job(request, claim, mode)
            if monotonic() - start >= 30:
                break
    return run_result(run_id)


@app.post(
    "/api/internal/followups/run", dependencies=[Depends(require_service_token)],
    openapi_extra={"requestBody": {"required": True,
                                  "content": {"application/json": {"schema": SchedulerRun.model_json_schema()}}}},
)
async def run_followups(request: Request):
    # Authenticate before decoding the caller's body, including malformed JSON.
    try:
        item = SchedulerRun.model_validate(await request.json())
    except ValueError:
        raise ApiError(422, "invalid_request", "Check the request fields and try again.") from None
    owner = None
    if os.getenv("GMAIL_MODE", "demo") == "live":
        try:
            owner = UUID(os.getenv("GMAIL_MAILBOX_OWNER_ID", ""))
        except ValueError:
            raise ApiError(503, "gmail_unavailable", "Live Gmail is unavailable.") from None
    mode = _mail_mode(owner)
    return await run_in_threadpool(_run_followup_batch, request, item, mode, owner)


@app.get("/")
def index():
    return FileResponse(ROOT / "frontend" / "index.html", headers={
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "media-src https: 'self'; object-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        ),
        "Referrer-Policy": "no-referrer",
    })


app.mount("/assets", StaticFiles(directory=ROOT / "frontend" / "assets", check_dir=False), name="assets")
