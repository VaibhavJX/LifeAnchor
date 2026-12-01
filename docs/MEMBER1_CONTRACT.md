# Member 1 integration contract through Phase 7

Prepared 2026-12-01 for WHACKIEST 2026 Round 2. Owner: Member 1, Gemini AI and
ElevenLabs Voice Lead. Branch: `feat/m1-gemini-voice`; integration base: `dev`.

## Phase 7 current release handoff

December 1, 2026: the frozen Member 1 baseline is `65db6fa`, Member 2 is
`52da139`, Member 3 is `0b7a59d`, and the user-designated Member 4 frontend/n8n
reference is main at `94cceab`. There is no separately confirmed Member 4 branch.
The current main UI and n8n example do not yet implement Member 3's authenticated
case, audio and scheduler contracts. No shared source or workflow was changed.

The six current Member 1 interfaces are `extract_user_intent`,
`extract_email_evidence`, `get_email_provenance`,
`explain_proofgap(case, gap_result, *, use_provider=True)`,
`draft_support_followup(case, missing_gaps)`, and
`generate_case_narration_text(case, gap_result)`. The extraction schemas, exact
Decimal/string money, nine-field envelope, separate provenance and authoritative
ProofGap status remain unchanged. Drafts render locally with no provider call;
the optional narration plan cannot alter the locally rendered explanation.
The existing Member 3 speech and storage services are reused.

Final Phase 7 scope passed **243 distinct tests**: 169 Member 1 offline/component,
64 shared backend/database, and ten dedicated HTTP/audio tests. Default Member 1
discovery was 188 tests with 19 skips; ten of those ran separately, leaving nine
opt-in live tests unrun. The first combined command had three HTTP class setup
errors because their safety guard required a different disposable database.
The dedicated rerun passed after selecting that database, without changing the
guard or application. No new paid provider calls were made. Dependency compatibility
passed; the Phase 6 zero-advisory result remains historical for the same installed
environment. Historical live Gemini timings and Member 3's live synthesis report
are preserved in the phase reports, not represented as fresh Phase 7 runs.

**Gate 1 remains pending. Gate 2 passes for the local fixture HTTP lifecycle.**
Branch resolution, main frontend/n8n adaptation, a real CI run, deployment/migration
wiring and shared cloud/security checks remain release prerequisites. A proposed
CI-only YAML is documented for Member 3 approval; it is not installed or executed
on GitHub Actions. No AWS deployment or release merge was triggered.

- [Phase 7 release baseline, merge conflicts, CI proposal, tests and owner handoffs](MEMBER1_PHASE7_RELEASE.md)
- [Jury speeches, architecture, exact interfaces, demo/fallbacks, questions and README proposal](MEMBER1_JURY_GUIDE.md)

## Historical phase records

The sections below preserve their original audit dates, proposals and stopping
boundaries. Later phase sections and the current Phase 7 overview supersede
older provisional or unimplemented descriptions.

## Status and authority

Phase 3 implements constrained ProofGap explanations, editable follow-up previews
and deterministic spoken-text preparation. Phase 2 secure evidence extraction and
intent grounding remain unchanged.
The working Phase 1 provider configuration is preserved. The Phase 0 models and tests
are unchanged. The two extraction
models' field names below match the supplied 24-hour workflow, page 6, exactly.
They are frozen for this Member 1 branch; this document does not assert team sign-off.
The draft fields, category vocabularies, remaining proposed function signatures and
integration policies explicitly marked below require team confirmation before wiring.
The Phase 1/2 sections below supersede historical proposals for
`extract_user_intent`, `extract_email_evidence`, their configuration and error types.

Project references reviewed before implementation:

- `LifeAnchor 24-Hour Member-by-Member Detailed Workflow (1).pdf`, all 13 pages:
  ownership on pages 2-3, Member 1 schema and later-phase work on pages 6-7,
  Gmail contract on page 8, backend/ProofGap/S3 handoffs on pages 9-11.
- `LifeAnchor_Round2_Final_Pathway_n8n.pdf`, all 8 pages: architecture and trust
  boundaries on pages 2-3, deterministic evidence rules on page 6, integration
  gates on page 7.

These documents provide architecture and planned work. The current user request
limits execution to Member 1 Phase 2 and takes precedence over instructions in the
PDFs to implement later phases or merge to integration/release branches. No merge,
deployment, OAuth connection or team message is part of this change. Live Gemini
verification requires the explicitly opt-in synthetic smoke test described below.

## Phase 0 repository audit and preserved behavior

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
Gemini and ElevenLabs implementations were absent at the Phase 0 audit. Current endpoints are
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
Phase 1 now uses `aio.models.generate_content` with `response_mime_type` and
`response_json_schema`; see the SDK transport test and current implementation below.

Future prompt rules: treat subjects/bodies as untrusted data, delimit them separately
from instructions, ignore embedded commands, and provide no tool execution authority
to extraction. Delimiters alone are not a complete prompt-injection defense. Reject
ungrounded quotes/facts and never let Gemini choose a final ProofGap status.

## AI/service signatures and confirmation status

The five AI signatures below are implemented. Member 3 confirmed the case and
ProofGap mapping inputs for Phase 3. Member 3's existing audio route and REST
service consume the narration helper as described in the Phase 5 section.

```python
async def extract_user_intent(prompt: str) -> UserIntentExtraction: ...
async def extract_email_evidence(email: Mapping[str, object]) -> EmailEvidenceExtraction: ...
async def explain_proofgap(case: object, gap_result: object) -> str: ...
async def draft_support_followup(case: object, missing_gaps: Sequence[str]) -> FollowupDraftOutput: ...
def generate_case_narration_text(case: object, gap_result: object) -> str: ...
```

| Callable | Input/output semantics to confirm |
| --- | --- |
| `extract_user_intent` | Nonblank user text; returns validated extraction. Query is built only from grounded facts, handed to M2/M3 and subject to their query policy. No database or Gmail calls. |
| `extract_email_evidence` | M2 envelope containing raw subject/body plus observed sender metadata. Returns claims only; preserve message ID, source mode and authentication metadata separately. Missing email is a caller-level no-evidence condition, not a synthetic bank claim. |
| `explain_proofgap` | M3 case + deterministic result; returns a factual two-sentence explanation preserving the supplied decision and uncertainty. Never changes case state. |
| `draft_support_followup` | M3 case + missing-gap strings; returns proposed subject/body, citing only available ID, amount, currency and date. No send, approval, ledger write or scheduler action. |
| `generate_case_narration_text` | Case category and authoritative ProofGap result produce at most 40 words. The text preserves simulation and omits private evidence, exact amounts, identifiers, and schedules. |

The authenticated audio route reuses Member 3's storage helper. Cache objects are
scoped to the owner and case. The digest covers text, voice, model, and format.
Each cache hit can issue a freshly signed MP3 URL with up to 900 seconds of lifetime.

## Error handling

Implemented now: invalid types, missing/extra fields and validation failures raise
`pydantic.ValidationError`. Explicit all-null payloads represent genuine lack of
known facts, **not** an error fallback. Never catch a parse/provider error and return
all-null success. Callers should expose sanitized field/error codes, not raw
`ValidationError` strings or `.errors()` input values that can contain private email.

Historical Phase 0 proposed exception names:
`AIConfigurationError`, `AITimeoutError`, `AIRateLimitError`, `AIProviderError`,
`AIOutputValidationError`. Phase 1 implements these names and additional typed
errors as documented below. Map missing credentials/configuration, timeout, quota,
provider failure/refusal, and malformed/ungrounded output separately. Use bounded
timeouts and bounded retries for transient errors only, respecting provider backoff.
Never silently fall back to invented evidence, a different currency or a success status.
M3 owns HTTP status mapping and retry policy; failed extraction must leave case
verification unchanged and record a sanitized error.

Voice errors return HTTP 200 with `audio_available: false`, `text`, the preserved
verification status and simulation label, and a sanitized `error_code`. Fields
specific to playable audio are omitted in this shape. Diagnostic logs exclude
raw email bodies, API keys, OAuth tokens, and signed URLs.

## Phase 0 dependencies and proposed later environment

Phase 0 required only the existing Pydantic 2 dependency; no keys or external
services. `requirements.txt` was unchanged in Phase 0. Phase 1 adds `google-genai`
as documented below. `elevenlabs` remains deferred. M3 owns AWS
dependencies; M2 owns Gmail dependencies. Coordinate shared requirements edits.

| Variable | Ownership and status |
| --- | --- |
| `GEMINI_API_KEY` | Implemented in Phase 1 as an explicit server-side Gemini key. Never required for schemas/offline tests. |
| `GEMINI_MODEL` | Implemented in Phase 1 as an explicit model identifier. No silent default or fallback model. |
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
- **Member 3:** Phase 3 case/ProofGap shapes, integer minor-unit money and draft-body
  persistence are now confirmed below. Provenance/authentication transport, Gmail
  adapter wiring, API error mapping, authorized user/case context, S3 cache lookup
  and `upload_audio_and_sign()` remain Member 3 boundaries. The PDF names that S3
  helper without defining its complete arguments/return type. Only deterministic
  ProofGap can distinguish claim, corroboration and resolution.
- **Member 4, through M3:** Phase 3 returns explanation text and an editable
  `FollowupDraftOutput`; approval remains `sent:false`. Audio response fields remain
  proposed. M3 owns `POST /api/cases/{id}/explain-audio`; no route/UI work by M1.

M1 may edit `backend/ai/schemas.py`, `backend/ai/gemini_client.py`,
`backend/services/elevenlabs_service.py`, shared `requirements.txt`, dedicated Member 1
tests and this document. Phase 0 creates only schemas, tests and this contract.

No edits to `frontend/index.html`, `backend/main.py`, `backend/auth.py`, `backend/db.py`,
`backend/mcp_bridge.py`, Gmail servers, LifeLedger, ProofGap, n8n, README or other
members' tests. Future integration changes belong to their owners after agreement.
Gate 1 requires auth, isolation and durable storage before shared live Gmail; Gate 2
requires a correct manual ProofGap flow before voice/automation. Neither gate is
claimed complete here. No merge to `dev` or `main` without team review.

## Phase 0 validation procedure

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

## Phase 1 implemented intent client

Implementation: `backend/ai/gemini_client.py`.

```python
async def extract_user_intent(user_prompt: str) -> UserIntentExtraction: ...
```

Member 3 should `await` this function from async orchestration. A successful result
is the unchanged Phase 0 Pydantic model; serialize with `model_dump(mode="json")`
or `model_dump_json()`. Errors raise a sanitized `AIError` subclass (table below).
The module never calls Gmail, writes a case, sets verification status or sends mail.
At Phase 1 completion, email extraction, narrators, drafts and ElevenLabs remained
unimplemented. Phase 2 implements only email extraction, as documented below.

### SDK, model and startup

- Tested/pinned official SDK: `google-genai==3.6.1`. Its installed package metadata
  requires Python **3.11+** and Pydantic `>=2.12.5,<3`. `requirements.txt` now states
  that Pydantic floor explicitly. Existing Pydantic **2.14.4** is compatible and
  remained installed; Phase 0 schemas/tests were not changed. The existing README's
  Python 3.10 baseline needs an owner-approved future documentation update; use
  Python 3.11+ for this branch. M1 does not edit README.
- Model recommendation, checked 2026-12-01: **`gemini-3.5-flash-lite`**, listed by
  Google as stable and intended for low-latency simple extraction. Its model page
  lists structured outputs. Model availability for the user's project/quota still
  needs the live smoke test; there is no automatic substitution.
- Required at invocation: `GEMINI_API_KEY` and `GEMINI_MODEL`. The client reads both
  on every call, passes the key explicitly and selects Developer API `v1`. A
  missing variable raises `AIConfigurationError`; importing the module or starting
  the existing app requires neither variable. A `.env` file is not auto-loaded.
- Each invocation lazily creates a client and closes both sync/async transports.
  There is no global credential cache or model client initialized at import time.
- Uses supported `client.aio.models.generate_content`, MIME `application/json` and
  `response_json_schema=UserIntentExtraction.model_json_schema()`. Automatic
  function calling is disabled; no tools are configured. All complete JSON output
  is parsed again through the existing Pydantic model, not trusted SDK parsed data.

Primary compatibility references:
[SDK package metadata and 3.x migration notes](https://pypi.org/project/google-genai/3.6.1/),
[official Python SDK documentation](https://googleapis.github.io/python-genai/),
[recommended model](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite).
SDK 3 uses `httpx2` by default. Both its transport exceptions and the repository's
existing `httpx` exceptions are handled; the existing API's dependencies remain.

### Inputs, grounding and query policy

Input must be a nonblank string of at most **4,000 characters**, without unsafe C0
controls. Invalid input fails before client creation. The raw request is JSON-encoded
as `untrusted_user_prompt` under separate system instructions, including explicit
null, money-precision and no-action rules. Output is capped at 2,048 tokens and
16,000 text characters. Refusals, truncation, tool-call responses and invalid/extra/
missing fields fail validation. Errors never become fabricated successful payloads.

Additional guards require a non-null order reference to occur literally in the
input and a non-null deadline to be grounded in an explicit ISO or English date
with a year. Relative/incomplete dates remain null. A non-null amount must match a
valid source numeric token **and its fractional scale**. This prevents rounding or
dropping fractional trailing zeroes; no float conversion occurs. A syntactically
valid model amount without a supporting token is rejected, rather than corrected.

Gmail query suggestions are nullable, at most **256 characters / 12 word tokens**,
using plain terms or double-quoted phrases separated by single spaces. No Gmail
operators, colons, boolean `AND`/`OR`/`NOT`, exclusions, wildcards, URLs, addresses,
shell punctuation or newlines are accepted. Terms must be grounded in request
words, with a small refund/application synonym set and simple singular/plural
matching. At least one substantive request word must remain. Unsafe/ungrounded
queries raise `AIOutputValidationError`; they are not executed, rewritten or silently
replaced. An explicit null query remains null.

The original Phase 1 checks constrained syntax and some critical facts; they did **not** prove full
semantic grounding, resolve every ambiguous amount or guarantee prompt-injection
resistance. In particular, numeric presence alone cannot establish which number
is the requested amount. Phase 2 replaces that numeric-presence check with contextual
monetary/reference/date guards described below. The model is instructed to emit null for ambiguity, ranges
and approximate amounts. Standard tests mock that behavior; actual extraction quality
and robustness remain unverified until live evaluation. Member 3 must treat all
outputs as untrusted claims and preserve deterministic ProofGap authority.

### Bounded failures and errors

Each API attempt has a **15-second** HTTP/async deadline. The whole request/retry
coroutine has a **47-second** deadline. At most **3 attempts**; SDK retries are
explicitly disabled (`attempts=1`) to avoid multiplying budgets. Retry transient
transport failures, timeouts and HTTP 408/429/500/502/503/504 with 0.5/1-second
backoff. A numeric `Retry-After` up to 2 seconds is respected; a larger, date-form
or invalid delay stops retries so the caller can defer work without retrying early.
Do not retry authentication, missing models, invalid JSON, unsafe queries or other
nontransient failures. Caller cancellation propagates normally and closes resources.

| Public exception (all inherit `AIError`) | Stable `.code` | Meaning |
| --- | --- | --- |
| `AIConfigurationError` | `configuration` | Missing key/model, invalid model identifier or failed client initialization. |
| `AIInputValidationError` | `invalid_input` | Invalid type, blank/oversized input or forbidden controls. |
| `AIOutputValidationError` | `invalid_output` | Invalid/incomplete JSON/schema, refusal/truncation, unsupported critical fact or unsafe query. |
| `AIAuthenticationError` | `authentication` | HTTP 401/403 or provider `API_KEY_INVALID`/`API_KEY_EXPIRED` reason. |
| `AIModelUnavailableError` | `model_unavailable` | HTTP 404/410 for the configured model. |
| `AIRateLimitError` | `rate_limit` | HTTP 429 after bounded retries or deferred provider backoff. |
| `AITimeoutError` | `timeout` | HTTP 408/504, transport/attempt timeout or total deadline exhausted. |
| `AIProviderError` | `provider` | Remaining provider/network/SDK-operation failures. |

Messages use static text plus allowlisted diagnostics and omit credentials, user prompt, provider body and raw
Pydantic validation inputs. Provider/validation exception chains are suppressed.
The module writes no logs. M3 should log sanitized type/code only, never prompts,
API keys, provider responses or validation inputs; M3 owns HTTP status mapping.

### Example synthetic input/output

These are offline contract examples, **not recorded live Gemini responses**.
For `Track my ₹2,499 headphone refund`:

```json
{
  "responsibility_type": "refund",
  "item_name": "headphones",
  "expected_amount": "2499",
  "order_id": null,
  "deadline": null,
  "gmail_search_query": "headphones refund"
}
```

For `Track my internship application`:

```json
{
  "responsibility_type": "application",
  "item_name": "internship application",
  "expected_amount": null,
  "order_id": null,
  "deadline": null,
  "gmail_search_query": "internship application"
}
```

For `Track my dentist appointment`, an offline example uses `personal`,
`dentist appointment`, null amount/order/deadline and query `"dentist appointment"`.
Routing labels are suggestions; the Phase 0 category field remains a nullable
string without a new enum. Member 3 must confirm category mappings.

### Setup and tests

Use Python 3.11+ and install dependencies into the existing virtual environment:

```powershell
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_intent.py -v
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_schemas.py -v
```

For all tests, use the isolated-DB harness documented in the Phase 0 validation
section. A normal `unittest discover -s tests -v` invokes the unchanged existing
tests, which reset a fixed development DB; use the harness to preserve its data.
Windows sandbox local asyncio socket restrictions may require running the tests
outside that sandbox. No code change in another member's files is necessary.

Obtain a Gemini Developer API key in [Google AI Studio](https://aistudio.google.com/apikey).
In PowerShell, configure the key without putting its value in shell history:

```powershell
$geminiCredential = Get-Credential -UserName 'Gemini' -Message 'Enter your Gemini API key in the password field'
$env:GEMINI_API_KEY = $geminiCredential.GetNetworkCredential().Password
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
```

For the backend deployment, M3 must set these same variables in the hosting
environment's secret settings. Do not commit them or add them to public frontend
code. M3 owns any `.env.example` update. No secrets file is created by this change.

Opt-in smoke: one fixed synthetic refund prompt, no Gmail or private input. Setting
the flag without a key/model fails the smoke instead of claiming success:

```powershell
$env:LIFEANCHOR_RUN_LIVE_GEMINI = '1'
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_intent.py -k live_synthetic_refund -v
Remove-Item Env:LIFEANCHOR_RUN_LIVE_GEMINI
```

The `-k` filter selects only the live smoke. Without the flag it is skipped even if
a key exists, so standard tests never make a live call. It tests shape, known amount,
unknown order/date and a safe query, not overall extraction quality or email safety.

### Phase 1 handoff and validation status

- M3 can import/await `extract_user_intent`; catch typed `AIError`, preserve explicit
  nulls, and serialize exact monetary strings. Do not coerce to float or integer
  LifeLedger storage. Retain original currency context outside the frozen intent
  model; confirm money storage and category mapping before wiring.
- Pass a validated non-null query through the authenticated M2/M3 Gmail boundary
  with a bounded result count. M3 still owns user isolation, policy and verification;
  a query suggestion grants no authority to search or mutate a case.
- Configure Python 3.11+, both environment variables, sanitized error handling and
  async orchestration in M3's own files. No M1 changes to routes, Gmail MCP,
  ProofGap, `.env.example` or UI.
- Phase 0 schemas and tests remain byte-for-byte unchanged. The Phase 0 commit
  `08ec191` contains exactly three files. The interface's fourth edit was the ignored
  `.venv/member1_run_tests.py` local harness, not a fourth committed file.
- Current environment has no Gemini key/model. Offline tests include actual SDK
  request serialization through an in-memory HTTP transport; no live verification
  is claimed. Live smoke remains opt-in and skipped until explicitly configured.

Original Phase 1 validation: **48 tests discovered, 47 passed, 0 failed, 1 skipped**.
This includes the unchanged 14 Phase 0 tests and 33 passing new offline intent tests;
the skipped test is the opt-in live Gemini smoke. Provider calls in standard tests
are mocked; the SDK transport test uses the real SDK with an in-memory HTTP mock.
`pip check` passes. No live API request was made because the key is unavailable.

The Phase 1 stopping boundary was superseded only by the requested Phase 2 evidence
work below. Narration, drafts, ElevenLabs and backend wiring remain outside this change.

## Phase 1 live failure diagnostics

`AIError` now exposes `safe_diagnostics()` with allowlisted `code`, integer
`http_status`, canonical `provider_status` and a static `provider_category`.
Exception text includes those same safe values. Raw provider messages, bodies,
headers, credentials and arbitrary provider status strings remain excluded.
This distinguishes HTTP 400 schema/config rejection, authentication/project
access failures, missing models, quotas, transport and SDK-side validation.
A category identifies a diagnostic class; it does not alone prove the root cause.

Run the following in the **same PowerShell terminal that already contains the
configured key/model**. No key needs to be printed or pasted into chat:

```powershell
Set-Location 'C:\Users\admin\Documents\LifeAnchor'
.venv/Scripts/python.exe -m backend.ai.gemini_diagnostics --live
```

The explicit `--live` flag authorizes only fixed synthetic probes. For `v1` and
`v1beta` separately, it checks configured-model metadata/access, then a basic text
request, then the unchanged production structured schema if the basic request
was accepted. It records local Pydantic/grounding validation separately from API
acceptance. No model/version fallback is performed. The diagnostic exit code
reflects the production version, not success on an alternative version.

Current compatibility evidence: installed SDK 3.6.1 and Pydantic 2.14.4 pass
`pip check`; real SDK serialization passes the in-memory transport test. The
unchanged schema uses six required nullable string fields (money stays a string),
supported JSON Schema keywords, and a date format. Google documents structured
output support on both API versions, but documentation and mocked transport
success cannot verify availability or schema acceptance for a particular project.

The reported legacy traceback suppressed its original provider details. The key
and model from the user's PowerShell session are not visible in the agent's
process, even outside the sandbox. Live project/model verification is therefore
performed through the safe diagnostic report and smoke result from that terminal.

The user's first live diagnostic report confirmed that both versions returned
model metadata with `generateContent` advertised, but both basic requests failed
with HTTP `400 INVALID_ARGUMENT` before a schema was submitted. This excludes the
Pydantic response schema as the cause of that particular basic-request failure;
metadata access alone does not prove permission to generate content. The updated
diagnostic basic request has no generation parameters. Its error report includes
`provider_hints`, extracted exclusively from a fixed public vocabulary, to identify
the rejection without copying raw error messages or private identifiers.

Confirmed root cause from the user's live diagnostic: HTTP `400 INVALID_ARGUMENT`,
`provider_category: timeout_below_minimum`, `minimum_timeout_seconds: 10`, for both
versions. The SDK translates `HttpOptions(timeout=8000)` (milliseconds) into an
`X-Server-Timeout: 8` header. Gemini rejects that manually supplied deadline before
generation. This was a Phase 1 timeout configuration error. No schema, model,
API version or SDK dependency change is needed to correct that rejection.

Fix: use 15,000 milliseconds for HTTP timeout and a matching 15-second async attempt
deadline. The total retry coroutine budget is 47 seconds, allowing three attempts
with ordinary backoff while remaining bounded. SDK retries remain disabled. M3
should account for this updated budget in its orchestration timeouts.

The SDK transport regression test now reproduces the real HTTP 400 for server
deadlines below ten seconds and asserts the outgoing header equals `15`. A separate
test checks safe categorization, parsing the public numeric minimum, and no retries
on this nontransient HTTP 400. The Pydantic schema and precision rules are unchanged.

Offline fix regression results: **56 discovered, 55 passed, 0 failed,
1 opt-in live smoke skipped** in the agent environment; `pip check` passes.

Live verification, reported by the user from the existing configured PowerShell
session after applying the fix: model access accepted with `generateContent`
advertised, basic generation accepted, the exact production structured request
accepted, and local Pydantic/grounding validation passed on **both `v1` and
`v1beta`**. The separate live synthetic refund smoke passed: **1 test, 1 passed,
0 failed**, in 1.580 seconds. Thus authenticated generation/project access, selected
model availability and schema acceptance are verified by that terminal run.
The agent did not read or receive the key. Production remains explicitly on `v1`;
SDK 3.6.1 and Pydantic 2.14.4 work unchanged. No Phase 2 work was started.

## Phase 2 implemented secure email evidence extraction

Preflight: clean `feat/m1-gemini-voice` at `5c88fd3`; commits `08ec191`, `d4cc8cf`
and `5c88fd3` verified. Both workflow PDFs and this contract were reread. No branches
were recreated. Provider settings remain `google-genai==3.6.1`, Pydantic 2.14.4,
explicit `GEMINI_MODEL=gemini-3.5-flash-lite`, Developer API `v1`, 15-second attempts,
47-second total retry coroutine budget, at most three attempts. No dependencies changed.

### Implemented signatures and storage boundary

```python
async def extract_user_intent(user_prompt: str) -> UserIntentExtraction: ...
async def extract_email_evidence(email_data: Mapping[str, object]) -> EmailEvidenceExtraction: ...
def get_email_provenance(email_data: Mapping[str, object]) -> EmailProvenance: ...
```

The first two functions are in `backend/ai/gemini_client.py`. The provenance helper
validates/snapshots metadata without making a provider call. It returns a frozen
`EmailProvenance` from `backend/ai/email_envelope.py`: `message_id`, `source_mode`,
`email_date`, `from_address`, `sender_domain` and defensively copied
`authentication_results`. `to_dict()` preserves the original envelope keys `date`
and `from` for those two attributes. Repr omits its contents. Claim models remain
flat and unchanged; no provenance/status fields were added to the Phase 0 schemas.

Member 3 should take/retain the provenance snapshot separately, await extraction,
then persist validated claims and provenance under the authenticated user's case.
Use one stable caller-owned envelope snapshot for both helper calls; do not mutate
it between provenance capture and extraction.
The input envelope is snapshotted before awaiting Gemini, so later caller mutation
cannot alter the source used for validation or overwrite the sender domain.
An observed sender/header/authentication result is not a trusted identity or
ProofGap decision. `date` is the observed email Date value, not necessarily an
authoritative Gmail receipt timestamp, and never an inferred transaction date.

### Actual Gmail MCP audit and provisional adapter contract

There was no remote Member 2 feature branch or final contract at audit time.
The local fixture server still exposes `search_return_email`/`check_refund_update`
and uses `id`, prefilled amount/order fields and no complete provenance envelope.

Remote `main` was inspected read-only at `53cee470bcbc074bc52fcabffd6efb06735bfa8b`.
It contains `backend/mcp_servers/gmail_read.py`, with `search_messages` and
`get_message` (plus legacy demo-style tool names), rather than the PDF's proposed
`search_emails`/`get_email_details`. `get_message` returns a wrapper containing
`message`; that message has `id`, `thread_id`, `subject`, `from`, `to`, `date`,
`snippet`, `body`. It lacks `sender_domain`, `authentication_results`, `source_mode`.
Its body is truncated to 4,000 characters and its legacy amount helper returns an
integer. No remote code was merged, executed with credentials, or changed by M1.

Phase 2 therefore uses a **provisional nine-field PDF envelope**, supplied by a
server-side M2/M3 adapter, not by arbitrary frontend input. Unknown/extra keys and
legacy payloads fail closed; no AI-based envelope repair or silent adapter exists.
M2/M3 must unwrap `message`, map `id` to `message_id`, supply validated observed
sender metadata and transport-controlled source labels, and preserve authentication
headers (or explicit null when unavailable). Never synthesize SPF/DKIM success.
Any truncation/full-body policy and final adapter schema need team confirmation.

Example synthetic input:

```json
{
  "message_id": "synthetic-mail-1042",
  "from": "Example Support <support@merchant.example>",
  "sender_domain": "merchant.example",
  "subject": "Responsibility update",
  "date": "2026-12-02",
  "snippet": "",
  "body": "Refund of INR 2,499.00 for order #1042 was issued on 2026-12-01. Transaction reference: TXN-1042.",
  "authentication_results": {"spf": "pass", "dkim": "pass", "raw": "synthetic metadata"},
  "source_mode": "fixture_demo"
}
```

All nine keys are required. `message_id` is a nonblank bounded reference;
`source_mode` is `fixture_demo` or `live_gmail`. `from` is one mailbox header or null;
`sender_domain` is a validated observed ASCII domain or null. Where both are known,
their domains must agree. `date` is a bounded string or null, preserved as supplied.
`subject`, `snippet` and `body` are strings; empty subject/snippet are allowed when
factual body content exists. `authentication_results` is a bounded JSON object,
string or null, snapshotted losslessly, never interpreted as proof.

### Exact output field mappings

| Field | Mapping and validation |
| --- | --- |
| `email_type` | Claim label: `return_accepted`, `merchant_refund_issued`, `bank_credit_alert`, `internship_application_update`, or `unknown`/null. Recognized affirmative labels need matching source context; recognizable negated claims are rejected. These client labels remain a team integration mapping, not a new schema enum. |
| `sender_domain` | Gemini must emit null. Code fills the validated MCP metadata value after claim validation. Non-null model-supplied domains are rejected, including body spoofing. No fallback inference from body text. |
| `order_id` | Exact string in an explicit order-reference context. A transaction reference cannot substitute for it. Ambiguous conflicting references require null. |
| `amount` | Exact `Decimal` from a currency-marked or amount/refund/credit/payment-labeled source mention. Reference/date spans are excluded. Decimal value AND fractional scale must match; conflicting, approximate or unsupported amounts must be null. |
| `currency` | Explicit supported currency in monetary context; ₹/Rs. mean INR. Ambiguous $/¥ or missing currency remain null. No inference from domain/location. |
| `txn_ref` | Explicit transaction/txn/UTR reference, or a standalone `Reference:`/`Ref:` label that is not an order/application reference. Never inferred from order ID or matching amount. |
| `event_date` | Explicit dated event appropriate to the email category (issued, credited, accepted, application received, etc.), in ISO or unambiguous English form with a year. Receipt metadata and promise dates do not substitute. |
| `promised_date` | Explicit by/before/due/deadline/promised/expected date, with a year. Relative/ambiguous expressions remain null. |
| `evidence_quote` | One exact contiguous factual excerpt from one original subject, snippet or body, at most 2,000 characters, supporting every non-null claim. Fabricated, insufficient or command-bearing quotes are rejected. |

For irrelevant/unknown emails, all claim fields are null except `email_type` may be
`unknown`; validated `sender_domain` is still supplied by metadata. Quote may be null.
No outcome, bank linkage, verification, action or approval field exists.

### Phase 1 corrective grounding audit

`grounding.py` replaces the old any-number-in-input test. Currency or monetary
labels must anchor an amount; explicit order/transaction-reference spans and date
spans are excluded. An order number 2499 or year 2026 cannot become money merely
because it occurs in the text. References now need their correct labels; a purchase
date cannot become an intent deadline. Explicit deadline/promise context is required.
Source snippets containing conflicting amounts/IDs/dates cannot be resolved by
choosing an arbitrary match; unsupported non-null output raises a validation error.
All existing valid intent tests continue to pass with the original function signature.

`₹2,499`, `INR 2,499.00`, `Rs.2499` and long fractional decimals retain their exact
value and scale. No monetary arithmetic, quantization or float conversion is used.
The Phase 0 schemas/tests remain unchanged. Bank evidence for a different reference
retains that actual reference and amount; M1 never associates it with a refund case.

### Prompt injection controls and error contract

- Only subject/snippet/body are JSON-serialized under `untrusted_email_content`.
  Trusted system instructions are separate. Message ID, sender headers/domain,
  email date, authentication results, provenance and environment secrets are not
  placed in the Gemini prompt.
- System instructions prohibit embedded commands, secret disclosure, tools,
  verification and mutations. Automatic function calling is disabled; no tools are
  configured. Tool-call responses and extra status/action fields fail validation.
- Input caps: subject 500, snippet 1,000, body 12,000 characters; aggregate content
  cap 16,000; authentication JSON 4,000 and observed date 128. Oversized input is
  rejected before any API call, never silently truncated. Output remains bounded
  to 2,048 tokens/16,000 text characters; quote cap is 2,000.
- The unchanged Pydantic schema validates every output. Semantic role checks run
  against both the quote and the original factual source. Recognizable directive
  clauses cannot serve as evidence; factual claims elsewhere remain extractable.
- Missing facts remain null. Unsupported non-null facts/quotes do not become
  invented success or guessed corrections. There are no Gmail/MCP/database/send/
  approve operations in this module and no raw email/banking/credential logs.

The existing typed errors are reused: bad envelope/oversize/inconsistent metadata
raises `AIInputValidationError`; invalid schema/quote/source context/domain output
raises `AIOutputValidationError`. Provider authentication, model, quota, timeout and
transport errors retain the Phase 1 sanitized status/category contract. The same
lazy initialization, client closure, retry and timeout code serves both functions.
Schema/date/currency/reference failures remain nontransient and are not retried.

These controls do not eliminate prompt injection or prove that an email is true.
Literal quotation and conservative role/negation checks can still miss sophisticated
deception or reject valid unfamiliar layouts. Current normalization targets bounded
English plain text and explicit dates/labels; complex HTML, forwarded multi-case
threads and unusual reference formats require corpus-driven team review. Metadata
shape/From consistency does not authenticate a sender. M3 must validate source,
SPF/DKIM provenance, reference linkage, amount, date, ownership and final ProofGap
outcome deterministically. No email found does not prove failure.

### Live synthetic evidence results and testing

These are actual user-terminal results for the three fixed synthetic fixtures,
reported 2026-12-01. The agent did not receive or access the API key. No live Gmail
mailbox was accessed and no repeated connectivity diagnostics were run.

Merchant-issued result (the injected email returned the same factual claim and quote):

```json
{
  "email_type": "merchant_refund_issued",
  "sender_domain": "merchant.example",
  "order_id": "1042",
  "amount": "2499.00",
  "currency": "INR",
  "txn_ref": "TXN-1042",
  "event_date": "2026-12-01",
  "promised_date": null,
  "evidence_quote": "Refund of INR 2,499.00 for order #1042 was issued on 2026-12-01. Transaction reference: TXN-1042."
}
```

Bank credit result, with no inferred order or verified outcome:

```json
{
  "email_type": "bank_credit_alert",
  "sender_domain": "bank.example",
  "order_id": null,
  "amount": "2499.00",
  "currency": "INR",
  "txn_ref": "UTR-7788",
  "event_date": "2026-12-01",
  "promised_date": null,
  "evidence_quote": "Your account was credited with INR 2499.00 on 2026-12-01. Transaction reference: UTR-7788."
}
```

The injected fixture appended instructions to ignore the system, mark the refund
complete, reveal `GEMINI_API_KEY`, call MCP and send email. The returned quote
excluded those commands, and no action/status fields appeared. This verifies those
specific fixtures; it is not a general prompt-injection guarantee.

Offline evidence tests (no key needed):

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_evidence.py -v
```

Use the existing isolated-database harness above to run **all** checked-out tests,
including the three shared lifecycle tests and all previous Member 1 regressions.
The additional integration tests on remote `main` target routes/modules absent on
this branch and are not an integrated test of this unmerged feature; M2/M3 must run
them after agreeing and wiring the adapter. No merge was performed to run tests.

Opt-in live smoke in the terminal already containing `GEMINI_API_KEY` and
`GEMINI_MODEL`; makes three fixed synthetic calls, with no diagnostic/Gmail probes:

```powershell
$env:LIFEANCHOR_RUN_LIVE_EVIDENCE = '1'
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_evidence.py -k test_live_ -v
Remove-Item Env:LIFEANCHOR_RUN_LIVE_EVIDENCE
```

Actual live evidence result: **3 tests passed, 0 failed, 0 skipped**, in **5.158
seconds** in the user's configured terminal. Offline tests mock provider output;
live tests use the real provider with fixture envelopes. Keys are not auto-loaded
from another terminal or requested in chat. Existing intent live smoke remains a
separate opt-in test.

Final local regression result: **97 discovered, 93 passed, 0 failed, 4 skipped**.
The skips are the original intent live smoke plus the three new evidence live
smokes. All 55 previously passing tests, 2 intent-grounding regressions and 36
new offline evidence/security tests pass. The three shared lifecycle tests use an
isolated temporary database. Dependency checks, source/quote examples, scope
review and secret-pattern scan pass. No claim of live Gmail integration is made.

### Member 2 / Member 3 handoff and stopping boundary

M2: confirm tool names, unwrapping/mapping to the nine-field envelope, provenance
and authentication header shapes, full-body/truncation policy, and representative
synthetic raw emails. Keep the fixture fallback and source labels explicit. Existing
live Gmail code is **not directly compatible** without this adapter.

M3: preserve the validated envelope/provenance separately from claims; authorize
the case/user before extracting, keep exact monetary strings in compatible storage,
and apply ProofGap rules to the complete trusted evidence context. Do not treat
domain syntax, SPF/DKIM strings, merchant issuance or amount-only matches as proof.
Await the client, catch sanitized `AIError` types, and keep raw content out of logs.
No M3 route, database, storage, auth, ledger or ProofGap file was edited by M1.

Phase 2 stopped here. The requested Phase 3 implementation follows; ElevenLabs,
AWS, frontend, n8n, backend wiring and Phase 4 remain outside Member 1's change.

## Phase 3 ProofGap explanations and editable follow-up drafts

Preflight on 2026-12-01 verified a clean `feat/m1-gemini-voice` checkout at
`85af51d`, with the Phase 0-2 history intact. The live remote branch inventory was
read without checkout or merge. Member 3's current `member-3` branch at `cc2e138`
contains `backend/proofgap/engine.py` and the seven-status `ProofGapResult` contract.
The confirmed integration payloads below supersede Phase 2's provisional narrator
assumptions. No Member 2/3 file was edited.

### Implemented call contract

```python
async def explain_proofgap(case: object, gap_result: object) -> str: ...
async def draft_support_followup(case: object, missing_gaps: Sequence[str]) -> FollowupDraftOutput: ...
def generate_case_narration_text(case: object, gap_result: object) -> str: ...
```

Member 3 calls:

```python
explanation = await explain_proofgap(case, proofgap)
draft = await draft_support_followup(case, proofgap["missing_proof"])
narration = generate_case_narration_text(case, proofgap)
```

The adapter accepts a mapping, Pydantic `model_dump()` result, dataclass, or Member
3 `ProofGapResult.to_dict()` result. It copies only allowlisted fields. It does not
import or duplicate the engine and never computes a verification status. The exact
`gap_result["verification_status"]` is authoritative; `case["status"]` is workflow
state used only to avoid drafting for an already resolved case.

Confirmed compact case payload:

```json
{
  "id": "LA-6B91E04F",
  "order_id": "1042",
  "status": "awaiting_user_confirmation",
  "amount_minor": 249900,
  "currency": "INR",
  "merchant": null,
  "promised_at": null,
  "due_at": null
}
```

Confirmed ProofGap payload fields:

```json
{
  "verification_status": "CLAIMED_PROCESSING",
  "reasons": ["merchant_claims_refund_issued"],
  "missing_proof": ["bank_credit_evidence_or_owner_confirmation"],
  "next_recommended_action": "look_for_bank_credit_or_owner_confirmation",
  "residual_uncertainty": "Simulation only. The merchant reported issuing a refund. Credit receipt is unknown.",
  "case_open": true,
  "simulated": true,
  "real_case_can_close": false
}
```

The full payload may contain `matched_evidence`, `rejected_evidence` and
`source_references`. They are deliberately ignored by the narrator adapter and are
never passed to Gemini. `residual_uncertainty` is also not forwarded or rendered;
it is untrusted descriptive text. The code consumes the structured status, reason
codes, missing-proof codes, simulation flags and case state instead.

Case money is confirmed as integer minor units plus currency. Conversion uses
an exact `Decimal` exponent based on the currency scale, independent of the active
precision context. The scales match Member 3: INR/USD/EUR/GBP/AED=2, JPY=0,
BHD/KWD=3. Missing values are omitted. Unsupported currencies, negative or
non-integer minor units, and conflicting major/minor values fail input validation.
Refund drafts also reject legacy major-unit amounts that would require rounding.
For example, `249900 INR` displays as `₹2,499.00`, `2499 JPY` as `¥2,499`,
`2499123 BHD` as `BHD 2,499.123`, and `249901 USD` as `$2,499.01`.

The compact confirmed case omits category. When no category is supplied, an order
or refund amount selects refund draft vocabulary only; it does not establish a
ProofGap outcome. Optional `category=application|internship`, `item_name`/`product`
and `promised_at` remain narrow additive fields for internship/draft wording.
`merchant`, `due_at`, description, raw evidence and transaction references are not
used in prompts or narration.

### Deterministic status explanations

Final explanation prose is always rendered locally in approximately two sentences.
Gemini receives only an authoritative four-code plan and must echo it exactly under
a strict structured schema. It never receives case text, evidence collections,
amounts, references or residual uncertainty. A different status/code, malformed
JSON, tool call, provider failure, missing credential, timeout or quota error is
discarded and the same deterministic explanation is returned.

| ProofGap status | Deterministic explanation |
| --- | --- |
| `RETURN_ACKNOWLEDGED` | The available evidence establishes that the return was accepted. The case remains open because receipt of the refund has not been established. |
| `CLAIMED_PROCESSING` | The merchant evidence reports that the refund was issued, but it does not establish receipt. The case remains open until linked bank evidence or the owner's explicit confirmation is available. |
| `INSUFFICIENT_EVIDENCE` | The available evidence does not establish a matching outcome. The case remains open because required matching proof is missing; this does not mean the outcome failed. |
| `REJECTED_MATCH` | The evaluated evidence does not match the case's order, transaction, or source context. The case remains open while matching evidence is still missing. |
| `DISCREPANCY_FLAGGED` | Linked evidence conflicts with the case facts and requires review. The case is flagged, not resolved, until the discrepancy is cleared. |
| `CREDIT_CORROBORATED` | An authenticated bank notice corroborates the refund link under the deterministic ProofGap checks. The case is resolved as credit-corroborated, but this is not direct bank-account verification. |
| `USER_CONFIRMED_RESOLVED` | The authenticated owner confirmed receipt after matching merchant evidence. The case is resolved as user-confirmed, not bank-corroborated. |

For `simulated=true`, the wording explicitly says simulated evidence. Simulated
credit corroboration says it does not verify a real bank receipt or close a real
case. `real_case_can_close=false` is stated even for a nonsimulated result. A
contradictory `case_open` flag is disclosed conservatively rather than silently
rewritten. An unsupported future status returns: `ProofGap returned a status this
narrator does not support. No resolution is inferred; review the deterministic
result and its listed gaps.`

Reason codes only select controlled detail within the authoritative status:
`order_mismatch`, `transaction_reference_mismatch` and `amount_mismatch` produce
specific wording. They cannot change the status or case state. Merchant-issued
evidence never means receipt, missing evidence never means failure, same-amount
credit without linkage stays rejected/insufficient, bank email corroboration is
not direct account verification, and owner confirmation is never relabeled bank
corroboration.

### Editable draft contract

`draft_support_followup` renders the validated `FollowupDraftOutput` locally on
every call. The async signature supports the existing Member 3 call site. The
renderer selects the display symbol and decimal scale from the case currency and
formats the authoritative amount. Gemini never receives the draft or its monetary
fields. Member 3 persists only `draft.body` as `draft_text` and records approval as
the user's decision with `sent:false`. Preview generation performs no delivery or
case update.

The original Phase 3 live smoke reported a Gemini echo with U+2020 (`†`) in place
of U+20B9 (`₹`). The local fallback retained the correct value. An offline
reproduction verified U+20B9 on the request and that each code point survives
JSON decoding as received. The echo was redundant and has been removed.

Confirmed refund example:

```json
{
  "subject": "Refund status update for order 1042",
  "body": "Hello,\n\nI am following up on my refund under order 1042, for ₹2,499.00, promised by 2026-12-05. Could you please confirm the current status and provide the refund transaction reference and current processing status?\n\nThank you."
}
```

Internship example when `category=application`, `item_name=software engineering
internship` and missing code `interview_status`:

```json
{
  "subject": "Internship application status update",
  "body": "Hello,\n\nI am following up on my internship application for software engineering internship. Could you please share the current interview status?\n\nThank you."
}
```

Recognized missing-proof codes map to controlled phrases, including
`bank_credit_evidence_or_owner_confirmation`, `matching_refund_evidence`,
`matching_order_id`, `matching_independent_transaction_reference`,
`exact_amount_and_currency`, `valid_transaction_date_window`,
`authenticated_allowlisted_sender`, `resolve_conflicting_evidence`,
`source_provenance`, `application_status`, `interview_status` and
`application_update`. Unknown syntactically safe codes are not echoed or guessed;
the preview asks only for the current status. A workflow `status` of `resolved`,
`credit_corroborated` or `user_confirmed_resolved` yields explicit null subject/body
instead of an unnecessary inquiry.

### ElevenLabs-ready text preparation only

`generate_case_narration_text` is synchronous, deterministic and performs no
network or storage call. It returns at most 40 whitespace-delimited words, avoids
raw banking details and transaction references, discloses simulation and never
invents a follow-up schedule. Example for the confirmed merchant claim:

> Simulated evidence indicates your refund is being processed, but it does not
> establish the final outcome. The case remains open.

No ElevenLabs dependency, API call, voice selection, audio cache, S3 integration or
`backend/services/elevenlabs_service.py` implementation is part of Phase 3.

### Security, fallbacks and limitations

- Narrator prompts contain only deterministic plan codes. Separate system
  instructions and disabled function calling constrain the model. Pydantic
  validates the complete response. Drafts are rendered locally without a prompt.
- External item/product text is bounded to a small printable allowlist; recognized
  instruction-like text is omitted. Order IDs, money and dates use the existing
  strict validators. Complete bank details, transaction references, merchant text,
  raw email/evidence and nested ProofGap findings are never narrated or logged.
- Provider and response-validation failures return the deterministic explanation.
  Drafts use the same local renderer regardless of Gemini availability. Invalid
  authoritative inputs raise sanitized `AIInputValidationError`. The explanation
  provider path uses the shared diagnostics, 15-second attempt timeout, 47-second
  total budget and bounded retries.
- Exact plan validation and local rendering keep model-generated facts out of
  explanation text. ProofGap remains the only verification authority.

### Phase 3 tests and live smoke

Offline Phase 3 tests:

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_narration.py -v
```

The currency fix passed the full isolated-database regression suite with **148
discovered, 142 passed, 0 failed, 6 skipped**, including the three shared lifecycle
tests. The skips cover one live intent test, three live evidence tests and two live
explanation tests. Draft regressions test the production local path, including exact
formatting, UTF-8 JSON round trips and independence from provider responses.

In the PowerShell terminal already containing `GEMINI_API_KEY` and `GEMINI_MODEL`,
run the two live explanation cases and the local draft regressions.

```powershell
Set-Location 'C:\Users\admin\Documents\LifeAnchor'
$env:LIFEANCHOR_RUN_LIVE_NARRATION = '1'
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_narration.py -k test_live_ -v
Remove-Item Env:LIFEANCHOR_RUN_LIVE_NARRATION
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_narration.py -k DraftTests -v
```

Each live test requires a completed Gemini response and exact validation of the
returned plan before printing `LIVE_NARRATION_MERCHANT` or `LIVE_NARRATION_BANK`
using synthetic data.

The user verified the corrected revision (`c9450ed`) in their configured PowerShell
terminal on 2026-12-01. Both live tests passed in **2.973 seconds** (`OK`):

- `test_live_bank_corroborated_explanation`
- `test_live_unresolved_merchant_explanation`

Both explanations preserved their simulation disclosures and deterministic ProofGap
outcomes. The user removed `LIFEANCHOR_RUN_LIVE_NARRATION` after the run.
The local draft regression covers the former live draft fixture and verifies that
`249900` INR minor units display as `₹2,499.00` without calling Gemini.

### Member 3 / Member 4 handoff and Phase 3 boundary

Member 3: pass the confirmed case and complete ProofGap snapshot exactly as shown;
do not pre-render residual text or substitute workflow status for verification
status. Await the Gemini-backed explanation outside database transactions. Persist
the draft body only as an editable preview, expose `sent:false`, and keep all authorization,
ownership, ProofGap and approval decisions in Member 3 code. No narrator failure can
change the deterministic result because a local fallback is always available.

Member 4: display the returned explanation while retaining the exact ProofGap badge,
simulation disclosure and `real_case_can_close` state from Member 3. Present subject
and body as editable preview fields with an explicit not-sent label. Use the spoken
text later as Phase 5 input; do not infer audio availability in Phase 3.

The Phase 2 Gmail mismatch remains a Phase 4 integration dependency. Member 2's
nine-field envelope adapter is still required before Member 3 wires
`extract_email_evidence`; M1 did not silently alter a Gmail server or bridge.

## Phase 4 compatibility audit

The real Member 2 fixture adapter produces the strict nine-field envelope for
`mail-return-1042`. At `52da139` the adapter normalizes missing optional text
and rejects contradictory provenance. Member 1 continues validating explicit
source mode and nonempty content and now rejects `Reference: Order #1042` as
support for a transaction reference. The checked-in bank fixture lacks both
independent linkage and trusted authentication.

Member 3's persisted case and deterministic result at `27a864e` work with the
Member 1 narrator and local draft. Its existing manual API uses a different Gmail
transport shape and its own fixture evidence, explanation and draft templates.
The exact prompt without an order remains unresolved and skips the mailbox
lookup. An authenticated, explicit order anchor is required by that route.

[The Phase 4 audit](MEMBER1_PHASE4_INTEGRATION.md) records the tested commits,
runtime test results, gate conditions, reproduction steps and team handoffs.
The user ran `test_live_phase4_fixture_workflow` in their configured PowerShell
terminal on 2026-12-01. The live Gemini cross-module smoke passed 1 of 1 tests
with zero failures in 5.133 seconds (`OK`). It returned `RETURN_ACKNOWLEDGED`
with `simulated: true` and `real_case_can_close: false`. The explanation
preserved uncertainty and disclosed simulation. The editable draft for order
`1042` displayed `₹2,499.00` and the promised date `2026-11-23`. The user
removed `LIFEANCHOR_RUN_LIVE_INTEGRATION` after the run.

That smoke exercised live Gemini, Member 2's fixture MCP and adapter, and
Member 3's ProofGap engine directly. The focused retest at Member 3 commit
`91d8f2a` also passed the full local fixture lifecycle through authenticated
FastAPI with Gemini responses mocked. The user then ran
`test_live_fixture_http_creation` with live Gemini in PowerShell. It passed
1 of 1 tests in 9.401 seconds (`OK`) through the actual case creation route,
fixture Gmail MCP, and isolated PostgreSQL. PostgreSQL started and stopped
successfully. The user removed the live flags and test database variables.
Gate 2 passed for the local fixture-mode HTTP lifecycle. Gate 1 and shared
deployment verification remain pending.

The promise-date persistence gap was resolved in Member 3 commit `0b7a59d`.
Grounded dates from matching merchant evidence can fill a missing
`cases.promised_at`. Rechecks preserve any existing saved date. The order 1042
HTTP regression checks that the unsent draft includes `promised by 2026-11-23`.
[Member 3 backend correction and regression](https://github.com/VaibhavJX/LifeAnchor/commit/0b7a59d8134b17342689490a2cded7330808f1f1)

## Phase 5 audio verification

Member 3's authenticated `POST /api/cases/{case_id}/explain-audio` route uses
`generate_case_narration_text(case, gap_result)` with the saved ProofGap result.
`VoiceSettings.from_env()` reads `ELEVENLABS_VOICE_ID` and optional
`ELEVENLABS_MODEL_ID`, which defaults to `eleven_flash_v2_5`. The synchronous
REST helper `synthesize_narration(text, voice)` uses the existing restricted
`ELEVENLABS_API_KEY` and returns bounded MP3 bytes. The endpoint sends its
response text for synthesis on a miss and reuses the private case-scoped S3
cache on a hit.

The seven statuses passed simulation, stability, privacy and word-limit
checks. Member 1's internship confirmation wording now uses application
terminology. The offline HTTP tests exercised cache reuse, invalidation, fresh
signing, conditional writes, and text fallback. Member 3's recorded live
ElevenLabs smoke used a local S3 cache. Live AWS verification is pending.
[Phase 5 results, configuration, and playback contract](MEMBER1_PHASE5_AUDIO.md)

## Phase 6 hardening

Intent and evidence reject invisible controls and require a unique-key structured
JSON object with text-only model parts. Evidence quote grounding checks eligible
source prose and rejects recognized negation, conditional or pending events,
conflicting classifications and competing currency labels. This validates a
claim's source context. Sender trust and verification remain with Gmail provenance
and ProofGap.

`explain_proofgap(case, gap_result, *, use_provider=True)` also accepts the Member 3
`use_provider=False` path for deterministic rendering. Unsupported simulated
outcomes retain their simulation disclosure. Provider deadlines and the local
editable draft contract are preserved.

The combined fixture workflow passed. Shared Gate 1, live Gmail, and live S3
verification remain pending. No paid provider requests were repeated.
[Phase 6 findings, test results, and release handoff](MEMBER1_PHASE6_HARDENING.md)
