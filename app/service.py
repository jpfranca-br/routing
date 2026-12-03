"""Orquestra: lê pedidos → geocodifica → monta Problem → otimiza → adiciona links."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.config import Settings
from app.geocoding import Geocoder
from app.links import maps_links, travel_mode_for_links
from app.models import Courier, Problem, Solution, Stop
from app.optimizer.base import Optimizer
from app.orders import parse_couriers, parse_order_line, parse_order_types


class PlanRequest(BaseModel):
    # cada linha: "endereço ; tipos"  (ex.: "Rua X, 10 ; 2M+P")
    addresses: list[str]
    deadline_minutes: int = Field(gt=0, le=24 * 60)
    # caçambas em litros: "40, 40, 60" ou "João 40, Ana 60"; um inteiro = N entregadores sem limite
    couriers: str | int
    departure: datetime  # sem fuso = horário local (TIMEZONE)
    store_address: str | None = None
    reserve_couriers: int | None = Field(default=None, ge=0, le=100)
    service_minutes: float | None = Field(default=None, ge=0, le=60)
    capacity_slack: float | None = Field(default=None, gt=0, le=1)


class AddressIssue(BaseModel):
    address: str
    formatted_address: str | None = None
    error: str | None = None


class PlanResponse(BaseModel):
    depot: Stop
    departure: datetime
    deadline: datetime
    capacity_slack: float
    reserve_capacity_l: float | None
    solution: Solution
    stops: list[Stop] = []  # todos os pontos geocodificados (útil no modo VALIDATE_ONLY)
    not_found: list[str] = []
    bad_lines: list[AddressIssue] = []  # linhas com tipo de pedido ausente/inválido
    imprecise: list[AddressIssue] = []


class Planner:
    def __init__(self, settings: Settings, geocoder: Geocoder, optimizer: Optimizer):
        self.settings = settings
        self.geocoder = geocoder
        self.optimizer = optimizer

    def _couriers(self, spec: str | int) -> list[Courier]:
        if isinstance(spec, int):  # JSON numérico = N entregadores sem caçamba definida
            if spec < 1:
                raise ValueError("Informe ao menos um entregador.")
            return [Courier(name=f"Entregador {i + 1}") for i in range(spec)]
        # texto é sempre lista de caçambas: "40" = 1 entregador com 40 L
        return parse_couriers(spec)

    def plan(self, req: PlanRequest) -> PlanResponse:
        s = self.settings
        tz = ZoneInfo(s.timezone)
        departure = req.departure if req.departure.tzinfo else req.departure.replace(tzinfo=tz)
        couriers = self._couriers(req.couriers)
        types = parse_order_types(s.order_types)
        slack = req.capacity_slack if req.capacity_slack is not None else s.capacity_slack

        store_address = (req.store_address or s.store_address).strip()
        if not store_address:
            raise ValueError("Informe o endereço da loja (ou STORE_ADDRESS no .env).")
        store = self.geocoder.geocode(store_address)
        if store is None:
            raise ValueError(f"Endereço da loja não encontrado: {store_address}")
        depot = Stop(id="loja", address=store.formatted_address, location=store.location)

        lines = [parse_order_line(a, types) for a in req.addresses if a.strip()]
        if not lines:
            raise ValueError("Nenhum endereço de entrega informado.")
        bad_lines = [AddressIssue(address=ln.address, error=ln.error) for ln in lines if ln.error]
        lines = [(i, ln) for i, ln in enumerate(lines) if not ln.error]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda x: self.geocoder.geocode(x[1].address), lines))

        stops, not_found, imprecise = [], [], []
        for (i, ln), g in zip(lines, results):
            if g is None:
                not_found.append(ln.address)
                continue
            if g.is_imprecise:
                imprecise.append(AddressIssue(address=ln.address, formatted_address=g.formatted_address))
            # mantém o texto digitado (é o que o entregador reconhece) e o ponto geocodificado
            stops.append(
                Stop(id=f"e{i + 1}", address=ln.address, location=g.location, order=ln.order, volume_l=ln.volume_l)
            )
        if not stops:
            raise ValueError("Nenhuma entrega válida para roteirizar.")

        reserves = req.reserve_couriers
        if reserves is None:
            reserves = s.reserve_couriers if s.reserve_couriers is not None else len(couriers)
        caps = [c.capacity_l for c in couriers if c.capacity_l is not None]
        reserve_capacity = s.reserve_capacity_l if s.reserve_capacity_l is not None else (max(caps) if caps else None)

        problem = Problem(
            depot=depot,
            stops=stops,
            departure=departure,
            deadline_minutes=req.deadline_minutes,
            couriers=couriers,
            reserve_couriers=reserves,
            reserve_capacity_l=reserve_capacity,
            capacity_slack=slack,
            service_minutes=req.service_minutes if req.service_minutes is not None else s.service_minutes,
            return_to_depot=s.return_to_store,
            travel_mode=s.travel_mode,
            travel_duration_multiple=s.travel_duration_multiple,
        )
        solution = self.optimizer.optimize(problem)

        link_mode = travel_mode_for_links(s.travel_mode)
        for route in solution.routes:
            points = [rs.stop.location for rs in route.stops]
            if s.return_to_store:
                points.append(depot.location)
            route.maps_links = maps_links(
                depot.location, points, max_waypoints=s.maps_link_max_waypoints, travel_mode=link_mode
            )

        return PlanResponse(
            depot=depot,
            departure=departure,
            deadline=departure + timedelta(minutes=req.deadline_minutes),
            capacity_slack=slack,
            reserve_capacity_l=reserve_capacity,
            solution=solution,
            stops=stops,
            not_found=not_found,
            bad_lines=bad_lines,
            imprecise=imprecise,
        )
