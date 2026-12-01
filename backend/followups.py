"""Durable scheduler claims shared by the API and LifeLedger."""

from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .db import Case, FollowupAttempt, FollowupJob, FollowupRun, User, transaction


FINAL_CASE_STATES = frozenset({"credit_corroborated", "user_confirmed_resolved", "resolved"})
GMAIL_CASE_SOURCES = {"demo": "Gmail fixture", "live": "Gmail live"}
ACTIVE_JOB_STATES = ("queued", "retry", "leased")
MAX_ATTEMPTS = 4
LEASE_DURATION = timedelta(minutes=10)
FAILURE_CODES = frozenset({
    "database_unavailable", "tool_unavailable", "tool_timeout", "gmail_invalid_output",
    "evidence_invalid_output", "evidence_timeout", "evidence_unavailable", "evidence_configuration",
    "invalid_tool_input", "conflict", "job_error",
})
TEMPORARY_ERRORS = frozenset({
    "database_unavailable", "tool_unavailable", "tool_timeout", "evidence_timeout", "evidence_unavailable",
})


@dataclass(frozen=True)
class Claim:
    attempt_id: UUID
    job_id: UUID
    case_id: UUID
    case_ref: str
    user_id: UUID
    order_id: str | None
    query_hint: str | None


def _now(session):
    return session.scalar(select(func.clock_timestamp()))


def start_run(request_id):
    # Do not retain or echo the caller's identifier verbatim.
    key = sha256(request_id.encode()).hexdigest()
    with transaction() as session:
        run_id = session.scalar(
            pg_insert(FollowupRun).values(request_key=key)
            .on_conflict_do_nothing(index_elements=[FollowupRun.request_key])
            .returning(FollowupRun.id)
        )
        if run_id is not None:
            return run_id, True
        return session.scalar(select(FollowupRun.id).where(FollowupRun.request_key == key)), False


def run_result(run_id):
    with transaction() as session:
        attempts = session.scalars(select(FollowupAttempt).where(FollowupAttempt.run_id == run_id)
                                   .order_by(FollowupAttempt.started_at, FollowupAttempt.job_id)).all()
        return {
            "request_id": run_id.hex,
            "processed": sum(attempt.status == "succeeded" for attempt in attempts),
            "failed": sum(attempt.status in {"retry", "failed", "expired"} for attempt in attempts),
            "jobs": [
                {"job_id": str(attempt.job_id), "status": attempt.status,
                 **({"error_code": attempt.error_code} if attempt.error_code else {}),
                 **({"next_check_at": attempt.retry_at.isoformat()} if attempt.retry_at else {})}
                for attempt in attempts
            ],
        }


def sync_case_schedule(session, case):
    session.flush()
    case.next_check_at = session.scalar(select(func.min(FollowupJob.next_check_at)).where(
        FollowupJob.case_id == case.id, FollowupJob.user_id == case.user_id,
        FollowupJob.status.in_(ACTIVE_JOB_STATES),
    ))


def _leased_attempt(session, job):
    if job.status == "leased" and job.lease_owner:
        try:
            attempt_id = UUID(job.lease_owner)
        except ValueError:  # A legacy lease may have held a process name.
            return None
        return session.scalar(select(FollowupAttempt).where(
            FollowupAttempt.id == attempt_id, FollowupAttempt.job_id == job.id, FollowupAttempt.status == "leased",
        ))
    return None


def _close_attempt(attempt, status, timestamp, error=None, retry_at=None):
    if attempt is not None:
        attempt.status = status
        attempt.finished_at = timestamp
        attempt.error_code = error
        attempt.retry_at = retry_at


def _settle_job(job, attempt, status, timestamp, *, error=None, retry_at=None):
    _close_attempt(attempt, status, timestamp, error, retry_at)
    job.status = status
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error_code = error
    if retry_at is not None:
        job.next_check_at = retry_at


def claim_due(run_id, *, source=GMAIL_CASE_SOURCES["demo"], owner_id=None):
    """Return (found_due_job, claim). Locks are released before provider calls."""
    with transaction() as session:
        timestamp = _now(session)
        expires = or_(FollowupJob.lease_expires_at <= timestamp, FollowupJob.lease_expires_at.is_(None))
        handled = select(FollowupAttempt.id).where(
            FollowupAttempt.run_id == run_id, FollowupAttempt.job_id == FollowupJob.id,
        ).exists()
        mailbox_owner = (Case.user_id == owner_id) if source == GMAIL_CASE_SOURCES["live"] else True
        row = session.execute(
            select(FollowupJob, Case)
            .join(Case, and_(FollowupJob.case_id == Case.id, FollowupJob.user_id == Case.user_id))
            .join(User, Case.user_id == User.id)
            .where(
                User.is_active.is_(True), Case.status.not_in(FINAL_CASE_STATES),
                Case.source_type == source, Case.category == "refund", mailbox_owner,
                FollowupJob.next_check_at <= timestamp, ~handled,
                or_(FollowupJob.status.in_(("queued", "retry")), and_(FollowupJob.status == "leased", expires)),
            )
            .order_by(FollowupJob.next_check_at, FollowupJob.id)
            .limit(1)
            # Every writer takes the case lock before the job lock. SKIP LOCKED
            # lets overlapping ticks work on other cases without waiting here.
            .with_for_update(of=Case, skip_locked=True)
        ).one_or_none()
        if row is None:
            return False, None
        job, case = row
        session.refresh(job, with_for_update=True)
        timestamp = _now(session)
        was_leased = job.status == "leased"
        if (case.status in FINAL_CASE_STATES or job.status not in ACTIVE_JOB_STATES or job.next_check_at > timestamp
                or (was_leased and job.lease_expires_at is not None and job.lease_expires_at > timestamp)):
            return True, None
        if not _active_user(session, case.user_id):
            return True, None
        if was_leased:
            _close_attempt(_leased_attempt(session, job), "expired", timestamp, "lease_expired")
        if job.attempts >= MAX_ATTEMPTS:
            _settle_job(job, None, "failed", timestamp, error="lease_expired" if was_leased else "job_error")
            sync_case_schedule(session, case)
            return True, None
        job.attempts += 1
        attempt = FollowupAttempt(job_id=job.id, run_id=run_id, attempt_no=job.attempts,
                                  status="leased", started_at=timestamp)
        session.add(attempt)
        session.flush()
        job.status = "leased"
        job.lease_owner = attempt.id.hex
        job.lease_expires_at = timestamp + LEASE_DURATION
        job.last_attempt_at = timestamp
        return True, Claim(attempt.id, job.id, case.id, case.case_ref, case.user_id, case.order_id, job.query_hint)


def _active_user(session, user_id):
    return session.scalar(select(User.is_active).where(User.id == user_id).with_for_update(read=True)) is True


def _lock_job(session, case, job_id):
    return session.scalar(select(FollowupJob).where(
        FollowupJob.id == job_id, FollowupJob.case_id == case.id, FollowupJob.user_id == case.user_id,
    ).with_for_update())


def _lock_lease(session, case, job_id, attempt_id):
    job = _lock_job(session, case, job_id)
    timestamp = _now(session)
    if (job is None or job.status != "leased" or job.lease_owner != attempt_id.hex
            or job.lease_expires_at is None or job.lease_expires_at <= timestamp):
        return None
    attempt = _leased_attempt(session, job)
    return (job, attempt, timestamp) if attempt is not None else None


def _eligible_case(session, case):
    return (case.status not in FINAL_CASE_STATES and case.source_type in GMAIL_CASE_SOURCES.values()
            and case.category == "refund" and _active_user(session, case.user_id))


def _lock_claim_case(session, claim):
    return session.scalar(select(Case).where(
        Case.id == claim.case_id, Case.user_id == claim.user_id,
    ).with_for_update())


def claim_is_active(claim):
    with transaction() as session:
        case = _lock_claim_case(session, claim)
        return (case is not None and _eligible_case(session, case)
                and _lock_lease(session, case, claim.job_id, claim.attempt_id) is not None)


def begin_completion(session, case, job_id, attempt_id):
    """LifeLedger calls this with the case locked, before changing any evidence."""
    lease = _lock_lease(session, case, job_id, attempt_id)
    if lease is None:
        return None
    job, attempt, timestamp = lease
    if not _eligible_case(session, case):
        _settle_job(job, attempt, "cancelled", timestamp)
        sync_case_schedule(session, case)
        return None
    return job, attempt


def complete_claim(session, case, job, attempt):
    _settle_job(job, attempt, "succeeded", _now(session))
    sync_case_schedule(session, case)


def settle_failure(claim, error):
    error = error if error in FAILURE_CODES else "job_error"
    with transaction() as session:
        case = _lock_claim_case(session, claim)
        lease = _lock_lease(session, case, claim.job_id, claim.attempt_id) if case else None
        if lease is None:
            return
        job, attempt, timestamp = lease
        if not _eligible_case(session, case):
            _settle_job(job, attempt, "cancelled", timestamp)
        elif error in TEMPORARY_ERRORS and job.attempts < MAX_ATTEMPTS:
            retry_at = timestamp + timedelta(seconds=60 * 2 ** (job.attempts - 1))
            _settle_job(job, attempt, "retry", timestamp, error=error, retry_at=retry_at)
        else:
            _settle_job(job, attempt, "failed", timestamp, error=error)
        sync_case_schedule(session, case)


def cancel_job(session, job):
    if job.status not in ACTIVE_JOB_STATES:
        return False
    _settle_job(job, _leased_attempt(session, job), "cancelled", _now(session))
    return True


def cancel_case_jobs(session, case):
    jobs = session.scalars(select(FollowupJob).where(
        FollowupJob.case_id == case.id, FollowupJob.user_id == case.user_id,
        FollowupJob.status.in_(ACTIVE_JOB_STATES),
    ).with_for_update()).all()
    for job in jobs:
        cancel_job(session, job)
    sync_case_schedule(session, case)
