"""Canonical read-only Gmail MCP contract, schemas, and compatibility aliases."""

from __future__ import annotations

import os
import re
from email.utils import parseaddr
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
LIFEANCHOR_GMAIL_MODE_ENV = "LIFEANCHOR_GMAIL_MODE"
GMAIL_MODE_ENV = "GMAIL_MODE"
GMAIL_ACTOR_META_KEY = "lifeanchor/actor_id"
VALID_GMAIL_MODES: tuple[str, ...] = ("fixture", "demo", "live", "auto")
DEFAULT_SEARCH_RESULTS = 5
MAX_SEARCH_RESULTS = 5

CANONICAL_GMAIL_TOOLS: tuple[str, ...] = (
    "search_messages",
    "get_message",
    "get_thread",
)

CANONICAL_GMAIL_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_messages": {
        "description": "Search read-only Gmail messages matching a query",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SEARCH_RESULTS,
                    "default": DEFAULT_SEARCH_RESULTS,
                },
                "page_token": {"type": ["string", "null"], "default": None},
                "include_spam_trash": {"type": "boolean", "default": False},
            },
        },
    },
    "get_message": {
        "description": "Fetch a single normalized read-only Gmail message by message_id",
        "inputSchema": {
            "type": "object",
            "properties": {"message_id": {"type": "string"}},
            "required": ["message_id"],
        },
    },
    "get_thread": {
        "description": "Fetch a chronological thread of normalized read-only Gmail messages",
        "inputSchema": {
            "type": "object",
            "properties": {"thread_id": {"type": "string"}},
            "required": ["thread_id"],
        },
    },
}

GMAIL_ALIAS_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_emails": {
        "description": "Backward-compatible alias for search_messages",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "q": {"type": "string"},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SEARCH_RESULTS,
                    "default": DEFAULT_SEARCH_RESULTS,
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
                "page_token": {"type": ["string", "null"], "default": None},
                "include_spam_trash": {"type": "boolean", "default": False},
            },
        },
    },
    "get_email_details": {
        "description": "Backward-compatible alias for get_message",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "email_id": {"type": "string"},
                "id": {"type": "string"},
            },
        },
    },
}

DEMO_COMPAT_GMAIL_TOOLS: tuple[str, ...] = (
    "search_return_email",
    "check_refund_update",
)

GMAIL_TOOL_ALIASES: dict[str, str] = {
    "search_emails": "search_messages",
    "get_email_details": "get_message",
}

READONLY_GMAIL_TOOLS: frozenset[str] = frozenset(
    (*CANONICAL_GMAIL_TOOLS, *DEMO_COMPAT_GMAIL_TOOLS, *GMAIL_TOOL_ALIASES.keys())
)

_WRITE_KEYWORDS: tuple[str, ...] = (
    "send",
    "draft",
    "create",
    "insert",
    "update",
    "modify",
    "patch",
    "delete",
    "trash",
    "untrash",
    "remove",
    "label",
    "watch",
    "stop",
    "forward",
    "reply",
)


_DOMAIN_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TLD_RE = re.compile(r"[a-z][a-z0-9-]*")


def extract_sender_domain(from_header: str | None) -> str | None:
    """Extract lowercase ASCII sender domain from a From header, or None if unavailable/invalid."""
    if not isinstance(from_header, str) or not from_header.strip():
        return None
    _, addr = parseaddr(from_header)
    candidate = addr or from_header.strip()
    if "@" not in candidate:
        return None
    domain = candidate.rsplit("@", 1)[1].strip().lower()
    if not domain or len(domain) > 253:
        return None
    labels = domain.split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.fullmatch(lbl) for lbl in labels):
        return None
    if not _TLD_RE.fullmatch(labels[-1]):
        return None
    return domain


def _nonblank_or_none(value: Any, *, field_name: str = "field") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or null")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError(f"{field_name} contains invalid control characters")
    return value if value.strip() else None


def _text_or_empty(value: Any, *, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or null")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError(f"{field_name} contains invalid control characters")
    return value


def _validate_source_mode_consistency(source_mode: str, simulated: Any) -> None:
    if not isinstance(simulated, bool):
        raise ValueError("simulated must be a boolean")
    if source_mode in ("fixture", "fixture_demo") and not simulated:
        raise ValueError(
            f"Conflicting source_mode='{source_mode}' and simulated=False: "
            "fixture evidence must be marked simulated=True"
        )
    if source_mode in ("live", "live_gmail") and simulated:
        raise ValueError(
            f"Conflicting source_mode='{source_mode}' and simulated=True: "
            "live Gmail evidence must not be marked simulated=True"
        )


def to_gemini_source_mode(
    source_mode: str | None,
    *,
    simulated: Any = None,
) -> Literal["fixture_demo", "live_gmail"]:
    """Map internal source_mode/simulated flags to Member 1's source_mode labels."""
    if simulated is not None and not isinstance(simulated, bool):
        raise ValueError("simulated must be a boolean")

    if source_mode in ("fixture", "fixture_demo"):
        if simulated is False:
            _validate_source_mode_consistency(source_mode, simulated)
        return "fixture_demo"

    if source_mode in ("live", "live_gmail"):
        if simulated is True:
            _validate_source_mode_consistency(source_mode, simulated)
        return "live_gmail"

    if source_mode is None:
        if simulated is True:
            return "fixture_demo"
        if simulated is False:
            return "live_gmail"

    raise ValueError(f"Unsupported source_mode: {source_mode!r}")


class EmailAttachment(BaseModel):
    """Metadata for an email attachment (no binary payload in Phase 1 contract)."""

    model_config = ConfigDict(extra="forbid")

    attachment_id: str
    filename: str
    mime_type: str
    size_bytes: int = Field(ge=0)


class NormalizedEmail(BaseModel):
    """Normalized read-only email envelope shared across live and fixture modes."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    id: str
    message_id: str | None = None
    thread_id: str
    sender: str = Field(alias="from")
    sender_domain: str | None = None
    to: list[str] = Field(default_factory=list)
    subject: str = ""
    date: str = ""
    snippet: str = ""
    body_text: str = ""
    body: str | None = None
    labels: list[str] = Field(default_factory=list)
    has_attachments: bool = False
    attachments: list[EmailAttachment] = Field(default_factory=list)
    authentication_results: str | None = None
    source_mode: Literal["fixture", "live"]
    simulated: bool

    @model_validator(mode="after")
    def _populate_derived_contract_fields(self) -> "NormalizedEmail":
        _validate_source_mode_consistency(self.source_mode, self.simulated)
        if not self.message_id:
            self.message_id = self.id
        if self.sender_domain is None:
            self.sender_domain = extract_sender_domain(self.sender)
        if self.body is None:
            self.body = _nonblank_or_none(self.body_text, field_name="body_text")
        if self.authentication_results is not None and not self.authentication_results.strip():
            self.authentication_results = None
        return self


class GeminiEmailEnvelope(BaseModel):
    """Flat 9-field email envelope matching Member 1's docs/MEMBER1_CONTRACT.md."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    message_id: StrictStr
    sender: StrictStr | None = Field(default=None, alias="from")
    sender_domain: StrictStr | None = None
    subject: StrictStr = ""
    date: StrictStr | None = None
    snippet: StrictStr = ""
    body: StrictStr = ""
    authentication_results: StrictStr | dict[str, Any] | None = None
    source_mode: Literal["fixture_demo", "live_gmail"]


def to_gemini_email_envelope(email: NormalizedEmail | Mapping[str, Any]) -> dict[str, Any]:
    """Adapt a NormalizedEmail or Gmail MCP message dict into Member 1's 9-field payload."""
    data = email.model_dump(by_alias=True) if isinstance(email, NormalizedEmail) else dict(email)

    raw_id = data.get("message_id") if data.get("message_id") is not None else data.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError("Email envelope requires a non-empty id or message_id")

    raw_from = data.get("from") if "from" in data else data.get("sender")
    from_value = _nonblank_or_none(raw_from, field_name="from")

    raw_domain = data.get("sender_domain")
    if raw_domain is None:
        sender_domain = extract_sender_domain(from_value)
    elif not isinstance(raw_domain, str):
        raise ValueError("sender_domain must be a string or null")
    elif not raw_domain.strip():
        sender_domain = extract_sender_domain(from_value)
    else:
        sender_domain = extract_sender_domain(f"@{raw_domain.strip()}")
        if sender_domain is None:
            raise ValueError("Invalid sender_domain")

    raw_body = data.get("body") if "body" in data and data.get("body") is not None else data.get("body_text")

    raw_auth = data.get("authentication_results")
    if raw_auth is None:
        auth_results: str | dict[str, Any] | None = None
    elif isinstance(raw_auth, str):
        auth_results = raw_auth.strip() or None
    elif isinstance(raw_auth, dict):
        auth_results = raw_auth
    else:
        raise ValueError("authentication_results must be a string, JSON object, or null")

    raw_simulated = data["simulated"] if "simulated" in data else None

    envelope = GeminiEmailEnvelope(
        message_id=raw_id.strip(),
        sender=from_value,
        sender_domain=sender_domain,
        subject=_text_or_empty(data.get("subject"), field_name="subject"),
        date=_nonblank_or_none(data.get("date"), field_name="date"),
        snippet=_text_or_empty(data.get("snippet"), field_name="snippet"),
        body=_text_or_empty(raw_body, field_name="body"),
        authentication_results=auth_results,
        source_mode=to_gemini_source_mode(
            data.get("source_mode"),
            simulated=raw_simulated,
        ),
    )
    return envelope.model_dump(by_alias=True)


def adapt_gmail_result_for_gemini(result: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt search_messages/get_message/get_thread responses for Member 1's Gemini layer."""
    adapted = dict(result)
    expected_mode: Literal["fixture_demo", "live_gmail"] | None = None
    if "source_mode" in adapted or "simulated" in adapted:
        expected_mode = to_gemini_source_mode(
            adapted.get("source_mode"),
            simulated=adapted.get("simulated") if "simulated" in adapted else None,
        )
        adapted["source_mode"] = expected_mode

    def _adapt_item(item: NormalizedEmail | Mapping[str, Any]) -> dict[str, Any]:
        env = to_gemini_email_envelope(item)
        if expected_mode is not None and env["source_mode"] != expected_mode:
            raise ValueError(
                f"Conflicting item source_mode '{env['source_mode']}' inside '{expected_mode}' result"
            )
        return env

    if isinstance(adapted.get("messages"), list):
        adapted["messages"] = [_adapt_item(item) for item in adapted["messages"]]
    if adapted.get("message") is not None:
        adapted["message"] = _adapt_item(adapted["message"])
    if isinstance(adapted.get("thread"), Mapping):
        thread = dict(adapted["thread"])
        if isinstance(thread.get("messages"), list):
            thread["messages"] = [_adapt_item(item) for item in thread["messages"]]
        adapted["thread"] = thread
    return adapted


class NormalizedThread(BaseModel):
    """Chronological conversation thread of normalized messages."""

    model_config = ConfigDict(extra="forbid")

    id: str
    subject: str = ""
    message_count: int = Field(ge=0)
    messages: list[NormalizedEmail] = Field(default_factory=list)


class SearchMessagesResult(BaseModel):
    """Canonical result payload for `search_messages`."""

    model_config = ConfigDict(extra="forbid")

    query: str
    messages: list[NormalizedEmail] = Field(default_factory=list)
    result_size_estimate: int = Field(ge=0)
    next_page_token: str | None = None
    source_mode: Literal["fixture", "live"]
    simulated: bool

    @model_validator(mode="after")
    def _validate_mode(self) -> "SearchMessagesResult":
        _validate_source_mode_consistency(self.source_mode, self.simulated)
        return self


class GetMessageResult(BaseModel):
    """Canonical result payload for `get_message`."""

    model_config = ConfigDict(extra="forbid")

    found: bool
    message: NormalizedEmail | None = None
    source_mode: Literal["fixture", "live"]
    simulated: bool

    @model_validator(mode="after")
    def _validate_mode(self) -> "GetMessageResult":
        _validate_source_mode_consistency(self.source_mode, self.simulated)
        return self


class GetThreadResult(BaseModel):
    """Canonical result payload for `get_thread`."""

    model_config = ConfigDict(extra="forbid")

    found: bool
    thread: NormalizedThread | None = None
    source_mode: Literal["fixture", "live"]
    simulated: bool

    @model_validator(mode="after")
    def _validate_mode(self) -> "GetThreadResult":
        _validate_source_mode_consistency(self.source_mode, self.simulated)
        return self


def is_readonly_gmail_tool(name: str | None) -> bool:
    """Return True only for explicitly allowlisted read-only Gmail tools."""
    return isinstance(name, str) and name in READONLY_GMAIL_TOOLS


def is_likely_write_gmail_tool(name: str | None) -> bool:
    """Identify mutating/send Gmail tool names for clearer error diagnostics."""
    if not isinstance(name, str):
        return False
    lowered = name.strip().lower()
    return any(keyword in lowered for keyword in _WRITE_KEYWORDS)


def resolve_gmail_tool_call(name: str, args: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    """Resolve a read-only Gmail tool alias and normalize its arguments.

    Raises ValueError if the tool is not in the read-only allowlist.
    """
    if not is_readonly_gmail_tool(name):
        if is_likely_write_gmail_tool(name):
            raise ValueError(f"Gmail tool '{name}' is blocked: Gmail MCP bridge is strictly read-only")
        raise ValueError(f"Gmail tool '{name}' is not in the read-only Gmail allowlist")

    canonical_name = GMAIL_TOOL_ALIASES.get(name, name)
    normalized_args = dict(args or {})

    if canonical_name == "search_messages":
        if "query" not in normalized_args and "q" in normalized_args:
            normalized_args["query"] = normalized_args.pop("q")
        else:
            normalized_args.pop("q", None)
        if "max_results" not in normalized_args and "limit" in normalized_args:
            normalized_args["max_results"] = normalized_args.pop("limit")
        else:
            normalized_args.pop("limit", None)
    elif canonical_name == "get_message":
        if "message_id" not in normalized_args:
            if "email_id" in normalized_args:
                normalized_args["message_id"] = normalized_args.pop("email_id")
            elif "id" in normalized_args:
                normalized_args["message_id"] = normalized_args.pop("id")
    elif canonical_name == "get_thread":
        if "thread_id" not in normalized_args and "id" in normalized_args:
            normalized_args["thread_id"] = normalized_args.pop("id")

    return canonical_name, normalized_args


class LiveGmailUnavailableError(RuntimeError):
    """Raised when live Gmail mode is requested but unavailable (fail-closed)."""


def resolve_gmail_mode(
    mode: str | None = None,
    *,
    live_available: bool = False,
) -> Literal["fixture", "live"]:
    """Resolve LIFEANCHOR_GMAIL_MODE (or GMAIL_MODE) with safe fixture default and fail-closed live mode."""
    if mode is None:
        raw = os.environ.get(LIFEANCHOR_GMAIL_MODE_ENV, "").strip() or os.environ.get(GMAIL_MODE_ENV, "")
    else:
        raw = mode
    normalized = raw.strip().lower() or "fixture"

    if normalized not in VALID_GMAIL_MODES:
        raise ValueError(
            f"Invalid {LIFEANCHOR_GMAIL_MODE_ENV} '{raw}'. Expected one of: {', '.join(VALID_GMAIL_MODES)}"
        )

    if normalized in ("fixture", "demo"):
        return "fixture"

    if normalized == "live":
        if not live_available:
            raise LiveGmailUnavailableError(
                "Live Gmail mode is unavailable: live read-only Gmail adapter is not active "
                "or credentials are not configured; refusing to fall back to fixtures."
            )
        return "live"

    # normalized == "auto"
    return "live" if live_available else "fixture"


def validate_max_results(max_results: Any) -> int:
    """Validate conservative search_messages max_results bound (1..MAX_SEARCH_RESULTS)."""
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not (1 <= max_results <= MAX_SEARCH_RESULTS)
    ):
        raise ValueError(
            f"max_results must be an integer between 1 and {MAX_SEARCH_RESULTS}"
        )
    return max_results
