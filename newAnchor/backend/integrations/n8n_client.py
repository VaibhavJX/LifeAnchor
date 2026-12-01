"""Optional n8n webhook client for scheduled follow-up orchestration."""
from __future__ import annotations

from typing import Any

import httpx

from backend.config import Settings


class N8nNotConfiguredError(RuntimeError):
    """Raised when n8n is invoked without N8N_WEBHOOK_URL."""


def trigger_followup_workflow(
    case: dict[str, Any],
    settings: Settings,
    event: str = "followup_requested",
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Send a case follow-up payload to the configured n8n webhook URL."""
    if not settings.n8n_enabled or not settings.n8n_webhook_url:
        raise N8nNotConfiguredError(
            "n8n is not attached. Set N8N_WEBHOOK_URL to enable workflow triggers."
        )

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if settings.n8n_api_key:
        headers["X-N8N-API-KEY"] = settings.n8n_api_key

    payload = {
        "event": event,
        "case": {
            "id": case.get("id"),
            "title": case.get("title"),
            "category": case.get("category"),
            "status": case.get("status"),
            "amount": case.get("amount"),
            "order_id": case.get("order_id"),
            "merchant": case.get("merchant"),
            "due_at": case.get("due_at"),
        },
    }

    with httpx.Client(timeout=timeout) as client:
        response = client.post(settings.n8n_webhook_url, headers=headers, json=payload)
        response.raise_for_status()
        try:
            body: Any = response.json()
        except ValueError:
            body = {"raw": response.text}

    return {
        "enabled": True,
        "triggered": True,
        "status_code": response.status_code,
        "response": body,
    }
