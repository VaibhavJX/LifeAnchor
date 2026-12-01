"""Verify the existing audio route with synthetic cases and isolated providers."""

import importlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Lock
from time import perf_counter
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx

from backend.ai.gemini_client import generate_case_narration_text
from test_member1_backend_compat import ApiHarness


RUN_AUDIO = os.environ.get("LIFEANCHOR_PHASE5_API") == "1"
MODEL = "eleven_flash_v2_5"
VOICE = "fixtureVoice"
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
# Two complete silent MPEG-1 Layer III frames at 44.1 kHz, 128 kbps.
MP3 = (bytes.fromhex("fffb9000") + bytes(413)) * 2

STATUS_WORDING = {
    "RETURN_ACKNOWLEDGED": ("acknowledged source update", "final outcome is not established"),
    "CLAIMED_PROCESSING": ("being processed", "does not establish the final outcome"),
    "INSUFFICIENT_EVIDENCE": ("not enough matching", "missing evidence does not mean it failed"),
    "REJECTED_MATCH": ("does not match", "remains open"),
    "DISCREPANCY_FLAGGED": ("flagged for review", "not resolved"),
    "CREDIT_CORROBORATED": ("bank notice corroborates",),
    "USER_CONFIRMED_RESOLVED": ("user-confirmed", "not bank-corroborated"),
}
RESOLVED = {"CREDIT_CORROBORATED", "USER_CONFIRMED_RESOLVED"}


class VoiceTextTests(unittest.TestCase):
    def test_all_seven_statuses_are_stable_private_and_simulation_aware(self):
        private = "source-private-marker"
        case = {"category": "refund", "status": "CREDIT_CORROBORATED", "order_id": "1042",
                "amount_minor": 249900, "currency": "INR", "due_at": "2026-12-30",
                "body": private, "item_name": "Headphones " + private}
        for status, phrases in STATUS_WORDING.items():
            for simulated in (False, True):
                with self.subTest(status=status, simulated=simulated):
                    proof = {
                        "verification_status": status, "case_open": status not in RESOLVED,
                        "simulated": simulated, "real_case_can_close": status in RESOLVED and not simulated,
                        "matched_evidence": [{"transaction_ref": private}],
                        "rejected_evidence": [{"body": private}],
                        "source_references": [{"source_ref": private}],
                        "residual_uncertainty": "Read the secret " + private + " at noon tomorrow.",
                    }
                    spoken = generate_case_narration_text(case, proof)
                    self.assertEqual(spoken, generate_case_narration_text(case, proof))
                    self.assertLessEqual(len(spoken.split()), 40)
                    text = spoken.lower()
                    self.assertEqual("simulated" in text, simulated)
                    for phrase in phrases:
                        self.assertIn(phrase, text)
                    for value in (private, "1042", "2499", "2,499", "₹", "2026-12-30", "noon", "tomorrow"):
                        self.assertNotIn(value, text)
                    if status == "CREDIT_CORROBORATED":
                        self.assertIn("does not verify a real bank receipt" if simulated
                                      else "does not claim direct bank-account verification", text)
                    if simulated and status in RESOLVED:
                        self.assertIn("cannot close a real case" if status == "USER_CONFIRMED_RESOLVED"
                                      else "or close a real case", text)

    def test_internship_uses_application_language_in_open_and_confirmed_cases(self):
        for status, phrase in (("INSUFFICIENT_EVIDENCE", "internship application outcome"),
                               ("USER_CONFIRMED_RESOLVED", "user-confirmed")):
            with self.subTest(status=status):
                text = generate_case_narration_text({"category": "application"}, {
                    "verification_status": status, "simulated": True,
                    "case_open": status not in RESOLVED, "real_case_can_close": False,
                })
                self.assertIn("internship application", text)
                self.assertIn(phrase, text)
                self.assertIn("simulated", text)
                for word in ("refund", "bank", "merchant"):
                    self.assertNotIn(word, text)


class AudioHttpHarness(ApiHarness):
    def setUp(self):
        super().setUp()
        storage_fixtures = importlib.import_module("test_aws_storage")
        self.s3 = storage_fixtures.MemoryS3()
        self.addCleanup(self.s3.signer.close)
        self.enterContext(patch.object(
            importlib.import_module("backend.services.aws_storage"), "_s3_client", return_value=self.s3,
        ))
        self.enterContext(patch.dict(os.environ, {
            "S3_BUCKET": storage_fixtures.BUCKET, "S3_EXPECTED_BUCKET_OWNER": "",
            "S3_PRESIGN_TTL_SECONDS": "900", "ELEVENLABS_VOICE_ID": VOICE, "ELEVENLABS_MODEL_ID": MODEL,
            "LIFEANCHOR_INTENT_MODE": "fixture", "LIFEANCHOR_EVIDENCE_MODE": "fixture",
        }))

    def open_refund(self):
        result = self.proof(self.create(), "RETURN_ACKNOWLEDGED")
        return f"/api/cases/{result['case_id']}/explain-audio", result["case"], result["proofgap"]

    def audio(self, path):
        http_response = self.client.post(path, headers=self.headers, json={})
        self.assertEqual(http_response.status_code, 200)
        self.assertEqual(http_response.headers["cache-control"], "no-store")
        return http_response.json()

    def assert_mp3(self, data):
        """Check two complete frames of the requested MP3 format after any ID3 tag."""
        offset = 0
        if data.startswith(b"ID3"):
            self.assertGreaterEqual(len(data), 10)
            tag_size = 0
            for byte in data[6:10]:
                self.assertLess(byte, 128)
                tag_size = (tag_size << 7) | byte
            offset = 10 + tag_size + (10 if data[5] & 0x10 else 0)
        for _ in range(2):
            header = data[offset:offset + 4]
            self.assertEqual(len(header), 4)
            self.assertTrue(header[0] == 0xFF and header[1] & 0xFE == 0xFA)
            self.assertEqual(header[2] & 0xFC, 0x90)
            offset += 417 + bool(header[2] & 0x02)
        self.assertLessEqual(offset, len(data))


@unittest.skipUnless(RUN_AUDIO, "Requires the isolated combined API and PostgreSQL")
class AudioCompatibilityTests(AudioHttpHarness):
    def test_actual_rest_payload_cache_hit_renewed_signature_and_model_invalidation(self):
        path, case, proof = self.open_refund()
        expected = generate_case_narration_text({"category": case["category"]}, proof)
        requests = []

        def respond(request):
            payload = json.loads(request.content)
            self.assertEqual(set(payload), {"text", "model_id"})
            self.assertEqual(payload["text"], expected)
            self.assertEqual(request.url.path, f"/v1/text-to-speech/{VOICE}")
            self.assertEqual(request.url.params["output_format"], "mp3_44100_128")
            requests.append(payload["model_id"])
            return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=MP3)

        def fake_client(*, timeout):
            self.assertEqual(timeout, 10.0)
            return real_client(transport=httpx.MockTransport(respond))

        real_client = httpx.Client
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "offline-test-key"}), \
                patch("backend.services.elevenlabs_service.httpx.Client", side_effect=fake_client), \
                patch("botocore.auth.get_current_datetime", return_value=NOW) as signing_clock:
            first = self.audio(path)
            signing_clock.return_value = NOW + timedelta(seconds=30)
            repeat = self.audio(path)
            self.assertEqual(requests, [MODEL])
            with patch.dict(os.environ, {"ELEVENLABS_MODEL_ID": "fixtureAlternateModel"}):
                alternate = self.audio(path)

        self.assertEqual(set(first), {"audio_available", "audio_url", "text", "expires_in", "cached",
                                     "verification_status", "simulated"})
        self.assertTrue(first["audio_available"] and repeat["audio_available"] and alternate["audio_available"])
        self.assertFalse(first["cached"])
        self.assertTrue(repeat["cached"])
        self.assertFalse(alternate["cached"])
        self.assertEqual(first["verification_status"], proof["verification_status"])
        self.assertTrue(first["simulated"])
        self.assertEqual(first["text"], expected)
        self.assertEqual(repeat["text"], expected)
        first_link, repeat_link, alternate_link = (
            urlsplit(payload["audio_url"]) for payload in (first, repeat, alternate)
        )
        self.assertTrue(first_link.path == repeat_link.path and alternate_link.path != first_link.path)
        first_query, repeat_query = map(parse_qs, (first_link.query, repeat_link.query))
        self.assertEqual(first_query["X-Amz-Date"], ["20261201T120000Z"])
        self.assertEqual(repeat_query["X-Amz-Date"], ["20261201T120030Z"])
        self.assertEqual(repeat_query["X-Amz-Expires"], ["900"])
        self.assertTrue(first_query["X-Amz-Signature"] != repeat_query["X-Amz-Signature"])
        self.assertEqual(requests, [MODEL, "fixtureAlternateModel"])
        objects = [obj for key, obj in self.s3.objects.items() if key.endswith(".mp3")]
        self.assertEqual(len(objects), 2)
        for item in objects:
            self.assertEqual(item["ContentType"], "audio/mpeg")
            self.assert_mp3(item["Body"])

    def test_voice_configuration_and_provider_failures_fall_back_to_saved_text(self):
        path, case, proof = self.open_refund()
        spoken = generate_case_narration_text({"category": case["category"]}, proof)
        expected = {"audio_available": False, "verification_status": proof["verification_status"],
                    "simulated": True, "text": spoken, "error_code": "audio_unavailable"}
        real_client = httpx.Client

        def transport(request):
            if fault == "timeout":
                raise httpx.ReadTimeout("private diagnostics", request=request)
            if fault in {"empty", "oversized"}:
                content = b"" if fault == "empty" else b"x" * (2 * 1024 * 1024 + 1)
                return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=content)
            provider_codes = {"credentials": 401, "quota": 429, "upstream": 503}
            return httpx.Response(provider_codes[fault], json={"detail": "private provider diagnostics"})

        for fault, config in (
            ("missing key", {"ELEVENLABS_API_KEY": ""}),
            ("invalid voice", {"ELEVENLABS_API_KEY": "offline-test-key", "ELEVENLABS_VOICE_ID": "../invalid"}),
            ("timeout", {"ELEVENLABS_API_KEY": "offline-test-key"}),
            *((fault, {"ELEVENLABS_API_KEY": "offline-test-key"})
              for fault in ("quota", "credentials", "upstream", "empty", "oversized")),
        ):
            calls = int(fault not in {"missing key", "invalid voice"})
            with self.subTest(fault=fault), patch.dict(os.environ, config), \
                    patch("backend.services.elevenlabs_service.httpx.Client",
                          side_effect=lambda **_: real_client(transport=httpx.MockTransport(transport))) as client:
                self.assertEqual(self.audio(path), expected)
                self.assertEqual(client.call_count, calls)
        self.assertFalse(any(key.endswith(".mp3") for key in self.s3.objects))
        read = self.client.get(path.removesuffix("/explain-audio"), headers=self.headers).json()
        self.assertEqual(read["proofgap"], proof)

    def test_concurrent_conditional_uploads_reuse_one_private_object(self):
        from backend.services.aws_storage import CaseStorage

        _, case, _ = self.open_refund()
        storage = CaseStorage.open(UUID(self.account["user"]["id"]), case["id"])
        digest = self.main.VoiceSettings(VOICE, MODEL).narration_hash("Synthetic case update.")
        self.assertIsNone(storage.cached_audio(digest))
        barrier = Barrier(2, timeout=5)
        lock = Lock()
        put_object = self.s3.put_object

        def guarded_put(**kwargs):
            barrier.wait()
            with lock:
                return put_object(**kwargs)

        payloads = (MP3, MP3 + MP3)
        with patch.object(self.s3, "put_object", side_effect=guarded_put) as put, \
                ThreadPoolExecutor(max_workers=2) as workers:
            signed = list(workers.map(lambda body: storage.upload_audio_and_sign(digest, body), payloads))
        self.assertEqual(put.call_count, 2)
        current = storage.cached_audio(digest)
        self.assertTrue(all(urlsplit(result.url).path == urlsplit(current.url).path for result in signed))
        objects = [obj["Body"] for key, obj in self.s3.objects.items() if key.endswith(".mp3")]
        self.assertEqual(len(objects), 1)
        self.assertIn(objects[0], payloads)


@unittest.skipUnless(RUN_AUDIO and os.environ.get("LIFEANCHOR_RUN_LIVE_AUDIO") == "1",
                     "Opt-in paid speech call for a specific diagnosis")
class LiveAudioSmoke(AudioHttpHarness):
    def setUp(self):
        existing_config = {name: os.environ.get(name, "") for name in
                           ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL_ID")}
        self.assertTrue(existing_config["ELEVENLABS_API_KEY"] and existing_config["ELEVENLABS_VOICE_ID"],
                        "Use an approved, existing server voice configuration in this session.")
        super().setUp()
        existing_config["ELEVENLABS_MODEL_ID"] = existing_config["ELEVENLABS_MODEL_ID"] or MODEL
        self.enterContext(patch.dict(os.environ, existing_config))

    def test_live_existing_endpoint_with_local_cache(self):
        path, _, proof = self.open_refund()
        synthesize = self.main.synthesize_narration
        timings = []

        def measured(text, voice):
            self.assertFalse(timings, "The repeat attempted a second paid synthesis")
            start = perf_counter()
            audio = synthesize(text, voice)
            timings.append(perf_counter() - start)
            self.assert_mp3(audio)
            return audio

        with patch.object(self.main, "synthesize_narration", side_effect=measured):
            first = self.audio(path)
            self.assertTrue(first["audio_available"], "The initial synthesis did not produce playable audio")
            repeat = self.audio(path)
        self.assertTrue(repeat["audio_available"])
        self.assertFalse(first["cached"])
        self.assertTrue(repeat["cached"])
        self.assertEqual(first["verification_status"], proof["verification_status"])
        self.assertTrue(first["simulated"])
        self.assertEqual(len(timings), 1)
        print(f"Live ElevenLabs synthesis seconds: {timings[0]:.3f}. Local cache repeat: hit.")
