# Member 1 Phase 7 release readiness

Reviewed December 1, 2026. This is a frozen, local release assessment, not a release approval or deployment record. Only Member 1 documentation changed. No shared workflow, frontend, backend route, IAM policy or release branch was modified. No paid provider or live Gmail request was made.

## Frozen baseline and ownership

One `git fetch origin` supplied these immutable references:

| Branch / role | Commit |
| --- | --- |
| `feat/m1-gemini-voice` | `65db6fa3d93b2f6304bbaabc6ffbc635ea9ef664` |
| `feat/m2-gmail-qa` | `52da139a4eff00136da7380646690c35fbfb5d59` |
| `member-3` | `0b7a59d8134b17342689490a2cded7330808f1f1` |
| `main`, also the user-designated Member 4 frontend/n8n reference | `94cceab70af9815b54b3470b97217090f0b3bf93` |
| `dev` | `0399a086ae768b99839cec83d75c1b67a3dad8a6` |
| Other discovered branch: `codex/lifeanchor-whackiest-20261201` | `8f19f6ef1746b2f4935e27db5513be21a6495d93` |

The extra branch adds README/CLI automation, not new frontend or n8n integration. No separate Member 4 branch was confirmed. The user explicitly selected the existing `main` frontend and n8n as the comparison baseline; their compatibility is assessed below without waiting for another branch.

Both original workflow PDFs were reread (13-page detailed workflow and 8-page final pathway), along with the Member 1 contract and Phase 4, 5 and 6 reports. They establish the planned trust boundaries and gates. Their suggested release merges, live OAuth setup and infrastructure work do not authorize those actions in this task. In particular, this implementation reuses Member 3's existing speech/storage services and renders drafts locally.

## Merge compatibility and recommended order

`git merge-tree --write-tree` ran inside a new detached worktree at the Member 3 pin. It wrote temporary Git tree objects without changing any branch, index or working source. These are pairwise conflict results, not a fully resolved release merge:

| Pair | Conflicts |
| --- | --- |
| Member 3 + Member 1 | Six: `backend/ai/email_envelope.py`, `backend/ai/gemini_client.py`, `backend/ai/grounding.py`, `backend/ai/narration.py`, `docs/MEMBER1_CONTRACT.md`, `requirements.txt` |
| Member 3 + Member 2 | Two: `backend/mcp_bridge.py`, `backend/mcp_servers/gmail_demo.py` |
| Member 3 + main | Ten: `.env.example`, `.gitignore`, `README.md`, `backend/main.py`, `backend/mcp_bridge.py`, `backend/mcp_servers/gmail_demo.py` (modify/delete), `backend/mcp_servers/lifeledger.py`, `frontend/index.html`, `requirements.txt`, `tests/test_flow.py` |

Recommended team-approved integration order, on a separate candidate branch based on frozen `dev`:

1. Integrate Member 2's canonical Gmail contract, fixture corpus and adapter.
2. Integrate Member 3's authenticated FastAPI, PostgreSQL LifeLedger, ProofGap, scheduler and audio/storage. Jointly resolve the two bridge/demo conflicts. Retain actor UUID serialization, separate actor metadata, scoped runtime/ledger subprocess environment, forced fixture mode and read-only enforcement. Preserve canonical message wrappers/aliases. Reconcile the legacy demo helpers explicitly; the two `gmail_demo.py` files have different fixture contracts. Do not restore broad environment inheritance or SQLite persistence.
3. Integrate the latest Member 1 package and tests. The four AI add/add conflicts arise from copied history. Compare function-by-function: Member 1 already contains Member 3's `use_provider=False` option plus subsequent grounding, structured-response and simulation fixes. Preserve those exact current behaviors, Phase 0 schemas and local monetary rendering. Use Member 1's accumulated contract, incorporating any owner-confirmed backend notes. Union dependencies: Member 3's SQLAlchemy, psycopg, Alembic, JWT, Argon2, dotenv, email-validator and boto3 plus `google-genai==3.6.1` and Pydantic `>=2.12.5,<3`. Run `pip check` on the resolved set.
4. Have Member 4 port the selected main frontend and n8n UX to the confirmed authenticated contracts below. Preserve visual work while replacing incompatible API bindings. Do not import main's alternate backend, legacy email analyzer, live-mail send routes, SQLite fallback or base64 voice implementation into the verified lifecycle.
5. Member 3 reconciles Docker, migrations, environment configuration and deployment with main. Review every main conflict and every nonconflicting added file: Git's clean addition of an alternate implementation does not make it compatible. Re-run CI and the jury rehearsal on the resulting candidate. Merge to `dev` or `main` only after explicit team authorization and deployment review.

The temporary integration worktree remained clean. Archival was attempted after testing, but the desktop app identified it as this task's primary checkout and refused removal; it was retained without bypassing that protection. No worktree or test data is part of the commit.

No conflict was resolved with blanket `ours`/`theirs`. No final merged tree is claimed tested. Local regressions used Member 1's AI package overlay in the pinned Member 3 process; production imports and MCP subprocesses otherwise came from Member 3. Canonical Member 2 component tests ran against its separate frozen checkout. This verifies those boundaries, not all possible merge resolutions.

### Duplicate implementations and schema/deployment risks

- Main has `backend/integrations/email_analyzer.py`, with its own model defaults/fallbacks and follow-up generation. It does not replace the strict `backend/ai` extraction boundary.
- Main has `backend/integrations/elevenlabs_client.py` and a base64-summary route; Member 3 has `backend/services/elevenlabs_service.py`, authoritative narration and private signed-URL caching. Select the latter for this workflow, without implementing another service.
- Main LifeLedger can fall back to SQLite and uses a different database layout. Member 3 requires PostgreSQL and owner-scoped relational data. An existing main database cannot be assumed migration-compatible. Member 3 must inventory it and design any data migration separately.
- The four Alembic revisions on Member 3 form a single chain ending in `932cfae0f419` (separate Gmail provenance). They are present on the backend branch, absent from main's Docker copy rules. The promised-date field already exists; its recent correction is persistence logic, not an absent new migration.
- Main's CloudFormation container environment supplies `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` and `PGPASSWORD`. Member 3 requires `DATABASE_URL`; RDS requires CA-verified TLS (`sslmode=verify-full` and `sslrootcert`). JWT/service-token settings, Gemini model/key, approved voice/model, S3 settings, CORS and explicit fixture modes also need owner-approved deployment configuration. No secret values were inspected or copied.

## Member 4 compatibility against main

The main HTML contains one inline script, no package manifest/build pipeline, and requests without a Bearer header. Its script passed `node --check`. The n8n JSON parsed successfully but is an inactive three-node example. Syntax success does not establish functional compatibility.

| Main reference behavior | Required Member 3 contract / handoff |
| --- | --- |
| No app login/register or Bearer attachment; `/api/state` fetched anonymously | Use `POST /api/auth/register` or `/api/auth/login`, then `Authorization: Bearer <token>` on owned routes. Handle 401 without bypassing auth. |
| Structured legacy case form | Natural input is `POST /api/cases` with `{ "prompt": "Track my ₹2,499 headphone refund for order #1042" }`. Manual fields use integer `amount_minor`, not a floating major-unit `amount`. |
| `/api/cases/discover`, `/api/cases/check`, `/api/cases/draft`, `/api/cases/review`, `/api/cases/verify` | Use owned `/api/cases/{id}` and `/evidence/check`, `/approvals`, `/approvals/{approval_id}/decision`, `/confirm-receipt`. The dedicated `/api/demo/*` helpers are separate fixture paths. |
| No exact `verification_status`, `real_case_can_close` or `simulated` rendering | Show those returned fields, missing proof, uncertainty and source references. Workflow status must not override the ProofGap badge. |
| `/api/integrations/elevenlabs/summarize` expects `audio_base64` | POST `/api/cases/{id}/explain-audio`; handle `audio_available`, `text`, `verification_status`, `simulated`, and on success `audio_url`, `expires_in`, `cached`. Failure adds `error_code` and omits URL fields. |
| Gmail draft/send and seller-bot controls | Exclude from this read-only/unsent jury path. Approval records a decision and `sent:false`; no sending is authorized. |
| n8n daily schedule reads `/api/state`, selects `cases[0]`, POSTs `/api/integrations/n8n/callback` using `X-N8N-Secret` | Replace with the backend due-job endpoint `POST /api/internal/followups/run`, header `X-Service-Token`, JSON `{ "request_id": "jury-run-001", "limit": 25 }`. It selects due jobs server-side. Retry the same request ID for the same run; use a new ID for a new schedule event. |
| n8n example has no failure branch/backoff/error alert | Add the agreed failure handling and credential reference. Keep Gmail OAuth and user JWTs out of n8n; do not connect n8n to stdio MCP. |

Playback: show a loading state, prevent repeated clicks, keep text and simulation visible, and set the HTML audio source to the returned URL only when available. Re-POST the authenticated audio route after expiry. Do not log signed URLs or retain them in durable client storage. The current main frontend does not implement this contract. A full browser-to-backend demo and actual scheduled n8n run remain unverified.

## Current GitHub Actions and Docker review

Main's `.github/workflows/deploy-aws.yml` triggers on main pushes and manual dispatch. It uses Python 3.11, installs `requirements.txt`, and executes `python -m unittest discover -s tests -v`. It then configures long-lived AWS key secrets, deploys CloudFormation with zero desired tasks, builds/pushes an ECR `latest` image, scales to one and waits for ECS stability.

| Check | Finding |
| --- | --- |
| Python | 3.11 meets the SDK floor; this host's final regressions use Python 3.12.16. A successful CI 3.11 run is still required. |
| Dependencies | Main lacks Member 3's auth/ORM/migration/storage dependencies and the pinned Gemini SDK. Resolve the reviewed union first. |
| Database | No PostgreSQL CI service, isolated `TEST_DATABASE_URL`, migration command or migration assertion. New backend tests would error rather than test the intended lifecycle. |
| Critical tests | Simple discovery leaves Member 1's worktree/component and HTTP/audio gates skipped unless explicitly configured. Existing opt-in provider tests skip without flags; keep those flags unset. |
| Test safety | Set fixture modes, blank provider/storage config and a disposable database. Do not inject deployment secrets into PR testing. |
| Docker | Python 3.11 and non-root runtime are appropriate. It copies backend, frontend and run.py only, omitting `alembic.ini`, `alembic/` and any provisioned RDS CA bundle. No migration release step exists. Docker is unavailable on this host, so no image build was claimed. |
| AWS release | Long-lived key secrets, mutable `latest` image, no approval environment in this workflow, and unverified deployment configuration. Recommend immutable image SHA tags, a reviewed migration job and protected deployment environment. |
| Execution evidence | Workflow configuration was inspected; no GitHub Actions run was triggered or established successful by this phase. No AWS action was performed. |

For the deployment job only, recommend GitHub OIDC with `id-token: write`, a narrowly scoped role, and a trust condition restricted to this repository and approved release branch/environment. Keep PR CI at `contents: read` with no OIDC token. Member 3 must approve workflow ownership and the separate AWS changes. [GitHub OIDC guidance](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)

### Exact CI-only workflow proposal (not installed)

Member 3 should review and place the following in `.github/workflows/ci.yml` **on a resolved integration candidate**. Missing backend/AI files intentionally fail the preflight; this is not a green check for an incomplete feature branch. The second checkout pins only the canonical Gmail comparison fixture. No test checkout is deployed. After review, pin action/image revisions to approved immutable digests and advance the fixture SHA only deliberately. [PostgreSQL service reference](https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers)

The separate temporary Member 1 package lets existing component tests load the canonical Member 2 adapter without accidentally importing a different checkout's module. Shared/backend tests run against the candidate itself. Two disposable databases are intentional: the shared health regression asserts `lifeanchor_test`, while the stricter Member 1 HTTP harness requires `lifeanchor_phase4_retest_test` on loopback port 55479. Do not weaken those guards to accept a production URL.

```yaml
name: LifeAnchor fixture CI (proposal)
on:
  pull_request:
  push:
    branches: [dev, 'feat/**', member-3]
permissions:
  contents: read
concurrency:
  group: fixture-ci-${{ github.ref }}
  cancel-in-progress: true
jobs:
  fixture-tests:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    services:
      postgres:
        image: postgres:17
        env:
          POSTGRES_USER: postgres
          POSTGRES_DB: lifeanchor_test
          POSTGRES_HOST_AUTH_METHOD: trust  # ephemeral CI service only
        ports: ['55479:5432']
        options: >-
          --health-cmd pg_isready --health-interval 5s
          --health-timeout 5s --health-retries 10
    env:
      APP_ENV: test
      GMAIL_MODE: demo
      LIFEANCHOR_GMAIL_MODE: fixture
      LIFEANCHOR_INTENT_MODE: fixture
      LIFEANCHOR_EVIDENCE_MODE: fixture
      PYTHONUTF8: '1'
      GEMINI_API_KEY: ''
      ELEVENLABS_API_KEY: ''
      S3_BUCKET: ''
      AWS_EC2_METADATA_DISABLED: 'true'
      DATABASE_URL: postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_test
      TEST_DATABASE_URL: postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_test
      LIFEANCHOR_PHASE4_M2_ROOT: ${{ github.workspace }}/_compat/m2
      LIFEANCHOR_PHASE4_M3_ROOT: ${{ github.workspace }}
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: actions/checkout@v4
        with:
          repository: VaibhavJX/LifeAnchor
          ref: 52da139a4eff00136da7380646690c35fbfb5d59
          path: _compat/m2
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - uses: actions/setup-node@v4
        with:
          node-version: '22'
      - name: Require reviewed integration sources and offline flags
        run: |
          test -f backend/auth.py
          test -f backend/ai/grounding.py
          test -f backend/services/elevenlabs_service.py
          test -f tests/test_combined_manual_workflow.py
          test -f tests/test_member1_hardening.py
          test -f alembic.ini
          python - <<'PY'
          import os
          assert not any(v == '1' for k, v in os.environ.items()
                         if k.startswith('LIFEANCHOR_RUN_LIVE'))
          PY
      - name: Install and check dependencies
        run: |
          python -m pip install -r requirements.txt
          python -m pip check
      - name: Create second disposable database and migrate both
        run: |
          python - <<'PY'
          import psycopg
          with psycopg.connect('host=127.0.0.1 port=55479 user=postgres dbname=lifeanchor_test', autocommit=True) as c:
              c.execute('CREATE DATABASE lifeanchor_phase4_retest_test')
          PY
          python -m alembic upgrade head
          python -m alembic current
          DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_phase4_retest_test python -m alembic upgrade head
      - name: Hardened Member 1 and canonical Gmail components
        run: |
          python - <<'PY'
          import os, shutil, pathlib
          stage = pathlib.Path(os.environ['RUNNER_TEMP']) / 'member1-suite'
          (stage / 'backend').mkdir(parents=True)
          (stage / 'backend/__init__.py').touch()
          shutil.copytree('backend/ai', stage / 'backend/ai')
          (stage / 'tests').mkdir()
          for p in pathlib.Path('tests').glob('test_member1_*.py'):
              shutil.copy2(p, stage / 'tests' / p.name)
          PY
          cd "$RUNNER_TEMP/member1-suite"
          python - <<'PY'
          import unittest
          suite = unittest.defaultTestLoader.discover('tests', pattern='test_member1_*.py')
          result = unittest.TextTestRunner(verbosity=2).run(suite)
          permitted = {'LiveIntentSmokeTests', 'LiveEvidenceSmokeTests', 'LiveNarrationSmokeTests',
                       'LiveCrossMemberSmoke', 'LiveGeminiHttpSmoke', 'LiveAudioSmoke',
                       'Member3ApiTests', 'AudioCompatibilityTests', 'EvidenceHttpHardeningTests'}
          unexpected = [t.id() for t, _ in result.skipped if t.__class__.__name__ not in permitted]
          assert result.testsRun >= 188 and not unexpected, unexpected
          raise SystemExit(not result.wasSuccessful())
          PY
      - name: Shared backend, auth, money, scheduler and audio
        env:
          PYTHONPATH: tests
        run: |
          python - <<'PY'
          import unittest
          names = ['test_combined_manual_workflow', 'test_auth', 'test_manual_workflow',
                   'test_lifeledger', 'test_proofgap_engine', 'test_scheduled_followups',
                   'test_elevenlabs_service', 'test_aws_storage', 'test_phase8_api', 'test_db']
          result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
          assert result.testsRun >= 64 and not result.skipped
          raise SystemExit(not result.wasSuccessful())
          PY
      - name: Require actual Member 1 HTTP and audio regressions
        env:
          PYTHONPATH: tests
          DATABASE_URL: postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_phase4_retest_test
          TEST_DATABASE_URL: postgresql+psycopg://postgres@127.0.0.1:55479/lifeanchor_phase4_retest_test
          LIFEANCHOR_PHASE4_M3_API: '1'
          LIFEANCHOR_PHASE5_API: '1'
          LIFEANCHOR_PHASE6_HTTP: '1'
        run: |
          python - <<'PY'
          import unittest
          names = ['test_member1_backend_compat.Member3ApiTests',
                   'test_member1_audio.AudioCompatibilityTests',
                   'test_member1_hardening.EvidenceHttpHardeningTests']
          result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
          assert result.testsRun >= 10 and not result.skipped
          raise SystemExit(not result.wasSuccessful())
          PY
      - name: Static frontend and n8n checks (not browser validation)
        run: |
          python - <<'PY'
          import json, pathlib, re, subprocess
          html = pathlib.Path('frontend/index.html').read_text(encoding='utf-8')
          for script in re.findall(r'<script[^>]*>(.*?)</script>', html, re.S | re.I):
              subprocess.run(['node', '--check', '--input-type=commonjs'], input=script, text=True, check=True)
          for root in ('n8n/workflows', 'deploy/n8n'):
              for p in pathlib.Path(root).glob('*.json'):
                  json.loads(p.read_text(encoding='utf-8'))
          assert not pathlib.Path('package.json').exists(), 'Member 4 must add the actual npm build/test steps'
          PY
      - name: Tracked secret-pattern and artifact checks
        run: |
          python - <<'PY'
          import pathlib, re, subprocess
          paths = subprocess.check_output(['git', 'ls-files', '-z']).decode().split('\0')
          pattern = re.compile(rb'AIza[0-9A-Za-z_-]{35}|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{35,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')
          bad = []
          for name in filter(None, paths):
              p = pathlib.Path(name)
              if (p.name == '.env' or (p.name.startswith('.env.') and p.name != '.env.example')
                  or p.suffix.lower() in {'.mp3', '.sqlite3'} or (p.is_file() and pattern.search(p.read_bytes()))):
                  bad.append(name)
          assert not bad, 'Review flagged file names only: ' + ', '.join(bad)
          PY
          git diff --check
```

The action versions above match established workflow versions; immutable pinning remains a maintainer task. No deployment step, provider credential or AWS identity is present. Add Member 4's real browser/API tests once supplied; JavaScript/JSON syntax checks do not substitute for them. The YAML parsed successfully with a temporary documentation-only parser, and all eight embedded Python blocks compiled. The proposed temporary-package component run was also exercised locally: 188 discovered, 169 passed, 19 expected skips, with no unexpected skipped class. This repeats existing tests and adds no distinct test count. The PowerShell demo block passed syntax parsing. This proposal has not executed on GitHub Actions and is not an installed workflow.

## Final local verification

| Run | Discovered | Passed | Failed assertions | Setup errors | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| Member 1 offline/component discovery | 188 | 169 | 0 | 0 | 19 |
| Shared backend/auth/ProofGap/scheduler/audio/database tests | 64 executed | 64 | 0 | 0 in those suites | 0 |
| Member 1 dedicated HTTP/audio, corrected database setup | 10 | 10 | 0 | 0 | 0 |

**243 distinct tests passed.** The 19 default skips consist of ten isolated HTTP/audio tests subsequently executed successfully and nine opt-in live tests deliberately unrun. Phase 7 adds four existing PostgreSQL checks to Phase 6's 239-pass scope. Tests ran on Python 3.12.16. The default run took 10.179 seconds; the dedicated ten-test HTTP run took 64.550 seconds. These are suite timings, not application latency.

The initial database-backed invocation also attempted the three Member 1 HTTP test classes using `lifeanchor_test`. All 64 shared tests passed, but the stricter Member 1 harness rejected that database in three `setUpClass` calls; the overall initial invocation therefore ended with three setup errors (340.004 seconds). Running the ten affected tests separately against `lifeanchor_phase4_retest_test` cleared those errors. No guard, assertion or application code was weakened. Both databases are on the same disposable loopback cluster, migrated through `932cfae0f419`; the cluster was stopped after testing.

Both inspected frontend scripts passed Node syntax checking, and main's three-node n8n example passed JSON parsing. No browser test, n8n execution, Docker build or GitHub Actions run was performed. `pip check` found no broken requirements. Phase 6's audit of the unchanged installed environment reported zero known advisories across 54 distributions; a new advisory query was not performed in this documentation phase. The existing Pydantic instance-`model_fields` warning remains a deprecation warning, not a confirmed vulnerability. Final credential-pattern and Git whitespace checks cover the Member 1 changes.

The historical live evidence remains scoped to its recorded revisions: intent 1.580 seconds, three email extractions 5.158 seconds, two explanation plans 2.973 seconds, component workflow 5.133 seconds, and HTTP case creation 9.401 seconds. Member 3 recorded successful live ElevenLabs synthesis and a repeat served by a local S3 double; no synthesis latency or live AWS validation was supplied. Phase 7 made zero paid calls.

## Remaining security and release decisions

| Classification | Finding / owner |
| --- | --- |
| Release blocker | Gate 1 shared auth, cross-owner isolation, RDS restart durability, mailbox binding/read-only grant, deployed secrets and real S3 privacy/expiry remain unverified. Member 2 + Member 3. |
| Release blocker | Branch conflicts and main frontend/n8n contracts require a reviewed integrated candidate. Member 3 + Member 4, with Member 1 AI review. |
| Release blocker | Current deployment/test/migration/environment definitions do not establish the new backend can deploy. Member 3. |
| Resolved in Member 3, integration requirement | Scoped MCP child environment and promised-date persistence exist at the frozen backend pin. The standalone Member 1 and main bridges must not replace that implementation. |
| Demo limitation / future improvement | Two simultaneous audio cache misses may synthesize twice. No in-flight guard exists. Member 3 can add a bounded worker-local owner/case/hash guard with a cache recheck; conditional upload remains the cross-worker safeguard. No new infrastructure is necessary. |
| Demo limitation / future improvement | Natural-case creation lacks a durable replay key after commit/response interruption. Avoid automatic retry; inspect owned cases first. Member 3 should add owner-scoped idempotency. Scheduled jobs have their own tested idempotency. |
| Demo limitation | Audio requires configured voice plus available storage. Text fallback is verified; live S3 and final frontend playback are pending. |

**Gate 1: PENDING. Gate 2: PASS for the local fixture HTTP lifecycle. Shared deployment and full main-frontend integration: NOT VERIFIED.** Member 1 is ready for reviewed integration and a clearly labeled API/fixture demonstration. This is not production readiness or a successful cloud-release claim.

## Messages for teammates

**Member 2:** “Frozen at 52da139. Canonical adapter/component checks pass. Please jointly reconcile `backend/mcp_bridge.py` and `gmail_demo.py` with Member 3, preserving the nine-field envelope, wrapper/source conflict rejection, missing authentication as null, server-supplied actor and scoped child environment. Keep fixture Gmail until Gate 1. Do not enrich the bank fixture with invented linkage or authentication.”

**Member 3:** “Frozen at 0b7a59d. Preserve your auth/PostgreSQL/ProofGap/115-second workflow, scoped bridge, promised-date persistence and audio/S3 services while integrating Member 1 65db6fa. Please own the six AI/dependency conflicts with Member 1 review and approve the proposed CI-only YAML. Add the reviewed migration/container/RDS CA and environment wiring before deploying; prefer restricted GitHub OIDC. Concurrent audio miss suppression and interrupted natural-case replay remain limited reliability work. Shared Gate 1 and real S3 verification are still pending.”

**Member 4:** “Use main 94cceab as the visual reference, but port to Member 3's Bearer-authenticated case routes, exact ProofGap/simulation fields, editable unsent approvals and signed-URL audio response. Replace the old n8n state/callback example with `POST /api/internal/followups/run`, `X-Service-Token`, stable request_id per retry and limit. Exclude Gmail send/seller-bot controls from this demo. Supply browser/API playback checks and a timed, labeled fixture rehearsal; no full UI or live n8n success is currently claimed.”

## Phase history and handover

| Phase | Member 1 commit(s) |
| --- | --- |
| 0 schemas | `08ec191` |
| 1 intent | `d4cc8cf`; live timeout correction `5c88fd3` |
| 2 evidence | `85af51d` |
| 3 narration/drafts | `1c8933b`; local currency correction `c9450ed`; live report `dbbe7a8` |
| 4 integration | `57cf383`, `4e1de24`, live record `d0e072f`, focused HTTP `2141cf1` |
| 5 audio verification | `6058ba0` |
| 6 hardening | `65db6fa` |
| 7 readiness | This documentation commit; obtain its hash with `git log -1 --format=%H -- docs/MEMBER1_PHASE7_RELEASE.md` |

See [the jury guide](MEMBER1_JURY_GUIDE.md) for the architecture, exact interfaces, 13-step demo, fallbacks, speeches, questions, checklist and suggested shared README section. The README itself is unchanged. The contract's Phase 7 section is the current overview; older phase narratives remain historical records.

Local reproduction uses the pinned worktree procedure in [Phase 6](MEMBER1_PHASE6_HARDENING.md#reproduction), with the two database-specific runs described in the CI proposal. Do not run tests against production storage or enable `LIFEANCHOR_RUN_LIVE_*`. No further fetch is required for this baseline.
