# Phase 8 private evidence storage and case audio

## Member 4 API

### Explain a case in audio

Send `POST /api/cases/{case_id}/explain-audio` with `Authorization: Bearer <access_token>` and an empty JSON object or no body. LifeAnchor reads the owned case and its persisted ProofGap result. The returned `text` is the short explanation used for speech. The first cache miss generates an MP3. Later requests for the same narration and voice get a fresh URL for the same private MP3.

```json
{
  "audio_available": true,
  "audio_url": "<presigned HTTPS GET URL>",
  "text": "Simulated evidence indicates your refund is being processed, but it does not establish the final outcome. The case remains open.",
  "expires_in": 900,
  "cached": false,
  "verification_status": "CLAIMED_PROCESSING",
  "simulated": true
}
```

Use `audio_url` as the source for the browser's audio player. When a link expires, call the LifeAnchor endpoint again to get a fresh link. Keep the returned verification badge and simulation label. S3 and ElevenLabs failures return HTTP `200` with text you can display immediately.

```json
{
  "audio_available": false,
  "text": "Simulated evidence indicates your refund is being processed, but it does not establish the final outcome. The case remains open.",
  "error_code": "audio_unavailable",
  "verification_status": "CLAIMED_PROCESSING",
  "simulated": true
}
```

`proofgap_unavailable` also returns text-only when there is no stored verification. Missing or invalid JWTs return `401`, another user's case returns `403`, an unknown case returns `404`, and fields supplied in the empty-body contract return `422`.

### Get the current evidence snapshot

Send `POST /api/cases/{case_id}/provenance` with the same Bearer JWT and an empty JSON object or no body. The response is `200 {"provenance_url":"<presigned HTTPS GET URL>","sha256":"<64 lowercase hexadecimal digits>","expires_in":900}`. A case with no archiveable evidence or decision returns `404`. Storage failure returns `503 storage_unavailable`. Ownership and request errors follow the audio endpoint. The client supplies only the case ID, and the server derives the object internally.

Both links are temporary bearer links. Keep them out of logs and shared messages. A new link requires case authorization. The AWS signing role's session expiry can shorten an issued link's lifetime. [AWS presigned URL expiration](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)

## Member 1 backend helpers

Use `backend.services.aws_storage.CaseStorage.open(owner_uuid, case_ref)` only after validation of the authenticated owner and case in LifeLedger. The first argument is the backend's `UUID` object and the second is the persisted `LA-XXXXXXXX` case reference. The resulting instance derives all keys inside that owner's case. Never forward an object path or hash supplied by a browser.

| Method | Contract |
| --- | --- |
| `archive_evidence_snapshot(case)` | Accepts the owned LifeLedger case with saved evidence and timeline. Returns lowercase SHA-256 hex, or `None` if there is nothing to archive. |
| `provenance_url(digest)` | Verifies the JSON object's checksum inside the case and returns `SignedDownload(url, expires_in)`. Pass the digest returned by the archive helper. |
| `cached_audio(narration_hash)` | Returns `SignedDownload` for an existing private MP3, or `None` for a cache miss. |
| `upload_audio_and_sign(narration_hash, audio_bytes)` | Conditionally stores the MP3 and returns `SignedDownload`. Concurrent uploads keep the first object. |

Helpers raise `StorageError` with a fixed code. `VoiceSettings.narration_hash(text)` includes the voice, model, output format and narration. The API uses Member 1's deterministic `generate_case_narration_text(case, proofgap)` and the ElevenLabs `synthesize_narration(text, voice)` adapter. The adapter accepts the resulting bounded text and returns MP3 bytes or raises `SpeechError`. It has no database or S3 access.

Provenance stores the case reference, local evidence UUIDs, evidence type and source mode, observation and event time, and the saved verification decisions with their UTC timestamps. It uses the evidence UUIDs from the authorized case to correlate with individual sources. Raw messages, quotes, sender and auth headers, transaction identifiers, credentials and free-text notes are excluded. The backend conditionally archives after case checks, receipt confirmations and successful scheduled runs. It collapses equal decisions and uses a content-addressed SHA-256 key. The provenance endpoint can rebuild the current snapshot with its decision history after an S3 failure. PostgreSQL remains the source of record. Conditional writes and checksum verification provide deduplication and integrity checking. Any claim of retention or immutability requires a separately configured and verified Object Lock policy. [S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html) · [S3 Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html)

## Manual AWS and ElevenLabs setup

1. In AWS S3, create or select a **general purpose** bucket in your backend region. In **Permissions**, enable all four **Block public access** settings for the bucket. Use **Bucket owner enforced** under Object Ownership and leave ACLs disabled. Under **Properties**, select the default S3-managed encryption **SSE-S3**. Keep the bucket accessible over HTTPS. The backend checks the bucket's four Block Public Access settings before using it. [Block Public Access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html) · [Object Ownership](https://docs.aws.amazon.com/AmazonS3/latest/userguide/about-object-ownership.html)
2. Attach the policy below to the backend's runtime role. On ECS, this is the task role. For local or external hosting, use a configured AWS profile or temporary credentials for an equivalent role. Replace every `YOUR_PRIVATE_BUCKET` with the selected bucket. The application authorizes each request in PostgreSQL before the role reads or signs objects under the derived case prefix. [Boto3 credential chain](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html) · [S3 IAM actions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_s3.html)
3. Set backend environment variables from your deployment configuration and secret store. Install the updated `requirements.txt` and restart the backend. The existing Phase 7 database migration head is sufficient.
4. With a synthetic account, create a demo refund and request its provenance URL. Download through the signed link and compare its SHA-256 with the response. The same object URL without the signing query should return `403`. Once the voice key is configured, request audio twice to confirm a cache hit, then retry the old URL after the signed expiration and request a fresh link through LifeAnchor. Do not log the signed download URLs.

| Environment variable | Value |
| --- | --- |
| `AWS_REGION` | Bucket region. Boto3 also accepts `AWS_DEFAULT_REGION` and the configured AWS profile. |
| `S3_BUCKET` | Private bucket name. Leave empty to disable storage. |
| `S3_EXPECTED_BUCKET_OWNER` | Optional 12-digit AWS account ID that owns the bucket. Set it to verify the bucket account on server calls. |
| `S3_PRESIGN_TTL_SECONDS` | Defaults to `900`. Configurable from `1` through `900`. |
| `AWS_PROFILE` | Optional local profile. Deployment can use a role or standard `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and temporary `AWS_SESSION_TOKEN` credentials. |
| `ELEVENLABS_API_KEY` | Server secret used to synthesize on a cache miss. |
| `ELEVENLABS_VOICE_ID` | ID of the available voice selected for LifeAnchor. |
| `ELEVENLABS_MODEL_ID` | Defaults to `eleven_flash_v2_5`. Audio format is `mp3_44100_128`. |

### Runtime role policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "VerifyBucketPrivacy",
      "Effect": "Allow",
      "Action": "s3:GetBucketPublicAccessBlock",
      "Resource": "arn:aws:s3:::YOUR_PRIVATE_BUCKET"
    },
    {
      "Sid": "FindExactAudioCacheEntry",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::YOUR_PRIVATE_BUCKET",
      "Condition": {
        "StringLike": {"s3:prefix": "lifeanchor/users/*/cases/*/audio/*.mp3"},
        "NumericLessThanEquals": {"s3:max-keys": 1}
      }
    },
    {
      "Sid": "ReadPrivateObjects",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": [
        "arn:aws:s3:::YOUR_PRIVATE_BUCKET/lifeanchor/users/*/cases/*/evidence/*.json",
        "arn:aws:s3:::YOUR_PRIVATE_BUCKET/lifeanchor/users/*/cases/*/audio/*.mp3"
      ]
    },
    {
      "Sid": "WriteNewPrivateObjects",
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": [
        "arn:aws:s3:::YOUR_PRIVATE_BUCKET/lifeanchor/users/*/cases/*/evidence/*.json",
        "arn:aws:s3:::YOUR_PRIVATE_BUCKET/lifeanchor/users/*/cases/*/audio/*.mp3"
      ],
      "Condition": {
        "Null": {"s3:if-none-match": "false"},
        "StringEquals": {"s3:x-amz-server-side-encryption": "AES256"}
      }
    }
  ]
}
```

The role needs only these scoped S3 permissions. An administrator can check the deployed bucket with `aws s3api get-public-access-block --bucket "$S3_BUCKET" --region "$AWS_REGION"`. Bucket policies can enforce conditional writes across additional principals if other writers share the bucket. [Enforcing conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes-enforce.html)

Local tests use PostgreSQL and LifeLedger MCP with simulated S3 and ElevenLabs responses. Botocore generates SigV4 URLs for tests of the requested expiry interval. A separate live check on December 1, 2026 used the authenticated LifeAnchor audio endpoint and a restricted ElevenLabs key to generate an MP3 for a synthetic refund case. The saved `RETURN_ACKNOWLEDGED` outcome was preserved. A repeated request used the local S3 test cache without another ElevenLabs call. Live AWS bucket access and S3-enforced URL expiry remain unverified. [ElevenLabs Create Speech API](https://elevenlabs.io/docs/api-reference/text-to-speech/convert)
