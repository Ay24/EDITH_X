"""Full System Tests for APPRENTICE (Engines 1-8, Autonomy Ladder, Regression Gate, Rewind & API)."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apprentice.engines.autonomy import AutonomyLadder
from apprentice.engines.dream_engine import DreamEngine, NightBudget
from apprentice.engines.memory import ThreeMemoryStore
from apprentice.engines.orchestrator import ApprenticeOrchestrator
from apprentice.engines.skill_forge import SkillForge, SkillNode
from apprentice.helpdesk.dataset import generate_dataset
from apprentice.server import app


def test_engines_never_import_oracle_or_read_sealed_vault():
    engines_dir = Path(__file__).resolve().parents[1] / "engines"
    for py_file in engines_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "helpdesk.rules" not in node.module, f"{py_file.name} imported oracle rules!"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert "helpdesk.rules" not in alias.name, f"{py_file.name} imported oracle rules!"
        assert "__sealed_truth" not in src
        assert "sealed_exam.jsonl" not in src


def test_skill_forge_regression_gate_blocks_breaking_skill():
    forge = SkillForge()
    # 1. Publish good finance rule with regression test
    r1 = forge.publish_skill(SkillNode(
        skill_id="skill_fin",
        name="Finance > 5k",
        parent_id=None,
        task_type="refund",
        priority=70,
        predicates={"is_partner": False, "amount_gt": 5000},
        action="route_finance",
        queue="finance_approvals",
        source="ceo_demo",
        test_cases=[{
            "case_id": "REG_1", "task_type": "refund", "is_partner": False,
            "amount_inr": 6500, "expected_action": "route_finance", "expected_queue": "finance_approvals",
        }],
    ))
    assert r1["published"] is True

    # 2. Attempt to publish higher-priority buggy skill that steals REG_1 -> MUST FAIL regression gate
    r_bad = forge.publish_skill(SkillNode(
        skill_id="skill_buggy_override",
        name="Buggy Auto Refund Everything",
        parent_id=None,
        task_type="refund",
        priority=95,
        predicates={"is_partner": False, "amount_gt": 1000},
        action="auto_refund",
        queue="refund_auto",
        source="bad_dream",
        test_cases=[{
            "case_id": "BAD_1", "task_type": "refund", "is_partner": False,
            "amount_inr": 2000, "expected_action": "auto_refund", "expected_queue": "refund_auto",
        }],
    ))
    assert r_bad["published"] is False
    assert "Regression blocked" in r_bad["reason"]
    # Verify REG_1 still resolves to route_finance cleanly
    resolved = forge.resolve({"task_type": "refund", "is_partner": False, "amount_inr": 6500})
    assert resolved is not None and resolved.action == "route_finance"


def test_dream_budget_and_checkpoint_resume(tmp_path):
    prac_dir = tmp_path / "data"
    vault_dir = tmp_path / "exam" / ".sealed_vault"
    generate_dataset(output_dir=prac_dir, sealed_vault_dir=vault_dir, seed=42, total_cases=200, exam_size=60)
    rows = [json.loads(line) for line in (prac_dir / "practice_pool.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    ckpt_path = tmp_path / "dream_ckpt.json"
    d1 = DreamEngine(checkpoint_path=ckpt_path, seed=7)
    b1 = d1.generate_dream_batch(practice_rows=rows, budget=NightBudget(max_cases=15, max_seconds=5.0))
    assert len(b1) == 15
    assert ckpt_path.exists()

    # Resume from saved cursor in a fresh DreamEngine instance
    d2 = DreamEngine(checkpoint_path=ckpt_path, seed=7)
    ckpt = d2.load_checkpoint()
    assert ckpt["next_cursor"] == 15
    b2 = d2.generate_dream_batch(practice_rows=rows, budget=NightBudget(max_cases=10, max_seconds=5.0), resume_from_index=ckpt["next_cursor"])
    assert len(b2) == 10


def test_three_memories_curator_preserves_history(tmp_path):
    mem = ThreeMemoryStore(tmp_path / "mems.jsonl")
    old = mem.add(kind="semantic", key="partner_cap", content={"cap": 20000}, source="ceo_demo")
    new = mem.curate_supersede(old.entry_id, {"cap": 25000}, source="human_qa")
    assert new is not None
    counts = mem.summary_counts()
    assert counts["semantic_active"] == 1
    assert counts["retired_history_preserved"] == 1


def test_autonomy_ladder_promotion_and_automatic_demotion():
    lad = AutonomyLadder(["refund"])
    lad.approve_job_map(["refund"])
    lad.evaluate_from_sealed_exam({"refund": {"accuracy_pct": 97.5}})
    assert lad.get_snapshot()["refund"]["level"] == "Owner"

    # Simulate rolling live audit slippage below 90% -> automatic demotion to Associate
    for passed in (False, False, False, True):
        res = lad.record_live_audit("refund", passed)
    assert res["demoted"] is True
    assert lad.get_snapshot()["refund"]["level"] == "Associate"


def test_full_learning_curve_beats_baseline_and_exports_lora(tmp_path):
    prac_dir = tmp_path / "data"
    vault_dir = tmp_path / "exam" / ".sealed_vault"
    generate_dataset(output_dir=prac_dir, sealed_vault_dir=vault_dir, seed=42, total_cases=200, exam_size=60)
    sealed_path = vault_dir / "sealed_exam.jsonl"

    orch = ApprenticeOrchestrator(
        state_dir=tmp_path / "runtime",
        practice_pool_path=prac_dir / "practice_pool.jsonl",
    )

    # 1) Watch CEO rule + 3 examples -> Night 0 Sealed Exam
    orch.watch_ceo_demo(ceo_rule_text="Refunds above ₹5,000 go to finance unless the customer is a partner")
    hard = orch.try_harder_case_and_ask()
    assert hard["question"] is not None
    q_id = hard["question"]["question_id"]
    orch.answer_human_question(question_id=q_id, human_answer="Freeze open chargeback in risk_compliance immediately")

    ex_n0 = orch.sit_sealed_exam(stage_label="Night 0 (Watched + 1 Q)", sealed_exam_path=sealed_path)
    score_n0 = ex_n0["exam_report"]["exact_action_and_queue_accuracy_pct"]

    # 2) Night Cycle 1 -> Sit Sealed Exam
    n1 = orch.run_night_cycle(max_cases=100, max_new_skills=6)
    assert len(n1["new_skills_forged"]) >= 3
    assert n1["world_model_calibration"]["world_model_error_rate_pct"] == 0.0
    ex_n1 = orch.sit_sealed_exam(stage_label="Night 1", sealed_exam_path=sealed_path)
    score_n1 = ex_n1["exam_report"]["exact_action_and_queue_accuracy_pct"]
    assert score_n1 > score_n0

    # 3) Night Cycle 2 & 3 (converging across all remaining edge rules) -> Sit Sealed Exam
    orch.run_night_cycle(max_cases=140, max_new_skills=8)
    orch.run_night_cycle(max_cases=140, max_new_skills=8)
    ex_final = orch.sit_sealed_exam(stage_label="Night 3 (Graduated)", sealed_exam_path=sealed_path)
    score_final = ex_final["exam_report"]["exact_action_and_queue_accuracy_pct"]

    assert score_final >= 95.0
    assert score_final > 31.67  # Beats plain 3B prompt baseline by huge margin
    assert orch.autonomy.get_snapshot()["refund"]["level"] in ("Associate", "Owner")

    # 4) Verify Rewind & Replay works cleanly on an unseen live ticket
    case_std = {
        "case_id": "REWIND_1", "task_type": "refund", "customer_name": "Test",
        "customer_tier": "standard", "is_partner": False, "order_id": "ORD-77",
        "amount_inr": 8500.0, "days_since_delivery": 5, "chargeback_open": False,
        "has_photo_proof": True, "gst_change_requested": False, "ticket_text": "Refund 8500",
    }
    rw = orch.deliberation.rewind_and_replay(case_std, {"is_partner": True})
    assert rw["before_decision"]["action"] == "route_finance"
    assert rw["after_decision"]["action"] == "partner_fast_track"
    assert rw["decision_changed"] is True

    # 5) Verify Student Model LoRA export + AuditLedger hash integrity
    lora_file = tmp_path / "runtime" / "student_model" / "student_lora_train.jsonl"
    assert lora_file.exists()
    assert len(lora_file.read_text(encoding="utf-8").splitlines()) >= 10
    ok, _ = orch.audit_ledger.verify_integrity()
    assert ok is True


@pytest.fixture
def demo_client(monkeypatch, tmp_path):
    monkeypatch.setenv("EDITH_ENV", "development")
    monkeypatch.setenv("APPRENTICE_ALLOW_DEMO", "true")
    monkeypatch.setenv("APPRENTICE_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("APPRENTICE_API_KEY", raising=False)
    with TestClient(app) as client:
        yield client


def test_fastapi_live_wow_demo_http_endpoints(demo_client):
    client = demo_client
    assert client.post("/api/reset").status_code == 200
    assert client.get("/").status_code == 200

    r_w = client.post("/api/watch", json={"ceo_rule_text": "Refunds above ₹5,000 go to finance unless the customer is a partner"})
    assert r_w.status_code == 200

    r_h = client.post("/api/try-hard")
    assert r_h.status_code == 200
    q = r_h.json().get("question")
    assert q is not None

    r_a = client.post("/api/answer-question", json={"question_id": q["question_id"], "human_answer": "Freeze open chargebacks in risk_compliance"})
    assert r_a.status_code == 200

    r_n = client.post("/api/night-cycle", json={"max_cases": 120, "max_new_skills": 8})
    assert r_n.status_code == 200

    r_e = client.post("/api/exam/sit")
    assert r_e.status_code == 200
    assert r_e.json()["exam_report"]["exact_action_and_queue_accuracy_pct"] > 50.0

    r_l = client.post("/api/live-case", json={"amount_inr": 8500, "is_partner": False, "ticket_text": "Refund 8500"})
    assert r_l.status_code == 200
    assert r_l.json()["decision"]["action"] == "route_finance"
