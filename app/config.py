"""Configuração lida do .env (pydantic-settings)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TravelMode = Literal["DRIVING", "TWO_WHEELER", "WALKING"]
SolvingMode = Literal["DEFAULT_SOLVE", "VALIDATE_ONLY"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    google_cloud_project: str = ""
    geocoding_api_key: str = ""
    maps_js_api_key: str = ""
    maps_map_id: str = "DEMO_MAP_ID"

    store_address: str = ""
    timezone: str = "America/Sao_Paulo"
    service_minutes: float = 3
    default_deadline_minutes: int = 120
    reserve_couriers: int | None = None  # None = igual ao nº de entregadores
    return_to_store: bool = False

    travel_mode: TravelMode = "DRIVING"
    travel_duration_multiple: float = 1.0

    solving_mode: SolvingMode = "VALIDATE_ONLY"
    monthly_shipment_cap: int = 1000
    maps_link_max_waypoints: int = 9

    geocode_region: str = "br"
    geocode_components: str = "country:BR|administrative_area:RJ"
    geocode_cache_days: int = 30

    data_dir: Path = Path("data")

    @field_validator("reserve_couriers", mode="before")
    @classmethod
    def _empty_is_none(cls, v):
        return None if v in ("", None) else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
