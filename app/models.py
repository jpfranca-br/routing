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
    order: str = ""  # tipo(s) do pedido como digitado, ex.: "2M+P"
    volume_l: float = 0  # volume total do pedido em litros


class Courier(BaseModel):
    name: str
    capacity_l: float | None = None  # caçamba em litros; None = sem limite


class Problem(BaseModel):
    depot: Stop
    stops: list[Stop]
    departure: datetime  # com fuso
    deadline_minutes: int = Field(gt=0)
    couriers: list[Courier] = Field(min_length=1)
    reserve_couriers: int = Field(ge=0)
    reserve_capacity_l: float | None = None
    capacity_slack: float = Field(default=1.0, gt=0, le=1)  # fração da caçamba que pode ser usada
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
    name: str = ""
    is_reserve: bool
    capacity_l: float | None = None  # caçamba nominal (sem a folga)
    load_l: float = 0  # volume levado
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
    infeasible_reasons: dict[str, str] = {}  # stop.id → motivo legível
    validate_only: bool = False
    validation_errors: list[str] = []
    shipments_billed: int = 0
    from_cache: bool = False
