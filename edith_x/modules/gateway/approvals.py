"""M23 — Human-in-the-Loop (HITL) Approval Queue for High-Risk Agent Actions."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ApprovalRequest:
    approval_id: str
    org_id: str
    user_id: str
    user_role: str
    goal: str
    risk: float
    reason: str
    payload: dict[str, Any]
    status: Literal["pending", "approved", "rejected", "executed"] = "pending"
    decided_by: str | None = None
    decision_note: str | None = None
    created_at: float = field(default_factory=time.time)
    decided_at: float | None = None


class ApprovalQueue:
    """Enforces human-in-the-loop sign-off for high-risk or policy-gated AI actions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, ApprovalRequest] = {}

    def enqueue(
        self,
        *,
        org_id: str,
        user_id: str,
        user_role: str,
        goal: str,
        risk: float,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> ApprovalRequest:
        approval_id = f"apr_{uuid.uuid4().hex[:10]}"
        req = ApprovalRequest(
            approval_id=approval_id,
            org_id=org_id,
            user_id=user_id,
            user_role=user_role,
            goal=goal,
            risk=risk,
            reason=reason,
            payload=payload or {},
        )
        with self._lock:
            self._items[approval_id] = req
        return req

    def decide(
        self,
        approval_id: str,
        org_id: str,
        decision: Literal["approved", "rejected"],
        decider_id: str,
        note: str = "",
    ) -> ApprovalRequest | None:
        with self._lock:
            req = self._items.get(approval_id)
            if not req or req.org_id != org_id:
                return None
            req.status = decision
            req.decided_by = decider_id
            req.decision_note = note
            req.decided_at = time.time()
            return req

    def consume_if_approved(self, approval_id: str, org_id: str) -> tuple[bool, ApprovalRequest | None]:
        with self._lock:
            req = self._items.get(approval_id)
            if not req or req.org_id != org_id:
                return False, None
            if req.status != "approved":
                return False, req
            req.status = "executed"
            return True, req

    def get(self, approval_id: str, org_id: str) -> ApprovalRequest | None:
        with self._lock:
            req = self._items.get(approval_id)
            if req and req.org_id == org_id:
                return req
            return None

    def list_queue(self, org_id: str, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                r for r in self._items.values()
                if r.org_id == org_id and (not status or r.status == status)
            ]
            items.sort(key=lambda x: x.created_at, reverse=True)
            return [
                {
                    "approval_id": r.approval_id,
                    "org_id": r.org_id,
                    "user_id": r.user_id,
                    "user_role": r.user_role,
                    "goal_preview": r.goal[:160],
                    "risk": r.risk,
                    "reason": r.reason,
                    "status": r.status,
                    "decided_by": r.decided_by,
                    "decision_note": r.decision_note,
                    "created_at": r.created_at,
                    "decided_at": r.decided_at,
                }
                for r in items
            ]
