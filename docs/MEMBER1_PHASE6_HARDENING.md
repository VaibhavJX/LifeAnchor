# Member 1 Phase 6 security, reliability and performance

December 1, 2026. A single fetch froze the relevant branch references.

| Remote branch | Frozen commit | Scope |
| --- | --- | --- |
| `feat/m1-gemini-voice` | `6058ba0528814e1da17061e6810ec2047a0877e1` | Member 1 base plus this phase's changes |
| `feat/m2-gmail-qa` | `52da139a4eff00136da7380646690c35fbfb5d59` | Component fixture and Gmail adapter tests |
| `member-3` | `0b7a59d8134b17342689490a2cded7330808f1f1` | Backend, ProofGap, PostgreSQL, and speech/storage baseline |
| `dev` | `0399a086ae768b99839cec83d75c1b67a3dad8a6` | Reference only |
| `main` | `94cceab70af9815b54b3470b97217090f0b3bf93` | Reference only |

The Gmail contract and fixture implementation matched Member 2 at the pinned
Member 3 commit. The AI overlap consisted of Member 3's optional
`explain_proofgap(..., use_provider=False)` and Member 1's internship narration
wording. This phase adopted the optional keyword in Member 1's API, preserving
the internship wording and existing two-argument behavior. Combined tests
loaded the hardened Member 1 AI package in the detached Member 3 process.
Member 3's sources, ProofGap rules and MCP subprocesses remained at the pin.
The full component/Gemini and audio background is in the
[Phase 4 report](MEMBER1_PHASE4_INTEGRATION.md) and
[Phase 5 report](MEMBER1_PHASE5_AUDIO.md).

## Findings and fixes

| Severity | Component | Confirmed finding and disposition |
| --- | --- | --- |
| Medium | Email classification and grounding | A verbatim substring could omit the surrounding negation, or an affirmative subject could be selected while a body gave a contradictory status. Require both the quote and eligible source clauses to support the type. Reject recognized negation, conditional or pending events and reversals. Bank alert titles alone lack a credited or deposited action. |
| Medium | Evidence source boundaries | Fenced code, JSON-like lines, block quotes, role headers, copied sender/authentication headers and recognizable directives could supply the model's evidence. Match quoted claims against eligible prose and validate facts against the retained source. Original fields still reach Gemini as untrusted JSON data. |
| Medium | Financial grounding | An overlapping currency prefix and suffix could collapse into a single currency; a signed currency prefix could be read as unsigned. Retain conflicting currency mentions, skip signed tokens, and require exact Decimal values and source scale. Ambiguous amount/currency fields can remain null. |
| Low | Structured Gemini responses | A duplicate key could silently win parsing, and some non-text parts could be ignored alongside valid JSON. Reject duplicate keys, tool/action or attachment parts, malformed or non-object JSON, invisible controls, and oversized combined text before schema validation. |
| Low | Simulation wording | The unsupported-status explanation and narration templates omitted an explicit simulation label. Both now preserve it and leave the outcome uncertain. |
| Medium, open | Legacy MCP environment scoping | The older bridge still present on the standalone Member 1 base inherits the parent environment. The pinned Member 3 bridge restricts children to runtime keys and passes database settings only to LifeLedger. Shared deployment should use that scoped bridge. |
| Low, open | Cache concurrency | Storage keeps the first successful object, but two requests can synthesize separately before the cache fills. Each concurrent miss can consume credits and a worker. |
| Low, open | Manual create replay | Provider failures before persistence left zero cases in tests. The natural-case creation endpoint lacks an idempotency key for an HTTP replay after a commit and an interrupted response. Scheduled follow-ups have separate idempotency and fencing. |

No high or critical security issue was confirmed in the tested local scope.
The grounding rules recognize a bounded set of textual forms. They cannot
authenticate a plain-text assertion or cover every form of ambiguity or prompt
injection. Unsupported formatting can cause a conservative rejection.
Gmail provenance and ProofGap remain independent of Gemini output.

### Adversarial coverage

- Clipped negation, explicit conditions or future actions, planned and reversed
  refunds, and conflicting subject/snippet and body text fail with sanitized
  extraction errors. One authenticated HTTP regression replaced only the
  synthetic fixture prose and confirmed a 502 before any case write.
- Fake developer and system markers, JSON and Markdown, quoted lines, forged
  authentication headers, and instructive text stay outside the evidence
  source. A legitimate claim beside excluded content still parses. Mocked
  requests receive only the intended untrusted fields. Existing regressions
  cover tool, completion, and secret-disclosure instructions, source-mode
  conflicts and oversized envelopes.
- Invisible format and control characters are rejected in intent, envelope
  text and decoded structured JSON fields. Ordinary visible Unicode remains
  usable. Exact schema validation and the absence of tool execution capability
  are independent controls.
- Test cases cover repeated numbers with opposing currencies, signed amounts,
  competing transaction dates, same-amount wrong-order or unrelated credits,
  partial amounts, and disallowed minor-unit rounding. The actual ProofGap
  verifier rejected an unallowlisted merchant with matching order and amount
  using synthetic authentication metadata. Canonical bank fixture evidence
  without trusted authentication and an independent reference stayed open.
- Member 3's frozen tests verified duplicate suppression, promise-date
  backfill from a single matching merchant date, rejection of wrong-order or
  competing dates, and preservation of existing saved dates. The unsent order
  1042 draft included `promised by 2026-11-23`.
- Narration covers the seven statuses, simulation, no fabricated bank account
  access, exact draft money, editability, and unsent approval. Tests also
  cover malformed case/ProofGap input and unavailable or malformed provider
  output. Spoken text is stable and stays within 40 words.

## Reliability, performance and privacy

Gemini keeps the 15-second per-attempt timeout, maximum three attempts and
47-second total retry budget. Handled failures include connection and read
errors, quota, 5xx, credentials, invalid/empty/oversized output, and cancellation
during requests or backoff. 503 exhaustion made three attempts in the mock.
Authentication errors and malformed structured responses return safely without a
retry. The backend keeps the 115-second workflow deadline. A stalled provider
test returned 504 before writing a case. Provider failures covered by the
fixtures left no fabricated evidence or completion. The deadline test covers
awaited provider work. It does not establish the finish time of synchronous
storage or subprocess work that has already started.

ElevenLabs' existing REST adapter retains a 10-second HTTP client timeout,
a 20-second elapsed-time check while reading chunks and a 2 MiB cap. Local HTTP
tests covered timeout, 401, 429, 503, empty/oversized audio, invalid voice, absent
key, and S3 failure. The endpoint returned saved narration and status on failure.
Its elapsed-time check runs during chunk reads. Fresh URLs, TLS/provider
availability and cloud storage enforcement remain deployment concerns.

The voice cache digest includes exact authoritative text, voice, model and
format, under owner and case scope. Local S3 doubles and the signing engine
verified first-write-wins, renewals, repeat hits without another synthesis,
and ownership checks. The cache is evaluated before synthesis. There is no
in-flight suppression for two misses in parallel. Member 3 can add a bounded
per-process gate keyed by owner, case and digest, check the cache again after
acquiring it, and keep conditional writes as the cross-worker safety net.
This would reduce duplicate synthesis within a worker. Separate processes
could still synthesize concurrently.

The local envelope and claim-validation pipeline had median times of
**0.746 ms** for a 97-character fixture body and **11.084 ms** for a
12,000-character synthetic body. The measurement was the median of five batches
of 500 calls per input on the test host, with the same prebuilt model response.
It excludes Gemini, FastAPI, MCP and database latency. The prior live Gemini
component smoke took **5.133 s** and live HTTP creation took **9.401 s** in the
user's terminal. Phase 6 made zero paid calls. Member 3 recorded a successful
live ElevenLabs synthesis with local cache reuse and did not report synthesis
latency.

Member 1's narration always renders locally. The optional Gemini narration plan
echo cannot change the stored outcome or final text. Member 3 can use the
existing `use_provider=False` path for normal reads to avoid a network round
trip when that echo is unnecessary. The manual workflow prepares the email
envelope separately for provenance and extraction. The measured parsing cost
does not justify an interface change. Existing persisted evidence deduplication
is applied by LifeLedger. An optimization that skips repeated model extraction
would need an evidence identity and freshness policy first.

The Member 1 scan covered tracked AI modules, Member 1 docs/tests, and the
staged additions. It returned no credential patterns. Synthetic test
placeholders are intentional. The Member 1 baseline has no tracked
`.env` file. Gemini and ElevenLabs credentials remain in server configuration.
The model receives prompt text or email subject, snippet and body as data,
without trusted envelope/authentication fields. Provider errors expose
allowlisted status/category fields rather than raw request, key or body text.
Audio URLs stay in successful authenticated responses, and spoken narration
contains no transaction identifiers.

## Test and advisory results

| Suite | Discovered | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Member 1 offline and cross-member component discovery | 188 | 169 | 0 | 19 |
| Pinned Member 3 shared backend and audio regressions | 60 | 60 | 0 | 0 |
| Hardened Member 1 with pinned Member 3 HTTP and audio | 13 | 13 | 0 | 0 |

The last suite reran three Member 3 manual workflow tests through the hardened
AI. Across the three runs, **239 distinct tests passed**. Default Member 1
discovery skipped ten isolated HTTP tests that passed in the combined run and
nine opt-in live tests. Local restarts verified fixture data and idempotency
survived restarting the test application against isolated PostgreSQL.

`pip check` found no broken requirements. `pip-audit` 2.10.1 queried PyPI in
strict mode for all **54 exact installed distributions** from the combined
Python environment. It reported **zero known advisories**, so there are no
advisory IDs or severity ratings to assign to this snapshot. Key audited
versions include `google-genai 3.6.1`, `pydantic 2.14.4`, `fastapi 0.165.0`,
`starlette 1.10.0`, `httpx 0.29.0`, `httpx2 2.17.0`, `boto3 1.44.16`,
`botocore 1.44.16`, `psycopg 3.3.9`, `SQLAlchemy 2.1.9`, and
`uvicorn 0.55.0`. Most manifest entries are version ranges. A shared
deployment can select different versions and needs its own scan, including
its OS, live OAuth, and frontend dependencies. The existing Pydantic
instance-`model_fields` deprecation in an evidence test is a compatibility
warning. [pip-audit project](https://pypi.org/project/pip-audit/2.10.1/)

## Gates and team handoff

- **Gate 1 — pending shared verification.** Local auth, ownership denial,
  read-only fixture call restrictions, PostgreSQL restart persistence and
  redaction passed. Verify deployed authentication and cross-owner isolation,
  AWS RDS persistence after a restart, actual mailbox binding and read-only
  OAuth grant, deployed secret access, and live S3 privacy and expiry.
- **Gate 2 — pass for local fixture HTTP.** The combined checkout completed
  the deterministic lifecycle and retained source provenance and promise date.
  Bank evidence without linkage stayed unresolved, synthetic cases could not
  close real cases, and drafts remained unsent. Prior live synthetic Gemini
  results are valid for their original scoped runs. Shared deployment
  verification is pending.
- **Member 2:** Verify the authenticated mailbox-owner link and read-only
  OAuth grant on the approved deployment. Confirm the canonical Gmail adapter
  forwards only server-observed provenance and that body headers and simulated
  responses cannot supply live authentication.
- **Member 3:** Carry the scoped `backend/mcp_bridge.py` and promise-date logic
  into the eventual integration. Exercise owner boundaries and restart
  persistence with deployed auth and RDS. On an approved private S3 bucket,
  verify IAM scope, unsigned object denial, signed GET expiry, owner and case
  separation and repeat cache reuse. If duplicate synthesis becomes costly,
  add the per-process cache gate to `explain_audio`. For retry-safe natural-case
  creation, persist an owner-scoped idempotency key and replay the created
  case after an interrupted response.
- **Member 4:** Display the authoritative verification badge and simulation
  label independently of Gemini text. Render draft and explanation content
  as text, retain the unsent preview, and reacquire signed audio URLs through
  the authenticated route on expiry without logging them. Avoid automatically
  resubmitting case creation when its HTTP outcome is uncertain.

Release readiness is limited to the verified local fixture workflow. Shared
deployment and live Gmail readiness depend on Gate 1 and the team checks above.

## Reproduction

Use existing detached worktrees at the frozen commits. Reuse the disposable
loopback PostgreSQL database and integration interpreter from the
[Phase 4 setup](MEMBER1_PHASE4_INTEGRATION.md#run-the-live-gemini-http-smoke).
Leave the opt-in live flags unset. Run the database-backed suites serially.

```powershell
$member1 = 'C:\Users\admin\Documents\LifeAnchor'
$env:LIFEANCHOR_PHASE4_M2_ROOT = 'C:\Users\admin\.codex\worktrees\lifeanchor-phase4-member2\LifeAnchor'
$env:LIFEANCHOR_PHASE4_M3_ROOT = 'C:\Users\admin\.codex\worktrees\lifeanchor-phase4-member3\LifeAnchor'
$phase6Python = Join-Path $member1 '.venv\phase4\Scripts\python.exe'
$env:APP_ENV = 'test'
$env:TEST_DATABASE_URL = 'postgresql://postgres@127.0.0.1:55479/lifeanchor_phase4_retest_test'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
$env:GMAIL_MODE = 'demo'
$env:LIFEANCHOR_GMAIL_MODE = 'fixture'
$env:S3_BUCKET = ''
$env:ELEVENLABS_API_KEY = ''
$env:AWS_EC2_METADATA_DISABLED = 'true'
$env:PYTHONUTF8 = '1'

Set-Location $member1
& $phase6Python -m unittest discover -s tests -p 'test_member1_*.py'
& $phase6Python -m pip check

Push-Location $env:LIFEANCHOR_PHASE4_M3_ROOT
try {
    $env:PYTHONPATH = 'tests'
    & $phase6Python -m unittest test_combined_manual_workflow test_auth test_manual_workflow test_lifeledger test_proofgap_engine test_scheduled_followups test_elevenlabs_service test_aws_storage test_phase8_api
    $env:LIFEANCHOR_PHASE6_MEMBER1_ROOT = $member1
    $env:LIFEANCHOR_PHASE4_M3_API = '1'
    $env:LIFEANCHOR_PHASE5_API = '1'
    $env:LIFEANCHOR_PHASE6_HTTP = '1'
    $phase6Runner = @'
import os
import sys
import unittest
from pathlib import Path

import backend.ai

member1 = Path(os.environ["LIFEANCHOR_PHASE6_MEMBER1_ROOT"])
backend.ai.__path__ = [str(member1 / "backend" / "ai"), *backend.ai.__path__]
sys.path[:0] = [str(member1 / "tests"), str(Path.cwd() / "tests")]
suite = unittest.defaultTestLoader.loadTestsFromNames([
    "test_member1_backend_compat.Member3ApiTests",
    "test_member1_audio.AudioCompatibilityTests",
    "test_member1_hardening.EvidenceHttpHardeningTests",
    "test_combined_manual_workflow.CombinedManualWorkflowTests",
])
raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
'@
    & $phase6Python -c $phase6Runner
} finally {
    Remove-Item Env:LIFEANCHOR_PHASE4_M3_API, Env:LIFEANCHOR_PHASE5_API, Env:LIFEANCHOR_PHASE6_HTTP -ErrorAction SilentlyContinue
    Remove-Item Env:LIFEANCHOR_PHASE6_MEMBER1_ROOT, Env:PYTHONPATH -ErrorAction SilentlyContinue
    Pop-Location
}
```

To repeat the dependency check from the Member 1 checkout with the same
integration environment, keep the audit tool outside the app environment:

```powershell
$auditTools = Join-Path $env:TEMP 'lifeanchor-phase6-audit-tools'
& $phase6Python -m pip install --target $auditTools 'pip-audit==2.10.1'
$env:PYTHONPATH = $auditTools
try {
    & $phase6Python -m pip_audit -s pypi --strict --path .venv/phase4/Lib/site-packages --format json --timeout 12
} finally {
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
}
```
