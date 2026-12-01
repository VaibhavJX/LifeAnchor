#!/usr/bin/env bash
set -euo pipefail

python -m alembic upgrade head
exec python -m uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-10000}"
