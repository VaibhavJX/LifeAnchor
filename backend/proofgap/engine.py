"""Deterministic refund evidence policy. The caller supplies facts and trusted context."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum


class VerificationStatus(str, Enum):
    RETURN_ACKNOWLEDGED = "RETURN_ACKNOWLEDGED"
    CLAIMED_PROCESSING = "CLAIMED_PROCESSING"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    REJECTED_MATCH = "REJECTED_MATCH"
    DISCREPANCY_FLAGGED = "DISCREPANCY_FLAGGED"
    CREDIT_CORROBORATED = "CREDIT_CORROBORATED"
    USER_CONFIRMED_RESOLVED = "USER_CONFIRMED_RESOLVED"


class EvidenceKind(str, Enum):
    RETURN_ACCEPTED = "return_accepted"
    MERCHANT_REFUND_CLAIM = "merchant_refund_claim"
    BANK_CREDIT_ALERT = "bank_credit_alert"
    OTHER = "other"


class SourceMode(str, Enum):
    FIXTURE_DEMO = "fixture_demo"
    LIVE_GMAIL = "live_gmail"


class AuthenticationAuthority(str, Enum):
    VERIFIED_GMAIL = "verified_gmail"
    FIXTURE = "fixture"


_CURRENCY_SCALE = {"INR": 2, "USD": 2, "EUR": 2, "GBP": 2, "AED": 2, "JPY": 0, "BHD": 3, "KWD": 3}
_CURRENCY_PREFIX = re.compile(r"^(₹|rs\.?(?=\s|[0-9])|[a-z]{3}(?=\s|[0-9]))\s*", re.IGNORECASE)
_AMOUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]+)?")
_IDENTIFIER = re.compile(r"[A-Za-z0-9#][A-Za-z0-9._/#:-]{0,127}")
_SOURCE_REF = re.compile(r"[\x21-\x7e]{1,512}")
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True)
class Money:
    minor_units: int
    currency: str

    def __post_init__(self) -> None:
        if type(self.minor_units) is not int or not 0 <= self.minor_units < 2**63:
            raise ValueError("Money must use nonnegative integer minor units within the supported range.")
        if self.currency not in _CURRENCY_SCALE:
            raise ValueError("Unsupported currency.")


class MoneyFormatError(ValueError):
    """An amount failed normalization. The code is safe to serialize."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_money(amount: str | int | Decimal, currency: str | None = None) -> Money:
    """Parse an exact major-unit amount without binary floats or rounding."""
    if isinstance(amount, Decimal):
        _, digits, exponent = amount.as_tuple()
        if not amount.is_finite() or len(digits) > 100 or abs(exponent) > 100:
            raise MoneyFormatError("invalid_amount")
        raw = format(amount, "f")
    elif type(amount) is int and 0 <= amount < 2**63:
        raw = str(amount)
    elif isinstance(amount, str):
        raw = amount.strip()
    else:
        raise MoneyFormatError("invalid_amount")
    if len(raw) > 100:
        raise MoneyFormatError("invalid_amount")

    explicit = _currency(currency)
    if currency is not None and explicit is None:
        raise MoneyFormatError("invalid_currency")
    prefix = _CURRENCY_PREFIX.match(raw)
    if prefix:
        label = prefix.group().strip().upper()
        inferred = "INR" if label in {"₹", "RS", "RS."} else _currency(label)
        if inferred is None:
            raise MoneyFormatError("invalid_currency")
        if explicit and inferred != explicit:
            raise MoneyFormatError("currency_label_conflict")
        explicit = inferred
        raw = raw[prefix.end():]

    if not _AMOUNT.fullmatch(raw):
        raise MoneyFormatError("invalid_amount")
    if explicit is None:
        raise MoneyFormatError("currency_missing")

    whole, _, fraction = raw.partition(".")
    places = _CURRENCY_SCALE[explicit]
    if fraction[places:].strip("0"):
        raise MoneyFormatError("excess_amount_precision")
    minor = int(whole.replace(",", "")) * 10**places
    minor += int(fraction[:places].ljust(places, "0") or "0")
    if minor >= 2**63:
        raise MoneyFormatError("amount_out_of_range")
    return Money(minor, explicit)


def _currency(value: str | None) -> str | None:
    label = value.strip().upper() if isinstance(value, str) else None
    return label if label in _CURRENCY_SCALE else None


def _identifier(value: str | None) -> str | None:
    return value.strip() if isinstance(value, str) and _IDENTIFIER.fullmatch(value.strip()) else None


def _domain(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    domain = value.strip().lower()
    labels = domain.split(".")
    if len(domain) <= 253 and len(labels) > 1 and not labels[-1].isdigit():
        if all(_DOMAIN_LABEL.fullmatch(label) for label in labels):
            return domain
    return None


def _event_date(value: date | str | None) -> date | None:
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _utc(value: datetime | None) -> datetime | None:
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    return None


@dataclass(frozen=True)
class CaseExpectation:
    case_id: str
    owner_id: str
    order_id: str | None
    refund_amount: Money | None
    transaction_ref: str | None = None
    refund_not_before: date | None = None


@dataclass(frozen=True)
class VerificationPolicy:
    source_mode: SourceMode
    as_of: datetime
    merchant_domains: tuple[str, ...] = ()
    bank_domains: tuple[str, ...] = ()
    synthetic: bool = True


@dataclass(frozen=True)
class SenderAuthentication:
    """Only the trusted mailbox adapter or fixture harness supplies these fields."""

    authority: AuthenticationAuthority
    signing_domain: str | None = None
    dkim_pass: bool = False
    dmarc_pass: bool = False


@dataclass(frozen=True)
class EvidenceSource:
    source_ref: str
    source_mode: SourceMode
    synthetic: bool = True
    sender_domain: str | None = None
    authentication: SenderAuthentication | None = None
    received_at: datetime | None = None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class EvidenceFacts:
    """Extracted facts carry no sender, provenance, or authentication authority."""

    kind: EvidenceKind
    order_id: str | None = None
    transaction_ref: str | None = None
    amount: Money | str | int | Decimal | None = None
    currency: str | None = None
    event_date: date | str | None = None


@dataclass(frozen=True)
class Evidence:
    facts: EvidenceFacts
    source: EvidenceSource


@dataclass(frozen=True)
class OwnerConfirmation:
    """Constructed from an explicit user action and the authenticated account."""

    case_id: str
    actor_id: str
    confirmed_at: datetime
    authenticated: bool = False
    confirmed: bool = False


@dataclass(frozen=True)
class SourceReference:
    source_ref: str
    source_mode: SourceMode
    simulated: bool


@dataclass(frozen=True)
class EvidenceFinding:
    source: SourceReference | None
    kind: EvidenceKind
    status: VerificationStatus
    reasons: tuple[str, ...]
    missing_proof: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProofGapResult:
    verification_status: VerificationStatus
    reasons: tuple[str, ...]
    matched_evidence: tuple[EvidenceFinding, ...]
    rejected_evidence: tuple[EvidenceFinding, ...]
    missing_proof: tuple[str, ...]
    source_references: tuple[SourceReference, ...]
    next_recommended_action: str
    residual_uncertainty: str
    case_open: bool
    simulated: bool
    real_case_can_close: bool

    def to_dict(self) -> dict:
        """Fields use JSON-compatible values. JSON encoding serializes tuples as arrays."""
        return asdict(self)


@dataclass(frozen=True)
class _Facts:
    order_id: str | None
    transaction_ref: str | None
    money: Money | None
    currency: str | None
    event_date: date | None
    invalid: tuple[str, ...] = ()


def _facts(raw: EvidenceFacts) -> _Facts:
    order = _identifier(raw.order_id)
    ref = _identifier(raw.transaction_ref)
    currency = _currency(raw.currency)
    day = _event_date(raw.event_date)
    invalid = []
    for supplied, normalized, code in (
        (raw.order_id, order, "invalid_order_id"),
        (raw.transaction_ref, ref, "invalid_transaction_reference"),
        (raw.currency, currency, "invalid_currency"),
        (raw.event_date, day, "invalid_event_date"),
    ):
        if supplied is not None and normalized is None:
            invalid.append(code)

    money = None
    if raw.amount is not None:
        try:
            if isinstance(raw.amount, Money):
                if raw.currency is not None and currency != raw.amount.currency:
                    raise MoneyFormatError("currency_label_conflict")
                money = raw.amount
            else:
                money = normalize_money(raw.amount, raw.currency)
        except MoneyFormatError as exc:
            if exc.code != "currency_missing" and exc.code not in invalid:
                invalid.append(exc.code)
    return _Facts(order, ref, money, money.currency if money else currency, day, tuple(invalid))


def _simulated(mode: SourceMode, synthetic: bool) -> bool:
    return mode != SourceMode.LIVE_GMAIL or synthetic is not False


def _source_reference(source: EvidenceSource) -> SourceReference | None:
    if (isinstance(source.source_ref, str) and _SOURCE_REF.fullmatch(source.source_ref)
            and source.source_mode in (SourceMode.LIVE_GMAIL, SourceMode.FIXTURE_DEMO)):
        return SourceReference(source.source_ref, source.source_mode, _simulated(source.source_mode, source.synthetic))
    return None


def _sender_issue(source: EvidenceSource, domains: tuple[str, ...]) -> str | None:
    sender = _domain(source.sender_domain)
    trusted_domains = {_domain(domain) for domain in domains}
    if sender is None or sender not in trusted_domains:
        return "sender_not_allowlisted"
    auth = source.authentication
    required_authority = (AuthenticationAuthority.VERIFIED_GMAIL if source.source_mode == SourceMode.LIVE_GMAIL
                          else AuthenticationAuthority.FIXTURE)
    if (auth is None or auth.authority != required_authority or auth.dkim_pass is not True
            or auth.dmarc_pass is not True or _domain(auth.signing_domain) != sender):
        return "sender_authentication_unverified"
    return None


def _assess(case: CaseExpectation, policy: VerificationPolicy, evidence: Evidence, as_of: datetime) -> EvidenceFinding:
    status = VerificationStatus
    source = _source_reference(evidence.source)
    kind = evidence.facts.kind

    def finding(outcome, *reasons, missing=()):
        return EvidenceFinding(source, kind, outcome, reasons, tuple(missing))

    if source is None:
        return finding(status.INSUFFICIENT_EVIDENCE, "missing_source_provenance", missing=("source_provenance",))
    if source.source_mode != policy.source_mode or source.simulated != _simulated(policy.source_mode, policy.synthetic):
        return finding(status.REJECTED_MATCH, "source_mode_mismatch")
    if kind not in (EvidenceKind.RETURN_ACCEPTED, EvidenceKind.MERCHANT_REFUND_CLAIM, EvidenceKind.BANK_CREDIT_ALERT):
        return finding(status.INSUFFICIENT_EVIDENCE, "unsupported_evidence_kind")

    facts = _facts(evidence.facts)
    expected_order = _identifier(case.order_id)
    expected_ref = _identifier(case.transaction_ref)
    bank = kind == EvidenceKind.BANK_CREDIT_ALERT
    if facts.order_id and expected_order and facts.order_id != expected_order:
        return finding(status.REJECTED_MATCH, "order_mismatch")
    if facts.transaction_ref and expected_ref and facts.transaction_ref != expected_ref:
        return finding(status.REJECTED_MATCH, "transaction_reference_mismatch")

    if bank:
        if not facts.transaction_ref or not expected_ref or "invalid_order_id" in facts.invalid:
            return finding(status.INSUFFICIENT_EVIDENCE, "bank_link_unproven",
                           missing=("matching_independent_transaction_reference",))
    elif not facts.order_id or not expected_order or "invalid_transaction_reference" in facts.invalid:
        return finding(status.INSUFFICIENT_EVIDENCE, "merchant_link_unproven",
                       missing=("matching_order_id",))

    if bank or source.source_mode == SourceMode.LIVE_GMAIL:
        sender_issue = _sender_issue(evidence.source, policy.bank_domains if bank else policy.merchant_domains)
        if sender_issue:
            return finding(status.INSUFFICIENT_EVIDENCE, sender_issue, missing=("authenticated_allowlisted_sender",))

    conflicts = list(facts.invalid)
    target = case.refund_amount
    if target and facts.currency and facts.currency != target.currency:
        conflicts.append("currency_mismatch")
    if target and facts.money and facts.money.currency == target.currency and facts.money != target:
        conflicts.append("amount_mismatch")
    received_at = _utc(evidence.source.received_at)
    observed_at = _utc(evidence.source.observed_at)
    if facts.event_date and facts.event_date > as_of.date():
        conflicts.append("event_date_in_future")
    if received_at and (received_at > as_of or (facts.event_date and facts.event_date > received_at.date())):
        conflicts.append("date_conflicts_with_message_receipt")
    if observed_at and (observed_at > as_of or (received_at and observed_at < received_at)):
        conflicts.append("observation_time_conflict")
    earliest = _event_date(case.refund_not_before)
    if bank and facts.event_date and earliest and facts.event_date < earliest:
        conflicts.append("transaction_predates_refund")
    if conflicts:
        return finding(status.DISCREPANCY_FLAGGED, *conflicts)

    if kind == EvidenceKind.RETURN_ACCEPTED:
        return finding(status.RETURN_ACKNOWLEDGED, "merchant_accepted_return")
    missing = []
    if facts.money is None or target is None:
        missing.append("exact_amount_and_currency")
    if bank and (facts.event_date is None or earliest is None or received_at is None):
        missing.append("valid_transaction_date_window")
    if missing:
        return finding(status.INSUFFICIENT_EVIDENCE, "incomplete_refund_proof", missing=missing)
    if bank:
        return finding(status.CREDIT_CORROBORATED, "authenticated_bank_notice_matches_refund")
    return finding(status.CLAIMED_PROCESSING, "merchant_claims_refund_issued")


def _fingerprint(evidence: Evidence) -> tuple:
    source = evidence.source
    auth = source.authentication
    auth_key = None if auth is None else (auth.authority, _domain(auth.signing_domain),
                                         auth.dkim_pass is True, auth.dmarc_pass is True)
    # Refetching the same source may change when it was observed.
    return (evidence.facts.kind, _facts(evidence.facts), _simulated(source.source_mode, source.synthetic),
            _domain(source.sender_domain), auth_key, _utc(source.received_at))


_MATCHES = {VerificationStatus.RETURN_ACKNOWLEDGED, VerificationStatus.CLAIMED_PROCESSING,
            VerificationStatus.CREDIT_CORROBORATED}
_CONFLICT = VerificationStatus.DISCREPANCY_FLAGGED


def _collect(case, policy, evidence_batch, as_of):
    groups: dict[tuple[SourceMode, str], list[Evidence]] = {}
    rejected = []
    for evidence in evidence_batch:
        source = _source_reference(evidence.source)
        if source is None:
            rejected.append(_assess(case, policy, evidence, as_of))
        else:
            groups.setdefault((source.source_mode, source.source_ref), []).append(evidence)

    matched = []
    merchant_observations = []
    for (mode, ref), records in sorted(groups.items()):
        if len({_fingerprint(record) for record in records}) > 1:
            assessments = [_assess(case, policy, record, as_of) for record in records]
            linked = any(item.status in _MATCHES or item.status == _CONFLICT for item in assessments)
            source = SourceReference(ref, mode, any(_simulated(mode, record.source.synthetic) for record in records))
            rejected.append(EvidenceFinding(source, EvidenceKind.OTHER,
                                           _CONFLICT if linked else VerificationStatus.INSUFFICIENT_EVIDENCE,
                                           ("conflicting_source_records",), ("unambiguous_source_record",)))
            continue

        observations = [record for record in records if _utc(record.source.observed_at) is not None]
        record = min(observations, key=lambda item: _utc(item.source.observed_at)) if observations else records[0]
        result = _assess(case, policy, record, as_of)
        if result.status in _MATCHES:
            matched.append(result)
            if result.status == VerificationStatus.CLAIMED_PROCESSING:
                merchant_observations.append(_utc(record.source.observed_at))
        else:
            rejected.append(result)
    rejected.sort(key=lambda item: (
        item.source.source_mode if item.source else "", item.source.source_ref if item.source else "",
        item.source.simulated if item.source else False, item.kind, item.status, item.reasons,
    ))
    return matched, rejected, merchant_observations


_GUIDANCE = {
    VerificationStatus.RETURN_ACKNOWLEDGED: ("wait_for_refund_evidence", "The return was accepted. Credit receipt is unknown."),
    VerificationStatus.CLAIMED_PROCESSING: ("look_for_bank_credit_or_owner_confirmation", "The merchant reported issuing a refund. Credit receipt is unknown."),
    VerificationStatus.INSUFFICIENT_EVIDENCE: ("collect_matching_evidence", "The available evidence does not establish whether the refund succeeded."),
    VerificationStatus.REJECTED_MATCH: ("ignore_unrelated_evidence", "The evidence refers to a different order, transaction, or source cohort."),
    VerificationStatus.DISCREPANCY_FLAGGED: ("review_discrepancy", "Conflicting evidence needs review before the refund can be resolved."),
    VerificationStatus.CREDIT_CORROBORATED: ("check_bank_statement_if_needed", "An authenticated bank notice supports the refund link. Final settlement was not independently verified."),
    VerificationStatus.USER_CONFIRMED_RESOLVED: ("record_owner_confirmation", "Resolution is based on the owner reporting receipt. This decision does not attest to bank corroboration."),
}


def verify_refund(
    case: CaseExpectation, evidence: Iterable[Evidence], policy: VerificationPolicy,
    confirmation: OwnerConfirmation | None = None,
) -> ProofGapResult:
    """Evaluate the accumulated evidence snapshot with no I/O or implicit clock."""
    as_of = _utc(policy.as_of)
    if as_of is None:
        raise ValueError("ProofGap requires a timezone-aware evaluation time.")
    simulated = _simulated(policy.source_mode, policy.synthetic)
    matched, rejected, observations = _collect(case, policy, evidence, as_of)
    s = VerificationStatus
    supported = {item.status for item in matched}
    failed = {item.status for item in rejected}
    reasons = []
    confirmed_at = _utc(confirmation.confirmed_at) if confirmation else None
    confirmation_valid = (
        confirmation is not None and confirmation.confirmed is True and confirmation.authenticated is True
        and bool(case.case_id and case.owner_id) and confirmation.case_id == case.case_id
        and confirmation.actor_id == case.owner_id and confirmed_at is not None and confirmed_at <= as_of
        and any(observed is not None and observed <= confirmed_at for observed in observations)
    )
    if confirmation and not confirmation_valid:
        reasons.append("owner_confirmation_not_established")

    if _CONFLICT in failed:
        outcome = _CONFLICT
        primary = [item for item in rejected if item.status == outcome]
    elif confirmation_valid:
        outcome = s.USER_CONFIRMED_RESOLVED
        primary = []
        reasons.append("authenticated_owner_confirmed_after_merchant_evidence")
    else:
        outcome = next((item for item in (s.CREDIT_CORROBORATED, s.CLAIMED_PROCESSING, s.RETURN_ACKNOWLEDGED)
                        if item in supported), None)
        if outcome:
            primary = [item for item in matched if item.status == outcome]
        else:
            outcome = s.REJECTED_MATCH if failed == {s.REJECTED_MATCH} else s.INSUFFICIENT_EVIDENCE
            primary = [item for item in rejected if item.status == outcome]
            if not primary:
                reasons.append("no_matching_evidence")

    reasons.extend(reason for item in primary for reason in item.reasons)
    if matched and s.REJECTED_MATCH in failed:
        reasons.append("unrelated_evidence_ignored")

    closed = outcome in {s.CREDIT_CORROBORATED, s.USER_CONFIRMED_RESOLVED}
    missing = []
    if not closed:
        missing.extend(proof for item in rejected for proof in item.missing_proof)
        if outcome == _CONFLICT:
            missing.append("resolve_conflicting_evidence")
        elif outcome == s.CLAIMED_PROCESSING:
            missing.append("bank_credit_evidence_or_owner_confirmation")
        else:
            missing.append("matching_refund_evidence")
    action, uncertainty = _GUIDANCE[outcome]
    sources = tuple(sorted({item.source for item in (*matched, *rejected) if item.source is not None},
                           key=lambda source: (source.source_mode, source.source_ref, source.simulated)))
    return ProofGapResult(
        outcome, tuple(dict.fromkeys(reasons)), tuple(matched), tuple(rejected), tuple(dict.fromkeys(missing)),
        sources, action, f"Simulation only. {uncertainty}" if simulated else uncertainty,
        not closed, simulated, closed and not simulated,
    )
