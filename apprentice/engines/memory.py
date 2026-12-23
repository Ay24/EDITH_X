"""Three Memories Store: Episodic (what happened), Semantic (what is true), Procedural (how to act).

Every entry retains its provenance (`source`), timestamp, and active status (`Curator` can
merge, update, or retire entries without deleting historical records).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import time
from typing import Any, Literal
import uuid
from apprentice.engines.persistence import replace_text


MemoryKind = Literal["episodic", "semantic", "procedural"]


@dataclass
class MemoryEntry:
    entry_id: str
    kind: MemoryKind
    key: str
    content: Any
    source: str  # e.g., "ceo_demo", "human_qa", "dream_verified", "world_model_check"
    confidence: float = 1.0
    active: bool = True
    superseded_by: str | None = None
    created_at: float = field(default_factory=time.time)


class ThreeMemoryStore:
    """Persistent provenance-tracked store for Episodic, Semantic, and Procedural memories."""

    def __init__(self, store_path: Path | str | None = None) -> None:
        self._path = Path(store_path) if store_path else None
        self._entries: dict[str, MemoryEntry] = {}
        if self._path and self._path.exists():
            self._load()

    def _load(self) -> None:
        if not self._path:
            return
        with open(self._path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    d = json.loads(line)
                    e = MemoryEntry(**d)
                    self._entries[e.entry_id] = e

    def _flush(self) -> None:
        if not self._path:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lines = (json.dumps(asdict(entry), ensure_ascii=True) + "\n" for entry in self._entries.values())
        replace_text(self._path, "".join(lines))

    def add(
        self,
        *,
        kind: MemoryKind,
        key: str,
        content: Any,
        source: str,
        confidence: float = 1.0,
    ) -> MemoryEntry:
        entry = MemoryEntry(
            entry_id=f"mem_{kind[:3]}_{uuid.uuid4().hex[:8]}",
            kind=kind,
            key=key,
            content=content,
            source=source,
            confidence=confidence,
        )
        self._entries[entry.entry_id] = entry
        self._flush()
        return entry

    def curate_supersede(self, old_entry_id: str, new_content: Any, source: str, confidence: float = 1.0) -> MemoryEntry | None:
        """Curator role: retire outdated memory and link successor WITHOUT deleting history."""
        old = self._entries.get(old_entry_id)
        if not old:
            return None
        new_entry = MemoryEntry(
            entry_id=f"mem_{old.kind[:3]}_{uuid.uuid4().hex[:8]}",
            kind=old.kind,
            key=old.key,
            content=new_content,
            source=source,
            confidence=confidence,
        )
        old.active = False
        old.superseded_by = new_entry.entry_id
        self._entries[new_entry.entry_id] = new_entry
        self._flush()
        return new_entry

    def query(self, *, kind: MemoryKind | None = None, active_only: bool = True, limit: int = 100) -> list[MemoryEntry]:
        out = [
            e for e in self._entries.values()
            if (kind is None or e.kind == kind) and (not active_only or e.active)
        ]
        return out[-limit:]

    def summary_counts(self) -> dict[str, int]:
        active = [e for e in self._entries.values() if e.active]
        return {
            "episodic_active": sum(1 for e in active if e.kind == "episodic"),
            "semantic_active": sum(1 for e in active if e.kind == "semantic"),
            "procedural_active": sum(1 for e in active if e.kind == "procedural"),
            "retired_history_preserved": sum(1 for e in self._entries.values() if not e.active),
        }
