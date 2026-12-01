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
- Local SQLite stores cases for development. It is **not durable on the current Render free-service setup**.

**Not implemented yet:** Gemini/other LLM, live Gmail OAuth, real bank-email checks, autonomous n8n follow-ups, persistent PostgreSQL, and production authentication. Demo emails are simulated; approving a draft does **not** send it.

## Repository structure

```text
frontend/
  index.html                     Web dashboard served by FastAPI
backend/
  main.py                        FastAPI routes
  mcp_bridge.py                  MCP JSON-RPC client
  mcp_servers/
    lifeledger.py                Persistent case and evidence MCP tools
    gmail_demo.py                Synthetic email fixtures (temporary)
tests/
  test_flow.py                   Existing lifecycle checks
data/
  .gitkeep                       Local development data directory
run.py                            Local app launcher
requirements.txt                  Python dependencies
.gitignore                        Local data and secret exclusions
```

## Run locally

Requires Python 3.10+.

```bash
git clone https://github.com/VaibhavJX/LifeAnchor.git
cd LifeAnchor
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

Open **http://127.0.0.1:8000**.

Run existing automated checks with:

```bash
python -m unittest discover -s tests -v
```

## Round 2 implementation order

1. **Security first:** protect routes, isolate users, store secrets outside Git and restrict external integrations to a dedicated test account.
2. **Persistent data:** move LifeLedger records from ephemeral Render SQLite to PostgreSQL.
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

**Security warning:** The current public prototype endpoints are unauthenticated and may expose or modify shared demonstration cases. Do not connect a personal Gmail account, private financial emails or real customer data to this deployment until access control, OAuth state handling and user isolation are implemented.

## Status

**Round 2 foundation — not yet a production-ready app.** Keep the synthetic Gmail fixtures until the live integration is implemented and tested, so the end-to-end workflow remains demonstrable.
