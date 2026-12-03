"""Parser das linhas de entrega.

Formato:  "<nº do pedido> ; <endereço> ; <sigla da embalagem>"
  - separador ";" ou TAB (colado de planilha);
  - sigla: "M", "2M+P", "2M P", "P,G" — contagem opcional + sigla cadastrada.
"""

import re

from pydantic import BaseModel

_TOKEN = re.compile(r"^(\d*)\s*([A-Za-zÀ-ÿ]+)$")
FORMAT_HINT = "use: pedido ; endereço ; embalagem"


class OrderLine(BaseModel):
    order_id: str = ""
    address: str
    package: str = ""
    volume_l: float = 0
    error: str | None = None


def parse_order_types(spec: str) -> dict[str, float]:
    """'P=1,M=2,G=5' → {'P': 1.0, 'M': 2.0, 'G': 5.0}  (semente do cadastro de embalagens)"""
    types = {}
    for part in re.split(r"[,;]", spec):
        if not part.strip():
            continue
        name, _, vol = part.partition("=")
        types[name.strip().upper()] = float(vol.strip().replace(",", "."))
    return types


def parse_package_spec(spec: str, types: dict[str, float]) -> float:
    """'2M+P' → volume em litros. ValueError se a sigla não existir."""
    total = 0.0
    spec = re.sub(r"(\d)\s+(?=[A-Za-zÀ-ÿ])", r"\1", spec.strip())  # "2 M" → "2M"
    tokens = [t for t in re.split(r"[+,\s]+", spec) if t]
    if not tokens:
        raise ValueError("embalagem vazia")
    for tok in tokens:
        m = _TOKEN.match(tok)
        if not m:
            raise ValueError(f"embalagem inválida: {tok!r}")
        count = int(m.group(1) or 1)
        name = m.group(2).upper()
        if name not in types:
            raise ValueError(f"embalagem não cadastrada: {name!r} (cadastradas: {', '.join(types) or 'nenhuma'})")
        total += count * types[name]
    return total


def parse_order_line(line: str, types: dict[str, float]) -> OrderLine:
    line = line.strip()
    parts = [p.strip() for p in (line.split("\t") if "\t" in line else line.split(";"))]
    if len(parts) != 3:
        return OrderLine(address=line, error=f"esperado 3 campos, veio {len(parts)} ({FORMAT_HINT})")
    order_id, address, package = parts
    if not address:
        return OrderLine(order_id=order_id, address=line, error="endereço vazio")
    try:
        volume = parse_package_spec(package, types)
    except ValueError as e:
        return OrderLine(order_id=order_id, address=address, package=package, error=str(e))
    return OrderLine(order_id=order_id, address=address, package=package.upper(), volume_l=volume)
