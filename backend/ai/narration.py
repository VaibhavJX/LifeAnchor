"""Deterministic ProofGap narration and editable draft preparation.

This module consumes authoritative case/ProofGap snapshots but never verifies them.
It deliberately exposes no provider, Gmail, ledger, approval, or sending capability.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Literal, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from . import grounding
from .schemas import CalendarDate, Currency, FollowupDraftOutput, Identifier, Money


SUPPORTED_STATUSES = (
    "RETURN_ACKNOWLEDGED",
    "CLAIMED_PROCESSING",
    "INSUFFICIENT_EVIDENCE",
    "REJECTED_MATCH",
    "DISCREPANCY_FLAGGED",
    "CREDIT_CORROBORATED",
    "USER_CONFIRMED_RESOLVED",
)

_CODE = re.compile(r"[a-z][a-z0-9_]{0,99}")
_SAFE_ITEM = re.compile(r"[A-Za-z0-9][A-Za-z0-9 &'()/.+-]{0,119}")
_RESOLVED_WORKFLOW_STATES = frozenset({
    "resolved", "user_confirmed_resolved", "credit_corroborated",
})
_CURRENCY_SCALE = {"INR": 2, "USD": 2, "EUR": 2, "GBP": 2, "AED": 2,
                   "JPY": 0, "BHD": 3, "KWD": 3}
_CURRENCY_DISPLAY = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£",
                     "JPY": "¥", "AED": "AED ", "BHD": "BHD ", "KWD": "KWD "}
_MONEY_ADAPTER = TypeAdapter(Money)
_CURRENCY_ADAPTER = TypeAdapter(Currency)
_IDENTIFIER_ADAPTER = TypeAdapter(Identifier)
_DATE_ADAPTER = TypeAdapter(CalendarDate)


class NarrationInputError(ValueError):
    """An authoritative input snapshot did not satisfy the narrator boundary."""


PlanStatus = Literal[
    "RETURN_ACKNOWLEDGED",
    "CLAIMED_PROCESSING",
    "INSUFFICIENT_EVIDENCE",
    "REJECTED_MATCH",
    "DISCREPANCY_FLAGGED",
    "CREDIT_CORROBORATED",
    "USER_CONFIRMED_RESOLVED",
    "UNSUPPORTED_STATUS",
]


class ProofGapNarrationPlan(BaseModel):
    """Constrained provider output; prose is rendered locally from these codes."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    verification_status: PlanStatus
    established_code: Literal[
        "return_accepted",
        "merchant_claimed_refund",
        "outcome_not_established",
        "evidence_rejected",
        "evidence_conflicts",
        "bank_notice_corroborates",
        "owner_confirmed_receipt",
        "unsupported_status",
    ]
    remaining_code: Literal[
        "refund_receipt_missing",
        "linked_receipt_proof_missing",
        "matching_evidence_missing",
        "discrepancy_review_required",
        "direct_bank_verification_not_performed",
        "bank_corroboration_not_established",
        "status_review_required",
    ]
    state_code: Literal["open", "flagged", "resolved_credit", "resolved_user", "unknown"]


@dataclass(frozen=True, repr=False)
class CaseFacts:
    category: str
    item_name: str | None
    amount: Decimal | None
    currency: str | None
    order_id: str | None
    promised_date: date | None
    status_hint: str | None


@dataclass(frozen=True, repr=False)
class GapFacts:
    verification_status: str
    reasons: tuple[str, ...]
    missing_proof: tuple[str, ...]
    case_open: bool | None
    simulated: bool | None
    real_case_can_close: bool | None


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "model_dump") and callable(value.model_dump):
        converted = value.model_dump(mode="python")
    elif hasattr(value, "to_dict") and callable(value.to_dict):
        converted = value.to_dict()
    elif is_dataclass(value) and not isinstance(value, type):
        converted = asdict(value)
    else:
        raise NarrationInputError(f"{label} must be a mapping or supported immutable record")
    if not isinstance(converted, Mapping):
        raise NarrationInputError(f"{label} did not produce a mapping")
    return dict(converted)


def _enum_text(value: object) -> object:
    return value.value if isinstance(value, Enum) else value


def _clean_category(raw: object) -> str:
    raw = _enum_text(raw)
    if not isinstance(raw, str):
        return "general"
    value = raw.strip().casefold()
    if value == "refund":
        return "refund"
    if value in {"application", "internship", "internship_application"}:
        return "internship"
    return "general"


def _clean_item(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not _SAFE_ITEM.fullmatch(value) or grounding.has_directive(value):
        return None
    return value


def _clean_identifier(raw: object) -> str | None:
    if raw is None:
        return None
    try:
        return _IDENTIFIER_ADAPTER.validate_python(raw)
    except ValidationError as exc:
        raise NarrationInputError("case order_id is invalid") from exc


def _clean_currency(raw: object) -> str | None:
    if raw is None:
        return None
    try:
        return _CURRENCY_ADAPTER.validate_python(raw)
    except ValidationError as exc:
        raise NarrationInputError("case currency is invalid") from exc


def _major_from_minor(raw: object, currency: str | None) -> Decimal | None:
    if raw is None:
        return None
    if type(raw) is not int or raw < 0 or currency not in _CURRENCY_SCALE:
        raise NarrationInputError("case amount_minor requires a supported currency and nonnegative integer")
    # Setting the exponent directly keeps every digit even under a low-precision Decimal context.
    digits = Decimal(raw).as_tuple().digits
    return Decimal((0, digits, -_CURRENCY_SCALE[currency]))


def _clean_major(raw: object) -> Decimal | None:
    if raw is None:
        return None
    try:
        return _MONEY_ADAPTER.validate_python(raw)
    except ValidationError as exc:
        raise NarrationInputError("case amount is invalid") from exc


def _clean_promised_date(raw: object) -> date | None:
    if raw is None:
        return None
    if type(raw) is date:
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, str):
        value = raw.strip()
        try:
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                return _DATE_ADAPTER.validate_python(value)
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.date()
        except (ValueError, ValidationError):
            pass
    raise NarrationInputError("case promised date is invalid")


def prepare_case(case: object) -> CaseFacts:
    """Copy only allowlisted facts from the current LifeLedger/provisional case shape."""
    raw = _mapping(case, "case")
    category_source = raw.get("category", raw.get("responsibility_type"))
    category = _clean_category(category_source)
    # The confirmed compact Member 3 case omits category. An order or refund amount
    # is sufficient only to select draft vocabulary; it is never a ProofGap outcome.
    if category == "general" and category_source is None and (
        raw.get("order_id") is not None or raw.get("amount_minor") is not None
    ):
        category = "refund"
    item = _clean_item(raw.get("item_name", raw.get("product")))
    currency = _clean_currency(raw.get("currency"))
    amount = _clean_major(raw.get("amount", raw.get("expected_amount")))
    minor = _major_from_minor(raw.get("amount_minor"), currency)
    if amount is not None and minor is not None and amount != minor:
        raise NarrationInputError("case major and minor monetary values conflict")
    amount = minor if minor is not None else amount
    if amount is not None and currency is None:
        raise NarrationInputError("case amount requires an explicit currency")
    promised = raw.get("promised_date", raw.get("promised_at"))
    # Workflow status controls draft eligibility only. It must never substitute for
    # gap_result.verification_status, which is authoritative for explanations.
    status = _enum_text(raw.get("status"))
    status_hint = status if isinstance(status, str) and len(status) <= 80 else None
    return CaseFacts(
        category=category,
        item_name=item,
        amount=amount,
        currency=currency,
        order_id=_clean_identifier(raw.get("order_id")),
        promised_date=_clean_promised_date(promised),
        status_hint=status_hint,
    )


def _codes(raw: object, label: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)) or len(raw) > 30:
        raise NarrationInputError(f"ProofGap {label} must be a bounded sequence")
    values = []
    for item in raw:
        item = _enum_text(item)
        if not isinstance(item, str) or not _CODE.fullmatch(item):
            raise NarrationInputError(f"ProofGap {label} contains an invalid code")
        values.append(item)
    return tuple(values)


def prepare_gap(gap_result: object) -> GapFacts:
    """Accept Member 3's ProofGapResult/to_dict shape without importing its engine."""
    raw = _mapping(gap_result, "gap_result")
    status = _enum_text(raw.get("verification_status"))
    if not isinstance(status, str) or not status or len(status) > 100:
        raise NarrationInputError("ProofGap verification_status is required")
    case_open = raw.get("case_open")
    simulated = raw.get("simulated")
    real_case_can_close = raw.get("real_case_can_close")
    if case_open is not None and type(case_open) is not bool:
        raise NarrationInputError("ProofGap case_open must be boolean or null")
    if simulated is not None and type(simulated) is not bool:
        raise NarrationInputError("ProofGap simulated must be boolean or null")
    if real_case_can_close is not None and type(real_case_can_close) is not bool:
        raise NarrationInputError("ProofGap real_case_can_close must be boolean or null")
    return GapFacts(
        verification_status=status,
        reasons=_codes(raw.get("reasons"), "reasons"),
        missing_proof=_codes(raw.get("missing_proof"), "missing_proof"),
        case_open=case_open,
        simulated=simulated,
        real_case_can_close=real_case_can_close,
    )


def expected_plan(gap: GapFacts) -> ProofGapNarrationPlan:
    values = {
        "RETURN_ACKNOWLEDGED": ("return_accepted", "refund_receipt_missing", "open"),
        "CLAIMED_PROCESSING": ("merchant_claimed_refund", "linked_receipt_proof_missing", "open"),
        "INSUFFICIENT_EVIDENCE": ("outcome_not_established", "matching_evidence_missing", "open"),
        "REJECTED_MATCH": ("evidence_rejected", "matching_evidence_missing", "open"),
        "DISCREPANCY_FLAGGED": ("evidence_conflicts", "discrepancy_review_required", "flagged"),
        "CREDIT_CORROBORATED": ("bank_notice_corroborates", "direct_bank_verification_not_performed", "resolved_credit"),
        "USER_CONFIRMED_RESOLVED": ("owner_confirmed_receipt", "bank_corroboration_not_established", "resolved_user"),
    }
    if gap.verification_status not in values:
        return ProofGapNarrationPlan(
            verification_status="UNSUPPORTED_STATUS",
            established_code="unsupported_status",
            remaining_code="status_review_required",
            state_code="unknown",
        )
    established, remaining, state = values[gap.verification_status]
    return ProofGapNarrationPlan(
        verification_status=gap.verification_status,
        established_code=established,
        remaining_code=remaining,
        state_code=state,
    )


def render_explanation(case: CaseFacts, gap: GapFacts) -> str:
    """Render two conservative sentences from the supplied deterministic status."""
    status = gap.verification_status
    simulated = "simulated " if gap.simulated is True else ""
    open_clause = ("The case remains open" if gap.case_open is not False
                   else "ProofGap reports the case closed, so its deterministic fields require review")
    if status == "RETURN_ACKNOWLEDGED":
        return (f"The available {simulated}evidence establishes that the return was accepted. "
                f"{open_clause} because receipt of the refund has not been established.")
    if status == "CLAIMED_PROCESSING":
        return (f"The {simulated}merchant evidence reports that the refund was issued, but it does not establish receipt. "
                f"{open_clause} until linked bank evidence or the owner's explicit confirmation is available.")
    if status == "INSUFFICIENT_EVIDENCE":
        noun = "internship application outcome" if case.category == "internship" else "matching outcome"
        return (f"The available {simulated}evidence does not establish a {noun}. "
                f"{open_clause} because required matching proof is missing; this does not mean the outcome failed.")
    if status == "REJECTED_MATCH":
        if "order_mismatch" in gap.reasons:
            first = f"The evaluated {simulated}evidence refers to a different order."
        elif "transaction_reference_mismatch" in gap.reasons:
            first = f"The evaluated {simulated}evidence has a transaction reference that does not match this case."
        else:
            first = f"The evaluated {simulated}evidence does not match the case's order, transaction, or source context."
        return f"{first} {open_clause} while matching evidence is still missing."
    if status == "DISCREPANCY_FLAGGED":
        first = (f"The linked {simulated}evidence amount differs from the case amount."
                 if "amount_mismatch" in gap.reasons
                 else f"Linked {simulated}evidence conflicts with the case facts and requires review.")
        state = ("The case is flagged, not resolved"
                 if gap.case_open is not False else
                 "ProofGap reports the case closed despite the flagged outcome")
        return f"{first} {state}, until the discrepancy is cleared."
    if status == "CREDIT_CORROBORATED":
        if gap.simulated is True:
            return ("A simulated bank notice corroborates the refund link under the deterministic ProofGap checks. "
                    "This does not verify a real bank receipt or close a real case, and it is not direct bank-account verification.")
        if gap.real_case_can_close is False:
            return ("An authenticated bank notice corroborates the refund link under the deterministic ProofGap checks. "
                    "This result cannot close a real case and is not direct bank-account verification.")
        state = "The case is resolved" if gap.case_open is not True else "ProofGap still reports the case open"
        return ("An authenticated bank notice corroborates the refund link under the deterministic ProofGap checks. "
                f"{state} as credit-corroborated, but this is not direct bank-account verification.")
    if status == "USER_CONFIRMED_RESOLVED":
        first = "The authenticated owner confirmed receipt after matching merchant evidence."
        if gap.simulated is True:
            return (f"{first} This simulated result cannot close a real case and is user-confirmed, not bank-corroborated.")
        if gap.real_case_can_close is False:
            return (f"{first} This result cannot close a real case and is user-confirmed, not bank-corroborated.")
        return (f"{first} The case is resolved as user-confirmed, not bank-corroborated.")
    label = "Simulation only. " if gap.simulated is True else ""
    return (f"{label}ProofGap returned a status this narrator does not support. "
            "No resolution is inferred; review the deterministic result and its listed gaps.")


def _money_text(case: CaseFacts) -> str | None:
    if case.amount is None or case.currency is None:
        return None
    places = _CURRENCY_SCALE[case.currency]
    prefix = _CURRENCY_DISPLAY[case.currency]
    whole, _, fraction = format(case.amount, ",f").partition(".")
    if fraction[places:].strip("0"):
        raise NarrationInputError("case amount exceeds the currency's minor-unit precision")
    if places == 0:
        return f"{prefix}{whole}"
    return f"{prefix}{whole}.{fraction[:places].ljust(places, '0')}"


_GAP_PHRASES = {
    "bank_credit_evidence_or_owner_confirmation": "the refund transaction reference and current processing status",
    "matching_refund_evidence": "matching refund evidence",
    "matching_order_id": "the matching order reference",
    "matching_independent_transaction_reference": "a matching transaction reference",
    "exact_amount_and_currency": "the exact amount and currency",
    "valid_transaction_date_window": "the transaction date",
    "authenticated_allowlisted_sender": "validated sender information",
    "resolve_conflicting_evidence": "clarification of the conflicting evidence",
    "source_provenance": "the source details",
    "application_status": "the current application status",
    "interview_status": "the current interview status",
    "application_update": "an application update",
}


def _missing_phrase(missing_gaps: Sequence[str]) -> str | None:
    phrases = []
    for code in missing_gaps:
        phrase = _GAP_PHRASES.get(code)
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    if not phrases:
        return None
    if len(phrases) == 1:
        return phrases[0]
    return ", ".join(phrases[:-1]) + " and " + phrases[-1]


def prepare_missing_gaps(missing_gaps: object) -> tuple[str, ...]:
    return _codes(missing_gaps, "missing_gaps")


def deterministic_draft(case: CaseFacts, missing_gaps: Sequence[str]) -> FollowupDraftOutput:
    """Build a local editable preview. It has no recipient and performs no action."""
    if case.status_hint is not None and case.status_hint.casefold() in _RESOLVED_WORKFLOW_STATES:
        return FollowupDraftOutput(subject=None, body=None)
    missing = _missing_phrase(missing_gaps)
    if case.category == "refund":
        money = _money_text(case)
        subject = "Refund status update" + (f" for order {case.order_id}" if case.order_id else "")
        details = []
        if case.item_name:
            details.append(f"for {case.item_name}")
        if case.order_id:
            details.append(f"under order {case.order_id}")
        if money:
            details.append(f"for {money}")
        if case.promised_date:
            details.append(f"promised by {case.promised_date.isoformat()}")
        context = " " + ", ".join(details) if details else ""
        request = f" and provide {missing}" if missing else ""
        body = (f"Hello,\n\nI am following up on my refund{context}. "
                f"Could you please confirm the current status{request}?\n\nThank you.")
    elif case.category == "internship":
        subject = "Internship application status update"
        role = f" for {case.item_name}" if case.item_name else ""
        request = missing or "the current application or interview status"
        body = (f"Hello,\n\nI am following up on my internship application{role}. "
                f"Could you please share {request}?\n\nThank you.")
    else:
        subject = "Status update request"
        item = f" regarding {case.item_name}" if case.item_name else ""
        request = f" and provide {missing}" if missing else ""
        body = (f"Hello,\n\nI am following up on my earlier request{item}. "
                f"Could you please confirm the current status{request}?\n\nThank you.")
    return FollowupDraftOutput(subject=subject, body=body)


def narration_text(case: CaseFacts, gap: GapFacts) -> str:
    """Return stable spoken text of no more than 40 whitespace-delimited words."""
    status = gap.verification_status
    subject = "internship application" if case.category == "internship" else (
        "refund" if case.category == "refund" else "responsibility")
    simulation = "Simulated evidence indicates " if gap.simulated is True else "Available evidence indicates "
    if status == "RETURN_ACKNOWLEDGED":
        text = f"{simulation}your {subject} has an acknowledged source update, but the final outcome is not established. The case remains open."
    elif status == "CLAIMED_PROCESSING":
        text = f"{simulation}your {subject} is being processed, but it does not establish the final outcome. The case remains open."
    elif status == "INSUFFICIENT_EVIDENCE":
        label = "simulated " if gap.simulated is True else ""
        text = f"There is not enough matching {label}evidence to establish your {subject} outcome. The case remains open; missing evidence does not mean it failed."
    elif status == "REJECTED_MATCH":
        label = "simulated " if gap.simulated is True else ""
        text = f"The reviewed {label}evidence does not match your {subject} case. The case remains open while matching evidence is still needed."
    elif status == "DISCREPANCY_FLAGGED":
        label = "simulated " if gap.simulated is True else ""
        text = f"The {label}evidence conflicts with your {subject} case details. The case is flagged for review and is not resolved."
    elif status == "CREDIT_CORROBORATED":
        if gap.simulated is True:
            text = "A simulated bank notice corroborates your refund under ProofGap checks. It does not verify a real bank receipt or close a real case."
        elif gap.real_case_can_close is False:
            text = "A bank notice corroborates your refund under ProofGap checks, but this result cannot close a real case or claim direct bank-account verification."
        else:
            text = "A bank notice corroborates your refund under ProofGap checks. This does not claim direct bank-account verification."
    elif status == "USER_CONFIRMED_RESOLVED":
        suffix = (" This simulated result cannot close a real case." if gap.simulated is True else
                  " This result cannot close a real case." if gap.real_case_can_close is False else "")
        distinction = ", not bank-corroborated" if case.category == "refund" else ""
        text = (f"You confirmed the outcome of your {subject} after matching evidence. "
                f"The case is user-confirmed{distinction}.{suffix}")
    else:
        label = "Simulation only. " if gap.simulated is True else ""
        text = (f"{label}This ProofGap status is not supported by the narrator. "
                "No outcome is inferred; review the deterministic result and its listed gaps.")
    if len(text.split()) > 40:  # Defensive: templates are intentionally well below this cap.
        raise NarrationInputError("narration template exceeds the word limit")
    return text
