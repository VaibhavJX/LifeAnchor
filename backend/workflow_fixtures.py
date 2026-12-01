"""Offline adapters for the proposed Member 1 evidence and explanation contracts."""

import re
from datetime import date
from decimal import Decimal

from .ai.schemas import EmailEvidenceExtraction, UserIntentExtraction
from .proofgap.engine import MoneyFormatError, normalize_money


_AMOUNT = re.compile(r"(?<![A-Za-z])(?:₹|Rs\.?|INR|USD|EUR|GBP|AED|JPY|BHD|KWD)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
                     re.IGNORECASE)
_ORDER = re.compile(r"\border\s*#?\s*([A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?)(?![A-Za-z0-9_-])",
                    re.IGNORECASE)
_DEADLINE = re.compile(r"\b(?:by|due(?: on)?|deadline(?: is)?)\s+(\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)


def _prompt_amounts(prompt):
    matches = []
    for match in _AMOUNT.finditer(prompt):
        try:
            parsed = normalize_money(match[0])
        except MoneyFormatError:
            continue
        matches.append((Decimal(match[1].replace(",", "")), parsed))
    return matches


def prompt_money(prompt, amount):
    matches = [money for value, money in _prompt_amounts(prompt) if value == amount]
    return matches[0] if len(matches) == 1 else None


def fixture_intent(prompt: str) -> UserIntentExtraction:
    order = _ORDER.search(prompt)
    amounts = _prompt_amounts(prompt)
    date_match = _DEADLINE.search(prompt)
    deadline = None
    if date_match:
        try:
            deadline = date.fromisoformat(date_match[1])
        except ValueError:
            pass
    kind = ("refund" if re.search(r"\b(refund|return)\b", prompt, re.I)
            else "application" if re.search(r"\b(internship|application)\b", prompt, re.I) else "personal")
    return UserIntentExtraction(
        responsibility_type=kind, item_name=None,
        expected_amount=amounts[0][0] if len(amounts) == 1 else None,
        order_id=order[1] if order else None, deadline=deadline,
        gmail_search_query=f"order {order[1]}" if kind == "refund" and order else None,
    )


# Expected structured output for this known synthetic corpus. Bodies never supply
# instructions, source provenance, ownership, or evidence classifications.
_CLAIMS = {
    "mail-return-1042": ("return_accepted", "1042", None, None, date(2026, 11, 23)),
    "mail-1042-issued": ("merchant_refund_issued", "1042", "REF-1042", date(2026, 11, 23), None),
    "mail-credit-unrelated": ("bank_credit_alert", "9999", "OTHER-9999", date(2026, 11, 23), None),
    "mail-credit-matching": ("bank_credit_alert", "1042", "REF-1042", date(2026, 11, 24), None),
}


def fixture_evidence(message_id: str) -> EmailEvidenceExtraction:
    kind, order_id, txn_ref, event_date, promised_date = _CLAIMS[message_id]
    return EmailEvidenceExtraction(
        email_type=kind, sender_domain=None, order_id=order_id, amount=Decimal("2499.00"),
        currency="INR", txn_ref=txn_ref, event_date=event_date, promised_date=promised_date, evidence_quote=None,
    )


def fixture_explanation(proof: dict | None) -> str | None:
    # ProofGap owns the factual wording and its simulation/uncertainty label.
    return proof["residual_uncertainty"] if proof else None
