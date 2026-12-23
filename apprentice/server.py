"""APPRENTICE Live CEO Demo & Governance Server (FastAPI)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from apprentice.engines.orchestrator import ApprenticeOrchestrator
from apprentice.helpdesk.dataset import generate_dataset


app = FastAPI(title="APPRENTICE — AI That Learns a Job While You Sleep", version="0.1.0")
_PKG_ROOT = Path(__file__).resolve().parent
_STATIC_DIR = _PKG_ROOT / "static"

# Ensure 200-case dataset & sealed vault exist on boot
_DATA_INFO = generate_dataset(seed=42, total_cases=200, exam_size=60)
_ORCH = ApprenticeOrchestrator()


def _load_plain_baseline() -> dict[str, Any] | None:
    p = _PKG_ROOT / "artifacts" / "baseline_weeks_1_3.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


class WatchRequest(BaseModel):
    ceo_rule_text: str = "Refunds above ₹5,000 go to finance unless the customer is a partner"


class AnswerQuestionRequest(BaseModel):
    question_id: str
    human_answer: str
    action: str | None = None
    queue: str | None = None


class NightCycleRequest(BaseModel):
    max_cases: int = 80
    max_new_skills: int = 5
    weak_task_types: list[str] | None = None


class LiveCaseRequest(BaseModel):
    task_type: str = "refund"
    customer_name: str = "Asha Nair"
    customer_tier: str = "standard"
    is_partner: bool = False
    order_id: str | None = "ORD-LIVE-777"
    amount_inr: float = 8500.0
    days_since_delivery: int = 6
    chargeback_open: bool = False
    has_photo_proof: bool = True
    gst_change_requested: bool = False
    ticket_text: str = "Customer requesting ₹8,500 refund on order ORD-LIVE-777 delivered 6 days ago."


class RewindRequest(BaseModel):
    original_case: dict[str, Any]
    fact_overrides: dict[str, Any]


@app.get("/")
async def index():
    return FileResponse(_STATIC_DIR / "index.html")


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    state = _ORCH.get_dashboard_state()
    baseline = _load_plain_baseline()
    state["plain_baseline_report"] = baseline.get("baseline_exam_report") if baseline else None
    state["dataset_info"] = _DATA_INFO
    return state


@app.post("/api/reset")
async def reset_session() -> dict[str, Any]:
    global _ORCH
    # Reset runtime state cleanly for repeatable CEO demos
    state_dir = _PKG_ROOT / "artifacts" / "runtime_state"
    for fname in ("three_memories.jsonl", "dream_checkpoint.json", "apprentice_audit.jsonl"):
        f = state_dir / fname
        if f.exists():
            f.unlink()
    _ORCH = ApprenticeOrchestrator(state_dir=state_dir)
    return {"status": "reset", "state": await get_state()}


@app.post("/api/watch")
async def api_watch(req: WatchRequest) -> dict[str, Any]:
    res = _ORCH.watch_ceo_demo(ceo_rule_text=req.ceo_rule_text)
    return {**res, "state": await get_state()}


@app.post("/api/try-hard")
async def api_try_hard() -> dict[str, Any]:
    res = _ORCH.try_harder_case_and_ask()
    return {**res, "state": await get_state()}


@app.post("/api/answer-question")
async def api_answer_question(req: AnswerQuestionRequest) -> dict[str, Any]:
    try:
        res = _ORCH.answer_human_question(
            question_id=req.question_id,
            human_answer=req.human_answer,
            action=req.action,
            queue=req.queue,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {**res, "state": await get_state()}


@app.post("/api/night-cycle")
async def api_night_cycle(req: NightCycleRequest) -> dict[str, Any]:
    res = _ORCH.run_night_cycle(
        max_cases=req.max_cases,
        max_new_skills=req.max_new_skills,
        weak_task_types=req.weak_task_types,
    )
    return {**res, "state": await get_state()}


@app.post("/api/exam/sit")
async def api_sit_exam() -> dict[str, Any]:
    res = _ORCH.sit_sealed_exam()
    return {**res, "state": await get_state()}


@app.post("/api/live-case")
async def api_live_case(req: LiveCaseRequest) -> dict[str, Any]:
    case = {
        "case_id": "CEO_LIVE_001",
        **req.model_dump(),
    }
    res = _ORCH.solve_ticket_case(case)
    return {"case": case, "decision": res, "state": await get_state()}


@app.post("/api/rewind")
async def api_rewind(req: RewindRequest) -> dict[str, Any]:
    return _ORCH.deliberation.rewind_and_replay(req.original_case, req.fact_overrides)


@app.post("/api/audit-slip")
async def api_audit_slip(task_type: str = "refund", passed: bool = False) -> dict[str, Any]:
    res = _ORCH.autonomy.record_live_audit(task_type, passed, audit_ledger=_ORCH.audit_ledger)
    return {**res, "state": await get_state()}
