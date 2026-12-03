"""Testes ponta a ponta da API com geocoder e otimizador falsos (sem rede)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.geocoding import GeocodeResult
from app.links import maps_links
from app.main import app, get_planner
from app.models import CourierRoute, LatLng, Problem, RouteStop, Solution
from app.optimizer.base import Optimizer
from app.service import Planner


class FakeGeocoder:
    def geocode(self, address):
        if "nenhum" in address.lower():
            return None
        h = sum(map(ord, address)) % 100
        return GeocodeResult(
            query=address,
            formatted_address=address.upper(),
            location=LatLng(lat=-22.9 - h / 1000, lng=-43.2 + h / 1000),
            location_type="APPROXIMATE" if "bairro" in address.lower() else "ROOFTOP",
            cached_at="2026-12-03T00:00:00Z",
        )


class FakeOptimizer(Optimizer):
    """Um entregador por parada, exceto a última, marcada como inviável."""

    def __init__(self):
        self.problems: list[Problem] = []

    def optimize(self, problem):
        self.problems.append(problem)
        routes = [
            CourierRoute(
                courier=i + 1,
                is_reserve=i >= len(problem.couriers),
                stops=[RouteStop(sequence=1, stop=s, eta=problem.departure + timedelta(minutes=20))],
                polyline="xyz",
            )
            for i, s in enumerate(problem.stops[:-1])
        ]
        return Solution(
            routes=routes,
            extra_couriers_needed=max(0, len(routes) - len(problem.couriers)),
            infeasible=problem.stops[-1:],
        )


@pytest.fixture
def setup():
    settings = Settings(_env_file=None, store_address="Loja", timezone="America/Sao_Paulo", travel_mode="DRIVING")
    opt = FakeOptimizer()
    app.dependency_overrides[get_planner] = lambda: Planner(settings, FakeGeocoder(), opt)
    yield TestClient(app), opt
    app.dependency_overrides.clear()


def test_plan_end_to_end(setup):
    client, opt = setup
    r = client.post(
        "/api/plan",
        json={
            "addresses": ["Rua A, 1 ; M", "", "Rua B, 2 ; 2M+P", "Rua Nenhum, 0 ; P", "Bairro X ; G",
                          "Rua C, 3 ; P", "Rua Sem Tipo, 9"],
            "deadline_minutes": 60,
            "couriers": "Ana 40, João 60",
            "capacity_slack": 0.9,
            "departure": "2026-12-03T10:00",
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    p = opt.problems[0]
    assert p.departure.utcoffset() == timedelta(hours=-3)  # horário local de SP
    assert [(c.name, c.capacity_l) for c in p.couriers] == [("Ana", 40), ("João", 60)]
    assert p.reserve_couriers == 2  # padrão: reservas = nº de entregadores
    assert p.reserve_capacity_l == 60  # padrão: maior caçamba da equipe
    assert p.capacity_slack == 0.9
    assert [s.volume_l for s in p.stops] == [2, 5, 5, 1]
    assert [b["address"] for b in d["bad_lines"]] == ["Rua Sem Tipo, 9"]
    assert d["not_found"] == ["Rua Nenhum, 0"]
    assert [i["address"] for i in d["imprecise"]] == ["Bairro X"]
    sol = d["solution"]
    assert sol["extra_couriers_needed"] == 1
    assert [s["address"] for s in sol["infeasible"]] == ["Rua C, 3"]
    assert all(r["maps_links"] for r in sol["routes"])
    assert d["deadline"].startswith("2026-12-03T11:00")


def test_plan_requires_addresses(setup):
    client, _ = setup
    r = client.post("/api/plan", json={"addresses": [" "], "deadline_minutes": 60, "couriers": "40",
                                       "departure": "2026-12-03T10:00"})
    assert r.status_code == 400
    r = client.post("/api/plan", json={"addresses": ["Rua A ; M"], "deadline_minutes": 60, "couriers": "Ana",
                                       "departure": "2026-12-03T10:00"})
    assert r.status_code == 400 and "caçamba" in r.json()["detail"]


def test_index_and_config(setup):
    client, _ = setup
    assert "Roteirizador" in client.get("/").text
    assert "suggested_departure" in client.get("/api/config").json()


# ---------- links ----------

def test_maps_links_chunking():
    origin = LatLng(lat=-22.9, lng=-43.1)
    pts = [LatLng(lat=-22.9 - i / 100, lng=-43.1) for i in range(23)]
    links = maps_links(origin, pts, max_waypoints=9)
    assert len(links) == 3  # 10 + 10 + 3 paradas
    assert "origin=-22.900000,-43.100000" in links[0]
    assert "origin" not in links[1]  # demais partes saem da localização atual
    assert links[0].count("|") == 8  # 9 waypoints
    assert "destination=-23.120000,-43.100000" in links[2]


def test_maps_links_single_stop():
    links = maps_links(LatLng(lat=0, lng=0), [LatLng(lat=1, lng=1)])
    assert len(links) == 1 and "waypoints" not in links[0]
