"""Phase 8 HTTP routes with PostgreSQL, actual LifeLedger MCP, and offline providers."""

import json
import os
import unittest
from hashlib import sha256
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from auth_test_support import bearer, delete_account, new_account
from fastapi.testclient import TestClient
from sqlalchemy import delete
from test_aws_storage import BUCKET, MemoryS3

from backend.db import FollowupRun, transaction
from backend.main import app
from backend.services.elevenlabs_service import SpeechError


class StorageAudioApiTests(unittest.TestCase):
    def setUp(self):
        self.s3 = MemoryS3()
        self.addCleanup(self.s3.signer.close)
        modes = patch.dict(os.environ, {
            "S3_BUCKET": BUCKET, "S3_PRESIGN_TTL_SECONDS": "900", "S3_EXPECTED_BUCKET_OWNER": "",
            "ELEVENLABS_API_KEY": "", "ELEVENLABS_VOICE_ID": "testVoice", "ELEVENLABS_MODEL_ID": "eleven_flash_v2_5",
            "LIFEANCHOR_INTENT_MODE": "fixture", "LIFEANCHOR_EVIDENCE_MODE": "fixture", "GMAIL_MODE": "demo",
        })
        modes.start()
        self.addCleanup(modes.stop)
        storage = patch("backend.services.aws_storage._s3_client", return_value=self.s3)
        storage.start()
        self.addCleanup(storage.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.account = self.new_owner()
        self.auth = bearer(self.account)

    def new_owner(self):
        _, account = new_account(self.client)
        self.addCleanup(delete_account, account)
        return account

    def create(self, *, account=None, manual=False):
        headers = bearer(account or self.account)
        case = {"title": "Manual case"} if manual else {"prompt": "Track my ₹2,499 refund for order #1042"}
        result = self.client.post("/api/cases", headers=headers, json=case)
        self.assertEqual(result.status_code, 200, result.text)
        return "/api/cases/" + result.json()["case_id"]

    def run_job(self, case):
        job = self.client.post(case + "/followups", headers={**self.auth, "Idempotency-Key": uuid4().hex}, json={})
        self.assertEqual(job.status_code, 202)
        response = self.client.post("/api/internal/followups/run", json={"request_id": uuid4().hex},
                                    headers={"X-Service-Token": os.environ["INTERNAL_SERVICE_TOKEN"]})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.addCleanup(self.delete_run, UUID(result["request_id"]))
        self.assertEqual(result["jobs"], [{"job_id": job.json()["job_id"], "status": "succeeded"}])

    @staticmethod
    def delete_run(run_id):
        with transaction() as session:
            session.execute(delete(FollowupRun).where(FollowupRun.id == run_id))

    def audio(self, case, *, auth=None):
        return self.client.post(case + "/explain-audio", headers=auth or self.auth, json={})

    def test_ownership_is_checked_before_any_storage_or_speech_calls(self):
        path = self.create()
        other = bearer(self.new_owner())
        self.s3.calls.clear()
        with patch("backend.main.synthesize_narration") as speech:
            for suffix in ("/explain-audio", "/provenance"):
                url = path + suffix
                for headers, status in (({}, 401), (other, 403)):
                    result = self.client.post(url, headers=headers, json={})
                    self.assertEqual(result.status_code, status)
                invalid = self.client.post(url, headers=self.auth, json={"key": "a" * 64, "text": "secret marker"})
                self.assertEqual(invalid.status_code, 422)
                self.assertNotIn("secret marker", invalid.text)
            speech.assert_not_called()
        self.assertEqual(self.s3.calls, [])

    def test_snapshot_download_uses_saved_evidence_without_s3(self):
        self.s3.calls.clear()
        with patch.dict(os.environ, {"S3_BUCKET": ""}):
            path = self.create() + "/provenance"
            response = self.client.post(path, headers=self.auth, json={})
            self.assertEqual(response.status_code, 200, response.text)
            document = response.json()
            serialized = document["snapshot_json"]
            self.assertEqual(document["sha256"], sha256(serialized.encode("utf-8")).hexdigest())
            snapshot = json.loads(serialized)
            self.assertEqual(snapshot["source_mode"], "fixture_demo")
            self.assertTrue(snapshot["simulated"])
            self.assertTrue(snapshot["evidence"])
            self.assertEqual(snapshot["decisions"][0]["decision"], "RETURN_ACKNOWLEDGED")
            self.assertNotIn("raw_body", serialized)
            self.assertEqual(response.headers["cache-control"], "no-store")
            denied = self.client.post(path, headers=bearer(self.new_owner()), json={})
            self.assertEqual(denied.status_code, 403)
            empty = self.create(manual=True) + "/provenance"
            self.assertEqual(self.client.post(empty, headers=self.auth, json={}).status_code, 404)
        self.assertEqual(self.s3.calls, [])

    def test_voice_reuses_cache_only_within_same_case_and_voice(self):
        path = self.create()
        another_case = self.create()
        other_owner = self.new_owner()
        other_path = self.create(account=other_owner)
        with patch("backend.main.synthesize_narration", return_value=b"local MP3 fixture") as speech:
            first = self.audio(path)
            self.assertEqual(first.status_code, 200)
            data = first.json()
            self.assertTrue(data["audio_available"])
            self.assertFalse(data["cached"])
            self.assertEqual(data["verification_status"], "RETURN_ACKNOWLEDGED")
            self.assertTrue(data["simulated"])
            self.assertIn("Simulated evidence", data["text"])
            self.assertNotIn("1042", data["text"])
            self.assertEqual(speech.call_args.args[0], data["text"])
            self.assertEqual(data["expires_in"], 900)
            parsed = urlsplit(data["audio_url"])
            self.assertEqual(parse_qs(parsed.query)["X-Amz-Expires"], ["900"])
            self.assertIn("/" + self.account["user"]["id"] + "/cases/" + path.rsplit("/", 1)[1] + "/", parsed.path)
            self.assertEqual(first.headers["cache-control"], "no-store")
            self.assertTrue(self.audio(path).json()["cached"])
            self.assertEqual(speech.call_count, 1)
            self.assertFalse(self.audio(another_case).json()["cached"])
            self.assertFalse(self.audio(other_path, auth=bearer(other_owner)).json()["cached"])
            with patch.dict(os.environ, {"ELEVENLABS_VOICE_ID": "secondVoice"}):
                self.assertFalse(self.audio(path).json()["cached"])
            self.assertEqual(speech.call_count, 4)
            self.assertEqual(self.client.post(path + "/evidence/check", headers=self.auth).status_code, 200)
            updated = self.audio(path).json()
            self.assertEqual(updated["verification_status"], "CLAIMED_PROCESSING")
            self.assertFalse(updated["cached"])
            self.assertEqual(speech.call_count, 5)
        self.assertEqual(sum(key.endswith(".mp3") for key in self.s3.objects), 5)

    def test_proof_is_persisted_and_fallback_keeps_case_unchanged(self):
        path = self.create()
        manual = self.create(manual=True)
        before = self.client.get(path, headers=self.auth).json()
        with patch("backend.main.synthesize_narration", side_effect=SpeechError("private diagnostic")) as speech:
            unavailable = self.audio(path)
            self.assertEqual(unavailable.status_code, 200)
            self.assertEqual(unavailable.json()["error_code"], "audio_unavailable")
            self.assertFalse(unavailable.json()["audio_available"])
            self.assertNotIn("private diagnostic", unavailable.text)
            self.assertEqual(unavailable.json()["verification_status"], before["verification_status"])
            self.assertEqual(self.audio(manual).json()["error_code"], "proofgap_unavailable")
            self.assertEqual(speech.call_count, 1)
        with patch("backend.main.synthesize_narration") as speech:
            for failure in ("public", "list"):
                self.s3.fail = failure
                response = self.audio(path)
                self.assertEqual(response.json()["error_code"], "audio_unavailable")
                self.assertIn("Simulated evidence", response.json()["text"])
            speech.assert_not_called()
        self.s3.fail = "put"
        with patch("backend.main.synthesize_narration", return_value=b"local MP3 fixture"):
            self.assertFalse(self.audio(path).json()["audio_available"])
        after = self.client.get(path, headers=self.auth).json()
        self.assertEqual(after["proofgap"], before["proofgap"])
        self.assertEqual(after["timeline"], before["timeline"])

    def test_manual_and_scheduled_archives_are_deduplicated_and_can_recover(self):
        self.s3.fail = "put"
        path = self.create()
        self.assertEqual(len(self.s3.objects), 0)
        unavailable = self.client.post(path + "/provenance", headers=self.auth, json={})
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertNotIn("private diagnostic", unavailable.text)
        self.s3.fail = None
        snapshot = self.client.post(path + "/provenance", headers=self.auth, json={})
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(len(self.s3.objects), 1)
        self.assertEqual(snapshot.json()["expires_in"], 900)
        self.assertEqual(parse_qs(urlsplit(snapshot.json()["provenance_url"]).query)["X-Amz-Expires"], ["900"])

        self.s3.fail = "put"
        self.run_job(path)
        detail = self.client.get(path, headers=self.auth).json()
        self.assertEqual(detail["verification_status"], "CLAIMED_PROCESSING")
        self.assertEqual(len(self.s3.objects), 1)
        self.s3.fail = None
        recovered = self.client.post(path + "/provenance", headers=self.auth, json={})
        self.assertEqual(recovered.status_code, 200)
        self.assertNotEqual(recovered.json()["sha256"], snapshot.json()["sha256"])
        self.assertEqual(len(self.s3.objects), 2)
        self.run_job(path)
        manual = self.client.post(path + "/evidence/check", headers=self.auth, json={})
        self.assertEqual(manual.status_code, 200)
        self.assertEqual(len(self.s3.objects), 2)
        evidence = next(obj for key, obj in self.s3.objects.items() if recovered.json()["sha256"] in key)
        archived = json.loads(evidence["Body"])
        self.assertEqual([decision["decision"] for decision in archived["decisions"]],
                         ["RETURN_ACKNOWLEDGED", "CLAIMED_PROCESSING"])
        self.assertEqual(len(archived["evidence"]), 3)
        self.assertTrue(archived["simulated"])
