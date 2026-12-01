"""Clear fixture records from the explicitly marked, local synthetic demo database."""

import argparse
import os
import sys

import psycopg
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


DATABASE = "lifeanchor_synthetic_demo"
MARKER = "LifeAnchor synthetic demo only"
DEMO_EMAIL = "demo@lifeanchor.example.com"
LOOPBACK = {"127.0.0.1", "::1"}


class ResetRefused(Exception):
    """The configured target could not be confirmed as a synthetic demo."""


def reset_demo(*, apply: bool) -> tuple[int, int, int]:
    if (os.getenv("APP_ENV"), os.getenv("GMAIL_MODE")) != ("demo", "demo"):
        raise ResetRefused("Set APP_ENV=demo and GMAIL_MODE=demo explicitly.")
    if os.getenv("LIFEANCHOR_GMAIL_MODE", "") not in {"", "demo", "fixture"}:
        raise ResetRefused("The Gmail adapter must be in fixture mode.")

    target = os.getenv("LIFEANCHOR_DEMO_DATABASE_URL")
    if not target:
        raise ResetRefused("Export LIFEANCHOR_DEMO_DATABASE_URL explicitly.")
    url = make_url(target)
    if (url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in LOOPBACK
            or url.database != DATABASE or not url.username or not url.port or url.query):
        raise ResetRefused("Use the dedicated local demo DSN with a literal loopback address and port.")

    # Pin connection options so ambient libpq settings cannot redirect the reset.
    with psycopg.connect(host=url.host, hostaddr=url.host, port=url.port, dbname=DATABASE,
                         user=url.username, password=url.password or "", sslmode="disable",
                         connect_timeout=5, options="-c search_path=pg_catalog") as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), host(inet_server_addr()), shobj_description(oid, 'pg_database') "
                "FROM pg_database WHERE datname = current_database()"
            )
            database, address, marker = cursor.fetchone()
            if database != DATABASE or address not in LOOPBACK or marker != MARKER:
                raise ResetRefused("The database server has no matching synthetic demo marker.")

            # Check data and clear it in one transaction, with app writes locked out.
            cursor.execute("SET LOCAL lock_timeout = '5s'")
            cursor.execute(
                "LOCK TABLE public.users, public.cases, public.evidence_items, public.followup_jobs, "
                "public.followup_runs, public.followup_attempts, public.draft_approvals, public.mcp_tool_logs "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
            cursor.execute(
                "SELECT EXISTS (SELECT FROM public.users WHERE email_normalized IS DISTINCT FROM %s) "
                "OR EXISTS (SELECT FROM public.cases WHERE source_type IS DISTINCT FROM 'Gmail fixture') "
                "OR EXISTS (SELECT FROM public.evidence_items WHERE source_mode IS DISTINCT FROM 'fixture_demo') "
                "OR EXISTS (SELECT FROM public.mcp_tool_logs WHERE source_mode = 'live_gmail' OR server_name = 'gmail_live')",
                (DEMO_EMAIL,),
            )
            if cursor.fetchone()[0]:
                raise ResetRefused("The database contains accounts or records outside the synthetic demo.")

            cursor.execute(
                "SELECT (SELECT count(*) FROM public.cases), (SELECT count(*) FROM public.followup_runs), "
                "(SELECT count(*) FROM public.mcp_tool_logs)"
            )
            counts = cursor.fetchone()
            if apply:
                # The demo account stays. Case and job foreign keys remove their dependent rows.
                cursor.execute("DELETE FROM public.cases")
                cursor.execute("DELETE FROM public.followup_runs")
                cursor.execute("DELETE FROM public.mcp_tool_logs")
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Reset the marked demo database. Default is a dry run.")
    args = parser.parse_args()
    try:
        cases, runs, traces = reset_demo(apply=args.apply)
    except ResetRefused as exc:
        print(f"Demo reset refused. {exc}", file=sys.stderr)
        return 1
    except (ArgumentError, ValueError, psycopg.Error):
        print("Demo reset stopped. Check the dedicated DSN, database permissions and migrations.", file=sys.stderr)
        return 1
    action = "Cleared" if args.apply else "Dry run would clear"
    print(f"{action} {cases} cases, {runs} scheduler runs and {traces} tool traces, plus dependent records.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
