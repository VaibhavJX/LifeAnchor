#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pg_prefix="$(brew --prefix postgresql@16)"
pgdata="${project_dir}/work/pgdata"
pg_ctl="${pg_prefix}/bin/pg_ctl"
initdb="${pg_prefix}/bin/initdb"
createdb="${pg_prefix}/bin/createdb"
psql="${pg_prefix}/bin/psql"

if [[ ! -s "${pgdata}/PG_VERSION" ]]; then
  mkdir -p "${project_dir}/work"
  "${initdb}" -D "${pgdata}" --username=postgres --auth-local=trust --auth-host=trust
fi

if ! "${pg_ctl}" -D "${pgdata}" status >/dev/null 2>&1; then
  "${pg_ctl}" -D "${pgdata}" -l "${pgdata}/server.log" -o "-h 127.0.0.1 -p 55432" start
fi

for database_name in lifeanchor_dev lifeanchor_test; do
  exists="$("${psql}" -h 127.0.0.1 -p 55432 -U postgres -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname = '${database_name}'")"
  if [[ "${exists}" != "1" ]]; then
    "${createdb}" -h 127.0.0.1 -p 55432 -U postgres "${database_name}"
  fi
done

echo "Local PostgreSQL is listening on 127.0.0.1:55432. Databases: lifeanchor_dev, lifeanchor_test."
