"""Testes do GoogleRouteOptimizer com respostas mockadas — nunca chamam a API real."""

from datetime import datetime, timedelta, timezone

import pytest
from google.maps import routeoptimization_v1 as ro

from app.optimizer.base import OptimizerError
from app.optimizer.google import (
    RESERVE_FIXED_COST,
    SKIP_PENALTY,
    GoogleRouteOptimizer,
    _validation_message,
    build_request,
    parse_response,
)
from app.usage import UsageCapExceeded, UsageLog

UTC = timezone.utc
T0 = datetime(2026, 12, 3, 13, 0, tzinfo=UTC)  # = 10:00 em São Paulo


def _visit(idx, minutes):
    return {"shipment_index": idx, "start_time": T0 + timedelta(minutes=minutes)}


def _route(vehicle_index, visits, polyline="abc"):
    return {
        "vehicle_index": vehicle_index,
        "visits": visits,
        "vehicle_start_time": T0,
        "vehicle_end_time": T0 + timedelta(minutes=60),
        "route_polyline": {"points": polyline},
        "metrics": {"travel_distance_meters": 12345},
    }


class FakeClient:
    def __init__(self, response: ro.OptimizeToursResponse):
        self.response = response
        self.requests = []

    def optimize_tours(self, request, timeout=None):
        self.requests.append(request)
        return self.response


# ---------- build_request ----------

def test_build_request_vehicles_and_costs(problem):
    req = build_request(problem, "proj", "DEFAULT_SOLVE")
    assert req.parent == "projects/proj"
    assert req.consider_road_traffic and req.populate_polylines
    assert req.solving_mode == ro.OptimizeToursRequest.SolvingMode.DEFAULT_SOLVE

    vehicles = req.model.vehicles
    assert len(vehicles) == 4  # 2 reais + 2 reservas
    assert [v.fixed_cost for v in vehicles[2:]] == [RESERVE_FIXED_COST] * 2
    assert all(v.fixed_cost < 10 for v in vehicles[:2])
    assert all(v.travel_mode == ro.Vehicle.TravelMode.DRIVING for v in vehicles)
    assert vehicles[0].travel_duration_multiple == pytest.approx(0.8)
    assert "end_location" not in vehicles[0]  # termina na última entrega
    assert vehicles[0].start_location.latitude == pytest.approx(-22.9519)


def test_build_request_shipments(problem):
    req = build_request(problem, "proj")
    assert req.solving_mode == ro.OptimizeToursRequest.SolvingMode.DEFAULT_SOLVE
    ships = req.model.shipments
    assert len(ships) == 5
    s = ships[0]
    assert s.penalty_cost == SKIP_PENALTY > RESERVE_FIXED_COST
    d = s.deliveries[0]
    assert d.duration == timedelta(minutes=3)
    assert d.time_windows[0].end_time == problem.departure + timedelta(minutes=90)
    assert s.label == "s0"


def test_build_request_volume(problem):
    req = build_request(problem, "proj")
    ships, vehicles = req.model.shipments, req.model.vehicles
    assert ships[0].load_demands["volume_ml"].amount == 2000  # M
    assert ships[1].load_demands["volume_ml"].amount == 5000  # G
    # caçamba × uso da caçamba de cada entregador, em mL
    assert vehicles[0].load_limits["volume_ml"].max_load == 34000  # Ana 40 L × 85%
    assert vehicles[1].load_limits["volume_ml"].max_load == 51000  # João 60 L × 85%
    assert vehicles[2].load_limits["volume_ml"].max_load == 51000  # Carla (extra) 60 L × 85%
    assert vehicles[3].load_limits["volume_ml"].max_load == 45000  # Davi (extra) 50 L × 90%
    assert vehicles[3].fixed_cost == RESERVE_FIXED_COST
    assert vehicles[0].display_name == "Ana"


def test_build_request_without_capacity(problem):
    problem.couriers[0].capacity_l = None
    problem.stops[0].volume_l = 0
    req = build_request(problem, "proj")
    assert "volume_ml" not in req.model.vehicles[0].load_limits
    assert "volume_ml" not in req.model.shipments[0].load_demands


def test_build_request_return_to_depot(problem):
    problem.return_to_depot = True
    req = build_request(problem, "proj")
    v = req.model.vehicles[0]
    assert v.end_location.longitude == pytest.approx(-43.1840)
    assert not v.end_time_windows  # a volta não tem prazo: o prazo vale só para as entregas
    deadline = problem.departure + timedelta(minutes=90)
    assert all(s.deliveries[0].time_windows[0].end_time == deadline for s in req.model.shipments)


def test_parse_return_time(problem):
    resp = ro.OptimizeToursResponse(routes=[_route(0, [_visit(0, 10), _visit(1, 25)])])  # fim do veículo: T0+60
    assert parse_response(problem, resp).routes[0].return_at is None  # rota aberta: sem volta

    problem.return_to_depot = True
    r = parse_response(problem, resp).routes[0]
    assert r.return_at == r.end and (r.return_at.hour, r.return_at.minute) == (11, 0)  # 10:00 + 60 min
    assert r.stops[-1].eta.minute == 25  # última entrega continua separada da volta


def test_build_request_drops_microseconds(problem):
    problem.departure = problem.departure.replace(second=7, microsecond=123456)
    req = build_request(problem, "proj")
    tw = req.model.vehicles[0].start_time_windows[0]
    assert tw.start_time.microsecond == 0 and tw.start_time.second == 7
    assert req.model.global_start_time.microsecond == 0
    assert req.model.shipments[0].deliveries[0].time_windows[0].end_time.microsecond == 0


def test_validation_message():
    e = ro.OptimizeToursValidationError(display_name="UNKNOWN", error_message="`nanos` must be unset",
                                        fields=[{"name": "model"}])
    assert _validation_message(e) == "`nanos` must be unset (model)"


def test_build_request_validate_only(problem):
    req = build_request(problem, "proj", "VALIDATE_ONLY")
    assert req.solving_mode == ro.OptimizeToursRequest.SolvingMode.VALIDATE_ONLY


# ---------- parse_response ----------

def test_parse_team_handles_everything(problem):
    resp = ro.OptimizeToursResponse(
        routes=[
            _route(0, [_visit(2, 10), _visit(0, 25)]),
            _route(1, [_visit(1, 8), _visit(3, 20), _visit(4, 33)]),
            {"vehicle_index": 2},
            {"vehicle_index": 3},
        ]
    )
    sol = parse_response(problem, resp)
    assert sol.extra_couriers_needed == 0
    assert sol.infeasible == []
    assert [r.courier for r in sol.routes] == [1, 2]
    assert [r.name for r in sol.routes] == ["Ana", "João"]
    r1 = sol.routes[0]
    assert r1.load_l == 4.0 and r1.capacity_l == 40  # s2 (M) + s0 (M)
    assert sol.routes[1].load_l == 12.0  # s1 (G) + s3 (G) + s4 (M)
    assert [s.stop.id for s in r1.stops] == ["s2", "s0"]
    assert [s.sequence for s in r1.stops] == [1, 2]
    assert r1.stops[0].eta.hour == 10 and r1.stops[0].eta.minute == 10  # horário local
    assert r1.polyline == "abc" and r1.distance_m == 12345


def test_parse_needs_reinforcement_and_infeasible(problem):
    resp = ro.OptimizeToursResponse(
        routes=[
            _route(0, [_visit(0, 10)]),
            {"vehicle_index": 1},
            _route(3, [_visit(1, 12), _visit(2, 30)]),  # reserva usada
        ],
        skipped_shipments=[
            {"index": 4, "label": "s4", "reasons": [{"code": "CANNOT_BE_PERFORMED_WITHIN_VEHICLE_TIME_WINDOWS"}]},
            {"index": 3, "label": "s3", "reasons": [{"code": "DEMAND_EXCEEDS_VEHICLE_CAPACITY"}]},
        ],
    )
    sol = parse_response(problem, resp)
    assert sol.extra_couriers_needed == 1
    reserve = [r for r in sol.routes if r.is_reserve]
    assert len(reserve) == 1 and reserve[0].courier == 3  # numerado após os 2 fixos
    # veículo 3 = segundo extra da lista
    assert (reserve[0].name, reserve[0].plate, reserve[0].courier_id, reserve[0].capacity_l) == (
        "Davi", "XYZ9K88", "d1", 50)
    assert reserve[0].whatsapp == "5521977776666"
    assert [s.id for s in sol.infeasible] == ["s3", "s4"]
    assert "caçamba" in sol.infeasible_reasons["s3"]
    assert "prazo" in sol.infeasible_reasons["s4"]


def test_parse_validation_only(problem):
    resp = ro.OptimizeToursResponse(validation_errors=[{"display_name": "BAD_TIME_WINDOW"}])
    sol = parse_response(problem, resp, validate_only=True)
    assert sol.routes == [] and sol.validate_only
    assert sol.validation_errors == ["BAD_TIME_WINDOW"]


# ---------- GoogleRouteOptimizer ----------

def _resp():
    return ro.OptimizeToursResponse(routes=[_route(0, [_visit(i, 5 * (i + 1)) for i in range(5)])])


def test_optimize_records_usage_and_caches(problem, tmp_path):
    usage = UsageLog(tmp_path / "usage.jsonl")
    client = FakeClient(_resp())
    opt = GoogleRouteOptimizer("proj", usage, solving_mode="DEFAULT_SOLVE", cache_dir=tmp_path / "c", client=client)

    sol = opt.optimize(problem)
    assert sol.shipments_billed == 5 and not sol.from_cache
    assert usage.summary()["month_billable"] == 5

    sol2 = opt.optimize(problem)  # mesma requisição → cache, sem nova chamada
    assert sol2.from_cache and len(client.requests) == 1
    assert usage.summary()["month_billable"] == 5
    assert [s.stop.id for s in sol2.routes[0].stops] == [s.stop.id for s in sol.routes[0].stops]


def test_validate_only_is_not_billed_nor_cached(problem, tmp_path):
    usage = UsageLog(tmp_path / "usage.jsonl")
    client = FakeClient(ro.OptimizeToursResponse())
    opt = GoogleRouteOptimizer("proj", usage, solving_mode="VALIDATE_ONLY", cache_dir=tmp_path / "c", client=client)
    opt.optimize(problem)
    opt.optimize(problem)
    assert len(client.requests) == 2
    s = usage.summary()
    assert s["month_billable"] == 0 and s["today_shipments"] == 10


def test_monthly_cap_blocks_call(problem, tmp_path):
    usage = UsageLog(tmp_path / "usage.jsonl", monthly_cap=4)
    client = FakeClient(_resp())
    opt = GoogleRouteOptimizer("proj", usage, solving_mode="DEFAULT_SOLVE", client=client)
    with pytest.raises(UsageCapExceeded):
        opt.optimize(problem)
    assert client.requests == []


def test_missing_project():
    with pytest.raises(OptimizerError):
        GoogleRouteOptimizer("", UsageLog("x"))
