# LifeAnchor: Member 1 jury guide

December 1, 2026. Use with the [frozen release report](MEMBER1_PHASE7_RELEASE.md) and [integration contract](MEMBER1_CONTRACT.md). The verified core is an authenticated, local fixture HTTP workflow. Gmail evidence is synthetic; shared cloud deployment, Gate 1, the final frontend and n8n run remain pending. Do not describe the current main frontend as integrated with Member 3.

## 30-second introduction

“LifeAnchor tracks a responsibility from a promise to the evidence needed to establish its outcome. I built the Gemini extraction and safety layer, exact financial schemas, grounded explanations, editable follow-up drafts and narration preparation. Gemini reads claims; our deterministic ProofGap engine decides what those claims establish. In this synthetic refund demo, a merchant saying ‘issued’ never becomes ‘money received.’ The owner stays in control, and drafts remain unsent.”

## Two-minute technical explanation

“My part of LifeAnchor turns everyday language and email content into constrained information. Gemini extracts a responsibility, order reference, amount and dates through flat Pydantic schemas. Unknown facts stay null. Monetary values use Decimal and serialize as strings, so we never silently round money through floating-point arithmetic.

Email text is untrusted. We serialize it as JSON separately from system instructions, disable automatic function calling and give the model no execution tools. After generation, we validate the schema, require a genuine evidence excerpt, and check that amounts, identifiers and dates occur in the right source context. We reject recognized negation conflicts, copied instruction blocks, conflicting currencies and malformed responses. These are layered defenses, not a claim that prompt injection is solved.

The Gmail adapter supplies provenance separately. Gemini cannot replace sender metadata or claim that an authentication header proves identity. Member 3's ProofGap engine applies the deterministic rules. A merchant claim is not bank receipt, and the same amount alone cannot link a bank credit. Simulation labels remain explicit.

For explanations, I use constrained plans and local rendering so Gemini cannot alter the decision. Drafts are entirely local and editable, preserving the exact currency and saved promised date. Narration uses short, stable text without sensitive identifiers. We reused Member 3's ElevenLabs and private audio-cache implementation, testing cache hits, failures and text fallback rather than creating a second service.

Gemini requests have bounded retries and deadlines, and failed extraction cannot become a fabricated success. We verified the local fixture lifecycle and historical live Gemini calls. Shared cloud security, final frontend wiring and live S3 behavior remain checks for the team before release.”

## Architecture and actual interfaces

```mermaid
flowchart TD
    UI[Frontend: JWT, case display, editable preview]
    API[FastAPI: auth, ownership, bounded workflow]
    INT[Member 1 Gemini intent extraction]
    GM[Gmail MCP: fixture search and read]
    ENV[Member 2 nine-field adapter]
    EXT[Member 1 schema and source-grounding validation]
    PROV[Separate server-observed provenance]
    PG[Member 3 deterministic ProofGap]
    LL[LifeLedger MCP: owner-scoped persistence]
    DB[(PostgreSQL)]
    TXT[Member 1 local explanation, draft and narration]
    VOICE[Member 3 authenticated audio endpoint]
    CACHE[Private owner/case audio cache]
    TTS[Existing ElevenLabs REST service]
    N8N[n8n: service-token due-job trigger]
    UI --> API
    API --> INT
    API --> GM --> ENV
    ENV --> EXT
    ENV --> PROV
    EXT --> PG
    PROV --> PG
    PG --> LL --> DB
    DB --> TXT
    TXT --> UI
    TXT --> VOICE --> CACHE
    VOICE -->|cache miss| TTS
    TTS -->|MP3| VOICE
    VOICE -->|conditional upload| CACHE
    VOICE -->|signed URL or text fallback| UI
    N8N -. pending frontend/scheduler integration .-> API
```

Solid paths describe the implemented component architecture, not a claim that every deployed/browser path passed. Local tests use a real PostgreSQL instance and MCP subprocesses with mocked Gemini/provider boundaries. S3 tests use a local double. Historical live Gemini and Member 3's live ElevenLabs run are separate evidence.

Member 1 exports from `backend.ai.gemini_client`:

```python
async def extract_user_intent(user_prompt: str) -> UserIntentExtraction: ...
async def extract_email_evidence(email_data: Mapping[str, object]) -> EmailEvidenceExtraction: ...
def get_email_provenance(email_data: Mapping[str, object]) -> EmailProvenance: ...
async def explain_proofgap(case: object, gap_result: object, *, use_provider: bool = True) -> str: ...
async def draft_support_followup(case: object, missing_gaps: Sequence[str]) -> FollowupDraftOutput: ...
def generate_case_narration_text(case: object, gap_result: object) -> str: ...
```

Extraction is asynchronous and can raise sanitized `AIError` subclasses. `get_email_provenance` makes no provider call. `explain_proofgap(..., use_provider=False)` renders locally; even the provider-enabled path can only accept an exact constrained plan and always renders final prose locally. `draft_support_followup` is async for interface compatibility but makes no provider call and returns only `subject`/`body`. Resolved workflow states suppress unnecessary drafts. Narration is synchronous and at most 40 words.

Member 2's envelope contains exactly `message_id`, `from`, `sender_domain`, `subject`, `date`, `snippet`, `body`, `authentication_results`, `source_mode`. Text fields are strings. Metadata and model claims stay separate. Member 3's authoritative key is `proofgap['verification_status']`, not `case['status']`; retain `simulated`, `case_open` and `real_case_can_close`.

Member 3 owns `VoiceSettings.from_env()`, `VoiceSettings.narration_hash(text)`, `synthesize_narration(text, voice)` and `CaseStorage.open(owner_uuid, case_ref)`, `cached_audio(narration_hash)`, `upload_audio_and_sign(narration_hash, audio_bytes)`. The hash covers text, voice, model and MP3 format. Signed cache URLs expire within the configured limit of 900 seconds. An expiry request limit tested locally is not proof of real S3 enforcement.

## Primary jury demonstration: synthetic order 1042

Prepare a reviewed integrated candidate, local PostgreSQL and a synthetic account before presenting. Keep `GMAIL_MODE=demo` and `LIFEANCHOR_GMAIL_MODE=fixture`. If showing actual Gemini extraction, use the team's already approved server-side key/model and set `LIFEANCHOR_INTENT_MODE=gemini` and `LIFEANCHOR_EVIDENCE_MODE=gemini`. Rehearsals consume provider usage; this documentation task does not run them. Without a compatible frontend, demonstrate the authenticated API with a client and label that limitation.

| Step | Action and evidence to show | Honest expected result |
| --- | --- | --- |
| 1 | Log in; POST `/api/cases` with the exact prompt below | Validated intent is a refund, order 1042 and amount 2499. Missing facts stay null. |
| 2 | Inspect the returned Gmail MCP trace | Fixture `search_messages` and `get_message`, not a live mailbox. |
| 3 | Inspect extracted return evidence | Return accepted, INR 2499, order 1042, promised date 2026-11-23. |
| 4 | Inspect separate provenance | `fixture_demo`, stable message ID, missing authentication remains null. Do not display raw email/account details. |
| 5 | Inspect saved `proofgap` | `RETURN_ACKNOWLEDGED`, simulated true, real_case_can_close false. |
| 6 | Read the explanation and open-state indicator | Refund receipt remains unknown. |
| 7 | POST `/api/cases/{id}/evidence/check` | A later existing synthetic merchant message yields `CLAIMED_PROCESSING`. Do not claim it just arrived in live Gmail. |
| 8 | Recheck with `{ "query_hint": "credited" }` | Canonical bank notice lacks independent linkage/authentication; it does not close the case or create bank corroboration. With retained merchant evidence, status stays `CLAIMED_PROCESSING`. |
| 9 | Read the persisted-result explanation | Same merchant-claim uncertainty, with simulation disclosure. |
| 10 | POST `/api/cases/{id}/explain-audio` and play only if available | Existing ElevenLabs/cache route returns a signed MP3 URL or text-only fallback. Actual playback remains conditional on configured storage/provider and UI. |
| 11 | POST `/api/cases/{id}/approvals` | Editable preview, no sending capability in this flow. |
| 12 | Review subject/body and optionally record a decision | `₹2,499.00`, order 1042, `promised by 2026-11-23`, `sent:false`. An approval is a recorded decision only. |
| 13 | Deliberately POST `/api/cases/{id}/confirm-receipt` with `{ "confirmed": true }` | `USER_CONFIRMED_RESOLVED`, still simulated and unable to close a real case; never describe it as bank corroboration. |

Exact prompt:

> Track my ₹2,499 headphone refund for order #1042.

Steps 1-9 and 11-13 are supported by authenticated fixture HTTP tests. Audio success/fallback/cache behavior is verified with local doubles; Member 3 separately recorded live synthesis. The complete thirteen-step browser rehearsal, actual cloud cache and main frontend wiring are not established. n8n is not needed for this manual demo; do not claim a scheduled run happened.

### API rehearsal commands

Run only against an approved local fixture server and disposable data. This does not start a server, enable live Gmail or provision storage. Keep the token in the terminal; do not paste it into slides/chat or enable PowerShell transcription. The synthetic account must already be registered on that test server.

```powershell
$base = 'http://127.0.0.1:8000'
$login = Get-Credential -Message 'Local synthetic LifeAnchor account'
$session = Invoke-RestMethod "$base/api/auth/login" -Method Post -ContentType 'application/json' -Body (@{
    email = $login.UserName
    password = $login.GetNetworkCredential().Password
} | ConvertTo-Json)
$headers = @{ Authorization = "Bearer $($session.access_token)" }
Remove-Variable login
$created = Invoke-RestMethod "$base/api/cases" -Headers $headers -Method Post -ContentType 'application/json' -Body (@{
    prompt = 'Track my ₹2,499 headphone refund for order #1042.'
} | ConvertTo-Json)
$casePath = "$base/api/cases/$($created.case_id)"
$created | Select-Object verification_status, simulated, explanation
$claimed = Invoke-RestMethod "$casePath/evidence/check" -Headers $headers -Method Post
$claimed | Select-Object verification_status, simulated, explanation
$bank = Invoke-RestMethod "$casePath/evidence/check" -Headers $headers -Method Post -ContentType 'application/json' -Body '{"query_hint":"credited"}'
$bank | Select-Object verification_status, simulated, explanation
$draft = Invoke-RestMethod "$casePath/approvals" -Headers $headers -Method Post
$draft | Select-Object subject, draft_text, sent
# Optional on an approved voice/cache configuration; may incur synthesis cost.
# $audio = Invoke-RestMethod "$casePath/explain-audio" -Headers $headers -Method Post
# Use audio_url only for playback; do not log it. Keep text/simulated visible.
# After explicit synthetic owner confirmation during the demo:
# $resolved = Invoke-RestMethod "$casePath/confirm-receipt" -Headers $headers -Method Post -ContentType 'application/json' -Body '{"confirmed":true}'
Remove-Variable session, headers
```

Do not automatically repeat case creation if the response is interrupted. Inspect the account's cases first; manual-create replay protection is not implemented. Remove the temporary test account/data with the owner's established test procedure, never reset a shared or production database for a demo.

### Verified local rendering example

For the saved simulated merchant claim and confirmed case fields, the renderer produces:

> The simulated merchant evidence reports that the refund was issued, but it does not establish receipt. The case remains open until linked bank evidence or the owner's explicit confirmation is available.

Spoken narration:

> Simulated evidence indicates your refund is being processed, but it does not establish the final outcome. The case remains open.

Editable local draft:

```text
Subject: Refund status update for order 1042

Hello,

I am following up on my refund under order 1042, for ₹2,499.00, promised by 2026-11-23. Could you please confirm the current status and provide the refund transaction reference and current processing status?

Thank you.
```

The unknown merchant and product name are omitted from this example's case. These are deterministic outputs, not evidence of a new Gemini call. The same nullable-field policy supports internship/application inquiries; the refund ProofGap engine must not be advertised as a complete internship verifier.

## Fallback plan

| Failure | Demonstration procedure and disclosure |
| --- | --- |
| Gemini unavailable | New extraction returns an explicit sanitized error; no fabricated success. Existing cases still support deterministic explanations, drafts and narration. For a fresh rehearsal, deliberately configure Member 3's existing fixture intent/evidence modes and restart the local server. State that extraction is predefined fixture data, not live Gemini. |
| ElevenLabs unavailable | Keep returned `text`, status and simulation disclosure. `audio_available:false` is expected; do not claim audio was synthesized. |
| S3 unavailable | The route degrades to text. Do not bypass private storage with a public object or claim a local cache test proves AWS availability. A separately prepared synthetic recording can be shown only as a labeled previous recording. |
| Internet unavailable | Use the local fixture backend with the local test database and local rendering. Cloud speech and remote signed-object playback may be unavailable. Prepare an approved local backup video before the event; this phase does not create or claim to have recorded one. |
| Frontend not yet integrated | Use authenticated API requests and the checked-in test evidence. Do not substitute the older main UI's send/verify behavior or a browser-only simulation and call it backend integration. |

## Technical checklist

- [ ] Record the exact integrated demo commit and owner approval; do not demonstrate an unresolved merge.
- [ ] Keep the fixture banner visible and live Gmail disabled; use synthetic accounts and order 1042 only.
- [ ] Verify the correct disposable PostgreSQL database and migrations through `932cfae0f419`.
- [ ] Confirm the selected extraction mode and distinguish live Gemini from fixture parsing.
- [ ] Check authentication, cross-owner denial, and no secret/browser console leakage.
- [ ] Display `RETURN_ACKNOWLEDGED`, then `CLAIMED_PROCESSING`, with open-case uncertainty.
- [ ] Show that the insufficient bank notice does not corroborate a real receipt.
- [ ] Review the editable draft's exact rupee formatting, saved promised date and `sent:false`.
- [ ] Play audio only when available; keep text fallback and simulation disclosure visible.
- [ ] Confirm the synthetic case deliberately and retain the user-confirmed label.
- [ ] Rehearse fallback configuration, avoid duplicate create submissions, and save a labeled backup recording.
- [ ] Time a full team rehearsal. Historical provider tests are not a rehearsal measurement.
- [ ] Do not claim Gate 1, RDS/S3 deployment, live Gmail, n8n automation or production readiness without separate evidence.

## Verified measurements and scope

| Measurement | Recorded result | Qualification |
| --- | --- | --- |
| Live synthetic intent | 1 test / 1.580 s | User's configured terminal, Phase 1 fix |
| Live synthetic email evidence | 3 tests / 5.158 s | Merchant, injected email and bank claim; Phase 2 |
| Live explanation plan tests | 2 tests / 2.973 s | Phase 3; final prose still renders locally |
| Live Gemini cross-component fixture workflow | 1 test / 5.133 s | No HTTP lifecycle or live Gmail claim |
| Live Gemini authenticated HTTP creation | 1 test / 9.401 s | Isolated PostgreSQL and fixture Gmail; not every lifecycle step live |
| Live ElevenLabs | Successful synthesis and repeat local-cache hit, reported by Member 3 | No measured latency supplied; no live S3 verification |
| Offline validation microbenchmark | Median 0.746 ms (97-character body), 11.084 ms (12,000-character body) | Phase 6, five batches of 500; excludes API/network/DB |
| Phase 6 regression | 239 distinct passes | Nine opt-in live tests not rerun |
| Phase 7 regression | 243 distinct passes | Includes four additional PostgreSQL checks; see release report for initial harness configuration errors and corrected run |

None of these measurements is a production latency guarantee or broad model-accuracy evaluation.

## 25 likely jury questions

1. **Why Gemini?** It handles varied natural-language requests and email phrasing while returning constrained JSON. We validate the result locally.
2. **Why not let Gemini verify the refund?** Plausible text is not proof. Deterministic ProofGap owns the decision and its uncertainty.
3. **What does MCP add?** A tool boundary for Gmail reads and owner-scoped LifeLedger operations, with explicit contracts and traces.
4. **What did you personally implement?** The schemas, Gemini client, envelope/provenance validation, grounding, narration, editable local drafts, dedicated security/integration tests and these handoffs.
5. **Did you build the AWS and speech services?** Member 3 implemented them. I verified their narration contract, privacy, cache and fallback compatibility without duplicating them.
6. **How do you prevent hallucinated facts?** Nullable schemas plus source/context checks reject unsupported critical facts. The model never writes final verification status.
7. **Is prompt injection solved?** No. We combine structural isolation, restricted capabilities, bounded input and deterministic output checks; unknown attack forms remain possible.
8. **What happens to instructions inside email?** They are untrusted content and have no tool authority. Recognizable directives and quoted/code blocks cannot supply accepted factual evidence.
9. **Can a sender or SPF string prove authenticity?** No. Metadata is observed separately; ProofGap applies its configured trust policy. Body-written headers cannot replace provenance.
10. **How is money represented?** Exact Decimal major units in extraction, decimal strings in JSON, integer minor units plus currency in persistence.
11. **Do all currencies have two decimals?** No. JPY has zero and BHD has three in the supported mapping. Inexact conversions are rejected, never rounded silently.
12. **What does merchant-issued mean?** The merchant claimed issuance. Receipt remains unknown until stronger linked evidence or explicit owner confirmation.
13. **What if a bank alert has the same amount?** Amount alone is insufficient; transaction linkage, source and other deterministic constraints matter.
14. **Does bank corroboration check the account directly?** No. It corroborates evidence from a bank notice, not direct account access or settlement verification.
15. **How is owner confirmation different?** It records the owner's explicit statement with a distinct status; it does not become bank corroboration.
16. **What if evidence is missing?** The case stays uncertain/open. Missing email does not prove a failed refund.
17. **Why render drafts locally?** It preserves exact facts and currency symbols and removes a redundant provider call. The draft remains editable.
18. **Does approval send email?** No. It records the decision with `sent:false` in the verified workflow.
19. **How are dates grounded?** Only explicit supported source dates are extracted. Matching merchant evidence can fill a missing saved promise; existing saved dates are preserved.
20. **What happens when Gemini fails?** Extraction fails explicitly; narration can use deterministic fallback. It cannot invent evidence or complete a case.
21. **Are retries unlimited?** No: at most three attempts, 15 seconds each, within a 47-second total Gemini budget. The backend workflow deadline is 115 seconds.
22. **How does audio caching work?** Owner/case scope plus a hash of narration, voice, model and format. Hits avoid another synthesis and get a fresh signed URL; concurrent misses can still duplicate synthesis.
23. **What does n8n do?** The intended integration triggers the authenticated backend's due-job endpoint. The backend owns leases, idempotency and verification; main's old n8n example still needs adaptation.
24. **How much is live today?** Historical synthetic Gemini and ElevenLabs calls succeeded. Today's regression uses fixtures/mocks; shared deployment, live Gmail, live S3 and final UI/n8n verification remain pending.
25. **What is the release blocker?** A reviewed branch integration, compatible frontend/CI/deployment wiring and shared Gate 1 evidence. We are not claiming production readiness.

## Suggested shared README section (proposal only)

> **Evidence-aware AI and voice.** LifeAnchor uses Gemini for structured intent and email-claim extraction. Flat nullable Pydantic schemas, exact Decimal handling, source grounding and separate provenance validation constrain model output. The deterministic ProofGap engine owns verification; merchant issuance, bank corroboration and owner confirmation remain distinct. Explanations, editable unsent drafts and privacy-conscious narration render locally from authoritative facts. The existing authenticated ElevenLabs route reuses an owner/case-scoped private audio cache and falls back to text on failure.
>
> Use Python 3.11+ and the reviewed combined requirements. Local tests use synthetic Gmail, disposable PostgreSQL and mocked providers. Opt-in live tests require explicit flags. The local fixture lifecycle is verified; shared security/deployment, live Gmail/S3 and final frontend/n8n integration still require team sign-off. See `docs/MEMBER1_CONTRACT.md`, `docs/MEMBER1_PHASE7_RELEASE.md` and `docs/MEMBER1_JURY_GUIDE.md` for interfaces, exact verification scope and reproduction guidance.

Member 4 owns integrating that text into the final shared README. No shared README, frontend or n8n file was changed by Member 1.
