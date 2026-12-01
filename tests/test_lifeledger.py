"""Gate 1 checks for the real stdio MCP server and isolated PostgreSQL."""

import json
import os
import socket
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from time import monotonic, sleep
from uuid import UUID, uuid4

from auth_test_support import bearer, delete_account, new_account

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.db import McpToolLog, get_session_factory
from backend.main import app
from backend.mcp_bridge import ToolError, call_mcp

ROOT = Path(__file__).resolve().parents[1]


def lifeledger(tool, account, args=None):
    return call_mcp("lifeledger", tool, args, actor_id=UUID(account["user"]["id"]))


def source(source_ref="synthetic-source-1", **fields):
    return {
        "evidence_type": "return_accepted", "source_mode": "fixture_demo",
        "source_ref": source_ref, "order_id": "1042", "amount_minor": 249900, "currency": "INR",
        "event_at": "2026-11-23T09:30:00+05:30", "provenance_key": "evidence/synthetic-source-1.json",
        "provenance_sha256": "c" * 64, **fields,
    }


class LifeLedgerTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.account = self.create_account()
        self.auth = bearer(self.account)

    def create_account(self):
        _, account = new_account(self.client)
        self.addCleanup(delete_account, account)
        return account

    def create_case(self, **fields):
        return lifeledger("create_life_case", self.account, {"title": "Synthetic test refund", **fields})["case_id"]

    def test_manifest_and_untrusted_actor_fields(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "get_cases", "arguments": {"user_id": self.account["user"]["id"]}}},
        ]
        process = subprocess.run([sys.executable, "-m", "backend.mcp_servers.lifeledger"],
                                 cwd=ROOT, input="\n".join(map(json.dumps, requests)) + "\n",
                                 capture_output=True, text=True, check=True, timeout=15)
        initialized, manifest, unauthorized = map(json.loads, process.stdout.splitlines())
        self.assertEqual(initialized["result"]["protocolVersion"], "2024-11-05")
        tools = {tool["name"]: tool["inputSchema"] for tool in manifest["result"]["tools"]}
        self.assertTrue({"get_cases", "create_life_case", "record_followup_check", "verify_completion",
                         "append_evidence", "record_verification_decision", "record_mcp_tool_log",
                         "create_followup_job", "get_followup_jobs"} <= tools.keys())
        self.assertFalse(tools["append_evidence"]["additionalProperties"])
        self.assertEqual(unauthorized["error"]["code"], -32001)

        with self.assertRaises(ToolError) as error:
            lifeledger("create_life_case", self.account, {
                "title": "Ignored identity", "user_id": self.account["user"]["id"],
            })
        self.assertEqual(error.exception.code, -32602)

    def test_concurrent_evidence_retries_preserve_original_provenance(self):
        case_id = self.create_case()
        args = {"case_id": case_id, "evidence": source(
            sender_domain="merchant.example.com", authentication_results={"dkim": "pass"},
            evidence_quote="Synthetic return accepted.",
        )}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: lifeledger("append_evidence", self.account, args), range(2)))
        self.assertEqual({row["already_existing"] for row in results}, {True, False})
        ids = {row["evidence"]["evidence_id"] for row in results}
        self.assertEqual(len(ids), 1)

        changed = {**args["evidence"], "provenance_sha256": "d" * 64, "sender_domain": "other.example.com"}
        retry = lifeledger("append_evidence", self.account, {"case_id": case_id, "evidence": changed})
        self.assertEqual(retry["evidence"]["provenance_sha256"], "c" * 64)
        self.assertEqual(retry["evidence"]["sender_domain"], "merchant.example.com")
        self.assertEqual(retry["evidence"]["event_at"], "2026-11-23T04:00:00+00:00")

        case = lifeledger("get_case", self.account, {"case_id": case_id})["case"]
        self.assertEqual(len(case["evidence"]), 1)
        self.assertEqual(case["evidence"][0]["source_ref"], "synthetic-source-1")
        self.assertEqual(sum(event.get("kind") == "evidence" for event in case["timeline"]), 1)

    def test_recheck_backfills_a_matching_promise_and_preserves_the_saved_date(self):
        original = source()
        case_id = self.create_case(source_type="Gmail fixture", category="refund", order_id="1042",
                                   amount_minor=249900, currency="INR", initial_evidence=original)

        def check(evidence):
            return lifeledger("apply_fixture_evidence", self.account, {
                "case_id": case_id, "evidence": evidence, "request_id": uuid4().hex,
            })["case"]

        wrong = {**original, "order_id": "9999", "promised_date": "2026-11-20"}
        self.assertIsNone(check([wrong])["promised_at"])
        good = {**original, "promised_date": "2026-11-23"}
        competing = {**good, "source_ref": "other-merchant-message", "promised_date": "2026-11-25"}
        self.assertIsNone(check([good, competing])["promised_at"])
        checked = check([good])
        self.assertEqual(checked["promised_at"], "2026-11-23T00:00:00+00:00")
        self.assertEqual(len(checked["evidence"]), 2)
        self.assertEqual(check([competing])["promised_at"], checked["promised_at"])

    def test_evidence_and_decisions_are_owner_scoped(self):
        other = self.create_account()
        case_id = self.create_case()
        other_case = lifeledger("create_life_case", other, {"title": "Other customer's case"})["case_id"]
        evidence = lifeledger("append_evidence", self.account, {"case_id": case_id, "evidence": source()})["evidence"]
        evidence_ids = [evidence["evidence_id"]]
        args = {"case_id": case_id, "decision": "RETURN_ACKNOWLEDGED", "reason_code": "merchant_acknowledged",
                "evidence_ids": evidence_ids}
        with self.assertRaises(ToolError) as forbidden:
            lifeledger("record_verification_decision", other, {**args, "case_id": other_case})
        self.assertEqual(forbidden.exception.code, -32003)
        with self.assertRaises(ToolError) as invalid:
            lifeledger("record_verification_decision", self.account, {**args, "decision": "CREDIT_CORROBORATED"})
        self.assertEqual(invalid.exception.code, -32602)

        self.assertEqual(lifeledger("update_case_state", self.account, {
            "case_id": case_id, "status": "waiting", "reason_code": "awaiting_evidence",
        })["status"], "waiting")
        self.assertEqual(lifeledger("record_verification_decision", self.account, args)["decision"],
                         "RETURN_ACKNOWLEDGED")
        confirmation = lifeledger("verify_completion", self.account, {"case_id": case_id, "user_confirmed": True})
        self.assertFalse(confirmation["verified"])
        history = lifeledger("get_case", self.account, {"case_id": case_id})["case"]["timeline"]
        self.assertTrue(any(event.get("kind") == "verification" and event["evidence_ids"] == evidence_ids
                            for event in history))

    def test_initial_evidence_failure_rolls_back_case_creation(self):
        with self.assertRaises(ToolError) as invalid:
            self.create_case(initial_evidence=source(currency=None))
        self.assertEqual(invalid.exception.code, -32602)
        self.assertEqual(lifeledger("get_cases", self.account)["cases"], [])
        self.assertTrue(any(log["tool"] == "create_life_case" and log["status"] == "error"
                            for log in lifeledger("get_cases", self.account)["trace"]))

    def test_jobs_are_idempotent_and_owner_scoped(self):
        first, second = self.create_case(), self.create_case()
        other_auth = bearer(self.create_account())
        path = f"/api/cases/{first}/followups"
        headers = {**self.auth, "Idempotency-Key": "test-request"}
        response = self.client.post(path, headers=headers)
        self.assertEqual(response.status_code, 202)
        job = response.json()
        self.assertEqual(self.client.post(path, headers=headers).json()["job_id"], job["job_id"])
        self.assertEqual(self.client.get(path, headers=self.auth).json()["jobs"], [job])
        self.assertEqual(self.client.get(path, headers=other_auth).status_code, 403)
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.post(path, headers={"Idempotency-Key": "test-request"}).status_code, 401)
        self.assertEqual(self.client.post(f"/api/cases/{second}/followups", headers=headers).status_code, 409)

    def test_approval_retries_do_not_overwrite_the_recorded_decision(self):
        case_id = self.create_case()
        draft = lifeledger("prepare_followup_draft", self.account, {"case_id": case_id, "draft_text": "Example draft."})
        review = {"case_id": case_id, "action_id": draft["action_id"], "decision": "approve"}
        self.assertEqual(lifeledger("review_draft", self.account, review),
                         {"status": "approved_not_sent", "sent": False})
        self.assertEqual(lifeledger("review_draft", self.account, review)["status"], "approved_not_sent")
        with self.assertRaises(ToolError) as conflict:
            lifeledger("review_draft", self.account, {**review, "decision": "reject"})
        self.assertEqual(conflict.exception.code, -32009)
        history = lifeledger("get_case", self.account, {"case_id": case_id})["case"]["timeline"]
        self.assertEqual(sum(event.get("kind") == "approval" for event in history), 1)

    def test_demo_proofgap_retains_a_claim_after_an_unrelated_message(self):
        discovered = self.client.post("/api/demo/discover", headers=self.auth, json={})
        self.assertEqual(discovered.status_code, 200)
        case_id = discovered.json()["case_id"]
        check = "/api/demo/check"
        receipt = "/api/demo/verify"

        response = self.client.post(receipt, headers=self.auth, json={"case_id": case_id})
        self.assertFalse(response.json()["verified"])
        self.assertEqual(response.json()["proofgap"]["verification_status"], "RETURN_ACKNOWLEDGED")

        response = self.client.post(check, headers=self.auth, json={"case_id": case_id, "scenario": "matching_issued"})
        self.assertEqual(response.json()["proofgap"]["verification_status"], "CLAIMED_PROCESSING")
        response = self.client.post(check, headers=self.auth, json={"case_id": case_id, "scenario": "wrong_order"})
        proof = response.json()["proofgap"]
        self.assertEqual(proof["verification_status"], "CLAIMED_PROCESSING")
        self.assertEqual(proof["rejected_evidence"][0]["status"], "REJECTED_MATCH")
        self.assertTrue(proof["simulated"])
        self.assertFalse(proof["real_case_can_close"])

        response = self.client.post(receipt, headers=self.auth, json={"case_id": case_id})
        proof = response.json()["proofgap"]
        self.assertEqual(proof["verification_status"], "USER_CONFIRMED_RESOLVED")
        self.assertFalse(proof["real_case_can_close"])

    def test_legacy_recorder_cannot_persist_a_direct_bank_decision(self):
        case_id = self.create_case()
        evidence_id = lifeledger("append_evidence", self.account, {
            "case_id": case_id, "evidence": source(evidence_type="bank_credit_alert"),
        })["evidence"]["evidence_id"]
        with self.assertRaises(ToolError) as error:
            lifeledger("record_verification_decision", self.account, {
                "case_id": case_id, "decision": "CREDIT_CORROBORATED", "reason_code": "bank_claim",
                "evidence_ids": [evidence_id],
            })
        self.assertEqual(error.exception.code, -32602)
        self.assertEqual(lifeledger("get_case", self.account, {"case_id": case_id})["case"]["status"], "open")


@contextmanager
def running_application(port, env):
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log", "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
            deadline = monotonic() + 15
            while process.poll() is None and monotonic() < deadline:
                try:
                    if client.get("/api/health", timeout=1).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                sleep(0.05)
            else:
                raise AssertionError("The isolated test application did not become ready.")
            yield client, process.pid
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


class GateOneRestartTest(unittest.TestCase):
    def test_postgresql_persistence_after_real_application_restart(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        sentinels = {name: token_urlsafe(32) for name in ("GOOGLE_REFRESH_TOKEN", "AWS_SECRET_ACCESS_KEY")}
        env = {**os.environ, **sentinels}

        with running_application(port, env) as (first, first_pid):
            credentials, account = new_account(first)
            self.addCleanup(delete_account, account)
            headers = bearer(account)
            case_id = first.post("/api/demo/discover", headers=headers, json={}).json()["case_id"]
            check = first.post("/api/demo/check", headers=headers,
                               json={"case_id": case_id, "scenario": "matching_issued"})
            self.assertEqual(check.status_code, 200)
            approval = first.post("/api/demo/draft", headers=headers, json={"case_id": case_id})
            result = first.post("/api/demo/review", headers=headers, json={
                "case_id": case_id, "action_id": approval.json()["action_id"], "decision": "approve",
            })
            self.assertEqual(result.json()["status"], "approved_not_sent")
            path = f"/api/cases/{case_id}/followups"
            queued = first.post(path, headers={**headers, "Idempotency-Key": "restart-test"})
            self.assertEqual(queued.status_code, 202)
            job_id = queued.json()["job_id"]
            confirmation = first.post("/api/demo/verify", headers=headers, json={"case_id": case_id})
            self.assertTrue(confirmation.json()["verified"])

        with running_application(port, env) as (second, second_pid):
            self.assertNotEqual(first_pid, second_pid)
            self.assertEqual(second.get(f"/api/cases/{case_id}").status_code, 401)
            detail = second.get(f"/api/cases/{case_id}", headers=headers)
            self.assertEqual(detail.status_code, 200)
            case = detail.json()["case"]
            self.assertEqual(case["verification_status"], "user_confirmed_resolved")
            self.assertEqual({item["source_ref"] for item in case["evidence"]},
                             {"mail-return-1042", "mail-1042-issued"})
            self.assertTrue(any(event.get("decision") == "USER_CONFIRMED_RESOLVED" for event in case["timeline"]))
            job = second.get(path, headers=headers).json()["jobs"][0]
            self.assertEqual((job["job_id"], job["status"]), (job_id, "cancelled"))
            state = second.get("/api/state", headers=headers)
            self.assertEqual(state.json()["actions"][0]["status"], "approved_not_sent")
            self.assertTrue(any(log["tool"] == "check_refund_update" for log in state.json()["trace"]))
            exposed = "".join(response.text for response in
                              (detail, state, second.get("/"), second.get("/openapi.json"), second.get("/api/health")))

        with get_session_factory()() as session:
            logs = session.scalars(select(McpToolLog).where(McpToolLog.user_id == UUID(account["user"]["id"]))).all()
            exposed += json.dumps([log.summary for log in logs])
        for secret in [*sentinels.values(), env["JWT_SECRET"], env["INTERNAL_SERVICE_TOKEN"],
                       credentials["password"], account["access_token"]]:
            self.assertTrue(secret not in exposed, "A test credential escaped its server-side boundary.")
