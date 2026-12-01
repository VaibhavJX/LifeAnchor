"""LifeLedger MCP server backed by the configured PostgreSQL database."""

import json
import sys
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

from sqlalchemy import delete, select

from backend.db import (
    Case,
    DraftApproval,
    EvidenceItem,
    FollowupJob,
    McpToolLog,
    User,
    default_demo_user_id,
    get_session_factory,
    transaction,
)

_ZERO_DECIMAL_CURRENCIES = {
    "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF",
    "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF",
}
_THREE_DECIMAL_CURRENCIES = {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}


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


def _case_dict(session, item: Case) -> dict:
    evidence = session.scalars(
        select(EvidenceItem).where(EvidenceItem.case_id == item.id).order_by(EvidenceItem.created_at)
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
        "currency": item.currency,
        "order_id": item.order_id,
        "merchant": item.merchant,
        "source_ref": item.source_ref,
        "source_type": item.source_type,
        "due_at": item.due_at.isoformat() if item.due_at else None,
        "promised_at": item.promised_at.isoformat() if item.promised_at else None,
        "next_check_at": item.next_check_at.isoformat() if item.next_check_at else None,
        "user_confirmed": int(item.user_confirmed),
        "evidence": [
            {
                "source_ref": row.source_ref,
                "type": row.evidence_type,
                "observed_at": row.created_at.isoformat() if row.created_at else None,
                "amount_minor": row.amount_minor,
                "currency": row.currency,
                "txn_ref": row.txn_ref,
            }
            for row in evidence
        ],
        "timeline": item.timeline or [],
    }


def _find_case(session, case_ref: str, user_id: uuid.UUID) -> Case:
    item = session.scalar(select(Case).where(Case.case_ref == case_ref, Case.user_id == user_id))
    if item is None:
        raise ValueError("Case not found")
    return item


def _event(item: Case, label: str, detail: str) -> None:
    timeline = list(item.timeline or [])
    timeline.append({"time": now().isoformat(), "label": label, "detail": detail})
    item.timeline = timeline


def _ensure_user(session) -> User:
    user_id = default_demo_user_id()
    user = session.get(User, user_id)
    if user is None:
        user = User(
            id=user_id,
            email="fixture-demo@lifeanchor.invalid",
            email_normalized="fixture-demo@lifeanchor.invalid",
            password_hash="!disabled-fixture-owner!",
            is_active=False,
        )
        session.add(user)
        session.flush()
    return user


def _record_log(session, tool_name, user_id, case_id=None, status="ok", summary=None):
    session.add(
        McpToolLog(
            user_id=user_id,
            case_id=case_id,
            server_name="lifeledger",
            tool_name=tool_name,
            source_mode="fixture_demo",
            status=status,
            summary=summary or {},
        )
    )


def execute(name, args):
    """Execute a legacy LifeLedger tool and persist its result atomically."""
    with transaction() as session:
        user = _ensure_user(session)
        user_id = user.id

        if name == "get_cases":
            cases = session.scalars(
                select(Case).where(Case.user_id == user_id).order_by(Case.created_at.desc())
            ).all()
            approvals = session.scalars(
                select(DraftApproval).where(DraftApproval.user_id == user_id).order_by(DraftApproval.created_at.desc())
            ).all()
            _record_log(session, name, user_id, summary={"case_count": len(cases)})
            return {
                "cases": [_case_dict(session, item) for item in cases],
                "actions": [
                    {
                        "id": item.approval_ref,
                        "case_id": session.get(Case, item.case_id).case_ref,
                        "body": item.draft_text,
                        "status": item.status,
                    }
                    for item in approvals
                ],
            }

        if name == "create_life_case":
            amount = args.get("amount")
            currency = args.get("currency") or ("INR" if amount is not None else None)
            amount_minor = None
            if amount is not None:
                minor = Decimal(str(amount)) * _minor_unit_scale(currency)
                if minor != minor.to_integral_value():
                    raise ValueError("Amount has more precision than the currency supports")
                amount_minor = int(minor)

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
            _record_log(session, name, user_id, item.id, summary={"case_ref": item.case_ref})
            return {"case_id": item.case_ref, "status": item.status}

        if name == "reset_demo":
            # Demo reset is deliberately scoped to the fixture owner. Its audit
            # rows are removed with fixture data; production logs are not reset.
            session.execute(delete(McpToolLog).where(McpToolLog.user_id == user_id))
            session.execute(delete(FollowupJob).where(FollowupJob.user_id == user_id))
            session.execute(delete(EvidenceItem).where(EvidenceItem.user_id == user_id))
            session.execute(delete(DraftApproval).where(DraftApproval.user_id == user_id))
            session.execute(delete(Case).where(Case.user_id == user_id))
            _record_log(session, name, user_id, summary={"reset": True})
            return {"reset": True}

        case_ref = args.get("case_id")
        item = _find_case(session, case_ref, user_id)

        if name == "record_followup_check":
            email = args.get("email")
            if not email:
                item.status = "waiting"
                result = "No new confirmation found. This does not prove the refund failed."
            else:
                amount = email.get("amount")
                amount_minor = (
                    int(Decimal(str(amount)) * _minor_unit_scale(item.currency)) if amount is not None else None
                )
                if str(email.get("order_id")) != str(item.order_id) or amount_minor != item.amount_minor:
                    item.status = "waiting"
                    result = "Confirmation mismatch. Keep case open."
                else:
                    item.status = "awaiting_user_confirmation"
                    evidence = EvidenceItem(
                        case_id=item.id,
                        user_id=user_id,
                        evidence_type="merchant_refund_claim",
                        source_mode="fixture_demo",
                        source_ref=email.get("id"),
                        order_id=str(email.get("order_id")),
                        amount_minor=amount_minor,
                        currency=item.currency,
                        event_at=now(),
                    )
                    session.add(evidence)
                    result = "Merchant reports refund issued; ask user to confirm bank receipt."
            _event(item, "Follow-up checked", result)
            session.flush()
            _record_log(session, name, user_id, item.id, summary={"status": item.status})
            return {"status": item.status, "message": result}

        if name == "prepare_followup_draft":
            action_ref = "ACT-" + uuid.uuid4().hex[:8].upper()
            body = (
                f"Hello, I am following up on order #{item.order_id or 'unknown'} "
                "and my pending refund. Could you please confirm the status? Thank you."
            )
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
                raise ValueError("Action not found")
            decision = args.get("decision")
            if decision not in ("approve", "reject"):
                raise ValueError("Invalid decision")
            approval.status = "approved_not_sent" if decision == "approve" else "rejected"
            approval.reviewed_at = now()
            approval.reviewed_by = user_id
            _event(
                item,
                "Draft reviewed",
                "Approval recorded; no external email sent" if decision == "approve" else "Draft rejected",
            )
            session.flush()
            _record_log(session, name, user_id, item.id, summary={"decision": decision})
            return {"status": approval.status, "sent": False}

        if name == "verify_completion":
            has_evidence = session.scalar(
                select(EvidenceItem.id).where(EvidenceItem.case_id == item.id).limit(1)
            )
            if not has_evidence:
                _record_log(session, name, user_id, item.id, summary={"verified": False})
                return {"status": item.status, "verified": False, "reason": "No matching evidence"}
            if not args.get("user_confirmed"):
                _record_log(session, name, user_id, item.id, summary={"verified": False})
                return {"status": item.status, "verified": False, "reason": "User receipt confirmation needed"}
            item.user_confirmed = True
            item.status = "user_confirmed_resolved"
            item.resolved_at = now()
            _event(item, "Verified", "Merchant evidence and owner-confirmed receipt; not bank-corroborated")
            session.flush()
            _record_log(session, name, user_id, item.id, summary={"verified": True, "status": item.status})
            # Keep the existing MCP response shape for the current UI/tests.
            return {"status": "resolved", "verification_status": item.status, "verified": True}

        raise ValueError("Tool not found")


NAMES = [
    "get_cases",
    "create_life_case",
    "record_followup_check",
    "prepare_followup_draft",
    "review_draft",
    "verify_completion",
    "reset_demo",
]


def respond(message):
    message_id = message.get("id")
    if message_id is None:
        return
    try:
        method = message.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "LifeLedger", "version": "0.2"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": name.replace("_", " "),
                        "inputSchema": {"type": "object", "additionalProperties": True},
                    }
                    for name in NAMES
                ]
            }
        elif method == "tools/call":
            params = message.get("params", {})
            payload = execute(params.get("name"), params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        else:
            raise ValueError("Unknown MCP method")
        print(json.dumps({"jsonrpc": "2.0", "id": message_id, "result": result}), flush=True)
    except Exception as exc:
        print(
            json.dumps(
                {"jsonrpc": "2.0", "id": message_id, "error": {"code": -32000, "message": str(exc)}}
            ),
            flush=True,
        )


for line in sys.stdin:
    try:
        respond(json.loads(line))
    except Exception:
        pass
