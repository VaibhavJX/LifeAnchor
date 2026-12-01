"""Shared synthetic Gmail fixture dataset and canonical + legacy query projections."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.gmail_contract import (
    DEFAULT_SEARCH_RESULTS,
    GetMessageResult,
    GetThreadResult,
    NormalizedEmail,
    NormalizedThread,
    SearchMessagesResult,
    validate_max_results,
)


@dataclass(frozen=True)
class FixtureRecord:
    """Single synthetic email entry with optional legacy demo projection metadata."""

    email: NormalizedEmail
    merchant: str | None = None
    order_id: str | None = None
    amount: int | None = None
    expected_date: str | None = None
    legacy_body: str | None = None
    refund_status: str | None = None
    scenario_key: str | None = None


_FIXTURES: tuple[FixtureRecord, ...] = (
    FixtureRecord(
        email=NormalizedEmail.model_validate(
            {
                "id": "mail-return-1042",
                "thread_id": "thread-1042",
                "from": "returns@example-store.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Return accepted — Order #1042",
                "date": "2026-11-16T10:00:00Z",
                "snippet": "Refund expected by 23 Nov for order #1042.",
                "body_text": (
                    "Return accepted for headphones (Order #1042). "
                    "Refund of INR 2499 is expected by 2026-11-23 from Example Store."
                ),
                "labels": ["INBOX", "CATEGORY_UPDATES"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        ),
        merchant="Example Store",
        order_id="1042",
        amount=2499,
        expected_date="2026-11-23",
        legacy_body="Refund expected by 23 Nov for order #1042.",
    ),
    FixtureRecord(
        email=NormalizedEmail.model_validate(
            {
                "id": "mail-1042-issued",
                "thread_id": "thread-1042",
                "from": "billing@example-store.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Refund issued — Order #1042",
                "date": "2026-11-20T14:30:00Z",
                "snippet": "Example Store has issued a refund of INR 2499 for order #1042.",
                "body_text": (
                    "Hello, Example Store has issued your refund of INR 2499 for Order #1042. "
                    "Refund reference REF-1042. Issued on 2026-11-20. "
                    "Please allow 3-5 business days for your bank to credit the account."
                ),
                "labels": ["INBOX"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        ),
        merchant="Example Store",
        order_id="1042",
        amount=2499,
        refund_status="issued",
        scenario_key="matching_issued",
    ),
    FixtureRecord(
        email=NormalizedEmail.model_validate(
            {
                "id": "mail-1042-bank-credit",
                "thread_id": "thread-bank-1042",
                "from": "alerts@demo-bank.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Account credited INR 2499 — Ref Order #1042",
                "date": "2026-11-22T09:15:00Z",
                "snippet": "INR 2499.00 credited to demo account from Example Store (Order #1042).",
                "body_text": (
                    "Demo Bank Alert: Your account was credited INR 2499 on 2026-11-22. "
                    "Sender: Example Store. Reference: Order #1042."
                ),
                "labels": ["INBOX"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        ),
        merchant="Demo Bank",
        order_id="1042",
        amount=2499,
    ),
    FixtureRecord(
        email=NormalizedEmail.model_validate(
            {
                "id": "mail-other",
                "thread_id": "thread-9999",
                "from": "billing@example-store.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Refund issued — Order #9999",
                "date": "2026-11-19T11:00:00Z",
                "snippet": "Refund of INR 2499 issued for order #9999.",
                "body_text": "Example Store has issued a refund of INR 2499 for Order #9999.",
                "labels": ["INBOX"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        ),
        merchant="Example Store",
        order_id="9999",
        amount=2499,
        refund_status="issued",
        scenario_key="wrong_order",
    ),
    FixtureRecord(
        email=NormalizedEmail.model_validate(
            {
                "id": "mail-amount",
                "thread_id": "thread-1042-partial",
                "from": "billing@example-store.test",
                "to": ["test-mailbox@example.test"],
                "subject": "Partial refund issued — Order #1042",
                "date": "2026-11-21T16:45:00Z",
                "snippet": "Refund of INR 1499 issued for order #1042.",
                "body_text": "Example Store has issued a partial refund of INR 1499 for Order #1042.",
                "labels": ["INBOX"],
                "has_attachments": False,
                "attachments": [],
                "source_mode": "fixture",
                "simulated": True,
            }
        ),
        merchant="Example Store",
        order_id="1042",
        amount=1499,
        refund_status="issued",
        scenario_key="wrong_amount",
    ),
)

_MATCHING_CREDIT = FixtureRecord(email=NormalizedEmail.model_validate({
    "id": "mail-credit-matching", "thread_id": "thread-bank-linked-1042",
    "from": "alerts@bank.example.com", "to": ["test-mailbox@example.test"],
    "subject": "Matching bank credit for order #1042", "date": "2026-11-24T10:00:00Z",
    "snippet": "INR 2499 was credited for order #1042.",
    "body_text": "INR 2499 was credited for order #1042 on 2026-11-24, transaction reference REF-1042.",
    "labels": ["INBOX"], "source_mode": "fixture", "simulated": True,
}), order_id="1042", amount=2499)

_BY_ID: dict[str, FixtureRecord] = {rec.email.id: rec for rec in _FIXTURES}
_BY_ID[_MATCHING_CREDIT.email.id] = _MATCHING_CREDIT
_BY_SCENARIO: dict[str, FixtureRecord] = {
    rec.scenario_key: rec for rec in _FIXTURES if rec.scenario_key is not None
}


def _matches_term(email: NormalizedEmail, term: str) -> bool:
    if ":" in term:
        prefix, value = term.split(":", 1)
        if value:
            if prefix == "from":
                return value in email.sender.lower()
            if prefix == "to":
                return any(value in addr.lower() for addr in email.to)
            if prefix == "subject":
                return value in email.subject.lower()
            if prefix == "label":
                return any(value == lbl.lower() for lbl in email.labels)
            if prefix == "thread":
                return value == email.thread_id.lower()

    haystack = " ".join(
        (
            email.id,
            email.thread_id,
            email.sender,
            " ".join(email.to),
            email.subject,
            email.snippet,
            email.body_text,
            " ".join(email.labels),
        )
    ).lower()
    return term in haystack


def fixture_search_messages(
    query: str = "",
    max_results: int = DEFAULT_SEARCH_RESULTS,
    page_token: str | None = None,
    include_spam_trash: bool = False,
) -> dict[str, Any]:
    """Search the synthetic fixture mailbox using the canonical `search_messages` contract."""
    if not isinstance(query, str):
        raise ValueError("query must be a string")
    max_results = validate_max_results(max_results)

    offset = 0
    if page_token is not None:
        if not isinstance(page_token, str) or not page_token.isdigit():
            raise ValueError("Invalid page_token")
        offset = int(page_token)

    terms = [tok for tok in query.strip().lower().split() if tok]
    matched: list[NormalizedEmail] = []
    records = (*_FIXTURES, _MATCHING_CREDIT) if "matching bank credit" in query.casefold() else _FIXTURES
    for rec in records:
        em = rec.email
        if not include_spam_trash and any(lbl in ("SPAM", "TRASH") for lbl in em.labels):
            continue
        if all(_matches_term(em, term) for term in terms):
            matched.append(em)

    matched.sort(key=lambda item: item.date, reverse=True)
    page = matched[offset : offset + max_results]
    next_offset = offset + len(page)
    next_token = str(next_offset) if next_offset < len(matched) else None

    result = SearchMessagesResult(
        query=query,
        messages=page,
        result_size_estimate=len(matched),
        next_page_token=next_token,
        source_mode="fixture",
        simulated=True,
    )
    return result.model_dump(by_alias=True)


def fixture_get_message(message_id: str) -> dict[str, Any]:
    """Fetch a single synthetic message using the canonical `get_message` contract."""
    if not isinstance(message_id, str) or not message_id.strip():
        raise ValueError("message_id is required")

    rec = _BY_ID.get(message_id.strip())
    result = GetMessageResult(
        found=rec is not None,
        message=rec.email if rec is not None else None,
        source_mode="fixture",
        simulated=True,
    )
    return result.model_dump(by_alias=True)


def fixture_get_thread(thread_id: str) -> dict[str, Any]:
    """Fetch a chronological synthetic thread using the canonical `get_thread` contract."""
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id is required")

    tid = thread_id.strip()
    msgs = sorted(
        (rec.email for rec in _FIXTURES if rec.email.thread_id == tid),
        key=lambda item: item.date,
    )
    thread = (
        NormalizedThread(
            id=tid,
            subject=msgs[0].subject,
            message_count=len(msgs),
            messages=msgs,
        )
        if msgs
        else None
    )
    result = GetThreadResult(
        found=thread is not None,
        thread=thread,
        source_mode="fixture",
        simulated=True,
    )
    return result.model_dump(by_alias=True)


def fixture_search_return_email(query: str = "") -> dict[str, Any]:
    """Backward-compatible projection for `/api/demo/discover`."""
    rec = _BY_ID["mail-return-1042"]
    projected = {
        "id": rec.email.id,
        "subject": rec.email.subject,
        "merchant": rec.merchant,
        "order_id": rec.order_id,
        "amount": rec.amount,
        "expected_date": rec.expected_date,
        "body": rec.legacy_body or rec.email.body_text,
    }
    return {"found": True, "email": projected, "simulated": True}


def fixture_check_refund_update(scenario: str = "none") -> dict[str, Any]:
    """Backward-compatible projection for `/api/demo/check`."""
    if scenario == "none":
        return {"email": None, "scenario": "none", "simulated": True}
    rec = _BY_SCENARIO.get(scenario)
    if rec is None:
        raise ValueError("Invalid scenario")
    projected = {
        "id": rec.email.id,
        "order_id": rec.order_id,
        "amount": rec.amount,
        "status": rec.refund_status,
    }
    return {"email": projected, "scenario": scenario, "simulated": True}
