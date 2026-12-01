"""Private evidence and audio storage for a case already authorized by LifeLedger."""

import base64
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.proofgap.engine import EvidenceKind, SourceMode, VerificationStatus


MAX_URL_TTL = 900
MAX_AUDIO_BYTES = 2 * 1024 * 1024
_S3_BLOCK_FLAGS = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
_MODES = {mode.value for mode in SourceMode} | {"manual"}
_KINDS = {kind.value for kind in EvidenceKind}
_DECISIONS = {status.value for status in VerificationStatus}


class StorageError(Exception):
    """A safe storage failure, independent of AWS error messages."""


@dataclass(frozen=True)
class SignedDownload:
    url: str = field(repr=False)
    expires_in: int


def _uuid(value):
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo is not None else None


def _snapshot(case):
    evidence = []
    for item in case.get("evidence", ()):
        ref = _uuid(item.get("evidence_id"))
        if ref is not None and item.get("source_mode") in _MODES and item.get("type") in _KINDS:
            evidence.append({"evidence_id": ref, "source_mode": item["source_mode"], "type": item["type"],
                             "observed_at": _time(item.get("observed_at")), "event_at": _time(item.get("event_at"))})
    evidence.sort(key=lambda item: item["evidence_id"])
    saved_ids = {item["evidence_id"] for item in evidence}
    decisions = []
    previous = {}
    for event in case.get("timeline", ()):
        kind = event.get("kind")
        if kind not in {"verification", "evidence_verification"} or event.get("decision") not in _DECISIONS:
            continue
        timestamp = _time(event.get("time"))
        if timestamp is None:
            continue
        refs = (event.get("evidence_id"),) if kind == "evidence_verification" else event.get("evidence_ids", ())
        ids = sorted({_uuid(ref) for ref in refs} & saved_ids)
        decision = {"kind": kind, "decision": event["decision"], "evidence_ids": ids}
        if previous.get(kind) != decision:
            decisions.append({**decision, "at": timestamp})
            previous[kind] = decision
    if not evidence and not decisions:
        return None
    modes = {item["source_mode"] for item in evidence}
    fixture = case.get("source_type") == "Gmail fixture"
    default_mode = "live_gmail" if case.get("source_type") == "Gmail live" else "manual"
    mode = "fixture_demo" if fixture else ("mixed" if len(modes) > 1 else next(iter(modes), default_mode))
    return {"schema_version": 1, "case_id": case["id"], "source_mode": mode,
            "simulated": bool(case.get("simulated")) or fixture or "fixture_demo" in modes,
            "evidence": evidence, "decisions": decisions}


def evidence_snapshot_json(case):
    """Serialize the same minimized snapshot for download or private archival."""
    snapshot = _snapshot(case)
    if snapshot is None:
        return None
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"))


@lru_cache(maxsize=4)
def _s3_client(region):
    return boto3.session.Session().client(
        "s3", region_name=region,
        config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=5,
                      retries={"mode": "standard", "total_max_attempts": 2},
                      ignore_configured_endpoint_urls=True),
    )


def _http_status(error):
    return error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


class CaseStorage:
    """All operations derive keys from the same server-supplied owner and case."""

    def __init__(self, *, owner_id, case_id, client, bucket, ttl=MAX_URL_TTL, expected_owner=None):
        if (not isinstance(owner_id, UUID) or not isinstance(case_id, str)
                or re.fullmatch(r"LA-[0-9A-F]{8}", case_id) is None):
            raise StorageError("invalid_case_scope")
        if not 1 <= ttl <= MAX_URL_TTL:
            raise StorageError("storage_configuration")
        self._client = client
        self._bucket = bucket
        self._case_id = case_id
        self._ttl = ttl
        self._bucket_args = {"Bucket": bucket}
        if expected_owner:
            self._bucket_args["ExpectedBucketOwner"] = expected_owner
        self._prefix = f"lifeanchor/users/{owner_id}/cases/{case_id}"
        try:
            flags = self._client.get_public_access_block(**self._bucket_args).get("PublicAccessBlockConfiguration", {})
        except (ClientError, BotoCoreError):
            raise StorageError("storage_unavailable") from None
        if any(flags.get(flag) is not True for flag in _S3_BLOCK_FLAGS):
            raise StorageError("storage_not_private")

    @classmethod
    def open(cls, owner_id, case_id):
        bucket = os.getenv("S3_BUCKET", "").strip()
        if not bucket:
            raise StorageError("storage_not_configured")
        expected_owner = os.getenv("S3_EXPECTED_BUCKET_OWNER", "").strip()
        if expected_owner and re.fullmatch(r"[0-9]{12}", expected_owner) is None:
            raise StorageError("storage_configuration")
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        try:
            ttl = int(os.getenv("S3_PRESIGN_TTL_SECONDS", str(MAX_URL_TTL)))
            if not 1 <= ttl <= MAX_URL_TTL:
                raise ValueError
            client = _s3_client(region)
        except (ValueError, BotoCoreError):
            raise StorageError("storage_configuration") from None
        return cls(owner_id=owner_id, case_id=case_id, client=client, bucket=bucket, ttl=ttl,
                   expected_owner=expected_owner)

    def _key(self, kind, digest, suffix):
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise StorageError("invalid_object_digest")
        return f"{self._prefix}/{kind}/{digest}.{suffix}"

    def _head(self, key, *, checksum=False):
        try:
            return self._client.head_object(**self._bucket_args, Key=key,
                                            **({"ChecksumMode": "ENABLED"} if checksum else {}))
        except (ClientError, BotoCoreError):
            raise StorageError("storage_unavailable") from None

    def _put_if_absent(self, key, body, content_type, checksum):
        for attempt in range(2):
            try:
                self._client.put_object(**self._bucket_args, Key=key, Body=body, ContentType=content_type,
                                        ServerSideEncryption="AES256", CacheControl="private, no-store",
                                        ChecksumAlgorithm="SHA256", ChecksumSHA256=checksum, IfNoneMatch="*")
                return True
            except ClientError as exc:
                status = _http_status(exc)
                if status == 412:
                    return False
                if status != 409 or attempt == 1:
                    raise StorageError("storage_unavailable") from None
            except BotoCoreError:
                raise StorageError("storage_unavailable") from None

    def _sign(self, key):
        # The browser needs only the URL. ExpectedBucketOwner is checked on the
        # authenticated server calls and is not a required browser-side header.
        try:
            url = self._client.generate_presigned_url(
                "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=self._ttl, HttpMethod="GET",
            )
        except (ClientError, BotoCoreError):
            raise StorageError("storage_unavailable") from None
        return SignedDownload(url, self._ttl)

    def _verify_snapshot(self, key, checksum):
        head = self._head(key, checksum=True)
        if head.get("ContentType") != "application/json" or head.get("ChecksumSHA256") != checksum:
            raise StorageError("storage_integrity")

    def archive_evidence_snapshot(self, case):
        """Archive an allowlisted persisted snapshot, returning its SHA-256 hex digest."""
        if case.get("id") != self._case_id:
            raise StorageError("invalid_case_scope")
        snapshot = evidence_snapshot_json(case)
        if snapshot is None:
            return None
        body = snapshot.encode("utf-8")
        digest = sha256(body)
        checksum = base64.b64encode(digest.digest()).decode("ascii")
        key = self._key("evidence", digest.hexdigest(), "json")
        if not self._put_if_absent(key, body, "application/json", checksum):
            self._verify_snapshot(key, checksum)
        return digest.hexdigest()

    def provenance_url(self, digest):
        """Verify and sign a server-derived snapshot digest inside this case."""
        key = self._key("evidence", digest, "json")
        self._verify_snapshot(key, base64.b64encode(bytes.fromhex(digest)).decode("ascii"))
        return self._sign(key)

    def _sign_audio(self, key):
        head = self._head(key)
        length = head.get("ContentLength", 0)
        if head.get("ContentType") != "audio/mpeg" or not 0 < length <= MAX_AUDIO_BYTES:
            raise StorageError("storage_integrity")
        return self._sign(key)

    def cached_audio(self, narration_hash):
        """Look up and sign an existing private object for this case and voice."""
        key = self._key("audio", narration_hash, "mp3")
        try:
            # An exact prefix lookup distinguishes a cache miss from a denied
            # HeadObject when ListBucket is granted only for this prefix.
            found = self._client.list_objects_v2(**self._bucket_args, Prefix=key, MaxKeys=1)
        except (ClientError, BotoCoreError):
            raise StorageError("storage_unavailable") from None
        if not any(obj.get("Key") == key for obj in found.get("Contents", ())):
            return None
        return self._sign_audio(key)

    def upload_audio_and_sign(self, narration_hash, audio):
        """Publish the first completed MP3 to the cache and issue a signed GET."""
        if not isinstance(audio, bytes) or not 0 < len(audio) <= MAX_AUDIO_BYTES:
            raise StorageError("invalid_audio")
        key = self._key("audio", narration_hash, "mp3")
        checksum = base64.b64encode(sha256(audio).digest()).decode("ascii")
        if self._put_if_absent(key, audio, "audio/mpeg", checksum):
            return self._sign(key)
        return self._sign_audio(key)
