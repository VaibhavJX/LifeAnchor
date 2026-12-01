"""Read-only live Gmail REST + OAuth 2.0 adapter using `httpx`."""

from __future__ import annotations

import base64
import html
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.gmail_contract import (
    DEFAULT_SEARCH_RESULTS,
    GMAIL_READONLY_SCOPE,
    EmailAttachment,
    GetMessageResult,
    GetThreadResult,
    LiveGmailUnavailableError,
    NormalizedEmail,
    NormalizedThread,
    SearchMessagesResult,
    validate_max_results,
)

OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
OAUTH_TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
GMAIL_API_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
DEFAULT_HTTP_TIMEOUT = 5.0

REQUIRED_LIVE_ENV_VARS: tuple[str, ...] = (
    "GMAIL_CLIENT_ID",
    "GMAIL_CLIENT_SECRET",
    "GMAIL_REFRESH_TOKEN",
    "GMAIL_MAILBOX_OWNER_ID",
    "LIFEANCHOR_GMAIL_TEST_MAILBOX",
)

_FORBIDDEN_GMAIL_SCOPES: frozenset[str] = frozenset(
    {
        "https://mail.google.com/",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.insert",
        "https://www.googleapis.com/auth/gmail.labels",
        "https://www.googleapis.com/auth/gmail.settings.basic",
        "https://www.googleapis.com/auth/gmail.settings.sharing",
    }
)

_RATE_LIMIT_REASONS: frozenset[str] = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded"}
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


class GmailProviderError(RuntimeError):
    """Base error for live Gmail OAuth and REST provider failures."""


class GmailAuthError(GmailProviderError):
    """Raised when OAuth refresh or Gmail authentication fails."""


class GmailPermissionError(GmailProviderError):
    """Raised when Gmail permissions, scope, or mailbox owner checks fail."""


class GmailRateLimitError(GmailProviderError):
    """Raised when Google OAuth or Gmail API rate limits are exceeded."""


@dataclass(frozen=True)
class LiveGmailConfig:
    """Server-side OAuth and owner-binding configuration for live read-only Gmail."""

    client_id: str
    client_secret: str
    refresh_token: str
    mailbox_owner_id: str
    expected_mailbox: str

    @classmethod
    def missing_env_vars(cls) -> list[str]:
        return [name for name in REQUIRED_LIVE_ENV_VARS if not os.environ.get(name, "").strip()]

    @classmethod
    def from_env(cls) -> "LiveGmailConfig":
        missing = cls.missing_env_vars()
        if missing:
            raise LiveGmailUnavailableError(
                "Live Gmail mode is unavailable: missing required configuration "
                f"({', '.join(missing)})."
            )
        return cls(
            client_id=os.environ["GMAIL_CLIENT_ID"].strip(),
            client_secret=os.environ["GMAIL_CLIENT_SECRET"].strip(),
            refresh_token=os.environ["GMAIL_REFRESH_TOKEN"].strip(),
            mailbox_owner_id=os.environ["GMAIL_MAILBOX_OWNER_ID"].strip(),
            expected_mailbox=os.environ["LIFEANCHOR_GMAIL_TEST_MAILBOX"].strip(),
        )


def has_live_gmail_config() -> bool:
    """Return True only when all required server-side OAuth and owner bindings exist."""
    return len(LiveGmailConfig.missing_env_vars()) == 0


def _validate_resource_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required")
    cleaned = value.strip()
    if any(bad in cleaned for bad in ("/", "\\", "..", "?", "#", "&")):
        raise ValueError(f"Invalid {field_name}")
    return cleaned


def _extract_error_reason(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    if isinstance(err, dict):
        errors = err.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            reason = errors[0].get("reason")
            if isinstance(reason, str):
                return reason
        status = err.get("status")
        if isinstance(status, str):
            return status
    if isinstance(err, str):
        return err
    return ""


def _decode_b64url(data: Any) -> str:
    if not isinstance(data, str) or not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return ""
    return raw_bytes.decode("utf-8", errors="replace")


def _strip_html(raw_html: str) -> str:
    text = _HTML_TAG_RE.sub(" ", raw_html)
    return " ".join(html.unescape(text).split())


def _extract_body_and_attachments(
    payload: dict[str, Any],
) -> tuple[str, list[EmailAttachment]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[EmailAttachment] = []

    def walk(part: Any) -> None:
        if not isinstance(part, dict):
            return
        mime = str(part.get("mimeType") or "").lower()
        body = part.get("body") if isinstance(part.get("body"), dict) else {}
        filename = str(part.get("filename") or "").strip()
        attachment_id = body.get("attachmentId")

        if filename or (isinstance(attachment_id, str) and attachment_id):
            raw_size = body.get("size", 0)
            size_bytes = raw_size if isinstance(raw_size, int) and raw_size >= 0 else 0
            attachments.append(
                EmailAttachment(
                    attachment_id=str(attachment_id or ""),
                    filename=filename or "attachment",
                    mime_type=mime or "application/octet-stream",
                    size_bytes=size_bytes,
                )
            )
        else:
            decoded = _decode_b64url(body.get("data"))
            if decoded:
                if mime == "text/plain":
                    plain_parts.append(decoded)
                elif mime == "text/html":
                    html_parts.append(decoded)
                elif not part.get("parts") and not mime.startswith("multipart/"):
                    plain_parts.append(decoded)

        subparts = part.get("parts")
        if isinstance(subparts, list):
            for child in subparts:
                walk(child)

    walk(payload)
    if plain_parts:
        body_text = "\n".join(p.strip() for p in plain_parts if p.strip()).strip()
    elif html_parts:
        body_text = _strip_html("\n".join(html_parts))
    else:
        body_text = ""

    return body_text, attachments


def _normalize_date(internal_date: Any, date_header: str) -> str:
    if isinstance(internal_date, (str, int)) and str(internal_date).strip().isdigit():
        millis = int(str(internal_date).strip())
        dt = datetime.fromtimestamp(millis / 1000.0, tz=timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    if date_header:
        try:
            dt = parsedate_to_datetime(date_header)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except Exception:
            return date_header
    return ""


def normalize_gmail_message(raw: Any) -> NormalizedEmail:
    """Convert a Gmail REST Message resource into a NormalizedEmail contract object."""
    if not isinstance(raw, dict):
        raise GmailProviderError("Malformed Gmail message payload: expected object")

    msg_id = raw.get("id")
    thread_id = raw.get("threadId")
    if not isinstance(msg_id, str) or not msg_id.strip():
        raise GmailProviderError("Malformed Gmail message payload: missing id")
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise GmailProviderError("Malformed Gmail message payload: missing threadId")

    payload = raw.get("payload")
    if payload is None:
        payload = {}
    elif not isinstance(payload, dict):
        raise GmailProviderError("Malformed Gmail message payload: invalid payload object")

    raw_headers = payload.get("headers") or []
    if not isinstance(raw_headers, list):
        raise GmailProviderError("Malformed Gmail message payload: invalid headers list")

    headers: dict[str, str] = {}
    auth_results_values: list[str] = []
    for entry in raw_headers:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            header_name = entry["name"].strip().lower()
            header_value = str(entry.get("value") or "")
            headers[header_name] = header_value
            if header_name == "authentication-results" and header_value.strip():
                auth_results_values.append(header_value.strip())

    auth_results = "\n".join(auth_results_values) if auth_results_values else None

    to_raw = headers.get("to", "")
    recipients = [addr.strip() for addr in to_raw.split(",") if addr.strip()] if to_raw else []
    body_text, attachments = _extract_body_and_attachments(payload)

    raw_labels = raw.get("labelIds") or []
    labels = [str(lbl) for lbl in raw_labels if isinstance(lbl, str)] if isinstance(raw_labels, list) else []

    return NormalizedEmail.model_validate(
        {
            "id": msg_id,
            "message_id": msg_id,
            "thread_id": thread_id,
            "from": headers.get("from", ""),
            "to": recipients,
            "subject": headers.get("subject", ""),
            "date": _normalize_date(raw.get("internalDate"), headers.get("date", "")),
            "snippet": str(raw.get("snippet") or ""),
            "body_text": body_text,
            "labels": labels,
            "has_attachments": bool(attachments),
            "attachments": attachments,
            "authentication_results": auth_results,
            "source_mode": "live",
            "simulated": False,
        }
    )


def _validate_scope_string(scope_str: Any, *, source: str) -> None:
    """Fail closed unless scopes include gmail.readonly and zero broader mail scopes."""
    if not isinstance(scope_str, str) or not scope_str.strip():
        raise GmailPermissionError(f"{source} missing scope; failing closed")

    scopes = {s.strip() for s in scope_str.split() if s.strip()}
    gmail_scopes = {
        s
        for s in scopes
        if s in _FORBIDDEN_GMAIL_SCOPES
        or s.startswith("https://mail.google.com")
        or s.startswith("https://www.googleapis.com/auth/gmail.")
    }
    forbidden = sorted(s for s in gmail_scopes if s != GMAIL_READONLY_SCOPE)
    if forbidden:
        raise GmailPermissionError(
            "OAuth token includes forbidden non-readonly Gmail scopes: " + ", ".join(forbidden)
        )
    if GMAIL_READONLY_SCOPE not in gmail_scopes:
        raise GmailPermissionError(
            f"OAuth token missing required '{GMAIL_READONLY_SCOPE}' scope"
        )


class LiveGmailClient:
    """Read-only Gmail REST client backed by OAuth refresh and `httpx`."""

    def __init__(
        self,
        config: LiveGmailConfig,
        *,
        actor_id: str | None = None,
        http_client: httpx.Client | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self._config = config
        self._actor_id = actor_id
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout)
        self._access_token: str | None = None
        self._scopes_verified: bool = False
        self._verified_mailbox: str | None = None

    @classmethod
    def from_env(
        cls,
        *,
        actor_id: str | None = None,
        http_client: httpx.Client | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> "LiveGmailClient":
        return cls(
            LiveGmailConfig.from_env(),
            actor_id=actor_id,
            http_client=http_client,
            timeout=timeout,
        )

    def _ensure_actor_authorized(self) -> str:
        """Fail closed unless caller supplied an exact match for GMAIL_MAILBOX_OWNER_ID."""
        if not isinstance(self._actor_id, str) or not self._actor_id.strip():
            raise GmailPermissionError(
                "Live Gmail access denied: missing authenticated _meta['lifeanchor/actor_id']"
            )
        if self._actor_id != self._config.mailbox_owner_id:
            raise GmailPermissionError(
                "Live Gmail access denied: actor UUID does not match GMAIL_MAILBOX_OWNER_ID"
            )
        return self._actor_id

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "LiveGmailClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _verify_token_scopes(self, access_token: str) -> None:
        """Verify active access token scopes via OAuth tokeninfo (fail-closed)."""
        try:
            resp = self._client.get(
                OAUTH_TOKENINFO_URL,
                params={"access_token": access_token},
            )
        except httpx.TimeoutException as exc:
            raise GmailProviderError("OAuth scope verification request timed out") from exc
        except httpx.RequestError as exc:
            raise GmailProviderError(f"OAuth scope verification request failed: {exc}") from exc

        try:
            info = resp.json() if resp.content else {}
        except ValueError as exc:
            raise GmailProviderError("Malformed OAuth tokeninfo response: invalid JSON") from exc

        if resp.status_code >= 400:
            if resp.status_code == 429:
                raise GmailRateLimitError("OAuth tokeninfo rate limited (429)")
            if resp.status_code == 403:
                raise GmailPermissionError("OAuth tokeninfo forbidden (403)")
            if resp.status_code in (400, 401):
                raise GmailAuthError("OAuth tokeninfo rejected access token")
            raise GmailProviderError(f"OAuth tokeninfo failed ({resp.status_code})")

        if not isinstance(info, dict):
            raise GmailProviderError("Malformed OAuth tokeninfo response: expected object")

        _validate_scope_string(info.get("scope"), source="OAuth tokeninfo response")
        self._scopes_verified = True

    def _refresh_access_token(self) -> str:
        self._ensure_actor_authorized()
        try:
            resp = self._client.post(
                OAUTH_TOKEN_URL,
                data={
                    "client_id": self._config.client_id,
                    "client_secret": self._config.client_secret,
                    "refresh_token": self._config.refresh_token,
                    "grant_type": "refresh_token",
                },
            )
        except httpx.TimeoutException as exc:
            raise GmailProviderError("Gmail OAuth token request timed out") from exc
        except httpx.RequestError as exc:
            raise GmailProviderError(f"Gmail OAuth token request failed: {exc}") from exc

        try:
            data = resp.json() if resp.content else {}
        except ValueError as exc:
            raise GmailProviderError("Malformed OAuth token response: invalid JSON") from exc

        if resp.status_code >= 400:
            if resp.status_code == 429:
                raise GmailRateLimitError("Gmail OAuth token endpoint rate limited (429)")
            if resp.status_code == 403:
                raise GmailPermissionError("Gmail OAuth token refresh forbidden (403)")
            if resp.status_code in (400, 401):
                reason = _extract_error_reason(data)
                suffix = f" ({reason})" if reason else ""
                raise GmailAuthError(f"Gmail OAuth token refresh rejected{suffix}")
            raise GmailProviderError(f"Gmail OAuth token refresh failed ({resp.status_code})")

        if not isinstance(data, dict):
            raise GmailProviderError("Malformed OAuth token response: expected object")

        token = data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise GmailAuthError("Malformed OAuth token response: missing access_token")

        if "scope" in data and data["scope"] is not None:
            _validate_scope_string(data["scope"], source="OAuth token response")

        cleaned_token = token.strip()
        self._verify_token_scopes(cleaned_token)
        self._access_token = cleaned_token
        return self._access_token

    def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_not_found: bool = False,
        token: str | None = None,
    ) -> dict[str, Any] | None:
        bearer = token or self._access_token or self._refresh_access_token()
        url = f"{GMAIL_API_BASE_URL}{path}"
        try:
            resp = self._client.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {bearer}"},
            )
        except httpx.TimeoutException as exc:
            raise GmailProviderError("Gmail API request timed out") from exc
        except httpx.RequestError as exc:
            raise GmailProviderError(f"Gmail API request failed: {exc}") from exc

        if allow_not_found and resp.status_code == 404:
            return None

        try:
            data = resp.json() if resp.content else {}
        except ValueError as exc:
            raise GmailProviderError("Malformed Gmail API response: invalid JSON") from exc

        if resp.status_code >= 400:
            reason = _extract_error_reason(data)
            if resp.status_code == 401:
                raise GmailAuthError("Gmail API authentication failed (401)")
            if resp.status_code == 429:
                raise GmailRateLimitError("Gmail API rate limit exceeded (429)")
            if resp.status_code == 403:
                if reason in _RATE_LIMIT_REASONS:
                    raise GmailRateLimitError(f"Gmail API rate limit exceeded ({reason})")
                raise GmailPermissionError(
                    f"Gmail API permission denied ({reason or '403'})"
                )
            raise GmailProviderError(f"Gmail API error ({resp.status_code})")

        if not isinstance(data, dict):
            raise GmailProviderError("Malformed Gmail API response: expected object")
        return data

    def _ensure_authenticated_mailbox(self) -> str:
        """Verify actor UUID, OAuth token scopes, and synthetic mailbox identity."""
        self._ensure_actor_authorized()
        token = self._access_token or self._refresh_access_token()
        if not self._scopes_verified:
            self._verify_token_scopes(token)
        if self._verified_mailbox is not None:
            return self._verified_mailbox

        profile = self._get_json("/profile", token=token)
        email_address = profile.get("emailAddress") if isinstance(profile, dict) else None
        if not isinstance(email_address, str) or not email_address.strip():
            raise GmailProviderError("Malformed Gmail profile response: missing emailAddress")

        actual = email_address.strip()
        if actual.lower() != self._config.expected_mailbox.lower():
            raise GmailPermissionError(
                "Authenticated Gmail mailbox does not match LIFEANCHOR_GMAIL_TEST_MAILBOX"
            )

        self._verified_mailbox = actual
        return actual

    def search_messages(
        self,
        query: str = "",
        max_results: int = DEFAULT_SEARCH_RESULTS,
        page_token: str | None = None,
        include_spam_trash: bool = False,
    ) -> dict[str, Any]:
        """Search messages in the authorized read-only mailbox."""
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        max_results = validate_max_results(max_results)

        self._ensure_authenticated_mailbox()

        params: dict[str, Any] = {
            "maxResults": max_results,
            "includeSpamTrash": str(bool(include_spam_trash)).lower(),
        }
        if query.strip():
            params["q"] = query.strip()
        if page_token is not None:
            if not isinstance(page_token, str) or not page_token.strip():
                raise ValueError("Invalid page_token")
            params["pageToken"] = page_token.strip()

        listing = self._get_json("/messages", params=params) or {}
        raw_items = listing.get("messages")
        if raw_items is None:
            raw_items = []
        elif not isinstance(raw_items, list):
            raise GmailProviderError("Malformed Gmail search response: messages must be a list")

        normalized: list[NormalizedEmail] = []
        for item in raw_items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                raise GmailProviderError("Malformed Gmail search response: message entry missing id")
            msg_id = _validate_resource_id(item["id"], "message_id")
            raw_msg = self._get_json(
                f"/messages/{msg_id}",
                params={"format": "full"},
                allow_not_found=True,
            )
            if raw_msg is not None:
                normalized.append(normalize_gmail_message(raw_msg))

        estimate = listing.get("resultSizeEstimate")
        if isinstance(estimate, bool) or not isinstance(estimate, int) or estimate < 0:
            estimate = len(normalized)

        next_token = listing.get("nextPageToken")
        if next_token is not None and not isinstance(next_token, str):
            raise GmailProviderError("Malformed Gmail search response: invalid nextPageToken")

        result = SearchMessagesResult(
            query=query,
            messages=normalized,
            result_size_estimate=estimate,
            next_page_token=next_token,
            source_mode="live",
            simulated=False,
        )
        return result.model_dump(by_alias=True)

    def get_message(self, message_id: str) -> dict[str, Any]:
        """Fetch and normalize a single message by ID."""
        cleaned_id = _validate_resource_id(message_id, "message_id")
        self._ensure_authenticated_mailbox()

        raw_msg = self._get_json(
            f"/messages/{cleaned_id}",
            params={"format": "full"},
            allow_not_found=True,
        )
        message = normalize_gmail_message(raw_msg) if raw_msg is not None else None
        result = GetMessageResult(
            found=message is not None,
            message=message,
            source_mode="live",
            simulated=False,
        )
        return result.model_dump(by_alias=True)

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        """Fetch and chronologically normalize all messages in a thread."""
        cleaned_id = _validate_resource_id(thread_id, "thread_id")
        self._ensure_authenticated_mailbox()

        raw_thread = self._get_json(
            f"/threads/{cleaned_id}",
            params={"format": "full"},
            allow_not_found=True,
        )
        if raw_thread is None:
            result = GetThreadResult(
                found=False,
                thread=None,
                source_mode="live",
                simulated=False,
            )
            return result.model_dump(by_alias=True)

        raw_messages = raw_thread.get("messages")
        if not isinstance(raw_messages, list):
            raise GmailProviderError("Malformed Gmail thread response: missing messages list")

        messages = sorted(
            (normalize_gmail_message(m) for m in raw_messages),
            key=lambda item: item.date,
        )
        thread = NormalizedThread(
            id=str(raw_thread.get("id") or cleaned_id),
            subject=messages[0].subject if messages else "",
            message_count=len(messages),
            messages=messages,
        )
        result = GetThreadResult(
            found=True,
            thread=thread,
            source_mode="live",
            simulated=False,
        )
        return result.model_dump(by_alias=True)
