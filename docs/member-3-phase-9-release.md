# Member 3 Phase 9 release report

**Ready for a synthetic demo. Hosted release sign-off is pending.** The release branch starts with the published Member 3 revision `0b7a59d`, including the grounded promise-date fix. The existing hosted [health endpoint](https://lifeanchor-hackathon.onrender.com/api/health) returned HTTP 200 and reported SQLite and simulated Gmail on December 1, 2026.

## Completed backend features

- Registration and login issue expiring JWTs and store Argon2id password hashes. User identity comes from verified credentials. Protected cases, evidence, approvals, and storage are owner-scoped.
- LifeLedger runs as a JSON-RPC stdio MCP server, persists cases, evidence, decisions, approvals, and jobs in PostgreSQL, and records actual tool invocations. The manual and scheduled routes use the existing Gmail MCP and Gemini boundaries. Draft review records `approved_not_sent` or `rejected`.
- ProofGap returns `RETURN_ACKNOWLEDGED`, `CLAIMED_PROCESSING`, `INSUFFICIENT_EVIDENCE`, `REJECTED_MATCH`, `DISCREPANCY_FLAGGED`, `CREDIT_CORROBORATED`, or `USER_CONFIRMED_RESOLVED`. Amounts use integer minor units. Order #1042 uses `amount_minor=249900` and `currency=INR`. Case and evidence dates use UTC-aware timestamps.
- Owner-scheduled jobs use PostgreSQL claims, leases, idempotency, retry limits, and durable attempt history. n8n calls the service-token endpoint. The API records only sanitized job results.
- The owner-scoped provenance and voice APIs use private S3 object keys. Archive snapshots exclude raw messages and credentials. Voice uses the persisted result, caches by narration, and falls back to text when storage or synthesis is unavailable.
- Phase 9 production readiness requires the deployed Alembic revision. The test runner checks the actual test database before migrating it. The local synthetic reset defaults to dry-run and preserves the demo login.

## Modified files

| Path | Phase 9 change |
| --- | --- |
| `backend/db.py` | Production readiness checks for the expected Alembic heads. |
| `scripts/run_database_tests.sh` | Validate the intended isolated PostgreSQL database before applying schema changes. |
| `scripts/reset_synthetic_demo.py` | Guarded, transactional reset for the dedicated loopback demo. |
| `tests/test_demo_reset.py` | Regression check that unsafe reset configuration is rejected before connecting. |
| `.gitignore`, `.env.example` | Ignore additional database and key artifacts and document the blank demo DSN. |
| `README.md`, `docs/member-3-phase-9-release.md` | Document the release branch, runtime, deployment checks, reset, and handoffs. |

## Test results

The complete release-branch suite ran through `scripts/run_database_tests.sh` on a fresh isolated PostgreSQL 16 instance under Python 3.14.7. **214 discovered, 208 passed, six opt-in live Gemini tests skipped, zero failures.** Member 2's unchanged suite from `feat/m2-gmail-qa` at `52da139` passed **52 of 52** in a separate scratch checkout. The two suites include overlapping fixture coverage. `pip check` passed, a fresh database migrated to `932cfae0f419`, and `alembic check` found no schema drift.

| Required check | Result and evidence |
| --- | --- |
| Registration, login, and invalid or expired JWT rejection | **PASS locally.** Missing, malformed, expired, incorrectly signed, and disabled-user credentials return 401. Login and error tests verify that the response omits private inputs. |
| Cross-user access | **PASS locally.** Case, evidence, and approval requests return 403 for a different owner. Composite PostgreSQL foreign keys reject cross-owner evidence. Service tokens and user JWTs have separate scopes. |
| Gmail mailbox authorization | **PASS with mocked Google HTTP.** The API denies a different owner and refuses provider access even for the configured owner while live mode is gated. Member 2's adapter tests cover wrong actors, mailbox profile mismatch, and the read-only scope. The real mailbox and grant are **NOT VERIFIED**. |
| PostgreSQL persistence across restarts | **PASS locally.** Real Uvicorn restarts retained cases, evidence, and scheduler replay history. A production-configured Uvicorn start used local PostgreSQL with `sslmode=verify-full` and TLS 1.3. Readiness returned 503 on the unmigrated schema and 200 after migration. |
| Seven ProofGap decisions, wrong order and amount, and unrelated same-amount credit | **PASS locally.** Wrong references reject the match. Conflicting amounts are flagged. An unrelated ₹2,499 bank alert leaves the matching merchant claim at `CLAIMED_PROCESSING`. The engine tests exercise corroboration with trusted synthetic metadata. |
| Merchant claim and explicit receipt confirmation | **PASS locally.** The manual fixture lifecycle keeps the merchant claim open and requires matching merchant evidence and authenticated confirmation for `USER_CONFIRMED_RESOLVED`. The result is labeled simulated and the case's remaining jobs are cancelled. |
| Actual MCP traces | **PASS locally.** The HTTP workflow ran Gmail fixture and LifeLedger subprocesses, checked persisted tool invocations, and replayed the same evidence without duplicate decisions. |
| n8n service-token endpoint, concurrency, idempotency, and recovery | **PASS locally.** Tests cover absent and invalid tokens, overlapping calls, duplicate runs, cancelled jobs, expired leases and stale workers, transactional rollback, retry backoff, and exhaustion. The hosted n8n trigger is **NOT VERIFIED**. |
| S3 access control and URL expiry | **PASS locally against storage doubles.** Tests cover owner and case isolation, fail-closed bucket checks, conditional writes, checksums, generated SigV4 URL expiry of up to 900 seconds, and storage errors. Real IAM and enforcement after expiry are **NOT VERIFIED**. |
| ElevenLabs text fallback | **PASS locally.** Storage failures, provider errors, and missing voice configuration fall back to text while preserving the saved ProofGap decision. |
| Mode metadata and provider errors | **PASS locally with fixtures and provider doubles.** The routes disclose simulation, reject conflicting Gmail modes, and handle timeout, malformed output, disabled OAuth access, and database failure. |
| Synthetic reset | **PASS locally.** Production mode, live Gmail, an unmarked or differently named database, another account, and live-mode evidence were refused. A dry-run preserved all rows. An applied reset cleared the fixture case and dependent records. A second run cleared zero and the demo user could still log in. |

## Live integrations and blockers

| Service | Evidence and remaining check |
| --- | --- |
| Gemini | Member 1 previously ran one authenticated HTTP smoke with real Gemini, fixture Gmail, and isolated PostgreSQL. It passed in 9.401 seconds. Phase 9 used fixture-mode and mocked-provider coverage. Repeat the synthetic smoke on the deployed release. [Member 1 integration results](https://github.com/VaibhavJX/LifeAnchor/blob/65db6fa/docs/MEMBER1_PHASE4_INTEGRATION.md#verification-and-gates) |
| ElevenLabs | A prior authenticated synthetic case generated live ElevenLabs MP3 audio. The repeat used a local S3 test cache. Verify the authorized staging voice and AWS-backed cache path. [Phase 8 storage and audio](member-3-phase-8-storage-audio.md) |
| AWS RDS | **NOT VERIFIED.** Local TLS and restart checks passed. An authorized staging operator still needs to verify AWS networking, the RDS CA, migrations, and persistence after a backend restart. |
| AWS S3 | **NOT VERIFIED.** Check all four Block Public Access settings, least-privilege role access, unsigned denial, signed download, and enforcement after expiry on the staging bucket. |
| Gmail OAuth | **NOT VERIFIED.** Keep live access gated. Member 2 needs the dedicated synthetic mailbox profile and `gmail.readonly` grant check. Gate 1 remains pending for the shared deployment. |
| n8n Cloud | **NOT VERIFIED.** Run the staging HTTP Request node once, replay the same job run key, and verify the sanitized result and attempt history. |
| Render and AWS CI | The public Render response is from the SQLite app. A staging build and deploy of this branch are pending. The inspected AWS workflow failed at the **Configure AWS credentials** step. [AWS workflow run](https://github.com/VaibhavJX/LifeAnchor/actions/runs/46666600233) |

Gate 2 passed for the authenticated, simulated lifecycle. The deployment checks above remain part of hosted release sign-off.

## Git and security findings

- Scanned tracked file names, reachable fetched Git blobs, and commit text for `.env` files, SQLite files, private keys, AWS keys, JWT settings or tokens, OAuth credentials, and provider API keys. The release tree contains the placeholder `.env.example`. No exposed credential was identified in the scan. This scope covers reachable Git history and uses recognizable token formats plus named assignments.
- Historical commit `36a5dc3` added `newAnchor/data/lifeanchor.sqlite3` on a separate branch history. Its stored `cases` and `actions` tables have zero rows. The file is absent from the Phase 9 branch. No revocation was indicated by this finding.
- Registration and login are public and the API has no request throttle for them. Configure rate limiting at the hosted ingress before exposing the service to general traffic. Signed S3 URLs can be used by anyone holding them until expiry. Keep URLs out of logs and shared messages. Validate the AWS expiry and role policy before archiving real evidence.

## Environment variables

| Purpose | Configuration |
| --- | --- |
| Runtime and database | `APP_ENV=production`, `PYTHON_VERSION` set in Render to a full supported version, and a PostgreSQL `DATABASE_URL`. AWS RDS needs `sslmode=verify-full` plus an absolute AWS CA bundle path in `sslrootcert`. Optional tuning `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE_SECONDS`, `DB_CONNECT_TIMEOUT_SECONDS`. |
| Accounts and scheduling | Independent randomly generated values of at least 32 bytes for `JWT_SECRET` and `INTERNAL_SERVICE_TOKEN`. Optional `JWT_ISSUER`, `JWT_AUDIENCE`, `JWT_ACCESS_TOKEN_MINUTES` (default 15). Use exact `CORS_ALLOW_ORIGINS` for a separately hosted frontend. |
| Gmail and AI | Keep `GMAIL_MODE=demo`. `LIFEANCHOR_INTENT_MODE` and `LIFEANCHOR_EVIDENCE_MODE` default to `fixture`. Set them to `gemini` and supply `GEMINI_API_KEY` and `GEMINI_MODEL` for an authorized synthetic smoke. Live Gmail will need `GMAIL_MAILBOX_OWNER_ID` (the internal user UUID), `LIFEANCHOR_GMAIL_TEST_MAILBOX` (the allowed Gmail address), and `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` after Gate 1 and adapter rollout. |
| Storage | `S3_BUCKET`, `AWS_REGION`, `S3_EXPECTED_BUCKET_OWNER`, and an IAM role or Boto3 credential chain. `S3_PRESIGN_TTL_SECONDS` defaults to 900 seconds and is capped at 900. |
| Speech | `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, optional `ELEVENLABS_MODEL_ID`. |
| Local-only verification | Use a separate `TEST_DATABASE_URL` with a database ending in `_test`. Reset takes the explicitly exported `LIFEANCHOR_DEMO_DATABASE_URL` and the demo settings described below. |

## Deployment instructions

1. Point an authorized Render staging web service at `feat/m3-aws-proofgap`. Use an explicitly set full Python version. Phase 9 used `3.14.7` locally. Use `python -m pip install -r requirements.txt` as the build command and `uvicorn backend.main:app --host 0.0.0.0 --port "$PORT"` as the start command. Set the health check to `/api/health`. [Render Python versions](https://render.com/docs/python-version) · [FastAPI on Render](https://render.com/docs/deploy-fastapi) · [Health checks](https://render.com/docs/health-checks)
2. From an authorized host that can reach RDS, install the RDS CA bundle and scope inbound TCP 5432 to the backend network. Configure the staging app and migration roles following the RDS guide. Load the deployment environment through the platform's secret store. Apply `python -m alembic upgrade head` from that checkout using the migration role before starting the service. Use a supported Render pre-deploy command or a one-time run from the same authorized network. Confirm `python -m alembic current` reports `932cfae0f419 (head)`. [RDS network and role setup](member-3-rds-setup.md) · [Render deploy commands](https://render.com/docs/deploys)
3. Verify staging health, registration and login, a protected request without a token, and a protected request for a second account's case. Recheck the saved synthetic case and its history after a backend restart. Use order #1042 and ₹2,499 through the manual lifecycle before trying optional services.
4. Add S3, ElevenLabs, and n8n through the existing guides once authorized. Keep the n8n credential in its Header Auth store and JWT signing, Gmail, AWS, and AI credentials in server-side secret stores. [n8n setup and curl checks](member-3-phase-7-followups.md) · [S3 IAM and audio checks](member-3-phase-8-storage-audio.md)

## Reset a local synthetic demo

Create an empty PostgreSQL database named `lifeanchor_synthetic_demo` on a local server and apply all Alembic migrations to it. As the database owner mark the dedicated database:

```sql
COMMENT ON DATABASE lifeanchor_synthetic_demo IS 'LifeAnchor synthetic demo only';
```

Use a local app instance in demo mode and register only `demo@lifeanchor.example.com`. Use synthetic prompts and fixtures. Stop the local app and any jobs before resetting. Load the dedicated DSN into the shell from the local secret store. It must name that database, a literal `127.0.0.1` or `::1` address, and the local port. The reset reads the exported variable directly and requires fixture Gmail.

```bash
export APP_ENV=demo GMAIL_MODE=demo
python scripts/reset_synthetic_demo.py
python scripts/reset_synthetic_demo.py --apply
```

The first command displays record counts. The second clears PostgreSQL demo cases, dependent evidence and approvals, jobs, attempts, scheduler runs, and tool traces in one transaction. It keeps the demo user. The reset covers PostgreSQL fixture data.

## Team handoff

- **Member 1.** Continue using the persisted `case` and `proofgap` for explanations, narration, and draft generation. Grounded `promised_at` is persisted. Retest Gemini and voice on the staging API using the existing AI and narration functions. [Member 1 contract](MEMBER1_CONTRACT.md) · [ProofGap contract](member-3-phase-5-proofgap.md)
- **Member 2.** The published suite at `52da139` was run separately and its test files and bridge are untouched. Share any newer coverage from that branch. The backend sends the authenticated UUID as a string in `_meta["lifeanchor/actor_id"]`. The canonical Gmail tools are exercised in demo mode alongside legacy fixture callers. The next shared check is the authorized synthetic mailbox profile and read-only OAuth scope. This phase adds no dependencies. [Gmail MCP contract](gmail_mcp_contract.md)
- **Member 4.** Use Bearer JWTs for case retrieval, manual checks, drafts, receipt confirmation, audio, and provenance. Display `verification_status` and the `simulated` indicator together. Audio fallback returns text, and approval always includes `sent: false`. n8n uses `POST /api/internal/followups/run` with `X-Service-Token` and keeps the same `request_id` when retrying an execution. [Backend payloads](member-3-phase-6-backend.md) · [Scheduler and error contract](member-3-phase-7-followups.md) · [Audio and provenance payloads](member-3-phase-8-storage-audio.md)
