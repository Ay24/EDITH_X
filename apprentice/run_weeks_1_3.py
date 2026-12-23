"""CLI Runner for APPRENTICE Weeks 1-3 Milestone.

1. Generates 200 KaveriCart Help Desk cases (140 practice + 60 sealed exam).
2. Runs the real PlainModelAgent against all 60 unseen sealed exam questions.
3. Grades in isolation via SealedExamGrader and records results to EDITH-X's AuditLedger.
4. Saves measured JSON results to apprentice/artifacts/baseline_weeks_1_3.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from apprentice.agents.plain_baseline import PlainModelAgent
from apprentice.edith_bridge import create_audit_ledger
from apprentice.exam.vault import SealedExamGrader
from apprentice.helpdesk.dataset import generate_dataset


def run_milestone_weeks_1_3(*, max_cases: int | None = None, model: str | None = None) -> dict:
    pkg_root = Path(__file__).resolve().parent
    artifacts_dir = pkg_root / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    ds_info = generate_dataset(seed=42, total_cases=200, exam_size=60)
    ledger = create_audit_ledger(artifacts_dir / "weeks_1_3_audit.jsonl")
    grader = SealedExamGrader()
    agent = PlainModelAgent(model=model)

    report = grader.grade_agent(agent, audit_ledger=ledger, max_cases=max_cases)
    chain_ok, chain_len = ledger.verify_integrity()

    summary = {
        "dataset": ds_info,
        "baseline_exam_report": report,
        "audit_ledger_integrity_ok": chain_ok,
        "audit_ledger_entries": chain_len,
    }
    out_file = artifacts_dir / "baseline_weeks_1_3.json"
    out_file.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run APPRENTICE Weeks 1-3 Real Baseline Exam")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional cap for quick smoke checks; omit for all 60 cases.")
    parser.add_argument("--model", type=str, default=None, help="Local model ID served by LM Studio / OpenAI API.")
    args = parser.parse_args()
    res = run_milestone_weeks_1_3(max_cases=args.max_cases, model=args.model)
    print(json.dumps(res, indent=2, ensure_ascii=True))
