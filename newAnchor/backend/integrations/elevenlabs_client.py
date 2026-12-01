"""Optional ElevenLabs text-to-speech client for case voice summaries."""
from __future__ import annotations

import base64
from typing import Any

import httpx

from backend.config import Settings


class ElevenLabsNotConfiguredError(RuntimeError):
    """Raised when ElevenLabs is invoked without ELEVENLABS_API_KEY."""


def build_case_summary_text(case: dict[str, Any]) -> str:
    """Build a concise, neutral spoken summary from a LifeLedger case dict."""
    title = case.get("title", "Untitled responsibility")
    status = str(case.get("status", "open")).replace("_", " ")
    merchant = case.get("merchant")
    amount = case.get("amount")
    due_at = case.get("due_at")

    parts = [f"LifeAnchor case: {title}. Current status is {status}."]
    if merchant and amount is not None:
        parts.append(f"Merchant is {merchant} for amount {amount}.")
    elif merchant:
        parts.append(f"Merchant is {merchant}.")
    if due_at:
        parts.append(f"Expected due date is {due_at}.")
    return " ".join(parts)


def synthesize_voice_summary(
    text: str,
    settings: Settings,
    voice_id: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Synthesize speech audio via ElevenLabs API and return base64 MP3 payload."""
    if not settings.elevenlabs_enabled or not settings.elevenlabs_api_key:
        raise ElevenLabsNotConfiguredError(
            "ElevenLabs is not attached. Set ELEVENLABS_API_KEY to enable voice summaries."
        )

    target_voice = voice_id or settings.elevenlabs_voice_id
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{target_voice}"
    headers = {
        "xi-api-key": settings.elevenlabs_api_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "model_id": settings.elevenlabs_model_id,
    }

    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        audio_b64 = base64.b64encode(response.content).decode("ascii")

    return {
        "enabled": True,
        "voice_id": target_voice,
        "model_id": settings.elevenlabs_model_id,
        "content_type": "audio/mpeg",
        "audio_base64": audio_b64,
        "text": text,
    }
