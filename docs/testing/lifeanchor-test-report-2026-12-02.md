# LifeAnchor — Functional & Non-Functional Test Report

**Date:** 2026-12-02  
**Suite Command:** `python -m unittest discover -s tests -v`  
**Result:** **41 / 41 Passed** (`0` failures, `0` errors) in **22.393s**

---

## 1. Executive Summary

| Category | Test File | Tests | Status | Focus |
| :--- | :--- | :---: | :---: | :--- |
| **Core Case & ProofGap Flow** | `tests/test_flow.py` | 5 | Pass | Live Gmail discovery, sender grouping, mismatch guardrails, approval & verification |
| **Integrations & Security** | `tests/test_integrations.py` | 10 | Pass | OAuth2 CSRF/scopes, Gmail read/write MCP, SLA drift tiers, n8n secret, ElevenLabs |
| **MCP Plugins & Ordering** | `tests/test_plugins.py` | 3 | Pass | Newest-first Gmail sorting, Calendar/Amazon MCPs, dynamic plugin `tools/list` + AI sync |
| **Observability & NFRs** | `tests/test_observability.py` | 13 | Pass | Concurrency, bounded retention, rolling-window latency/p95, bearer auth, error capture |
| **Seller Test Bot** | `tests/test_seller_test_bot.py` | 10 | Pass | Outbound SMTP scenario generation, IMAP auto-reply threading, API routes |
| **Total** | **5 Test Modules** | **41** | **OK** | — |

---

## 2. Key Functional Tests

### A. End-to-End Case Lifecycle & ProofGap Verification (`tests/test_flow.py`)
- **`test_refund_lifecycle_from_live_gmail`**: Verifies discovery (`POST /api/cases/discover`), follow-up checks (`POST /api/cases/check`), mismatch rejection (wrong order ID / wrong amount do not resolve), local draft approval (`sent: false`), and explicit user receipt confirmation (`POST /api/cases/verify` → `resolved`).
- **`test_discover_groups_same_sender_into_single_case`**: Confirms multiple emails from the same merchant/sender are grouped chronologically into a single LifeLedger case with newer emails attached as evidence.
- **`test_order_id_ignores_refund_word_and_mismatch_does_not_block_match`**: Verifies `_parse_order_id` ignores `"refund"` (no false `"und"` IDs) and confirms a mismatched email does not prevent a subsequent matching `refund_issued` email from advancing the case to `awaiting_user_confirmation`.
- **`test_discover_requires_connected_gmail`**: Verifies unconfigured Gmail returns HTTP `400`.

### B. Gmail OAuth2, Write/Send, SLA Drift & Integrations (`tests/test_integrations.py`)
- **`test_gmail_oauth_start_callback_and_disconnect`**: Verifies OAuth2 start requests `gmail.readonly`, `gmail.compose`, and `calendar.readonly`, validates CSRF `state` (rejects invalid state with `400`), persists tokens, and cleanly disconnects.
- **`test_gmail_write_create_draft_and_send_message`** & **`test_draft_delivery_routes_require_live_gmail_and_record_status`**: Confirms RFC 2822 draft creation and message sending via `gmail_write` MCP and blocks sending when Gmail is unconfigured (`400`).
- **`test_email_meaning_prevents_premature_confirm_receipt`**: Ensures `delayed_or_pending` and `refund_denied` emails remain in `waiting` and never trigger premature receipt confirmation.
- **`test_sla_drift_tiers_and_escalated_drafts`**: Validates Tier 0 (`on_track`), Tier 1 (`1–3d`), Tier 2 (`4–7d`), and Tier 3 (`8+d`) escalation, optional n8n trigger, and approval-gated Tier 3 drafts (`sent: false`).
- **`test_elevenlabs_disabled_returns_503_and_enabled_synthesizes`** & **`test_n8n_trigger_and_callback_secret`**: Verifies `503` when disabled, MP3 synthesis when enabled, and `401` on invalid `X-N8N-Secret` callback headers.

### C. Extensible MCP Plugins & Ordering (`tests/test_plugins.py`)
- **`test_gmail_search_returns_most_recent_first`**: Confirms `_search` sorts messages descending by `internalDate`.
- **`test_google_calendar_and_amazon_orders_mcp_plugins`**: Verifies Google Calendar (ICS feed & OAuth2 API) and Amazon Order Tracking MCP tools (`list_events`, `list_orders`).
- **`test_dynamic_custom_mcp_plugin_discovery_and_ai_sync`**: Registers a custom stdio MCP server, discovers tools dynamically via `tools/list`, interprets raw JSON into LifeLedger cases via `POST /api/plugins/{id}/sync`, and cleanly removes the plugin.

### D. Seller Test Bot (`tests/test_seller_test_bot.py`)
- Covers `return_accepted`, `wrong_order`, `wrong_amount`, `refund_issued`, IMAP `auto_reply` threading (`In-Reply-To` / `References`), `--dry-run`, and `/api/seller-bot/status` + `/api/seller-bot/send`.

---

## 3. Key Non-Functional Tests (`tests/test_observability.py`)

### A. Performance, Latency & Memory Bounds
- **`test_capacity_is_bounded_and_request_filters_paginate`**: Confirms the in-memory metrics collector enforces a strict upper capacity bound while supporting filtered pagination.
- **`test_counts_status_breakdown_error_rate_average_and_p95`**: Verifies accurate status-code breakdown, error rate, average latency, and **p95 latency** calculations.
- **`test_rolling_minute_and_retention_expire_old_events`**: Ensures old telemetry events expire outside the retention window so memory does not grow unbounded.
- **`test_endpoint_aggregates_sort_by_count_latency_and_errors`**: Validates per-route aggregation sorting by request count, latency, and error count.

### B. Concurrency & Thread Safety
- **`test_concurrent_recording_remains_bounded_and_counts_once`**: Exercises concurrent metric recording across threads without race conditions, double-counting, or exceeding capacity.
- **`test_duplicate_request_id_is_counted_once`**: Guarantees idempotent request accounting per `request_id`.

### C. Security, Privacy & Fault Isolation
- **`test_bearer_validation_rejects_missing_wrong_and_non_ascii_tokens`**: Verifies constant-time/safe bearer token enforcement on observability routes.
- **`test_active_sessions_use_distinct_hashes_in_five_minute_window`**: Confirms session tracking uses hashed identifiers rather than raw session values.
- **`test_unhandled_exception_is_recorded_as_server_error`** & **`test_validation_client_and_server_statuses_are_captured_once`**: Verifies unhandled exceptions and `4xx`/`5xx` responses are captured cleanly without breaking middleware.
- **`test_health_static_and_observability_routes_are_excluded`**: Ensures health checks, static assets, and observability endpoints do not pollute application metrics.

---

## 4. Environment & Live Verification Notes
- **Unit & Integration Tests:** All 41 tests run offline with mocked external HTTP APIs (`httpx.Client` / `smtplib` / `imaplib`) and isolated SQLite/environment overrides.
- **AWS Infrastructure Checks:** `deploy/aws/cloudformation.yaml` passed `aws cloudformation validate-template` and deployed cleanly to `ap-southeast-2` (CloudFront HTTPS + ALB + ECS Fargate + RDS PostgreSQL 16 + Secrets Manager).
