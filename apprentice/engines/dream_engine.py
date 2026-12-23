"""Engine 3 — Dream Engine (Budget-Capped Practice Generation & Resumable Night Cycles).

Generates realistic what-if counterfactuals from practice_pool.jsonl (NEVER touches
the sealed exam!), targets weak failure clusters identified by the Coach, prevents
synthetic drift by mixing real cases into every batch, and checkpoints progress.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import random
import time
from typing import Any
from apprentice.engines.persistence import replace_text


@dataclass
class NightBudget:
    max_cases: int = 120
    max_seconds: float = 30.0
    real_mix_ratio: float = 0.35


class DreamEngine:
    """Recombines real practice tickets with counterfactual perturbations focused on weak spots."""

    def __init__(self, checkpoint_path: Path | str | None = None, seed: int = 101) -> None:
        self._checkpoint_path = Path(checkpoint_path) if checkpoint_path else None
        self._rng = random.Random(seed)
        self.total_dreamed = int(self.load_checkpoint()["total_dreamed"])

    def generate_dream_batch(
        self,
        *,
        practice_rows: list[dict[str, Any]],
        weak_task_types: list[str] | None = None,
        budget: NightBudget | None = None,
        resume_from_index: int = 0,
    ) -> list[dict[str, Any]]:
        """Generate a budget-capped mix of real practice cases and counterfactual what-ifs."""
        b = budget or NightBudget()
        if not practice_rows:
            return []

        weak_set = set(weak_task_types or [])
        real_pool = [r for r in practice_rows if not weak_set or r.get("task_type") in weak_set] or practice_rows

        batch: list[dict[str, Any]] = []
        t0 = time.perf_counter()

        # Start from resume offset cleanly
        cursor = resume_from_index
        while len(batch) < b.max_cases and (time.perf_counter() - t0) < b.max_seconds:
            base = dict(real_pool[cursor % len(real_pool)])
            cursor += 1
            self.total_dreamed += 1

            # Mix real cases (~35%) to prevent synthetic distribution drift
            if self._rng.random() < b.real_mix_ratio:
                base["dream_origin"] = "real_practice_replay"
                batch.append(base)
                continue

            # Otherwise apply targeted "what-if" counterfactual perturbation
            mutated = dict(base)
            # Clear ground-truth labels on counterfactual mutations so World Model / Examiner must evaluate!
            mutated.pop("expected_action", None)
            mutated.pop("expected_queue", None)
            mutated.pop("matched_rule_id", None)
            mutated.pop("rationale", None)

            mutation_kind = self._rng.choice([
                "flip_partner",
                "boundary_5000",
                "boundary_25000",
                "inject_chargeback",
                "drop_order_id",
                "angry_hinglish",
                "window_edge_30d",
                "vip_toggle",
                "drop_photo_proof",
            ])
            mutated["case_id"] = f"DREAM_{self.total_dreamed:05d}"
            mutated["dream_origin"] = f"counterfactual:{mutation_kind}"

            if mutation_kind == "flip_partner":
                mutated["is_partner"] = not bool(mutated["is_partner"])
                mutated["ticket_text"] = ("[Partner B2B Account] " if mutated["is_partner"] else "") + mutated["ticket_text"]
            elif mutation_kind == "boundary_5000" and mutated["task_type"] == "refund":
                mutated["amount_inr"] = float(self._rng.choice([4999, 5000, 5001, 5250]))
                mutated["ticket_text"] = f"Update: refund amount is ₹{int(mutated['amount_inr'])}. " + mutated["ticket_text"]
            elif mutation_kind == "boundary_25000" and mutated["task_type"] == "refund":
                mutated["is_partner"] = True
                mutated["amount_inr"] = float(self._rng.choice([24999, 25000, 25001, 28500]))
                mutated["ticket_text"] = f"Partner refund ₹{int(mutated['amount_inr'])} requested. " + mutated["ticket_text"]
            elif mutation_kind == "inject_chargeback":
                mutated["chargeback_open"] = True
                mutated["ticket_text"] = "BANK DISPUTE OPENED! " + mutated["ticket_text"]
            elif mutation_kind == "drop_order_id" and mutated["task_type"] in ("refund", "warranty"):
                mutated["order_id"] = None
                mutated["ticket_text"] = "Lost my order number completely. " + mutated["ticket_text"]
            elif mutation_kind == "angry_hinglish":
                mutated["ticket_text"] = "JALDI KARO BHAI! " + mutated["ticket_text"]
            elif mutation_kind == "window_edge_30d" and mutated["task_type"] == "refund":
                mutated["days_since_delivery"] = int(self._rng.choice([14, 15, 30, 31]))
            elif mutation_kind == "vip_toggle":
                mutated["customer_tier"] = "vip" if mutated["customer_tier"] == "standard" else "standard"
            elif mutation_kind == "drop_photo_proof" and mutated["task_type"] == "warranty":
                mutated["has_photo_proof"] = False

            batch.append(mutated)

        self.save_checkpoint(next_cursor=cursor, total_dreamed=self.total_dreamed)
        return batch

    def save_checkpoint(self, *, next_cursor: int, total_dreamed: int, extra: dict[str, Any] | None = None) -> None:
        if not self._checkpoint_path:
            return
        self._checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "next_cursor": next_cursor,
            "total_dreamed": total_dreamed,
            "saved_at": time.time(),
            **(extra or {}),
        }
        replace_text(self._checkpoint_path, json.dumps(payload, indent=2))

    def load_checkpoint(self) -> dict[str, Any]:
        if not self._checkpoint_path or not self._checkpoint_path.exists():
            return {"next_cursor": 0, "total_dreamed": 0}
        return json.loads(self._checkpoint_path.read_text(encoding="utf-8"))
