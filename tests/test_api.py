"""Testes ponta a ponta da API com geocoder e otimizador falsos (sem rede)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.geocoding import GeocodeResult
from app.links import maps_links
from app.main import app, get_courier_store, get_package_store, get_planner
from app.models import CourierRoute, LatLng, Problem, RouteStop, Solution
from app.optimizer.base import Optimizer
from app.service import Planner
from app.store import CourierStore, PackageStore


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
    """Uma parada por veículo (fixos, depois extras); a última parada fica inviável."""

    def __init__(self):
        self.problems: list[Problem] = []

    def optimize(self, problem):
        self.problems.append(problem)
        team = problem.couriers + problem.reserves
        routes = []
        for i, s in enumerate(problem.stops[:-1]):
            c = team[i]
            routes.append(CourierRoute(
                courier=i + 1, courier_id=c.id, name=c.name, plate=c.plate, whatsapp=c.whatsapp,
                capacity_l=c.capacity_l,
                is_reserve=i >= len(problem.couriers), load_l=s.volume_l,
                stops=[RouteStop(sequence=1, stop=s, eta=problem.departure + timedelta(minutes=20))],
            ))
        return Solution(
            routes=routes,
            extra_couriers_needed=sum(r.is_reserve for r in routes),
            infeasible=problem.stops[-1:],
        )


@pytest.fixture
def setup(tmp_path):
    settings = Settings(_env_file=None, timezone="America/Sao_Paulo", travel_mode="DRIVING", data_dir=tmp_path)
    couriers = CourierStore(tmp_path / "couriers.json")
    packages = PackageStore(tmp_path / "packages.json", seed={"P": 1, "M": 2, "G": 5})
    opt = FakeOptimizer()
    app.dependency_overrides[get_courier_store] = lambda: couriers
    app.dependency_overrides[get_package_store] = lambda: packages
    app.dependency_overrides[get_planner] = lambda: Planner(settings, FakeGeocoder(), opt, couriers, packages)
    yield TestClient(app), opt
    app.dependency_overrides.clear()


def _courier(client, **kw):
    r = client.post("/api/couriers", json=kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_courier_crud(setup):
    client, _ = setup
    ana = _courier(client, name="Ana", plate="abc1d23")
    assert (ana["capacity_l"], ana["slack"], ana["kind"], ana["plate"]) == (40, 0.85, "fixo", "ABC1D23")

    r = client.put(f"/api/couriers/{ana['id']}", json={**ana, "capacity_l": 55, "kind": "extra"})
    assert r.json()["capacity_l"] == 55
    assert client.get("/api/couriers").json()[0]["kind"] == "extra"

    assert client.put("/api/couriers/xxx", json=ana).status_code == 404
    assert client.post("/api/couriers", json={"name": ""}).status_code == 422
    assert client.post("/api/couriers", json={"name": "X", "whatsapp": "123"}).status_code == 422
    assert client.delete(f"/api/couriers/{ana['id']}").status_code == 200
    assert client.get("/api/couriers").json() == []


def test_package_crud(setup):
    client, _ = setup
    assert [p["code"] for p in client.get("/api/packages").json()] == ["P", "M", "G"]
    assert client.put("/api/packages", json={"code": "gg", "volume_l": 10}).json()["code"] == "GG"
    assert client.put("/api/packages", json={"code": "M", "volume_l": 3}).status_code == 200
    vols = {p["code"]: p["volume_l"] for p in client.get("/api/packages").json()}
    assert vols == {"P": 1, "M": 3, "G": 5, "GG": 10}
    assert client.delete("/api/packages/gg").status_code == 200
    assert client.delete("/api/packages/gg").status_code == 404


def test_plan_end_to_end(setup):
    client, opt = setup
    ana = _courier(client, name="Ana", plate="AAA1A11", capacity_l=40, slack=0.85)
    joao = _courier(client, name="João", capacity_l=60, slack=0.9)
    zeca = _courier(client, name="Zeca", plate="ZZZ9Z99", capacity_l=50, kind="extra",
                    whatsapp="(21) 98888-7777")
    _courier(client, name="Folga", kind="extra")  # extra não marcado hoje

    r = client.post(
        "/api/plan",
        json={
            "addresses": ["101 ; Rua A, 1 ; M", "", "102 ; Rua B, 2 ; 2M+P", "103 ; Rua Nenhum, 0 ; P",
                          "104 ; Bairro X ; G", "105 ; Rua C, 3 ; P", "Rua Sem Pedido ; M"],
            "deadline_minutes": 60,
            "departure": "2026-12-03T10:00",
            "courier_ids": [ana["id"], joao["id"]],
            "extra_ids": [zeca["id"]],
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    p = opt.problems[0]
    assert p.departure.utcoffset() == timedelta(hours=-3)  # horário local de SP
    assert [(c.name, c.capacity_l, c.slack) for c in p.couriers] == [("Ana", 40, 0.85), ("João", 60, 0.9)]
    assert [c.name for c in p.reserves] == ["Zeca"]
    assert [(s.order_id, s.volume_l) for s in p.stops] == [("101", 2), ("102", 5), ("104", 5), ("105", 1)]
    assert [b["address"] for b in d["bad_lines"]] == ["Rua Sem Pedido ; M"]
    assert [(i["order_id"], i["address"]) for i in d["not_found"]] == [("103", "Rua Nenhum, 0")]
    assert [i["order_id"] for i in d["imprecise"]] == ["104"]
    assert d["generic_extras"] is False

    sol = d["solution"]
    called = [r for r in sol["routes"] if r["is_reserve"]]
    assert [(r["name"], r["plate"], r["whatsapp"]) for r in called] == [("Zeca", "ZZZ9Z99", "5521988887777")]
    assert sol["routes"][0]["whatsapp"] == ""  # Ana sem WhatsApp
    assert sol["routes"][0]["stops"][0]["stop"]["order_id"] == "101"
    assert [s["order_id"] for s in sol["infeasible"]] == ["105"]
    assert all(r["maps_links"] for r in sol["routes"])
    assert d["deadline"].startswith("2026-12-03T11:00")


def test_plan_all_extras_by_default_and_generic_fallback(setup):
    client, opt = setup
    ana = _courier(client, name="Ana", capacity_l=40)
    _courier(client, name="Zeca", kind="extra")
    body = {"addresses": ["1 ; Rua A ; M", "2 ; Rua B ; M"], "deadline_minutes": 60,
            "departure": "2026-12-03T10:00", "courier_ids": [ana["id"]]}

    client.post("/api/plan", json=body)  # extra_ids ausente → todos os extras
    assert [c.name for c in opt.problems[-1].reserves] == ["Zeca"]

    r = client.post("/api/plan", json={**body, "extra_ids": []})  # nenhum extra → avulsos
    assert r.json()["generic_extras"] is True
    reserves = opt.problems[-1].reserves
    assert [c.name for c in reserves] == ["Extra avulso 1"] and reserves[0].capacity_l == 40


def test_plan_validation(setup):
    client, _ = setup
    ana = _courier(client, name="Ana")
    base = {"deadline_minutes": 60, "departure": "2026-12-03T10:00"}
    r = client.post("/api/plan", json={**base, "addresses": [" "], "courier_ids": [ana["id"]]})
    assert r.status_code == 400
    r = client.post("/api/plan", json={**base, "addresses": ["1 ; Rua A ; M"], "courier_ids": ["nope"]})
    assert r.status_code == 400 and "não cadastrado" in r.json()["detail"]
    r = client.post("/api/plan", json={**base, "addresses": ["1 ; Rua A ; M"], "courier_ids": []})
    assert r.status_code == 422


def test_index_and_config(setup):
    client, _ = setup
    assert "Entregadores" in client.get("/").text
    cfg = client.get("/api/config").json()
    assert cfg["store_address"].startswith("Rua da Passagem, 78")  # endereço do Biffy por padrão
    assert cfg["default_capacity_l"] == 40 and cfg["capacity_slack"] == 0.85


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
