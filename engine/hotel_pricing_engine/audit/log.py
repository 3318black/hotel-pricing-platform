"""
Journal d'audit append-only.
Principe du TFM : "nunca borramos nada" -- toute exclusion de donnee est tracee,
jamais silencieusement supprimee. Ici simule en JSONL local ; en production
ce module ecrit dans une table Postgres append-only equivalente.
"""
from __future__ import annotations
import json
import time
from pathlib import Path


class AuditLog:
    def __init__(self, path: str = "audit_log.jsonl"):
        self.path = Path(path)

    def record(self, action: str, reason: str, row_ref, extra: dict | None = None):
        entry = {
            "ts": time.time(),
            "action": action,       # ej. "exclude_row", "retrain_model", "price_override"
            "reason": reason,
            "row_ref": row_ref,
            "extra": extra or {},
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_all(self):
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as f:
            return [json.loads(line) for line in f]
