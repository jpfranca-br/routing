"""API FastAPI + frontend estático.

Rodar:  .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --reload
"""

import logging
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.geocoding import Geocoder, GeocodingError
from app.optimizer.base import OptimizerError
from app.orders import parse_order_types
from app.service import PlanRequest, PlanResponse, Planner
from app.store import CourierRecord, CourierStore, PackageStore, PackageType
from app.usage import UsageCapExceeded, UsageLog

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Roteirizador Biffy")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def get_usage(settings: Settings = Depends(get_settings)) -> UsageLog:
    return UsageLog(settings.data_dir / "usage.jsonl", settings.timezone, settings.monthly_shipment_cap)


@lru_cache
def get_courier_store() -> CourierStore:
    return CourierStore(get_settings().data_dir / "couriers.json")


@lru_cache
def get_package_store() -> PackageStore:
    s = get_settings()
    return PackageStore(s.data_dir / "packages.json", seed=parse_order_types(s.order_types))


@lru_cache
def _planner() -> Planner:
    from app.optimizer.google import GoogleRouteOptimizer  # import tardio: só a implementação conhece o Google

    settings = get_settings()
    usage = UsageLog(settings.data_dir / "usage.jsonl", settings.timezone, settings.monthly_shipment_cap)
    geocoder = Geocoder(
        settings.geocoding_api_key,
        settings.data_dir / "geocache.json",
        region=settings.geocode_region,
        components=settings.geocode_components,
        cache_days=settings.geocode_cache_days,
    )
    optimizer = GoogleRouteOptimizer(
        settings.google_cloud_project,
        usage,
        solving_mode=settings.solving_mode,
        cache_dir=settings.data_dir / "optcache",
    )
    return Planner(settings, geocoder, optimizer, get_courier_store(), get_package_store())


def get_planner() -> Planner:
    try:
        return _planner()
    except OptimizerError as e:
        raise HTTPException(500, str(e)) from e


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config(settings: Settings = Depends(get_settings)):
    now = datetime.now(ZoneInfo(settings.timezone))
    suggested = (now + timedelta(minutes=30)).replace(second=0, microsecond=0)
    return {
        "maps_js_api_key": settings.maps_js_api_key,  # chave do navegador, restrita por referrer
        "maps_map_id": settings.maps_map_id,
        "store_address": settings.store_address,
        "default_deadline_minutes": settings.default_deadline_minutes,
        "service_minutes": settings.service_minutes,
        "default_capacity_l": settings.default_capacity_l,
        "capacity_slack": settings.capacity_slack,
        "solving_mode": settings.solving_mode,
        "travel_mode": settings.travel_mode,
        "suggested_departure": suggested.strftime("%Y-%m-%dT%H:%M"),
    }


@app.get("/api/usage")
def usage(log: UsageLog = Depends(get_usage)):
    return log.summary()


# ---------- cadastro de entregadores ----------

@app.get("/api/couriers", response_model=list[CourierRecord])
def list_couriers(store: CourierStore = Depends(get_courier_store)):
    return store.all()


@app.post("/api/couriers", response_model=CourierRecord)
def create_courier(rec: CourierRecord, store: CourierStore = Depends(get_courier_store)):
    return store.save(rec.model_copy(update={"id": ""}))


@app.put("/api/couriers/{courier_id}", response_model=CourierRecord)
def update_courier(courier_id: str, rec: CourierRecord, store: CourierStore = Depends(get_courier_store)):
    if courier_id not in {c.id for c in store.all()}:
        raise HTTPException(404, "entregador não encontrado")
    return store.save(rec.model_copy(update={"id": courier_id}))


@app.delete("/api/couriers/{courier_id}")
def delete_courier(courier_id: str, store: CourierStore = Depends(get_courier_store)):
    if not store.delete(courier_id):
        raise HTTPException(404, "entregador não encontrado")
    return {"ok": True}


# ---------- cadastro de embalagens ----------

@app.get("/api/packages", response_model=list[PackageType])
def list_packages(store: PackageStore = Depends(get_package_store)):
    return store.all()


@app.put("/api/packages", response_model=PackageType)
def save_package(pkg: PackageType, store: PackageStore = Depends(get_package_store)):
    return store.save(pkg)


@app.delete("/api/packages/{code}")
def delete_package(code: str, store: PackageStore = Depends(get_package_store)):
    if not store.delete(code):
        raise HTTPException(404, "embalagem não encontrada")
    return {"ok": True}


# ---------- roteirização ----------

@app.post("/api/plan", response_model=PlanResponse)
def plan(req: PlanRequest, planner: Planner = Depends(get_planner)):
    try:
        return planner.plan(req)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except UsageCapExceeded as e:
        raise HTTPException(429, str(e)) from e
    except (GeocodingError, OptimizerError) as e:
        raise HTTPException(502, str(e)) from e
