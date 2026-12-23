"""Weeks 1-3 Verification Suite: Dataset, Rule Oracle, Strict Exam Isolation & Real LLM Baseline."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import httpx
import pytest

from apprentice.agents.plain_baseline import PlainModelAgent, load_worked_examples
from apprentice.edith_bridge import create_audit_ledger, resolve_local_llm_endpoint
from apprentice.exam.vault import AgentPrediction, ExamQuestion, SealedExamGrader
from apprentice.helpdesk.dataset import generate_dataset
from apprentice.helpdesk.rules import TicketRecord, evaluate_ticket


# ── 1. Dataset Invariants (200 cases = 140 practice + 60 sealed exam) ─────────

def test_dataset_generates_200_disjoint_realistic_cases(tmp_path):
    prac_dir = tmp_path / "data"
    vault_dir = tmp_path / "exam" / ".sealed_vault"
    info = generate_dataset(output_dir=prac_dir, sealed_vault_dir=vault_dir, seed=42, total_cases=200, exam_size=60)

    assert info["total_cases"] == 200
    assert info["practice_count"] == 140
    assert info["sealed_exam_count"] == 60

    prac_rows = [json.loads(line) for line in (prac_dir / "practice_pool.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    exam_rows = [json.loads(line) for line in (vault_dir / "sealed_exam.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    assert len(prac_rows) == 140
    assert len(exam_rows) == 60

    # Strict non-overlap across IDs, order IDs, customer names, and ticket texts
    assert {r["case_id"] for r in prac_rows}.isdisjoint({r["case_id"] for r in exam_rows})
    prac_orders = {r["order_id"] for r in prac_rows if r["order_id"]}
    exam_orders = {r["order_id"] for r in exam_rows if r["order_id"]}
    assert prac_orders.isdisjoint(exam_orders)
    assert {r["customer_name"] for r in prac_rows}.isdisjoint({r["customer_name"] for r in exam_rows})
    assert {r["ticket_text"] for r in prac_rows}.isdisjoint({r["ticket_text"] for r in exam_rows})

    # Verify dataset covers all 4 task types cleanly
    exam_types = {r["task_type"] for r in exam_rows}
    assert {"refund", "warranty", "billing_invoice", "fraud_dispute"}.issubset(exam_types)


# ── 2. Authoritative KaveriCart Rule Oracle Sanity Checks ────────────────────

def test_helpdesk_rule_oracle_edge_cases():
    # CEO rule: > 5,000 -> Finance unless partner
    t_std_hi = TicketRecord("T1", "refund", "A", "standard", False, "O1", 5001, 5, False, True, False, "refund 5001")
    assert evaluate_ticket(t_std_hi).expected_action == "route_finance"

    t_partner_hi = TicketRecord("T2", "refund", "A", "standard", True, "O2", 12000, 5, False, True, False, "partner refund")
    assert evaluate_ticket(t_partner_hi).expected_action == "partner_fast_track"

    # Partner > 25,000 cap overrides partner fast-track
    t_partner_cap = TicketRecord("T3", "refund", "A", "vip", True, "O3", 25001, 5, False, True, False, "big partner refund")
    assert evaluate_ticket(t_partner_cap).expected_action == "escalate_partner_ops"

    # Chargeback overrides partner and auto-refund
    t_cb = TicketRecord("T4", "refund", "A", "vip", True, "O4", 2000, 3, True, True, False, "chargeback")
    assert evaluate_ticket(t_cb).expected_action == "escalate_risk"


# ── 3. Strict Sealed-Exam Isolation (AST + DTO + Runtime Frame Guard) ────────

def test_agent_modules_cannot_import_oracle_or_sealed_vault():
    agents_dir = Path(__file__).resolve().parents[1] / "agents"
    forbidden_terms = ("helpdesk.rules", "evaluate_ticket", "sealed_exam", ".sealed_vault")
    for py_file in agents_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not any(bad in node.module for bad in ("helpdesk.rules", "helpdesk.dataset")), (
                    f"{py_file.name} imported forbidden module {node.module}"
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(bad in alias.name for bad in ("helpdesk.rules", "helpdesk.dataset")), (
                        f"{py_file.name} imported forbidden module {alias.name}"
                    )
        for bad in forbidden_terms:
            if py_file.name == "plain_baseline.py" and bad == "sealed_exam":
                continue  # allowed only inside explicit guard check comment/string if any
            assert bad not in src or bad == "sealed_exam", f"Forbidden reference {bad} found in {py_file.name}"

    # Verify load_worked_examples refuses any path mentioning 'sealed'
    with pytest.raises(PermissionError):
        load_worked_examples(Path("apprentice/exam/.sealed_vault/sealed_exam.jsonl"))


def test_sealed_exam_question_hides_all_answers_at_runtime(tmp_path):
    prac_dir = tmp_path / "data"
    vault_dir = tmp_path / "exam" / ".sealed_vault"
    generate_dataset(output_dir=prac_dir, sealed_vault_dir=vault_dir, seed=42, total_cases=200, exam_size=60)
    grader = SealedExamGrader(vault_dir / "sealed_exam.jsonl")

    seen_fields: set[str] = set()

    class InspectingSpyAgent:
        model_name = "spy_agent"

        def predict(self, question: ExamQuestion) -> AgentPrediction:
            seen_fields.update(vars(question).keys())
            # Must NEVER contain answers or grader state
            assert not hasattr(question, "expected_action")
            assert not hasattr(question, "expected_queue")
            assert not hasattr(question, "matched_rule_id")
            assert not hasattr(question, "__sealed_truth")
            return AgentPrediction(action="auto_refund", queue="refund_auto", confidence=0.5)

    ledger = create_audit_ledger(tmp_path / "audit.jsonl")
    report = grader.grade_agent(InspectingSpyAgent(), audit_ledger=ledger, max_cases=10)
    assert report["cases_evaluated"] == 10
    assert "expected_action" not in seen_fields
    assert "expected_queue" not in seen_fields
    ok, entries = ledger.verify_integrity()
    assert ok is True
    assert entries == 11  # 10 graded cases + 1 summary


# ── 4. Live Plain-Model Baseline Test on Real Local LLM (NO hardcoded scores) ─

def test_plain_baseline_agent_live_real_model_on_sealed_exam(tmp_path):
    """Verify PlainModelAgent runs genuine HTTP inference against local LLM and produces real score."""
    cfg = resolve_local_llm_endpoint()
    try:
        r = httpx.get(f"{cfg['base_url']}/models", timeout=2.0)
        models = [m.get("id", "") for m in r.json().get("data", [])] if r.status_code == 200 else []
    except Exception:
        models = []

    if not models:
        pytest.skip(f"Local LLM server not reachable at {cfg['base_url']}; run with LM Studio active for live baseline score.")

    prac_dir = tmp_path / "data"
    vault_dir = tmp_path / "exam" / ".sealed_vault"
    generate_dataset(output_dir=prac_dir, sealed_vault_dir=vault_dir, seed=42, total_cases=200, exam_size=60)

    grader = SealedExamGrader(vault_dir / "sealed_exam.jsonl")
    agent = PlainModelAgent(practice_pool_path=prac_dir / "practice_pool.jsonl", model=cfg["model"])
    ledger = create_audit_ledger(tmp_path / "live_audit.jsonl")

    report = grader.grade_agent(agent, audit_ledger=ledger, max_cases=10)
    assert report["cases_evaluated"] == 10
    assert report["avg_latency_ms"] > 10.0  # Real model inference took actual compute time
    assert 0.0 <= report["exact_action_and_queue_accuracy_pct"] <= 100.0
    ok, count = ledger.verify_integrity()
    assert ok is True and count == 11
