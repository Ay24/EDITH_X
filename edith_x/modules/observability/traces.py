"""M24 — Execution Trace Time-Machine & Cryptographic Compliance Attestation."""
from __future__ import annotations

from collections import deque
import threading
import time
from typing import Any


class TraceRecorder:
    """Stores full multi-node execution traces for counterfactual replay and compliance audits."""

    def __init__(self, max_traces: int = 2000) -> None:
        self._lock = threading.RLock()
        self._traces: deque[dict[str, Any]] = deque(maxlen=max_traces)
        self._by_id: dict[str, dict[str, Any]] = {}

    def record(self, trace: dict[str, Any]) -> None:
        run_id = trace.get("run_id")
        if not run_id:
            return
        entry = {**trace, "recorded_at": time.time()}
        with self._lock:
            if len(self._traces) == self._traces.maxlen:
                oldest = self._traces[0]
                self._by_id.pop(oldest.get("run_id", ""), None)
            self._traces.append(entry)
            self._by_id[run_id] = entry

    def get(self, run_id: str, org_id: str) -> dict[str, Any] | None:
        with self._lock:
            t = self._by_id.get(run_id)
            if t and t.get("org_id") == org_id:
                return dict(t)
            return None

    def list_traces(self, org_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = [t for t in self._traces if t.get("org_id") == org_id]
            return list(reversed(items[-limit:]))
