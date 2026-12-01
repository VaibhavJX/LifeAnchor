# Phase 4 LifeLedger and Gate 1

LifeLedger still runs over JSON-RPC stdio. FastAPI passes the validated account UUID in `params._meta["lifeanchor/actor_id"]` through the existing bridge. Tool arguments are validated separately. They reject identity fields and other unexpected input. Keep the stdio process behind the trusted backend boundary. A client or model payload cannot supply the actor metadata through the API.

## Tool handoff

The existing demo tool names and HTTP routes remain available. The upgraded manifest uses typed input schemas.

| LifeLedger tool | Contract |
| --- | --- |
| `create_life_case`, `get_case`, `get_cases` | Create and retrieve cases for the authenticated account. Creation can include `initial_evidence` in the same transaction. Consumers can use `amount_minor` with uppercase `currency` for exact monetary values. |
| `append_evidence` | Accepts `{case_id, evidence}`. Evidence requires `evidence_type`, `source_mode`, and the original provider message or source ID in `source_ref`. The first insert preserves event time, extracted facts, authentication results, and optional provenance key and SHA-256. Retries for the same case, source mode, and source ID return the original row with `already_existing: true`. |
| `update_case_state` | Accepts `{case_id, status, reason_code}`. The ordinary tracking states are `open` and `waiting`. Final states are protected from ordinary state changes. |
| `record_verification_decision` | Accepts `{case_id, decision, reason_code, evidence_ids}`. Related evidence must belong to the same case and owner. LifeLedger persists the outcome and the evidence references in the timeline. The backend is responsible for deterministic proof policy before calling this tool. There is no public API that accepts verification decisions or raw tool names. |
| `verify_completion` | Records the explicit owner confirmation against matching merchant claim evidence. An accepted return by itself cannot resolve a case. |
| `prepare_followup_draft`, `review_draft` | Store drafts and the owner's approval or rejection. A repeated review with the same decision is safe. A conflicting review returns `409`. The approval workflow records `sent: false`. |
| `record_mcp_tool_log` | Records an allowlisted Gmail server and tool, status, duration, and request correlation ID. Tool payloads, OAuth credentials, and raw provider errors are excluded. |
| `create_followup_job`, `get_followup_jobs` | Persist queued jobs and retrieve case-scoped job history. The same owner, case, and idempotency key return the original job. Reusing the key for another case returns `409`. |

Use an authenticated `POST /api/cases/{id}/followups` with an `Idempotency-Key` header and optional empty JSON body to queue a job. The response is `202` with the job ID and status. `GET /api/cases/{id}/followups` returns `{"jobs":[...]}`. Phase 4 stores jobs. The scheduler and ProofGap integration are separate stages. S3 provenance pointers can be stored now, with uploads handled by the later storage integration.

The changes reuse the existing PostgreSQL schema. Evidence inserts, status updates, timeline entries, approvals, logs, and job writes run through LifeLedger. Per-case write locks and PostgreSQL unique constraints protect concurrent updates and retries.

## Gate 1 results

| Required check | Isolated local result | Shared deployment result |
| --- | --- | --- |
| Unauthorized requests return `401` | **PASS**. Protected routes and scheduler credentials were checked. | **NOT VERIFIED** |
| Cross-user access returns `403` | **PASS**. Case, evidence, approval, and follow-up restrictions were exercised. | **NOT VERIFIED** |
| PostgreSQL data survives an application restart | **PASS**. A second Uvicorn process recovered the case, both evidence items, the decision, the approval, the job, and tool activity from the same PostgreSQL database. | **NOT VERIFIED** on AWS RDS |
| Existing MCP tool calls work | **PASS**. The legacy refund flow, tool manifest, and new tools ran over actual stdio subprocesses. | **NOT VERIFIED** |
| Sensitive credentials remain server-side | **PASS**. Generated test credentials were absent from public pages, protected data responses, and persisted tool summaries. | **NOT VERIFIED** with deployed secrets |
| Gmail mailbox ownership is enforced | **PASS** for the local authorization guard. A non-owner is denied before provider access. The configured owner is also blocked while the live integration is disabled. | **NOT VERIFIED** against a live OAuth mailbox |

**Shared Gate 1 is NOT VERIFIED.** Local results are from the isolated `lifeanchor_test` PostgreSQL database. Leave `GMAIL_MODE=demo` on the shared deployment until its authorization, persistence, and mailbox binding are verified.

### Member 2 integration

Phase 4 uses the existing `call_mcp(..., actor_id=...)` convention and the same JSON-RPC protocol version. The bridge and shared lifecycle test file required no edits. Keep that actor argument when adding Gmail features. The backend's fixture calls now route their sanitized trace through LifeLedger. Future live Gmail work must use the authorized mailbox owner's account ID before calling the provider.
