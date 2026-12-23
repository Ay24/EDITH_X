"""Run the complete APPRENTICE Watch -> Imagine -> Practise -> Prove -> Graduate curve."""
from __future__ import annotations

import json
from pathlib import Path

from apprentice.engines.orchestrator import ApprenticeOrchestrator
from apprentice.helpdesk.dataset import generate_dataset


def main() -> None:
    pkg_root = Path(__file__).resolve().parent
    generate_dataset(seed=42, total_cases=200, exam_size=60)
    orch = ApprenticeOrchestrator(state_dir=pkg_root / "artifacts" / "curve_state")

    # Stage 0: CEO teaches live rule + 3 examples -> Answer highest-impact question
    orch.watch_ceo_demo(ceo_rule_text="Refunds above ₹5,000 go to finance unless the customer is a partner")
    hard = orch.try_harder_case_and_ask()
    if hard.get("question"):
        orch.answer_human_question(
            question_id=hard["question"]["question_id"],
            human_answer="Open chargebacks freeze payout in risk_compliance",
        )
    ex0 = orch.sit_sealed_exam(stage_label="Night 0 (Watched + 1 Q)")

    # Stages 1-3: Budgeted Night Cycles -> Blind Sealed Exam grading after each night
    for night in range(1, 4):
        orch.run_night_cycle(max_cases=110, max_new_skills=6)
        orch.sit_sealed_exam(stage_label=f"Night {night}")

    baseline_file = pkg_root / "artifacts" / "baseline_weeks_1_3.json"
    baseline_acc = None
    if baseline_file.exists():
        baseline_acc = json.loads(baseline_file.read_text(encoding="utf-8"))["baseline_exam_report"]["exact_action_and_queue_accuracy_pct"]

    summary = {
        "plain_prompt_baseline_pct": baseline_acc,
        "exam_curve": orch.exam_curve,
        "final_autonomy_ladder": orch.autonomy.get_snapshot(),
        "skills_count": len(orch.skill_forge.list_skills()),
        "memories": orch.memory.summary_counts(),
        "student_routing": orch.student_model.get_stats(),
        "audit_chain_verified": orch.audit_ledger.verify_integrity(),
    }
    out = pkg_root / "artifacts" / "learning_curve_report.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=True), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
