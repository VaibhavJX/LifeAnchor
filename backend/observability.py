"""Bounded, process-local request metrics for the single-task LifeAnchor deployment."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from threading import Lock
from typing import Any, Callable

RETENTION_SECONDS = 24 * 60 * 60
MAX_EVENTS = 10_000
SESSION_COOKIE = "lifeanchor_obs_session"
SESSION_MAX_AGE = 24 * 60 * 60
_SESSION_HASH_KEY = secrets.token_bytes(32)
_EXCLUDED_PATHS = {"/", "/observability", "/favicon.ico", "/api/health", "/docs", "/redoc", "/openapi.json"}


def _utc_iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((0.95 * len(ordered) + 0.999999999) // 1) - 1))
    return round(ordered[index], 2)


@dataclass(frozen=True)
class RequestEvent:
    request_id: str
    timestamp: str
    completed_at: float
    method: str
    route: str
    status: int
    duration_ms: float
    session_hash: str

    @property
    def success(self) -> bool:
        return self.status < 400

    def public_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "timestamp": self.timestamp,
            "method": self.method,
            "endpoint": self.route,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "classification": "success" if self.success else "failure",
        }


class MetricsCollector:
    """Thread-safe request-event buffer with explicit TTL and capacity limits."""

    def __init__(
        self,
        *,
        max_events: int = MAX_EVENTS,
        retention_seconds: int = RETENTION_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_events = max(1, int(max_events))
        self.retention_seconds = max(1, int(retention_seconds))
        self.clock = clock
        self._events: deque[RequestEvent] = deque()
        self._request_ids: set[str] = set()
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.retention_seconds
        while self._events and self._events[0].completed_at < cutoff:
            self._request_ids.discard(self._events.popleft().request_id)

    def record(
        self,
        *,
        request_id: str,
        timestamp: str,
        method: str,
        route: str,
        status: int,
        duration_ms: float,
        session_hash: str,
        completed_at: float | None = None,
    ) -> bool:
        """Append once per request ID. Returns false when a duplicate is discarded."""
        with self._lock:
            # Take the timestamp while holding the lock so deque order and TTL
            # pruning remain correct under concurrent request completions.
            now = self.clock() if completed_at is None else completed_at
            self._prune(now)
            if request_id in self._request_ids:
                return False
            if len(self._events) >= self.max_events:
                self._request_ids.discard(self._events.popleft().request_id)
            event = RequestEvent(
                request_id=request_id,
                timestamp=timestamp,
                completed_at=now,
                method=method.upper()[:10],
                route=route[:160],
                status=max(0, int(status)),
                duration_ms=max(0.0, round(float(duration_ms), 2)),
                session_hash=session_hash,
            )
            self._events.append(event)
            self._request_ids.add(request_id)
        return True

    def _snapshot(self, window_seconds: int | None = None) -> tuple[list[RequestEvent], float]:
        now = self.clock()
        with self._lock:
            self._prune(now)
            events = list(self._events)
        if window_seconds is not None:
            cutoff = now - max(1, window_seconds)
            events = [event for event in events if event.completed_at >= cutoff]
        return events, now

    @staticmethod
    def _status_distribution(events: list[RequestEvent]) -> dict[str, int]:
        distribution: dict[str, int] = {}
        for event in events:
            key = f"{event.status // 100}xx" if 100 <= event.status <= 599 else "other"
            distribution[key] = distribution.get(key, 0) + 1
        return {key: distribution.get(key, 0) for key in ("2xx", "3xx", "4xx", "5xx", "other")}

    def summary(self, window_seconds: int) -> dict[str, Any]:
        now = self.clock()
        events, _ = self._snapshot(window_seconds)
        rolling = [event for event in events if event.completed_at >= now - 60]
        errors = [event for event in events if not event.success]
        latencies = [event.duration_ms for event in events]
        active_sessions = {
            event.session_hash for event in events
            if event.completed_at >= now - 300 and event.session_hash
        }
        count = len(events)
        return {
            "requests_last_60_seconds": len(rolling),
            "request_count": count,
            "failed_requests": len(errors),
            "client_errors_4xx": sum(400 <= event.status < 500 for event in events),
            "server_errors_5xx": sum(500 <= event.status < 600 for event in events),
            "error_rate_percent": round((len(errors) / count * 100), 2) if count else 0.0,
            "average_latency_ms": round(sum(latencies) / count, 2) if count else 0.0,
            "p95_latency_ms": _percentile95(latencies),
            "active_sessions_5_minutes": len(active_sessions),
            "status_distribution": self._status_distribution(events),
            "window_start": _utc_iso(time.time() - window_seconds),
            "window_end": _utc_iso(time.time()),
            "window_seconds": window_seconds,
            "definitions": {
                "requests_last_60_seconds": "Completed tracked API requests in the rolling 60 seconds.",
                "error_rate_percent": "Requests with status 400 or higher divided by all tracked requests in the selected window.",
                "p95_latency_ms": "Nearest-rank 95th percentile of measured end-to-end request durations.",
                "active_sessions_5_minutes": "Distinct process-keyed hashes of anonymous session cookies seen in the last 5 minutes.",
                "retention": "At most 10,000 events and 24 hours, held in this process memory.",
            },
        }

    def timeseries(self, window_seconds: int, buckets: int = 60) -> dict[str, Any]:
        buckets = max(10, min(120, buckets))
        events, now = self._snapshot(window_seconds)
        start = now - window_seconds
        span = window_seconds / buckets
        groups: list[list[RequestEvent]] = [[] for _ in range(buckets)]
        for event in events:
            index = int((event.completed_at - start) / span)
            if 0 <= index < buckets:
                groups[index].append(event)
        points = []
        for index, group in enumerate(groups):
            values = [event.duration_ms for event in group]
            points.append({
                "timestamp": _utc_iso(time.time() - window_seconds + index * span),
                "request_count": len(group),
                "failed_requests": sum(not event.success for event in group),
                "average_latency_ms": round(sum(values) / len(values), 2) if values else 0.0,
                "p95_latency_ms": _percentile95(values),
                "client_errors_4xx": sum(400 <= event.status < 500 for event in group),
                "server_errors_5xx": sum(500 <= event.status < 600 for event in group),
            })
        return {"window_seconds": window_seconds, "bucket_seconds": span, "points": points}

    def endpoints(self, window_seconds: int, sort: str = "requests") -> list[dict[str, Any]]:
        events, _ = self._snapshot(window_seconds)
        groups: dict[str, list[RequestEvent]] = {}
        for event in events:
            groups.setdefault(event.route, []).append(event)
        rows = []
        for route, group in groups.items():
            failures = sum(not event.success for event in group)
            durations = [event.duration_ms for event in group]
            rows.append({
                "endpoint": route,
                "request_count": len(group),
                "failed_requests": failures,
                "error_rate_percent": round(failures / len(group) * 100, 2),
                "average_latency_ms": round(sum(durations) / len(durations), 2),
                "p95_latency_ms": _percentile95(durations),
            })
        key = {
            "requests": lambda row: (-row["request_count"], row["endpoint"]),
            "latency": lambda row: (-row["p95_latency_ms"], row["endpoint"]),
            "errors": lambda row: (-row["error_rate_percent"], -row["failed_requests"], row["endpoint"]),
        }.get(sort, lambda row: (-row["request_count"], row["endpoint"]))
        return sorted(rows, key=key)[:50]

    def requests(
        self,
        window_seconds: int,
        *,
        method: str | None = None,
        status_class: str | None = None,
        endpoint: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        events, _ = self._snapshot(window_seconds)
        rows = sorted(events, key=lambda event: event.completed_at, reverse=True)
        if method:
            rows = [event for event in rows if event.method == method.upper()]
        if status_class:
            code = int(status_class[0])
            rows = [event for event in rows if event.status // 100 == code]
        if endpoint:
            rows = [event for event in rows if event.route == endpoint]
        total = len(rows)
        page = rows[offset:offset + limit]
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "requests": [event.public_dict() for event in page],
        }


COLLECTOR = MetricsCollector()


def _session_cookie(scope: dict[str, Any]) -> str | None:
    raw_cookie = next((value.decode("latin-1") for key, value in scope.get("headers", []) if key.lower() == b"cookie"), "")
    if not raw_cookie:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw_cookie)
        morsel = jar.get(SESSION_COOKIE)
        return morsel.value if morsel else None
    except Exception:
        return None


def _hashed_session(session_id: str) -> str:
    return hmac.new(_SESSION_HASH_KEY, session_id.encode("utf-8"), hashlib.sha256).hexdigest()


def _tracked_request(scope: dict[str, Any]) -> bool:
    if scope.get("type") != "http":
        return False
    path = str(scope.get("path", ""))
    if not path.startswith("/api/"):
        return False
    if path in _EXCLUDED_PATHS or path.startswith(("/static/", "/assets/", "/favicon/")):
        return False
    return path != "/api/observability" and not path.startswith("/api/observability/")


class ObservabilityMiddleware:
    """ASGI middleware that records each completed application API request once."""

    def __init__(self, app: Any, collector: MetricsCollector | None = None) -> None:
        self.app = app
        self.collector = collector or COLLECTOR

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if not _tracked_request(scope):
            await self.app(scope, receive, send)
            return

        started = time.perf_counter_ns()
        request_id = uuid.uuid4().hex
        session_id = _session_cookie(scope)
        new_session = not session_id
        if new_session:
            session_id = secrets.token_urlsafe(24)
        session_hash = _hashed_session(session_id or "")
        status = 500
        response_started = False

        async def send_monitored(message: dict[str, Any]) -> None:
            nonlocal status, response_started
            if message.get("type") == "http.response.start":
                response_started = True
                status = int(message.get("status", 500))
                message = dict(message)
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                if new_session:
                    secure = b"; Secure" if scope.get("scheme") == "https" else b""
                    cookie = (
                        f"{SESSION_COOKIE}={session_id}; Path=/; Max-Age={SESSION_MAX_AGE}; "
                        "HttpOnly; SameSite=Lax"
                    ).encode("ascii") + secure
                    headers.append((b"set-cookie", cookie))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_monitored)
        except BaseException:
            if not response_started:
                status = 500
            raise
        finally:
            try:
                route = scope.get("route")
                normalized_route = getattr(route, "path", None) or "/__unmatched__"
                duration_ms = (time.perf_counter_ns() - started) / 1_000_000
                self.collector.record(
                    request_id=request_id,
                    timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                    method=str(scope.get("method", "GET")),
                    route=normalized_route,
                    status=status,
                    duration_ms=duration_ms,
                    session_hash=session_hash,
                )
            except Exception:
                # Monitoring must never break the application response path.
                pass


def reporting_window(window: str) -> int:
    return {"15m": 15 * 60, "1h": 60 * 60, "24h": 24 * 60 * 60}[window]


def bearer_token_matches(authorization: str | None, configured_token: str) -> bool:
    """Validate an ASCII bearer token without leaking comparison details."""
    if not authorization or not configured_token or not configured_token.isascii():
        return False
    scheme, separator, supplied = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not supplied or not supplied.isascii() or len(supplied) > 512:
        return False
    return hmac.compare_digest(supplied, configured_token)
