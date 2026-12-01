# LifeAnchor Round 2 — Member 3 Phase 1 Audit & Contract Freeze

**Scope:** Repository audit, database/API contract proposal, environment requirements, and cross-member handoff only. This is a design artifact; no application code, credentials, or remote branches were changed.

**Repository reviewed** `VaibhavJX/LifeAnchor` at commit `0399a086ae768b99839cec83d75c1b67a3dad8a6` on 2026-12-01. The branch and implementation observations below describe that audit snapshot. See the [Phase 2 handoff](member-3-rds-setup.md) for the PostgreSQL work.

## 1. Repository and Git audit

### Repository contents

The reviewed revision contains 12 tracked files:

| Path | Current role |
|---|---|
| `.gitignore`, `README.md`, `requirements.txt`, `run.py` | Project setup, dependencies, launcher |
| `backend/__init__.py`, `backend/main.py`, `backend/mcp_bridge.py` | FastAPI routes and stdio JSON-RPC MCP client |
| `backend/mcp_servers/gmail_demo.py` | Synthetic Gmail fixture MCP server |
| `backend/mcp_servers/lifeledger.py` | LifeLedger MCP server backed by local SQLite |
| `frontend/index.html` | Single-file browser dashboard with backend and local-preview modes |
| `data/.gitkeep` | Local SQLite data directory placeholder |
| `tests/test_flow.py` | Three unittest lifecycle/API checks |

The code is a small, self-contained FastAPI prototype. The browser calls FastAPI; FastAPI launches short-lived MCP stdio subprocesses for Gmail fixtures and LifeLedger. LifeLedger creates SQLite tables lazily. There is no PostgreSQL, AWS storage, authentication, live Gmail, Gemini, ProofGap module, follow-up job runner, or n8n contract implementation in this revision.

### Git state and safe branch plan

- At the time of this audit, GitHub showed only `main` at the reviewed commit. The team later created `dev` from that same commit.
- This chat workspace has no LifeAnchor working tree, so local `git status`, local branches, and uncommitted repository edits cannot be inspected. A network clone was unavailable in this environment.
- Do **not** create the feature branch from `main` and call it “from dev”; that would violate the requested base. Before implementation, obtain a local checkout and confirm whether `dev` exists in the team’s actual clone. If absent, agree with the team on the intended base before branching.
- No repository files were changed by this Phase 1 audit. Therefore no uncommitted work was overwritten.

## 2. Existing implementation, gaps, and risks

### Working behavior to preserve

- `GET /api/health` and `GET /api/state` power the current dashboard’s health probe and refresh.
- `POST /api/cases` creates a manual responsibility using `title`, `category`, `description`, and optional `due_at`; current clients expect `{case_id, status}`.
- `/api/demo/discover`, `/api/demo/check`, `/api/demo/draft`, `/api/demo/review`, `/api/demo/verify`, and `/api/demo/reset` exercise the fixture lifecycle. Approval is recorded as `approved_not_sent`; no email is sent.
- The fixture distinguishes no message, wrong order, wrong amount, and merchant-issued refund. A merchant-issued message alone does not mark money received. Keep the fixture mode and source labeling available as a fallback.
- MCP tool names in use: LifeLedger `get_cases`, `create_life_case`, `record_followup_check`, `prepare_followup_draft`, `review_draft`, `verify_completion`, `reset_demo`; Gmail fixture `search_return_email`, `check_refund_update`.

### Missing functionality and technical debt

- No `backend/auth.py`, `backend/db.py`, `backend/services/aws_storage.py`, `backend/proofgap/engine.py`, `.env.example`, or migration system exists.
- LifeLedger stores `cases` and `actions` in SQLite. Neither table has `user_id`; there is no owner isolation or durable managed database configuration.
- Current case states and evidence are prototype-specific. Evidence stores only JSON references, and does not model trusted sender, transaction reference, date, currency, provenance hash, or source mode.
- The flow is synchronous and scenario-driven. There are no durable follow-up jobs, leases, retry state, idempotency keys, or scheduled-job audit rows.
- `TRACE` in `main.py` is a process-global list, not per-user or durable. MCP logs and decisions do not survive restarts.
- Tests claim a temporary DB but set `self.db` without directing the MCP bridge to it. The bridge hard-codes `data/lifeanchor.sqlite3`; test setup/teardown call the global reset tool. This can mutate shared local demo data and does not test isolation.
- Requirements are only FastAPI, Uvicorn, Pydantic, and HTTPX. They do not support PostgreSQL, migrations, password hashing/JWT, or S3.
- `/api/state` returns all cases/actions in the shared database. The frontend displays fixture mode, but that label is not access control.

### Security findings

1. **Critical before any private data or Gmail OAuth:** every case/demo API route is unauthenticated. A caller can read shared state, create or alter records, prepare/review drafts, confirm completion, and call `/api/demo/reset` to erase the shared demo data.
2. **No ownership boundary:** cases and actions have no owner column; route parameters are not checked against an authenticated user. Adding JWT alone is insufficient until every database/MCP operation is user-scoped.
3. **No service-to-service authorization:** there is no internal follow-up route or service token yet. Do not expose an unauthenticated scheduler trigger.
4. **Error detail exposure:** `main.py` turns arbitrary MCP exception strings into HTTP 400 `detail` values. Return stable public error codes and keep internals in sanitized logs instead.
5. **Potentially sensitive logging:** current trace entries are limited, but the future contract must never log OAuth/service/JWT secrets or raw bank-email bodies. The future durable tool log must be allowlisted/sanitized.
6. **Prototype completion semantics:** the manual confirm endpoint relies on a client boolean and any prior evidence; without identity/auth this is not trustworthy. Preserve user-confirmed versus bank-corroborated as distinct outcomes and require an authenticated owner action for user confirmation.

No credentials were read, requested, or placed in the report.

## 3. Frozen PostgreSQL schema contract

Use UUID primary keys, UTC `timestamptz`, JSONB only for bounded non-sensitive structured metadata, and PostgreSQL foreign keys. Keep currency amounts as integer minor units (`amount_minor`) plus ISO-4217 currency; never compare floating-point money. Add `UNIQUE(id, user_id)` on `cases` so child records can use composite ownership foreign keys. Use Alembic migrations. `evidence_items` stores references and extracted facts, not complete raw email bodies.

### `users`

| Column | Type | Contract |
|---|---|---|
| `id` | UUID PK | Generated server-side |
| `email` | CITEXT or normalized `varchar(320)` | Required, unique after case-folding |
| `password_hash` | text | Argon2id hash only; never plaintext |
| `is_active` | boolean | Default true; disabled accounts cannot authenticate |
| `created_at`, `updated_at` | timestamptz | Server-generated |

### `cases`

| Column | Type | Contract |
|---|---|---|
| `id` | UUID PK; `user_id` UUID FK users | Owner immutable after creation; `UNIQUE(id,user_id)` |
| `title` | varchar(160); `category` varchar(40) | Required title; category defaults `personal` |
| `description` | text | Optional user-entered context |
| `status` | varchar(40) | `open`, `waiting`, `claimed_processing`, `insufficient_evidence`, `discrepancy_flagged`, `rejected_match`, `credit_corroborated`, `user_confirmed_resolved` |
| `amount_minor` | bigint nullable; `currency` char(3) nullable | Both null or both present; currency uppercase |
| `order_id`, `merchant` | text nullable | Normalized extracted/user-provided facts |
| `source_type`, `source_ref` | text nullable | Source mode and opaque message/reference ID; no raw message body |
| `promised_at`, `next_check_at`, `resolved_at` | timestamptz nullable | Scheduling/outcome timestamps |
| `created_at`, `updated_at` | timestamptz | Server-generated |

Indexes: `(user_id, updated_at DESC)`, `(status, next_check_at)`, and unique `(id,user_id)`.

### `evidence_items`

| Column | Type | Contract |
|---|---|---|
| `id` | UUID PK; `case_id`, `user_id` | Composite FK `(case_id,user_id)` to cases |
| `evidence_type` | text | `return_accepted`, `merchant_refund_claim`, `bank_credit_alert`, or `other` |
| `source_mode`, `source_ref`, `sender_domain` | text nullable | `fixture_demo` or `live_gmail`; source ID/domain only |
| `authentication_results` | JSONB nullable | Parsed SPF/DKIM/DMARC verdicts only; bounded and sanitized |
| `order_id`, `amount_minor`, `currency`, `txn_ref` | nullable extracted fields | Normalized transaction facts |
| `event_at` | timestamptz nullable | Source event time if present |
| `evidence_quote` | text nullable | Short minimized quote only when needed; never whole bank body |
| `provenance_key`, `provenance_sha256` | text nullable | S3 object key and immutable content hash |
| `created_at` | timestamptz | When evidence was recorded |

Indexes: `(case_id, created_at DESC)`, `(user_id, source_ref)`, plus unique source dedupe `(case_id, source_mode, source_ref)` where source ref is non-null.

### `followup_jobs`

| Column | Type | Contract |
|---|---|---|
| `id` | UUID PK; `case_id`, `user_id` | Composite FK to cases |
| `status` | text | `queued`, `leased`, `succeeded`, `retry`, `failed`, `cancelled` |
| `next_check_at` | timestamptz | Due time |
| `attempts` | integer | Non-negative, default 0 |
| `idempotency_key` | text | Required; unique per `(user_id,idempotency_key)` |
| `lease_owner`, `lease_expires_at` | nullable text/timestamptz | Atomic lease/claim coordination |
| `last_error_code` | text nullable | Sanitized stable code, not exception contents |
| `created_at`, `updated_at`, `last_attempt_at` | timestamptz | Server-generated |

Indexes: partial `(next_check_at)` for due rows where status is `queued` or `retry`; `(case_id, created_at DESC)`.

### `draft_approvals`

| Column | Type | Contract |
|---|---|---|
| `id` UUID PK; `case_id`, `user_id` | Composite FK to cases |
| `draft_text` | text | Editable draft; never sent by approval alone |
| `status` | text | `pending`, `approved_not_sent`, `rejected` |
| `reviewed_at`, `reviewed_by` | nullable timestamptz/UUID | Reviewer must be the case owner for this phase |
| `sent_at` | timestamptz nullable | Must remain null; this scope has no email-send integration |
| `created_at`, `updated_at` | timestamptz | Server-generated |

Indexes: `(case_id, created_at DESC)`, `(user_id, status)`.

### `mcp_tool_logs`

| Column | Type | Contract |
|---|---|---|
| `id` UUID PK; `user_id` FK; `case_id` nullable FK | Owner/case context | Case deletion policy must preserve audit policy; prefer soft-delete cases |
| `server_name`, `tool_name`, `request_id` | text | Preserve MCP names; request ID is trace correlation only |
| `source_mode` | text nullable | `fixture_demo` / `live_gmail` |
| `status` | text | `ok` / `error`; no raw exception |
| `duration_ms` | integer nullable | Non-negative |
| `summary` | JSONB | Allowlisted, redacted metadata only; no tokens, bodies, or credentials |
| `created_at` | timestamptz | Server-generated |

Indexes: `(user_id, created_at DESC)`, `(case_id, created_at DESC)`, `(request_id)`. Logs are append-only from application code.

## 4. Frozen REST contracts

### Authentication and common rules

- `POST /api/auth/register` — `{email,password}` → `201 {user:{id,email},access_token,token_type:"bearer",expires_in}`.
- `POST /api/auth/login` — `{email,password}` → `200` with the same token envelope. Use generic `401 invalid_credentials` for unknown email and wrong password.
- All case/evidence/approval/manual-follow-up/audio routes require `Authorization: Bearer <JWT>`. JWT subject is the user UUID; validate signature, issuer, audience, expiry, and active user.
- Internal scheduler route uses **only** `X-Service-Token`; it must not accept an end-user JWT as a substitute. Compare secrets in constant time. Missing/invalid token → `401`.
- Error envelope: `{ "error": { "code": "stable_code", "message": "safe message", "request_id": "..." } }`. Phase 3 clarified the resource status codes. Use `401` for invalid credentials, `403` for another user's resource, `404` for an unknown resource, `409` for a conflict, `422` for validation, and `429` for rate limiting where configured.
- All times are ISO-8601 UTC. Responses contain no OAuth/service/JWT secrets or raw bank email body. Every action/log query is scoped by authenticated `user_id`.

### Case API

- `POST /api/cases` — compatible with the current UI request `{title,category?,description?,due_at?}`; accepts optional `amount_minor`, `currency`, `order_id`, `merchant`, `promised_at`, `source_type`, `source_ref`. If legacy `amount` is retained for a transitional client, document it as whole major currency units and reject requests that also send `amount_minor`. Response preserves `{case_id,status}` and may add `case` without removing existing keys.
- `GET /api/cases` — only caller-owned cases: `{cases:[...]}`.
- `GET /api/cases/{id}` — caller-owned case, timeline, evidence summaries, and due-job summary. No body content or secrets.
- `GET /api/state` — temporary compatibility alias for existing dashboard; same user-scoped data and existing top-level `cases`, `actions`, `trace`, `gmail_mode`, `mcp_mode` keys. Deprecate after Member 4 moves to the case API.

### Evidence, verification, and approval

- `POST /api/cases/{id}/evidence/check` — run the configured Gmail MCP search and deterministic ProofGap evaluation for the owned case. Request `{}` or bounded `{query_hint?}`. Response `{decision,case_status,evidence:[summaries],missing:[...],trace:[...]}`. A merchant claim never yields `credit_corroborated`; no result means insufficient evidence, not failure; amount-only bank matches are rejected as proof.
- `POST /api/cases/{id}/evidence/{evidence_id}/verify` — deterministic re-evaluation of a persisted evidence item against case facts; response `{decision,case_status,reason_codes}`. This is system verification, not user confirmation.
- `POST /api/cases/{id}/confirm-receipt` — explicit owner action `{confirmed:true}`; response labels outcome `user_confirmed_resolved`, never `credit_corroborated`. Record actor and timestamp.
- `POST /api/cases/{id}/approvals` — create editable, pending support draft `{draft_text}`; response `201 {approval_id,status:"pending",sent:false}`.
- `POST /api/cases/{id}/approvals/{approval_id}/decision` — `{decision:"approve"|"reject",draft_text?}` → `{status:"approved_not_sent"|"rejected",sent:false}`. Approval logs a decision; it does not send mail.
- Compatibility adapters retain `/api/demo/draft`, `/api/demo/review`, and `/api/demo/verify` while the existing fixture UI is in use; require JWT and operate only on the caller's case.

### Manual follow-up

- `POST /api/cases/{id}/followups` — manual owner-triggered check. Require `Idempotency-Key` header; optional body `{query_hint?}`. Create/claim a durable job and return `202 {job_id,status:"queued"}`. The normal worker/MCP/ProofGap path performs the check. Duplicate key returns the original job response without duplicate work.
- `GET /api/cases/{id}/followups` — caller-owned job history with status, attempt count, timestamps, and safe error code.

### Internal scheduled follow-up and service token

- `POST /api/internal/followups/run` — `X-Service-Token: <secret>`; body `{request_id,limit?}` (`limit` default 25, max 100). Atomically lease due `queued`/`retry` rows (`next_check_at <= now`), invoke backend Gmail MCP → ProofGap → LifeLedger, persist result, and apply retry/backoff. Idempotent per job/lease and safe under overlapping n8n runs.
- Response `200 {request_id,processed,failed,jobs:[{job_id,status,case_id?,decision?,next_check_at?,error_code?}]}`. Never return email bodies, OAuth tokens, service token, or extracted bank content. Unexpected request errors use safe envelope; per-job failures increment attempts and persist a sanitized code.
- n8n uses Generic Header Auth with header name exactly `X-Service-Token`; keep the value in n8n credentials/env, never workflow JSON. n8n calls FastAPI only; it does not connect to stdio MCP or Gmail.

### Explain-audio proxy

- `POST /api/cases/{id}/explain-audio` — JWT required and case-owner scoped; request `{}`. Backend obtains Member 1's <=40-word narration, checks S3 cache, synthesizes only on cache miss, stores MP3 privately, and returns `{audio_available:true,audio_url:"<short-lived presigned URL>",text:"...",expires_in:900}`. On provider/quota error return `200 {audio_available:false,text:"...",error_code:"audio_unavailable"}` so text remains usable. Do not expose ElevenLabs keys or public S3 objects.

## 5. Environment variable contract

Commit placeholder names only in `.env.example`; real `.env` remains ignored. Prefer Render IAM role/instance credentials over long-lived AWS keys. Never include real values in Git, workflow exports, logs, screenshots, or responses.

| Variable | Owner/use |
|---|---|
| `APP_ENV`, `LOG_LEVEL`, `CORS_ALLOW_ORIGINS` | Backend runtime; restrict origins to app origin |
| `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/DB?sslmode=require` | PostgreSQL; secret-bearing DSN, placeholder only |
| `JWT_SECRET` | Long random signing secret, distinct from service token |
| `JWT_ISSUER`, `JWT_AUDIENCE`, `JWT_ACCESS_TOKEN_MINUTES` | JWT validation/lifetime configuration |
| `INTERNAL_SERVICE_TOKEN` | Shared backend/n8n secret; rotate independently |
| `AWS_REGION`, `S3_BUCKET`, `S3_PRESIGN_TTL_SECONDS` | RDS region and private provenance/audio bucket config |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Optional local IAM user credentials only; omit in Render when role credentials are available |
| `GMAIL_MODE=demo` | M2 bridge toggle; default fixture mode |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`, `GOOGLE_REDIRECT_URI` | M2 dedicated synthetic inbox OAuth; server-side only, Gmail readonly scope |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | M1 structured extraction/explanation |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL_ID` | M1 optional TTS; text fallback remains available |
| `LIFEANCHOR_DB` | Optional local SQLite fixture path only; not production persistence |

## 6. Proposed Member 3 file changes (later implementation phase)

No code changes are included in this Phase 1 deliverable. After a valid `dev` base and local status are confirmed, the proposed surgical change set is:

1. `backend/auth.py` — registration/login, Argon2id hashes, signed JWT dependency, service-token dependency.
2. `backend/db.py` — SQLAlchemy engine/session, six-table models, Alembic migration entry point, composite owner constraints, configurable SQLite test adapter if needed.
3. `backend/services/aws_storage.py` — private S3 evidence snapshot upload and bounded pre-signed download/audio URL helpers.
4. `backend/mcp_servers/lifeledger.py` — preserve existing tool names and fixture call shapes where possible; add authenticated owner context and Postgres persistence; no cross-user tool query.
5. `backend/proofgap/engine.py` — pure deterministic classifier and decision reason codes; keep AI outside final decision logic.
6. `backend/main.py` — auth dependencies, owner-scoped routes, stable API envelope, internal follow-up and explain-audio routes; retain demo adapters for Member 4 compatibility.
7. `.env.example`, `requirements.txt`, `.gitignore` — placeholder config, required packages, and secret/database exclusions.
8. `alembic/` and configuration if the team accepts Alembic for reproducible schema changes.

## 7. Integration handoffs

### Member 1 — Gemini and ElevenLabs

- Freeze extraction model fields with Member 3: `order_id`, `amount_minor`, `currency`, `promised_at`, `merchant`, evidence type, and short `evidence_quote`; AI output is untrusted data.
- Provide `explain_proofgap(case,gap_result)` and a narration helper returning plain text and optional audio bytes/metadata. Member 3 owns authentication, case ownership, S3 cache/signing, and API proxy.
- Read `GEMINI_API_KEY`, `ELEVENLABS_API_KEY`, voice/model IDs from environment. No credentials in source or frontend.

### Member 2 — Gmail MCP and QA

- Keep `search_return_email` and `check_refund_update` as demo compatibility tools until a coordinated MCP contract update; add live `search_emails` and `get_email_details` with identical fixture/live result shape and `source_mode`.
- Return only bounded metadata for the verification loop: message ID, sender/domain, date, body to trusted backend parser, authentication results. Raw content must not enter n8n response or durable MCP logs.
- Provide trusted-sender rules and bank-email scenarios, including same-amount unrelated credit. M3 applies deterministic proof rules and user scoping.
- Gmail OAuth is wired only after the auth/ownership/Postgres gate passes; use a dedicated test inbox and readonly scope.

### Member 4 — Frontend and n8n

- Preserve current `/api/health`, `/api/state`, `/api/cases`, and fixture actions during transition; migrate to JWT bearer headers and owner-scoped case routes together with M3.
- Configure n8n Generic Header Auth using `X-Service-Token`; call only `POST /api/internal/followups/run`. Do not put token values in exported workflow JSON.
- Consume `{processed,failed,jobs}` and stable error codes only; no inbox body or OAuth data is returned. Audio UI calls the JWT-protected case audio route and renders text when unavailable.
- Keep fixture/demo badge explicit; never represent fixture results as live Gmail evidence.

## 8. Phase boundary and next prerequisite

This deliverable freezes design contracts only. It does not create a branch, install dependencies, provision AWS, modify schemas/code, connect Gmail, run tests, or deploy. Before Phase 2, supply/open the team’s LifeAnchor checkout and confirm the intended `dev` commit plus local Git status; the public repository currently exposes only `main`, so the requested feature branch base is not available in the inspected remote state.
