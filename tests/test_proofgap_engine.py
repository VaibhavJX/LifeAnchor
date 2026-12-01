"""Offline ProofGap tests. All messages and accounts are synthetic test data."""

import json
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import permutations

from backend.proofgap.engine import (
    AuthenticationAuthority,
    CaseExpectation,
    Evidence,
    EvidenceFacts,
    EvidenceKind,
    EvidenceSource,
    Money,
    MoneyFormatError,
    OwnerConfirmation,
    SenderAuthentication,
    SourceMode,
    VerificationPolicy,
    VerificationStatus,
    normalize_money,
    verify_refund,
)


NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
RECEIVED = NOW - timedelta(days=1)
OBSERVED = NOW - timedelta(hours=2)
MERCHANT = "merchant.example.com"
BANK = "bank.example.com"
CASE = CaseExpectation("LA-1042", "owner-1", "001042", Money(249900, "INR"),
                       transaction_ref="REF-1042", refund_not_before=date(2026, 11, 24))
# Exercise the live metadata shape with invented domains and messages.
POLICY = VerificationPolicy(SourceMode.LIVE_GMAIL, NOW, (MERCHANT,), (BANK,), synthetic=False)


def bank_notice(source_ref="bank-credit-1042", **extracted):
    facts = {
        "order_id": None, "transaction_ref": "REF-1042", "amount": "₹2,499",
        "currency": "INR", "event_date": "2026-11-29", **extracted,
    }
    source = EvidenceSource(
        source_ref, SourceMode.LIVE_GMAIL, synthetic=False, sender_domain=BANK,
        authentication=SenderAuthentication(AuthenticationAuthority.VERIFIED_GMAIL, BANK, True, True),
        received_at=RECEIVED, observed_at=OBSERVED,
    )
    return Evidence(EvidenceFacts(EvidenceKind.BANK_CREDIT_ALERT, **facts), source)


def merchant_notice(kind=EvidenceKind.MERCHANT_REFUND_CLAIM, source_ref="merchant-1042", **extracted):
    facts = {"order_id": "001042", "amount": "INR 2499.00", **extracted}
    source = EvidenceSource(
        source_ref, SourceMode.LIVE_GMAIL, synthetic=False, sender_domain=MERCHANT,
        authentication=SenderAuthentication(AuthenticationAuthority.VERIFIED_GMAIL, MERCHANT, True, True),
        received_at=RECEIVED, observed_at=OBSERVED,
    )
    return Evidence(EvidenceFacts(kind, **facts), source)


def confirm(**changes):
    return replace(OwnerConfirmation("LA-1042", "owner-1", NOW - timedelta(hours=1), True, True), **changes)


class MoneyNormalizationTests(unittest.TestCase):
    def test_normalizes_rupees_and_known_currency_scales(self):
        for amount, currency, expected in (
            ("₹2,499", None, Money(249900, "INR")),
            ("INR 2499.00", None, Money(249900, "INR")),
            ("Rs.2499", None, Money(249900, "INR")),
            ("Rs2499", "inr", Money(249900, "INR")),
            ("1,23,456.78", "INR", Money(12345678, "INR")),
            (Decimal("2499.000"), "INR", Money(249900, "INR")),
            ("USD 0.01", None, Money(1, "USD")),
            ("JPY 2,499.0", None, Money(2499, "JPY")),
            ("KWD 1.001", None, Money(1001, "KWD")),
            ("0.00", "INR", Money(0, "INR")),
            ("92233720368547758.07", "INR", Money(2**63 - 1, "INR")),
        ):
            with self.subTest(amount=amount):
                self.assertEqual(normalize_money(amount, currency), expected)

    def test_rejects_floats_rounding_ambiguous_currency_and_invalid_formats(self):
        for amount, currency, code in (
            (2499.0, "INR", "invalid_amount"),
            (True, "INR", "invalid_amount"),
            ("24,99", "INR", "invalid_amount"),
            ("2.499e3", "INR", "invalid_amount"),
            ("2499", None, "currency_missing"),
            ("₹2,499", "USD", "currency_label_conflict"),
            ("INR 0.005", None, "excess_amount_precision"),
            ("JPY 2.1", None, "excess_amount_precision"),
            ("XYZ 2499", None, "invalid_currency"),
            ("92233720368547758.08", "INR", "amount_out_of_range"),
            (Decimal("NaN"), "INR", "invalid_amount"),
            (Decimal("1E-9999999"), "INR", "invalid_amount"),
        ):
            with self.subTest(amount=amount):
                with self.assertRaises(MoneyFormatError) as error:
                    normalize_money(amount, currency)
                self.assertEqual(error.exception.code, code)


class ProofGapTests(unittest.TestCase):
    def test_all_seven_mandatory_decisions(self):
        s = VerificationStatus
        scenarios = [
            (s.RETURN_ACKNOWLEDGED, [merchant_notice(EvidenceKind.RETURN_ACCEPTED, amount=None)], None),
            (s.CLAIMED_PROCESSING, [merchant_notice()], None),
            (s.INSUFFICIENT_EVIDENCE, [], None),
            (s.REJECTED_MATCH, [merchant_notice(order_id="1042")], None),
            (s.DISCREPANCY_FLAGGED, [bank_notice(amount="INR 2499.01")], None),
            (s.CREDIT_CORROBORATED, [bank_notice()], None),
            (s.USER_CONFIRMED_RESOLVED, [merchant_notice()], confirm()),
        ]
        for expected, evidence, confirmation in scenarios:
            with self.subTest(decision=expected):
                outcome = verify_refund(CASE, evidence, POLICY, confirmation)
                self.assertEqual(outcome.verification_status, expected)
                closed = expected in {s.CREDIT_CORROBORATED, s.USER_CONFIRMED_RESOLVED}
                self.assertEqual(outcome.case_open, not closed)
                self.assertEqual(outcome.real_case_can_close, closed)
                self.assertTrue(outcome.reasons)
                self.assertTrue(outcome.next_recommended_action)
                self.assertTrue(outcome.residual_uncertainty)
                self.assertEqual(bool(outcome.missing_proof), not closed)

    def test_unrelated_2499_credit_cannot_resolve(self):
        unrelated = bank_notice(source_ref="same-amount-other-ref", transaction_ref="REF-OTHER")
        outcome = verify_refund(CASE, [unrelated], POLICY)
        self.assertEqual(outcome.verification_status, VerificationStatus.REJECTED_MATCH)
        self.assertEqual(outcome.rejected_evidence[0].reasons, ("transaction_reference_mismatch",))
        self.assertTrue(outcome.case_open)
        self.assertFalse(outcome.real_case_can_close)
        for case, evidence in (
            (CASE, bank_notice(transaction_ref=None)),
            (replace(CASE, transaction_ref=None), bank_notice()),
        ):
            outcome = verify_refund(case, [evidence], POLICY)
            self.assertEqual(outcome.verification_status, VerificationStatus.INSUFFICIENT_EVIDENCE)
            self.assertIn("matching_independent_transaction_reference", outcome.missing_proof)
            self.assertFalse(outcome.real_case_can_close)

    def test_live_bank_requires_allowlisted_aligned_provider_authentication(self):
        bank = bank_notice()
        for change in (
            {"sender_domain": "alerts." + BANK},
            {"sender_domain": "alerts.evil.example.com"},
            {"authentication": None},
            {"authentication": replace(bank.source.authentication, authority=AuthenticationAuthority.FIXTURE)},
            {"authentication": replace(bank.source.authentication, signing_domain="unrelated.example.com")},
            {"authentication": replace(bank.source.authentication, dkim_pass=False)},
            {"authentication": replace(bank.source.authentication, dmarc_pass=False)},
            {"authentication": replace(bank.source.authentication, dkim_pass=1)},
        ):
            with self.subTest(change=change):
                candidate = replace(bank, source=replace(bank.source, **change))
                outcome = verify_refund(CASE, [candidate], POLICY)
                self.assertEqual(outcome.verification_status, VerificationStatus.INSUFFICIENT_EVIDENCE)
                self.assertIn("authenticated_allowlisted_sender", outcome.missing_proof)
                self.assertFalse(outcome.real_case_can_close)
        with self.assertRaises(TypeError):
            EvidenceFacts(EvidenceKind.BANK_CREDIT_ALERT, sender_domain=BANK, dkim_pass=True)

    def test_mailbox_provenance_and_synthetic_labels_are_enforced(self):
        bank = bank_notice()
        invalid = replace(bank, source=replace(bank.source, source_ref=" "))
        result = verify_refund(CASE, [invalid], POLICY)
        self.assertIn("source_provenance", result.missing_proof)

        synthetic = replace(bank, source=replace(bank.source, synthetic=True))
        self.assertEqual(verify_refund(CASE, [synthetic], POLICY).verification_status,
                         VerificationStatus.REJECTED_MATCH)
        result = verify_refund(CASE, [synthetic], replace(POLICY, synthetic=True))
        self.assertEqual(result.verification_status, VerificationStatus.CREDIT_CORROBORATED)
        self.assertTrue(result.simulated)
        self.assertTrue(result.source_references[0].simulated)
        self.assertFalse(result.real_case_can_close)
        self.assertIn("Simulation only.", result.residual_uncertainty)

        fixture = replace(bank, source=replace(
            bank.source, source_mode=SourceMode.FIXTURE_DEMO,
            authentication=replace(bank.source.authentication, authority=AuthenticationAuthority.FIXTURE),
        ))
        result = verify_refund(CASE, [fixture], replace(POLICY, source_mode=SourceMode.FIXTURE_DEMO))
        self.assertEqual(result.verification_status, VerificationStatus.CREDIT_CORROBORATED)
        self.assertTrue(result.simulated)
        self.assertFalse(result.real_case_can_close)
        self.assertEqual(verify_refund(CASE, [fixture], POLICY).verification_status, VerificationStatus.REJECTED_MATCH)

    def test_bank_validates_dates_amount_currency_and_order(self):
        s = VerificationStatus
        for candidate, outcome in (
            (bank_notice(event_date="2026-02-30"), s.DISCREPANCY_FLAGGED),
            (bank_notice(event_date="2026-11-23"), s.DISCREPANCY_FLAGGED),
            (bank_notice(event_date="2026-12-01"), s.DISCREPANCY_FLAGGED),
            (bank_notice(event_date="2026-12-02"), s.DISCREPANCY_FLAGGED),
            (bank_notice(event_date=None), s.INSUFFICIENT_EVIDENCE),
            (bank_notice(amount="2499", currency=None), s.INSUFFICIENT_EVIDENCE),
            (bank_notice(amount="USD 2499.00", currency="USD"), s.DISCREPANCY_FLAGGED),
            (bank_notice(amount="₹2,499.001"), s.DISCREPANCY_FLAGGED),
            (bank_notice(order_id="1042"), s.REJECTED_MATCH),
        ):
            with self.subTest(candidate=candidate.facts):
                result = verify_refund(CASE, [candidate], POLICY)
                self.assertEqual(result.verification_status, outcome)
                self.assertFalse(result.real_case_can_close)
        case = replace(CASE, refund_not_before=None)
        result = verify_refund(case, [bank_notice()], POLICY)
        self.assertIn("valid_transaction_date_window", result.missing_proof)

    def test_prior_valid_matches_survive_later_unrelated_evidence(self):
        prior = bank_notice()
        unrelated = bank_notice("later-other-ref", transaction_ref="REF-OTHER")
        claim = merchant_notice()
        results = [verify_refund(CASE, order, POLICY) for order in permutations((prior, claim, unrelated))]
        result = results[0]
        self.assertTrue(all(item == result for item in results))
        self.assertEqual(result.verification_status, VerificationStatus.CREDIT_CORROBORATED)
        self.assertIn("unrelated_evidence_ignored", result.reasons)
        self.assertEqual({item.source.source_ref for item in result.matched_evidence},
                         {"bank-credit-1042", "merchant-1042"})
        self.assertEqual(result.rejected_evidence[0].source.source_ref, "later-other-ref")

    def test_equivalent_duplicates_provide_one_match_and_conflicts_block_closure(self):
        prior = bank_notice()
        equivalent = bank_notice(amount="INR 2499.00")
        equivalent = replace(equivalent, source=replace(equivalent.source, observed_at=NOW))
        result = verify_refund(CASE, [prior, equivalent, prior], POLICY)
        self.assertEqual(result, verify_refund(CASE, [prior], POLICY))
        self.assertEqual(len(result.matched_evidence), 1)

        conflicting = bank_notice(amount="INR 1499.00")
        result = verify_refund(CASE, [conflicting, prior], POLICY)
        self.assertEqual(result, verify_refund(CASE, [prior, conflicting], POLICY))
        self.assertEqual(result.verification_status, VerificationStatus.DISCREPANCY_FLAGGED)
        self.assertEqual(result.matched_evidence, ())
        self.assertIn("conflicting_source_records", result.reasons)

        second_record = bank_notice("linked-credit-conflict", amount="INR 1499.00")
        result = verify_refund(CASE, [prior, second_record], POLICY)
        self.assertEqual(result.verification_status, VerificationStatus.DISCREPANCY_FLAGGED)
        self.assertEqual(result.matched_evidence[0].source.source_ref, prior.source.source_ref)
        self.assertTrue(result.case_open)

        mixed_provenance = replace(prior, source=replace(prior.source, synthetic=True))
        result = verify_refund(CASE, [prior, mixed_provenance], POLICY)
        self.assertEqual(result.verification_status, VerificationStatus.DISCREPANCY_FLAGGED)
        self.assertFalse(result.real_case_can_close)

    def test_confirmation_is_explicit_owner_and_after_matching_merchant_evidence(self):
        for confirmation in (
            confirm(actor_id="other"), confirm(case_id="other"), confirm(authenticated=False),
            confirm(confirmed=False), confirm(confirmed_at=OBSERVED - timedelta(seconds=1)),
            confirm(confirmed_at=NOW + timedelta(seconds=1)),
        ):
            with self.subTest(confirmation=confirmation):
                outcome = verify_refund(CASE, [merchant_notice()], POLICY, confirmation)
                self.assertEqual(outcome.verification_status, VerificationStatus.CLAIMED_PROCESSING)
                self.assertIn("owner_confirmation_not_established", outcome.reasons)
        acknowledgement = merchant_notice(EvidenceKind.RETURN_ACCEPTED)
        result = verify_refund(CASE, [acknowledgement], POLICY, confirm())
        self.assertEqual(result.verification_status, VerificationStatus.RETURN_ACKNOWLEDGED)
        result = verify_refund(CASE, [merchant_notice(), bank_notice()], POLICY, confirm())
        self.assertEqual(result.verification_status, VerificationStatus.USER_CONFIRMED_RESOLVED)
        self.assertIn("owner reporting receipt", result.residual_uncertainty)
        payload = json.loads(json.dumps(result.to_dict()))
        self.assertEqual(payload["verification_status"], "USER_CONFIRMED_RESOLVED")
        self.assertEqual(len(payload["source_references"]), 2)
