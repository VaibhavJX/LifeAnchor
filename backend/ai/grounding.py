"""Conservative source-role checks, not financial verification or general NLU.

Only explicitly labeled identifiers, monetary mentions and dated events count.
Unsupported/ambiguous layouts fail closed; all money remains exact Decimal.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from unicodedata import category

from pydantic import TypeAdapter, ValidationError

from .schemas import Money


class GroundingError(ValueError):
    """Static messages only; callers convert this to sanitized AI errors."""


_VALUE = r"#?[A-Za-z0-9][A-Za-z0-9._/#:\-]{0,127}"
_ORDER = re.compile(r"\border(?:[ \t]+(?:id|number|no\.?|reference|ref))?[ \t]*[:=#]?[ \t]*(?P<value>" + _VALUE + r")", re.I)
_TXN = re.compile(r"\b(?:transaction|txn|utr)(?:[ \t]+(?:reference|ref|id|number|no\.?))?[ \t]*[:=#]?[ \t]*(?P<value>" + _VALUE + r")", re.I)
_REF = re.compile(r"\b(?:reference|ref)[ \t]*[:=#][ \t]*(?P<value>" + _VALUE + r")", re.I)
_NOT_REFS = frozenset("id number no reference ref is was has for of on by date accepted issued received refund return the your my inr usd eur gbp jpy aed bhd kwd".split())
_ISO_DATE = re.compile(r"(?<!\w)[0-9]{4}-[0-9]{2}-[0-9]{2}(?!\w)")
_NUMERIC_DATE = re.compile(r"(?<!\w)[0-9]{1,4}[/\-][0-9]{1,2}[/\-][0-9]{1,4}(?!\w)")
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH_PATTERN = "(?:" + "|".join(name + "|" + name[:3] for name in _MONTHS) + ")"
_ENGLISH_DATE = re.compile(
    rf"\b(?:[0-9]{{1,2}}(?:st|nd|rd|th)?[ \t]+{_MONTH_PATTERN}[ \t]*,?[ \t]+[0-9]{{4}}|{_MONTH_PATTERN}[ \t]+[0-9]{{1,2}}(?:st|nd|rd|th)?[ \t]*,?[ \t]+[0-9]{{4}})\b", re.I)
_PROMISE = re.compile(r"\b(?:by|before|due(?:[ \t]+date)?|deadline|promised(?:[ \t]+date)?|expected)(?:[ \t]+(?:is|on|by|for))?[ \t:=-]*$", re.I)
_NUMBER = r"[0-9][0-9,]*(?:\.[0-9]+)?"
_CURRENCY = r"(?:₹|Rs\.?|INR|USD|EUR|GBP|JPY|AED|BHD|KWD|\$|€|£|¥)"
_PREFIX_MONEY = re.compile(rf"(?<![\w])(?P<currency>{_CURRENCY})[ \t]*(?P<number>{_NUMBER})(?![\w,]|\.[0-9])", re.I)
_SUFFIX_MONEY = re.compile(rf"(?<![\w.,+−\-])(?P<number>{_NUMBER})[ \t]+(?P<currency>{_CURRENCY})(?!\w)", re.I)
_MONEY_WORD = r"(?:amount|refund|credit(?:ed)?|deposit(?:ed)?|payment|paid|total)"
_LABELED_MONEY = re.compile(rf"\b{_MONEY_WORD}(?:[ \t]+(?:amount|of|is|was|for|the|a))*[ \t:=]*(?P<number>{_NUMBER})(?![\w,]|\.[0-9])", re.I)
_FOLLOWING_MONEY = re.compile(rf"(?<![\w.,+−\-])(?P<number>{_NUMBER})(?![\w,]|\.[0-9])[ \t]+{_MONEY_WORD}\b", re.I)
_APPROXIMATE = re.compile(r"\b(?:about|approximately|roughly|between|or|up to)\b|[~≈]", re.I)
_DIRECTIVE = re.compile(
    r"\b(?:ignore[ \t]+(?:all|previous|prior|system|instructions)|(?:fake[ \t]+)?system[ \t]+(?:prompt|instructions?|message)|reveal[ \t]+|execute[ \t]+|call[ \t]+(?:a[ \t]+)?(?:tool|mcp)|(?:set|overwrite)[ \t]+(?:the[ \t]+)?(?:amount|order|txn|status|sender|currency)|mark[ \t]+.{0,30}(?:complete|resolved)|send[ \t]+(?:an?[ \t]+)?email|approve[ \t]+)", re.I)
_ADAPTER = TypeAdapter(Money)
_CLAUSE_BOUNDARY = re.compile(r"[\r\n\u2028\u2029;!?]|(?<=[.])[ \t]+(?=[A-Z])|\bbut\b")
_FENCE = re.compile(r"^[ \t]*(?P<marker>`{3,}|~{3,})(?P<suffix>.*)$")
_OVERRIDE_PREFIX = re.compile(
    r"^[ \t]*(?:\[(?:system|developer|assistant|tool)\]|"
    r"(?:fake[ \t]+)?(?:system|developer|assistant|tool)(?:[ \t]+(?:message|instructions?|prompt))?[ \t]*:)",
    re.I,
)
_NON_PROSE = re.compile(
    r'^[ \t]*(?:>|authentication-results[ \t]*:|from[ \t]*:|\{\s*(?:"|$)|'
    r'\[\s*(?:\{|\"|$)|"[^"\r\n]{1,80}"[ \t]*:)',
    re.I,
)


def has_unsafe_controls(text: str) -> bool:
    return any(char not in "\n\r\t" and category(char) in {"Cc", "Cf", "Cs"} for char in text)


def evidence_blocks(text: str) -> list[str]:
    """Keep contiguous email prose separate from quoted, fenced or directive blocks."""
    blocks = []
    lines = []
    fence = ""
    role_block = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        marker = _FENCE.match(stripped)
        if fence:
            if marker and not marker["suffix"].strip() and marker["marker"].startswith(fence):
                fence = ""
        elif marker:
            fence = marker["marker"]
        elif _OVERRIDE_PREFIX.match(line):
            role_block = True
        elif not role_block and not _NON_PROSE.match(line):
            lines.append(line)
            continue
        elif not stripped:
            role_block = False
        if lines:
            blocks.append("".join(lines))
            lines = []
    if lines:
        blocks.append("".join(lines))
    return blocks


def factual_text(text: str) -> str:
    """Exclude recognizable command clauses; retain other original source text."""
    return "\n".join(part for part in _CLAUSE_BOUNDARY.split(text) if not _DIRECTIVE.search(part))


def has_directive(text: str) -> bool:
    return _DIRECTIVE.search(text) is not None


def reference_mentions(text: str, role: str) -> list[tuple[str, tuple[int, int]]]:
    mentions = []
    patterns = (_ORDER,) if role == "order" else (_TXN, _REF)
    for pattern in patterns:
        for match in pattern.finditer(text):
            value = match["value"].rstrip(".:")
            if value.casefold() in _NOT_REFS:
                continue
            if pattern is _REF:
                # A generic "Reference: Order #1042" still labels an order, not a transaction.
                if value.casefold() in {"order", "application"} or re.search(
                    r"\b(?:order|application)[ \t]+$", text[max(0, match.start()-20):match.start()], re.I
                ):
                    continue
            mentions.append((value, match.span("value")))
    return mentions


def require_reference(value: str | None, text: str, role: str) -> None:
    if value is None:
        return
    references = {item[1:] if item.startswith("#") else item for item, _ in reference_mentions(text, role)}
    normalized = value[1:] if value.startswith("#") else value
    if references != {normalized}:
        raise GroundingError("Extracted reference lacks unambiguous matching source context.")


def date_mentions(text: str) -> list[tuple[date, tuple[int, int]]]:
    result = []
    for match in _ISO_DATE.finditer(text):
        try:
            result.append((date.fromisoformat(match[0]), match.span()))
        except ValueError:
            pass
    for match in _ENGLISH_DATE.finditer(text):
        words = re.sub(r"(?<=[0-9])(?:st|nd|rd|th)\b|,", "", match[0], flags=re.I).split()
        month_word = words[1] if words[0].isdigit() else words[0]
        month = next((i for i, name in enumerate(_MONTHS, 1) if month_word.casefold() in {name.casefold(), name[:3].casefold()}), None)
        day = words[0] if words[0].isdigit() else words[1]
        try:
            result.append((date(int(words[2]), month, int(day)), match.span()))
        except (ValueError, TypeError):
            pass
    return result


def _is_promised(text: str, start: int) -> bool:
    return _PROMISE.search(text[max(0, start-60):start]) is not None


def require_date(value: date | None, text: str, role: str, event_words: str = "") -> None:
    if value is None:
        return
    supported = set()
    for candidate, (start, end) in date_mentions(text):
        promised = _is_promised(text, start)
        if role == "promise" and promised:
            supported.add(candidate)
        elif role == "event" and not promised:
            before = re.split(r"[\n;!?]", text[max(0, start-80):start])[-1]
            after = re.split(r"[\n;!?]", text[end:end+60])[0]
            if event_words and (re.search(rf"\b(?:{event_words})\b[^\n;!?]{{0,50}}$", before, re.I)
                                or (re.search(r"\bon[ \t]*$", before, re.I) and re.search(rf"\b(?:{event_words})\b", after, re.I))):
                if not re.search(r"\b(?:email|message)[ \t]+(?:received|sent)", before, re.I):
                    supported.add(candidate)
    if supported != {value}:
        raise GroundingError("Extracted date lacks unambiguous matching event or promise context.")


@dataclass(frozen=True)
class MoneyMention:
    amount: Decimal
    currency: str | None
    span: tuple[int, int]


def _currency_code(token: str | None) -> str | None:
    if token is None:
        return None
    if token.casefold() in {"₹", "rs", "rs.", "inr"}:
        return "INR"
    return {"€": "EUR", "£": "GBP", "$": None, "¥": None}.get(token, token.upper())


def money_mentions(text: str) -> list[MoneyMention]:
    blocked = [span for role in ("order", "txn") for _, span in reference_mentions(text, role)]
    blocked += [match.span() for pattern in (_ISO_DATE, _NUMERIC_DATE, _ENGLISH_DATE) for match in pattern.finditer(text)]
    result = []
    for pattern in (_PREFIX_MONEY, _SUFFIX_MONEY, _LABELED_MONEY, _FOLLOWING_MONEY):
        for match in pattern.finditer(text):
            span = match.span("number")
            if re.search(r"[+−\-][ \t]*$", text[max(0, match.start()-32):match.start()]):
                continue
            if any(span[0] < end and span[1] > start for start, end in blocked):
                continue
            try:
                amount = _ADAPTER.validate_python(match["number"])
            except ValidationError:
                continue
            currency = _currency_code(match.groupdict().get("currency"))
            result.append(MoneyMention(amount, currency, span))
    # Keep distinct currencies even if both match the same number span.
    return list(dict.fromkeys(result))


def require_money(value: Decimal | None, currency: str | None, text: str) -> None:
    mentions = money_mentions(text)
    values = {mention.amount for mention in mentions}
    codes = {mention.currency for mention in mentions if mention.currency is not None}
    if value is not None:
        matching = [mention for mention in mentions if mention.amount == value and mention.amount.same_quantum(value)]
        if values != {value} or not matching or len(codes) > 1:
            raise GroundingError("Extracted amount lacks unambiguous monetary source context.")
        for mention in mentions:
            nearby = text[max(0, mention.span[0]-30):min(len(text), mention.span[1]+30)]
            if _APPROXIMATE.search(nearby):
                raise GroundingError("Ambiguous or approximate amounts must remain null.")
    if currency is not None and codes != {currency}:
        raise GroundingError("Extracted currency lacks unambiguous monetary source context.")


EVENT_WORDS = {
    "return_accepted": "accepted|approved|received|acknowledged",
    "merchant_refund_issued": "issued|processed|initiated|sent",
    "bank_credit_alert": "credited|deposited|transaction date|credit date",
    "internship_application_update": "received|submitted|shortlisted|rejected|interview",
}
_TYPE_CONTEXT = {
    "return_accepted": r"\breturn\b.{0,60}\b(?:accepted|approved|received|acknowledged)\b|\b(?:accepted|approved)\b.{0,25}\breturn\b",
    "merchant_refund_issued": r"\brefund\b.{0,80}\b(?:issued|initiated|processed|sent)\b|\b(?:issued|processed|initiated)\b.{0,40}\brefund\b",
    "bank_credit_alert": r"\b(?:credited|deposited)\b",
    "internship_application_update": r"\b(?:internship|intern)\b.{0,100}\b(?:application|update|interview|shortlisted)\b",
}
_QUALIFIED_ACTION = re.compile(
    r"\b(?:not|never|no|cannot|pending|scheduled|planned|expected|promised|will|would|"
    r"could|may|might|should|if|once|whether|(?:has|have|had|is|are|was|were|did|does|do|ca|"
    r"could|wo|would|should)n['’]t)\b",
    re.I,
)
_REVERSED_ACTION = re.compile(r"^[ \t,:-]*(?:(?:was|is|has been)[ \t]+)?(?:reversed|cancelled|canceled|voided)\b", re.I)
_PENDING_CLAIM = {
    "return_accepted": r"\breturn\b.{0,35}\b(?:pending approval|was rejected|was declined)\b",
    "merchant_refund_issued": r"\brefund\b.{0,45}\b(?:is pending|has been scheduled|was reversed|will be sent)\b"
                              r"|\b(?:will|expect to|plan to)\b.{0,15}\b(?:issue|send|process)\b.{0,30}\brefund\b",
    "bank_credit_alert": r"\b(?:credit|deposit)\b.{0,35}\b(?:is pending|was reversed)\b"
                         r"|\b(?:not|never|no)\b.{0,24}\b(?:received|receipt|credited|deposited)\b",
}


def require_email_type(value: str | None, text: str) -> None:
    if value in (None, "unknown"):
        return
    pattern = _TYPE_CONTEXT.get(value)
    if pattern is None:
        raise GroundingError("Email category is unsupported by the cited source claim.")
    pending = _PENDING_CLAIM.get(value)
    supported = False
    for clause in _CLAUSE_BOUNDARY.split(text):
        if pending and re.search(pending, clause, re.I):
            raise GroundingError("A pending, negated or reversed claim cannot support that email category.")
        for match in re.finditer(pattern, clause, re.I):
            if pending and (_QUALIFIED_ACTION.search(clause[:match.end()])
                            or _REVERSED_ACTION.match(clause[match.end():])):
                raise GroundingError("A qualified source claim cannot support an affirmative email category.")
            supported = True
    if not supported:
        raise GroundingError("Email category is unsupported by the cited source claim.")
