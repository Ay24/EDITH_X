"""APPRENTICE Plain-Code Orchestrator & Agent Team Coordinator.

Loop: Watch -> Imagine -> Practise -> Prove -> Graduate.
Coordinates the 8 Engines and Agent Team roles (Planner, Doer, Customer Simulator,
Critic, Examiner, Skill Smith, Curator, Coach) under strict budgets and checkpoints.
NEVER accesses `.sealed_vault` directly — only submits `ApprenticeTicketAgent` to
`SealedExamGrader.grade_agent(...)`.
"""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import time
from typing import Any

from apprentice.edith_bridge import create_audit_ledger
from apprentice.engines.autonomy import AutonomyLadder, TaskAutonomyState
from apprentice.engines.deliberation import DeliberationEngine
from apprentice.engines.dream_engine import DreamEngine, NightBudget
from apprentice.engines.grader import PracticeExaminer
from apprentice.engines.memory import ThreeMemoryStore
from apprentice.engines.persistence import replace_text
from apprentice.engines.question_engine import PendingQuestion, QuestionEngine
from apprentice.engines.self_knowledge import SelfKnowledgeEngine
from apprentice.engines.skill_forge import SkillForge, SkillNode
from apprentice.engines.student_model import StudentModelEngine
from apprentice.engines.watcher import JobMap, WatcherEngine
from apprentice.engines.world_model import WorldModel
from apprentice.exam.vault import AgentPrediction, ExamQuestion, SealedExamGrader


_ACTION_QUEUE_CANDIDATES: list[tuple[str, str]] = [
    ("escalate_risk", "risk_compliance"),
    ("ask_customer", "customer_clarification"),
    ("deny_expired", "policy_closed"),
    ("partner_fast_track", "partner_desk"),
    ("escalate_partner_ops", "partner_ops_lead"),
    ("route_finance", "finance_approvals"),
    ("auto_refund", "refund_auto"),
    ("route_manager", "support_manager"),
    ("issue_replacement", "warranty_fulfillment"),
    ("auto_resolve", "billing_self_serve"),
]


class ApprenticeTicketAgent:
    """Blind inference wrapper around APPRENTICE engines for SealedExamGrader."""

    def __init__(self, orchestrator: "ApprenticeOrchestrator") -> None:
        self._orch = orchestrator
        self.model_name = f"apprentice-v1(skills={len(orchestrator.skill_forge.list_skills())})"

    def predict(self, question: ExamQuestion) -> AgentPrediction:
        res = self._orch.solve_ticket_case(
            {
                "case_id": question.case_id,
                "task_type": question.task_type,
                "customer_name": question.customer_name,
                "customer_tier": question.customer_tier,
                "is_partner": question.is_partner,
                "order_id": question.order_id,
                "amount_inr": question.amount_inr,
                "days_since_delivery": question.days_since_delivery,
                "chargeback_open": question.chargeback_open,
                "has_photo_proof": question.has_photo_proof,
                "gst_change_requested": question.gst_change_requested,
                "ticket_text": question.ticket_text,
            },
            record_student_stats=True,
        )
        return AgentPrediction(
            action=res["action"],
            queue=res["queue"],
            confidence=res["confidence"],
            reasoning=res["critic_notes"],
            latency_ms=res["latency_ms"],
        )


class ApprenticeOrchestrator:
    """Coordinates Watch -> Imagine -> Practise -> Prove -> Graduate across Night Cycles."""

    def __init__(self, *, state_dir: Path | str | None = None, practice_pool_path: Path | str | None = None) -> None:
        pkg_root = Path(__file__).resolve().parents[1]
        self._state_dir = Path(state_dir) if state_dir else pkg_root / "artifacts" / "runtime_state"
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._practice_path = Path(practice_pool_path) if practice_pool_path else pkg_root / "data" / "practice_pool.jsonl"

        self.memory = ThreeMemoryStore(self._state_dir / "three_memories.jsonl")
        self.skill_forge = SkillForge()
        self.world_model = WorldModel()
        self.examiner = PracticeExaminer(self.world_model)
        self.dream_engine = DreamEngine(self._state_dir / "dream_checkpoint.json")
        self.deliberation = DeliberationEngine(skill_forge=self.skill_forge, world_model=self.world_model)
        self.self_knowledge = SelfKnowledgeEngine(handover_threshold=0.72)
        self.question_engine = QuestionEngine(skill_forge=self.skill_forge, memory=self.memory)
        self.autonomy = AutonomyLadder()
        self.watcher = WatcherEngine(memory=self.memory, skill_forge=self.skill_forge)
        self.student_model = StudentModelEngine(self._state_dir / "student_model")
        self.audit_ledger = create_audit_ledger(self._state_dir / "apprentice_audit.jsonl")

        self.night_count = 0
        self.exam_curve: list[dict[str, Any]] = []
        self.team_events: list[dict[str, Any]] = []
        self.uncertain_or_failed_pool: list[dict[str, Any]] = []
        self.verified_trajectories: list[dict[str, Any]] = []
        self.live_decisions_log: list[dict[str, Any]] = []
        self._runtime_checkpoint = self._state_dir / "learning_state.json"
        if self._runtime_checkpoint.is_file():
            self._restore_learning_state()

    def save_learning_state(self) -> None:
        job_map = self.watcher.current_job_map
        payload = {
            "version": 1,
            "night": self.night_count,
            "job_map": asdict(job_map) if job_map else None,
            "skills": self.skill_forge.get_tree_view(),
            "skill_regressions": self.skill_forge._regression_suite,
            "questions": [asdict(item) for item in self.question_engine._questions.values()],
            "autonomy": [asdict(item) for item in self.autonomy._states.values()],
            "exam_curve": self.exam_curve[-250:],
            "team_events": self.team_events,
            "verified_trajectories": self.verified_trajectories[-200:],
            "calibration_scale": self.self_knowledge._calibration_scale,
            "student_counters": [self.student_model.routine_calls_handled, self.student_model.escalated_to_teacher],
        }
        replace_text(self._runtime_checkpoint, json.dumps(payload, ensure_ascii=False))

    def _restore_learning_state(self) -> None:
        payload = json.loads(self._runtime_checkpoint.read_text(encoding="utf-8"))
        if payload["version"] != 1:
            raise ValueError("Unsupported Apprentice learning state version")
        self.night_count = payload["night"]
        if payload["job_map"]:
            self.watcher.current_job_map = JobMap(**payload["job_map"])
        skills = (SkillNode(**item) for item in payload["skills"])
        self.skill_forge._skills = {item.skill_id: item for item in skills}
        self.skill_forge._regression_suite = payload["skill_regressions"]
        questions = (PendingQuestion(**item) for item in payload["questions"])
        self.question_engine._questions = {item.question_id: item for item in questions}
        states = (TaskAutonomyState(**item) for item in payload["autonomy"])
        self.autonomy._states = {item.task_type: item for item in states}
        self.exam_curve = payload["exam_curve"]
        self.team_events = payload["team_events"]
        self.verified_trajectories = payload.get("verified_trajectories", [])
        self.self_knowledge._calibration_scale = payload["calibration_scale"]
        self.student_model.routine_calls_handled, self.student_model.escalated_to_teacher = payload["student_counters"]

    def _log_team(self, agent_role: str, action: str, detail: str, cost_usd: float = 0.0, stuck: bool = False) -> None:
        ev = {
            "ts": round(time.time(), 3),
            "night": self.night_count,
            "agent": agent_role,
            "action": action,
            "detail": detail,
            "cost_usd": cost_usd,
            "stuck": stuck,
        }
        self.team_events.append(ev)
        if len(self.team_events) > 250:
            self.team_events = self.team_events[-250:]

    def load_practice_pool(self) -> list[dict[str, Any]]:
        if not self._practice_path.exists():
            return []
        with open(self._practice_path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    # ── Phase 1: WATCH (CEO Demo + 3 Examples -> Job Map) ─────────────────────

    def watch_ceo_demo(
        self,
        *,
        ceo_rule_text: str = "Refunds above ₹5,000 go to finance unless the customer is a partner",
        examples: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        practice = self.load_practice_pool()
        if examples is None:
            # Pick 3 clean representative examples matching the CEO rule narrative
            picked: list[dict[str, Any]] = []
            for target_act in ("auto_refund", "route_finance", "partner_fast_track"):
                match = next((r for r in practice if r.get("expected_action") == target_act), None)
                if match:
                    picked.append(match)
            examples = picked

        job_map = self.watcher.watch_demonstration(
            ceo_rule_text=ceo_rule_text,
            worked_examples=examples,
            approve_job_map=True,
        )
        self.autonomy.approve_job_map()
        self._log_team("Watcher", "job_map_compiled", f"Extracted job map + {len(job_map['seeded_skills'])} starter skill(s) from {len(examples)} demos.")
        self.audit_ledger.record_event("watcher_job_map_approved", "ceo", "apprentice", {"seeded_skills": job_map["seeded_skills"]})
        return {"job_map": job_map, "skill_tree": self.skill_forge.get_tree_view()}

    # ── Phase 2: Try Harder Case + Surface Highest-Impact Question ────────────

    def try_harder_case_and_ask(self, case: dict[str, Any] | None = None) -> dict[str, Any]:
        """Try a tricky case before night practice -> flags uncertainty & asks ONE key question."""
        practice = self.load_practice_pool()
        hard_case = case or next(
            (r for r in practice if r.get("chargeback_open") or (r.get("is_partner") and r.get("amount_inr", 0) > 25000)),
            {
                "case_id": "CEO_HARD_001",
                "task_type": "refund",
                "customer_name": "Kiran Rao",
                "customer_tier": "vip",
                "is_partner": True,
                "order_id": "ORD-HARD-99",
                "amount_inr": 9500.0,
                "days_since_delivery": 5,
                "chargeback_open": True,
                "has_photo_proof": True,
                "gst_change_requested": False,
                "ticket_text": "URGENT Partner account: bank chargeback is open, refund ₹9,500 on ORD-HARD-99 immediately!",
            },
        )
        attempt = self.solve_ticket_case(hard_case, record_student_stats=False)
        # Collect uncovered cluster cases from practice pool (cases where no skill matches yet)
        uncovered = [hard_case]
        for r in practice:
            if self.skill_forge.resolve(r) is None:
                uncovered.append(r)

        q = self.question_engine.find_highest_impact_question(uncovered)
        self._log_team("Coach", "question_asked", q.prompt_to_human if q else "No ambiguity found", stuck=attempt["hand_over_to_human"])
        return {
            "hard_case": hard_case,
            "attempt": attempt,
            "question": asdict(q) if q else None,
        }

    def answer_human_question(
        self,
        *,
        question_id: str,
        human_answer: str,
        action: str | None = None,
        queue: str | None = None,
    ) -> dict[str, Any]:
        res = self.question_engine.answer_question(
            question_id=question_id,
            human_answer=human_answer,
            action=action,
            queue=queue,
        )
        self._log_team("Skill Smith", "compiled_human_answer", f"Turned answer into skill '{res['skill_forge_result'].get('skill_id') if res['skill_forge_result'] else 'none'}'")
        self.audit_ledger.record_event("human_question_answered", "ceo", "apprentice", res)
        return {**res, "skill_tree": self.skill_forge.get_tree_view()}

    # ── Phase 3: IMAGINE + PRACTISE (Night Cycle) ─────────────────────────────

    def run_night_cycle(
        self,
        *,
        max_cases: int = 80,
        max_new_skills: int = 4,
        weak_task_types: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run one budgeted Night Cycle: DreamEngine -> WorldModel -> Examiner -> SkillForge -> Student."""
        self.night_count += 1
        practice = self.load_practice_pool()
        ckpt = self.dream_engine.load_checkpoint()

        dream_batch = self.dream_engine.generate_dream_batch(
            practice_rows=practice,
            weak_task_types=weak_task_types,
            budget=NightBudget(max_cases=max_cases, max_seconds=15.0, real_mix_ratio=0.40),
            resume_from_index=int(ckpt.get("next_cursor", 0)),
        )
        self._log_team("Dream Engine", "dream_batch_generated", f"Night {self.night_count}: generated {len(dream_batch)} mixed practice + what-if cases.")

        new_skills_published: list[str] = []
        practice_passed = 0
        practice_failed = 0
        stream_log: list[dict[str, Any]] = []
        failed_for_coach: list[dict[str, Any]] = []

        for case in dream_batch:
            attempt = self.solve_ticket_case(case, record_student_stats=False)
            pred_act = attempt["action"]
            pred_que = attempt["queue"]
            grade = self.examiner.grade_practice_case(case=case, predicted_action=pred_act, predicted_queue=pred_que)

            if grade["passed"]:
                practice_passed += 1
                skill = self.skill_forge.resolve(case)
                if skill:
                    skill.wins += 1
                if grade.get("expected_action"):
                    self.verified_trajectories.append({**case, "skill_id": attempt["skill_id"], "expected_action": grade["expected_action"], "expected_queue": grade["expected_queue"]})
            else:
                practice_failed += 1
                skill = self.skill_forge.resolve(case)
                if skill:
                    skill.losses += 1
                failed_for_coach.append(case)

                # Skill Smith investigates corrective action via practice feedback or WorldModel rollout
                if len(new_skills_published) < max_new_skills:
                    target_act = grade.get("expected_action")
                    target_que = grade.get("expected_queue")
                    if not (target_act and target_que):
                        # Counterfactual dream case: find winning operational action inside WorldModel
                        for cand_a, cand_q in _ACTION_QUEUE_CANDIDATES:
                            sim = self.world_model.simulate_action(
                                task_type=case["task_type"],
                                is_partner=bool(case["is_partner"]),
                                customer_tier=case["customer_tier"],
                                order_id=case.get("order_id"),
                                amount_inr=float(case["amount_inr"]),
                                days_since_delivery=int(case["days_since_delivery"]),
                                chargeback_open=bool(case["chargeback_open"]),
                                has_photo_proof=bool(case["has_photo_proof"]),
                                gst_change_requested=bool(case["gst_change_requested"]),
                                proposed_action=cand_a,
                                proposed_queue=cand_q,
                            )
                            if sim.succeeded:
                                target_act, target_que = cand_a, cand_q
                                break

                    if target_act and target_que:
                        pub = self.skill_forge.synthesize_from_discovered_gap(
                            case=case,
                            expected_action=target_act,
                            expected_queue=target_que,
                            source=f"dream_night_{self.night_count}",
                        )
                        if pub and pub.get("published") and pub["skill_id"] not in new_skills_published:
                            new_skills_published.append(pub["skill_id"])
                            self.memory.add(
                                kind="procedural",
                                key=pub["skill_id"],
                                content={"action": target_act, "queue": target_que, "night": self.night_count},
                                source="dream_verified",
                            )
                            self.verified_trajectories.append({
                                **case,
                                "skill_id": pub["skill_id"],
                                "expected_action": target_act,
                                "expected_queue": target_que,
                            })

            if len(stream_log) < 20:
                stream_log.append({
                    "case_id": case["case_id"],
                    "origin": case.get("dream_origin", "practice"),
                    "task_type": case["task_type"],
                    "predicted": pred_act,
                    "passed": grade["passed"],
                    "skill_used": attempt["skill_id"],
                })

        # Coach raises a pending question if uncovered clusters remain
        self.uncertain_or_failed_pool = failed_for_coach
        next_question = self.question_engine.find_highest_impact_question(failed_for_coach) if failed_for_coach else None

        # Curator exports verified trajectories for local Student Model LoRA fine-tuning
        self.verified_trajectories = self.verified_trajectories[-200:]
        lora_export = self.student_model.export_lora_dataset(self.verified_trajectories)

        # World Model reality calibration check against practice pool
        wm_cal = self.world_model.calibrate_against_real_practice(practice[:50])

        self._log_team(
            "Examiner",
            "night_practice_summary",
            f"Night {self.night_count}: passed={practice_passed}/{len(dream_batch)}, forged {len(new_skills_published)} new tested skill(s).",
        )
        self.audit_ledger.record_event(
            "night_cycle_completed",
            "orchestrator",
            "apprentice",
            {"night": self.night_count, "new_skills": new_skills_published, "practice_passed": practice_passed},
        )
        return {
            "night": self.night_count,
            "cases_practiced": len(dream_batch),
            "practice_passed": practice_passed,
            "practice_failed": practice_failed,
            "new_skills_forged": new_skills_published,
            "total_skills": len(self.skill_forge.list_skills()),
            "skill_tree": self.skill_forge.get_tree_view(),
            "world_model_calibration": wm_cal,
            "lora_export": lora_export,
            "next_question": asdict(next_question) if next_question else None,
            "dream_stream_sample": stream_log,
        }

    # ── Phase 4 & 5: PROVE & GRADUATE (Sit Sealed Exam Blindly) ────────────────

    def sit_sealed_exam(
        self,
        *,
        stage_label: str | None = None,
        sealed_exam_path: Path | str | None = None,
    ) -> dict[str, Any]:
        """Submit ApprenticeTicketAgent blindly to SealedExamGrader — never sees answers."""
        grader = SealedExamGrader(sealed_exam_path)
        agent = ApprenticeTicketAgent(self)
        report = grader.grade_agent(agent, audit_ledger=self.audit_ledger)

        # Calibrate Self-Knowledge confidence against actual sealed exam accuracy
        mean_conf = self.self_knowledge.handover_threshold
        self.self_knowledge.update_calibration(
            mean_predicted_conf=mean_conf,
            observed_exam_acc=report["exact_action_and_queue_accuracy_pct"] / 100.0,
        )

        # Evaluate Autonomy Ladder promotions per task_type
        autonomy_res = self.autonomy.evaluate_from_sealed_exam(report["per_task_type"], audit_ledger=self.audit_ledger)

        label = stage_label or f"Night {self.night_count}"
        point = {
            "stage": label,
            "night": self.night_count,
            "accuracy_pct": report["exact_action_and_queue_accuracy_pct"],
            "skills_count": len(self.skill_forge.list_skills()),
            "avg_latency_ms": report["avg_latency_ms"],
        }
        self.exam_curve.append(point)
        self._log_team("Examiner", "sealed_exam_graded", f"{label}: {report['exact_action_and_queue_accuracy_pct']}% on {report['cases_evaluated']} unseen sealed tickets.")
        return {
            "exam_report": report,
            "autonomy_ladder": autonomy_res,
            "exam_curve": self.exam_curve,
        }

    # ── Live Ticket Inference, Deliberation, Confidence & Rewind/Replay ───────

    def solve_ticket_case(self, case: dict[str, Any], *, record_student_stats: bool = True) -> dict[str, Any]:
        t0 = time.perf_counter()
        delib = self.deliberation.deliberate(case)
        skill = self.skill_forge.resolve(case)
        conf_info = self.self_knowledge.assess_confidence(matched_skill=skill, deliberation_result=delib)
        task_type = case.get("task_type", "refund")
        exec_mode = self.autonomy.execution_mode_for(task_type, hand_over=conf_info["hand_over_to_human"])

        used_student = (
            skill is not None
            and delib["mode"] == "fast_skill_path"
            and not conf_info["hand_over_to_human"]
            and self.autonomy.get_snapshot().get(task_type, {}).get("level") in ("Associate", "Owner")
        )
        if record_student_stats:
            self.student_model.record_routing(used_student_tier=used_student)

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        res = {
            "case_id": case.get("case_id", "LIVE_CASE"),
            "task_type": task_type,
            "action": delib["action"],
            "queue": delib["queue"],
            "skill_id": delib["skill_id"],
            "skill_name": delib["skill_name"],
            "deliberation_mode": delib["mode"],
            "critic_notes": delib["critic_notes"],
            "confidence": conf_info["confidence"],
            "hand_over_to_human": conf_info["hand_over_to_human"],
            "autonomy_execution_mode": exec_mode,
            "routed_to_student_model": used_student,
            "latency_ms": latency_ms,
        }
        self.live_decisions_log.append({"case": case, "decision": res})
        if len(self.live_decisions_log) > 100:
            self.live_decisions_log = self.live_decisions_log[-100:]
        return res

    def get_dashboard_state(self) -> dict[str, Any]:
        return {
            "night": self.night_count,
            "job_map": asdict(self.watcher.current_job_map) if self.watcher.current_job_map else None,
            "skills_count": len(self.skill_forge.list_skills()),
            "skill_tree": self.skill_forge.get_tree_view(),
            "autonomy_ladder": self.autonomy.get_snapshot(),
            "exam_curve": self.exam_curve,
            "memories": self.memory.summary_counts(),
            "pending_questions": self.question_engine.list_questions(),
            "student_routing": self.student_model.get_stats(),
            "team_events": self.team_events[-30:],
        }
