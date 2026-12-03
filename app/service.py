"""Orquestra: geocodifica → monta Problem → otimiza → adiciona links."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.config import Settings
from app.geocoding import Geocoder
from app.links import maps_links, travel_mode_for_links
from app.models import Problem, Solution, Stop
from app.optimizer.base import Optimizer


class PlanRequest(BaseModel):
    addresses: list[str]
    deadline_minutes: int = Field(gt=0, le=24 * 60)
    couriers: int = Field(ge=1, le=100)
    departure: datetime  # sem fuso = horário local (TIMEZONE)
    store_address: str | None = None
    reserve_couriers: int | None = Field(default=None, ge=0, le=100)
    service_minutes: float | None = Field(default=None, ge=0, le=60)


class AddressIssue(BaseModel):
    address: str
    formatted_address: str | None = None


class PlanResponse(BaseModel):
    depot: Stop
    departure: datetime
    deadline: datetime
    solution: Solution
    stops: list[Stop] = []  # todos os pontos geocodificados (útil no modo VALIDATE_ONLY)
    not_found: list[str] = []
    imprecise: list[AddressIssue] = []


class Planner:
    def __init__(self, settings: Settings, geocoder: Geocoder, optimizer: Optimizer):
        self.settings = settings
        self.geocoder = geocoder
        self.optimizer = optimizer

    def plan(self, req: PlanRequest) -> PlanResponse:
        s = self.settings
        tz = ZoneInfo(s.timezone)
        departure = req.departure if req.departure.tzinfo else req.departure.replace(tzinfo=tz)

        store_address = (req.store_address or s.store_address).strip()
        if not store_address:
            raise ValueError("Informe o endereço da loja (ou STORE_ADDRESS no .env).")
        store = self.geocoder.geocode(store_address)
        if store is None:
            raise ValueError(f"Endereço da loja não encontrado: {store_address}")
        depot = Stop(id="loja", address=store.formatted_address, location=store.location)

        addresses = [a.strip() for a in req.addresses if a.strip()]
        if not addresses:
            raise ValueError("Nenhum endereço de entrega informado.")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(self.geocoder.geocode, addresses))

        stops, not_found, imprecise = [], [], []
        for i, (addr, g) in enumerate(zip(addresses, results)):
            if g is None:
                not_found.append(addr)
                continue
            if g.is_imprecise:
                imprecise.append(AddressIssue(address=addr, formatted_address=g.formatted_address))
            # mantém o texto digitado (é o que o entregador reconhece) e o ponto geocodificado
            stops.append(Stop(id=f"e{i + 1}", address=addr, location=g.location))
        if not stops:
            raise ValueError("Nenhum endereço pôde ser geocodificado.")

        reserves = req.reserve_couriers
        if reserves is None:
            reserves = s.reserve_couriers if s.reserve_couriers is not None else req.couriers

        problem = Problem(
            depot=depot,
            stops=stops,
            departure=departure,
            deadline_minutes=req.deadline_minutes,
            couriers=req.couriers,
            reserve_couriers=reserves,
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
            solution=solution,
            stops=stops,
            not_found=not_found,
            imprecise=imprecise,
        )
