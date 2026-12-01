# Judge demo and deployment

## Demonstration

Use a local app with `GMAIL_MODE=demo`, an isolated PostgreSQL database, and the published n8n workflow pointing at that app. Keep all examples synthetic.

1. Create an account and open **New responsibility**. Choose **Use order #1042 example** and submit **Track my ₹2,499 headphone refund for order #1042**.
2. Show **Return acknowledged**, the ₹2,499 expectation, and the promised date. Open **MCP activity for this case** to see the actual Gmail and LifeLedger calls used to create it.
3. Choose **Check for refund evidence**. Show **Refund claimed**. Open the alert for `mail-credit-unrelated` and show the different order and equal amount. The case remains open.
4. Prepare a draft, edit it, and approve it. Show **Approved · Unsent**. You can also reject a separate draft.
5. In **Follow-ups**, choose **Include matching synthetic bank credit**. Leave the time blank and select **Schedule follow-up**. Show the **queued** job. A published n8n trigger runs due checks. Refresh the case after it runs.
6. Show **Credit corroborated** with **Simulated evidence**. The independent merchant reference `REF-1042`, matching bank reference, exact amount and currency, and valid transaction date support only this fixture outcome.
7. Select **Explain my case**. The player appears when approved ElevenLabs and S3 are available. Otherwise show the text explanation and its simulation disclosure. **Get provenance link** uses the owner-authorized private archive when S3 is configured.
8. Open **Integration health** and **MCP activity**. The statuses distinguish observed service activity, demo mode, and pending configuration. The dashboard shows the new status using saved case data.
9. To show explicit confirmation, create a separate synthetic case, run a manual check and choose **Confirm I received it** after matching merchant evidence. Its outcome is **User-confirmed receipt**.

The default n8n interval is five minutes. For a local demonstration, reduce it temporarily or use the workflow’s Manual Trigger to debug an HTTP request. The schedule runs independently of the website.

## Import n8n

1. Import [followup-workflow.json](../deploy/n8n/followup-workflow.json) into an authorized n8n instance. Set the **Run due follow-ups** URL to your approved HTTPS backend plus `/api/internal/followups/run`. A self-hosted local n8n instance may point to a loopback test app.
2. In n8n, create a **Header Auth** credential. Set the name to `X-Service-Token` and its value to the backend's `INTERNAL_SERVICE_TOKEN`. Attach it to the HTTP Request node. Keep all Gmail, JWT, AWS, and model credentials on the backend.
3. Run **Test one run**, confirm HTTP 200 and the sanitized output, then publish the workflow. The execution ID is stable across node retries. The HTTP node retries up to three attempts with five seconds between attempts. The backend controls individual job backoff. The final node reports terminal job failures without carrying credentials. [n8n Schedule Trigger](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.scheduletrigger/) · [n8n HTTP Request](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest/)
4. Leave a test job due, wait for the Schedule Trigger, and inspect the run result and case timeline. A successful scheduled run records the underlying job and attempt in PostgreSQL.

## Environment

| Purpose | Settings |
| --- | --- |
| Backend | `APP_ENV=production`, a TLS-secured `DATABASE_URL`, independent `JWT_SECRET` and `INTERNAL_SERVICE_TOKEN`, and exact `CORS_ALLOW_ORIGINS` if the frontend is hosted separately. |
| Demo and Gmail | `GMAIL_MODE=demo` by default. For an approved live staging check, set the internal actor UUID in `GMAIL_MAILBOX_OWNER_ID`, the allowed address in `LIFEANCHOR_GMAIL_TEST_MAILBOX`, and the server-side `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET` and `GMAIL_REFRESH_TOKEN`. The grant must be `gmail.readonly` and `LIFEANCHOR_EVIDENCE_MODE=gemini` must be enabled. Verify ownership and grant before using live Gmail on the shared deployment. |
| Gemini | `LIFEANCHOR_INTENT_MODE` and `LIFEANCHOR_EVIDENCE_MODE` support `fixture` and `gemini`. Set `GEMINI_API_KEY` and `GEMINI_MODEL` for the real provider. |
| Storage and speech | `AWS_REGION`, `S3_BUCKET`, `S3_EXPECTED_BUCKET_OWNER`, a scoped IAM runtime role or approved credentials, and optionally `S3_PRESIGN_TTL_SECONDS`. Speech uses `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` and optional `ELEVENLABS_MODEL_ID`. |
| Test database and reset | `TEST_DATABASE_URL` points to an isolated database ending in `_test`. The standalone reset reads `LIFEANCHOR_DEMO_DATABASE_URL` only, with `APP_ENV=demo` and `GMAIL_MODE=demo`. See the [dedicated database marker](member-3-phase-9-release.md#reset-a-local-synthetic-demo). |

## Render staging and migrations

1. Use an approved staging web service connected to `integration/lifeanchor-final`. The checkout pins Python 3.14.7. Build with `python -m pip install -r requirements.txt`. Start with `uvicorn backend.main:app --host 0.0.0.0 --port "$PORT"`. Configure `/api/health` as the health check. Frontend assets are served by the same app. [Render FastAPI deployment](https://render.com/docs/deploy-fastapi) · [Python version settings](https://render.com/docs/python-version)
2. Use [the RDS network and role guide](member-3-rds-setup.md) to verify private routing or narrowly scoped ingress and the RDS CA. Set `DATABASE_URL` through the Render secret store, with `sslmode=verify-full` and `sslrootcert` for AWS RDS. Apply schema changes from an authorized connection using `python -m alembic upgrade head` with the migration role. The runtime role needs the existing tables and migration-version read access. Readiness requires revision `932cfae0f419`.
3. Keep the S3 bucket private and use the [scoped policy and storage checks](member-3-phase-8-storage-audio.md#manual-aws-and-elevenlabs-setup). Verify an unsigned read is denied and a signed request expires. Install independent backend secrets and configure a rate limit for registration and login at the ingress before public use.
4. Repeat the local sign-off with the staging URL and an authorized synthetic mailbox. Verify persisted history after a controlled restart. Publish the n8n workflow only after the integration branch has a healthy staging endpoint.
5. Promote only after the [verification report](integration-verification.md) reflects the actual staging results.

## Repeat the browser checks locally

Use a fresh synthetic demo database and an installed Chrome. Install Playwright outside the backend runtime, then point the browser test at the running app and the installed module. The test uses the synthetic demo account and supports a fresh database on each run.

```bash
browser_tools="$(mktemp -d)"
npm install --prefix "$browser_tools" playwright-core
LIFEANCHOR_BROWSER_BASE=http://127.0.0.1:8000 \
LIFEANCHOR_PLAYWRIGHT_PATH="$browser_tools/node_modules/playwright-core/index.mjs" \
node tests/browser_lifecycle.mjs
```

Set `LIFEANCHOR_BROWSER_WAIT_SCHEDULER=1` with the local n8n test workflow published, configured to tick every ten seconds. Without this flag the browser test exercises explicit receipt confirmation. Optionally set `LIFEANCHOR_BROWSER_ARTIFACTS` to save the desktop and mobile screenshots.
