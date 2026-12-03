"""Modelos de domínio, independentes de qualquer provedor de roteirização."""

from datetime import datetime

from pydantic import BaseModel, Field


class LatLng(BaseModel):
    lat: float
    lng: float

    def as_str(self) -> str:
        return f"{self.lat:.6f},{self.lng:.6f}"


class Stop(BaseModel):
    """Um ponto geocodificado: a loja ou um endereço de entrega."""

    id: str
    address: str
    location: LatLng


class Problem(BaseModel):
    depot: Stop
    stops: list[Stop]
    departure: datetime  # com fuso
    deadline_minutes: int = Field(gt=0)
    couriers: int = Field(ge=1)
    reserve_couriers: int = Field(ge=0)
    service_minutes: float = Field(ge=0, default=3)
    return_to_depot: bool = False
    travel_mode: str = "DRIVING"
    travel_duration_multiple: float = 1.0


class RouteStop(BaseModel):
    sequence: int  # 1 = primeira entrega
    stop: Stop
    eta: datetime


class CourierRoute(BaseModel):
    courier: int  # 1..N reais, N+1.. reservas
    is_reserve: bool
    stops: list[RouteStop]
    start: datetime | None = None
    end: datetime | None = None
    distance_m: int = 0
    polyline: str | None = None  # encoded polyline (formato Google)
    maps_links: list[str] = []


class Solution(BaseModel):
    routes: list[CourierRoute]  # só rotas com entregas
    extra_couriers_needed: int = 0
    infeasible: list[Stop] = []
    validate_only: bool = False
    validation_errors: list[str] = []
    shipments_billed: int = 0
    from_cache: bool = False
