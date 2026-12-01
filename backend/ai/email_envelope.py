"""Provisional PDF Gmail envelope validation and separate, immutable provenance.

This validates shape/consistency only. M2/M3 must supply the envelope server-side;
neither a From header nor authentication_results establishes authenticity here.
"""

import json
import re
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Mapping

from pydantic import TypeAdapter, ValidationError

from .grounding import has_unsafe_controls
from .schemas import SenderDomain


MAX_EMAIL_CHARS = 16000
_FIELDS = frozenset({"message_id", "from", "sender_domain", "subject", "date", "snippet", "body", "authentication_results", "source_mode"})
_DOMAIN = TypeAdapter(SenderDomain)


class EnvelopeError(ValueError):
    """Caller receives a static message, never validation inputs."""


@dataclass(frozen=True, repr=False)
class EmailProvenance:
    message_id: str
    source_mode: str
    email_date: str | None
    from_address: str | None
    sender_domain: str | None
    _authentication_json: str = field(repr=False)

    @property
    def authentication_results(self):
        return json.loads(self._authentication_json)  # Defensive copy; no nested mutable alias.

    def to_dict(self) -> dict:
        return {"message_id": self.message_id, "source_mode": self.source_mode,
                "date": self.email_date, "from": self.from_address,
                "sender_domain": self.sender_domain, "authentication_results": self.authentication_results}


@dataclass(frozen=True, repr=False)
class PreparedEmail:
    subject: str
    snippet: str
    body: str
    sender_domain: str | None
    provenance: EmailProvenance

    def untrusted_content(self) -> dict[str, str]:
        return {"subject": self.subject, "snippet": self.snippet, "body": self.body}

    def source_fields(self) -> tuple[str, str, str]:
        return self.subject, self.snippet, self.body


def _text(value, limit: int, *, nullable: bool = False) -> str | None:
    if nullable and value is None:
        return None
    if not isinstance(value, str) or len(value) > limit or has_unsafe_controls(value):
        raise EnvelopeError("Invalid or oversized Gmail envelope text.")
    return value


def prepare_email(email_data: Mapping[str, object]) -> PreparedEmail:
    if not isinstance(email_data, Mapping) or set(email_data) != _FIELDS:
        raise EnvelopeError("Gmail envelope must contain exactly the agreed nine fields.")
    email_data = dict(email_data)
    message_id = _text(email_data["message_id"], 200)
    if not re.fullmatch(r"[A-Za-z0-9._:-]+", message_id):
        raise EnvelopeError("Invalid Gmail message identifier.")
    if email_data["source_mode"] not in ("fixture_demo", "live_gmail"):
        raise EnvelopeError("Gmail source mode must be explicit and recognized.")
    domain = email_data["sender_domain"]
    try:
        if domain is not None:
            domain = _DOMAIN.validate_python(domain)
    except ValidationError:
        raise EnvelopeError("Invalid Gmail sender-domain metadata.") from None
    from_address = _text(email_data["from"], 512, nullable=True)
    if from_address is not None:
        addresses = getaddresses([from_address])
        if any(c in from_address for c in "\r\n") or len(addresses) != 1 or "@" not in addresses[0][1]:
            raise EnvelopeError("Invalid Gmail From metadata.")
        try:
            observed_domain = _DOMAIN.validate_python(addresses[0][1].rsplit("@", 1)[1])
        except ValidationError:
            raise EnvelopeError("Invalid Gmail From domain.") from None
        if domain is not None and observed_domain != domain:
            raise EnvelopeError("Gmail From and sender-domain metadata conflict.")
    email_date = _text(email_data["date"], 128, nullable=True)
    subject = _text(email_data["subject"], 500)
    snippet = _text(email_data["snippet"], 1000)
    body = _text(email_data["body"], 12000)
    if len(subject) + len(snippet) + len(body) > MAX_EMAIL_CHARS or not (subject.strip() or body.strip()):
        raise EnvelopeError("Gmail content is empty or exceeds its total size limit.")
    authentication = email_data["authentication_results"]
    if authentication is not None and not isinstance(authentication, (dict, str)):
        raise EnvelopeError("Authentication results must be JSON object, string or null.")
    try:
        auth_json = json.dumps(authentication, allow_nan=False, ensure_ascii=True)
    except (TypeError, ValueError, RecursionError):
        raise EnvelopeError("Invalid Gmail authentication metadata.") from None
    if len(auth_json) > 4000:
        raise EnvelopeError("Gmail authentication metadata exceeds its size limit.")
    if json.loads(auth_json) != authentication:
        raise EnvelopeError("Authentication metadata must preserve its JSON shape exactly.")
    provenance = EmailProvenance(message_id, email_data["source_mode"], email_date, from_address, domain, auth_json)
    return PreparedEmail(subject, snippet, body, domain, provenance)
