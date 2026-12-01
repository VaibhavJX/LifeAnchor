"""Offline Member 1 contract tests; no provider calls or shared database access."""

import json
import unittest
from datetime import date, datetime
from decimal import Decimal, localcontext

from pydantic import ValidationError

from backend.ai.schemas import (
    EmailEvidenceExtraction,
    FollowupDraftOutput,
    UserIntentExtraction,
)


INTENT_FIELDS = {"responsibility_type", "item_name", "expected_amount", "order_id", "deadline", "gmail_search_query"}
EVIDENCE_FIELDS = {"email_type", "sender_domain", "order_id", "amount", "currency", "txn_ref", "event_date", "promised_date", "evidence_quote"}


def payload(model, **overrides):
    return dict.fromkeys(model.model_fields) | overrides


class Member1SchemaTests(unittest.TestCase):
    def test_workflow_field_names_and_explicit_unknowns(self):
        for model, fields in (
            (UserIntentExtraction, INTENT_FIELDS),
            (EmailEvidenceExtraction, EVIDENCE_FIELDS),
            (FollowupDraftOutput, {"subject", "body"}),
        ):
            with self.subTest(model=model.__name__):
                self.assertEqual(set(model.model_fields), fields)
                self.assertEqual(model.model_validate(payload(model)).model_dump(mode="json"), dict.fromkeys(fields))
                with self.assertRaises(ValidationError):
                    model.model_validate({})
                with self.assertRaises(ValidationError):
                    model.model_validate(payload(model, verified=True))

    def test_exact_money_normalization(self):
        for raw, expected in (
            ("₹2,499", "2499"), ("INR 2,499.00", "2499.00"),
            ("Rs.2499", "2499"), ("Rs 2,499.123456", "2499.123456"),
            ("1,23,456.789", "123456.789"), ("1,234,567.8900", "1234567.8900"),
            ("0002499.00", "2499.00"), (0, "0"), (Decimal("0.001"), "0.001"),
            ("123456789012345678901234567890.123456789", "123456789012345678901234567890.123456789"),
        ):
            with self.subTest(raw=raw), localcontext() as context:
                context.prec = 6  # Construction/serialization must not round to context precision.
                for model, field in ((UserIntentExtraction, "expected_amount"), (EmailEvidenceExtraction, "amount")):
                    obj = model.model_validate(payload(model, **{field: raw}))
                    self.assertIsInstance(getattr(obj, field), Decimal)
                    self.assertEqual(json.loads(obj.model_dump_json())[field], expected)
                    self.assertEqual(model.model_validate_json(obj.model_dump_json()), obj)

    def test_unsafe_or_ambiguous_amounts_are_rejected(self):
        for value in (True, 2499.01, float("nan"), "NaN", "Infinity", "-1", "-0", "1e3", "1,23", "24,99", "1.234,56", "$2,499", "", "unknown", "1 234", "1,234,56", "1." , "9" * 101):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                UserIntentExtraction.model_validate(payload(UserIntentExtraction, expected_amount=value))
        with self.assertRaises(ValidationError):
            UserIntentExtraction.model_validate_json(json.dumps(payload(UserIntentExtraction, expected_amount=2499.01)))

    def test_calendar_dates_and_no_inferred_year(self):
        for model, field in ((UserIntentExtraction, "deadline"), (EmailEvidenceExtraction, "event_date"), (EmailEvidenceExtraction, "promised_date")):
            for value in ("2028-02-29", date(2028, 2, 29)):
                with self.subTest(field=field, value=value):
                    obj = model.model_validate(payload(model, **{field: value}))
                    self.assertEqual(obj.model_dump(mode="json")[field], "2028-02-29")
            for value in ("2026-02-29", "2026-13-01", "23 Nov", "tomorrow", "20261123", "2026-11-23T00:00:00Z", 1795392000, datetime(2026, 11, 23)):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    model.model_validate(payload(model, **{field: value}))

    def test_currency_validation_and_no_inference(self):
        self.assertEqual(EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, currency="inr")).currency, "INR")
        for value in ("₹", "$", "Rs", "XYZ", " INR ", 123, "US"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, currency=value))
        with self.assertRaises(ValidationError):
            EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, amount="₹2,499", currency="USD"))
        self.assertIsNone(EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, amount="₹2,499")).currency)
        # Preserve fractional precision; downstream storage/scale policy must never silently round.
        obj = EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, amount="1.234", currency="INR"))
        self.assertEqual(obj.model_dump(mode="json")["amount"], "1.234")

    def test_identifiers_preserve_exact_reference(self):
        for field in ("order_id", "txn_ref"):
            self.assertEqual(getattr(EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, **{field: "#00Ab-1042/x:y.z_1"})), field), "#00Ab-1042/x:y.z_1")
            for value in (1042, True, "", " 1042", "10 42", "1042\n", "а1042", "x" * 129):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, **{field: value}))

    def test_sender_domain_syntax_is_not_authentication(self):
        obj = EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, sender_domain="MAIL.Example.com"))
        self.assertEqual(obj.sender_domain, "mail.example.com")
        for value in ("person@example.com", "https://example.com", "example.com:443", "localhost", "-bank.example", "bank..example", "127.0.0.1", "bank.example."):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, sender_domain=value))

    def test_text_types_and_verbatim_quotes(self):
        quote = "  Refund issued.\nReference: 001042.  "
        self.assertEqual(EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, evidence_quote=quote)).evidence_quote, quote)
        for model in (UserIntentExtraction, EmailEvidenceExtraction, FollowupDraftOutput):
            text_field = {UserIntentExtraction: "item_name", EmailEvidenceExtraction: "evidence_quote", FollowupDraftOutput: "body"}[model]
            for value in ("", " \n\t", 42, {"nested": "value"}, "a\x00b"):
                with self.subTest(model=model.__name__, value=value), self.assertRaises(ValidationError):
                    model.model_validate(payload(model, **{text_field: value}))

    def test_proposed_draft_is_only_subject_and_body(self):
        draft = FollowupDraftOutput(subject="Refund status for order #1042", body="Please confirm the status.\nThank you.")
        self.assertEqual(set(json.loads(draft.model_dump_json())), {"subject", "body"})
        with self.assertRaises(ValidationError):
            FollowupDraftOutput(subject="Hi\r\nBcc: other@example.com", body="Status?")

    def test_flat_nullable_required_json_schema(self):
        for model in (UserIntentExtraction, EmailEvidenceExtraction, FollowupDraftOutput):
            schema = model.model_json_schema()
            self.assertEqual(set(schema["required"]), set(model.model_fields))
            self.assertFalse(schema["additionalProperties"])
            self.assertNotIn("$defs", schema)
            for name, field in schema["properties"].items():
                self.assertNotIn("default", field)
                types = {branch["type"] for branch in field["anyOf"]}
                self.assertEqual(types, {"string", "null"}, name)
                if name in {"expected_amount", "amount"}:
                    self.assertNotIn("number", types)

    def test_schema_does_not_promote_claims_to_proof(self):
        merchant = EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, email_type="merchant_refund_issued", amount="2499", order_id="1042"))
        unrelated = EmailEvidenceExtraction.model_validate(payload(EmailEvidenceExtraction, email_type="bank_credit_alert", amount="2499", txn_ref="OTHER-REF"))
        self.assertIsNone(merchant.txn_ref)
        self.assertIsNone(unrelated.order_id)
        self.assertNotIn("status", merchant.model_dump())
        self.assertNotIn("verified", unrelated.model_dump())


if __name__ == "__main__":
    unittest.main()
