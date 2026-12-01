# Member 1 Phase 4 integration audit

> The initial audit below is historical. See the [focused retest](#focused-retest)
> for current HTTP results, gate status, and reproduction commands.

Audit date 2026-12-01. Gmail operations used synthetic fixtures. OAuth coverage
used fake credentials and mocked HTTP. PostgreSQL ran in a fresh loopback-only
cluster under the ignored local environment.

## Fetched revisions

| Remote branch | Audited revision | Difference from dev |
| --- | --- | --- |
| feat/m1-gemini-voice | dbbe7a8fed4ba0db61f74ca2a96143cd59d45bc7 | Phase 0 through Phase 3, including local currency rendering and live verification record |
| feat/m2-gmail-qa | 52da139a4eff00136da7380646690c35fbfb5d59 | Canonical JSON-RPC Gmail tools, fixtures, OAuth guards, bridge allowlist and corrected adapter |
| member-3 | 27a864eb93c23ef065cb8f2e4302b068debb688d | Authenticated FastAPI, PostgreSQL LifeLedger, deterministic ProofGap and scheduled follow-up processing. It now carries Member 1's AI code from c9450ed and adds separate storage and audio endpoints. |
| dev | 0399a086ae768b99839cec83d75c1b67a3dad8a6 | Common integration base |
| main | 53cee470bcbc074bc52fcabffd6efb06735bfa8b | Separate release implementation with gmail_read, deployment, n8n and voice work |

Member 2 and Member 3 ran in detached worktrees pinned to those commits. The
first pass used `8e2ccb3acfbbf4941921928d18e6a981524af7f0` and
`950d6e05607b3ccd9cb6c1efa5e85a9181a11556`. Both heads advanced after the initial
Phase 4 commit `57cf383`. The audit fetched and retested the affected boundaries.
Member 3's new storage and audio code is outside this verification. The core
tests ran with S3 and ElevenLabs configuration disabled.

The audit imported the real teammate modules or started their real MCP subprocesses.
No team source files were edited and no integration branch was published. The
manual component and HTTP tests run separately so each test exposes its actual
network, storage and provider boundaries. The workflow PDFs define the two
gates. The details below reflect the checked-out code and observed test outcomes.

## Compatibility and manual workflow

| Step | Observed outcome |
| --- | --- |
| Intent from “Track my ₹2,499 headphone refund” | Member 1 parses a grounded mocked provider response as a refund for exactly 2499 and no order. Member 3 awaits the real Member 1 client with a mocked provider. The HTTP route persists 249900 INR minor units and remains `INSUFFICIENT_EVIDENCE` without Gmail calls. |
| Query and lookup | Member 1 validates safe, grounded search terms. Member 3 uses a separate validated order anchor and builds a capped query. The component test searches the fixture mailbox using the grounded textual query. For an anchored API scenario, append `for order #1042` or use an authorized saved case. The live component smoke searches a fixed synthetic anchor. |
| Gmail → nine-field envelope | Actual Member 2 `search_emails`/`get_email_details` aliases and canonical fixture data returned `mail-return-1042`. Both adapter functions produced the expected email, and `prepare_email` accepted it. Latest adapter regressions pass. |
| Extraction and provenance | The component test runs real Member 1 schema and quote/role validation with mocked Gemini, including the return fixture's amount, order and promised date. `get_email_provenance` retains message ID, source mode, From, domain, date and null authentication separately. Member 3's manual routes use fixture claims even when `LIFEANCHOR_EVIDENCE_MODE=gemini`. Its scheduler alone calls `_extract_fixture_claim(..., "gemini")`. |
| Decision and storage | The real Member 3 engine consumed claims in the component suite. Member 3's native HTTP path exercised its own fixture MCP server, LifeLedger over stdio and migrated PostgreSQL. Its actual `case` and `proofgap` payloads have the required keys. The route persists source IDs, source mode and selected evidence fields. The new archive hooks use existing persisted data. Full Member 1 provenance handoff is unwired. |
| Narration and draft | The Member 1 narrator accepts Member 3's actual ProofGap result object or serialized API object. Member 1's local draft accepts the API case, renders `₹2,499.00`, and the actual approval API persists the supplied `draft_text` with `sent:false`. Member 3's default routes still use their own explanation and draft templates. |
| Combined API compatibility | Routing the real Member 2 Gmail transport through the Member 3 HTTP path produced `500 internal_error` for the UUID actor argument, `502 gmail_invalid_output` at raw search mode validation after converting the actor to a string, and `502 gmail_invalid_output` at detail validation after also applying Member 2's adapter. None of these paths wrote a case. |

The accepted fixture matches all nine supplied fields at the adapter boundary.
Its fields are
`message_id, from, sender_domain, subject, date, snippet, body, authentication_results, source_mode`.
Both adapter functions preserve missing authentication as null. Member 2's
mocked OAuth tests also exercise raw header forwarding when present. A reported
header remains an observation and confers no ProofGap authentication authority.
Member 1 requires at least a nonblank subject or body, even when the snippet has
content. All three text fields must be strings.

### Gmail edge cases revalidated

The four expected failures from `8e2ccb3` now pass as ordinary regressions against
`52da139`. Member 1 still enforces the content requirement and From/domain
consistency after projection.

| Input relative to the actual fixture | Initial result at 8e2ccb3 | Verified at 52da139 |
| --- | --- | --- |
| `subject=None, snippet=""` with valid body, or `body=None, body_text=""` with valid subject | The adapter emits null text and strict envelope validation rejects it | Missing optional text becomes an empty string. `prepare_email` rejects a projected record with both subject and body blank. |
| `source_mode="live_gmail", simulated=True` | Emits `live_gmail` | Rejects the conflict before projecting away `simulated`. |
| `source_mode="live", simulated=True` | Emits `fixture_demo` | Rejects the contradictory input. |
| Fixture wrapper with `message.source_mode="live", message.simulated=False` | Outer `fixture_demo` and inner `live_gmail` both accepted | Rejects disagreement between wrapper and message source modes. |

### Data, time and provider boundaries

- `normalize_money(Decimal("2499.00"), "INR")` returns 249900. The case and
  evidence columns store integer minor units. The renderer uses exact Decimal
  and the currency scale. `Decimal("2499.001")` is rejected by normalization.
  `prompt_money` omits unsupported or ambiguous monetary candidates. The
  evidence adapter rejects a claim whose named currency and precision cannot
  be normalized.
- `create_case` awaits intent before the threaded Gmail and persistence path.
  The scheduler calls `asyncio.run(extract_email_evidence(...))` in its worker
  thread after the claim transaction exits. `require_user` and MCP calls
  complete their transactions separately. Schedule processing revalidates
  leases when writing results. A future async API route should await extraction
  and explanation outside the persistence transaction.
- Gemini uses 15 seconds per attempt and 47 seconds per call with retries.
  The separate MCP subprocess timeout is 15 seconds. A search plus five reads
  plus five evidence calls can spend up to 325 seconds before DB/log overhead.
  The scheduler lease is 10 minutes per job. Deployment request budgets for a
  serial batch or for an AI-wired manual route still need a measured limit.
- The API compatibility suite sends malformed and unavailable Gemini results
  through the real intent client with a mocked SDK boundary. It observes
  sanitized 502 and 503 responses and no extra written cases. Member 3 has
  corresponding sanitized evidence error mappings in the scheduled path.

## Scenarios and verification coverage

| Scenario | Result from actual deterministic ProofGap |
| --- | --- |
| Member 2 return fixture | RETURN_ACKNOWLEDGED |
| Member 2 merchant issuance fixture | CLAIMED_PROCESSING |
| No evidence | INSUFFICIENT_EVIDENCE |
| Member 2 wrong order | REJECTED_MATCH |
| Member 2 wrong amount | DISCREPANCY_FLAGGED |
| Controlled bank fixture with independent reference, matching date, amount and trusted fixture authentication | CREDIT_CORROBORATED, simulated only |
| Controlled merchant evidence and explicit authenticated synthetic owner confirmation | USER_CONFIRMED_RESOLVED, simulated only |
| Member 2 `mail-1042-bank-credit` | INSUFFICIENT_EVIDENCE. It has no independent transaction reference or Authentication-Results. `Reference: Order #1042` is an order label. |
| Same amount with a different independent transfer reference | REJECTED_MATCH |
| Matching reference with missing authentication | INSUFFICIENT_EVIDENCE |
| Conflicting provenance | REJECTED_MATCH for a foreign source cohort and DISCREPANCY_FLAGGED for conflicting records with the same source ID |

The controlled corroboration case uses explicit test-harness authority from
Member 3's engine. It does not augment the actual Gmail fixture with invented
authentication. The combined tests reproduce a Member 1 grounding bug where
`Reference: Order #1042` let the model cite `Order` as `txn_ref`. Member 1 now
rejects that claim while preserving actual transaction references. Every simulated
result is checked for `real_case_can_close=false`. Other cases cover an injected
instruction in a copied fixture, invalid Gemini JSON, provider unavailable and
an internship update supplied through the real adapter with synthetic input.
Member 2's checked-in fixture corpus lacks an internship message. The internship
case produces an editable interview inquiry and remains outside refund verification.

## Test results

| Run | Discovered | Passed | Failed or errored | Expected failures | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| Member 1 regression with latest team worktrees | 167 | 157 | 0 | 0 | 10 |
| Member 1 HTTP compatibility at 27a864e | 3 | 3 | 0 | 0 | 0 |
| Member 2 shared suite at 52da139 with Windows test setup and Member 1 import | 52 | 52 | 0 | 0 | 0 |
| Member 3 core suite at 27a864e with cloud features disabled | 53 | 53 | 0 | 0 | 0 |
| Member 3 shared suite at 950d6e0 on isolated lifeanchor_test | 147 | 142 | 1 | 0 | 4 |
| Phase 4 live Gemini cross-module smoke (user's PowerShell) | 1 | 1 | 0 | 0 | 0 |

Member 1's 157 passes include all 142 Phase 3 offline passes, a new grounding
regression and fourteen cross-module passes. Seven of the skips are opt-in live tests
and three are the HTTP compatibility cases run separately. The Phase 4 live row
reports a separate user-terminal run of one test skipped in the offline suite.
Stock Member 2 at
`8e2ccb3` passed 48 of 49 tests, with one Windows SSL test setup error. The
same suite passed all 49 after a runtime-only test setup adjustment. At
`52da139`, 51 tests passed and its optional Member 1 import test was skipped
in a standalone run with that adjustment. All 52 passed when the original
Member 1 backend was also available on the test package path.

Member 3's shared `test_order_1042_manual_gate` passed in the initial run and
failed in the final run because the manual evidence check returned
`DISCREPANCY_FLAGGED` where the test expected `CLAIMED_PROCESSING`. The dedicated
HTTP suite also saw one initial `DISCREPANCY_FLAGGED` on creation where it expected
`RETURN_ACKNOWLEDGED`, then passed all three cases on rerun. The suite still
requires the intended statuses. The initial shared run's distinct health test
failure was a hard-coded database-name expectation. Using a fresh database
called `lifeanchor_test` cleared it. Five standalone create/check repeats all
returned the expected statuses. The latest Member 3 core suite also passed
the anchored manual lifecycle. The cause of the earlier intermittent
discrepancy has yet to be confirmed.

`pip check` passed in both Python environments. Git whitespace checks passed and
the staged secret-pattern scan found no matches.

### Live Gemini cross-module result

On 2026-12-01 the user ran `test_live_phase4_fixture_workflow` in their configured
PowerShell terminal. **1 test ran, 1 passed, 0 failed** in **5.133 seconds**
with final result `OK`. The user removed `LIFEANCHOR_RUN_LIVE_INTEGRATION`
after the run.

- ProofGap returned `verification_status: RETURN_ACKNOWLEDGED`,
  `simulated: true` and `real_case_can_close: false`.
- The explanation disclosed the simulation and preserved uncertainty about
  refund receipt.
- The editable refund follow-up draft for order `1042` displayed `₹2,499.00`
  and the promised date `2026-11-23`.

The test combines actual fixture Gmail MCP, Member 2's adapter, live Gemini,
Member 3's ProofGap engine and Member 1's local draft. It directly calls those
components and bypasses the shared FastAPI route and PostgreSQL persistence.
The separate HTTP compatibility tests remain the evidence for those boundaries.

## Gate 1 readiness

| Condition | Status | Evidence |
| --- | --- | --- |
| Unauthorized requests rejected | PASS locally | Member 3 real protected routes reject unauthenticated requests with 401. |
| User-to-case ownership isolation | PASS locally | Member 3 cross-user HTTP checks return 403 and PostgreSQL composite foreign keys prevent cross-owner evidence. |
| Gmail mailbox owner binding | PENDING for combined flow | Member 2 mocked HTTP verifies actor and mailbox profile checks. Member 3 currently fails closed before live access and passes a UUID where Member 2 expects a string. |
| PostgreSQL persistence across app restarts | PASS locally | Member 3's shared restart test uses actual Uvicorn restarts and an isolated PostgreSQL database. AWS RDS persistence remains pending. |
| Read-only OAuth scope enforcement | PENDING for deployment | Member 2 verifies the tokeninfo path with mocked OAuth and denies write tools in its real bridge. Verify the actual dedicated account grant with the team. |
| Secrets kept server-side | PENDING for combined deployment | No secrets were sent through test payloads. Member 2 fixture bridge strips secret environment variables. Member 3's bridge inherits the parent environment except JWT and service tokens. Review child env allowlists so Gmail receives only Gmail requirements and LifeLedger retains its authorized DB configuration. |

**Gate 1 is PENDING.** Local evidence and mocked OAuth checks support individual
controls. Shared deployment, RDS and the actual OAuth grant still require team
verification.

## Gate 2 readiness

| Required condition | Status | Evidence |
| --- | --- | --- |
| Correct intent extraction | PASS locally | Actual Member 1 grounding and Member 3 HTTP integration exercised with a mocked provider. Previous live intent passed. |
| Actual Gmail adapter compatibility | PASS at envelope boundary | The latest adapter passes the canonical fixture, missing optional text and source-flag checks. |
| Member 2 Gmail → Member 3 API | FAIL | The actor type, result mode and nested detail transport still fail in the shared route. |
| Correct evidence extraction | FAIL for manual API | Mocked provider boundary passes component checks. Manual routes still use fixture claims without the Member 1 extraction call. |
| No false completions | PASS for exercised cases | Wrong order/amount, same-amount unrelated credit, unproven bank fixture, malformed output and provider failure remain open or fail closed. The combined Gmail path cannot complete. |
| Deterministic verification outcomes | PASS for all seven engine outcomes | Controlled bank and explicit user confirmation demonstrate the distinct resolved labels. The native HTTP lifecycle has an intermittent discrepancy documented above. |
| Correct simulation labels | PASS in tested fixture and adapter cases | The latest adapter rejects contradictory source flags. All engine scenarios preserve simulation and reject real case closure. The combined manual path remains blocked. |
| Accurate explanations | PASS for the Member 1 consumer | Result object/JSON adapters preserve decisions and simulation. The shared manual route still exposes Member 3's template. |
| Editable unsent drafts | PASS locally | Member 1 draft body persisted through the real API with exact currency and `sent:false`. |
| Provenance retained | FAIL for complete shared path | Provenance capture works in the component flow. Raw adapter values and provenance are not yet delivered consistently through Member 3's manual API and storage. |

**Gate 2 remains FAIL.** Independent verification must cover Member 3's actor
and Gmail response handling, manual Gemini evidence extraction, and separate
provenance persistence through the combined HTTP workflow.

## Handoffs to send

**Member 2.** The four `CrossMemberTests` adapter regressions now pass at
`52da139`. Please keep the nine-field projection in `backend/gmail_contract.py`
and agree its nested detail wrapper with Member 3. Preserve missing authentication
as null and retained headers as observed metadata. `mail-1042-bank-credit` has an
order label only. If the demo needs corroboration, coordinate a separate
controlled fixture with Member 3 for the independent transfer reference, trusted
fixture authentication and receipt/date window. The Windows-only shared test
failure in `tests/test_gmail_live.py::test_gmail_server_execute_dispatches_to_live_client_with_actor_meta_and_aliases`
clears `SYSTEMROOT` before constructing the SSL client. Retaining the Windows
runtime variable fixes the isolated test, and the HTTP provider stays mocked.

**Member 3.** In `backend/main.py::_fixture_mail`, `_collect_fixture_evidence`
and `_extract_fixture_claim`, pass `str(user_id)` in bridge metadata, explicitly
validate and unwrap Member 2's `get_message` result, and pass the strict envelope
to `get_email_provenance` and `extract_email_evidence`. Preserve ownership and
PostgreSQL LifeLedger in `backend/mcp_bridge.py`; scope subprocess env and map the
different bridge errors to sanitized responses. Wire deliberate evidence mode
into manual creation/check, use the saved or explicitly confirmed order anchor,
and preserve trusted provenance separately from extracted claims. Await AI
outside transactions and implement a request-level timeout that fits configured
caps and retries. Wire `explain_proofgap` into workflow responses and support
Member 1's subject/body draft preview through `create_approval`.
`Member3ApiTests.test_actual_m2_stdio_shapes_fail_closed_at_m3_manual_route`
reproduces the 500/502/502 sequence with zero case creation.
Please also instrument `tests/test_manual_workflow.py::test_order_1042_manual_gate`
to capture the failing `proofgap.reasons`. In `lifeledger.py::_fixture_proof`,
compare the database-created observation time and application evaluation time
if the reason is `observation_time_conflict`. Keep ProofGap's time validation.

**Member 4.** In `frontend/index.html`, render the exact ProofGap status, case status, source mode,
simulation, `real_case_can_close`, matched/rejected references and uncertainty
according to Member 3's payload. Continue the local fixture demo with an explicit
order #1042 and an editable draft displaying `sent:false`. Leave bank fixture
receipt unresolved when independent linkage or authentication is unavailable.
The phased gate results above govern shared demo readiness.

## Reproduction

Use detached worktrees at the audited M2 and M3 revisions. Set the variables to
the two actual checkout paths. On this audit host they are as shown below.

```powershell
Set-Location 'C:\Users\admin\Documents\LifeAnchor'
$env:LIFEANCHOR_PHASE4_M2_ROOT = 'C:\Users\admin\.codex\worktrees\lifeanchor-phase4-member2\LifeAnchor'
$env:LIFEANCHOR_PHASE4_M3_ROOT = 'C:\Users\admin\.codex\worktrees\lifeanchor-phase4-member3\LifeAnchor'
.venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_integration.py -v
```

For the full Member 1 regression run, use the isolated SQLite harness in
[MEMBER1_CONTRACT.md](MEMBER1_CONTRACT.md) with the same two worktree paths.
For Member 2, run its shared suite from its worktree with an explicit disposable
`LIFEANCHOR_DB`, `LIFEANCHOR_GMAIL_MODE=fixture`, and `PYTHONUTF8=1`. Its stock
suite on this Windows runtime reports one SSL initialization error. The audit
reran it with a test-only wrapper retaining the real `SYSTEMROOT` when
`test_gmail_live._mock_env` builds its mocked environment. The audit appended
Member 1's backend directory to `backend.__path__` for the optional
`test_adapter_output_accepted_by_member1_prepare_email` test.

For the Member 3 HTTP suite, first start a fresh loopback PostgreSQL cluster
and create the empty `lifeanchor_test` database. The audit used port 55479,
PostgreSQL 17.12, and a separate venv installed from Member 3's requirements.
Run the migrations and both suites against that dedicated database.

```powershell
$member1Root = 'C:\Users\admin\Documents\LifeAnchor'
$phase4Python = Join-Path $member1Root '.venv\phase4\Scripts\python.exe'
$env:APP_ENV = 'test'
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_test'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
$env:GMAIL_MODE = 'demo'
$env:S3_BUCKET = ''
$env:ELEVENLABS_API_KEY = ''
$env:AWS_EC2_METADATA_DISABLED = 'true'
$env:PYTHONUTF8 = '1'
Push-Location $env:LIFEANCHOR_PHASE4_M3_ROOT
try {
    & $phase4Python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Test database migration failed' }
    $env:LIFEANCHOR_PHASE4_M3_API = '1'
    & $phase4Python -m unittest discover -s (Join-Path $member1Root 'tests') -p test_member1_backend_compat.py -v
    $env:PYTHONPATH = Join-Path $env:LIFEANCHOR_PHASE4_M3_ROOT 'tests'
    & $phase4Python -m unittest test_auth test_db test_flow test_lifeledger test_manual_workflow test_proofgap_engine test_scheduled_followups -v
} finally {
    Remove-Item Env:LIFEANCHOR_PHASE4_M3_API -ErrorAction SilentlyContinue
    Pop-Location
}
```

For the live component smoke, use the PowerShell session that already has
`GEMINI_API_KEY` and `GEMINI_MODEL`. Set the two worktree paths above. This uses
actual Member 2 fixture JSON-RPC and adapter output, real Gemini intent and email
extraction, actual Member 3 ProofGap and Member 1 explanation and local draft.
The test requires exact plan validation to distinguish an explanation provider
success from a local fallback. Three provider operations use the existing bounded
retry budget. There is no database requirement for this smoke.

```powershell
$env:LIFEANCHOR_RUN_LIVE_INTEGRATION = '1'
try {
    .venv/Scripts/python.exe -m unittest discover -s tests -p test_member1_integration.py -k test_live_phase4_fixture_workflow -v
} finally {
    Remove-Item Env:LIFEANCHOR_RUN_LIVE_INTEGRATION
}
```

The [live result above](#live-gemini-cross-module-result) covers the synthetic
component workflow. The API suite supplies the separate HTTP and storage
evidence. Previous phase live checks are recorded in the Member 1 contract.

## Focused retest

The December 1, 2026 retest fetched the three feature heads once and used the
following immutable baseline.

| Remote branch | Tested commit |
| --- | --- |
| feat/m1-gemini-voice | d0e072ff30675243ea7704d6569517c85fe41558 |
| feat/m2-gmail-qa | 52da139a4eff00136da7380646690c35fbfb5d59 |
| member-3 | 91d8f2a2002fb3d63f14d6cb581f62434d8bd73f |

Member 3's detached checkout already contained the exact Member 2 Gmail
contract and fixture implementation. The only difference under `backend/ai`
was Member 3's optional `explain_proofgap(..., use_provider=False)`, which
selects the same local renderer without a provider attempt. Existing
two-argument calls retain their behavior. The FastAPI caller uses the option,
so the HTTP tests used Member 3's combined checkout directly. Member 1's
component regressions ran separately from its feature checkout. See
[Member 3's Gate 2 integration notes](https://github.com/VaibhavJX/LifeAnchor/blob/91d8f2a2002fb3d63f14d6cb581f62434d8bd73f/docs/member-3-gate-2-integration.md).

### HTTP outcomes

FastAPI TestClient dispatched authenticated requests through the real ASGI
routes. Gmail and LifeLedger used their actual MCP subprocesses, and LifeLedger
used a fresh loopback PostgreSQL database migrated through `932cfae0f419`.
Offline tests replaced the Gemini SDK response boundary. Intent validation,
evidence extraction and grounding, ProofGap, data writes, and rendering used
the real implementations.

| Check | Result |
| --- | --- |
| Actor, source and nested wrapper | The authenticated UUID reached the bridge as a string outside tool arguments. Canonical Gmail `search_messages` and `get_message` ran in fixture mode. The nested message passed through Member 2's adapter with `fixture_demo`. Conflicting wrapper and message modes returned 502 before extraction or case writes. |
| Creation and refresh | “Track my ₹2,499 headphone refund for order #1042” stored order 1042 and exactly 249900 INR minor units. The return advanced to `RETURN_ACKNOWLEDGED`. The merchant claim advanced it to `CLAIMED_PROCESSING`, with receipt still unestablished. Invalid or unavailable Gemini evidence returned 502 or 503 and left no case. The HTTP path left an amount requiring rounding unset. |
| Persisted proof and provenance | A read returned the saved ProofGap object and passed it to Member 1's narrator. All three evidence rows had a separate `gmail_provenance` record with matching source ID, `fixture_demo`, null authentication results, and no email content in that record. |
| Mismatches and bank evidence | The actual partial refund of INR 1499 produced `DISCREPANCY_FLAGGED`. The order 9999 fixture was excluded by the order-anchored search. Deliberately admitting that hit at the search boundary exercised the actual nested detail, grounding and ProofGap `order_mismatch` rejection. The canonical INR 2499 credit had neither an independent reference nor trusted authentication. It remained separate evidence and left the outcome at `CLAIMED_PROCESSING`. The component suite separately verified rejection of a same-amount credit with an unrelated transaction reference. |
| Draft and confirmation | The editable preview included order 1042 and ₹2,499.00. Approval persisted the edited body and returned `sent:false`. Explicit owner confirmation advanced the synthetic case to `USER_CONFIRMED_RESOLVED` with `simulated:true` and `real_case_can_close:false`. A regular manual case refused fixture evidence and fixture receipt confirmation. |
| Transaction and timeout boundaries | PostgreSQL showed no other active transaction at each instrumented Gemini boundary in the successful HTTP path. The configured workflow timeout is 115 seconds, the AI retry budget remains 47 seconds, and evidence requests run concurrently in a batch of up to five. The narrator is capped by the time remaining. Member 3's stalled-provider test returned 504 without creating a case. This exercises cancellation of an awaited provider call. |

**Promise-date persistence — resolved on `member-3`.** The pinned retest
at `91d8f2a` found that the HTTP route dropped a grounded `promised_date`.
Member 3's follow-up commit carries the date into LifeLedger, which fills an
empty `cases.promised_at` only when matched merchant evidence supplies one
unambiguous date for the case. Rechecks preserve an existing saved date.
The order 1042 HTTP regression checks the persisted date and the unsent draft
wording `promised by 2026-11-23`. A LifeLedger regression covers order mismatch,
conflicting dates, backfill, and preservation. Member 1 reviewed the pushed
implementation and assertions. Member 3 reported 207 offline passes and six
opt-in skips for that revision. [Promise-date fix and regressions](https://github.com/VaibhavJX/LifeAnchor/commit/0b7a59d8134b17342689490a2cded7330808f1f1)

Also, the HTTP `integrations.explanation` source labels the Member 1 path
even when it returns local fallback. The live smoke checks the actual provider
plan directly.

### Verification and gates

| Suite | Discovered | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Member 1 regression discovery with pinned teammate paths | 168 | 154 | 0 | 14 |
| Member 1 dedicated HTTP suite in Member 3's checkout | 7 | 6 | 0 | 1 |
| Member 3 combined manual workflow | 3 | 3 | 0 | 0 |

The 154 Member 1 regression passes include 14 Phase 4 component tests. The
default discovery skips six deliberately isolated HTTP tests. The dedicated
suite ran those six and skipped the new live HTTP smoke. Across the three runs,
163 distinct tests passed, and dependency checking reported no broken
requirements.

- **Gate 1 — PENDING.** An unauthenticated request and cross-owner case access
  were denied in the local HTTP retest. PostgreSQL wrote the case and evidence
  locally. The Gmail subprocess was fixture-only and used the server-supplied
  actor and a restricted environment. Shared authentication and case isolation,
  AWS RDS persistence across restarts, actual mailbox binding and read-only
  OAuth grant, and deployed secret handling still require verification.
- **Gate 2 — PASS in fixture mode.** The complete authenticated fixture
  lifecycle passed with the Gemini boundary mocked. Evidence came through the
  real adapter, persisted provenance drove deterministic ProofGap, the same-
  amount bank credit did not resolve the case, and editable drafts stayed
  unsent. The user subsequently ran `test_live_fixture_http_creation` in their
  configured PowerShell session. The authenticated case creation smoke with
  real Gemini, fixture Gmail and isolated PostgreSQL passed 1 of 1 tests in
  9.401 seconds (`OK`). The cluster started and stopped successfully. The user
  cleared the live flags and test database variables. The earlier 5.133-second
  live component smoke remains a separate result. Shared deployment
  verification remains pending.

### Run the live Gemini HTTP smoke

Use the PowerShell terminal that already has `GEMINI_API_KEY` and
`GEMINI_MODEL`. These commands reuse the isolated cluster and migrated
`lifeanchor_phase4_retest_test` database from this retest. Run them with the
isolated cluster stopped. The test checks one authenticated case creation. It
requires three successful Gemini operations (intent, return evidence and
narration plan) and verifies the plan matches persisted ProofGap. It uses
fixture Gmail and has no live Gmail or cloud storage access.

```powershell
$phase4Root = 'C:\Users\admin\Documents\LifeAnchor'
$phase4Api = 'C:\Users\admin\.codex\worktrees\lifeanchor-phase4-member3\LifeAnchor'
$phase4Python = Join-Path $phase4Root '.venv\phase4\Scripts\python.exe'
$phase4Pg = Join-Path $phase4Root '.venv\pgsql\bin\pg_ctl.exe'
$phase4Data = Join-Path $phase4Root '.venv\phase4-pgdata'
$phase4Log = Join-Path $phase4Root '.venv\phase4-postgres.log'
& $phase4Pg -D $phase4Data -l $phase4Log -o '-h 127.0.0.1 -p 55479' -w start
if ($LASTEXITCODE -ne 0) { throw 'Could not start isolated PostgreSQL.' }
Push-Location $phase4Api
try {
    $env:APP_ENV = 'test'
    $env:TEST_DATABASE_URL = 'postgresql://postgres@127.0.0.1:55479/lifeanchor_phase4_retest_test'
    $env:LIFEANCHOR_PHASE4_M3_ROOT = $phase4Api
    $env:LIFEANCHOR_PHASE4_M3_API = '1'
    $env:LIFEANCHOR_RUN_LIVE_HTTP_INTEGRATION = '1'
    & $phase4Python -m unittest discover -s (Join-Path $phase4Root 'tests') -p test_member1_backend_compat.py -k test_live_fixture_http_creation -v
    if ($LASTEXITCODE -ne 0) { throw 'Live Gemini HTTP smoke failed.' }
} finally {
    Remove-Item Env:LIFEANCHOR_RUN_LIVE_HTTP_INTEGRATION -ErrorAction SilentlyContinue
    Remove-Item Env:LIFEANCHOR_PHASE4_M3_API -ErrorAction SilentlyContinue
    Pop-Location
    & $phase4Pg -D $phase4Data -m fast -w stop
}
```

For the offline HTTP retest, use the same setup, leave the live flag unset,
and run `test_member1_backend_compat.py` without `-k`. In the detached
checkout, run `python -m unittest discover -s tests -p test_combined_manual_workflow.py -v`
with the integration interpreter and the same dedicated database. Run the HTTP
suites serially so other transactions do not interfere with the transaction
assertion.

### Phase 5 handoff

Member 3 already supplies `VoiceSettings`, `synthesize_narration(text, voice)`,
and authenticated `POST /api/cases/{case_id}/explain-audio`. The route uses the
saved ProofGap result and Member 1's deterministic narration, looks for a
voice/model/format/text cache match, synthesizes a bounded MP3 on a miss, and
returns the narration text on audio failure. The storage interface is
`CaseStorage.open(owner_id, case_id)` with an owner UUID and saved case
reference, `cached_audio(narration_hash)` (signed download or `None`), and
`upload_audio_and_sign(narration_hash, audio)` (MP3 bytes to signed download).
Storage uses private owner/case keys, checksum validation, conditional writes,
server-side encryption and a signed URL of at most 900 seconds.

Member 3 reports a successful live ElevenLabs call for a synthetic refund and a
repeat served by a local S3 test cache. Live AWS access and S3-enforced expiry
remain pending. Once Phase 5 is authorized, Member 1 should coordinate the
approved voice and restricted server key, verify narration clarity and latency,
and jointly test cache miss/hit, text fallback and simulation disclosures
through the existing API. Member 3 owns the AWS/IAM setup, signed URL expiry and
cross-owner storage isolation checks. Member 4 can use the existing audio
response and text fallback for the demo. See
[Member 3's storage and audio notes](https://github.com/VaibhavJX/LifeAnchor/blob/91d8f2a2002fb3d63f14d6cb581f62434d8bd73f/docs/member-3-phase-8-storage-audio.md).
