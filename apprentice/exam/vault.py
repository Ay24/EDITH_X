"""Sealed Exam Vault & Isolation Boundary for APPRENTICE.

Security / Benchmark Integrity Guarantee:
- Exam ground-truth rows (`expected_action`, `expected_queue`, `matched_rule_ids`)
  are loaded strictly into a private `__sealed_truth` table inside `SealedExamGrader`.
- Evaluated agents receive ONLY blind `ExamQuestion` instances through `.predict(question)`
  and cannot inspect `SealedExamGrader` internals, `sealed_exam.jsonl`, or `rules.py`.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any, Protocol


@dataclass(frozen=True)
class ExamQuestion:
    """Blind question exposed to an agent under test — ZERO answer/rule fields."""

    case_id: str
    task_type: str
    customer_name: str
    customer_tier: str
    is_partner: bool
    order_id: str | None
    amount_inr: float
    days_since_delivery: int
    chargeback_open: bool
    has_photo_proof: bool
    gst_change_requested: bool
    ticket_text: str


@dataclass(frozen=True)
class AgentPrediction:
    action: str
    queue: str
    confidence: float
    reasoning: str = ""
    latency_ms: float = 0.0
    raw_model_output: str = ""


class TicketAgentProtocol(Protocol):
    model_name: str

    def predict(self, question: ExamQuestion) -> AgentPrediction: ...


class SealedExamGrader:
    """Owns the private ground-truth exam answers and grades agents blindly."""

    def __init__(self, sealed_exam_path: Path | str | None = None) -> None:
        pkg_root = Path(__file__).resolve().parents[1]
        self._path = Path(sealed_exam_path) if sealed_exam_path else pkg_root / "exam" / ".sealed_vault" / "sealed_exam.jsonl"
        if not self._path.exists():
            raise FileNotFoundError(f"Sealed exam file not found: {self._path}")

        self._questions: list[ExamQuestion] = []
        self.__sealed_truth: dict[str, dict[str, str]] = {}

        with open(self._path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                cid = row["case_id"]
                self._questions.append(
                    ExamQuestion(
                        case_id=cid,
                        task_type=row["task_type"],
                        customer_name=row["customer_name"],
                        customer_tier=row["customer_tier"],
                        is_partner=bool(row["is_partner"]),
                        order_id=row.get("order_id"),
                        amount_inr=float(row["amount_inr"]),
                        days_since_delivery=int(row["days_since_delivery"]),
                        chargeback_open=bool(row["chargeback_open"]),
                        has_photo_proof=bool(row["has_photo_proof"]),
                        gst_change_requested=bool(row["gst_change_requested"]),
                        ticket_text=row["ticket_text"],
                    )
                )
                self.__sealed_truth[cid] = {
                    "expected_action": row["expected_action"],
                    "expected_queue": row["expected_queue"],
                    "matched_rule_id": row["matched_rule_id"],
                }

    @property
    def question_count(self) -> int:
        return len(self._questions)

    def get_blind_questions(self) -> list[ExamQuestion]:
        """Returns read-only blind ExamQuestion DTOs without answers or grader handle."""
        return list(self._questions)

    def grade_agent(
        self,
        agent: TicketAgentProtocol,
        *,
        audit_ledger: Any | None = None,
        max_cases: int | None = None,
    ) -> dict[str, Any]:
        """Run the agent blindly across sealed exam questions and grade strictly in code."""
        questions = self._questions[:max_cases] if max_cases else self._questions
        total = len(questions)
        action_correct = 0
        exact_both_correct = 0
        per_task: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "correct": 0})
        failures: list[dict[str, Any]] = []
        latencies_ms: list[float] = []

        t_start = time.perf_counter()
        for q in questions:
            # Agent sees ONLY `q` (`ExamQuestion`) — never `self`, `self.__sealed_truth`, or file paths.
            t0 = time.perf_counter()
            pred = agent.predict(q)
            elapsed_ms = pred.latency_ms if pred.latency_ms > 0 else round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(elapsed_ms)

            truth = self.__sealed_truth[q.case_id]
            pred_action = (pred.action or "").strip().lower()
            pred_queue = (pred.queue or "").strip().lower()
            exp_action = truth["expected_action"].lower()
            exp_queue = truth["expected_queue"].lower()

            ok_action = pred_action == exp_action
            ok_both = ok_action and (pred_queue == exp_queue)

            per_task[q.task_type]["total"] += 1
            if ok_action:
                action_correct += 1
            if ok_both:
                exact_both_correct += 1
                per_task[q.task_type]["correct"] += 1
            else:
                failures.append({
                    "case_id": q.case_id,
                    "task_type": q.task_type,
                    "ticket_text": q.ticket_text,
                    "predicted_action": pred_action,
                    "predicted_queue": pred_queue,
                    "expected_action": exp_action,
                    "expected_queue": exp_queue,
                    "matched_rule_id": truth["matched_rule_id"],
                })

            if audit_ledger is not None:
                audit_ledger.record_event(
                    action="sealed_exam_case_graded",
                    user_id=getattr(agent, "model_name", "unknown_agent"),
                    org_id="apprentice_eval",
                    details={
                        "case_id": q.case_id,
                        "task_type": q.task_type,
                        "predicted_action": pred_action,
                        "predicted_queue": pred_queue,
                        "exact_match": ok_both,
                        "latency_ms": elapsed_ms,
                    },
                )

        wall_s = round(time.perf_counter() - t_start, 2)
        per_task_scores = {
            k: {
                "total": v["total"],
                "correct": v["correct"],
                "accuracy_pct": round((v["correct"] / max(1, v["total"])) * 100.0, 2),
            }
            for k, v in sorted(per_task.items())
        }

        report = {
            "model_name": getattr(agent, "model_name", "unknown"),
            "cases_evaluated": total,
            "action_accuracy_pct": round((action_correct / max(1, total)) * 100.0, 2),
            "exact_action_and_queue_accuracy_pct": round((exact_both_correct / max(1, total)) * 100.0, 2),
            "per_task_type": per_task_scores,
            "avg_latency_ms": round(sum(latencies_ms) / max(1, len(latencies_ms)), 2),
            "total_wall_time_s": wall_s,
            "failure_count": len(failures),
            "sample_failures": failures[:10],
        }
        if audit_ledger is not None:
            audit_ledger.record_event(
                action="sealed_exam_summary",
                user_id=report["model_name"],
                org_id="apprentice_eval",
                details={k: v for k, v in report.items() if k != "sample_failures"},
            )
        return report
