"""Parsers da entrada de texto: linhas de pedido e lista de caçambas.

Linha de pedido:  "<endereço> ; <tipos>"  (ou separado por TAB, colado de planilha)
  tipos: "M", "2M+P", "2M P", "P,G" — contagem opcional + nome do tipo.
Caçambas:  "40, 40, 60"  ou  "João 40; Ana 60"  ou uma por linha.
"""

import re

from pydantic import BaseModel

from app.models import Courier

_TOKEN = re.compile(r"^(\d*)\s*([A-Za-zÀ-ÿ]+)$")
_COURIER = re.compile(r"^(.*?)\s*(\d+(?:[.,]\d+)?)\s*(?:l|L|litros?)?$")


class OrderLine(BaseModel):
    address: str
    order: str = ""
    volume_l: float = 0
    error: str | None = None


def parse_order_types(spec: str) -> dict[str, float]:
    """'P=1,M=2,G=5' → {'P': 1.0, 'M': 2.0, 'G': 5.0}"""
    types = {}
    for part in re.split(r"[,;]", spec):
        if not part.strip():
            continue
        name, _, vol = part.partition("=")
        types[name.strip().upper()] = float(vol.strip().replace(",", "."))
    return types


def parse_order_spec(spec: str, types: dict[str, float]) -> float:
    """'2M+P' → volume em litros. ValueError se o tipo não existir."""
    total = 0.0
    spec = re.sub(r"(\d)\s+(?=[A-Za-zÀ-ÿ])", r"\1", spec.strip())  # "2 M" → "2M"
    tokens = [t for t in re.split(r"[+,\s]+", spec) if t]
    if not tokens:
        raise ValueError("tipo de pedido vazio")
    for tok in tokens:
        m = _TOKEN.match(tok)
        if not m:
            raise ValueError(f"tipo inválido: {tok!r}")
        count = int(m.group(1) or 1)
        name = m.group(2).upper()
        if name not in types:
            raise ValueError(f"tipo desconhecido: {name!r} (válidos: {', '.join(types)})")
        total += count * types[name]
    return total


def parse_order_line(line: str, types: dict[str, float]) -> OrderLine:
    line = line.strip()
    if "\t" in line:
        address, _, spec = line.rpartition("\t")
    elif ";" in line:
        address, _, spec = line.rpartition(";")
    else:
        return OrderLine(address=line, error="sem tipo de pedido (use '; P', '; M' ou '; G')")
    address, spec = address.strip(), spec.strip()
    try:
        return OrderLine(address=address, order=spec.upper(), volume_l=parse_order_spec(spec, types))
    except ValueError as e:
        return OrderLine(address=address, order=spec, error=str(e))


def parse_couriers(spec: str) -> list[Courier]:
    """'40, 40, 60' ou 'João 40; Ana 60' → lista de Courier."""
    couriers = []
    for i, part in enumerate(p.strip() for p in re.split(r"[,;\n]", spec)):
        if not part:
            continue
        m = _COURIER.match(part)
        if not m:
            raise ValueError(f"caçamba inválida: {part!r} (ex.: '40' ou 'João 40')")
        name = m.group(1).strip() or f"Entregador {len(couriers) + 1}"
        couriers.append(Courier(name=name, capacity_l=float(m.group(2).replace(",", "."))))
    if not couriers:
        raise ValueError("informe ao menos uma caçamba (ex.: '40, 40, 60')")
    return couriers
