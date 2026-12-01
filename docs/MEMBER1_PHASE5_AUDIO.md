# Member 1 Phase 5 audio verification

The team branches were fetched once on December 1, 2026.

| Branch | Pinned commit |
| --- | --- |
| `feat/m1-gemini-voice` | `2141cf1d0e2e6cd40977655cf2c7b6fee1361788` |
| `feat/m2-gmail-qa` | `52da139a4eff00136da7380646690c35fbfb5d59` |
| `member-3` | `91d8f2a2002fb3d63f14d6cb581f62434d8bd73f` |

Phase 4's fixture-mode Gate 2 passed, including the owner's 9.401-second live
Gemini HTTP case creation smoke. This phase used the detached Member 3 checkout,
disposable loopback PostgreSQL, and fixture Gmail. Gate 1 and shared deployment
verification are pending. [Phase 4 result](MEMBER1_PHASE4_INTEGRATION.md#verification-and-gates)

## Implementation and compatibility

The authenticated `POST /api/cases/{case_id}/explain-audio` route loads the
owned case and latest persisted ProofGap decision from LifeLedger. It passes
the category and proof to Member 1's deterministic narrator, carrying the
case's simulation label forward. It uses the resulting text verbatim in the
response and on a synthesis request. The client supplies neither the text nor
an object key. Authentication and ownership are checked before voice or storage
calls.

| Existing signature | Contract |
| --- | --- |
| `generate_case_narration_text(case: object, gap_result: object) -> str` | Member 1 returns stable spoken text from the case category and authoritative ProofGap outcome. |
| `VoiceSettings.from_env()` | Member 3 loads and validates the voice and model IDs. |
| `VoiceSettings.narration_hash(self, text)` | Returns SHA-256 hex over voice ID, model ID, `mp3_44100_128`, and exact text. |
| `synthesize_narration(text, voice)` | Member 3's synchronous REST helper returns bounded MP3 bytes or raises a sanitized `SpeechError`. |
| `CaseStorage.open(cls, owner_id, case_id)` | Class method called as `CaseStorage.open(owner_uuid, case_ref)`. It accepts a UUID and a saved `LA-XXXXXXXX` case reference. |
| `CaseStorage.cached_audio(self, narration_hash)` | Returns `SignedDownload(url, expires_in)` on a hit or `None` on a miss. |
| `CaseStorage.upload_audio_and_sign(self, narration_hash, audio)` | Accepts MP3 bytes, conditionally stores the private object, and returns a signed GET URL. |

The existing REST path uses `httpx` with a 10-second client timeout, a
20-second elapsed-time check during chunk reads, and a 2 MiB limit. It requests
`mp3_44100_128`, validates the response MIME type and nonempty payload, and
routes failures to text-only mode. The cache is scoped by owner and case, and
the service signs the stored object on each hit for up to 900 seconds. The
conditional write retains the first successful object if writes race. Two
simultaneous misses can each start synthesis before either upload completes.

## Narration quality

Member 1 checked all seven statuses with and without simulation. Every sample
was stable across repeated calls and within 40 words. Tests supplied a
conflicting workflow status, private transaction and email fields, order
`1042`, and an INR amount. Narration used the deterministic outcome and
omitted those private details and identifiers as well as the supplied schedule.
Amounts and case identifiers are omitted from these spoken templates, so
pronunciation of those values does not enter the playback path.

| ProofGap status | Narrated meaning |
| --- | --- |
| `RETURN_ACKNOWLEDGED` | A source update was acknowledged and the outcome remains open. |
| `CLAIMED_PROCESSING` | Evidence indicates processing. Receipt remains unestablished. |
| `INSUFFICIENT_EVIDENCE` | Matching evidence is missing and the case is open. |
| `REJECTED_MATCH` | The reviewed evidence does not match the case. |
| `DISCREPANCY_FLAGGED` | Conflicting details require review. |
| `CREDIT_CORROBORATED` | A bank notice supports the link. The synthetic variant explicitly rules out real bank receipt and real case closure. |
| `USER_CONFIRMED_RESOLVED` | The owner confirmed the outcome. A simulated result cannot close a real case. |

For example, the simulated credit wording is “A simulated bank notice
corroborates your refund under ProofGap checks. It does not verify a real bank
receipt or close a real case.” Internship narration uses “internship
application.” Member 1 adjusted the user-confirmed internship wording to avoid
bank terminology. Refund wording is unchanged. The refund endpoint tests used
Member 3's pinned checkout and matched its response text to Member 1's helper
output for the saved decision.

## Verification results

| Suite | Discovered | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Member 1 regression discovery | 174 | 156 | 0 | 18 |
| Member 1 dedicated offline audio HTTP tests | 3 | 3 | 0 | 0 |
| Member 3 existing speech, S3 and audio HTTP suites | 10 | 10 | 0 | 0 |

The regression passes include the two new narration tests and the existing
seven-state ProofGap component exercise. Default discovery skips isolated HTTP
and opt-in live tests. The dedicated tests exercised the actual REST adapter
through an HTTPX mock and stored a two-frame synthetic MP3 in a local S3 double.
They covered cache miss and hit, one provider call across repeat requests, model
invalidation, fresh signing timestamps, and racing conditional uploads. The
stock Member 3 tests covered voice and narration invalidation, authorization,
owner/case isolation, archive failures, and privacy. Missing credentials,
invalid voice settings, timeouts, quota responses and S3 failure preserved
usable text and authoritative status. Dependency checks found no broken
requirements.

Member 3 reported that a restricted key generated an MP3 through the
authenticated route for a synthetic `RETURN_ACKNOWLEDGED` case on
December 1, 2026. The repeat request hit the local S3 test cache without a
second synthesis. The report did not include measured synthesis latency.
Phase 5 used that evidence and made zero paid calls. Actual bucket access,
IAM restrictions, cloud-cache reuse, direct-object denial and S3-enforced
expiry still need Member 3 verification. Local SigV4 tests verified the renewal
timestamp and requested lifetime. [Member 3's verification report](https://github.com/VaibhavJX/LifeAnchor/blob/91d8f2a2002fb3d63f14d6cb581f62434d8bd73f/docs/member-3-phase-8-storage-audio.md#verification)

## Voice configuration

Use the existing restricted server-side `ELEVENLABS_API_KEY` and approved
`ELEVENLABS_VOICE_ID` from Member 3. `ELEVENLABS_MODEL_ID` defaults to
`eleven_flash_v2_5`. ElevenLabs publishes Flash v2.5 and the synchronous REST
speech endpoint with the requested MP3 format.
[Model documentation](https://elevenlabs.io/docs/overview/models)
[Create speech API](https://elevenlabs.io/docs/api-reference/text-to-speech/convert)

If the team needs a clear English default, audition George, the default voice
used in ElevenLabs' integration guide, if it is available to the existing
account. Keep the current approved voice if it meets demo needs.
[ElevenLabs integration guide](https://elevenlabs.io/blog/text-to-speech-api-integration)

### Reproduction

Reuse the migrated local PostgreSQL database and pinned worktree from the
[Phase 4 setup](MEMBER1_PHASE4_INTEGRATION.md#run-the-live-gemini-http-smoke).
For the audio suites, leave the Gemini and audio live flags unset. From the
detached Member 3 checkout with `TEST_DATABASE_URL` set, run:

```powershell
$phase5Root = 'C:\Users\admin\Documents\LifeAnchor'
$phase5Python = Join-Path $phase5Root '.venv\phase4\Scripts\python.exe'
$env:LIFEANCHOR_PHASE4_M3_ROOT = (Get-Location).Path
$env:PYTHONUTF8 = '1'
$env:LIFEANCHOR_PHASE5_API = '1'
try {
    & $phase5Python -m unittest discover -s tests -p test_elevenlabs_service.py -v
    & $phase5Python -m unittest discover -s tests -p test_aws_storage.py -v
    & $phase5Python -m unittest discover -s tests -p test_phase8_api.py -v
    & $phase5Python -m unittest discover -s (Join-Path $phase5Root 'tests') -p test_member1_audio.py -k AudioCompatibilityTests -v
} finally {
    Remove-Item Env:LIFEANCHOR_PHASE5_API -ErrorAction SilentlyContinue
}
```

The opt-in smoke is reserved for a specific diagnosis. It uses one synthesis
through the real endpoint, measures synthesis time, checks complete MPEG
frames, and requires the second request to hit the local cache. If that check
is needed, use the team's existing approved configuration. For a temporary
PowerShell session, use a masked prompt for the existing secret if it is not
already injected. Start the same isolated PostgreSQL setup first.

```powershell
$setTemporaryVoiceKey = -not $env:ELEVENLABS_API_KEY
if ($setTemporaryVoiceKey) {
    $voiceSecret = Read-Host 'Existing restricted ElevenLabs key' -AsSecureString
    $env:ELEVENLABS_API_KEY = [System.Net.NetworkCredential]::new('', $voiceSecret).Password
    Remove-Variable voiceSecret
}
if (-not $env:ELEVENLABS_VOICE_ID) {
    $env:ELEVENLABS_VOICE_ID = Read-Host 'Approved ElevenLabs voice ID'
}
$env:LIFEANCHOR_PHASE5_API = '1'
$env:LIFEANCHOR_RUN_LIVE_AUDIO = '1'
try {
    & $phase5Python -m unittest discover -s (Join-Path $phase5Root 'tests') -p test_member1_audio.py -k test_live_existing_endpoint_with_local_cache -v
} finally {
    Remove-Item Env:LIFEANCHOR_RUN_LIVE_AUDIO, Env:LIFEANCHOR_PHASE5_API -ErrorAction SilentlyContinue
    if ($setTemporaryVoiceKey) { Remove-Item Env:ELEVENLABS_API_KEY }
}
```

## Member 4 playback handoff

Send `POST /api/cases/{case_id}/explain-audio` with the existing Bearer token
and an empty JSON object or no body. Use the case ID from the authenticated
case view. Identity failures return an HTTP error. A valid case can return
HTTP 200 with either shape.

| Field | Audio ready | Text fallback |
| --- | --- | --- |
| `audio_available` | `true` | `false` |
| `text` | Exact spoken narration | Narration or a message to review case details |
| `verification_status` | Saved ProofGap status | Saved status, or `null` if absent |
| `simulated` | boolean | boolean |
| `audio_url` | Short-lived signed HTTPS URL | Omitted |
| `expires_in` | Lifetime in seconds | Omitted |
| `cached` | boolean | Omitted |
| `error_code` | Omitted | `audio_unavailable` or `proofgap_unavailable` |

On a user click, show a loading state and disable duplicate clicks while the
request is pending. Show `text` and keep the verification badge and simulation
label visible. When audio is available, use `audio_url` as the HTML audio
source, with a visible Play control if autoplay is blocked. When the URL
expires or playback fails because of expiry, POST again with the current
session to obtain a newly signed URL. The frontend uses the signed URL
directly for playback and keeps it out of analytics and durable client storage.
On text fallback, keep the explanation visible and return the control to its
idle state.

## Member 3 handoff

Reuse the approved voice configuration and existing route. On an approved
test bucket, confirm Block Public Access and least-privilege IAM, owner/case
key isolation, direct unsigned GET denial, real signed GET success and expiry,
and cloud cache reuse without a second provider request. Carry the Member 1
internship wording adjustment forward when the team integrates the feature
branch. Cloud verification and Gate 1 remain pending.
