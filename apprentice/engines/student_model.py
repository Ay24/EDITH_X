"""Engine 8 — Student Model (LoRA Fine-Tuning Dataset Exporter + Local Routine Routing)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apprentice.edith_bridge import resolve_local_llm_endpoint


_TEACHER_LICENSE_NOTICE = (
    "Distillation & License Compliance Check: Before fine-tuning a local student model on outputs "
    "from an upstream teacher LLM, verify the teacher model's license terms permit synthetic training data "
    "generation (e.g., Llama Community License vs proprietary SaaS API ToS)."
)


class StudentModelEngine:
    """Exports verified trajectories for LoRA fine-tuning & routes routine skills locally."""

    def __init__(self, artifacts_dir: Path | str | None = None) -> None:
        pkg_root = Path(__file__).resolve().parents[1]
        self._dir = Path(artifacts_dir) if artifacts_dir else pkg_root / "artifacts"
        self._dir.mkdir(parents=True, exist_ok=True)
        cfg = resolve_local_llm_endpoint()
        self.local_student_model = "qwen/qwen3-1.7b"
        self.teacher_model = cfg["model"]
        self.routine_calls_handled = 0
        self.escalated_to_teacher = 0

    def export_lora_dataset(self, verified_examples: list[dict[str, Any]]) -> dict[str, Any]:
        """Export verified skill trajectories into ChatML JSONL + reproducible PEFT LoRA script."""
        jsonl_path = self._dir / "student_lora_train.jsonl"
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for ex in verified_examples:
                record = {
                    "messages": [
                        {"role": "system", "content": "KaveriCart Student Triage Model — output exact action and queue JSON."},
                        {
                            "role": "user",
                            "content": (
                                f"type={ex['task_type']} | tier={ex.get('customer_tier')} | partner={ex.get('is_partner')} | "
                                f"amt={ex.get('amount_inr')} | days={ex.get('days_since_delivery')} | "
                                f"cb={ex.get('chargeback_open')} | ticket={ex.get('ticket_text')}"
                            ),
                        },
                        {
                            "role": "assistant",
                            "content": json.dumps({
                                "action": ex["expected_action"],
                                "queue": ex["expected_queue"],
                                "skill_id": ex.get("skill_id", "verified_skill"),
                            }),
                        },
                    ]
                }
                f.write(json.dumps(record, ensure_ascii=True) + "\n")

        train_script_path = self._dir / "train_student_lora.py"
        train_script_path.write_text(
            '"""Reproducible LoRA Fine-Tuning Recipe (PEFT / TRL SFTTrainer)."""\n'
            f"# { _TEACHER_LICENSE_NOTICE }\n"
            'from pathlib import Path\n'
            'MODEL_ID = "Qwen/Qwen3-1.7B"\n'
            f'DATASET_PATH = Path({str(jsonl_path)!r})\n'
            'LORA_CONFIG = {"r": 16, "lora_alpha": 32, "target_modules": ["q_proj", "v_proj"], "lora_dropout": 0.05}\n'
            'print(f"Ready to LoRA fine-tune {MODEL_ID} on {DATASET_PATH} (pip install peft trl datasets transformers)")\n',
            encoding="utf-8",
        )
        return {
            "lora_dataset_path": str(jsonl_path),
            "lora_train_script": str(train_script_path),
            "verified_examples_exported": len(verified_examples),
            "target_student_model": self.local_student_model,
            "license_notice": _TEACHER_LICENSE_NOTICE,
        }

    def get_stats(self) -> dict[str, Any]:
        total = max(1, self.routine_calls_handled + self.escalated_to_teacher)
        return {
            "student_model": self.local_student_model,
            "teacher_model": self.teacher_model,
            "routine_local_count": self.routine_calls_handled,
            "teacher_escalated_count": self.escalated_to_teacher,
            "routine_offload_pct": round((self.routine_calls_handled / total) * 100.0, 1) if (self.routine_calls_handled + self.escalated_to_teacher) else 0.0,
            "license_notice": _TEACHER_LICENSE_NOTICE,
        }

    def record_routing(self, *, used_student_tier: bool) -> dict[str, Any]:
        if used_student_tier:
            self.routine_calls_handled += 1
        else:
            self.escalated_to_teacher += 1
        return self.get_stats()
