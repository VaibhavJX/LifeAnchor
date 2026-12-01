# Phase 5 ProofGap contract

`backend/proofgap/engine.py` is a pure Python verifier. Call `verify_refund(case, evidence, policy, confirmation=None)` with the accumulated evidence for one owned case. The same inputs and evaluation time give the same result. Feed earlier accepted evidence back into subsequent evaluations so that a later unrelated message cannot erase a prior match.

## Input schema and ownership

| Input | Fields and source |
| --- | --- |
| `CaseExpectation` | `case_id`, `owner_id`, `order_id`, `refund_amount` as `Money(minor_units, currency)`, optional `transaction_ref`, and optional `refund_not_before` as a calendar date. The backend loads the case and ownership. Establish the expected transaction reference independently of the bank alert under evaluation. |
| `EvidenceFacts` | `kind` is `return_accepted`, `merchant_refund_claim`, `bank_credit_alert`, or `other`. Optional extracted fields are `order_id`, `transaction_ref`, `amount`, `currency`, and `event_date`. Dates use `YYYY-MM-DD` or a Python date. Unknown facts remain null. |
| `EvidenceSource` | Original `source_ref`, `source_mode` (`fixture_demo` or `live_gmail`), `synthetic` (defaults to true), trusted `sender_domain`, optional `authentication`, provider `received_at`, and backend `observed_at`. Timestamps use timezone-aware datetimes. |
| `SenderAuthentication` | `authority` (`verified_gmail` or `fixture`), `signing_domain`, `dkim_pass`, and `dmarc_pass`. Build these fields only from trusted provider verification or the controlled fixture harness. An arbitrary email header or body claim does not establish authentication. [RFC 8601 trust boundary](https://www.rfc-editor.org/rfc/rfc8601.html) |
| `VerificationPolicy` | `source_mode`, explicit timezone-aware `as_of`, exact `merchant_domains` and `bank_domains` allowlists, and `synthetic` (defaults to true). Domain comparison is case insensitive and uses exact matches. |
| `OwnerConfirmation` | `case_id`, `actor_id`, `confirmed_at`, `authenticated`, and `confirmed`. Create it from an explicit authenticated owner action after matching merchant evidence was observed. Do not accept this object from Gemini or public request JSON. |

**Member 1.** Map `EmailEvidenceExtraction.email_type` to a supported kind, `txn_ref` to `transaction_ref`, and retain the amount as exact decimal text or `Money`. `normalize_money` accepts the agreed initial currencies INR, USD, EUR, GBP, AED, JPY, BHD, and KWD. It supports ₹, INR, Rs., and valid Indian and Western digit grouping. It rejects floats, unsupported currencies, conflicts between currency labels, and amounts requiring rounding. Order and transaction references are case sensitive and retain leading zeros and punctuation. Send a trusted currency separately when the extracted amount has no currency label. Member 1's extracted sender domain can be used as a hint but carries no authority for verification.

**Member 2.** Supply canonical message IDs, trusted envelope sender domains, trustworthy authentication results, receipt times, and the fixture or synthetic mailbox indicator. A live Gmail API response from the team's synthetic inbox still carries `synthetic=True`. If the connector cannot establish where an authentication result came from, leave it unverified. The engine requires DKIM and DMARC passes with an exactly aligned signing domain and the appropriate authentication authority before using bank evidence. It also checks the independent transaction reference, exact amount and currency, and a transaction date between the trusted refund start and the UTC day of mailbox receipt. The verification tests use synthetic inputs and cover all seven decisions, ₹2,499 with missing and unrelated references, carried-forward matches, duplicate and contradictory messages, source cohort separation, and explicit owner confirmation. Add adapter-level tests for the normalized metadata and trust boundary when the live connector is available.

## Output schema for Member 4

| Field | Meaning |
| --- | --- |
| `verification_status` | One of the seven decisions below. Use it as the displayed status. |
| `reasons`, `missing_proof` | Ordered lists of machine-readable reason or evidence-gap codes. |
| `matched_evidence`, `rejected_evidence` | Findings with `kind`, `status`, `reasons`, `missing_proof`, and optional `source`. A source contains `source_ref`, `source_mode`, and `simulated`. |
| `source_references` | Unique references to evaluated sources, including rejected sources. |
| `next_recommended_action`, `residual_uncertainty` | Action code and displayable explanation of what the evidence can establish. |
| `case_open`, `simulated`, `real_case_can_close` | State within the selected source cohort, simulation label, and whether this result can close a real case. A simulated resolution always has `real_case_can_close=false`. |

| Decision | Display interpretation |
| --- | --- |
| `RETURN_ACKNOWLEDGED` | Merchant accepted the return. Receipt is unknown. |
| `CLAIMED_PROCESSING` | Merchant reported issuance. Receipt is unknown. |
| `INSUFFICIENT_EVIDENCE` | Proof is missing. Refund failure is undetermined. |
| `REJECTED_MATCH` | Evidence is for an unrelated order, transaction, or source cohort. |
| `DISCREPANCY_FLAGGED` | Linked evidence conflicts. Review is required. |
| `CREDIT_CORROBORATED` | An authenticated bank notice supports the link. Final settlement is unverified. |
| `USER_CONFIRMED_RESOLVED` | The authenticated owner confirmed receipt after a matching merchant claim. Display as owner-confirmed. |

Example payload for a simulated same-amount credit with an unrelated reference.

```json
{
  "verification_status": "REJECTED_MATCH",
  "reasons": ["transaction_reference_mismatch"],
  "matched_evidence": [],
  "rejected_evidence": [{
    "kind": "bank_credit_alert",
    "status": "REJECTED_MATCH",
    "reasons": ["transaction_reference_mismatch"],
    "missing_proof": [],
    "source": {"source_ref": "fixture-bank-other", "source_mode": "fixture_demo", "simulated": true}
  }],
  "missing_proof": ["matching_refund_evidence"],
  "source_references": [{"source_ref": "fixture-bank-other", "source_mode": "fixture_demo", "simulated": true}],
  "next_recommended_action": "ignore_unrelated_evidence",
  "residual_uncertainty": "Simulation only. The evidence refers to a different order, transaction, or source cohort.",
  "case_open": true,
  "simulated": true,
  "real_case_can_close": false
}
```

The existing demo check and receipt routes include this object as `proofgap` alongside their existing compatibility fields. Demo scenario buttons represent alternative synthetic messages. Unrelated or incorrect scenario messages remain visible in the current result without replacing stored matched evidence. A future live adapter should supply the full retained evidence snapshot, including linked discrepancies. Shared Gate 1 and live mailbox binding remain unverified. The current LifeLedger recorder rejects a caller-supplied bank outcome until the backend can persist an actual ProofGap result from that trusted integration.
