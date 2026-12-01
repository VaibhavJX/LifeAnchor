# Integration verification

The release ran locally on Python 3.14.7, PostgreSQL 16, Chrome, and n8n 2.49.9 on December 1, 2026. It is ready for a synthetic judge demo. The hosted rollout requires the separate checks below.

## Result by integration

| Scope | Status | Evidence and remaining check |
| --- | --- | --- |
| Web application and FastAPI | VERIFIED LOCALLY | Desktop and 390 px mobile Chrome exercised registration, login, case review, drafts, scheduling, both closure paths, integration health and logout. Static assets loaded under the application content policy. The final run recorded no unexpected console errors or failed requests. |
| Auth, ProofGap, LifeLedger MCP | VERIFIED LOCALLY | Real stdio calls persisted timelines and operation records. Tests exercised missing, expired and invalid JWTs, ownership, all seven ProofGap decisions, user confirmation, misleading claims, mismatched orders or amounts, duplicate evidence, and provider failure. |
| Gmail MCP with the test inbox | VERIFIED WITH FIXTURES | Actual Gmail MCP processes returned fixture messages. The HTTP workflow rejected an unrelated ₹2,499 bank credit and accepted the independent matching synthetic source only in the scheduled scenario. |
| Live Gmail OAuth | BLOCKED BY CREDENTIALS | The owner, exact read-only scope, profile checks, and matched provider metadata paths were tested with fixtures and mocked Google HTTP. The release needs an authorized synthetic refresh grant and a direct check against the dedicated mailbox before shared Gate 1. Raw sender headers do not certify a real credit. |
| Gemini on the integrated branch | VERIFIED WITH FIXTURES | Recovered Member 1’s grounding and live adapter. Combined tests use the actual HTTP application, MCP and PostgreSQL while mocking Gemini. The prior authenticated HTTP smoke returned real Gemini output with synthetic Gmail. [Previous Gemini result](https://github.com/VaibhavJX/LifeAnchor/blob/b15c42b/docs/MEMBER1_PHASE4_INTEGRATION.md#verification-and-gates) |
| Fresh Gemini API check | BLOCKED BY CREDENTIALS | No authorized Gemini key was available in the release test environment. |
| Local PostgreSQL | VERIFIED LOCALLY | Uvicorn restarts preserved evidence and job history. A fresh production-style start connected with certificate verification over TLS 1.3. Readiness changed from HTTP 503 before migration to 200 after revision `932cfae0f419`. Alembic detected no schema drift. |
| AWS RDS | BLOCKED BY CREDENTIALS | No AWS session or role was available for a staging RDS check. Verify network, role, CA and persistence on the intended RDS instance. |
| Private S3 archive and cache logic | VERIFIED WITH FIXTURES | Local tests covered bucket safeguards, case-scoped keys, conditional writes, snapshot checksums, failure handling, and signed URL lifetime. |
| Live AWS S3 | BLOCKED BY CREDENTIALS | Access, unsigned denial, and expiry enforcement need verification on the approved bucket. The local API checked the text fallback. |
| n8n Schedule Trigger | VERIFIED LOCALLY | Imported and published the workflow with a temporary Header Auth credential. A real timer execution triggered the authenticated endpoint. Its execution ID matched the hashed run key of the successful synthetic credit job in PostgreSQL. The browser did not trigger the scheduler endpoint. |
| n8n Cloud | BLOCKED BY CREDENTIALS | The workflow still needs an authorized cloud staging run against the final hosted API. |
| ElevenLabs endpoint and AWS cache behavior | VERIFIED WITH FIXTURES | Authenticated tests verified cache reuse, isolation, and text fallback without changing ProofGap. |
| Fresh live ElevenLabs attempt | FAILED | The API returned the correct text fallback. A previous synthetic case produced a live MP3, with repeat playback served by a local storage test double. No live S3 playback was verified. [Prior speech smoke](member-3-phase-8-storage-audio.md) |
| Integrated Render release | BLOCKED BY CREDENTIALS | The existing public Render URL returned HTTP 200 with SQLite and simulated Gmail. The integrated branch ran the Render-style command locally. An authorized staging target with PostgreSQL, RDS connectivity and platform credentials is required. [Public legacy health](https://lifeanchor-hackathon.onrender.com/api/health) |

## Test coverage and security review

- The complete integration suite discovered **254 tests** with cross-member HTTP and component fixtures enabled. **246 passed**, **eight opt-in live Gemini tests were skipped**, and **zero failed**. Member 2’s published QA suite separately passed **52 of 52** against the recovered Gmail-to-Gemini adapter contract. `pip check` also passed.
- Core verification covered all seven ProofGap decisions, explicit user confirmation, unchanged decision history after duplicate or unrelated evidence, wrong amount and order, unauthorized access, provider timeouts, scheduler retry and recovery, expired leases, cancelled jobs, storage failure, simulation labels, and protected narration. The internship example retained its date without substituting refund evidence.
- Chrome displayed a cancelled job, a successful scheduled job, and a separately user-confirmed receipt. The scheduled result kept its simulation label. The browser displayed the invalid-login error and cleared the session on logout. JWT expiry, expired leases, and concurrent execution were verified in the backend suite.
- The final Git scan covered 533 reachable objects and the changed paths. It found no provider-format or named credential candidates. The historical SQLite artifact was empty. [Branch recovery and audit](recovery-and-security.md)

## Release boundary

The synthetic demo passes the local manual and scheduled paths. The shared Gate 1 remains pending for the actual Gmail grant and mailbox and for the hosted deployment. Real financial settlement evidence and production sponsor availability still require the authorized staging checks. [Deployment and demo instructions](demo-and-deployment.md)
