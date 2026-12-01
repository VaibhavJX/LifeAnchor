# Phase 6 manual workflow handoff

## Member 4 API

Use the bearer token from [registration or login](member-3-phase-3-auth.md). The browser should use the API's top-level `verification_status` for the evidence badge and `case_status` for the case lifecycle. Display the simulation label whenever `simulated` is true. `proofgap.real_case_can_close` remains false for simulated outcomes.

| Method and route | Request | Success response |
| --- | --- | --- |
| `POST /api/cases` | `{"prompt":"Track my ₹2,499 headphone refund for order #1042"}` | `200` with the workflow payload below. To recheck an existing owned fixture case, include its `case_id`. Stored case facts stay authoritative. |
| `POST /api/cases` | `{"title":"Track my application","category":"application"}` | `200 {"case_id":"LA-…","status":"open"}`. The original manual creation contract also accepts optional due date, order, merchant, and exact minor-unit amount and currency. |
| `GET /api/cases` | None | `200 {"cases":[…]}` with the caller's cases. |
| `GET /api/cases/{id}` | None | `200` with the same workflow shape, the last saved ProofGap result if present, and `due_job` when queued work exists. |
| `POST /api/cases/{id}/evidence/check` | `{}` or `{"query_hint":"refund issued"}` | `200` with the refreshed workflow payload. This is the immediate manual check. |
| `POST /api/cases/{id}/evidence/{evidence_id}/verify` | Empty | `200 {"decision":"REJECTED_MATCH","case_status":"awaiting_user_confirmation","reason_codes":["order_mismatch"],"simulated":true}` for the unrelated sample credit. This logs an item-level evaluation and keeps the whole-case decision separate. |
| `POST /api/cases/{id}/approvals` | `{}` to preview the template, or `{"draft_text":"Please confirm the status of order #1042."}` | `201` with an `approval_id`, `draft_text`, `draft_source`, `status:"pending"`, and `sent:false`. |
| `POST /api/cases/{id}/approvals/{approval_id}/decision` | `{"decision":"approve","draft_text":"Please confirm the status of order #1042."}` or `{"decision":"reject"}` | `200 {"status":"approved_not_sent","sent":false}` or `200 {"status":"rejected","sent":false}`. |
| `POST /api/cases/{id}/confirm-receipt` | `{"confirmed":true}` | `200` with the workflow payload and `verified:true` after matching merchant evidence. When proof is missing, `verified:false` and the case remains open. |
| `POST /api/cases/{id}/followups` | `Idempotency-Key` header and optional `{"query_hint":"refund issued"}` | `202` with `job_id`, `status:"queued"`, `query_hint`, and job timestamps. This route stores the request for a future worker. |
| `GET /api/cases/{id}/followups` | None | `200 {"jobs":[…]}` with the owned case's job history. |

The existing `/api/state` and `/api/demo/*` routes remain available. The canonical synthetic workflow runs on cases created from a natural-language prompt or the refund demo. An ordinary manual case does not accept synthetic Gmail evidence. `source_mode` describes the evidence in the case. When a deployment is configured for live Gmail but the connector is unavailable, the state endpoint reports `gmail_mode:"unavailable"`.

### Workflow response example

The following abbreviated response is from the manual evidence check. Case IDs and timestamps are examples.

```json
{
  "case_id": "LA-EXAMPLE",
  "status": "awaiting_user_confirmation",
  "case_status": "awaiting_user_confirmation",
  "decision": "CLAIMED_PROCESSING",
  "verification_status": "CLAIMED_PROCESSING",
  "source_mode": "fixture_demo",
  "simulated": true,
  "case": {
    "id": "LA-EXAMPLE",
    "order_id": "1042",
    "amount_minor": 249900,
    "currency": "INR"
  },
  "timeline": [{"kind":"verification","decision":"CLAIMED_PROCESSING"}],
  "evidence": [
    {"source_ref":"mail-return-1042","source_mode":"fixture_demo","type":"return_accepted"},
    {"source_ref":"mail-1042-issued","source_mode":"fixture_demo","type":"merchant_refund_claim"},
    {"source_ref":"mail-credit-unrelated","source_mode":"fixture_demo","type":"bank_credit_alert"}
  ],
  "missing": ["bank_credit_evidence_or_owner_confirmation"],
  "trace": [
    {"server":"gmail_demo","tool":"get_email_details","status":"ok","fixture":true},
    {"server":"gmail_demo","tool":"search_emails","status":"ok","fixture":true}
  ],
  "explanation": "Simulation only. The merchant reported issuing a refund. Credit receipt is unknown.",
  "integrations": {"intent":null,"evidence":"fixture","explanation":"fixture_template"},
  "due_job": null
}
```

The complete response includes the [ProofGap object](member-3-phase-5-proofgap.md) with matched and rejected findings and source references. The `evidence` array is the record of collected evidence. Use `proofgap.matched_evidence` to render which items supported the decision. In particular, a bank alert in `evidence` may be rejected.

Error bodies retain `{"error":{"code":"…","message":"…","request_id":"…"}}`. The API returns `401` for invalid credentials, `403` for cross-account access, `409` for source, prompt, or approval conflicts, `422` for invalid input, `502` for malformed provider output, `504` for timeouts, and `503` for unavailable tools, databases, or the gated live Gmail integration.

## Integration status and team handoff

**Member 1.** The branch reuses the intent client and typed schemas from `5c88fd3`. Set `LIFEANCHOR_INTENT_MODE=gemini`, `GEMINI_API_KEY`, and `GEMINI_MODEL` to use the provider for responsibility prompts. The tests cover the adapter and Member 1's client with mocked SDK responses. Email extraction and explanation services are still proposed in Member 1's contract. Phase 6 uses validated fixture evidence and a deterministic explanation based on ProofGap's wording.

**Member 2.** The new synthetic tests in `tests/test_manual_workflow.py` exercise `search_emails(query, max_results)` followed by `get_email_details(message_id)` over actual JSON-RPC stdio. Search returns a list of message IDs. Read returns the requested ID, observed sender domain, bounded subject and body, source mode, and simulation marker. The OAuth prototype on `main` moved from `newAnchor` to `backend/mcp_servers/gmail_read.py` in `53cee47`. It still uses `search_messages` and `get_message` and has no compatible account-binding contract on `member-3`. Live Gmail remains gated. When the integration is available, test owner binding and provider-authenticated metadata before enabling it. The existing bridge and shared lifecycle test file keep their interfaces.

## Local manual Gate 2 demonstration

1. Register or sign in, then submit the sample prompt for order #1042 and ₹2,499.
2. Inspect the persisted return, the `RETURN_ACKNOWLEDGED` result, and actual search and read traces. Attempting receipt confirmation at this point leaves the case open.
3. Run the manual evidence check. The merchant issuance supports `CLAIMED_PROCESSING`. ProofGap rejects the unrelated ₹2,499 bank notice and does not mark the money received.
4. Preview a draft and approve or reject it. The result records `sent:false`.
5. Confirm receipt as the case owner. The simulation becomes `USER_CONFIRMED_RESOLVED`. Retrieve it again to verify the evidence, actor, timestamp, timeline, and decision survived.

**Local fixture manual Gate 2 passed.** Shared Gate 2, live Gmail, and live Gemini were not verified. Apply the `8e716aa0c540` migration before running the updated backend. The scheduler route remains gated and voice is outside this phase.
