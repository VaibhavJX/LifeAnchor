"""Exercise the ElevenLabs HTTP adapter without calling the provider."""

import json
import os
import unittest
from unittest.mock import patch

import httpx

from backend.services.elevenlabs_service import SpeechError, VoiceSettings, synthesize_narration


class ElevenLabsAdapterTests(unittest.TestCase):
    def test_sends_only_authoritative_text_and_returns_audio(self):
        text = "Simulated evidence indicates the case remains open."
        voice = VoiceSettings("fixtureVoice", "eleven_flash_v2_5")

        def respond(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.host, "api.elevenlabs.io")
            self.assertEqual(request.url.path, "/v1/text-to-speech/fixtureVoice")
            self.assertEqual(request.url.params["output_format"], "mp3_44100_128")
            self.assertEqual(request.headers["xi-api-key"], "local-test-key")
            self.assertEqual(json.loads(request.content), {"text": text, "model_id": "eleven_flash_v2_5"})
            return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=b"local test MP3")

        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "local-test-key"}), \
                patch("backend.services.elevenlabs_service.httpx.Client", return_value=client):
            self.assertEqual(synthesize_narration(text, voice), b"local test MP3")
        self.assertNotEqual(voice.narration_hash(text), VoiceSettings("other", voice.model_id).narration_hash(text))

    def test_quota_wrong_content_type_and_empty_audio_have_safe_errors(self):
        cases = [
            (httpx.Response(429, text="private provider body"), "voice_unavailable"),
            (httpx.Response(200, text="private provider body"), "voice_invalid_response"),
            (httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=b""), "voice_invalid_response"),
        ]
        for response, code in cases:
            with self.subTest(code=code):
                client = httpx.Client(transport=httpx.MockTransport(lambda _: response))
                with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "local-test-key"}), \
                        patch("backend.services.elevenlabs_service.httpx.Client", return_value=client):
                    with self.assertRaisesRegex(SpeechError, f"^{code}$"):
                        synthesize_narration("Saved verification text.", VoiceSettings("fixtureVoice", "fixtureModel"))
