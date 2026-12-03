"""Implementação do Optimizer com a Google Route Optimization API (optimizeTours).

Este é o ÚNICO módulo que conhece a lib do Google. `build_request` e `parse_response` são
funções puras (testáveis sem rede); `GoogleRouteOptimizer.optimize` junta tudo com cache,
contador de uso e a chamada de verdade.
"""

import hashlib
import json
import logging
from datetime import timedelta
from pathlib import Path

from google.api_core import exceptions as gexc
from google.auth import exceptions as gauth_exc
from google.maps import routeoptimization_v1 as ro

from app.models import Courier, CourierRoute, Problem, RouteStop, Solution
from app.optimizer.base import Optimizer, OptimizerError
from app.usage import UsageLog

log = logging.getLogger(__name__)

# Hierarquia de custos: pular entrega >> chamar reforço >> tempo de rota.
SKIP_PENALTY = 10_000_000.0
RESERVE_FIXED_COST = 100_000.0
REAL_FIXED_COST = 1.0
COST_PER_HOUR = 100.0
# Folga depois do prazo para o horizonte do modelo (volta à loja, etc.)
HORIZON_SLACK = timedelta(hours=3)

# Cubagem: a API trabalha com inteiros, então usamos mililitros.
LOAD_TYPE = "volume_ml"

REASONS = {
    "DEMAND_EXCEEDS_VEHICLE_CAPACITY": "pedido maior que a caçamba disponível",
    "CANNOT_BE_PERFORMED_WITHIN_VEHICLE_TIME_WINDOWS": "não dá tempo dentro do prazo",
    "NO_VEHICLE": "nenhum entregador disponível",
}


def to_ml(liters: float) -> int:
    return int(round(liters * 1000))


def build_request(problem: Problem, project: str, solving_mode: str = "DEFAULT_SOLVE") -> ro.OptimizeToursRequest:
    dep = problem.departure.replace(microsecond=0)  # a API recusa timestamps com nanos
    deadline = dep + timedelta(minutes=problem.deadline_minutes)
    service = timedelta(minutes=problem.service_minutes)
    depot = {"latitude": problem.depot.location.lat, "longitude": problem.depot.location.lng}

    shipments = []
    for s in problem.stops:
        ship = {
            "label": s.id,
            "penalty_cost": SKIP_PENALTY,
            "deliveries": [
                {
                    "arrival_location": {"latitude": s.location.lat, "longitude": s.location.lng},
                    "duration": service,
                    "time_windows": [{"end_time": deadline}],
                }
            ],
        }
        if s.volume_l > 0:
            ship["load_demands"] = {LOAD_TYPE: {"amount": to_ml(s.volume_l)}}
        shipments.append(ship)

    def vehicle(label: str, fixed_cost: float, c: Courier) -> dict:
        v = {
            "label": label,
            "display_name": c.name[:60],
            "travel_mode": ro.Vehicle.TravelMode[problem.travel_mode],
            "start_location": depot,
            "start_time_windows": [{"start_time": dep, "end_time": dep}],
            "fixed_cost": fixed_cost,
            "cost_per_hour": COST_PER_HOUR,
        }
        if problem.travel_duration_multiple != 1.0:
            v["travel_duration_multiple"] = problem.travel_duration_multiple
        if problem.return_to_depot:
            # volta à loja sem janela de horário: o prazo vale só para as entregas
            v["end_location"] = depot
        if c.capacity_l is not None:
            max_ml = int(c.capacity_l * c.slack * 1000)  # caçamba × uso, arredonda para baixo
            v["load_limits"] = {LOAD_TYPE: {"max_load": max_ml}}
        return v

    vehicles = [vehicle(f"courier-{i + 1}", REAL_FIXED_COST, c) for i, c in enumerate(problem.couriers)]
    vehicles += [vehicle(f"reserve-{i + 1}", RESERVE_FIXED_COST, c) for i, c in enumerate(problem.reserves)]

    return ro.OptimizeToursRequest(
        parent=f"projects/{project}",
        model={
            "global_start_time": dep,
            "global_end_time": deadline + service + HORIZON_SLACK,
            "shipments": shipments,
            "vehicles": vehicles,
        },
        solving_mode=ro.OptimizeToursRequest.SolvingMode[solving_mode],
        consider_road_traffic=True,
        populate_polylines=True,
        timeout=timedelta(seconds=60),
    )


def parse_response(problem: Problem, resp: ro.OptimizeToursResponse, *, validate_only: bool = False) -> Solution:
    tz = problem.departure.tzinfo
    n_real = len(problem.couriers)
    routes: list[CourierRoute] = []
    reserves_used = 0

    for r in resp.routes:
        if not r.visits:
            continue
        is_reserve = r.vehicle_index >= n_real
        if is_reserve:
            reserves_used += 1
            courier = n_real + reserves_used
            c = problem.reserves[r.vehicle_index - n_real]
        else:
            courier = r.vehicle_index + 1
            c = problem.couriers[r.vehicle_index]
        stops = [
            RouteStop(sequence=i + 1, stop=problem.stops[v.shipment_index], eta=v.start_time.astimezone(tz))
            for i, v in enumerate(r.visits)
        ]
        end = r.vehicle_end_time.astimezone(tz) if r.vehicle_end_time else None
        routes.append(
            CourierRoute(
                courier=courier,
                courier_id=c.id,
                name=c.name,
                plate=c.plate,
                whatsapp=c.whatsapp,
                is_reserve=is_reserve,
                capacity_l=c.capacity_l,
                load_l=round(sum(s.stop.volume_l for s in stops), 3),
                stops=stops,
                start=r.vehicle_start_time.astimezone(tz) if r.vehicle_start_time else None,
                end=end,
                # com endLocation = loja, o fim do veículo é a chegada de volta à loja
                return_at=end if problem.return_to_depot else None,
                distance_m=int(r.metrics.travel_distance_meters) if r.metrics else 0,
                polyline=r.route_polyline.points or None,
            )
        )

    routes.sort(key=lambda c: c.courier)
    skipped = sorted(resp.skipped_shipments, key=lambda s: s.index)
    reasons = {}
    for s in skipped:
        codes = [r.code.name for r in s.reasons]
        reasons[problem.stops[s.index].id] = "; ".join(REASONS.get(c, c) for c in codes) or "não cabe no prazo"
    return Solution(
        routes=routes,
        extra_couriers_needed=reserves_used,
        infeasible=[problem.stops[s.index] for s in skipped],
        infeasible_reasons=reasons,
        validate_only=validate_only,
        validation_errors=[_validation_message(e) for e in resp.validation_errors],
    )


def _validation_message(e) -> str:
    name = e.display_name if e.display_name and e.display_name != "UNKNOWN" else ""
    fields = ".".join(f.name for f in e.fields)
    parts = [p for p in (name, e.error_message, f"({fields})" if fields else "") if p]
    return " ".join(parts) or "erro de validação sem detalhe"


class GoogleRouteOptimizer(Optimizer):
    def __init__(
        self,
        project: str,
        usage: UsageLog,
        *,
        solving_mode: str = "VALIDATE_ONLY",
        cache_dir: Path | None = None,
        client=None,
    ):
        if not project:
            raise OptimizerError("GOOGLE_CLOUD_PROJECT não configurado no .env")
        self.project = project
        self.usage = usage
        self.solving_mode = solving_mode
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._client = client

    @property
    def client(self):
        if self._client is None:  # cria só quando precisa (usa Application Default Credentials)
            self._client = ro.RouteOptimizationClient()
        return self._client

    def _cache_path(self, request: ro.OptimizeToursRequest) -> Path | None:
        if not self.cache_dir:
            return None
        payload = ro.OptimizeToursRequest.to_json(request, sort_keys=True)
        digest = hashlib.sha256(payload.encode()).hexdigest()[:24]
        return self.cache_dir / f"{digest}.json"

    def optimize(self, problem: Problem) -> Solution:
        request = build_request(problem, self.project, self.solving_mode)
        validate_only = self.solving_mode == "VALIDATE_ONLY"
        n_shipments = len(problem.stops)
        n_vehicles = len(problem.couriers) + len(problem.reserves)

        cache = None if validate_only else self._cache_path(request)
        if cache and cache.exists():
            log.info("Otimização servida do cache: %s", cache.name)
            resp = ro.OptimizeToursResponse.from_json(cache.read_text(encoding="utf-8"))
            sol = parse_response(problem, resp)
            sol.from_cache = True
            return sol

        self.usage.check(self.solving_mode, n_shipments, n_vehicles)
        try:
            resp = self.client.optimize_tours(request=request, timeout=180)
        except gexc.GoogleAPICallError as e:
            raise OptimizerError(f"Route Optimization API: {e.message or e}") from e
        except gauth_exc.DefaultCredentialsError as e:
            raise OptimizerError(
                "Credenciais ADC não encontradas. Rode: gcloud auth application-default login"
            ) from e
        except gexc.GoogleAPIError as e:
            raise OptimizerError(f"Route Optimization API: {e}") from e

        entry = self.usage.record(self.solving_mode, n_shipments, n_vehicles, label=problem.depot.id)
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(ro.OptimizeToursResponse.to_json(resp), encoding="utf-8")

        sol = parse_response(problem, resp, validate_only=validate_only)
        sol.shipments_billed = n_shipments if entry["billable"] else 0
        return sol


def dump_request(problem: Problem, project: str, mode: str = "DEFAULT_SOLVE") -> dict:
    """Útil para depuração: a requisição como JSON (camelCase, igual à API REST)."""
    return json.loads(ro.OptimizeToursRequest.to_json(build_request(problem, project, mode)))
