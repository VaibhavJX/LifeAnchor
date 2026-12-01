# LifeAnchor

Track what was promised, collect supporting evidence, and keep following up until you can explain the outcome. A merchant's claim that a refund was issued leaves the refund open. ProofGap keeps bank corroboration, explicit user confirmation, and simulated outcomes distinct.

This branch is the integrated WHACKIEST 2026 Round 2 demo for **Make MCP Matter**. The app uses FastAPI, PostgreSQL, and real Gmail and LifeLedger MCP subprocesses. The default demo inbox and intent extractor use synthetic fixtures.

## Run locally

Use Python 3.11 or later. The tested runtime is pinned in `.python-version`.

```bash
git clone --branch integration/lifeanchor-final https://github.com/VaibhavJX/LifeAnchor.git
cd LifeAnchor
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Create a local PostgreSQL database and set its DSN in `.env`. The optional `scripts/setup_local_postgres.sh` creates separate development and test databases using PostgreSQL 16 from Homebrew. On other systems, create equivalent databases and configure `DATABASE_URL` and `TEST_DATABASE_URL`. Generate independent random values of at least 32 bytes for `JWT_SECRET` and `INTERNAL_SERVICE_TOKEN`. Keep `GMAIL_MODE=demo` for the demo.

```bash
python -m alembic upgrade head
python run.py
```

Open the [local app](http://127.0.0.1:8000) and register. Use the order #1042 example to exercise the synthetic refund.

## Tests and operation

- Run `./scripts/run_database_tests.sh` with a separate PostgreSQL `TEST_DATABASE_URL` ending in `_test`. The script checks the connected database before applying migrations.
- Import [the n8n workflow](deploy/n8n/followup-workflow.json) for scheduled checks. Follow the [n8n Cloud setup guide](docs/n8n-setup.md) to attach the Header Auth credential, publish the workflow, and verify a real scheduled run. The workflow export contains no secret values.
- Use the [judge demo and deployment guide](docs/demo-and-deployment.md) for the complete walk-through, browser test, environment, and staging checks.
- Read the [architecture](docs/final-architecture.md), [branch recovery and security report](docs/recovery-and-security.md), and [integration verification](docs/integration-verification.md) for the implementation and remaining cloud checks.

## Deploy on Render

Apply [`render.yaml`](render.yaml) from `integration/lifeanchor-final` in Render. It provisions a web service and a same-region private Render Postgres database, generates separate authentication keys, and runs the database migrations at startup. The site starts in synthetic demo mode. Provenance can be downloaded directly from the saved case, and narration has a text fallback. See the [Render deployment and demo guide](docs/demo-and-deployment.md#render-deployment-and-migrations).
