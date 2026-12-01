"""Verify conditional private storage without AWS credentials or a cloud bucket."""

import base64
import json
import unittest
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.stub import ANY, Stubber

from backend.services.aws_storage import CaseStorage, StorageError


BUCKET = "lifeanchor-offline-test"
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
FLAGS = {flag: True for flag in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")}


def signing_client():
    return boto3.session.Session(
        aws_access_key_id="local-test-access", aws_secret_access_key="local-test-secret",
    ).client("s3", region_name="us-west-2", config=Config(signature_version="s3v4", ignore_configured_endpoint_urls=True))


def error(code, status, operation):
    return ClientError({"Error": {"Code": code, "Message": "private diagnostic"},
                        "ResponseMetadata": {"HTTPStatusCode": status}}, operation)


class MemoryS3:
    """Store test bytes in memory and let botocore generate real SigV4 query parameters."""

    def __init__(self):
        self.flags = FLAGS.copy()
        self.objects = {}
        self.calls = []
        self.signer = signing_client()
        self.fail = None

    def _call(self, name, **args):
        self.calls.append((name, args))
        if self.fail == name:
            raise error("AccessDenied", 403, name)

    def get_public_access_block(self, **args):
        self._call("public", **args)
        return {"PublicAccessBlockConfiguration": self.flags}

    def put_object(self, **args):
        self._call("put", **args)
        key, data = args["Key"], args["Body"]
        if args.get("IfNoneMatch") != "*":
            raise AssertionError("A write attempted to overwrite an object")
        if args["ChecksumSHA256"] != base64.b64encode(sha256(data).digest()).decode("ascii"):
            raise AssertionError("Upload checksum does not match its body")
        if key in self.objects:
            raise error("PreconditionFailed", 412, "PutObject")
        self.objects[key] = args
        return {}

    def head_object(self, **args):
        self._call("head", **args)
        value = self.objects.get(args["Key"])
        if value is None:
            raise error("NotFound", 404, "HeadObject")
        return {"ContentType": value["ContentType"], "ChecksumSHA256": value["ChecksumSHA256"],
                "ContentLength": len(value["Body"])}

    def list_objects_v2(self, **args):
        self._call("list", **args)
        return {"Contents": [{"Key": key} for key in sorted(self.objects)
                             if key.startswith(args["Prefix"])][:args["MaxKeys"]]}

    def generate_presigned_url(self, operation, **args):
        self._call("sign", operation=operation, **args)
        return self.signer.generate_presigned_url(operation, **args)


class AwsStorageTests(unittest.TestCase):
    def setUp(self):
        self.owner = uuid4()
        self.case_id = "LA-ABC12345"
        self.s3 = MemoryS3()
        self.addCleanup(self.s3.signer.close)

    def scope(self, *, owner=None, case_id=None, **kwargs):
        return CaseStorage(owner_id=owner or self.owner, case_id=case_id or self.case_id,
                           client=self.s3, bucket=BUCKET, **kwargs)

    def sample(self):
        ref = str(uuid4())
        return {
            "id": self.case_id, "source_type": "Gmail fixture", "title": "private title", "order_id": "private order",
            "evidence": [{"evidence_id": ref, "source_mode": "fixture_demo", "type": "merchant_refund_claim",
                          "observed_at": "2026-12-01T17:30:00+05:30", "event_at": None,
                          "source_ref": "raw-gmail-ref", "evidence_quote": "raw bank body",
                          "authentication_results": {"token": "private metadata"}}],
            "timeline": [{"kind": "verification", "decision": "CLAIMED_PROCESSING", "evidence_ids": [ref],
                          "time": NOW.isoformat(), "reason_code": "private code", "proofgap": {"raw": "private proof"}}],
        }

    def test_snapshot_minimizes_sorts_and_deduplicates_with_checksum(self):
        case = self.sample()
        storage = self.scope()
        first = storage.archive_evidence_snapshot(case)
        case["timeline"].append({**case["timeline"][0], "time": (NOW + timedelta(hours=1)).isoformat()})
        self.assertEqual(storage.archive_evidence_snapshot(case), first)
        self.assertEqual(len(self.s3.objects), 1)
        (key, value), = self.s3.objects.items()
        self.assertIn(f"/{self.owner}/cases/{self.case_id}/evidence/", key)
        self.assertEqual(sha256(value["Body"]).hexdigest(), first)
        self.assertEqual(value["ServerSideEncryption"], "AES256")
        self.assertEqual(value["CacheControl"], "private, no-store")
        self.assertNotIn("ACL", value)
        snapshot = json.loads(value["Body"])
        self.assertEqual(set(snapshot), {"case_id", "evidence", "decisions", "source_mode", "simulated", "schema_version"})
        self.assertEqual(snapshot["case_id"], self.case_id)
        ref = case["evidence"][0]["evidence_id"]
        self.assertEqual(snapshot["evidence"], [{"evidence_id": ref, "source_mode": "fixture_demo",
                                                "type": "merchant_refund_claim", "observed_at": NOW.isoformat(),
                                                "event_at": None}])
        self.assertEqual(snapshot["decisions"], [{"kind": "verification", "decision": "CLAIMED_PROCESSING",
                                                 "at": NOW.isoformat(), "evidence_ids": [ref]}])
        for discarded in ("raw bank body", "raw-gmail-ref", "private"):
            self.assertNotIn(discarded, value["Body"].decode())
        with patch("botocore.auth.get_current_datetime", return_value=NOW):
            download = storage.provenance_url(first)
        query = parse_qs(urlsplit(download.url).query)
        signed_at = datetime.strptime(query["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        signed_ttl = timedelta(seconds=int(query["X-Amz-Expires"][0]))
        self.assertEqual((download.expires_in, signed_at + signed_ttl), (900, NOW + timedelta(minutes=15)))
        self.assertEqual(query["X-Amz-SignedHeaders"], ["host"])

    def test_fail_closed_on_public_bucket_or_integrity_error(self):
        for flag in FLAGS:
            with self.subTest(flag=flag):
                self.s3.flags = {**FLAGS, flag: False}
                with self.assertRaisesRegex(StorageError, "^storage_not_private$"):
                    self.scope()
        self.s3.flags = FLAGS.copy()
        storage = self.scope()
        case = self.sample()
        digest = storage.archive_evidence_snapshot(case)
        next(iter(self.s3.objects.values()))["ChecksumSHA256"] = "corrupt-test-checksum"
        with self.assertRaisesRegex(StorageError, "^storage_integrity$"):
            storage.archive_evidence_snapshot(case)
        with self.assertRaisesRegex(StorageError, "^storage_integrity$"):
            storage.provenance_url(digest)
        self.assertFalse(any(call[0] == "sign" for call in self.s3.calls))
        self.s3.fail = "public"
        with self.assertRaisesRegex(StorageError, "^storage_unavailable$"):
            self.scope()

    def test_case_audio_and_evidence_are_isolated_and_first_audio_wins(self):
        mine = self.scope()
        other = self.scope(owner=uuid4())
        another_case = self.scope(case_id="LA-ABC12346")
        digest = mine.archive_evidence_snapshot(self.sample())
        for store in (other, another_case):
            with self.assertRaisesRegex(StorageError, "^storage_unavailable$"):
                store.provenance_url(digest)
        with self.assertRaisesRegex(StorageError, "^invalid_case_scope$"):
            another_case.archive_evidence_snapshot(self.sample())
        with self.assertRaisesRegex(StorageError, "^invalid_object_digest$"):
            mine.provenance_url("../../elsewhere.json")
        with self.assertRaisesRegex(StorageError, "^storage_configuration$"):
            self.scope(ttl=901)
        key = "a" * 64
        self.assertIsNone(mine.cached_audio(key))
        first = mine.upload_audio_and_sign(key, b"first test MP3")
        self.assertEqual(first.expires_in, 900)
        mine.upload_audio_and_sign(key, b"other simultaneous MP3")
        self.assertEqual(urlsplit(mine.cached_audio(key).url).path, urlsplit(first.url).path)
        self.assertIsNone(other.cached_audio(key))
        self.assertIsNone(another_case.cached_audio(key))
        (audio_key,) = [key for key in self.s3.objects if key.endswith(".mp3")]
        self.assertEqual(self.s3.objects[audio_key]["Body"], b"first test MP3")

    def test_boto_service_model_matches_conditional_put_and_retry(self):
        client = signing_client()
        self.addCleanup(client.close)
        case = self.sample()
        args = {"Bucket": BUCKET, "ExpectedBucketOwner": "111111111111"}
        expected = {**args, "Key": ANY, "Body": ANY, "ContentType": "application/json", "IfNoneMatch": "*",
                    "ChecksumAlgorithm": "SHA256", "ChecksumSHA256": ANY, "ServerSideEncryption": "AES256",
                    "CacheControl": "private, no-store"}
        with Stubber(client) as stub:
            stub.add_response("get_public_access_block", {"PublicAccessBlockConfiguration": FLAGS}, args)
            stub.add_client_error("put_object", service_error_code="ConditionalRequestConflict", http_status_code=409,
                                  expected_params=expected)
            stub.add_response("put_object", {}, expected)
            storage = CaseStorage(owner_id=self.owner, case_id=self.case_id, client=client, bucket=BUCKET,
                                  expected_owner=args["ExpectedBucketOwner"])
            self.assertEqual(len(storage.archive_evidence_snapshot(case)), 64)
            stub.assert_no_pending_responses()
