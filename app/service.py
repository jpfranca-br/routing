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
from app.orders import parse_order_line
from app.store import CourierStore, PackageStore


class PlanRequest(BaseModel):
    # cada linha: "pedido ; endereço ; embalagem"  (ex.: "1234 ; Rua X, 10 ; 2M+P")
    addresses: list[str]
    deadline_minutes: int = Field(gt=0, le=24 * 60)
    departure: datetime  # sem fuso = horário local (TIMEZONE)
    courier_ids: list[str] = Field(min_length=1)  # entregadores trabalhando
    extra_ids: list[str] | None = None  # extras que podem ser chamados (None = todos os extras)
    store_address: str | None = None
    service_minutes: float | None = Field(default=None, ge=0, le=60)


class AddressIssue(BaseModel):
    address: str
    order_id: str = ""
    formatted_address: str | None = None
    error: str | None = None


class PlanResponse(BaseModel):
    depot: Stop
    departure: datetime
    deadline: datetime
    solution: Solution
    stops: list[Stop] = []  # todos os pontos geocodificados (útil no modo VALIDATE_ONLY)
    not_found: list[AddressIssue] = []
    bad_lines: list[AddressIssue] = []  # linhas fora do formato ou com embalagem inválida
    imprecise: list[AddressIssue] = []
    generic_extras: bool = False  # extras "avulsos" (nenhum extra cadastrado foi oferecido)


class Planner:
    def __init__(
        self,
        settings: Settings,
        geocoder: Geocoder,
        optimizer: Optimizer,
        couriers: CourierStore,
        packages: PackageStore,
    ):
        self.settings = settings
        self.geocoder = geocoder
        self.optimizer = optimizer
        self.couriers = couriers
        self.packages = packages

    def _team(self, req: PlanRequest) -> tuple[list[Courier], list[Courier], bool]:
        try:
            working = [c.to_courier() for c in self.couriers.get_many(req.courier_ids)]
            if req.extra_ids is None:
                extras_rec = [c for c in self.couriers.all() if c.kind == "extra"]
            else:
                extras_rec = self.couriers.get_many(req.extra_ids)
        except KeyError as e:
            raise ValueError(str(e.args[0])) from e
        working_ids = {c.id for c in working}
        extras = [c.to_courier() for c in extras_rec if c.id not in working_ids]
        if extras:
            return working, extras, False

        # sem extras: avulsos, só para dizer quantos chamar
        s = self.settings
        n = s.reserve_couriers if s.reserve_couriers is not None else len(working)
        cap = s.reserve_capacity_l
        if cap is None:
            cap = max((c.capacity_l for c in working if c.capacity_l), default=s.default_capacity_l)
        generic = [
            Courier(id="", name=f"Extra avulso {i + 1}", capacity_l=cap, slack=s.capacity_slack) for i in range(n)
        ]
        return working, generic, True

    def plan(self, req: PlanRequest) -> PlanResponse:
        s = self.settings
        tz = ZoneInfo(s.timezone)
        departure = req.departure if req.departure.tzinfo else req.departure.replace(tzinfo=tz)
        couriers, reserves, generic = self._team(req)
        types = self.packages.types()
        if not types:
            raise ValueError("Nenhuma embalagem cadastrada.")

        store_address = (req.store_address or s.store_address).strip()
        if not store_address:
            raise ValueError("Informe o endereço da loja.")
        store = self.geocoder.geocode(store_address)
        if store is None:
            raise ValueError(f"Endereço da loja não encontrado: {store_address}")
        depot = Stop(id="loja", address=store.formatted_address, location=store.location)

        lines = [parse_order_line(a, types) for a in req.addresses if a.strip()]
        if not lines:
            raise ValueError("Nenhuma entrega informada.")
        bad_lines = [
            AddressIssue(address=ln.address, order_id=ln.order_id, error=ln.error) for ln in lines if ln.error
        ]
        lines = [(i, ln) for i, ln in enumerate(lines) if not ln.error]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda x: self.geocoder.geocode(x[1].address), lines))

        stops, not_found, imprecise = [], [], []
        for (i, ln), g in zip(lines, results):
            if g is None:
                not_found.append(AddressIssue(address=ln.address, order_id=ln.order_id))
                continue
            if g.is_imprecise:
                imprecise.append(
                    AddressIssue(address=ln.address, order_id=ln.order_id, formatted_address=g.formatted_address)
                )
            # mantém o texto digitado (é o que o entregador reconhece) e o ponto geocodificado
            stops.append(
                Stop(
                    id=f"e{i + 1}",
                    address=ln.address,
                    location=g.location,
                    order_id=ln.order_id,
                    package=ln.package,
                    volume_l=ln.volume_l,
                )
            )
        if not stops:
            raise ValueError("Nenhuma entrega válida para roteirizar.")

        problem = Problem(
            depot=depot,
            stops=stops,
            departure=departure,
            deadline_minutes=req.deadline_minutes,
            couriers=couriers,
            reserves=reserves,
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
            bad_lines=bad_lines,
            imprecise=imprecise,
            generic_extras=generic,
        )
