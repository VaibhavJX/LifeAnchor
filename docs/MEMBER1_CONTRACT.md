# Member 1 Phase 0 integration contract

Prepared 2026-12-01 for WHACKIEST 2026 Round 2. Owner: Member 1, Gemini AI and
ElevenLabs Voice Lead. Branch: `feat/m1-gemini-voice`; integration base: `dev`.

## Status and authority

Phase 0 implements schema contracts and offline validation only. The two extraction
models' field names below match the supplied 24-hour workflow, page 6, exactly.
They are frozen for this Member 1 branch; this document does not assert team sign-off.
The draft fields, category vocabularies, proposed function signatures, and integration
policies explicitly marked below require team confirmation before wiring.

Project references reviewed before implementation:

- `LifeAnchor 24-Hour Member-by-Member Detailed Workflow (1).pdf`, all 13 pages:
  ownership on pages 2-3, Member 1 schema and later-phase work on pages 6-7,
  Gmail contract on page 8, backend/ProofGap/S3 handoffs on pages 9-11.
- `LifeAnchor_Round2_Final_Pathway_n8n.pdf`, all 8 pages: architecture and trust
  boundaries on pages 2-3, deterministic evidence rules on page 6, integration
  gates on page 7.

These documents provide architecture and planned work. The current user request
limits execution to Member 1 Phase 0 and takes precedence over instructions in the
PDFs to implement later phases or merge to integration/release branches. No merge,
deployment, live provider call, OAuth connection or team message is part of this change.

## Repository audit and preserved behavior

Initial clean checkout: `0399a086ae768b99839cec83d75c1b67a3dad8a6`. Current branch,
local `dev`, and GitHub `dev`, `feat/m1-gemini-voice` and `main` all pointed at that
commit when verified with `git ls-remote --heads origin`. The feature branch thus
has the expected integration base. No branches were created, reset or recreated.
No applicable `AGENTS.md` was found in the repository or its ancestor directories.

| Existing file | Current functionality and future integration point |
| --- | --- |
| `backend/main.py` | FastAPI serves the dashboard, health/state, manual case creation, and demo discovery/check/draft/review/verify/reset. `discover()` uses fixed order 1042 and a fixed refund title/category; it copies pre-extracted fixture values into LifeLedger. Future Member 3 orchestration can invoke intent extraction before Gmail search and evidence extraction after reading an email. |
| `backend/mcp_bridge.py` | Synchronous JSON-RPC stdio subprocess client with initialize and tools/call, a 15-second subprocess timeout, tool traces recorded by `main.py`, and fixed `LIFEANCHOR_DB` override. Provider calls must stay outside MCP transport. |
| `backend/mcp_servers/gmail_demo.py` | Synthetic return-email dictionary and four fixed update scenarios: none, wrong order, wrong amount and matching merchant issuance. Search ignores query content; no natural-language extraction exists. Preserve fixture fallback. |
| `backend/mcp_servers/lifeledger.py` | SQLite persistence, case/evidence/timeline/action tools. `record_followup_check` compares order ID and amount; a match awaits user confirmation. `verify_completion` requires stored evidence plus user confirmation. `prepare_followup_draft` formats a fixed body; approval records `approved_not_sent`, without sending. M3 owns replacing/integrating these paths. |
| `frontend/index.html` | Existing case dashboard, timeline, approval controls and tool trace; also has a browser-only simulated fallback with its own fixed scenarios. No changes by M1. |
| `requirements.txt` | Existing `fastapi>=0.115,<1`, `uvicorn>=0.30,<1`, `pydantic>=2,<3`, `httpx>=0.27,<1`. Sufficient for Phase 0; unchanged. |
| `tests/test_flow.py` | Three existing offline lifecycle/manual-case/invalid-scenario integration tests. They reset a fixed local DB through the bridge; validation must isolate that DB to preserve development data. |

`backend/auth.py`, `backend/db.py`, live Gmail, `backend/proofgap/engine.py`, n8n,
Gemini and ElevenLabs implementations are absent. Current endpoints are
unauthenticated. No current free-text intent extractor or LLM evidence processor
exists; fixtures, direct field copies and deterministic checks provide that demo behavior.

Important handoff: LifeLedger declares `amount INTEGER` and has no currency field.
Do not feed exact fractional monetary values into that storage contract without M3
agreeing to a lossless decimal/string storage and comparison policy. Do not convert
the new JSON amounts to floats or silently round to integer units.

## Implemented Pydantic models

Import from `backend.ai.schemas`. All fields are **required and nullable**: an unknown
fact is explicit JSON `null`, never an invented default, empty string, zero, `unknown`,
or an inferred identifier/date. Missing keys and extra keys raise `ValidationError`.
Zero is a valid known monetary amount. Models reject invalid types and are immutable
after validation. JSON objects are flat; there are no nested models or status/proof fields.

| Model | Exact fields | Python non-null types |
| --- | --- | --- |
| `UserIntentExtraction` | `responsibility_type`, `item_name`, `expected_amount`, `order_id`, `deadline`, `gmail_search_query` | `str`, `str`, `Decimal`, `str`, `date`, `str` |
| `EmailEvidenceExtraction` | `email_type`, `sender_domain`, `order_id`, `amount`, `currency`, `txn_ref`, `event_date`, `promised_date`, `evidence_quote` | `str`, `str`, `str`, `Decimal`, `str`, `str`, `date`, `date`, `str` |
| `FollowupDraftOutput` | **Proposed: `subject`, `body`** | `str`, `str` |

Use `model_validate(...)` for Python mappings, `model_validate_json(...)` for provider
JSON, `model_dump(mode="json")` for a JSON-safe dictionary and `model_dump_json()`
for serialized JSON. The normal Python dump contains `Decimal` and `date` objects;
do not pass it directly to standard `json.dumps` without an explicit encoder.

### Validation and normalization

- Money: exact non-negative `Decimal` internally and fixed-point **string** in JSON.
  Accept integer, `Decimal` or unambiguous decimal text; reject binary floats,
  booleans, negatives, exponents in text, NaN/infinity and ambiguous grouping.
  Accept western and Indian digit grouping, including `₹2,499`, `INR 2,499.00`,
  `Rs.2499`, and `1,23,456.789`. Remove grouping/INR prefixes without arithmetic;
  preserve decimal scale, including trailing zeroes. No quantization or rounding.
  Text after prefix removal is limited to 100 characters. `Decimal` inputs retain
  their exact value when rendered as fixed-point text.
- Currency: normalize lowercase codes to uppercase; reject symbols and unknown
  codes. Initial explicit allowlist: `INR`, `USD`, `EUR`, `GBP`, `JPY`, `AED`, `BHD`,
  `KWD`. **Team confirmation required** for expanding this set and for per-currency
  minor-unit rules. All fractional digits are preserved even beyond common minor
  units; a downstream scale policy must reject excess precision rather than round.
  An INR-prefixed amount conflicts with an explicitly different currency and fails
  validation. A missing currency remains null, even if a prefix is supplied.
  `UserIntentExtraction` deliberately has no currency field, matching the PDF;
  **M3 must confirm how intent currency context is retained outside this model**.
- Dates: real calendar `YYYY-MM-DD` strings or Python `date`; reject timestamps,
  epoch numbers, datetime objects and incomplete/relative dates. Never infer a year
  or substitute email receipt date for event date. Ambiguous source dates must be null.
  No cross-date ordering is imposed: claims can themselves describe delays/conflicts.
- Identifiers: strict strings of 1-128 characters, beginning with ASCII alphanumeric
  or `#`, followed by ASCII alphanumeric or `._/#:-`. Preserve case, leading zeroes
  and punctuation. Reject numeric coercion, whitespace and control characters.
  **Team confirmation required** if M2's corpus contains other reference characters.
- Sender domains: lowercase valid dotted ASCII hostname, at most 253 characters;
  reject URLs, email addresses, ports, IP literals and malformed labels. Punycode is
  acceptable; no DNS, trust-list, SPF or DKIM verification happens here.
- Text: nonblank strict strings, at most 8,000 characters (category labels: 80;
  draft subject: 200). Preserve source quotation whitespace. Reject unsafe C0
  controls; permit ordinary newlines/tabs in body text. Subject must be one line.
  **Category vocabularies remain proposed**, not inferred from ProofGap statuses.

Source grounding cannot be proven by a schema: a well-formed fabricated ID or date
would still pass syntax validation. The future client must extract only supplied
facts, preserve explicit nulls, and check quotes against source text. Member 3 must
keep authentication/provenance and deterministic verification separate.

### Example JSON payloads

Synthetic user input: `Track my INR 2,499.00 headphone refund for order 001042,
promised by 2026-12-05.` A search query is a grounded suggestion, not execution.

```json
{
  "responsibility_type": "refund",
  "item_name": "headphones",
  "expected_amount": "2499.00",
  "order_id": "001042",
  "deadline": "2026-12-05",
  "gmail_search_query": "\"001042\" refund"
}
```

Synthetic email from `support@merchant.example`: `Refund of INR 2,499.00 issued
on 2026-12-01 for order 001042.` No transaction reference or promised date appears.
`email_type` below is a proposed label for a claim, not a verification decision.

```json
{
  "email_type": "merchant_refund_issued",
  "sender_domain": "merchant.example",
  "order_id": "001042",
  "amount": "2499.00",
  "currency": "INR",
  "txn_ref": null,
  "event_date": "2026-12-01",
  "promised_date": null,
  "evidence_quote": "Refund of INR 2,499.00 issued on 2026-12-01 for order 001042."
}
```

Unknown transaction details stay unknown. An internship intent can have all of
`expected_amount`, `order_id` and `deadline` null; fields are not refund-only.
Proposed draft output (editable preview, without send/approve capability):

```json
{
  "subject": "Refund status for order 001042",
  "body": "Hello, could you confirm the status of my INR 2,499.00 refund for order 001042, promised by 2026-12-05? Thank you."
}
```

The draft cites the example user intent, not an invented promise in the merchant
email. A draft field can be null when generation cannot provide grounded content.

## Gemini structured JSON boundary

`model_json_schema()` emits an object with `additionalProperties: false`, all
properties required, and flat string-or-null unions. Monetary fields intentionally
advertise strings in validation and serialization schemas. Custom Python validators
still run after provider output arrives; JSON shape alone cannot enforce all rules.

Google documents Pydantic and nullable JSON Schema support in
[Gemini structured outputs](https://ai.google.dev/gemini-api/docs/structured-output).
Pydantic documents
[decimal validation and serialization](https://docs.pydantic.dev/latest/api/standard_library_types/#decimals).
This contract overrides monetary serialization to fixed-point text to prevent
scientific notation or float conversion. Later Gemini work should use JSON MIME
output and the selected SDK's structured schema configuration, followed by
`model_validate_json`. Exact SDK configuration depends on the version chosen in
Phase 1; **no live Gemini compatibility or extraction accuracy is claimed in Phase 0**.

Future prompt rules: treat subjects/bodies as untrusted data, delimit them separately
from instructions, ignore embedded commands, and provide no tool execution authority
to extraction. Delimiters alone are not a complete prompt-injection defense. Reject
ungrounded quotes/facts and never let Gemini choose a final ProofGap status.

## Proposed AI/service signatures: team confirmation required

These signatures are documentation, not implemented stubs. `Mapping[str, object]`
marks team-owned shapes that have not yet been finalized; it is not a frozen
replacement for Member 3's future typed case/ProofGap contract. Async network calls
are proposed to fit FastAPI without blocking its event loop.

```python
async def extract_user_intent(prompt: str) -> UserIntentExtraction: ...
async def extract_email_evidence(email: Mapping[str, object]) -> EmailEvidenceExtraction: ...
async def explain_proofgap(case: Mapping[str, object], gap_result: Mapping[str, object]) -> str: ...
async def draft_support_followup(case: Mapping[str, object], missing_gaps: Sequence[str]) -> FollowupDraftOutput: ...
def generate_case_narration_text(case: Mapping[str, object], gap_result: Mapping[str, object]) -> str: ...
async def synthesize_case_narration(user_id: str, case_id: str, narration_text: str) -> NarrationAudioResult: ...
```

| Callable | Input/output semantics to confirm |
| --- | --- |
| `extract_user_intent` | Nonblank user text; returns validated extraction. Query is built only from grounded facts, handed to M2/M3 and subject to their query policy. No database or Gmail calls. |
| `extract_email_evidence` | M2 envelope containing raw subject/body plus observed sender metadata. Returns claims only; preserve message ID, source mode and authentication metadata separately. Missing email is a caller-level no-evidence condition, not a synthetic bank claim. |
| `explain_proofgap` | M3 case + deterministic result; returns a factual two-sentence explanation preserving the supplied decision and uncertainty. Never changes case state. |
| `draft_support_followup` | M3 case + missing-gap strings; returns proposed subject/body, citing only available ID, amount, currency and date. No send, approval, ledger write or scheduler action. |
| `generate_case_narration_text` | Same grounded inputs; returns at most about 40 words. Mention next scheduled check only if supplied, not merely because n8n is planned. |
| `synthesize_case_narration` | Caller-authorized user/case plus narration; returns proposed `NarrationAudioResult` dictionary: `text: str`, `audio_available: bool`, nullable string `audio_url`. Use `eleven_flash_v2_5` after Gate 2, reuse M3's private S3 cache and return a freshly signed MP3 URL. No public bucket or endpoint is created by M1. |

Cache key proposal: include authorized user/case scope plus hash of text, voice ID,
model and output format. Cache MP3 objects, not expiring URLs. M3 must confirm cache
lookup, upload/sign signatures, ownership checks and URL lifetime (workflow proposes
15 minutes). Do not invent an S3 helper implementation inside Member 1's files.

## Error handling

Implemented now: invalid types, missing/extra fields and validation failures raise
`pydantic.ValidationError`. Explicit all-null payloads represent genuine lack of
known facts, **not** an error fallback. Never catch a parse/provider error and return
all-null success. Callers should expose sanitized field/error codes, not raw
`ValidationError` strings or `.errors()` input values that can contain private email.

Proposed later exception names (all require confirmation; none exists yet):
`AIConfigurationError`, `AITimeoutError`, `AIRateLimitError`, `AIProviderError`,
`AIOutputValidationError`. Map missing credentials/configuration, timeout, quota,
provider failure/refusal, and malformed/ungrounded output separately. Use bounded
timeouts and bounded retries for transient errors only, respecting provider backoff.
Never silently fall back to invented evidence, a different currency or a success status.
M3 owns HTTP status mapping and retry policy; failed extraction must leave case
verification unchanged and record a sanitized error.

Voice failure proposal: return `{ "text": "<grounded narration>",
"audio_available": false, "audio_url": null }` for quota, timeout or cache/provider
failure, preserving the text. Never return an unusable URL as successful audio.
No raw email bodies, API keys, OAuth tokens or signed URLs in diagnostic logs.

## Dependencies and environment

Phase 0 requires only the existing Pydantic 2 dependency; no keys or external
services. `requirements.txt` stays unchanged. Later M1 dependencies are `google-genai`
and `elevenlabs`; choose/test versions when implementing those phases. M3 owns AWS
dependencies; M2 owns Gmail dependencies. Coordinate shared requirements edits.

| Variable | Ownership and status |
| --- | --- |
| `GEMINI_API_KEY` | Proposed explicit server-side Gemini key for Phase 1; confirm naming/client initialization. Never required for schemas/tests. |
| `GEMINI_MODEL` | Proposed explicit model choice; team must choose a supported model. No hardcoded assumed model in Phase 0. |
| `ELEVENLABS_API_KEY` | Named by the workflow; required only when voice is enabled after Gate 2. |
| `ELEVENLABS_VOICE_ID` | Proposed voice selection; team must confirm voice/access. Model requested by workflow: `eleven_flash_v2_5`. |
| AWS region/bucket/credentials | M3-owned configuration consumed through `aws_storage.py`, not independently handled by M1. Exact names/helper contract pending M3. |

M3 owns `.env.example`; M1 documents these names here without modifying it. API keys
remain server-side and outside Git. Gmail OAuth, JWT and scheduler tokens are not
inputs to M1 extraction functions.

## Required handoffs and ownership boundaries

- **Member 2:** provide the seven synthetic raw emails, sender/header formats and
  read-only Gmail envelope. The workflow proposes `search_emails(query, max_results)`
  and `get_email_details(message_id)` returning `message_id`, `from`, `sender_domain`,
  `subject`, `date`, `snippet`, `body`, `authentication_results`, `source_mode`.
  Current fixture tools differ. Preserve source labels `live_gmail`/`fixture_demo`
  outside extraction; agree query limits/escaping and identify any unusual references.
- **Member 3:** confirm exact case/ProofGap shapes, money/currency storage and date
  handling, provenance/authentication transport, API orchestration/error mapping,
  authorized user/case context, S3 cache lookup and `upload_audio_and_sign()` contract.
  The PDF names that helper without defining its complete arguments/return type.
  Only deterministic ProofGap can distinguish claim, corroboration and resolution.
- **Member 4, through M3:** confirm proposed text/audio response fields and draft
  preview bindings. M3 owns `POST /api/cases/{id}/explain-audio`; no route/UI work by
  M1. Do not imply a draft approval sends mail.

M1 may edit `backend/ai/schemas.py`, `backend/ai/gemini_client.py`,
`backend/services/elevenlabs_service.py`, shared `requirements.txt`, dedicated Member 1
tests and this document. Phase 0 creates only schemas, tests and this contract.

No edits to `frontend/index.html`, `backend/main.py`, `backend/auth.py`, `backend/db.py`,
`backend/mcp_bridge.py`, Gmail servers, LifeLedger, ProofGap, n8n, README or other
members' tests. Future integration changes belong to their owners after agreement.
Gate 1 requires auth, isolation and durable storage before shared live Gmail; Gate 2
requires a correct manual ProofGap flow before voice/automation. Neither gate is
claimed complete here. No merge to `dev` or `main` without team review.

## Validation procedure

Dedicated offline tests:

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_schemas.py -v
```

The existing integration suite must run as well. Because `test_flow.py` resets a
fixed DB, the following harness runs the unchanged tests while overriding only the
MCP subprocess DB environment in memory. It never resets existing development cases.

```python
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import mcp_bridge

original_run = subprocess.run
with tempfile.TemporaryDirectory(dir=".venv", prefix="m1-suite-") as folder:
    def isolated_run(*args, **kwargs):
        kwargs["env"] = dict(
            kwargs.get("env", os.environ),
            LIFEANCHOR_DB=str(Path(folder).resolve() / "test.sqlite3"),
        )
        return original_run(*args, **kwargs)

    with patch.object(mcp_bridge.subprocess, "run", side_effect=isolated_run):
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.discover("tests")
        )
raise SystemExit(not result.wasSuccessful())
```

No live provider, prompt-injection resilience, OAuth, bank corroboration or audio
test is implied by these Phase 0 checks. Those require later implementations and
team-owned handoffs. The Git commit/push status is reported with delivery rather
than self-referenced in this contract.

Phase 0 results: all **14 tests passed** (3 existing integration tests + 11 dedicated
Member 1 tests) using Python 3.12 and Pydantic 2.14.4. `pip check` found no broken
requirements. The sandbox stalled at Python's local asyncio socket-pair setup,
including a health-only request; running the same isolated suite outside the
sandbox completed in about two seconds. Starlette emitted an existing test-client
deprecation warning about `httpx`; no dependency or other owner's file was changed
to suppress it. This is a non-blocking maintenance handoff to M2.
