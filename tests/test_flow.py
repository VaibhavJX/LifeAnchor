"""Lifecycle checks against an explicitly isolated PostgreSQL test database."""

import database_test_support  # noqa: F401 - sets and validates TEST_DATABASE_URL before app import
import unittest

from fastapi.testclient import TestClient

from backend.db import health_check
from backend.main import TRACE, app


class LifeAnchorFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        if not health_check()["ok"]:
            raise RuntimeError("TEST_DATABASE_URL is not reachable")
        result = cls.client.post("/api/demo/reset")
        if result.status_code != 200:
            raise RuntimeError(f"PostgreSQL fixture reset failed: {result.text}")

    def setUp(self):
        self.client = type(self).client
        self.client.post("/api/demo/reset")
        TRACE.clear()

    def tearDown(self):
        self.client.post("/api/demo/reset")

    def test_refund_lifecycle_and_approval(self):
        response = self.client.post("/api/demo/discover")
        self.assertEqual(response.status_code, 200, response.text)
        case_id = response.json()["case_id"]
        state = self.client.get("/api/state").json()
        self.assertTrue(any(case["id"] == case_id for case in state["cases"]))

        for scenario in ("none", "wrong_order", "wrong_amount"):
            response = self.client.post("/api/demo/check", json={"case_id": case_id, "scenario": scenario})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotEqual(response.json()["status"], "resolved")

        response = self.client.post(
            "/api/demo/check", json={"case_id": case_id, "scenario": "matching_issued"}
        )
        self.assertEqual(response.json()["status"], "awaiting_user_confirmation")

        response = self.client.post("/api/demo/draft", json={"case_id": case_id})
        action_id = response.json()["action_id"]
        response = self.client.post(
            "/api/demo/review",
            json={"case_id": case_id, "action_id": action_id, "decision": "approve"},
        )
        self.assertEqual(response.json()["status"], "approved_not_sent")
        self.assertFalse(response.json()["sent"])

        response = self.client.post("/api/demo/verify", json={"case_id": case_id})
        self.assertTrue(response.json()["verified"])
        self.assertEqual(response.json()["status"], "resolved")
        self.assertEqual(response.json()["verification_status"], "user_confirmed_resolved")

        # Every MCP call runs in a separate subprocess; this state survives those process exits.
        state = self.client.get("/api/state").json()
        self.assertEqual(state["cases"][0]["status"], "resolved")
        self.assertEqual(state["cases"][0]["verification_status"], "user_confirmed_resolved")

    def test_manual_responsibility(self):
        response = self.client.post(
            "/api/cases", json={"title": "Submit internship application", "category": "application"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["case_id"].startswith("LA-"))

    def test_invalid_check(self):
        response = self.client.post("/api/demo/discover")
        case_id = response.json()["case_id"]
        response = self.client.post(
            "/api/demo/check", json={"case_id": case_id, "scenario": "not_a_case"}
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
