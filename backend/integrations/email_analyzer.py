"""Semantic email meaning analyzer (Gemini API when configured, deterministic fallback otherwise)."""
from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

VALID_INTENTS = (
    "refund_issued",
    "bank_credited",
    "return_accepted",
    "refund_denied",
    "delayed_or_pending",
    "general_update",
    "unrelated",
)


def _rule_based_analyze(subject: str, body: str, snippet: str) -> dict[str, Any]:
    text = f"{subject}\n{snippet}\n{body}".lower()
    if any(k in text for k in ("denied", "rejected", "declined", "not eligible", "ineligible", "cannot issue")):
        intent = "refund_denied"
        summary = "Merchant denied or rejected the refund request."
    elif any(k in text for k in ("credited to your account", "bank credited", "deposited to your", "amount credited")):
        intent = "bank_credited"
        summary = "Bank/payment notification indicates funds were credited."
    elif (
        any(k in text for k in ("refund issued", "refund has been issued", "refund processed", "refund initiated", "status: issued"))
        and "not yet issued" not in text
        and "once the refund is complete" not in text
    ):
        intent = "refund_issued"
        summary = "Merchant reports the refund has been issued/processed."
    elif any(k in text for k in ("delay", "delayed", "still under review", "investigating", "taking longer")):
        intent = "delayed_or_pending"
        summary = "Merchant reports a delay or ongoing review; refund not issued yet."
    elif any(k in text for k in ("return approved", "return accepted", "return request", "refund expected by")):
        intent = "return_accepted"
        summary = "Return accepted/approved; refund is still pending issuance."
    else:
        intent = "general_update"
        summary = snippet.strip()[:160] or subject.strip()[:160] or "General email update received."

    return {
        "intent": intent,
        "summary": summary,
        "analyzer": "rules",
    }


DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
FALLBACK_GEMINI_MODELS = ("gemini-flash-lite-latest", "gemini-flash-latest")


def _gemini_generate(prompt: str, api_key: str, *, json_mode: bool = False, temperature: float = 0.2) -> tuple[str, str] | None:
    """Call Gemini generateContent across configured + fallback models."""
    configured = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    candidates = [configured] + [m for m in FALLBACK_GEMINI_MODELS if m != configured]
    gen_cfg: dict[str, Any] = {"temperature": temperature}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"

    with httpx.Client(timeout=15.0) as client:
        for model in candidates:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                resp = client.post(
                    url,
                    params={"key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen_cfg},
                )
                if resp.status_code != 200:
                    continue
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                if text:
                    return text, model
            except Exception:
                continue
    return None


def analyze_email_meaning(
    subject: str,
    body: str,
    snippet: str = "",
    case_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify an email's meaning/intent for a LifeAnchor responsibility case."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return _rule_based_analyze(subject, body, snippet)

    ctx_str = json.dumps(
        {
            "title": (case_context or {}).get("title"),
            "order_id": (case_context or {}).get("order_id"),
            "amount": (case_context or {}).get("amount"),
            "merchant": (case_context or {}).get("merchant"),
        }
    )
    prompt = (
        "Classify the meaning of this email relative to the tracked responsibility case.\n"
        f"Case: {ctx_str}\n"
        f"Subject: {subject}\n"
        f"Snippet: {snippet}\n"
        f"Body:\n{body[:2500]}\n\n"
        f"Return ONLY valid JSON with keys: "
        f'"intent" (one of {list(VALID_INTENTS)}), '
        f'"summary" (1 concise sentence explaining what this email actually means for the user).'
    )

    res = _gemini_generate(prompt, api_key, json_mode=True, temperature=0.1)
    if not res:
        return _rule_based_analyze(subject, body, snippet)
    raw_text, used_model = res
    try:
        parsed = json.loads(re.sub(r"^```json|```$", "", raw_text).strip())
        intent = str(parsed.get("intent", "")).strip()
        if intent not in VALID_INTENTS:
            return _rule_based_analyze(subject, body, snippet)
        return {
            "intent": intent,
            "summary": str(parsed.get("summary", "")).strip()[:240] or "Email analyzed.",
            "analyzer": f"gemini:{used_model}",
        }
    except Exception:
        return _rule_based_analyze(subject, body, snippet)


def generate_followup_draft(case: dict[str, Any], escalation_tier: int = 0) -> str | None:
    """Generate a tailored follow-up email body using Gemini when GEMINI_API_KEY is set."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    tone = (
        "firm final notice mentioning formal payment dispute if unresolved within 48 hours"
        if escalation_tier >= 3
        else "formal SLA follow-up requesting the refund reference number and timeline"
        if escalation_tier == 2
        else "polite, concise status check-in"
    )
    prompt = (
        f"Write a short, clear follow-up email body (no subject line, under 120 words) with a {tone}.\n"
        f"Case details: {json.dumps({'title': case.get('title'), 'merchant': case.get('merchant'), 'order_id': case.get('order_id'), 'amount': case.get('amount'), 'due_at': case.get('due_at'), 'status': case.get('status'), 'evidence': case.get('evidence', [])[-2:]})}\n"
        "Only state facts present in the case details above. Do not invent dates, amounts, or tracking numbers."
    )
    res = _gemini_generate(prompt, api_key, json_mode=False, temperature=0.2)
    return res[0][:3500] if res else None
