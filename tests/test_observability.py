from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import unittest
from types import SimpleNamespace

from backend.observability import MetricsCollector, ObservabilityMiddleware, bearer_token_matches


class MetricsCollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = [1_000.0]
        self.collector = MetricsCollector(max_events=20, retention_seconds=300, clock=lambda: self.now[0])

    def add(self, request_id: str, *, status: int = 200, duration: float = 10, session: str = "s1", at: float | None = None, route: str = "/api/items/{item_id}") -> None:
        self.collector.record(
            request_id=request_id,
            timestamp="2026-12-02T00:00:00Z",
            method="GET",
            route=route,
            status=status,
            duration_ms=duration,
            session_hash=session,
            completed_at=self.now[0] if at is None else at,
        )

    def test_empty_dashboard_metrics_are_zero(self) -> None:
        summary = self.collector.summary(900)
        self.assertEqual(summary["request_count"], 0)
        self.assertEqual(summary["requests_last_60_seconds"], 0)
        self.assertEqual(summary["error_rate_percent"], 0)
        self.assertEqual(summary["average_latency_ms"], 0)
        self.assertEqual(summary["p95_latency_ms"], 0)

    def test_counts_status_breakdown_error_rate_average_and_p95(self) -> None:
        for i, (status, duration) in enumerate([(200, 10), (302, 20), (422, 30), (503, 40), (200, 50)]):
            self.add(f"r{i}", status=status, duration=duration, session=f"s{i % 2}")
        summary = self.collector.summary(900)
        self.assertEqual(summary["request_count"], 5)
        self.assertEqual(summary["failed_requests"], 2)
        self.assertEqual(summary["client_errors_4xx"], 1)
        self.assertEqual(summary["server_errors_5xx"], 1)
        self.assertEqual(summary["error_rate_percent"], 40)
        self.assertEqual(summary["average_latency_ms"], 30)
        self.assertEqual(summary["p95_latency_ms"], 50)
        self.assertEqual(summary["status_distribution"], {"2xx": 2, "3xx": 1, "4xx": 1, "5xx": 1, "other": 0})

    def test_active_sessions_use_distinct_hashes_in_five_minute_window(self) -> None:
        self.add("old", session="expired", at=699)
        self.add("new-1", session="a")
        self.add("new-2", session="a")
        self.add("new-3", session="b")
        self.assertEqual(self.collector.summary(900)["active_sessions_5_minutes"], 2)

    def test_rolling_minute_and_retention_expire_old_events(self) -> None:
        self.add("recent", at=950)
        self.add("older", at=900)
        self.now[0] = 1_061
        self.assertEqual(self.collector.summary(60)["requests_last_60_seconds"], 0)
        self.assertEqual(self.collector.summary(60)["request_count"], 0)
        self.now[0] = 1_301
        self.assertEqual(self.collector.summary(900)["request_count"], 0)

    def test_duplicate_request_id_is_counted_once(self) -> None:
        self.add("same")
        self.add("same")
        self.assertEqual(self.collector.summary(900)["request_count"], 1)

    def test_capacity_is_bounded_and_request_filters_paginate(self) -> None:
        collector = MetricsCollector(max_events=3, retention_seconds=300, clock=lambda: self.now[0])
        for i in range(4):
            collector.record(
                request_id=f"r{i}", timestamp="t", method="POST" if i % 2 else "GET",
                route=f"/api/route/{i % 2}", status=400 if i == 3 else 200,
                duration_ms=i + 1, session_hash=f"s{i}", completed_at=self.now[0],
            )
        self.assertEqual(collector.summary(900)["request_count"], 3)
        page = collector.requests(900, method="POST", limit=1, offset=1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["limit"], 1)
        self.assertEqual(len(page["requests"]), 1)

    def test_endpoint_aggregates_sort_by_count_latency_and_errors(self) -> None:
        self.add("a1", route="/api/a", duration=10)
        self.add("a2", route="/api/a", duration=20, status=404)
        self.add("b1", route="/api/b", duration=300, status=500)
        self.assertEqual(self.collector.endpoints(900, "requests")[0]["endpoint"], "/api/a")
        self.assertEqual(self.collector.endpoints(900, "latency")[0]["endpoint"], "/api/b")
        self.assertEqual(self.collector.endpoints(900, "errors")[0]["endpoint"], "/api/b")

    def test_concurrent_recording_remains_bounded_and_counts_once(self) -> None:
        collector = MetricsCollector(max_events=100, retention_seconds=300, clock=lambda: self.now[0])
        def add(i: int) -> None:
            collector.record(
                request_id=f"parallel-{i}", timestamp="t", method="GET", route="/api/parallel",
                status=200, duration_ms=1, session_hash=f"s{i}", completed_at=self.now[0],
            )
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(add, range(250)))
        self.assertEqual(collector.summary(900)["request_count"], 100)

    def test_bearer_validation_rejects_missing_wrong_and_non_ascii_tokens(self) -> None:
        expected = "strong-test-token"
        self.assertTrue(bearer_token_matches("Bearer strong-test-token", expected))
        self.assertFalse(bearer_token_matches(None, expected))
        self.assertFalse(bearer_token_matches("Basic strong-test-token", expected))
        self.assertFalse(bearer_token_matches("Bearer wrong", expected))
        self.assertFalse(bearer_token_matches("Bearer ñ", expected))


class ObservabilityMiddlewareTests(unittest.TestCase):
    def test_request_id_session_cookie_and_normalized_route_are_recorded(self) -> None:
        collector = MetricsCollector()

        async def app(scope, receive, send):
            scope["route"] = SimpleNamespace(path="/api/items/{item_id}")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        middleware = ObservabilityMiddleware(app, collector)
        messages = []

        async def send(message):
            messages.append(message)

        asyncio.run(middleware({"type": "http", "method": "GET", "path": "/api/items/private-123", "scheme": "http", "headers": []}, None, send))
        headers = dict(messages[0]["headers"])
        self.assertTrue(headers[b"x-request-id"])
        self.assertIn(b"HttpOnly", headers[b"set-cookie"])
        request = collector.requests(900)["requests"][0]
        self.assertEqual(request["endpoint"], "/api/items/{item_id}")
        self.assertNotIn("private-123", str(request))
        self.assertNotIn("session_hash", request)

    def test_validation_client_and_server_statuses_are_captured_once(self) -> None:
        collector = MetricsCollector()

        async def app(scope, receive, send):
            scope["route"] = SimpleNamespace(path="/api/outcome")
            status = scope["status"]
            await send({"type": "http.response.start", "status": status, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = ObservabilityMiddleware(app, collector)
        async def do(status):
            async def send(message):
                return None
            await middleware({"type": "http", "method": "POST", "path": "/api/outcome", "scheme": "http", "headers": [], "status": status}, None, send)
        asyncio.run(do(422))
        asyncio.run(do(500))
        self.assertEqual(collector.summary(900)["client_errors_4xx"], 1)
        self.assertEqual(collector.summary(900)["server_errors_5xx"], 1)
        self.assertEqual(collector.summary(900)["request_count"], 2)

    def test_health_static_and_observability_routes_are_excluded(self) -> None:
        collector = MetricsCollector()
        calls = []

        async def app(scope, receive, send):
            calls.append(scope["path"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = ObservabilityMiddleware(app, collector)
        async def do(path):
            async def send(message):
                return None
            await middleware({"type": "http", "method": "GET", "path": path, "scheme": "http", "headers": []}, None, send)
        for route in ("/api/health", "/api/observability/summary", "/", "/observability", "/assets/app.js"):
            asyncio.run(do(route))
        self.assertEqual(len(calls), 5)
        self.assertEqual(collector.summary(900)["request_count"], 0)

    def test_unhandled_exception_is_recorded_as_server_error(self) -> None:
        collector = MetricsCollector()
        async def app(scope, receive, send):
            scope["route"] = SimpleNamespace(path="/api/crash")
            raise RuntimeError("private exception text is not stored")
        middleware = ObservabilityMiddleware(app, collector)
        async def send(message):
            return None
        async def run():
            try:
                await middleware({"type": "http", "method": "GET", "path": "/api/crash", "scheme": "http", "headers": []}, None, send)
            except RuntimeError:
                return
        asyncio.run(run())
        summary = collector.summary(900)
        self.assertEqual(summary["request_count"], 1)
        self.assertEqual(summary["server_errors_5xx"], 1)
        self.assertNotIn("private exception text", str(collector.requests(900)))


if __name__ == "__main__":
    unittest.main()
