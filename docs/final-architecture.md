# LifeAnchor architecture

```mermaid
flowchart LR
    Browser["Owner's browser"] -->|Bearer JWT| API["FastAPI"]
    Schedule["n8n Schedule Trigger"] -->|X-Service-Token| API
    API -->|Structured intent and evidence| Gemini["Gemini"]
    API -->|JSON-RPC over stdio| Gmail["Gmail MCP"]
    API -->|JSON-RPC over stdio| Ledger["LifeLedger MCP"]
    Ledger --> ProofGap["Deterministic ProofGap"]
    Ledger --> PG["PostgreSQL / AWS RDS"]
    API -->|Claims and leases| PG
    API -->|Private provenance and narration cache| S3["AWS S3"]
    API -->|Saved result to speech| Voice["ElevenLabs"]
```

## Design and data flow

1. The browser submits a responsibility under the account’s JWT. Gemini validates structured intent and grounded evidence when enabled. The fixture path runs without provider keys.
2. FastAPI anchors mailbox searches to the saved order. It passes the authenticated user UUID as trusted MCP metadata and validates source-mode labels on search and message replies. Gmail returns either synthetic examples or messages from the dedicated, authorized mailbox.
3. LifeLedger starts a short PostgreSQL transaction, validates evidence ownership and source provenance, and deduplicates evidence by case, source mode and source ID. ProofGap evaluates the persisted evidence. The model, browser, and scheduler have no direct path to record a financial outcome.
4. ProofGap evaluates matching order and transaction references, exact minor-unit amounts, currency, dates, and source authority. A bank notice can support corroboration only when it links to an independently supported refund reference. Unrelated equal-amount credits are rejected. A recorded user confirmation has its own status and requires the authenticated owner and matching merchant evidence.
5. PostgreSQL stores the case, evidence, due checks, attempts, approvals, tool invocations and timeline. The latest status and reasons are returned to the frontend. Requests to external services occur outside the ledger’s transaction.
6. n8n authenticates to the internal run endpoint. The backend selects due owned jobs, claims them atomically, and fences stale workers. LifeLedger persists evidence, the decision and successful attempt together. Temporary failures advance retry times by 60, 120 and 240 seconds. A completed or cancelled lease cannot commit a late result.
7. S3 archives minimal case provenance when available. It omits raw message bodies and uses scoped keys, conditional writes and checksums. Narration is generated from persisted ProofGap text. The API returns a short-lived download link or a text explanation.

## Key API entry points

| Operation | Endpoint |
| --- | --- |
| Register or sign in | `POST /api/auth/register`, `POST /api/auth/login` |
| Create and retrieve | `POST /api/cases`, `GET /api/cases`, `GET /api/cases/{id}` |
| Dashboard and MCP history | `GET /api/state` |
| Manual check or individual evidence verification | `POST /api/cases/{id}/evidence/check`, `POST /api/cases/{id}/evidence/{evidence_id}/verify` |
| Draft preview and decision | `POST /api/cases/{id}/approvals`, `POST /api/cases/{id}/approvals/{approval_id}/decision` |
| Explicit receipt confirmation | `POST /api/cases/{id}/confirm-receipt` with `{"confirmed":true}` |
| Owner scheduling | `POST` and `GET /api/cases/{id}/followups`, `POST /api/cases/{id}/followups/{job_id}/cancel` |
| Run due jobs | `POST /api/internal/followups/run` with `X-Service-Token` and a stable run key |
| Private snapshot and speech | `POST /api/cases/{id}/provenance`, `POST /api/cases/{id}/explain-audio` |
| Health | Public `GET /api/health` for readiness and owner-authenticated `GET /api/integrations/status` for service observations |

Gmail retains legacy `search_emails` and `get_email_details` alongside canonical `search_messages`, `get_message`, and `get_thread`. The API distinguishes `live_gmail` transport from `fixture_demo` transport. A case using the dedicated synthetic mailbox keeps its simulation label even when Google serves the messages. The health screen marks configured Gemini, S3 and ElevenLabs services as awaiting verification until a real request succeeds. The n8n tile records that the backend observed a scheduled attempt for that account. [Manual workflow payloads](member-3-phase-6-backend.md) · [Scheduler payloads](member-3-phase-7-followups.md) · [Audio and provenance](member-3-phase-8-storage-audio.md)
