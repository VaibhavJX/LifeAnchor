#!/usr/bin/env python3
"""Simulated e-commerce seller CLI for testing LifeAnchor email parsing & workflows.

Supports 5 scenarios via SMTP/IMAP (Gmail App Password):
  - return_accepted : Initial return confirmation with explicit YYYY-MM-DD due date
  - wrong_order     : Refund-issued email with mismatched order ID (#9999)
  - wrong_amount    : Refund-issued email with mismatched/partial amount (₹1,499)
  - refund_issued   : Matching refund-issued email for the expected order & amount
  - auto_reply      : Polls seller inbox via IMAP and replies to follow-ups
"""

from __future__ import annotations

import argparse
import datetime as dt
import email
import imaplib
import json
import os
import re
import smtplib
import ssl
import sys
import time
from dataclasses import dataclass
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Optional

SCENARIOS = (
    "return_accepted",
    "wrong_order",
    "wrong_amount",
    "refund_issued",
    "auto_reply",
)

DEFAULT_MERCHANT_NAME = "Acme Audio Support"
DEFAULT_ORDER_ID = "#4821"
DEFAULT_WRONG_ORDER_ID = "#9999"
DEFAULT_AMOUNT = "₹1000"
DEFAULT_WRONG_AMOUNT = "₹1,499"
DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 465
DEFAULT_IMAP_HOST = "imap.gmail.com"
DEFAULT_IMAP_PORT = 993

ORDER_ID_RE = re.compile(
    r"(?:Order\s*ID\s*:\s*([A-Za-z0-9-]+)|(?:Order|Invoice)\s*#\s*([A-Za-z0-9-]+))",
    re.IGNORECASE,
)
AMOUNT_RE = re.compile(r"(?:₹|INR\s*|\$|USD\s*)[\d,]+")


@dataclass(frozen=True)
class BotConfig:
    """Configuration loaded from environment variables / .env."""

    seller_email: str
    seller_app_password: str
    recipient_email: str
    merchant_name: str = DEFAULT_MERCHANT_NAME
    smtp_host: str = DEFAULT_SMTP_HOST
    smtp_port: int = DEFAULT_SMTP_PORT
    imap_host: str = DEFAULT_IMAP_HOST
    imap_port: int = DEFAULT_IMAP_PORT


def load_env_file(env_path: Optional[Path] = None) -> None:
    """Load key=value pairs from .env using python-dotenv if installed, else stdlib."""
    target = env_path or (Path.cwd() / ".env")
    if not target.is_file():
        script_env = Path(__file__).resolve().parent / ".env"
        if script_env.is_file():
            target = script_env
        else:
            return

    try:
        from dotenv import load_dotenv  # type: ignore[import-not-found]

        load_dotenv(dotenv_path=target, override=False)
        return
    except ImportError:
        pass

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def load_config(
    *,
    merchant_name: str = DEFAULT_MERCHANT_NAME,
    recipient_override: Optional[str] = None,
    dry_run: bool = False,
) -> BotConfig:
    """Build and validate BotConfig from environment variables."""
    seller_email = os.environ.get("SELLER_EMAIL", "").strip()
    raw_password = os.environ.get("SELLER_APP_PASSWORD", "").strip()
    seller_app_password = raw_password.replace(" ", "")
    recipient_email = (
        recipient_override or os.environ.get("TEST_RECIPIENT_EMAIL", "")
    ).strip()
    if not recipient_email:
        token_file = Path(__file__).resolve().parent / "data" / "gmail_oauth_token.json"
        if token_file.is_file():
            try:
                recipient_email = str(json.loads(token_file.read_text(encoding="utf-8")).get("email", "")).strip()
            except Exception:
                recipient_email = ""

    if dry_run:
        seller_email = seller_email or "seller@example.com"
        seller_app_password = seller_app_password or "dry-run-password"
        recipient_email = recipient_email or "witness-test@example.com"
    else:
        missing = [
            name
            for name, val in (
                ("SELLER_EMAIL", seller_email),
                ("SELLER_APP_PASSWORD", seller_app_password),
                ("TEST_RECIPIENT_EMAIL", recipient_email),
            )
            if not val
        ]
        if missing:
            raise SystemExit(
                f"Missing required environment variable(s): {', '.join(missing)}. "
                "Set them in .env (see .env.example) or pass --dry-run."
            )

    return BotConfig(
        seller_email=seller_email,
        seller_app_password=seller_app_password,
        recipient_email=recipient_email,
        merchant_name=merchant_name,
    )


def format_order_ref(order_id: str) -> str:
    """Normalize an order identifier into a LifeAnchor-parseable reference."""
    cleaned = order_id.strip()
    if not cleaned:
        raise ValueError("order_id cannot be empty")
    lower = cleaned.lower()
    if lower.startswith(("order #", "order id:", "invoice #")):
        return cleaned
    if cleaned.startswith("#"):
        return f"Order {cleaned}"
    if "-" in cleaned and not cleaned.isdigit():
        return f"Order ID: {cleaned}"
    return f"Order #{cleaned}"


def resolve_due_date(
    due_date: Optional[str] = None,
    days_offset: Optional[int] = None,
    *,
    today: Optional[dt.date] = None,
) -> str:
    """Return an ISO YYYY-MM-DD date string from explicit date or day offset."""
    if due_date:
        return dt.date.fromisoformat(due_date.strip()).isoformat()
    base = today or dt.date.today()
    offset = 5 if days_offset is None else days_offset
    return (base + dt.timedelta(days=offset)).isoformat()


def _create_message(
    *,
    config: BotConfig,
    subject: str,
    body: str,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((config.merchant_name, config.seller_email))
    msg["To"] = config.recipient_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=config.seller_email.split("@")[-1])
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    msg.set_content(body)
    return msg


def build_scenario_email(
    scenario: str,
    config: BotConfig,
    *,
    order_id: str = DEFAULT_ORDER_ID,
    wrong_order_id: str = DEFAULT_WRONG_ORDER_ID,
    amount: str = DEFAULT_AMOUNT,
    wrong_amount: str = DEFAULT_WRONG_AMOUNT,
    due_date: Optional[str] = None,
    days_offset: Optional[int] = None,
) -> EmailMessage:
    """Construct the EmailMessage for one of the 4 outbound test scenarios."""
    order_ref = format_order_ref(order_id)
    wrong_order_ref = format_order_ref(wrong_order_id)

    if scenario == "return_accepted":
        expected_date = resolve_due_date(due_date, days_offset)
        subject = f"Return Approved for {order_ref} - Refund Expected by {expected_date}"
        # Intentionally avoid 'issued'/'processed'/'initiated'/'credited'/'deposited'
        # so LifeAnchor keeps this in the initial pending-refund state.
        body = (
            f"Hello,\n\n"
            f"Thank you for contacting {config.merchant_name}.\n\n"
            f"Your return request for {order_ref} in the amount of {amount} has been "
            f"accepted and approved by our returns desk.\n\n"
            f"Return Summary:\n"
            f"- Reference: {order_ref}\n"
            f"- Refund Amount: {amount}\n"
            f"- Expected Refund Date: {expected_date}\n\n"
            f"We will send you another confirmation email once the refund is complete.\n\n"
            f"Best regards,\n"
            f"{config.merchant_name}\n"
        )
        return _create_message(config=config, subject=subject, body=body)

    if scenario == "wrong_order":
        subject = f"Refund Issued for {wrong_order_ref} ({amount})"
        body = (
            f"Hello,\n\n"
            f"This is to confirm that your refund of {amount} for {wrong_order_ref} "
            f"has been issued to your original payment method.\n\n"
            f"Refund Details:\n"
            f"- Reference: {wrong_order_ref}\n"
            f"- Refund Amount: {amount}\n"
            f"- Status: Issued\n\n"
            f"Please allow 3-5 business days for the funds to reflect on your statement.\n\n"
            f"Best regards,\n"
            f"{config.merchant_name}\n"
        )
        return _create_message(config=config, subject=subject, body=body)

    if scenario == "wrong_amount":
        subject = f"Refund Issued for {order_ref} ({wrong_amount})"
        body = (
            f"Hello,\n\n"
            f"This is to confirm that a refund of {wrong_amount} for {order_ref} "
            f"has been issued to your original payment method.\n\n"
            f"Refund Details:\n"
            f"- Reference: {order_ref}\n"
            f"- Refund Amount: {wrong_amount}\n"
            f"- Status: Issued\n\n"
            f"Please allow 3-5 business days for the funds to reflect on your statement.\n\n"
            f"Best regards,\n"
            f"{config.merchant_name}\n"
        )
        return _create_message(config=config, subject=subject, body=body)

    if scenario == "refund_issued":
        subject = f"Refund Issued for {order_ref} ({amount})"
        body = (
            f"Hello,\n\n"
            f"Good news! Your refund of {amount} for {order_ref} has been issued "
            f"and processed back to your original payment method.\n\n"
            f"Refund Details:\n"
            f"- Reference: {order_ref}\n"
            f"- Refund Amount: {amount}\n"
            f"- Status: Issued\n\n"
            f"Please allow 3-5 business days for your bank to post the funds.\n\n"
            f"Best regards,\n"
            f"{config.merchant_name}\n"
        )
        return _create_message(config=config, subject=subject, body=body)

    raise ValueError(f"Unsupported outbound scenario: {scenario}")


def format_email_preview(msg: EmailMessage) -> str:
    """Format an EmailMessage for --dry-run terminal output."""
    headers = (
        f"From:    {msg['From']}\n"
        f"To:      {msg['To']}\n"
        f"Subject: {msg['Subject']}\n"
    )
    if msg["In-Reply-To"]:
        headers += f"In-Reply-To: {msg['In-Reply-To']}\n"
    body = msg.get_content()
    return f"{'=' * 60}\n{headers}{'-' * 60}\n{body}{'=' * 60}"


def send_email_smtp(msg: EmailMessage, config: BotConfig) -> None:
    """Send an EmailMessage via Gmail SMTP over SSL."""
    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, context=context) as server:
        server.login(config.seller_email, config.seller_app_password)
        server.send_message(msg)


def _decode_mime_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


def _extract_body_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in (
                part.get("Content-Disposition") or ""
            ):
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = msg.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")
    return str(msg.get_payload() or "")


def extract_order_id(text: str) -> Optional[str]:
    """Extract an order/invoice reference ID from email subject or body."""
    match = ORDER_ID_RE.search(text)
    if not match:
        return None
    return match.group(1) or match.group(2)


def extract_amount(text: str, default_amount: str = DEFAULT_AMOUNT) -> str:
    """Extract the first currency amount from text, or return default_amount."""
    match = AMOUNT_RE.search(text)
    return match.group(0).strip() if match else default_amount


def build_auto_reply(
    incoming_msg: email.message.Message,
    config: BotConfig,
    *,
    default_amount: str = DEFAULT_AMOUNT,
) -> Optional[EmailMessage]:
    """Build a merchant status-update reply if incoming_msg references an order."""
    orig_subject = _decode_mime_header(incoming_msg.get("Subject"))
    orig_body = _extract_body_text(incoming_msg)
    combined = f"{orig_subject}\n{orig_body}"

    order_id = extract_order_id(combined)
    if not order_id:
        return None

    order_ref = format_order_ref(order_id)
    amount = extract_amount(combined, default_amount=default_amount)
    subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject}"
    msg_id = incoming_msg.get("Message-ID")
    prev_refs = incoming_msg.get("References")
    references = " ".join(part for part in (prev_refs, msg_id) if part) or None

    body = (
        f"Hello,\n\n"
        f"Thank you for following up with {config.merchant_name} regarding {order_ref}.\n\n"
        f"We have reviewed your case and can confirm that your refund of {amount} "
        f"for {order_ref} has now been issued and processed to your original payment method.\n\n"
        f"Refund Details:\n"
        f"- Reference: {order_ref}\n"
        f"- Refund Amount: {amount}\n"
        f"- Status: Issued\n\n"
        f"Please allow 3-5 business days for the credited funds to appear on your statement.\n\n"
        f"Best regards,\n"
        f"{config.merchant_name}\n"
    )
    return _create_message(
        config=config,
        subject=subject or f"Re: Refund Update for {order_ref}",
        body=body,
        in_reply_to=msg_id,
        references=references,
    )


def poll_and_reply_once(
    config: BotConfig,
    *,
    default_amount: str = DEFAULT_AMOUNT,
    dry_run: bool = False,
) -> int:
    """Poll seller IMAP inbox once for unseen follow-ups from recipient and reply."""
    replied_count = 0
    with imaplib.IMAP4_SSL(config.imap_host, config.imap_port) as imap:
        imap.login(config.seller_email, config.seller_app_password)
        imap.select("INBOX")

        status, data = imap.search(None, "UNSEEN", "FROM", f'"{config.recipient_email}"')
        if status != "OK" or not data or not data[0]:
            return 0

        for uid in data[0].split():
            fetch_status, msg_data = imap.fetch(uid, "(BODY.PEEK[])")
            if fetch_status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue

            incoming = email.message_from_bytes(msg_data[0][1])
            reply = build_auto_reply(incoming, config, default_amount=default_amount)
            if reply is None:
                print(
                    f"[auto_reply] Skipping email UID {uid.decode(errors='ignore')}: "
                    "no Order/Invoice ID found."
                )
                continue

            if dry_run:
                print("[DRY RUN] Would send auto-reply:")
                print(format_email_preview(reply))
            else:
                send_email_smtp(reply, config)
                imap.store(uid, "+FLAGS", "\\Seen")
                print(f"[auto_reply] Sent reply to {config.recipient_email}: {reply['Subject']}")
            replied_count += 1

    return replied_count


def run_auto_reply(
    config: BotConfig,
    *,
    default_amount: str = DEFAULT_AMOUNT,
    poll_interval: int = 15,
    once: bool = False,
    dry_run: bool = False,
) -> None:
    """Continuously poll for follow-up emails (or run once if --once is set)."""
    print(
        f"[auto_reply] Polling {config.imap_host} as {config.seller_email} "
        f"for messages from {config.recipient_email} (interval={poll_interval}s)..."
    )
    while True:
        count = poll_and_reply_once(config, default_amount=default_amount, dry_run=dry_run)
        if count == 0:
            print("[auto_reply] No matching unread follow-ups found.")
        if once:
            break
        time.sleep(poll_interval)


def prompt_scenario_interactive() -> str:
    """Prompt the user to pick a scenario when --scenario is omitted."""
    print("Select a seller_test_bot scenario:")
    for idx, name in enumerate(SCENARIOS, start=1):
        print(f"  {idx}. {name}")
    choice = input("Enter number or scenario name: ").strip()
    if choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(SCENARIOS):
            return SCENARIOS[idx]
    if choice in SCENARIOS:
        return choice
    raise SystemExit(f"Invalid selection: {choice!r}")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Simulated e-commerce seller bot for testing LifeAnchor email workflows."
    )
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        help="Scenario to run (omit for interactive prompt).",
    )
    parser.add_argument(
        "--order-id",
        default=DEFAULT_ORDER_ID,
        help=f"Primary order ID (default: {DEFAULT_ORDER_ID}).",
    )
    parser.add_argument(
        "--wrong-order-id",
        default=DEFAULT_WRONG_ORDER_ID,
        help=f"Mismatched order ID for wrong_order (default: {DEFAULT_WRONG_ORDER_ID}).",
    )
    parser.add_argument(
        "--amount",
        default=DEFAULT_AMOUNT,
        help=f"Primary refund amount (default: {DEFAULT_AMOUNT}).",
    )
    parser.add_argument(
        "--wrong-amount",
        default=DEFAULT_WRONG_AMOUNT,
        help=f"Mismatched amount for wrong_amount (default: {DEFAULT_WRONG_AMOUNT}).",
    )
    parser.add_argument(
        "--due-date",
        help="Explicit YYYY-MM-DD expected refund date for return_accepted.",
    )
    parser.add_argument(
        "--days-offset",
        type=int,
        help="Days from today for expected refund date (e.g. -10 for past SLA drift).",
    )
    parser.add_argument(
        "--merchant",
        default=DEFAULT_MERCHANT_NAME,
        help=f"Merchant display name (default: {DEFAULT_MERCHANT_NAME!r}).",
    )
    parser.add_argument(
        "--to",
        dest="recipient_override",
        help="Override TEST_RECIPIENT_EMAIL from .env.",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=15,
        help="Seconds between IMAP polls in auto_reply mode (default: 15).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Poll once and exit in auto_reply mode.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated email(s) without sending via SMTP.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entry point."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    load_env_file()
    args = parse_args(argv)
    scenario = args.scenario or prompt_scenario_interactive()

    config = load_config(
        merchant_name=args.merchant,
        recipient_override=args.recipient_override,
        dry_run=args.dry_run,
    )

    if scenario == "auto_reply":
        try:
            run_auto_reply(
                config,
                default_amount=args.amount,
                poll_interval=args.poll_interval,
                once=args.once,
                dry_run=args.dry_run,
            )
        except KeyboardInterrupt:
            print("\n[auto_reply] Stopped by user.")
        return 0

    msg = build_scenario_email(
        scenario,
        config,
        order_id=args.order_id,
        wrong_order_id=args.wrong_order_id,
        amount=args.amount,
        wrong_amount=args.wrong_amount,
        due_date=args.due_date,
        days_offset=args.days_offset,
    )

    if args.dry_run:
        print(f"[DRY RUN] Scenario: {scenario}")
        print(format_email_preview(msg))
        return 0

    send_email_smtp(msg, config)
    print(f"[{scenario}] Sent email to {config.recipient_email}: {msg['Subject']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
