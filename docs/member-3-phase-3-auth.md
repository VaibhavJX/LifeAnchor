# Phase 3 authentication handoff

## Member 4 browser integration

Send both account requests as JSON to the FastAPI origin.

| Method and path | Request fields | Success |
| --- | --- | --- |
| `POST /api/auth/register` | `email`, `password` with 12–128 characters | `201 Created` |
| `POST /api/auth/login` | `email`, `password` with 1–128 characters | `200 OK` |

Registration and login use the same request shape.

```json
{
  "email": "demo.user@example.com",
  "password": "<enter a password of at least 12 characters>"
}
```

Both endpoints return the same response shape. The UUID and token below are examples.

```json
{
  "user": {
    "id": "af6e2513-dbed-4550-b852-f4cba34cb324",
    "email": "demo.user@example.com"
  },
  "access_token": "<server-issued JWT>",
  "token_type": "bearer",
  "expires_in": 900
}
```

Send `Authorization: Bearer <access_token>` on `/api/state`, `/api/cases`, `/api/cases/{id}`, and every `/api/demo/*` request. Use the case ID returned by the API as an opaque identifier. For example, `GET /api/cases/LA-6B91E04F` returns `{"case": {...}}` with the case, timeline, and evidence summaries. `GET /api/cases` returns `{"cases": [...]}`. Existing creation and demo action payloads continue to work. The API derives the user ID from the JWT and rejects unexpected body fields, including user IDs. The demo reset clears the signed-in user's sample refund cases and their attached records. Manual cases remain available.

Keep the token in memory and clear the dashboard on sign-out or a protected request returning `401`. The existing dashboard uses this approach, so reloading the page requires sign-in. There is no refresh-token endpoint. With a separately hosted frontend, set `CORS_ALLOW_ORIGINS` to its exact origin. Leave it empty for the frontend served by FastAPI.

An invalid login or expired bearer returns `401`. An authenticated request for another user's case or approval returns `403`. An unknown ID returns `404`. Duplicate registration returns a generic `409`. Invalid inputs return `422`. The error body contains a safe message and a request ID for support.

```json
{
  "error": {
    "code": "invalid_credentials",
    "message": "Valid credentials are required.",
    "request_id": "66a12ec49c5b49bd8ec2c6a621f03a932"
  }
}
```

## Member 2 API tests and Gmail

The only changes to the shared `tests/test_flow.py` are the authentication setup and explicit cleanup. Its existing scenario assertions are intact. Each test creates an account, sends its own bearer header, and removes its isolated test records. Use `new_account(client)`, `bearer(account)`, and `delete_account(account)` from `tests/auth_test_support.py`. Keep additional auth checks in `tests/test_auth.py`. Run with the existing `scripts/run_database_tests.sh` against a dedicated PostgreSQL database ending in `_test`.

Keep `GMAIL_MODE=demo` until Gate 1 passes on the shared deployment. The fixture server contains synthetic messages. LifeAnchor checks case ownership before invoking it for a follow-up. In live mode, the configured mailbox-owner account ID is the only candidate for mailbox authorization. Phase 3 makes no live provider calls, even for that account. When enabling the provider later, bind the verified Google mailbox and its OAuth grant to that LifeAnchor user UUID. Derive access from the authenticated user or owner of a persisted job, never from an email or user ID supplied by the client.

## Runtime configuration and scheduler

Set `JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` to independent random values of at least 32 bytes in the runtime secret store. The JWT signing algorithm is fixed to HS256. The API validates signature, issuer, audience, issue time, expiry, token purpose, and active user. The default lifetime is 15 minutes. `JWT_ISSUER`, `JWT_AUDIENCE`, and `JWT_ACCESS_TOKEN_MINUTES` are configurable. The Phase 2 schema already includes the required user fields. Records under the earlier disabled fixture owner are preserved in PostgreSQL and have no public login.

Use `X-Service-Token` for `POST /api/internal/followups/run`. Send `{"request_id": "workflow-run-id", "limit": 25}`. Invalid or missing service credentials return `401`. A valid token and payload return `501 scheduler_unavailable` until the scheduler is implemented. User access JWTs and the scheduler token have separate roles.
