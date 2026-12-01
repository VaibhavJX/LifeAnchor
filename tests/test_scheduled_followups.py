"""Verify scheduler concurrency and recovery against isolated PostgreSQL."""

import os
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from subprocess import TimeoutExpired
from threading import Event
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from auth_test_support import bearer, delete_account, new_account
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from test_lifeledger import running_application

from backend import main
from backend.db import Case, FollowupAttempt, FollowupJob, FollowupRun, User, transaction, utc_now
from backend.followups import MAX_ATTEMPTS, claim_due, start_run
from backend.mcp_bridge import call_mcp
from backend.mcp_servers import lifeledger
from backend.workflow_fixtures import fixture_evidence


ENDPOINT = "/api/internal/followups/run"


class ScheduledFollowups(unittest.TestCase):
    def setUp(self):
        modes = patch.dict(os.environ, {"GMAIL_MODE": "demo", "LIFEANCHOR_INTENT_MODE": "fixture",
                                        "LIFEANCHOR_EVIDENCE_MODE": "fixture"})
        modes.start()
        self.addCleanup(modes.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        _, self.account = new_account(self.client)
        self.addCleanup(delete_account, self.account)
        self.auth = bearer(self.account)
        self.user_id = UUID(self.account["user"]["id"])
        self.service = {"X-Service-Token": os.environ["INTERNAL_SERVICE_TOKEN"]}

    def key(self):
        key = f"test-{uuid4().hex}"
        def cleanup():
            with transaction() as session:
                session.execute(delete(FollowupRun).where(FollowupRun.request_key == sha256(key.encode()).hexdigest()))
        self.addCleanup(cleanup)
        return key

    def case(self, *, mail=True):
        payload = {"prompt": "Track my ₹2,499 refund for order #1042"} if mail else {"title": "Manual refund"}
        response = self.client.post("/api/cases", headers=self.auth, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return f"/api/cases/{response.json()['case_id']}"

    def queue(self, case, *, due=None, key=None, auth=None):
        response = self.client.post(case + "/followups", headers={
            **(auth or self.auth), "Idempotency-Key": key or uuid4().hex,
        }, json={"next_check_at": due} if due else {})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["job_id"]

    def tick(self, key=None, *, client=None):
        response = (client or self.client).post(
            ENDPOINT, headers=self.service, json={"request_id": key or self.key(), "limit": 5},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def get_case(self, case):
        return self.client.get(case, headers=self.auth).json()

    def assert_job(self, result, job_id, status, *, processed=0, failed=0):
        self.assertEqual(result["processed"], processed)
        self.assertEqual(result["failed"], failed)
        self.assertEqual([(job["job_id"], job["status"]) for job in result["jobs"]], [(job_id, status)])
        UUID(result["request_id"])

    def test_authentication_validation_and_live_mode_gate(self):
        for headers in ({}, {"X-Service-Token": "invalid"}, self.auth,
                        {"X-Service-Token": self.account["access_token"]}):
            result = self.client.post(ENDPOINT, headers=headers, json={"request_id": self.key()})
            self.assertEqual(result.status_code, 401)
            self.assertEqual(result.json()["error"]["code"], "invalid_service_token")
        self.assertEqual(self.client.post(ENDPOINT, content=b"{").status_code, 401)
        self.assertEqual(self.client.post(ENDPOINT, headers=self.service, content=b"{").status_code, 422)
        invalid = self.client.post(ENDPOINT, headers=self.service, json={
            "request_id": self.key(), "user_id": str(self.user_id),
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(str(self.user_id), invalid.text)
        with patch.dict(os.environ, {"GMAIL_MODE": "live", "GMAIL_MAILBOX_OWNER_ID": str(self.user_id)}), \
                patch("backend.main.call_mcp") as tool:
            blocked = self.client.post(ENDPOINT, headers=self.service, json={"request_id": self.key()})
            self.assertEqual(blocked.status_code, 503)
            self.assertEqual(blocked.json()["error"]["code"], "gmail_unavailable")
            tool.assert_not_called()
        self.assertEqual(self.tick()["jobs"], [])

    def test_success_uses_mcp_gemini_and_proofgap_with_duplicate_suppression(self):
        case = self.case()
        queue_key = uuid4().hex
        job_id = self.queue(case, key=queue_key)
        self.assertEqual(self.queue(case, key=queue_key), job_id)
        run_key = self.key()
        extract = AsyncMock(side_effect=lambda envelope: fixture_evidence(envelope["message_id"]).model_copy(
            update={"sender_domain": "untrusted.example.org"},
        ))
        with patch.dict(os.environ, {"LIFEANCHOR_EVIDENCE_MODE": "gemini"}), \
                patch("backend.main.extract_email_evidence", new=extract):
            result = self.tick(run_key)
            self.assert_job(result, job_id, "succeeded", processed=1)
            self.assertEqual(self.tick(run_key), result)
        self.assertEqual(extract.await_count, 3)
        for invocation in extract.await_args_list:
            (mail,) = invocation.args
            self.assertEqual(set(mail), {"message_id", "from", "sender_domain", "subject", "date", "snippet",
                                        "body", "authentication_results", "source_mode"})
            self.assertEqual(mail["source_mode"], "fixture_demo")
            self.assertNotIn(mail["body"], str(result))
        self.assertNotIn(run_key, str(result))
        self.assertNotIn(self.service["X-Service-Token"], str(result))
        first = self.get_case(case)
        self.assertEqual(first["verification_status"], "CLAIMED_PROCESSING")
        self.assertTrue(first["proofgap"]["case_open"])
        self.assertTrue(first["simulated"])
        self.assertEqual({item["source_ref"] for item in first["evidence"]},
                         {"mail-return-1042", "mail-1042-issued", "mail-credit-unrelated"})
        self.assertNotIn("untrusted.example.org", str(first))
        self.assertTrue({"search_emails", "get_email_details", "finish_followup_attempt"}.issubset(
            {entry["tool"] for entry in first["trace"]},
        ))
        second_job = self.queue(case)
        self.assert_job(self.tick(), second_job, "succeeded", processed=1)
        second = self.get_case(case)
        self.assertEqual(first["evidence"], second["evidence"])
        self.assertEqual(first["timeline"], [event for event in second["timeline"]
                                             if event.get("job_id") != second_job])
        self.assertIsNone(second["due_job"])

    def test_overlapping_runs_and_duplicates_claim_one_attempt(self):
        case = self.case()
        job_id = self.queue(case)
        original_key, other_key = self.key(), self.key()
        entered, release = Event(), Event()
        collect = main._collect_fixture_evidence

        def pause(*args, **kwargs):
            entered.set()
            if not release.wait(15):
                raise RuntimeError("Test did not release provider")
            return collect(*args, **kwargs)

        with patch("backend.main._collect_fixture_evidence", side_effect=pause) as provider, \
                ThreadPoolExecutor(max_workers=1) as executor, TestClient(main.app) as worker:
            work = executor.submit(self.tick, original_key, client=worker)
            try:
                self.assertTrue(entered.wait(10))
                interim = self.tick(original_key)
                self.assert_job(interim, job_id, "leased")
                self.assertEqual(self.tick(other_key)["jobs"], [])
            finally:
                release.set()
            result = work.result(timeout=25)
        self.assert_job(result, job_id, "succeeded", processed=1)
        self.assertEqual(self.tick(original_key), result)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.client.get(case + "/followups", headers=self.auth).json()["jobs"][0]["attempts"], 1)

    def test_run_and_idempotency_survive_real_application_restart(self):
        job_id = self.queue(self.case())
        key = self.key()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        with running_application(port, dict(os.environ)) as (first, first_pid):
            initial = self.tick(key, client=first)
            self.assert_job(initial, job_id, "succeeded", processed=1)
        with running_application(port, dict(os.environ)) as (second, second_pid):
            self.assertNotEqual(first_pid, second_pid)
            self.assertEqual(self.tick(key, client=second), initial)
            self.assertEqual(self.tick(client=second)["jobs"], [])

    def test_future_cancelled_resolved_inactive_and_manual_jobs_are_skipped(self):
        case = self.case()
        offset = timezone(timedelta(hours=5, minutes=30))
        future = self.queue(case, due=(utc_now() + timedelta(days=1)).astimezone(offset).isoformat())
        cancelled = self.queue(case)
        cancel_url = f"{case}/followups/{cancelled}/cancel"
        _, other = new_account(self.client)
        self.addCleanup(delete_account, other)
        self.assertEqual(self.client.post(cancel_url).status_code, 401)
        self.assertEqual(self.client.post(cancel_url, headers=bearer(other)).status_code, 403)
        for _ in range(2):
            response = self.client.post(cancel_url, headers=self.auth)
            self.assertEqual(response.json()["status"], "cancelled")
        self.queue(self.case(mail=False))
        closed_case = self.case()
        closed_job = self.queue(closed_case)
        inactive_uri = call_mcp("lifeledger", "create_life_case", {
            "title": "Inactive owner", "category": "refund", "order_id": "1042", "source_type": "Gmail fixture",
        }, actor_id=UUID(other["user"]["id"]))["case_id"]
        inactive_job = self.queue("/api/cases/" + inactive_uri, auth=bearer(other))
        with transaction() as session:
            session.get(User, UUID(other["user"]["id"])).is_active = False
            session.scalar(select(Case).where(Case.case_ref == closed_case.rsplit("/", 1)[-1])).status = "resolved"
        deadline = self.get_case(case)["due_job"]["next_check_at"]
        self.assertEqual(datetime.fromisoformat(deadline).utcoffset(), timedelta(0))
        self.assertEqual(self.get_case(case)["due_job"]["job_id"], future)
        self.assertEqual(sum(event["label"] == "Follow-up cancelled" for event in self.get_case(case)["timeline"]), 1)
        with patch("backend.main.call_mcp") as tool:
            self.assertEqual(self.tick()["jobs"], [])
            tool.assert_not_called()
        with transaction() as session:
            for job_id in (future, cancelled, closed_job, inactive_job):
                self.assertEqual(session.get(FollowupJob, UUID(job_id)).attempts, 0)

    def test_temporary_errors_retry_with_backoff_then_exhaust_budget(self):
        job_id = self.queue(self.case())
        key = self.key()

        def timeout(server, tool, args, *, actor_id):
            if server == "gmail_demo":
                raise TimeoutExpired("private provider text", 15)
            return call_mcp(server, tool, args, actor_id=actor_id)

        with patch("backend.main.call_mcp", side_effect=timeout):
            for number in range(1, MAX_ATTEMPTS + 1):
                status = "retry" if number < MAX_ATTEMPTS else "failed"
                result = self.tick(key)
                self.assert_job(result, job_id, status, failed=1)
                row = result["jobs"][0]
                self.assertEqual(row["error_code"], "tool_timeout")
                self.assertNotIn("private provider text", str(result))
                with transaction() as session:
                    job = session.get(FollowupJob, UUID(job_id))
                    attempt = session.scalar(select(FollowupAttempt).where(
                        FollowupAttempt.job_id == job.id, FollowupAttempt.attempt_no == number,
                    ))
                    self.assertEqual(job.attempts, number)
                    self.assertIsNone(job.lease_owner)
                    self.assertEqual(job.last_error_code, "tool_timeout")
                    if status == "retry":
                        self.assertEqual(datetime.fromisoformat(row["next_check_at"]) - attempt.finished_at,
                                         timedelta(seconds=60 * 2 ** (number - 1)))
                        job.next_check_at = utc_now() - timedelta(seconds=1)
                    else:
                        self.assertNotIn("next_check_at", row)
                self.assertEqual(self.tick(key), result)
                key = self.key()
        self.assertEqual(self.tick(key)["jobs"], [])

    def test_malformed_model_output_is_terminal_and_redacted(self):
        job_id = self.queue(self.case())
        with patch.dict(os.environ, {"LIFEANCHOR_EVIDENCE_MODE": "gemini"}), \
                patch("backend.main.extract_email_evidence", new=AsyncMock(return_value={"user_id": "private"})):
            result = self.tick()
        self.assert_job(result, job_id, "failed", failed=1)
        self.assertEqual(result["jobs"][0]["error_code"], "evidence_invalid_output")
        self.assertNotIn("private", str(result))

    def test_expired_lease_is_recovered_and_stale_worker_cannot_commit(self):
        case = self.case()
        job_id = self.queue(case)
        original_key = self.key()
        run_id, _ = start_run(original_key)
        _, old = claim_due(run_id)
        with transaction() as session:
            session.get(FollowupJob, old.job_id).lease_expires_at = utc_now() - timedelta(seconds=1)
        self.assert_job(self.tick(), job_id, "succeeded", processed=1)
        stale = call_mcp("lifeledger", "finish_followup_attempt", {
            "case_id": old.case_ref, "job_id": job_id, "attempt_id": str(old.attempt_id), "request_id": uuid4().hex,
            "evidence": [{"source_mode": "fixture_demo", "source_ref": "stale-message", "evidence_type": "other"}],
        }, actor_id=self.user_id)
        self.assertEqual(stale, {"status": "lease_inactive"})
        self.assertNotIn("stale-message", str(self.get_case(case)["evidence"]))
        self.assert_job(self.tick(original_key), job_id, "expired", failed=1)

    def test_expired_final_attempt_does_not_get_reclaimed(self):
        job_id = self.queue(self.case())
        for _ in range(MAX_ATTEMPTS):
            run_id, _ = start_run(self.key())
            _, claim = claim_due(run_id)
            self.assertEqual(str(claim.job_id), job_id)
            with transaction() as session:
                session.get(FollowupJob, claim.job_id).lease_expires_at = utc_now() - timedelta(seconds=1)
        with patch("backend.main.call_mcp") as tool:
            self.assertEqual(self.tick()["jobs"], [])
            tool.assert_not_called()
        with transaction() as session:
            job = session.get(FollowupJob, UUID(job_id))
            self.assertEqual((job.status, job.attempts, job.last_error_code), ("failed", MAX_ATTEMPTS, "lease_expired"))

    def test_cancelling_during_gmail_call_fences_result(self):
        case = self.case()
        job_id = self.queue(case)
        key = self.key()
        entered, release = Event(), Event()
        before = self.get_case(case)
        collect = main._collect_fixture_evidence

        def pause(*args, **kwargs):
            evidence = collect(*args, **kwargs)
            entered.set()
            if not release.wait(15):
                raise RuntimeError("Test did not release provider")
            return evidence

        with patch("backend.main._collect_fixture_evidence", side_effect=pause), \
                ThreadPoolExecutor(max_workers=1) as executor, TestClient(main.app) as worker:
            work = executor.submit(self.tick, key, client=worker)
            try:
                self.assertTrue(entered.wait(10))
                result = self.client.post(f"{case}/followups/{job_id}/cancel", headers=self.auth)
                self.assertEqual(result.json()["status"], "cancelled")
            finally:
                release.set()
            result = work.result(timeout=25)
        self.assert_job(result, job_id, "cancelled")
        after = self.get_case(case)
        self.assertEqual(before["evidence"], after["evidence"])
        self.assertEqual(before["verification_status"], after["verification_status"])
        self.assertIsNone(after["due_job"])

    def test_lifeledger_rolls_back_evidence_if_job_completion_fails(self):
        case = self.case()
        job_id = self.queue(case)
        run_id, _ = start_run(self.key())
        _, claim = claim_due(run_id)
        args = {"case_id": claim.case_ref, "job_id": job_id, "attempt_id": str(claim.attempt_id),
                "request_id": uuid4().hex, "evidence": [
                    {"source_mode": "fixture_demo", "source_ref": "transactional-message", "evidence_type": "other"},
                ]}
        with patch.object(lifeledger, "complete_claim", side_effect=RuntimeError("test rollback")):
            with self.assertRaises(RuntimeError):
                lifeledger.execute("finish_followup_attempt", args, self.user_id)
        self.assertNotIn("transactional-message", str(self.get_case(case)["evidence"]))
        with transaction() as session:
            self.assertEqual(session.get(FollowupJob, claim.job_id).status, "leased")
        self.assertEqual(call_mcp("lifeledger", "finish_followup_attempt", args, actor_id=self.user_id),
                         {"status": "succeeded"})
        self.assertIn("transactional-message", str(self.get_case(case)["evidence"]))
