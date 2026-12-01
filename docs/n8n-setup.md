# n8n Cloud scheduled follow-ups

The exported workflow is deploy/n8n/followup-workflow.json. It calls the hosted LifeAnchor API directly over HTTPS. n8n only triggers the backend. The backend owns PostgreSQL job claiming, Gmail MCP access, verification, persistence, idempotency, and per-job retry timing.

## Backend configuration

The live endpoint is https://lifeanchor-app-hp7m.onrender.com/api/internal/followups/run. Confirm readiness at https://lifeanchor-app-hp7m.onrender.com/api/health before importing.

Render must contain a server-side INTERNAL_SERVICE_TOKEN with at least 32 random bytes. The backend reads that exact variable and checks the request's X-Service-Token header. Keep the value private. Do not add it to Git, an exported workflow, a request body, a URL, or an n8n expression.

The hosted service currently sets GMAIL_MODE=demo and LIFEANCHOR_EVIDENCE_MODE=fixture. Scheduled jobs therefore call the Gmail fixture MCP server and label evidence as synthetic. Enabling live Gmail needs the separately authorized mailbox owner and OAuth configuration. Gemini extraction is optional for demo scheduling and requires the server-side GEMINI_API_KEY and GEMINI_MODEL.

## Import and attach the credential

1. Import deploy/n8n/followup-workflow.json in the n8n Cloud Personal project.
2. Open the Run due follow-ups HTTP Request node and create or select a Generic Credential Type → Header Auth credential.
3. Name the credential LifeAnchor Service Token. Set the header name to X-Service-Token and enter the value from Render's INTERNAL_SERVICE_TOKEN secret. Save it in n8n's credential store.
4. Confirm the node URL is https://lifeanchor-app-hp7m.onrender.com/api/internal/followups/run, save, then publish or activate the workflow.
5. Confirm the workflow shows active and the Every 15 minutes Schedule Trigger is connected to the HTTP Request. The workflow timezone is Asia/Kolkata.

The exported workflow sets active=false so importing it cannot silently start scheduled calls before a credential has been attached and checked. Attach the credential after import. The export deliberately does not contain a workspace-specific credential ID or secret.

## Triggers, schedule, and response handling

The normal schedule runs every 15 minutes. The Manual Trigger reaches the same HTTP Request for controlled connectivity checks. Manual success does not establish that the Schedule Trigger is running. Verify a separate execution whose trigger is the schedule after activation.

The HTTP node sends POST, a JSON body with request_id: n8n- + $execution.id and limit: 5, and the Header Auth credential. Keep the same request ID if manually replaying one n8n execution. The backend hashes and records the request ID to return the existing run rather than claim the same jobs again.

The HTTP timeout is 150 seconds. It makes up to three bounded retries for network-level failures. HTTP status codes are returned for workflow evaluation instead of being treated as successful responses. HTTP 401 and other client errors are not retried. Server errors end the execution with a sanitized error. For a valid HTTP 200 response, the workflow checks processed, failed, and jobs. processed: 0, failed: 0, and an empty jobs array is a successful tick with no eligible jobs. Job retry timing comes from PostgreSQL and is controlled by the backend. The n8n workflow does not repeatedly poll a failed job.

For a 200 with per-job retry, check the backend-provided next_check_at. failed or expired job outcomes fail the n8n execution for visibility. Backend error codes and statuses contain no email bodies, extracted message text, or credentials.

## Test and verify

First confirm missing and invalid X-Service-Token values return 401 using a request that does not include a real secret. Then create or choose a synthetic demo account and case. Schedule the follow-up due now using that account's authenticated case endpoint. Avoid placing production or real-user cases into a synthetic test run.

For an actual scheduled verification:

1. Publish the workflow, leave the browser, and wait for the next Schedule Trigger time.
2. In n8n Executions, open the run and verify that the trigger is the schedule, not the Manual Trigger. Record its execution ID and timestamp.
3. Verify the HTTP node returned 200 and inspect only its sanitized processed, failed, and jobs fields.
4. In LifeAnchor, inspect the synthetic case and its MCP activity. The expected demo chain includes Gmail search_emails and get_email_details, then LifeLedger finish_followup_attempt. Confirm the ProofGap decision, evidence, and timeline were persisted.
5. Inspect the case's follow-up history and confirm the job status, attempt count, last run time, and next-check time. Refresh the frontend and confirm its displayed status matches the saved verification result.
6. Repeat the same backend request_id only to verify idempotent replay. Use a second execution ID for a distinct scheduled tick.
7. Confirm the workflow execution data shows only sanitized backend metadata. Never export or share the credential value.

The backend claims only jobs that are due and still active for an unresolved, authorized case. It uses PostgreSQL leases and idempotency, persists attempt history, cancels pending jobs after case resolution, and applies bounded job-level retry delays. Synthetic Gmail evidence is never a real financial outcome.

## Troubleshooting

- 401 — Check the n8n Header Auth credential name and confirm its secret matches Render's INTERNAL_SERVICE_TOKEN. Never paste the value into an issue or chat.
- No jobs returned — Check that an active synthetic case has a due queued or retry job. A zero-job response is successful.
- retry job — Inspect its safe error_code and next_check_at. The backend will attempt it after the persisted backoff time.
- failed or expired job — Review the case's MCP activity and Render application logs. Logs should contain sanitized errors only.
- No scheduled execution — Confirm the workflow is published, active, the Schedule Trigger is connected, and the timezone is Asia/Kolkata. A manual run does not test scheduling.
- Gmail behavior — The deployed environment is synthetic demo mode. Live mailbox access remains gated until the dedicated mailbox and OAuth grant are configured and verified.
