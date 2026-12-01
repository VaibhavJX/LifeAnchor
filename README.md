# LifeAnchor — AI Follow-through App

**Track a responsibility from the original promise to evidence of completion.**

[Open the hosted LifeAnchor website](https://lifeanchor-hackathon.onrender.com) · [GitHub repository](https://github.com/VaibhavJX/LifeAnchor)

**wHACKiest 2026 · Track 1: Make MCP Matter — Less Magic, More Utility**

## Project direction

LifeAnchor is being developed into a responsive web application for tracking refunds, applications, appointments and other responsibilities. The proposed **ProofGap** engine identifies which evidence supports a case and what is still missing. The intended flow is:

**Discover → Extract → Create case → Follow up → Match evidence → Explain outcome → Request approval when needed**

## What works in this repository today

- FastAPI serves the interactive website and exposes case-management routes.
- A custom **LifeLedger MCP server** stores cases, evidence references, status changes and approval decisions.
- An MCP JSON-RPC client connects the backend to LifeLedger and a **fixture-based Gmail demo MCP server**.
- A refund demo tests correct, missing, and mismatched notifications.
- The UI displays cases, timelines, proposed actions and tool traces.
- LifeLedger stores cases, evidence, approvals, and tool logs in PostgreSQL through `DATABASE_URL`. The schema also includes storage for follow-up jobs.

- Users can register and sign in. Backend cases, approvals, and activity are scoped to the signed-in user.

**Planned:** Gemini/other LLM, live Gmail OAuth, bank-credit checks, and n8n follow-ups. Demo emails are simulated, and draft approval only records the decision.

## Repository structure

```text
frontend/
  index.html                     Web dashboard served by FastAPI
backend/
  main.py                        FastAPI routes and database health check
  auth.py                        Registration, login, JWT and scheduler credential checks
  db.py                          PostgreSQL models, connections, transactions and ownership checks
  mcp_bridge.py                  MCP JSON-RPC client
  mcp_servers/
    lifeledger.py                Persistent case and evidence MCP tools
    gmail_demo.py                Synthetic email fixtures (temporary)
alembic/versions/                PostgreSQL schema migrations
tests/                           PostgreSQL and lifecycle checks
data/
  .gitkeep                       Local development data directory
run.py                            Local app launcher
requirements.txt                  Python dependencies
.gitignore                        Local data and secret exclusions
.env.example                      Local defaults and RDS configuration example
```

## Run locally

Requires Python 3.11 or later.

```bash
git clone --branch feat/m3-aws-proofgap https://github.com/VaibhavJX/LifeAnchor.git
cd LifeAnchor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set JWT_SECRET and INTERNAL_SERVICE_TOKEN in .env before starting the app.
./scripts/setup_local_postgres.sh
alembic upgrade head
python run.py
```

The setup script uses PostgreSQL 16 installed through Homebrew. On other platforms, start a local PostgreSQL server, create separate development and test databases, and point `DATABASE_URL` and `TEST_DATABASE_URL` at them. The test database name must end in `_test`. Set independent random values of at least 32 bytes for the two secrets. Open **http://127.0.0.1:8000** and create an account. See the [Phase 3 authentication handoff](docs/member-3-phase-3-auth.md) for request examples and CORS configuration.

Run existing automated checks with:

```bash
./scripts/run_database_tests.sh
```

## Round 2 implementation order

1. **Security first:** protect routes, isolate users, store secrets outside Git and restrict external integrations to a dedicated test account.
2. **Persistent data:** deploy the LifeLedger PostgreSQL schema and verify durability on the target database.
3. **Real LLM:** use structured extraction to identify responsibility, amount, reference and due date, with validation in code.
4. **Gmail:** authorize a dedicated synthetic test mailbox through OAuth and expose read/search capabilities through MCP.
5. **ProofGap:** match merchant messages against bank-notification emails, track uncertainty, and distinguish merchant-issued from user-confirmed or independently corroborated receipt.
6. **n8n:** add authenticated, scheduled follow-up workflows that call the backend; keep verification rules and case ownership in LifeAnchor.
7. **Optional:** sponsor-powered voice summaries with ElevenLabs or sponsor-suitable scheduling with AWS if time permits.

Do not interpret an email about a refund being **issued** as proof it was **credited**. A matching bank notification is stronger corroboration, but can still require authentication and reference checks.

## Deployment

Render is already connected to `main` and automatically deploys new commits.

- URL: https://lifeanchor-hackathon.onrender.com
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-10000}`

For the Member 3 release branch, set `DATABASE_URL` and apply `alembic upgrade head` before startup. Deployment, synthetic demo reset, and team handoff instructions are in the [Phase 9 release report](docs/member-3-phase-9-release.md). The [Member 3 RDS guide](docs/member-3-rds-setup.md) covers the network, database roles, and certificate verification.

This branch protects its API routes with account or scheduler credentials. The deployed service on `main` uses a separate revision. Use synthetic Gmail fixtures until the team's Gate 1 checks pass and the live mailbox integration is reviewed.

## Status

**Round 2 foundation — not yet a production-ready app.** Keep the synthetic Gmail fixtures until the live integration is implemented and tested, so the end-to-end workflow remains demonstrable.
