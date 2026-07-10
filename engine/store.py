"""
In-memory, versioned context store.

Handles the `/v1/context` contract from challenge-testing-brief.md §2.1:
- idempotent by (scope, context_id)
- a higher version for the same context_id replaces the prior version
- re-posting the same or a lower version is a no-op (stale_version)

This is intentionally a plain dict behind a lock, not a database — the brief
explicitly says in-memory is fine as long as the process doesn't restart
mid-test, and we must wipe everything on /v1/teardown.
"""
from __future__ import annotations

import threading
from typing import Any, Optional


class ContextStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        # (scope, context_id) -> {"version": int, "payload": dict}
        self._data: dict[tuple[str, str], dict[str, Any]] = {}

    def put(self, scope: str, context_id: str, version: int, payload: dict) -> dict:
        """Insert/replace a context. Returns an ack-shaped dict."""
        key = (scope, context_id)
        with self._lock:
            current = self._data.get(key)
            if current is not None and current["version"] >= version:
                return {
                    "accepted": False,
                    "reason": "stale_version",
                    "current_version": current["version"],
                }
            self._data[key] = {"version": version, "payload": payload}
            return {"accepted": True}

    def get(self, scope: str, context_id: str) -> Optional[dict]:
        with self._lock:
            entry = self._data.get((scope, context_id))
            return entry["payload"] if entry else None

    def get_version(self, scope: str, context_id: str) -> Optional[int]:
        with self._lock:
            entry = self._data.get((scope, context_id))
            return entry["version"] if entry else None

    def counts(self) -> dict[str, int]:
        counts = {"category": 0, "merchant": 0, "customer": 0, "trigger": 0}
        with self._lock:
            for (scope, _), _ in self._data.items():
                counts[scope] = counts.get(scope, 0) + 1
        return counts

    def all_of(self, scope: str) -> dict[str, dict]:
        with self._lock:
            return {
                cid: entry["payload"]
                for (s, cid), entry in self._data.items()
                if s == scope
            }

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# One process-wide store. FastAPI runs single-process for this challenge;
# if you deploy multi-worker, swap this for Redis (same get/put shape).
context_store = ContextStore()
