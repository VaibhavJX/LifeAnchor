# LifeAnchor — AI Follow-through App

**Track a responsibility from the original promise to evidence of completion.**

## What works in this repository

- FastAPI serves the interactive website and exposes case-management and integration routes.
- A custom **LifeLedger MCP server** (`backend/mcp_servers/lifeledger.py`) stores cases, evidence references, status changes, and approval decisions in **Amazon RDS for PostgreSQL** (via `DATABASE_URL` or `PGHOST`/`PGUSER`/`PGPASSWORD`/`PGDATABASE`), with automatic **SQLite** fallback for local development.
- A **read-only Gmail MCP server** (`backend/mcp_servers/gmail_read.py`) supports OAuth2 `gmail.readonly` search and message retrieval over JSON-RPC stdio, alongside the offline **Gmail fixture MCP server** (`backend/mcp_servers/gmail_demo.py`).
- Optional **ElevenLabs** voice summary integration (`POST /api/integrations/elevenlabs/summarize`) when `ELEVENLABS_API_KEY` is configured.
- Optional **n8n** workflow trigger and callback integration (`POST /api/integrations/n8n/trigger` and `POST /api/integrations/n8n/callback`) when `N8N_WEBHOOK_URL` is configured.
- **AWS deployment configuration** (`Dockerfile`, `.dockerignore`, and `deploy/aws/cloudformation.yaml`) for single-Region Amazon ECS Fargate + Application Load Balancer + Amazon ECR + Amazon RDS (PostgreSQL) + Secrets Manager.

## Repository structure

```text
frontend/
  index.html                     Web dashboard served by FastAPI
backend/
  config.py                      Environment configuration for Gmail, ElevenLabs, n8n
  main.py                        FastAPI routes
  mcp_bridge.py                  MCP JSON-RPC client
  integrations/
    elevenlabs_client.py         Optional ElevenLabs TTS summary client
    n8n_client.py                Optional n8n webhook client
  mcp_servers/
    lifeledger.py                Persistent case and evidence MCP tools
    gmail_read.py                Live read-only Gmail MCP server (gmail.readonly)
    gmail_demo.py                Synthetic email fixtures for offline/demo mode
deploy/
  aws/
    cloudformation.yaml          Single-Region ECS Fargate + ALB + ECR template
  n8n/
    followup-workflow.example.json
tests/
  test_flow.py                   Automated lifecycle and integration checks
Dockerfile                       Container build for AWS ECS Fargate
.env.example                     Environment variable template
run.py                           Local app launcher
requirements.txt                 Python dependencies
```

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python run.py
```

Open **http://127.0.0.1:8000**.

Run automated tests:

```bash
python -m unittest discover -s tests -v
```

## Gmail MCP read-only setup

By default `GMAIL_MODE=fixture` uses synthetic demo data. To enable live read-only Gmail search (`https://www.googleapis.com/auth/gmail.readonly`):

1. Set `GMAIL_MODE=live` in `.env` (or AWS Secrets Manager).
2. Provide either `GMAIL_ACCESS_TOKEN`, or `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, and `GMAIL_REFRESH_TOKEN`.
3. Query via `POST /api/gmail/search` with `{"query": "refund OR order", "max_results": 5}`.

## Optional ElevenLabs & n8n configuration

- **ElevenLabs**: Set `ELEVENLABS_API_KEY` (and optionally `ELEVENLABS_VOICE_ID` and `ELEVENLABS_MODEL_ID`) to enable `POST /api/integrations/elevenlabs/summarize`.
- **n8n**: Set `N8N_WEBHOOK_URL` (and optionally `N8N_API_KEY` and `N8N_WEBHOOK_SECRET`) to enable `POST /api/integrations/n8n/trigger` and `POST /api/integrations/n8n/callback`. An importable workflow template is in `deploy/n8n/followup-workflow.example.json`.

Check active integration status anytime at `GET /api/integrations/status`.

## AWS Deployment (ECS Fargate + ECR + ALB)

All resources deploy into your single selected AWS Region via `deploy/aws/cloudformation.yaml`.

1. Deploy the CloudFormation stack (or create the ECR repo first with `DesiredCount=0`):

```bash
aws cloudformation deploy \
  --template-file deploy/aws/cloudformation.yaml \
  --stack-name lifeanchor \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    VpcId=<YOUR_VPC_ID> \
    SubnetIds=<SUBNET_1>,<SUBNET_2> \
    DesiredCount=0 \
    GmailMode=unconfigured
```

2. Build and push the container image to the stack's ECR repository:

```bash
ECR_URI=$(aws cloudformation describe-stacks --stack-name lifeanchor \
  --query "Stacks[0].Outputs[?OutputKey=='ECRRepositoryUri'].OutputValue" --output text)
AWS_REGION=$(aws configure get region)

aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ECR_URI%%/*}"
docker build -t lifeanchor:latest .
docker tag lifeanchor:latest "$ECR_URI:latest"
docker push "$ECR_URI:latest"
```

3. Scale the ECS service to `DesiredCount=1` (and optionally pass `GmailSecretArn`, `ElevenLabsSecretArn`, `N8nWebhookUrl`, `N8nSecretArn`):

```bash
aws cloudformation deploy \
  --template-file deploy/aws/cloudformation.yaml \
  --stack-name lifeanchor \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    VpcId=<YOUR_VPC_ID> \
    SubnetIds=<SUBNET_1>,<SUBNET_2> \
    DesiredCount=1
```

**Security note:** Before exposing this deployment publicly, add authentication, user isolation, and HTTPS (ACM certificate on the ALB listener) before connecting any personal Gmail account.


## wHACKiest developer workflow

LifeAnchor includes the wHACKiest commit helper and README updater. Install the local CLI and initialize it from this repository root:

```sh
pipx install ./tools/whackiest-cli
whackiest init
```

Normal commits open an editor with a suggested category and description; review or edit it before saving. Explicit commit messages are retained and must use one of the nine wHACKiest prefixes. The GitHub Actions workflow refreshes the managed README overview on relevant pushes. It uses repository files and the project brief, does not read .env* files, and requires no external API key. GitHub Actions must be allowed to write repository contents for its README update to commit.

<!-- wHACKiest:generated:start -->
## About LifeAnchor

LifeAnchor helps people follow through on responsibilities by linking each original promise to evidence of completion. The Python/FastAPI web application supports case management, a persistent LifeLedger MCP service, optional read-only Gmail workflows, voice summaries, and n8n automations. Production can use PostgreSQL, with SQLite for local development.

## Project category

Web application

### Features

Describe the main user-facing workflows and pages.

### Architecture

Explain the client, server, and data flow.

## Technologies

Python, Docker, GitHub Actions

## Getting started

```sh
python -m pip install -r requirements.txt
python run.py
```

## Development and testing

```sh
python -m unittest discover -s tests -v
```

<!-- wHACKiest:generated:end -->
