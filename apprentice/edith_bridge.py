"""Minimal bridge reusing only required components from sibling EDITH-X.

Per the APPRENTICE architecture spec, we reuse ONLY:
- AuditLedger (tamper-evident SHA-256 event log for exam & baseline runs)
- Local model host / model selection convention
Everything else (planner, memory, knowledge, policy firewall, reflection) stays out.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys


def _ensure_edith_x_on_path() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    for candidate in (repo_root, repo_root / "edith-x"):
        if (candidate / "edith_x" / "__init__.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            return


def create_audit_ledger(ledger_path: Path | str):
    """Instantiate EDITH-X's tamper-evident SHA-256 AuditLedger without booting EDITH's container."""
    _ensure_edith_x_on_path()
    from edith_x.modules.identity.audit_ledger import AuditLedger

    return AuditLedger(ledger_file=ledger_path)


def resolve_local_llm_endpoint() -> dict[str, str]:
    """Resolve OpenAI-compatible local inference endpoint (LM Studio / Ollama)."""
    base = (os.getenv("APPRENTICE_LLM_BASE_URL") or os.getenv("LOCAL_LLM_HOST") or "http://127.0.0.1:1234/v1").rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    model = (
        os.getenv("APPRENTICE_BASELINE_MODEL")
        or os.getenv("LOCAL_DEFAULT_MODEL")
        or os.getenv("DEFAULT_LOCAL_MODEL")
        or "llama-3.2-3b-instruct"
    )
    api_key = os.getenv("APPRENTICE_LLM_API_KEY") or "lm-studio"
    return {"base_url": base, "model": model, "api_key": api_key}
