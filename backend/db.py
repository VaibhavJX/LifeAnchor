"""PostgreSQL connection, transaction, and persistence models for LifeAnchor.

Production requires DATABASE_URL. SQLite is deliberately unsupported here so
that a misconfigured deployment cannot quietly lose durable writes to a local
file. Local and test instances can point DATABASE_URL at PostgreSQL as well.
"""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Generator, Iterator

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    create_engine,
    event,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from dotenv import load_dotenv


if os.getenv("LIFEANCHOR_MCP_CHILD") != "1":
    load_dotenv()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _database_url(database_url: str | None = None) -> str:
    value = database_url or os.getenv("DATABASE_URL")
    if not value:
        raise RuntimeError("DATABASE_URL is required; no local database fallback is configured")

    parsed = make_url(value)
    if parsed.drivername in {"postgres", "postgresql"}:
        parsed = parsed.set(drivername="postgresql+psycopg")
    if parsed.get_backend_name() != "postgresql":
        raise RuntimeError("LifeAnchor persistence requires PostgreSQL; SQLite fallback is disabled")

    environment = os.getenv("APP_ENV", "development").strip().lower()
    query = dict(parsed.query)
    sslmode = query.get("sslmode", "")
    is_rds = is_rds_host(parsed.host)
    if is_rds and (sslmode != "verify-full" or not query.get("sslrootcert")):
        raise RuntimeError("RDS connections require sslmode=verify-full and sslrootcert in DATABASE_URL")
    if environment in {"production", "prod"}:
        if "sslmode" not in query:
            parsed = parsed.update_query_dict({"sslmode": "require"})
        elif sslmode not in {"verify-full", "verify-ca", "require"}:
            raise RuntimeError("Production PostgreSQL connections must enable TLS with DATABASE_URL sslmode")

    return parsed.render_as_string(hide_password=False)


def is_rds_host(host: str | None) -> bool:
    return bool(host and host.lower().rstrip(".").endswith((".rds.amazonaws.com", ".rds.amazonaws.com.cn")))


class Base(DeclarativeBase):
    pass


JsonDocument = JSON().with_variant(JSONB(), "postgresql")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utc_now)

    cases: Mapped[list["Case"]] = relationship(back_populates="owner")


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_cases_id_user"),
        UniqueConstraint("case_ref", name="uq_cases_case_ref"),
        CheckConstraint("amount_minor IS NULL OR amount_minor >= 0", name="ck_cases_amount_nonnegative"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="ck_cases_currency_iso"),
        CheckConstraint(
            "status IN ('open','waiting','awaiting_user_confirmation','claimed_processing',"
            "'insufficient_evidence','discrepancy_flagged','rejected_match','credit_corroborated',"
            "'user_confirmed_resolved','resolved')",
            name="ck_cases_status",
        ),
        Index("ix_cases_user_updated", "user_id", "updated_at"),
        Index("ix_cases_status_next_check", "status", "next_check_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_ref: Mapped[str] = mapped_column(String(40), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="personal", server_default="personal")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="open", server_default="open")
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str | None] = mapped_column(String(3))
    order_id: Mapped[str | None] = mapped_column(String(160))
    merchant: Mapped[str | None] = mapped_column(String(240))
    source_ref: Mapped[str | None] = mapped_column(String(512))
    source_type: Mapped[str | None] = mapped_column(String(80))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    promised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    timeline: Mapped[list] = mapped_column(JsonDocument, nullable=False, default=list, server_default=text("'[]'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    owner: Mapped[User] = relationship(back_populates="cases")
    evidence_items: Mapped[list["EvidenceItem"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    followup_jobs: Mapped[list["FollowupJob"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    draft_approvals: Mapped[list["DraftApproval"]] = relationship(back_populates="case", cascade="all, delete-orphan")


class EvidenceItem(Base):
    __tablename__ = "evidence_items"
    __table_args__ = (
        ForeignKeyConstraint(["case_id", "user_id"], ["cases.id", "cases.user_id"], ondelete="CASCADE", name="fk_evidence_case_owner"),
        CheckConstraint("amount_minor IS NULL OR amount_minor >= 0", name="ck_evidence_amount_nonnegative"),
        UniqueConstraint("case_id", "source_mode", "source_ref", name="uq_evidence_case_source"),
        Index("ix_evidence_case_created", "case_id", "created_at"),
        Index("ix_evidence_user_source", "user_id", "source_ref"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(60), nullable=False)
    source_mode: Mapped[str | None] = mapped_column(String(40))
    source_ref: Mapped[str | None] = mapped_column(String(512))
    sender_domain: Mapped[str | None] = mapped_column(String(255))
    authentication_results: Mapped[dict | None] = mapped_column(JsonDocument)
    gmail_provenance: Mapped[dict | None] = mapped_column(JsonDocument)
    order_id: Mapped[str | None] = mapped_column(String(160))
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str | None] = mapped_column(String(3))
    txn_ref: Mapped[str | None] = mapped_column(String(255))
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_quote: Mapped[str | None] = mapped_column(String(500))
    provenance_key: Mapped[str | None] = mapped_column(String(1024))
    provenance_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    case: Mapped[Case] = relationship(back_populates="evidence_items")


class FollowupJob(Base):
    __tablename__ = "followup_jobs"
    __table_args__ = (
        ForeignKeyConstraint(["case_id", "user_id"], ["cases.id", "cases.user_id"], ondelete="CASCADE", name="fk_followup_case_owner"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_followup_user_idempotency"),
        CheckConstraint("attempts >= 0", name="ck_followup_attempts_nonnegative"),
        CheckConstraint("status IN ('queued','leased','succeeded','retry','failed','cancelled')", name="ck_followup_status"),
        Index("ix_followup_due", "next_check_at", postgresql_where=text("status IN ('queued','retry')")),
        Index("ix_followup_expired_lease", "lease_expires_at", postgresql_where=text("status = 'leased'")),
        Index("ix_followup_case_created", "case_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", server_default="queued")
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    query_hint: Mapped[str | None] = mapped_column(String(80))
    lease_owner: Mapped[str | None] = mapped_column(String(160))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utc_now)

    case: Mapped[Case] = relationship(back_populates="followup_jobs")


class FollowupRun(Base):
    __tablename__ = "followup_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class FollowupAttempt(Base):
    __tablename__ = "followup_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_no", name="uq_followup_job_attempt"),
        UniqueConstraint("run_id", "job_id", name="uq_followup_run_job"),
        CheckConstraint("attempt_no > 0", name="ck_followup_attempt_positive"),
        CheckConstraint(
            "status IN ('leased','succeeded','retry','failed','cancelled','expired')",
            name="ck_followup_attempt_status",
        ),
    )

    # This identifier also fences a worker whose lease has expired or been cancelled.
    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("followup_jobs.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("followup_runs.id", ondelete="CASCADE"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(100))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DraftApproval(Base):
    __tablename__ = "draft_approvals"
    __table_args__ = (
        ForeignKeyConstraint(["case_id", "user_id"], ["cases.id", "cases.user_id"], ondelete="CASCADE", name="fk_draft_case_owner"),
        CheckConstraint("status IN ('pending','approved_not_sent','rejected')", name="ck_draft_status"),
        CheckConstraint("sent_at IS NULL", name="ck_draft_never_sent_in_phase2"),
        Index("ix_draft_case_created", "case_id", "created_at"),
        Index("ix_draft_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    approval_ref: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    draft_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending", server_default="pending")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utc_now)

    case: Mapped[Case] = relationship(back_populates="draft_approvals")


class McpToolLog(Base):
    __tablename__ = "mcp_tool_logs"
    __table_args__ = (
        ForeignKeyConstraint(["case_id", "user_id"], ["cases.id", "cases.user_id"], ondelete="CASCADE", name="fk_mcp_log_case_owner"),
        CheckConstraint("status IN ('ok','error')", name="ck_mcp_log_status"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="ck_mcp_log_duration"),
        Index("ix_mcp_logs_user_created", "user_id", "created_at"),
        Index("ix_mcp_logs_case_created", "case_id", "created_at"),
        Index("ix_mcp_logs_request", "request_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    case_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    server_name: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(160))
    source_mode: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[dict] = mapped_column(JsonDocument, nullable=False, default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    url = _database_url()
    engine = create_engine(
        url,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
        pool_recycle=int(os.getenv("DB_POOL_RECYCLE_SECONDS", "1800")),
        connect_args={
            "connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "10")),
            # Startup option persists across SQLAlchemy transaction rollbacks.
            "options": "-c timezone=UTC",
        },
    )

    return engine


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency: yield one session and always close it."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def transaction() -> Iterator[Session]:
    """Run work in an atomic transaction, rolling back on every exception."""
    current = get_session_factory()()
    try:
        with current.begin():
            yield current
    finally:
        current.close()


@lru_cache(maxsize=1)
def _migration_heads() -> frozenset[str]:
    script_path = Path(__file__).resolve().parents[1] / "alembic"
    return frozenset(ScriptDirectory(str(script_path)).get_heads())


def health_check() -> dict[str, object]:
    """Check connectivity and the production database migration revision."""
    unavailable = {"ok": False, "database": None, "timezone": None}
    try:
        with get_engine().connect() as connection:
            if os.getenv("APP_ENV", "").strip().lower() in {"production", "prod"}:
                expected_heads = _migration_heads()
                current_heads = MigrationContext.configure(connection).get_current_heads()
                if not expected_heads or frozenset(current_heads) != expected_heads:
                    return unavailable
            row = connection.execute(text("SELECT current_database(), current_setting('TimeZone')")).one()
            return {"ok": True, "database": row[0], "timezone": row[1]}
    except (SQLAlchemyError, RuntimeError, CommandError, ValueError):
        return unavailable


def ensure_schema_for_tests() -> None:
    """Create schema only for isolated tests; production schema uses Alembic."""
    if os.getenv("APP_ENV", "").lower() != "test":
        raise RuntimeError("ensure_schema_for_tests is only available when APP_ENV=test")
    Base.metadata.create_all(get_engine())


def dispose_engine() -> None:
    """Close pooled connections; useful when the test suite swaps database URLs."""
    get_session_factory.cache_clear()
    engine = get_engine()
    engine.dispose()
    get_engine.cache_clear()


class OwnershipError(Exception):
    def __init__(self, status_code: int):
        self.status_code = status_code


def owned_case(session: Session, case_ref: str, user_id: uuid.UUID, *, lock: bool = False) -> Case:
    query = select(Case).where(Case.case_ref == case_ref, Case.user_id == user_id)
    case = session.scalar(query.with_for_update() if lock else query)
    if case is not None:
        return case
    exists = session.scalar(select(Case.id).where(Case.case_ref == case_ref))
    raise OwnershipError(403 if exists is not None else 404)


def append_case_evidence(session: Session, case: Case, values: dict) -> tuple[EvidenceItem, bool]:
    inserted = session.scalar(
        pg_insert(EvidenceItem)
        .values(**values, case_id=case.id, user_id=case.user_id)
        .on_conflict_do_nothing(constraint="uq_evidence_case_source")
        .returning(EvidenceItem)
    )
    if inserted is not None:
        return inserted, True
    existing = session.scalars(select(EvidenceItem).where(
        EvidenceItem.case_id == case.id, EvidenceItem.user_id == case.user_id,
        EvidenceItem.source_mode == values["source_mode"], EvidenceItem.source_ref == values["source_ref"],
    )).one()
    return existing, False


def enqueue_case_followup(session: Session, case: Case, key: str, due_at: datetime,
                          query_hint: str | None = None) -> tuple[FollowupJob, bool]:
    inserted = session.scalar(
        pg_insert(FollowupJob)
        .values(case_id=case.id, user_id=case.user_id, idempotency_key=key, next_check_at=due_at,
                query_hint=query_hint)
        .on_conflict_do_nothing(constraint="uq_followup_user_idempotency")
        .returning(FollowupJob)
    )
    if inserted is not None:
        return inserted, True
    existing = session.scalars(select(FollowupJob).where(
        FollowupJob.user_id == case.user_id, FollowupJob.idempotency_key == key,
    )).one()
    return existing, False
