"""Synthesize server-generated narration without returning provider credentials."""

import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic

import httpx


_OUTPUT_FORMAT = "mp3_44100_128"
_MAX_BYTES = 2 * 1024 * 1024


class SpeechError(Exception):
    """A safe failure that can be presented as a text-only response."""


@dataclass(frozen=True)
class VoiceSettings:
    voice_id: str
    model_id: str

    @classmethod
    def from_env(cls):
        voice = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
        model = os.getenv("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", voice) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", model):
            raise SpeechError("voice_unavailable")
        return cls(voice, model)

    def narration_hash(self, text):
        body = json.dumps([self.voice_id, self.model_id, _OUTPUT_FORMAT, text], separators=(",", ":"))
        return sha256(body.encode("utf-8")).hexdigest()


def synthesize_narration(text, voice):
    """Return bounded MP3 bytes for at most 40 words of authoritative narration."""
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key or not 0 < len(text.split()) <= 40:
        raise SpeechError("voice_unavailable")
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice.voice_id}"
    start = monotonic()
    audio = bytearray()
    try:
        with httpx.Client(timeout=10.0) as client, client.stream(
            "POST", url, params={"output_format": _OUTPUT_FORMAT},
            headers={"xi-api-key": api_key, "Accept": "audio/mpeg"}, json={"text": text, "model_id": voice.model_id},
        ) as response:
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "audio/mpeg":
                raise SpeechError("voice_invalid_response")
            for chunk in response.iter_bytes():
                if monotonic() - start > 20 or len(audio) + len(chunk) > _MAX_BYTES:
                    raise SpeechError("voice_invalid_response")
                audio.extend(chunk)
    except httpx.HTTPError:
        raise SpeechError("voice_unavailable") from None
    if not audio:
        raise SpeechError("voice_invalid_response")
    return bytes(audio)
