"""APPRENTICE Live CEO Demo & Governance Server (FastAPI)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import os
from pathlib import Path
import sqlite3
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from apprentice.engines.orchestrator import ApprenticeOrchestrator


_PKG_ROOT = Path(__file__).resolve().parent
_STATIC_DIR = _PKG_ROOT / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.api_key = os.getenv("APPRENTICE_API_KEY", "")
    app.state.demo = (
        os.getenv("EDITH_ENV", "development") == "development"
        and os.getenv("APPRENTICE_ALLOW_DEMO", "").lower() == "true"
    )
    app.state.orchestrator = None
    if not app.state.api_key and not app.state.demo:
        yield
        return

    state_dir = Path(os.getenv("APPRENTICE_STATE_DIR", "storage/apprentice")).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    lease = sqlite3.connect(state_dir / ".apprentice-worker.sqlite3", timeout=0)
    try:
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            raise RuntimeError("APPRENTICE_STATE_DIR is already in use or unavailable") from error
        app.state.state_dir = state_dir
        app.state.lock = asyncio.Lock()
        app.state.orchestrator = ApprenticeOrchestrator(state_dir=state_dir)
        yield
    finally:
        lease.close()
        app.state.orchestrator = None


app = FastAPI(title="Apprentice", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def access(request: Request, authorization: Annotated[str | None, Header()] = None):
    if request.app.state.orchestrator is None:
        raise HTTPException(503, "Apprentice is unavailable. Configure an operator key.")
    key = request.app.state.api_key
    if key and not hmac.compare_digest((authorization or "").encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "Apprentice operator key required.", headers={"WWW-Authenticate": "Bearer"})
    async with request.app.state.lock:
        if request.app.state.orchestrator is None:
            raise HTTPException(503, "Apprentice is unavailable. Check storage and restart.")
        yield


api = APIRouter(prefix="/api", dependencies=[Depends(access)])
TaskType = Literal["refund", "warranty", "billing_invoice", "fraud_dispute"]


def _load_plain_baseline() -> dict[str, Any] | None:
    p = _PKG_ROOT / "artifacts" / "baseline_weeks_1_3.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


class WatchRequest(BaseModel):
    ceo_rule_text: str = Field("Refunds above ₹5,000 go to finance unless the customer is a partner", min_length=1, max_length=2000)


class AnswerQuestionRequest(BaseModel):
    question_id: str = Field(min_length=1, max_length=100)
    human_answer: str = Field(min_length=1, max_length=2000)
    action: str | None = Field(None, max_length=80)
    queue: str | None = Field(None, max_length=80)


class NightCycleRequest(BaseModel):
    max_cases: int = Field(80, ge=1, le=120)
    max_new_skills: int = Field(5, ge=0, le=10)
    weak_task_types: list[TaskType] | None = Field(None, max_length=4)


class LiveCaseRequest(BaseModel):
    task_type: TaskType = "refund"
    customer_name: str = Field("Asha Nair", max_length=160)
    customer_tier: Literal["standard", "vip"] = "standard"
    is_partner: bool = False
    order_id: str | None = Field("ORD-LIVE-777", max_length=100)
    amount_inr: float = Field(8500.0, ge=0, allow_inf_nan=False)
    days_since_delivery: int = Field(6, ge=0)
    chargeback_open: bool = False
    has_photo_proof: bool = True
    gst_change_requested: bool = False
    ticket_text: str = Field("Customer requesting ₹8,500 refund on order ORD-LIVE-777 delivered 6 days ago.", max_length=8000)


class RewindRequest(BaseModel):
    original_case: LiveCaseRequest
    fact_overrides: dict[str, Any]


@app.get("/")
async def index():
    return FileResponse(_STATIC_DIR / "index.html")


def _dashboard(request: Request) -> dict[str, Any]:
    state = request.app.state.orchestrator.get_dashboard_state()
    baseline = _load_plain_baseline()
    state["plain_baseline_report"] = baseline.get("baseline_exam_report") if baseline else None
    state["dataset_info"] = {"total_cases": 200, "practice_count": 140, "sealed_exam_count": 60}
    state["demo_reset_enabled"] = request.app.state.demo
    return state


def _updated(request: Request, result: dict[str, Any]) -> dict[str, Any]:
    try:
        request.app.state.orchestrator.save_learning_state()
    except OSError as error:
        request.app.state.orchestrator = None
        raise HTTPException(503, "Apprentice could not save its state. Check storage and restart.") from error
    return {**result, "state": _dashboard(request)}


@api.get("/state")
def get_state(request: Request) -> dict[str, Any]:
    return _dashboard(request)


@api.post("/reset")
def reset_session(request: Request) -> dict[str, Any]:
    if not request.app.state.demo:
        raise HTTPException(403, "Reset is available only in demo mode.")
    demo_session = request.app.state.state_dir / "demo-sessions" / uuid4().hex
    request.app.state.orchestrator = ApprenticeOrchestrator(state_dir=demo_session)
    return _updated(request, {"status": "reset"})


@api.post("/watch")
def api_watch(req: WatchRequest, request: Request) -> dict[str, Any]:
    res = request.app.state.orchestrator.watch_ceo_demo(ceo_rule_text=req.ceo_rule_text)
    return _updated(request, res)


@api.post("/try-hard")
def api_try_hard(request: Request) -> dict[str, Any]:
    res = request.app.state.orchestrator.try_harder_case_and_ask()
    return _updated(request, res)


@api.post("/answer-question")
def api_answer_question(req: AnswerQuestionRequest, request: Request) -> dict[str, Any]:
    try:
        res = request.app.state.orchestrator.answer_human_question(
            question_id=req.question_id,
            human_answer=req.human_answer,
            action=req.action,
            queue=req.queue,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail="Question not found.") from e
    return _updated(request, res)


@api.post("/night-cycle")
def api_night_cycle(req: NightCycleRequest, request: Request) -> dict[str, Any]:
    res = request.app.state.orchestrator.run_night_cycle(
        max_cases=req.max_cases,
        max_new_skills=req.max_new_skills,
        weak_task_types=req.weak_task_types,
    )
    return _updated(request, res)


@api.post("/exam/sit")
def api_sit_exam(request: Request) -> dict[str, Any]:
    res = request.app.state.orchestrator.sit_sealed_exam()
    res["exam_report"].pop("sample_failures", None)
    return _updated(request, res)


@api.post("/live-case")
def api_live_case(req: LiveCaseRequest, request: Request) -> dict[str, Any]:
    case = {
        "case_id": f"LIVE_{uuid4().hex}",
        **req.model_dump(),
    }
    res = request.app.state.orchestrator.solve_ticket_case(case)
    return _updated(request, {"case": case, "decision": res})


@api.post("/rewind")
def api_rewind(req: RewindRequest, request: Request) -> dict[str, Any]:
    if req.fact_overrides.keys() - LiveCaseRequest.model_fields.keys():
        raise HTTPException(422, "Unknown case field in fact overrides.")
    original = req.original_case.model_dump()
    try:
        changed = LiveCaseRequest.model_validate({**original, **req.fact_overrides}).model_dump()
    except ValidationError as error:
        raise HTTPException(422, "Invalid case fact overrides.") from error
    overrides = {key: changed[key] for key in req.fact_overrides}
    return request.app.state.orchestrator.deliberation.rewind_and_replay(original, overrides)


@api.post("/audit-slip")
def api_audit_slip(request: Request, task_type: TaskType = "refund", passed: bool = False) -> dict[str, Any]:
    orchestrator = request.app.state.orchestrator
    res = orchestrator.autonomy.record_live_audit(task_type, passed, audit_ledger=orchestrator.audit_ledger)
    return _updated(request, res)


app.include_router(api)
