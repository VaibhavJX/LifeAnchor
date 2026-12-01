# Phase 7 scheduled follow-ups

## Member 4 and n8n handoff

Send `POST /api/internal/followups/run` to the LifeAnchor backend over HTTPS. Set `Content-Type: application/json` and `X-Service-Token` to the backend's `INTERNAL_SERVICE_TOKEN`. Keep this request in n8n. The browser uses the case owner's Bearer JWT for its case endpoints.

```json
{"request_id":"n8n-1042","limit":5}
```

Use a fresh `request_id` for each scheduler execution and keep it the same for retries of that execution. Supply 1–160 characters, starting with an ASCII letter or digit, using only ASCII letters, digits, periods, underscores, hyphens and colons. `limit` defaults to 25 and accepts integers from 1 to 100. It is an upper bound. The backend starts jobs one at a time and stops starting more after 30 seconds. An in-flight job can take longer.

In n8n, use an HTTP Request node with the backend URL and Generic Credential Type → Header Auth. Set the credential's header name to `X-Service-Token`. Use an expression such as `{{ 'n8n-' + $execution.id }}` for the JSON body field `request_id`. Keep the header value in the n8n credential store. [HTTP Request node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest/) · [n8n execution metadata](https://docs.n8n.io/code/builtin/n8n-metadata/)

Successful HTTP response:

```json
{
  "request_id": "10ff4d62c84a44a5bc4039374cadaea7",
  "processed": 1,
  "failed": 1,
  "jobs": [
    {"job_id": "88803d2a-2495-45a6-ad3e-fd78d6d1c95f", "status": "succeeded"},
    {
      "job_id": "9dc9ce61-9d3f-4f69-a821-31d070070d65",
      "status": "retry",
      "error_code": "tool_timeout",
      "next_check_at": "2026-12-01T11:00:00+00:00"
    }
  ]
}
```

The returned `request_id` is the backend's stable run identifier. The input key is stored as a hash. Replaying it returns the recorded status of that run's attempts without claiming work. While the original request is running, its snapshot can contain `leased` jobs or an empty list if no job has been claimed yet. A response with no work has both counts at zero and an empty `jobs` array. The middleware's `X-Request-ID` identifies an individual HTTP request.

| Outcome | What n8n or the frontend gets |
| --- | --- |
| `200` | `processed` counts `succeeded` attempts. `failed` counts `retry`, `failed` and `expired` attempts. An attempt may also be `leased` or `cancelled`. An error code and a UTC retry time appear when applicable. |
| `401` | `invalid_service_token` for a missing, incorrect or repeated header. Check the saved header credential. |
| `422` | `invalid_request` for malformed JSON, an invalid limit or unsupported fields. Correct the request. |
| `503` | A safe `database_unavailable` or `gmail_unavailable` error. Check backend readiness or demo mode, then resume scheduler executions. |

Request errors use `{"error":{"code":"...","message":"...","request_id":"..."}}`. Individual job failures use the `200` run response so one failed job does not hide the other attempts. The response contains no messages, sender details, model responses or credentials.

## Try it with curl

Point `LIFEANCHOR_API_BASE` at the backend. Load `INTERNAL_SERVICE_TOKEN` into the local shell from your secret store. Send the header over stdin to keep its value out of curl's command arguments.

```bash
run_key="manual-$(uuidgen)"
printf 'X-Service-Token: %s\n' "$INTERNAL_SERVICE_TOKEN" |
  curl --silent --show-error --request POST \
    --header @- --header 'Content-Type: application/json' \
    --data "{\"request_id\":\"$run_key\",\"limit\":5}" \
    "${LIFEANCHOR_API_BASE}/api/internal/followups/run"
```

Run the curl pipeline again with the same `run_key` to test replay. Omit the service header to verify `401`. Queue a due case first to exercise a successful job.

## Owner scheduling

- `POST /api/cases/{case_id}/followups` uses the owner's Bearer JWT and `Idempotency-Key`. The optional body accepts `query_hint` and `next_check_at`. Omit the timestamp for an immediately due job or send an ISO 8601 time with its UTC offset. The first request with a key determines the saved schedule. A new job on a resolved case returns `409`.
- `GET /api/cases/{case_id}/followups` returns owned job records including attempts, the last timestamp and a safe error code. Use authenticated case retrieval for evidence and verification status.
- `POST /api/cases/{case_id}/followups/{job_id}/cancel` uses the same Bearer JWT. It returns the existing job state and returns `403` for another owner's case or job. Cancellation revokes a lease. If a read has already started, LifeLedger checks the lease again before saving the result. Confirming receipt also cancels remaining checks for that case.

## Backend operation

Apply `alembic upgrade head` before starting the backend. The migration adds the run and attempt history plus an index for expired leases. A scheduler tick only claims due synthetic Gmail refund jobs for active users with unresolved owned cases. PostgreSQL handles the claims and 10-minute leases. LifeLedger commits evidence, any changed ProofGap decision and the completed attempt together. A later tick can reclaim an expired lease, and the previous attempt cannot commit. Temporary failures retry after 60, 120 and 240 seconds, up to four attempts total. Success completes the one scheduled check.

`GMAIL_MODE=demo` uses the existing Gmail fixture MCP bridge. Scheduled evidence extraction defaults to the fixed synthetic fixtures. `LIFEANCHOR_EVIDENCE_MODE=gemini` opts into Member 1's extractor using `GEMINI_API_KEY` and `GEMINI_MODEL`. Both paths label the evidence as simulated. Live Gmail remains gated. n8n only calls the HTTP endpoint, and FastAPI does not run a timer of its own.
