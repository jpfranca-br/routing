"""Contador de shipments enviados à Route Optimization API (custo).

Cada chamada vira uma linha em data/usage.jsonl. A API cobra por shipment em chamadas com
mais de um veículo e fora do modo VALIDATE_ONLY ("billable").
"""

import json
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


class UsageCapExceeded(RuntimeError):
    pass


class UsageLog:
    def __init__(self, path: Path, tz: str = "America/Sao_Paulo", monthly_cap: int = 1000):
        self.path = Path(path)
        self.tz = ZoneInfo(tz)
        self.monthly_cap = monthly_cap
        self._lock = threading.Lock()

    @staticmethod
    def is_billable(mode: str, vehicles: int) -> bool:
        return mode != "VALIDATE_ONLY" and vehicles > 1

    def _entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def summary(self, now: datetime | None = None) -> dict:
        now = (now or datetime.now(self.tz)).astimezone(self.tz)
        today, month = now.date().isoformat(), now.strftime("%Y-%m")
        s = {"today_shipments": 0, "today_billable": 0, "month_billable": 0, "month_calls": 0}
        for e in self._entries():
            billable = e["shipments"] if e["billable"] else 0
            if e["ts"][:10] == today:
                s["today_shipments"] += e["shipments"]
                s["today_billable"] += billable
            if e["ts"][:7] == month:
                s["month_billable"] += billable
                s["month_calls"] += 1
        s["monthly_cap"] = self.monthly_cap
        s["month_remaining"] = max(0, self.monthly_cap - s["month_billable"])
        return s

    def check(self, mode: str, shipments: int, vehicles: int) -> None:
        """Recusa a chamada se ela estourar o teto mensal de shipments cobráveis."""
        if not self.is_billable(mode, vehicles):
            return
        used = self.summary()["month_billable"]
        if used + shipments > self.monthly_cap:
            raise UsageCapExceeded(
                f"Chamada recusada: {shipments} shipments + {used} já usados no mês passam do teto "
                f"MONTHLY_SHIPMENT_CAP={self.monthly_cap}. Aumente o teto no .env se quiser pagar."
            )

    def record(self, mode: str, shipments: int, vehicles: int, label: str = "") -> dict:
        entry = {
            "ts": datetime.now(self.tz).isoformat(timespec="seconds"),
            "mode": mode,
            "shipments": shipments,
            "vehicles": vehicles,
            "billable": self.is_billable(mode, vehicles),
            "label": label,
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry
