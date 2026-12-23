"""Autonomy Ladder — Earned Per-Task-Type Autonomy with Automatic Demotion on Slippage."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time
from typing import Any, Literal


AutonomyLevel = Literal["Observer", "Intern", "Associate", "Owner"]
_LEVEL_ORDER: list[AutonomyLevel] = ["Observer", "Intern", "Associate", "Owner"]


@dataclass
class TaskAutonomyState:
    task_type: str
    level: AutonomyLevel = "Observer"
    job_map_approved: bool = False
    last_exam_accuracy_pct: float = 0.0
    rolling_live_outcomes: list[bool] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def permissions(self) -> dict[str, bool]:
        if self.level == "Observer":
            return {"can_watch_and_ask": True, "can_draft": False, "can_act_easy": False, "can_run_unsupervised": False}
        if self.level == "Intern":
            return {"can_watch_and_ask": True, "can_draft": True, "can_act_easy": False, "can_run_unsupervised": False}
        if self.level == "Associate":
            return {"can_watch_and_ask": True, "can_draft": True, "can_act_easy": True, "can_run_unsupervised": False}
        return {"can_watch_and_ask": True, "can_draft": True, "can_act_easy": True, "can_run_unsupervised": True}


class AutonomyLadder:
    """Manages Observer -> Intern -> Associate -> Owner progression per task type."""

    def __init__(self, task_types: list[str] | None = None) -> None:
        tasks = task_types or ["refund", "warranty", "billing_invoice", "fraud_dispute"]
        self._states: dict[str, TaskAutonomyState] = {t: TaskAutonomyState(task_type=t) for t in tasks}

    def approve_job_map(self, task_types: list[str] | None = None) -> None:
        for t in (task_types or list(self._states.keys())):
            st = self._states.setdefault(t, TaskAutonomyState(task_type=t))
            st.job_map_approved = True

    def evaluate_from_sealed_exam(self, per_task_scores: dict[str, dict[str, Any]], audit_ledger: Any | None = None) -> dict[str, Any]:
        """Promote or hold each task type strictly according to sealed-exam accuracy."""
        transitions: list[dict[str, Any]] = []
        for task, stats in per_task_scores.items():
            st = self._states.setdefault(task, TaskAutonomyState(task_type=task))
            acc = float(stats.get("accuracy_pct", 0.0))
            st.last_exam_accuracy_pct = acc
            prev_level = st.level

            if acc >= 95.0 and st.job_map_approved:
                new_level: AutonomyLevel = "Owner"
            elif acc >= 85.0:
                new_level = "Associate"
            elif acc >= 65.0:
                new_level = "Intern"
            else:
                new_level = "Observer"

            if new_level != prev_level:
                st.level = new_level
                ev = {"task_type": task, "from": prev_level, "to": new_level, "exam_accuracy_pct": acc, "ts": time.time()}
                st.history.append(ev)
                transitions.append(ev)
                if audit_ledger is not None:
                    audit_ledger.record_event("autonomy_level_changed", user_id="autonomy_ladder", org_id="apprentice", details=ev)

        return {"levels": self.get_snapshot(), "transitions": transitions}

    def record_live_audit(self, task_type: str, passed: bool, audit_ledger: Any | None = None) -> dict[str, Any]:
        """Track live performance and demote immediately if rolling accuracy slips below tier floor."""
        st = self._states.setdefault(task_type, TaskAutonomyState(task_type=task_type))
        st.rolling_live_outcomes.append(bool(passed))
        window = st.rolling_live_outcomes[-10:]
        rolling_acc = (sum(1 for x in window if x) / len(window)) * 100.0

        demoted = False
        prev = st.level
        if len(window) >= 4:
            if st.level == "Owner" and rolling_acc < 90.0:
                st.level = "Associate"
                demoted = True
            elif st.level == "Associate" and rolling_acc < 80.0:
                st.level = "Intern"
                demoted = True
            elif st.level == "Intern" and rolling_acc < 60.0:
                st.level = "Observer"
                demoted = True

        if demoted:
            ev = {"task_type": task_type, "from": prev, "to": st.level, "reason": f"rolling_live_accuracy_slipped ({rolling_acc:.1f}%)", "ts": time.time()}
            st.history.append(ev)
            if audit_ledger is not None:
                audit_ledger.record_event("autonomy_demoted_slippage", user_id="autonomy_ladder", org_id="apprentice", details=ev)

        return {"task_type": task_type, "level": st.level, "rolling_live_accuracy_pct": round(rolling_acc, 1), "demoted": demoted}

    def execution_mode_for(self, task_type: str, *, hand_over: bool) -> str:
        st = self._states.get(task_type, TaskAutonomyState(task_type=task_type))
        if hand_over or st.level == "Observer":
            return "human_handover"
        if st.level == "Intern":
            return "draft_for_human_send"
        if st.level == "Associate":
            return "autonomous_easy_case"
        return "autonomous_owner_audited"

    def get_snapshot(self) -> dict[str, Any]:
        return {
            k: {
                "level": v.level,
                "job_map_approved": v.job_map_approved,
                "last_exam_accuracy_pct": v.last_exam_accuracy_pct,
                "permissions": v.permissions,
                "transitions": len(v.history),
            }
            for k, v in self._states.items()
        }
