"""Cadastros persistidos em JSON local (data/): entregadores e embalagens."""

import json
import re
import threading
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models import Courier


class CourierRecord(BaseModel):
    id: str = ""
    name: str = Field(min_length=1, max_length=80)
    plate: str = Field(default="", max_length=10)
    capacity_l: float = Field(default=40, gt=0, le=10_000)
    slack: float = Field(default=0.85, gt=0, le=1)  # uso da caçamba
    kind: Literal["fixo", "extra"] = "fixo"
    whatsapp: str = ""  # só dígitos com DDI, ex.: 5521999998888 (opcional)

    @field_validator("name", "plate")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("plate")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @field_validator("whatsapp")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_whatsapp(v)

    def to_courier(self) -> Courier:
        return Courier(
            id=self.id,
            name=self.name,
            plate=self.plate,
            capacity_l=self.capacity_l,
            slack=self.slack,
            whatsapp=self.whatsapp,
        )


def normalize_whatsapp(raw: str) -> str:
    """'(21) 99999-8888' → '5521999998888'. Sem DDI, assume Brasil (55). Vazio = sem WhatsApp."""
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    digits = digits.lstrip("0")  # "021 9…" (prefixo de operadora/zero) → "21 9…"
    if len(digits) in (10, 11):  # DDD + número
        digits = "55" + digits
    if not 12 <= len(digits) <= 15:
        raise ValueError("WhatsApp inválido: use DDD + número, ex.: (21) 99999-8888")
    return digits


class PackageType(BaseModel):
    code: str = Field(min_length=1, max_length=5, pattern=r"^[A-Za-zÀ-ÿ]+$")  # sigla: P, M, G…
    volume_l: float = Field(gt=0, le=10_000)

    @field_validator("code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class _JsonFile:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


class CourierStore(_JsonFile):
    def all(self) -> list[CourierRecord]:
        rows = [CourierRecord.model_validate(r) for r in self.read()]
        return sorted(rows, key=lambda c: (c.kind != "fixo", c.name.lower()))

    def get_many(self, ids: list[str]) -> list[CourierRecord]:
        by_id = {c.id: c for c in self.all()}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise KeyError(f"entregador(es) não cadastrado(s): {', '.join(missing)}")
        return [by_id[i] for i in ids]

    def save(self, rec: CourierRecord) -> CourierRecord:
        with self._lock:
            rows = self.all()
            if not rec.id:
                rec = rec.model_copy(update={"id": uuid.uuid4().hex[:8]})
            rows = [r for r in rows if r.id != rec.id] + [rec]
            self.write([r.model_dump() for r in rows])
        return rec

    def delete(self, courier_id: str) -> bool:
        with self._lock:
            rows = self.all()
            kept = [r for r in rows if r.id != courier_id]
            self.write([r.model_dump() for r in kept])
        return len(kept) != len(rows)


class PackageStore(_JsonFile):
    def __init__(self, path: Path, seed: dict[str, float] | None = None):
        super().__init__(path)
        if seed and not self.path.exists():
            self.write([PackageType(code=k, volume_l=v).model_dump() for k, v in seed.items()])

    def all(self) -> list[PackageType]:
        rows = [PackageType.model_validate(r) for r in self.read()]
        return sorted(rows, key=lambda p: p.volume_l)

    def types(self) -> dict[str, float]:
        return {p.code: p.volume_l for p in self.all()}

    def save(self, pkg: PackageType) -> PackageType:
        with self._lock:
            rows = [p for p in self.all() if p.code != pkg.code] + [pkg]
            self.write([p.model_dump() for p in rows])
        return pkg

    def delete(self, code: str) -> bool:
        code = code.strip().upper()
        with self._lock:
            rows = self.all()
            kept = [p for p in rows if p.code != code]
            self.write([p.model_dump() for p in kept])
        return len(kept) != len(rows)
