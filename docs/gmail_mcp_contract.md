# LifeAnchor Gmail MCP Contract (Read-Only)

This document defines the canonical read-only Gmail MCP contract, normalized email payload schemas, and backward-compatibility rules enforced by [`backend/gmail_contract.py`](../backend/gmail_contract.py) and [`backend/mcp_bridge.py`](../backend/mcp_bridge.py).

## 1. Security & Scope Boundaries

- **Strictly read-only**: Live Gmail access must request only `https://www.googleapis.com/auth/gmail.readonly`.
- **Bridge allowlist**: Only allowlisted read-only Gmail tools (`CANONICAL_GMAIL_TOOLS`, `GMAIL_TOOL_ALIASES`, and `DEMO_COMPAT_GMAIL_TOOLS`) can be listed or called through `mcp_bridge.py`. Write/send/modify/delete tools (e.g., `send_email`, `create_draft`, `delete_message`, `modify_labels`) are blocked before spawning a subprocess and filtered from `tools/list`.
- **Dedicated test mailbox only**: Do not connect personal Gmail accounts or private financial mail.
- **Mode resolution (`LIFEANCHOR_GMAIL_MODE`)**: Supports `fixture` (default), `live` (fail-closed if live adapter/credentials are unavailable; never silently falls back to fixtures), and `auto` (uses live when available, otherwise falls back to fixtures).
- **No domain adjudication in Gmail MCP**: Gmail MCP returns normalized email data (`from`, `subject`, `date`, `snippet`, `body_text`, etc.). Determining whether a merchant refund email vs. bank credit notification proves completion belongs to the ProofGap / LifeLedger layers.

---

## 2. Canonical Tool Signatures & Result Shapes

### `search_messages`
Search messages in the authorized mailbox or fixture store.

**Arguments:**
- `query` (`string`, default `""`): Gmail-style search query (e.g., `"order 1042"`, `"from:example.com refund"`).
- `max_results` (`integer`, default `5`, range `1..5`): Maximum messages to return (conservative cap so sequential OAuth/tokeninfo/profile/list/get calls fit within the 15-second bridge subprocess budget).
- `page_token` (`string | null`, optional): Pagination cursor from a previous `search_messages` call.
- `include_spam_trash` (`boolean`, default `false`): Whether to include Spam/Trash.

**Result (`SearchMessagesResult`):**
```json
{
  "query": "order 1042",
  "messages": [
    {
      "id": "mail-return-1042",
      "thread_id": "thread-1042",
      "from": "returns@example-store.test",
      "to": ["test-mailbox@example.test"],
      "subject": "Return accepted — Order #1042",
      "date": "2026-11-16T10:00:00Z",
      "snippet": "Refund expected by 23 Nov for order #1042.",
      "body_text": "Refund expected by 23 Nov for order #1042.",
      "labels": ["INBOX"],
      "has_attachments": false,
      "attachments": [],
      "source_mode": "fixture",
      "simulated": true
    }
  ],
  "result_size_estimate": 1,
  "next_page_token": null,
  "source_mode": "fixture",
  "simulated": true
}
```

### `get_message`
Fetch a single message by ID.

**Arguments:**
- `message_id` (`string`, required): Message identifier.

**Result (`GetMessageResult`):**
```json
{
  "found": true,
  "message": { "...": "NormalizedEmail or null when found is false" },
  "source_mode": "fixture",
  "simulated": true
}
```

### `get_thread`
Fetch all messages in a conversation thread in chronological order.

**Arguments:**
- `thread_id` (`string`, required): Thread identifier.

**Result (`GetThreadResult`):**
```json
{
  "found": true,
  "thread": {
    "id": "thread-1042",
    "subject": "Return accepted — Order #1042",
    "message_count": 1,
    "messages": ["NormalizedEmail"]
  },
  "source_mode": "fixture",
  "simulated": true
}
```

---

## 3. Normalized Email Payload (`NormalizedEmail`) & Gemini Adapter (`GeminiEmailEnvelope`)

| Field | Type | Description |
| :--- | :--- | :--- |
| `id` / `message_id` | `string` | Unique message ID (`message_id` mirrors `id`). |
| `thread_id` | `string` | Conversation thread ID (`threadId`). |
| `from` | `string` | `From` header value (serialized as `"from"`). |
| `sender_domain` | `string \| null` | Lowercase ASCII sender domain parsed from `from`, or `null` if unavailable/invalid. |
| `to` | `list[string]` | Recipient addresses from `To` header. |
| `subject` | `string` | `Subject` header value. |
| `date` | `string` | ISO-8601 timestamp normalized from email `Date` / `internalDate`. |
| `snippet` | `string` | Short preview snippet. |
| `body_text` / `body` | `string` / `string \| null` | Decoded plain-text message body (`body` is `null` when empty). |
| `labels` | `list[string]` | Mailbox labels (e.g., `["INBOX"]`). |
| `has_attachments` | `bool` | Whether the message includes attachments. |
| `attachments` | `list[EmailAttachment]` | Metadata only: `attachment_id`, `filename`, `mime_type`, `size_bytes`. |
| `authentication_results` | `string \| null` | Raw `Authentication-Results` header(s) when actually present in Gmail data; `null` when absent (never invented). |
| `source_mode` | `"fixture" \| "live"` | Origin of the record (`GeminiEmailEnvelope` maps these to `"fixture_demo"` / `"live_gmail"`). |
| `simulated` | `bool` | `true` for synthetic fixtures, `false` for live Gmail data. |

Use `to_gemini_email_envelope(email)` or `adapt_gmail_result_for_gemini(result)` from [`backend/gmail_contract.py`](../backend/gmail_contract.py) to project any `NormalizedEmail` or MCP result to Member 1's strict 9-field Gemini payload (`message_id`, `from`, `sender_domain`, `subject`, `date`, `snippet`, `body`, `authentication_results`, `source_mode`). Missing `subject`, `snippet`, and `body` values normalize to `""` to satisfy `prepare_email()`; `from`, `sender_domain`, `date`, and `authentication_results` remain `null` when unavailable; and conflicting `source_mode`/`simulated` combinations are rejected.

---

## 4. Compatibility Aliases & Legacy Demo Tools

### Bridge Alias Translation (`GMAIL_TOOL_ALIASES`)
Calls using legacy/consumer alias names are resolved by `mcp_bridge.py` before invoking the Gmail MCP server:

| Caller Tool Name | Canonical Tool | Argument Normalization |
| :--- | :--- | :--- |
| `search_emails` | `search_messages` | `q` -> `query`, `limit` -> `max_results` |
| `get_email_details` | `get_message` | `email_id` / `id` -> `message_id` |
| `get_thread` | `get_thread` | `id` -> `thread_id` |

### Existing Phase 1 Demo Tools (`DEMO_COMPAT_GMAIL_TOOLS`)
The current FastAPI demo endpoints (`/api/demo/discover` and `/api/demo/check` in `backend/main.py`) and `backend/mcp_servers/gmail_demo.py` use:
- `search_return_email(query)`
- `check_refund_update(scenario)`

Both remain in `READONLY_GMAIL_TOOLS` and pass through unchanged so existing flows and `tests/test_flow.py` continue to work without modification during the transition.

---

## 5. Server Keys, Live Safeguards & Migration Notes (`backend/main.py`)

- **Server keys in `backend/mcp_bridge.py`**:
  - `"gmail_demo"`: fixture-only server (`gmail_demo.py`) exposing canonical tools (`search_messages`, `get_message`, `get_thread`), backward-compatible aliases (`search_emails`, `get_email_details`), and legacy demo tools (`search_return_email`, `check_refund_update`). Receives no OAuth credentials.
  - `"gmail"`: mode-aware canonical server (`gmail.py`) exposing `search_messages`, `get_message`, `get_thread` plus backward-compatible aliases `search_emails` and `get_email_details`, with identical schemas in both `fixture` (`source_mode="fixture"`, `simulated=True`) and `live` (`source_mode="live"`, `simulated=False`) modes.
- **Actor binding (`_meta["lifeanchor/actor_id"]`)**:
  - `call_mcp(..., actor_id="<user-uuid>")` passes the authenticated LifeAnchor user UUID in MCP `tools/call` `params._meta["lifeanchor/actor_id"]`, outside `params.arguments`.
  - In `live` mode, `gmail.py` / `LiveGmailClient` fails closed before any OAuth or Gmail REST call unless `_meta["lifeanchor/actor_id"]` is present and exactly matches `GMAIL_MAILBOX_OWNER_ID`.
- **Live-mode env vars** (forwarded only to `"gmail"`):
  - `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` (`gmail.readonly` scope only)
  - `GMAIL_MAILBOX_OWNER_ID` (required internal LifeAnchor user UUID bound to the synthetic mailbox)
  - `LIFEANCHOR_GMAIL_TEST_MAILBOX` (required synthetic mailbox email verified against Gmail `/users/me/profile` `emailAddress`)
  - Mode env: `LIFEANCHOR_GMAIL_MODE` (or `GMAIL_MODE`), accepting `fixture` / `demo` (default), `live` (fail-closed), or `auto`.
- **Two-step verification before live reads**:
  1. **Scope verification (fail-closed)**: After `POST /token`, `gmail_live.py` calls `GET https://oauth2.googleapis.com/tokeninfo` and fails closed unless `scope` is present, includes `https://www.googleapis.com/auth/gmail.readonly`, and contains zero broader Gmail/mail scopes.
  2. **Mailbox identity verification**: `GET /gmail/v1/users/me/profile` checks `emailAddress == LIFEANCHOR_GMAIL_TEST_MAILBOX` (this verifies mailbox identity only, not OAuth scopes).
  3. **Manual verification still required before enabling live mode**: Verify in Google Cloud Console and the test account's Google Account permissions (`myaccount.google.com/permissions`) that the OAuth client and underlying refresh-token grant were issued exclusively for `gmail.readonly` on the dedicated synthetic test mailbox.
- **Migration note for Member 3 (`backend/main.py`)**:
  - Pass the authenticated user's UUID via `call_mcp("gmail", ..., actor_id=user_id)` (never inside tool arguments) and enforce the owner check in `main.py` as well.
  - `NormalizedEmail` returns normalized email headers/body (`id`, `thread_id`, `from`, `to`, `subject`, `date`, `snippet`, `body_text`, `labels`, `attachments`, `source_mode`, `simulated`) and intentionally omits pre-extracted domain fields (`order_id`, `amount`, `merchant`, `expected_date`, `status`). When `backend/main.py` migrates from `"gmail_demo"` to `"gmail"`, downstream extraction (LLM / ProofGap) must parse those fields from `subject`, `snippet`, and `body_text`.
