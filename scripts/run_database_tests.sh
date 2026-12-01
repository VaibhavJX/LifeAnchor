#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${project_dir}"

if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
  TEST_DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:55432/lifeanchor_test"
fi
export TEST_DATABASE_URL
export DATABASE_URL="${TEST_DATABASE_URL}"
export APP_ENV=test

PYTHONPATH="${project_dir}/tests${PYTHONPATH:+:${PYTHONPATH}}" "${project_dir}/.venv/bin/python" - <<'PY'
from database_test_support import test_url
from backend.db import health_check

if health_check()["database"] != test_url.database:
    raise SystemExit("Test migrations require a connection to the configured isolated _test database.")
PY
"${project_dir}/.venv/bin/alembic" upgrade head
"${project_dir}/.venv/bin/python" -m unittest discover -s tests -v
