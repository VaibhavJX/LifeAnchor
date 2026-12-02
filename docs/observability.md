# LifeAnchor application observability

The dashboard at `/observability` reports requests measured by the FastAPI process. It uses the existing frontend and deployment stack, with a bounded in-memory collector and no new paid service.

## Access and deployment configuration

Observability data endpoints require an operator bearer token. Set `OBSERVABILITY_TOKEN` to a high-entropy secret in the local environment. The dashboard asks the operator for the token and retains it in the current browser tab's `sessionStorage` only. The token never appears in a URL or request log.

For AWS, create a Secrets Manager JSON secret with the key `OBSERVABILITY_TOKEN`, then set the GitHub Actions secret `OBSERVABILITY_SECRET_ARN` to that secret's ARN. The CloudFormation task definition injects the value into ECS as `OBSERVABILITY_TOKEN`. The task execution role receives permission scoped to that secret ARN. If no secret ARN is configured, the dashboard page still loads, but observability API requests return 503 and metrics stay inaccessible.

**Transport limitation:** the current ALB template exposes HTTP on port 80 only. Do not send the bearer token over that public endpoint. Add HTTPS termination or keep access on a trusted private network before enabling evaluator access. This change does not configure a certificate or deploy AWS resources.

The template and deployment workflow run one ECS task (`DesiredCount=1`). Metrics remain process-local and reset when the task restarts. If the service runs more than one task, each task will show only its own traffic; a shared collector is not implemented. The buffer retains at most 10,000 events and prunes events older than 24 hours.

The existing app has no general user login. The collector assigns an opaque random cookie to anonymous visitors, stores only a process-keyed HMAC hash for five-minute active-session counts, and never shows that hash in request logs. This count represents browser sessions, not authenticated people.

## What the collector records

For each completed application API request, the ASGI middleware records a generated request ID, UTC completion timestamp, method, normalized route template, status code, classification, measured duration and anonymous session hash. It adds the request ID as `X-Request-ID` to the response.

The middleware does not read request bodies, query strings, authorization headers, IP addresses or raw dynamic paths. It excludes `/api/observability/*`, `/api/health`, `/observability`, `/`, static asset paths and API documentation routes. An unmatched route is stored as `/__unmatched__` so an unknown URL cannot leak an identifier.

The selected reporting windows are 15 minutes, one hour and 24 hours. Error rate counts any 4xx or 5xx response. P95 uses the nearest-rank percentile over measured durations. Active sessions counts distinct session hashes seen during the last five minutes. Empty windows return zero values and empty chart/table states.

## Endpoints

All endpoints below require `Authorization: Bearer <OBSERVABILITY_TOKEN>` and are excluded from the metrics they serve.

| Endpoint | Purpose |
|---|---|
| `GET /api/observability/summary?window=15m\|1h\|24h` | Summary cards, status distribution, 60-point history, endpoint aggregates and up to 50 recent requests |
| `GET /api/observability/timeseries?window=1h&buckets=60` | Bounded traffic, latency and error buckets |
| `GET /api/observability/requests?window=1h&method=GET&status_class=4xx&endpoint=/api/cases&limit=50&offset=0` | Filtered, bounded request page; limit is at most 100 |
| `GET /api/observability/endpoints?window=1h&sort=requests\|latency\|errors` | Endpoint request counts, average/P95 latency and error rates |
| `GET /api/observability/health` | Confirms this API and collector answered; reports configured database/provider state without claiming unprobed dependencies are healthy |

The summary endpoint supports exactly `15m`, `1h` and `24h`. API and dashboard polling runs every two seconds only while the observability page is visible. Polls do not overlap; requests are canceled when leaving the page or hiding the tab.

## Local run

1. Set a local `OBSERVABILITY_TOKEN` in the service environment. Keep it out of Git.
2. Start LifeAnchor using the existing `python run.py` workflow.
3. Open `http://127.0.0.1:8000/observability` and enter the token.
4. Perform ordinary LifeAnchor actions. The dashboard will show only real requests from that process. Dashboard polling, static assets and health checks do not add traffic to the charts.

## Scaling and health limits

The collector runs in one process and uses a lock around bounded event storage. The current checked-in workflow scales ECS to one task and the template defines no service autoscaling policy. Scaling `DesiredCount` above one requires a shared collector such as an existing shared database or cache before the metrics can be treated as service-wide.

Health shows the current application response and collector availability as checked. Database and provider rows show configured/unconfigured and `not checked`; no external API call is made by the health panel. The dashboard does not imply Gmail, Gemini, RDS, ElevenLabs or n8n is operational merely because credentials are present.

Live AWS connectivity, HTTPS access, token creation, multi-task metrics and deployed evaluator access must be verified in the target environment. No cloud resources are provisioned by this implementation.
