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
DEFAULT_OPENAI_COMPAT_MODEL = "qwen2.5:7b-instruct"


def llm_is_configured() -> bool:
    """Return True when either an OpenAI-compatible endpoint (e.g. Ollama/Qwen) or Gemini is configured."""
    return bool(os.environ.get("LLM_BASE_URL", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip())


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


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


def _openai_compat_generate(
    prompt: str,
    base_url: str,
    *,
    json_mode: bool = False,
    temperature: float = 0.2,
) -> tuple[str, str] | None:
    """Call an OpenAI-compatible /chat/completions endpoint (Ollama, vLLM, Qwen, etc.)."""
    model = os.environ.get("LLM_MODEL", DEFAULT_OPENAI_COMPAT_MODEL).strip() or DEFAULT_OPENAI_COMPAT_MODEL
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            if json_mode and resp.status_code in (400, 422):
                payload.pop("response_format", None)
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                return None
            text = resp.json()["choices"][0]["message"]["content"].strip()
            return (text, model) if text else None
    except Exception:
        return None


def _llm_generate(prompt: str, *, json_mode: bool = False, temperature: float = 0.2) -> tuple[str, str, str] | None:
    """Dispatch prompt to configured LLM provider (OpenAI-compatible/Qwen or Gemini)."""
    provider_pref = os.environ.get("LLM_PROVIDER", "auto").strip().lower()
    base_url = os.environ.get("LLM_BASE_URL", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if provider_pref != "gemini" and base_url:
        res = _openai_compat_generate(prompt, base_url, json_mode=json_mode, temperature=temperature)
        if res:
            return res[0], "openai_compat", res[1]

    if provider_pref != "openai_compat" and gemini_key:
        res = _gemini_generate(prompt, gemini_key, json_mode=json_mode, temperature=temperature)
        if res:
            return res[0], "gemini", res[1]

    return None


def analyze_email_meaning(
    subject: str,
    body: str,
    snippet: str = "",
    case_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify an email's meaning/intent for a LifeAnchor responsibility case."""
    if not llm_is_configured():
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

    res = _llm_generate(prompt, json_mode=True, temperature=0.1)
    if not res:
        return _rule_based_analyze(subject, body, snippet)
    raw_text, provider, used_model = res
    try:
        parsed = _extract_json_object(raw_text)
        intent = str(parsed.get("intent", "")).strip()
        if intent not in VALID_INTENTS:
            return _rule_based_analyze(subject, body, snippet)
        return {
            "intent": intent,
            "summary": str(parsed.get("summary", "")).strip()[:240] or "Email analyzed.",
            "analyzer": f"{provider}:{used_model}",
        }
    except Exception:
        return _rule_based_analyze(subject, body, snippet)


def generate_followup_draft(case: dict[str, Any], escalation_tier: int = 0) -> str | None:
    """Generate a tailored follow-up email body using the configured LLM (Qwen/OpenAI-compat or Gemini)."""
    if not llm_is_configured():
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
    res = _llm_generate(prompt, json_mode=False, temperature=0.2)
    return res[0][:3500] if res else None


def _rule_interpret_items(plugin_id: str, raw_payload: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[Any] = []
    for key in ("messages", "events", "orders", "items", "records", "tasks"):
        val = raw_payload.get(key)
        if isinstance(val, list):
            candidates = val
            break
    if not candidates and isinstance(raw_payload, dict) and raw_payload:
        candidates = [raw_payload]

    out: list[dict[str, Any]] = []
    for idx, item in enumerate(candidates[:15]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("subject") or item.get("summary") or f"{plugin_id} item #{idx+1}").strip()[:160]
        body = str(item.get("body") or item.get("description") or item.get("snippet") or "")
        analysis = _rule_based_analyze(title, body, str(item.get("snippet") or ""))
        cat = "appointment" if "calendar" in plugin_id else ("refund" if "refund" in f"{title} {body}".lower() else item.get("category") or "personal")
        out.append(
            {
                "source_ref": str(item.get("id") or f"{plugin_id}-{idx+1}"),
                "title": title if len(title) >= 3 else f"{plugin_id}: {title}",
                "category": cat,
                "merchant": str(item.get("merchant") or item.get("organizer") or item.get("from") or plugin_id),
                "order_id": item.get("order_id"),
                "amount": item.get("amount") if isinstance(item.get("amount"), int) else None,
                "due_at": item.get("due_at") or item.get("start"),
                "intent": analysis["intent"],
                "summary": analysis["summary"],
                "interpreter": "rules",
            }
        )
    return out


def interpret_mcp_payload(
    plugin_id: str,
    tool_name: str,
    raw_payload: dict[str, Any],
) -> dict[str, Any]:
    """Use configured LLM (Qwen/OpenAI-compat or Gemini) or deterministic fallback for MCP plugin output."""
    if not llm_is_configured():
        items = _rule_interpret_items(plugin_id, raw_payload)
        return {"items": items, "interpreter": "rules"}

    prompt = (
        f"You are LifeAnchor's universal MCP data interpreter.\n"
        f"Convert the raw JSON output from MCP plugin '{plugin_id}' (tool '{tool_name}') into normalized responsibility cases.\n"
        "Preserve most-recent-first order if dates exist. Do NOT invent order IDs, amounts, or dates that are absent.\n"
        f"Raw MCP output:\n{json.dumps(raw_payload)[:6000]}\n\n"
        'Return ONLY valid JSON: {"items": [{"source_ref": str, "title": str, "category": "refund"|"appointment"|"application"|"personal", '
        '"merchant": str, "order_id": str|null, "amount": int|null, "due_at": "YYYY-MM-DD"|null, '
        f'"intent": one of {list(VALID_INTENTS)}, "summary": str}}]}}'
    )
    res = _llm_generate(prompt, json_mode=True, temperature=0.1)
    if not res:
        return {"items": _rule_interpret_items(plugin_id, raw_payload), "interpreter": "rules"}
    raw_text, provider, used_model = res
    try:
        parsed = _extract_json_object(raw_text)
        items = parsed.get("items", [])
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        normalized = []
        for idx, it in enumerate(items[:15]):
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or f"{plugin_id} item #{idx+1}").strip()[:160]
            intent = str(it.get("intent") or "general_update").strip()
            if intent not in VALID_INTENTS:
                intent = "general_update"
            amt = it.get("amount")
            normalized.append(
                {
                    "source_ref": str(it.get("source_ref") or f"{plugin_id}-{idx+1}"),
                    "title": title if len(title) >= 3 else f"{plugin_id}: {title}",
                    "category": str(it.get("category") or "personal"),
                    "merchant": str(it.get("merchant") or plugin_id),
                    "order_id": str(it["order_id"]) if it.get("order_id") else None,
                    "amount": int(amt) if isinstance(amt, (int, float)) and not isinstance(amt, bool) else None,
                    "due_at": str(it["due_at"])[:10] if it.get("due_at") else None,
                    "intent": intent,
                    "summary": str(it.get("summary") or title)[:240],
                    "interpreter": f"{provider}:{used_model}",
                }
            )
        return {"items": normalized, "interpreter": f"{provider}:{used_model}"}
    except Exception:
        return {"items": _rule_interpret_items(plugin_id, raw_payload), "interpreter": "rules"}
