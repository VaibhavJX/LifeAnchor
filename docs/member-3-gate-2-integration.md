# Gate 2 manual HTTP integration

This repair addresses the combined HTTP failures in Member 1’s `MEMBER1_PHASE4_INTEGRATION.md` audit. It uses Member 2’s Gmail contract from `52da139` and the updated Member 1 grounding regression.

## Running the combined workflow

Apply `alembic upgrade head`. Keep `GMAIL_MODE=demo`. Set `LIFEANCHOR_INTENT_MODE=gemini` and `LIFEANCHOR_EVIDENCE_MODE=gemini` with server-side `GEMINI_API_KEY` and `GEMINI_MODEL` to use the combined provider path. The default fixture mode remains available without provider credentials.

1. Create the case with “Track my ₹2,499 headphone refund for order #1042”. The backend sends the authenticated actor UUID as string MCP metadata. It applies Member 2’s source-mode adapter to the nested message before extraction, and saves the metadata returned by `get_email_provenance` separately from the extracted evidence. Observed auth headers confer no verification authority.
2. Run `POST /api/cases/{id}/evidence/check`. The canonical fixture check continues the saved return conversation. An optional query hint searches other messages for that order. The normal #1042 run goes from `RETURN_ACKNOWLEDGED` to `CLAIMED_PROCESSING`. The bank fixture lacks an independent transfer reference and cannot corroborate receipt.
3. Request `POST /api/cases/{id}/approvals` for an editable subject and body based on the saved missing proof. The saved draft body and existing approval flow retain `sent:false`. Explicit owner confirmation produces `USER_CONFIRMED_RESOLVED` for the synthetic case.

Text explanations consume the persisted ProofGap result. Fixture mode uses Member 1’s local renderer. The Gemini path allows a bounded provider attempt and falls back to the saved explanation when needed. External AI runs between completed short LifeLedger transactions. The manual routes have a 115-second workflow deadline. Evidence extraction runs as one concurrent batch of up to five messages, each with Member 1’s 47-second retry budget. A timeout before persistence returns `504 workflow_timeout`.

## Verification and scope

The combined regression uses FastAPI, actual Member 2 Gmail and LifeLedger subprocesses, and isolated PostgreSQL. The Gemini response boundary is mocked while Member 1’s real grounding, explanation, and draft code runs. Tests cover actor scoping, nested response adaptation, conflicting source rejection, stored provenance, exact currency, the unconfirmed bank message, and an overall timeout.

The previous intermittent discrepancy could arise when the application clock lagged the PostgreSQL observation clock. ProofGap now uses PostgreSQL time for both evaluation and new confirmation timestamps. A regression deliberately skews the application clock, and the #1042 assertions include `proofgap.reasons` if a verdict differs.

Shared deployment testing with live Gemini and the team’s Gate 1 checks remain pending. The Gmail bridge dispatches fixture mode only.
