"""
Suppression: turning "should I send this" into a deterministic yes/no.

Two separate concerns live here:

1. suppression_key generation — a stable fingerprint of the *intent* behind
   a message (not its wording), so the same underlying reason never fires
   twice. Triggers in this dataset already carry a suppression_key; we trust
   it when present and fall back to a deterministic one we derive ourselves.

2. A send ledger — once we've actually sent for a given suppression_key, we
   won't send again for it until it expires. This is what stops us spamming
   the same merchant every 5-minute tick with the same research digest.
"""
from __future__ import annotations

import hashlib
import threading
from datetime import datetime, timedelta, timezone

DEFAULT_COOLDOWN = timedelta(hours=6)
from typing import Optional


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def derive_suppression_key(
    merchant_id: str,
    trigger_kind: str,
    trigger_id: str,
    customer_id: Optional[str] = None,
) -> str:
    """Deterministic fallback when a trigger doesn't already carry one."""
    parts = [merchant_id, trigger_kind, trigger_id]
    if customer_id:
        parts.append(customer_id)
    raw = "|".join(parts)
    return f"derived:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def resolve_suppression_key(trigger: dict, merchant_id: str, customer_id: Optional[str] = None) -> str:
    key = trigger.get("suppression_key")
    if key:
        return key
    return derive_suppression_key(
        merchant_id=merchant_id,
        trigger_kind=trigger.get("kind", "unknown"),
        trigger_id=trigger.get("id", "unknown"),
        customer_id=customer_id,
    )


class SuppressionLedger:
    """Tracks which suppression_keys have already been used to send, and until when."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # suppression_key -> expires_at (datetime) or None (no expiry known)
        self._sent: dict[str, Optional[datetime]] = {}

    def is_suppressed(self, suppression_key: str, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        with self._lock:
            if suppression_key not in self._sent:
                return False
            expires_at = self._sent[suppression_key]
            if expires_at is None:
                return True
            return now < expires_at

    def mark_sent(self, suppression_key: str, expires_at: Optional[str], now: Optional[datetime] = None) -> None:
        now = now or datetime.now(timezone.utc)
        with self._lock:
            parsed = _parse_iso(expires_at)
            # If the trigger didn't say when this reason stops mattering, or
            # said a time already in the past relative to sim-now, fall back
            # to a bounded cooldown rather than suppressing forever or not at all.
            if parsed is None or parsed <= now:
                parsed = now + DEFAULT_COOLDOWN
            self._sent[suppression_key] = parsed

    def clear(self) -> None:
        with self._lock:
            self._sent.clear()


suppression_ledger = SuppressionLedger()
