"""LifeLedger MCP server backed by the configured PostgreSQL database."""

import json
import sys
import uuid
from dataclasses import replace
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from backend.db import (
    Case,
    DraftApproval,
    EvidenceItem,
    FollowupAttempt,
    FollowupJob,
    McpToolLog,
    OwnershipError,
    User,
    append_case_evidence,
    enqueue_case_followup,
    owned_case,
    transaction,
)
from backend.followups import (
    ACTIVE_JOB_STATES,
    FINAL_CASE_STATES,
    GMAIL_CASE_SOURCES,
    begin_completion,
    cancel_case_jobs,
    cancel_job,
    complete_claim,
    sync_case_schedule,
)
from backend.proofgap.engine import (
    AuthenticationAuthority,
    CaseExpectation,
    Evidence,
    EvidenceFacts,
    EvidenceKind,
    EvidenceSource,
    Money,
    OwnerConfirmation,
    SenderAuthentication,
    SourceMode,
    VerificationPolicy,
    VerificationStatus,
    normalize_money,
    verify_refund,
)

_ZERO_DECIMAL_CURRENCIES = {
    "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF",
    "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF",
}
_THREE_DECIMAL_CURRENCIES = {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}
_DECISION_STATES = {
    "RETURN_ACKNOWLEDGED": "waiting",
    "CLAIMED_PROCESSING": "claimed_processing",
    "INSUFFICIENT_EVIDENCE": "insufficient_evidence",
    "DISCREPANCY_FLAGGED": "discrepancy_flagged",
    "REJECTED_MATCH": "rejected_match",
    "CREDIT_CORROBORATED": "credit_corroborated",
}

CaseRef = Annotated[str, Field(min_length=1, max_length=40)]
SourceRef = Annotated[str, Field(min_length=1, max_length=512)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
MinorAmount = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
ReasonCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
RequestId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseArgs(EmptyArgs):
    case_id: CaseRef


MailVerdict = Literal["pass", "fail", "neutral", "none", "softfail", "temperror", "permerror", "policy", "unknown"]


class MailAuth(EmptyArgs):
    spf: MailVerdict | None = None
    dkim: MailVerdict | None = None
    dmarc: MailVerdict | None = None


class GmailProvenance(EmptyArgs):
    message_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")]
    source_mode: Literal["fixture_demo", "live_gmail"]
    date: Annotated[str, Field(max_length=128)] | None
    from_address: Annotated[str, Field(max_length=512)] | None = Field(alias="from")
    sender_domain: Annotated[str, Field(max_length=253)] | None
    authentication_results: Annotated[str, Field(max_length=4000)] | dict | None


class EvidenceData(EmptyArgs):
    evidence_type: Literal["return_accepted", "merchant_refund_claim", "bank_credit_alert", "other"]
    source_mode: Literal["fixture_demo", "live_gmail", "manual"]
    source_ref: SourceRef
    sender_domain: Annotated[str, Field(max_length=255)] | None = None
    authentication_results: MailAuth | None = None
    gmail_provenance: GmailProvenance | None = None
    order_id: Annotated[str, Field(max_length=160)] | None = None
    amount_minor: MinorAmount | None = None
    currency: Currency | None = None
    txn_ref: Annotated[str, Field(max_length=255)] | None = None
    event_at: AwareDatetime | None = None
    evidence_quote: Annotated[str, Field(max_length=500)] | None = None
    provenance_key: Annotated[str, Field(min_length=1, max_length=1024)] | None = None
    provenance_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class FixtureEvidence(EvidenceData):
    source_mode: Literal["fixture_demo"]
    promised_date: date | None = None


class LiveEvidence(EvidenceData):
    source_mode: Literal["live_gmail"]
    gmail_provenance: GmailProvenance
    promised_date: date | None = None


class CreateCaseArgs(EmptyArgs):
    title: Annotated[str, Field(min_length=3, max_length=160)]
    category: Annotated[str, Field(max_length=40)] = "personal"
    description: Annotated[str, Field(max_length=10000)] = ""
    amount: Annotated[Decimal, Field(ge=0)] | None = None
    amount_minor: MinorAmount | None = None
    currency: Currency | None = None
    order_id: Annotated[str, Field(max_length=160)] | None = None
    merchant: Annotated[str, Field(max_length=240)] | None = None
    source_ref: SourceRef = "user"
    source_type: Annotated[str, Field(max_length=80)] = "manual"
    due_at: Annotated[str, Field(max_length=64)] | None = None
    promised_at: Annotated[str, Field(max_length=64)] | None = None
    next_check_at: AwareDatetime | None = None
    initial_evidence: EvidenceData | None = None
    fixture_evidence: list[FixtureEvidence] | None = Field(default=None, max_length=5)
    live_evidence: list[LiveEvidence] | None = Field(default=None, max_length=5)
    request_id: RequestId | None = None


class AppendEvidenceArgs(CaseArgs):
    evidence: EvidenceData


class ApplyFixtureArgs(CaseArgs):
    evidence: list[FixtureEvidence] = Field(max_length=5)
    request_id: RequestId


class ApplyLiveArgs(CaseArgs):
    evidence: list[LiveEvidence] = Field(max_length=5)
    request_id: RequestId


class FollowupJobArgs(CaseArgs):
    job_id: uuid.UUID


class FinishFollowupArgs(ApplyFixtureArgs):
    evidence: list[FixtureEvidence | LiveEvidence] = Field(max_length=5)
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    extraction: Literal["fixture", "gemini"] = "fixture"


class VerifyFixtureArgs(CaseArgs):
    evidence_id: uuid.UUID


class CaseStateArgs(CaseArgs):
    status: Literal["open", "waiting"]
    reason_code: ReasonCode


class VerificationArgs(CaseArgs):
    decision: Literal["RETURN_ACKNOWLEDGED", "CLAIMED_PROCESSING", "INSUFFICIENT_EVIDENCE",
                      "DISCREPANCY_FLAGGED", "REJECTED_MATCH"]
    reason_code: ReasonCode
    evidence_ids: list[uuid.UUID] = Field(default_factory=list, max_length=25)


class FixtureMail(EmptyArgs):
    id: SourceRef
    order_id: Annotated[str, Field(max_length=160)]
    amount: Annotated[Decimal, Field(ge=0)]
    status: Literal["issued"] = "issued"


class FixtureFollowupArgs(CaseArgs):
    email: FixtureMail | None = None


class DraftArgs(CaseArgs):
    draft_text: Annotated[str, Field(min_length=1, max_length=8000)] | None = None


class ReviewArgs(CaseArgs):
    action_id: CaseRef
    decision: Literal["approve", "reject"]
    draft_text: Annotated[str, Field(min_length=1, max_length=8000)] | None = None


class ConfirmArgs(CaseArgs):
    user_confirmed: bool = Field(default=False, strict=True)


class QueueArgs(CaseArgs):
    idempotency_key: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")]
    next_check_at: AwareDatetime
    query_hint: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9 ._-]+$")] | None = None


class LogArgs(EmptyArgs):
    case_id: CaseRef | None = None
    server: Literal["gmail_demo", "gmail", "gmail_live"]
    tool: Literal["search_return_email", "check_refund_update", "search_emails", "get_email_details",
                  "search_messages", "get_message"]
    status: Literal["ok", "error"]
    request_id: RequestId | None = None
    duration_ms: Annotated[int, Field(ge=0, le=2**31 - 1)] | None = None
    source_ref: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")] | None = None
    returned_count: Annotated[int, Field(ge=0, le=8)] | None = None


TOOL_INPUTS = {
    "get_cases": EmptyArgs, "get_case": CaseArgs, "create_life_case": CreateCaseArgs,
    "get_integration_activity": EmptyArgs,
    "append_evidence": AppendEvidenceArgs, "update_case_state": CaseStateArgs,
    "apply_fixture_evidence": ApplyFixtureArgs, "apply_live_evidence": ApplyLiveArgs,
    "verify_fixture_evidence": VerifyFixtureArgs, "verify_live_evidence": VerifyFixtureArgs,
    "record_verification_decision": VerificationArgs, "record_followup_check": FixtureFollowupArgs,
    "prepare_followup_draft": DraftArgs, "review_draft": ReviewArgs,
    "verify_completion": ConfirmArgs, "record_mcp_tool_log": LogArgs,
    "create_followup_job": QueueArgs, "get_followup_jobs": CaseArgs, "cancel_followup_job": FollowupJobArgs,
    "finish_followup_attempt": FinishFollowupArgs, "reset_demo": EmptyArgs,
}


class ConflictError(Exception):
    """The requested change conflicts with an existing durable record."""


def _minor_unit_scale(currency):
    exponent = 0 if currency in _ZERO_DECIMAL_CURRENCIES else 3 if currency in _THREE_DECIMAL_CURRENCIES else 2
    return Decimal(10) ** exponent


def now() -> datetime:
    return datetime.now(timezone.utc)


def _as_datetime(value):
    if value is None or isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time.min)
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result is not None and result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result


def _major_amount(amount_minor, currency):
    if amount_minor is None:
        return None
    amount = Decimal(amount_minor) / _minor_unit_scale(currency)
    return int(amount) if amount == amount.to_integral_value() else format(amount, "f")


def _evidence_dict(row: EvidenceItem) -> dict:
    return {
        "evidence_id": str(row.id),
        "source_ref": row.source_ref,
        "source_mode": row.source_mode,
        "type": row.evidence_type,
        "observed_at": row.created_at.isoformat(),
        "event_at": row.event_at.isoformat() if row.event_at else None,
        "sender_domain": row.sender_domain,
        "order_id": row.order_id,
        "amount_minor": row.amount_minor,
        "amount_decimal": str(_major_amount(row.amount_minor, row.currency)) if row.amount_minor is not None else None,
        "currency": row.currency,
        "txn_ref": row.txn_ref,
        "provenance_key": row.provenance_key,
        "provenance_sha256": row.provenance_sha256,
    }


def _job_dict(row: FollowupJob) -> dict:
    return {
        "job_id": str(row.id), "status": row.status, "attempts": row.attempts,
        "next_check_at": row.next_check_at.isoformat(), "created_at": row.created_at.isoformat(),
        "last_attempt_at": row.last_attempt_at.isoformat() if row.last_attempt_at else None,
        "last_error_code": row.last_error_code,
        "query_hint": row.query_hint,
    }


def _case_dict(session, item: Case) -> dict:
    evidence = session.scalars(
        select(EvidenceItem).where(EvidenceItem.case_id == item.id, EvidenceItem.user_id == item.user_id)
        .order_by(EvidenceItem.created_at)
    ).all()
    status = "resolved" if item.status == "user_confirmed_resolved" else item.status
    return {
        "id": item.case_ref,
        "title": item.title,
        "category": item.category,
        "description": item.description,
        "status": status,
        "verification_status": item.status,
        "amount": _major_amount(item.amount_minor, item.currency),
        "amount_minor": item.amount_minor,
        "amount_decimal": str(_major_amount(item.amount_minor, item.currency)) if item.amount_minor is not None else None,
        "currency": item.currency,
        "order_id": item.order_id,
        "merchant": item.merchant,
        "source_ref": item.source_ref,
        "source_type": item.source_type,
        "simulated": item.source_type in GMAIL_CASE_SOURCES.values(),
        "due_at": item.due_at.isoformat() if item.due_at else None,
        "promised_at": item.promised_at.isoformat() if item.promised_at else None,
        "next_check_at": item.next_check_at.isoformat() if item.next_check_at else None,
        "user_confirmed": int(item.user_confirmed),
        "evidence": [_evidence_dict(row) for row in evidence],
        "timeline": item.timeline or [],
    }


def _trace_dict(log: McpToolLog) -> dict:
    return {"at": log.created_at.isoformat(), "server": log.server_name, "tool": log.tool_name,
            "status": log.status, "fixture": log.source_mode == "fixture_demo", "request_id": log.request_id,
            "duration_ms": log.duration_ms, "summary": log.summary}


def _case_detail(session, item: Case) -> dict:
    decisions = [event for event in reversed(item.timeline) if event.get("kind") == "verification"]
    proof = next((event["proofgap"] for event in decisions if "proofgap" in event), None)
    request_ids = [event["request_id"] for event in decisions if event.get("request_id")][:40]
    trace = session.scalars(select(McpToolLog).where(McpToolLog.user_id == item.user_id, or_(
        McpToolLog.case_id == item.id,
        McpToolLog.case_id.is_(None) & McpToolLog.request_id.in_(request_ids),
    )).order_by(McpToolLog.created_at.desc()).limit(40)).all()
    job = session.scalar(select(FollowupJob).where(
        FollowupJob.case_id == item.id, FollowupJob.user_id == item.user_id,
        FollowupJob.status.in_(ACTIVE_JOB_STATES),
    ).order_by(FollowupJob.next_check_at).limit(1))
    approvals = session.scalars(select(DraftApproval).where(
        DraftApproval.case_id == item.id, DraftApproval.user_id == item.user_id,
    ).order_by(DraftApproval.created_at.desc())).all()
    return {"case": _case_dict(session, item), "proofgap": proof,
            "trace": [_trace_dict(log) for log in trace], "due_job": _job_dict(job) if job else None,
            "approvals": [{"id": draft.approval_ref, "body": draft.draft_text, "status": draft.status}
                          for draft in approvals]}


def _event(item: Case, label: str, detail: str, **metadata) -> None:
    timeline = list(item.timeline or [])
    timeline.append({"time": now().isoformat(), "label": label, "detail": detail, **metadata})
    item.timeline = timeline


def _record_log(session, tool_name, user_id, case_id=None, status="ok", summary=None, *, source_mode=None):
    session.add(
        McpToolLog(
            user_id=user_id,
            case_id=case_id,
            server_name="lifeledger",
            tool_name=tool_name,
            source_mode=source_mode,
            status=status,
            summary=summary or {},
        )
    )


def _append_evidence(session, case, evidence):
    if (evidence["amount_minor"] is None) != (evidence["currency"] is None):
        raise ValueError("Supply amount and currency together")
    provenance = evidence.get("gmail_provenance")
    if provenance is not None and (
        provenance["message_id"] != evidence["source_ref"] or provenance["source_mode"] != evidence["source_mode"]
        or provenance["sender_domain"] != evidence["sender_domain"]
    ):
        raise ValueError("Gmail provenance must match the evidence source")
    row, inserted = append_case_evidence(session, case, evidence)
    if inserted:
        _event(case, "Evidence appended", "A source was recorded for this case.",
               kind="evidence", evidence_id=str(row.id), source_mode=row.source_mode)
    return row, inserted


def _record_decision(case, decision, status, reason_code, evidence_ids, **metadata):
    previous = case.status
    if previous not in FINAL_CASE_STATES:
        case.status = status
        if status in FINAL_CASE_STATES:
            case.resolved_at = now()
    _event(case, "Verification decision", decision.replace("_", " ").capitalize(),
           kind="verification", decision=decision, reason_code=reason_code,
           previous_status=previous, status=case.status, evidence_ids=[str(ref) for ref in evidence_ids], **metadata)


def _decision_evidence(session, case, evidence_ids):
    if not evidence_ids:
        return []
    ids = set(evidence_ids)
    rows = session.scalars(select(EvidenceItem).where(
        EvidenceItem.id.in_(ids), EvidenceItem.case_id == case.id, EvidenceItem.user_id == case.user_id,
    )).all()
    if len(rows) != len(ids):
        foreign = session.scalar(select(EvidenceItem.id).where(
            EvidenceItem.id.in_(ids), EvidenceItem.user_id != case.user_id,
        ).limit(1))
        raise OwnershipError(403 if foreign is not None else 404)
    return rows


def _stored_money(amount_minor, currency):
    try:
        return Money(amount_minor, currency)
    except ValueError:
        return None


def _refund_proof(session, case, *, email=None, confirmed=False, rows=None):
    aggregate = rows is None
    selected_ids = {row.source_ref for row in rows} if rows is not None else None
    mode = (SourceMode.LIVE_GMAIL if case.source_type == GMAIL_CASE_SOURCES["live"]
            else SourceMode.FIXTURE_DEMO)
    fixture = mode is SourceMode.FIXTURE_DEMO
    # Both mailbox options in this release contain synthetic test data.
    synthetic = True
    rows = session.scalars(select(EvidenceItem).where(
        EvidenceItem.case_id == case.id, EvidenceItem.user_id == case.user_id,
        EvidenceItem.source_mode == mode.value,
    )).all()
    # Evidence observation timestamps come from PostgreSQL. Use the same clock
    # for the policy so an application host clock skew cannot flag valid evidence.
    as_of = session.scalar(select(func.clock_timestamp()))
    evidence = []
    for row in rows:
        demo_bank = (fixture and row.source_ref == "mail-credit-matching"
                     and row.sender_domain == "bank.example.com")
        prov = row.gmail_provenance or {}
        try:
            received_at = _as_datetime(prov.get("date"))
        except ValueError:
            received_at = None
        # The bank fixture represents a known synthetic source. Live Gmail headers
        # are observations, and do not establish authority to corroborate money.
        auth = SenderAuthentication(AuthenticationAuthority.FIXTURE, row.sender_domain, True, True) if demo_bank else None
        evidence.append(Evidence(
            EvidenceFacts(EvidenceKind(row.evidence_type), order_id=row.order_id, transaction_ref=row.txn_ref,
                          amount=_stored_money(row.amount_minor, row.currency), currency=row.currency,
                          event_date=row.event_at.date() if row.event_at else None),
            EvidenceSource(row.source_ref, mode, synthetic=synthetic, sender_domain=row.sender_domain,
                           authentication=auth, received_at=received_at if demo_bank or not fixture else None,
                           observed_at=row.created_at),
        ))
    if email is not None:
        evidence.append(Evidence(
            EvidenceFacts(EvidenceKind.MERCHANT_REFUND_CLAIM, order_id=email["order_id"],
                          amount=email["amount"], currency="INR"),
            EvidenceSource(email["id"], mode, observed_at=as_of),
        ))
    expectation = CaseExpectation(case.case_ref, str(case.user_id), case.order_id,
                                  _stored_money(case.amount_minor, case.currency))
    policy = VerificationPolicy(mode, as_of, bank_domains=("bank.example.com",) if fixture else (), synthetic=synthetic)
    if any(item.facts.kind is EvidenceKind.BANK_CREDIT_ALERT for item in evidence):
        merchant = verify_refund(expectation, (item for item in evidence if item.facts.kind is not EvidenceKind.BANK_CREDIT_ALERT), policy)
        claimed = {finding.source.source_ref for finding in merchant.matched_evidence
                   if finding.status == VerificationStatus.CLAIMED_PROCESSING and finding.source}
        issued = [row for row in rows if row.source_ref in claimed]
        refs = {row.txn_ref for row in issued if row.txn_ref}
        dates = [row.event_at.date() for row in issued if row.event_at and row.txn_ref in refs]
        if len(refs) == 1 and dates:
            expectation = replace(expectation, transaction_ref=refs.pop(), refund_not_before=min(dates))
    confirmed_at = as_of if confirmed else None
    if aggregate and confirmed_at is None and case.user_confirmed:
        timestamp = next((entry["confirmed_at"] for entry in reversed(case.timeline)
                          if entry.get("actor_id") == str(case.user_id) and "confirmed_at" in entry), None)
        confirmed_at = _as_datetime(timestamp)
    confirmation = (OwnerConfirmation(case.case_ref, str(case.user_id), confirmed_at, authenticated=True, confirmed=True)
                    if confirmed_at else None)
    selected = evidence if selected_ids is None else [item for item in evidence if item.source.source_ref in selected_ids]
    result = verify_refund(expectation, selected, policy, confirmation)
    return result, {row.source_ref: row.id for row in rows}


def _matched_ids(proof, evidence_ids):
    return [evidence_ids[finding.source.source_ref] for finding in proof.matched_evidence
            if finding.source and finding.source.source_ref in evidence_ids]


def _require_fixture_case(item):
    if item.source_type != "Gmail fixture":
        raise ConflictError()


def _evaluate_mail_evidence(session, item, evidence, request_id, *, mode, skip_unchanged=True):
    source = GMAIL_CASE_SOURCES["demo" if mode == "fixture_demo" else "live"]
    if item.source_type != source or any(row["source_mode"] != mode for row in evidence):
        raise ConflictError()
    if item.status in FINAL_CASE_STATES:
        return item.status.upper()
    promises = []
    for row in evidence:
        fields = dict(row)
        promised_date = fields.pop("promised_date", None)
        saved, _ = _append_evidence(session, item, fields)
        if (promised_date is not None and item.promised_at is None and item.order_id
                and saved.order_id == item.order_id
                and all(fields[name] == getattr(saved, name)
                        for name in ("order_id", "evidence_type", "amount_minor", "currency", "txn_ref"))):
            promises.append((saved.source_ref, promised_date))
    proof, evidence_ids = _refund_proof(session, item)
    if promises:
        merchant_sources = {finding.source.source_ref for finding in proof.matched_evidence
                            if finding.source and finding.kind in {
                                EvidenceKind.RETURN_ACCEPTED, EvidenceKind.MERCHANT_REFUND_CLAIM,
                            }}
        dates = {promised_date for ref, promised_date in promises if ref in merchant_sources}
        if len(dates) == 1:
            item.promised_at = _as_datetime(dates.pop())
    decision = proof.verification_status
    if decision == VerificationStatus.CLAIMED_PROCESSING:
        status = "awaiting_user_confirmation"
    elif decision == VerificationStatus.USER_CONFIRMED_RESOLVED:
        status = "user_confirmed_resolved"
    else:
        status = _DECISION_STATES[decision.value]
    payload = proof.to_dict()
    if skip_unchanged:
        # PostgreSQL returns arrays where the ProofGap dataclass has tuples.
        payload = json.loads(json.dumps(payload))
        latest = next((event for event in reversed(item.timeline) if event.get("kind") == "verification"), {})
        if latest.get("proofgap") == payload and item.status == status:
            return decision.value
    _record_decision(item, decision.value, status, proof.reasons[0], _matched_ids(proof, evidence_ids),
                     proofgap=payload, request_id=request_id)
    return decision.value


def _apply_mail_evidence(session, item, evidence, request_id, *, mode):
    _evaluate_mail_evidence(session, item, evidence, request_id, mode=mode)
    if item.status in FINAL_CASE_STATES:
        cancel_case_jobs(session, item)
    session.flush()
    return _case_detail(session, item)


def execute(name, args, user_id):
    """Run a LifeLedger tool for the authenticated backend actor."""
    args = TOOL_INPUTS[name].model_validate(args).model_dump()
    with transaction() as session:
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise OwnershipError(401)

        if name == "get_integration_activity":
            gmail = session.scalar(select(McpToolLog.status).where(
                McpToolLog.user_id == user_id, McpToolLog.server_name == "gmail_live",
            ).order_by(McpToolLog.created_at.desc()).limit(1))
            scheduled = session.scalar(select(FollowupAttempt.id).join(
                FollowupJob, FollowupJob.id == FollowupAttempt.job_id,
            ).where(FollowupJob.user_id == user_id).limit(1))
            _record_log(session, name, user_id)
            return {"gmail_last_status": gmail, "scheduled_attempt_observed": scheduled is not None}

        if name == "get_cases":
            cases = session.scalars(
                select(Case).where(Case.user_id == user_id).order_by(Case.created_at.desc())
            ).all()
            approvals = session.execute(
                select(DraftApproval, Case.case_ref)
                .join(Case, (Case.id == DraftApproval.case_id) & (Case.user_id == DraftApproval.user_id))
                .where(DraftApproval.user_id == user_id).order_by(DraftApproval.created_at.desc())
            )
            traces = session.scalars(
                select(McpToolLog).where(McpToolLog.user_id == user_id)
                .order_by(McpToolLog.created_at.desc()).limit(40)
            ).all()
            _record_log(session, name, user_id, summary={"case_count": len(cases)})
            return {
                "cases": [_case_dict(session, item) for item in cases],
                "actions": [
                    {
                        "id": item.approval_ref,
                        "case_id": case_ref,
                        "body": item.draft_text,
                        "status": item.status,
                    }
                    for item, case_ref in approvals
                ],
                "trace": [_trace_dict(log) for log in traces],
            }

        if name == "create_life_case":
            amount = args["amount"]
            currency = args["currency"] or ("INR" if amount is not None else None)
            amount_minor = args["amount_minor"]
            if amount is not None:
                minor = amount * _minor_unit_scale(currency)
                if amount_minor is not None or minor != minor.to_integral_value() or minor >= 2**63:
                    raise ValueError("Amount has more precision than the currency supports")
                amount_minor = int(minor)
            if (amount_minor is None) != (currency is None):
                raise ValueError("Supply amount and currency together")

            item = Case(
                case_ref="LA-" + uuid.uuid4().hex[:8].upper(),
                user_id=user_id,
                title=args["title"],
                category=args.get("category", "personal"),
                description=args.get("description", ""),
                status="open",
                amount_minor=amount_minor,
                currency=currency,
                order_id=args.get("order_id"),
                merchant=args.get("merchant"),
                source_ref=args.get("source_ref", "user"),
                source_type=args.get("source_type", "manual"),
                due_at=_as_datetime(args.get("due_at")),
                promised_at=_as_datetime(args.get("promised_at")),
                next_check_at=_as_datetime(args.get("next_check_at")),
                user_confirmed=False,
                timeline=[],
            )
            _event(item, "Case created", "Responsibility saved with source and deadline")
            session.add(item)
            session.flush()
            if args["initial_evidence"] is not None:
                _append_evidence(session, item, args["initial_evidence"])
            _record_log(session, name, user_id, item.id, summary={"case_ref": item.case_ref})
            for field, mode in (("fixture_evidence", "fixture_demo"), ("live_evidence", "live_gmail")):
                if args[field] is not None:
                    if args["request_id"] is None or args["fixture_evidence"] is not None and args["live_evidence"] is not None:
                        raise ValueError("Mail evidence requires one source mode and a request ID")
                    return _apply_mail_evidence(session, item, args[field], args["request_id"], mode=mode)
            return {"case_id": item.case_ref, "status": item.status}

        if name == "reset_demo":
            # Foreign keys cascade to records belonging to these fixture cases.
            session.execute(delete(Case).where(Case.user_id == user_id, Case.source_type == "Gmail fixture"))
            _record_log(session, name, user_id, summary={"reset": True})
            return {"reset": True}

        case_ref = args.get("case_id")
        item = None
        if case_ref:
            write_tools = name not in {"get_case", "get_followup_jobs", "record_mcp_tool_log"}
            item = owned_case(session, case_ref, user_id, lock=write_tools)

        if name == "record_mcp_tool_log":
            log = McpToolLog(
                user_id=user_id, case_id=item.id if item else None, server_name=args["server"],
                tool_name=args["tool"], status=args["status"], request_id=args["request_id"],
                duration_ms=args["duration_ms"], source_mode="live_gmail" if args["server"] == "gmail_live" else "fixture_demo",
                summary={key: args[key] for key in ("source_ref", "returned_count") if args[key] is not None},
            )
            session.add(log)
            session.flush()
            return {"log_id": str(log.id)}

        if name == "get_case":
            _record_log(session, name, user_id, item.id)
            return _case_detail(session, item)

        if name in {"apply_fixture_evidence", "apply_live_evidence"}:
            mode = "fixture_demo" if name == "apply_fixture_evidence" else "live_gmail"
            _record_log(session, name, user_id, item.id, source_mode=mode)
            return _apply_mail_evidence(session, item, args["evidence"], args["request_id"], mode=mode)

        if name == "finish_followup_attempt":
            lease = begin_completion(session, item, args["job_id"], args["attempt_id"])
            if lease is None:
                _record_log(session, name, user_id, item.id, summary={"status": "lease_inactive"})
                return {"status": "lease_inactive"}
            mode = "live_gmail" if item.source_type == GMAIL_CASE_SOURCES["live"] else "fixture_demo"
            decision = _evaluate_mail_evidence(session, item, args["evidence"], args["request_id"], mode=mode)
            complete_claim(session, item, *lease)
            if item.status in FINAL_CASE_STATES:
                cancel_case_jobs(session, item)
            _record_log(session, name, user_id, item.id,
                        summary={"decision": decision, "extraction": args["extraction"]}, source_mode=mode)
            return {"status": "succeeded"}

        if name in {"verify_fixture_evidence", "verify_live_evidence"}:
            rows = _decision_evidence(session, item, [args["evidence_id"]])
            demo = name == "verify_fixture_evidence"
            mode = "fixture_demo" if demo else "live_gmail"
            if item.source_type != GMAIL_CASE_SOURCES["demo" if demo else "live"] or rows[0].source_mode != mode:
                raise ConflictError()
            proof, _ = _refund_proof(session, item, rows=rows)
            _event(item, "Evidence rechecked", proof.residual_uncertainty, kind="evidence_verification",
                   evidence_id=str(args["evidence_id"]), decision=proof.verification_status.value,
                   reason_codes=proof.reasons)
            _record_log(session, name, user_id, item.id, summary={"decision": proof.verification_status.value},
                        source_mode=mode)
            return {"decision": proof.verification_status.value, "case_status": item.status,
                    "reason_codes": proof.reasons, "simulated": proof.simulated}

        if name == "append_evidence":
            row, inserted = _append_evidence(session, item, args["evidence"])
            _record_log(session, name, user_id, item.id, summary={"inserted": inserted}, source_mode=row.source_mode)
            return {"evidence": _evidence_dict(row), "already_existing": not inserted}

        if name == "update_case_state":
            if item.status in FINAL_CASE_STATES:
                raise ConflictError()
            if item.status != args["status"]:
                _event(item, "Case state updated", "The tracking state changed.", kind="state",
                       previous_status=item.status, status=args["status"], reason_code=args["reason_code"])
                item.status = args["status"]
            _record_log(session, name, user_id, item.id, summary={"status": item.status})
            return {"status": item.status}

        if name == "record_verification_decision":
            decision = args["decision"]
            evidence = _decision_evidence(session, item, args["evidence_ids"])
            required_type = {"RETURN_ACKNOWLEDGED": "return_accepted", "CLAIMED_PROCESSING": "merchant_refund_claim"}.get(decision)
            if required_type and not any(row.evidence_type == required_type and row.source_mode in {"fixture_demo", "live_gmail"}
                                         for row in evidence):
                raise ValueError("Decision requires evidence of the corresponding type")
            _record_decision(item, decision, _DECISION_STATES[decision], args["reason_code"],
                             [row.id for row in evidence])
            _record_log(session, name, user_id, item.id, summary={"decision": decision, "status": item.status})
            return {"decision": decision, "status": item.status}

        if name == "create_followup_job":
            job, inserted = enqueue_case_followup(session, item, args["idempotency_key"], args["next_check_at"],
                                                  args["query_hint"])
            if job.case_id != item.id:
                raise ConflictError()
            if inserted:
                if item.status in FINAL_CASE_STATES:
                    raise ConflictError()
                sync_case_schedule(session, item)
                _event(item, "Follow-up queued", "A follow-up job was saved.", kind="followup", job_id=str(job.id))
            _record_log(session, name, user_id, item.id, summary={"inserted": inserted})
            return _job_dict(job)

        if name == "get_followup_jobs":
            jobs = session.scalars(select(FollowupJob).where(
                FollowupJob.case_id == item.id, FollowupJob.user_id == user_id,
            ).order_by(FollowupJob.created_at.desc())).all()
            _record_log(session, name, user_id, item.id, summary={"job_count": len(jobs)})
            return {"jobs": [_job_dict(job) for job in jobs]}

        if name == "cancel_followup_job":
            job = session.scalar(select(FollowupJob).where(
                FollowupJob.id == args["job_id"], FollowupJob.case_id == item.id, FollowupJob.user_id == user_id,
            ).with_for_update())
            if job is None:
                foreign = session.scalar(select(FollowupJob.id).where(
                    FollowupJob.id == args["job_id"], FollowupJob.user_id != user_id,
                ))
                raise OwnershipError(403 if foreign is not None else 404)
            if cancel_job(session, job):
                sync_case_schedule(session, item)
                _event(item, "Follow-up cancelled", "The scheduled check was cancelled.", kind="followup",
                       job_id=str(job.id))
            _record_log(session, name, user_id, item.id, summary={"status": job.status})
            return _job_dict(job)

        if name == "record_followup_check":
            _require_fixture_case(item)
            email = args["email"]
            proof, evidence_ids = _refund_proof(session, item, email=email)
            if email is not None and any(
                finding.status == VerificationStatus.CLAIMED_PROCESSING and finding.source
                and finding.source.source_ref == email["id"] for finding in proof.matched_evidence
            ):
                money = normalize_money(email["amount"], "INR")
                row, _ = _append_evidence(session, item, {
                    "evidence_type": "merchant_refund_claim", "source_mode": "fixture_demo",
                    "source_ref": email["id"], "order_id": email["order_id"],
                    "amount_minor": money.minor_units, "currency": money.currency,
                })
                evidence_ids[row.source_ref] = row.id
            decision = proof.verification_status
            status = "awaiting_user_confirmation" if decision == VerificationStatus.CLAIMED_PROCESSING else "waiting"
            _record_decision(item, decision.value, status, proof.reasons[0], _matched_ids(proof, evidence_ids),
                             proofgap=proof.to_dict())
            _record_log(session, name, user_id, item.id, summary={"status": item.status}, source_mode="fixture_demo")
            return {"status": item.status, "message": proof.residual_uncertainty, "proofgap": proof.to_dict()}

        if name == "prepare_followup_draft":
            action_ref = "ACT-" + uuid.uuid4().hex[:8].upper()
            topic = "the refund" if item.category == "refund" else "my earlier request"
            reference = f" for order #{item.order_id}" if item.order_id else ""
            body = args["draft_text"] or (f"Hello, I am following up on {topic}{reference}. "
                                           "Could you please confirm the current status? Thank you.")
            approval = DraftApproval(
                approval_ref=action_ref,
                case_id=item.id,
                user_id=user_id,
                draft_text=body,
                status="pending",
            )
            session.add(approval)
            _event(item, "Draft prepared", "Email requires approval; no email has been sent")
            session.flush()
            _record_log(session, name, user_id, item.id, summary={"approval_ref": action_ref})
            return {"action_id": action_ref, "body": body, "status": "pending", "sent": False}

        if name == "review_draft":
            approval = session.scalar(
                select(DraftApproval).where(
                    DraftApproval.approval_ref == args["action_id"],
                    DraftApproval.case_id == item.id,
                    DraftApproval.user_id == user_id,
                )
            )
            if approval is None:
                owner = session.scalar(select(DraftApproval.user_id).where(
                    DraftApproval.approval_ref == args["action_id"],
                ))
                raise OwnershipError(403 if owner is not None and owner != user_id else 404)
            decision = args["decision"]
            status = "approved_not_sent" if decision == "approve" else "rejected"
            if approval.status != "pending":
                if approval.status != status or (args["draft_text"] is not None and args["draft_text"] != approval.draft_text):
                    raise ConflictError()
                _record_log(session, name, user_id, item.id, summary={"decision": decision, "repeated": True})
                return {"status": approval.status, "sent": False}
            if args["draft_text"] is not None:
                approval.draft_text = args["draft_text"]
            approval.status = status
            approval.reviewed_at = now()
            approval.reviewed_by = user_id
            _event(
                item,
                "Draft reviewed",
                "Approval recorded; no external email sent" if decision == "approve" else "Draft rejected",
                kind="approval", approval_id=approval.approval_ref, decision=decision,
            )
            session.flush()
            _record_log(session, name, user_id, item.id, summary={"decision": decision})
            return {"status": approval.status, "sent": False}

        if name == "verify_completion":
            if item.source_type not in GMAIL_CASE_SOURCES.values():
                _record_log(session, name, user_id, item.id, summary={"verified": False})
                return {"status": item.status, "verified": False, "reason": "No eligible receipt evidence"}
            if item.status in FINAL_CASE_STATES:
                verified = item.status == "user_confirmed_resolved" and item.user_confirmed
                _record_log(session, name, user_id, item.id, summary={"verified": verified, "status": item.status})
                return {"status": "resolved" if verified else item.status, "verified": verified}
            proof, evidence_ids = _refund_proof(session, item, confirmed=args["user_confirmed"])
            if proof.verification_status != VerificationStatus.USER_CONFIRMED_RESOLVED:
                _record_log(session, name, user_id, item.id, summary={"verified": False})
                return {"status": item.status, "verified": False, "reason": proof.residual_uncertainty,
                        "proofgap": proof.to_dict()}
            item.user_confirmed = True
            _record_decision(item, proof.verification_status.value, "user_confirmed_resolved",
                             proof.reasons[0], _matched_ids(proof, evidence_ids), proofgap=proof.to_dict(),
                             actor_id=str(user_id), confirmed_at=session.scalar(select(func.clock_timestamp())).isoformat())
            cancel_case_jobs(session, item)
            _record_log(session, name, user_id, item.id, summary={"verified": True, "status": item.status})
            # Keep the existing MCP response shape for the current UI/tests.
            return {"status": "resolved", "verification_status": item.status, "verified": True,
                    "proofgap": proof.to_dict()}

        raise ValueError("Tool not found")


def _record_failed_call(name, user_id, code):
    if user_id is None or not isinstance(name, str) or name not in TOOL_INPUTS:
        return
    try:
        with transaction() as session:
            user = session.get(User, user_id)
            if user is not None and user.is_active:
                _record_log(session, name, user_id, status="error", summary={"rpc_code": code})
    except (SQLAlchemyError, RuntimeError):
        # Logging must not replace the original safe response if storage is down.
        pass


def respond(message):
    message_id = message.get("id")
    if message_id is None:
        return
    name = None
    user_id = None
    try:
        method = message.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "LifeLedger", "version": "0.3"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": name.replace("_", " "),
                        "inputSchema": schema.model_json_schema(),
                    }
                    for name, schema in TOOL_INPUTS.items()
                ]
            }
        elif method == "tools/call":
            params = message.get("params", {})
            name = params.get("name")
            actor = params.get("_meta", {}).get("lifeanchor/actor_id")
            try:
                user_id = uuid.UUID(actor)
            except (AttributeError, TypeError, ValueError):
                raise OwnershipError(401) from None
            payload = execute(name, params.get("arguments", {}), user_id)
            result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        else:
            raise ValueError("Unknown MCP method")
        print(json.dumps({"jsonrpc": "2.0", "id": message_id, "result": result}), flush=True)
    except OwnershipError as exc:
        code = {401: -32001, 403: -32003, 404: -32004}[exc.status_code]
        _record_failed_call(name, user_id, code)
        print_error(message_id, code, "Access denied or resource unavailable.")
    except ConflictError:
        _record_failed_call(name, user_id, -32009)
        print_error(message_id, -32009, "The requested change conflicts with an existing record.")
    except (ValueError, KeyError):
        _record_failed_call(name, user_id, -32602)
        print_error(message_id, -32602, "Invalid tool request.")
    except Exception:
        _record_failed_call(name, user_id, -32000)
        print_error(message_id, -32000, "LifeLedger request failed.")


def print_error(message_id, code, message):
    print(json.dumps({"jsonrpc": "2.0", "id": message_id,
                      "error": {"code": code, "message": message}}), flush=True)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            respond(json.loads(line))
        except (ValueError, AttributeError):
            continue
