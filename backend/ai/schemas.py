"""Member 1 Phase 0 contracts. Extracted claims never establish verification.

Every field is required but nullable: emit explicit null for unknown facts.
Money is Decimal in Python and a fixed-point string in JSON, never a float.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    WithJsonSchema,
    field_validator,
    model_validator,
)


SUPPORTED_CURRENCIES = frozenset({"INR", "USD", "EUR", "GBP", "JPY", "AED", "BHD", "KWD"})
_INR_PREFIX = re.compile(r"^(?:₹\s*|INR\s*|Rs\.?\s*)", re.IGNORECASE)
_MONEY = re.compile(r"(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]?(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]+)?")
_IDENTIFIER = re.compile(r"[A-Za-z0-9#][A-Za-z0-9._/#:\-]*")
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _nonblank(value: str) -> str:
    if not value.strip() or any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise ValueError("Use null for unknown text; blank text and control characters are invalid")
    return value  # Preserve evidence quotes verbatim, including whitespace.


def _identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError("Identifier must be an exact non-whitespace ASCII reference")
    return value  # Do not remove #, leading zeroes, punctuation or change case.


def _money(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Use a decimal string, Decimal or integer; binary floats are unsafe")
    text = format(value, "f") if isinstance(value, Decimal) else str(value)
    text = _INR_PREFIX.sub("", text.strip())
    if len(text) > 100 or not _MONEY.fullmatch(text):
        raise ValueError("Expected a non-negative finite amount with unambiguous digit grouping")
    return Decimal(text.replace(",", ""))  # No quantize, float conversion or rounding.


def _date(value: object) -> date:
    if type(value) is date:
        return value
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use an explicit YYYY-MM-DD date or null; timestamps are not dates")
    return date.fromisoformat(value)


def _currency(value: object) -> str:
    if not isinstance(value, str) or value.upper() not in SUPPORTED_CURRENCIES:
        raise ValueError("Currency must be a supported ISO 4217 code; ambiguous symbols are invalid")
    return value.upper()


def _domain(value: str) -> str:
    normalized = value.lower()
    labels = normalized.split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise ValueError("Expected an ASCII sender hostname, not an email address or URL")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", labels[-1]):
        raise ValueError("Sender domain must have a non-numeric top-level label")
    return normalized  # Syntax only: never a claim of sender authentication.


Text = Annotated[str, Field(strict=True, min_length=1, max_length=8000), AfterValidator(_nonblank)]
Label = Annotated[str, Field(strict=True, min_length=1, max_length=80), AfterValidator(_nonblank)]
Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(_identifier)]
Money = Annotated[
    Decimal,
    BeforeValidator(_money),
    PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "description": "Exact non-negative fixed-point monetary amount; no currency symbol or grouping."}),
]
CalendarDate = Annotated[date, BeforeValidator(_date)]
Currency = Annotated[str, BeforeValidator(_currency)]
SenderDomain = Annotated[str, Field(strict=True, max_length=253), AfterValidator(_domain)]


class _ExtractionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class UserIntentExtraction(_ExtractionModel):
    """Workflow field names frozen; unknown or ambiguous facts must be null."""

    responsibility_type: Label | None = Field(description="Responsibility category, or null when unknown. Vocabulary awaits team confirmation.")
    item_name: Text | None = Field(description="Item explicitly mentioned by the user, or null.")
    expected_amount: Money | None = Field(description="Explicit expected amount as an exact decimal string, or null. Does not imply a currency.")
    order_id: Identifier | None = Field(description="Exact order reference including leading zeroes, or null.")
    deadline: CalendarDate | None = Field(description="Explicit calendar deadline YYYY-MM-DD, or null if date or year is unknown.")
    gmail_search_query: Text | None = Field(description="Suggested Gmail read/search query grounded in supplied facts, or null. Never executed by this model.")


class EmailEvidenceExtraction(_ExtractionModel):
    """Untrusted email claims; provenance and authentication stay outside this model."""

    email_type: Label | None = Field(description="Email claim category, or null. Never a ProofGap outcome.")
    sender_domain: SenderDomain | None = Field(description="Observed sender domain, or null. Domain syntax does not prove authenticity.")
    order_id: Identifier | None = Field(description="Exact order reference or null; never inferred from amount alone.")
    amount: Money | None = Field(description="Explicit amount as an exact decimal string, or null.")
    currency: Currency | None = Field(description="Explicit supported ISO 4217 currency code, or null when ambiguous.")
    txn_ref: Identifier | None = Field(description="Exact transaction reference, or null when absent.")
    event_date: CalendarDate | None = Field(description="Explicit event date YYYY-MM-DD, or null; do not substitute email receipt date.")
    promised_date: CalendarDate | None = Field(description="Explicit promised date YYYY-MM-DD, or null when ambiguous.")
    evidence_quote: Text | None = Field(description="Verbatim source excerpt supporting the claim, or null. Requires source comparison by the caller.")

    @model_validator(mode="before")
    @classmethod
    def reject_conflicting_currency(cls, value: object) -> object:
        if isinstance(value, dict):
            amount, currency = value.get("amount"), value.get("currency")
            if isinstance(amount, str) and _INR_PREFIX.match(amount.strip()):
                if isinstance(currency, str) and currency.upper() != "INR":
                    raise ValueError("INR amount prefix conflicts with currency")
        return value


class FollowupDraftOutput(_ExtractionModel):
    """Proposed fields awaiting team confirmation; local editable preview only."""

    subject: Annotated[str, Field(strict=True, min_length=1, max_length=200), AfterValidator(_nonblank)] | None = Field(description="Proposed email subject, or null when unavailable. No email is sent.")
    body: Text | None = Field(description="Proposed factual editable body, or null when unavailable. No email is sent.")

    @field_validator("subject")
    @classmethod
    def single_line_subject(cls, value: str | None) -> str | None:
        if value is not None and any(char in value for char in "\r\n"):
            raise ValueError("Subject must be a single line")
        return value
