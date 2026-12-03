"""Geocodificação (Google Geocoding API) com cache local em JSON.

Os termos do Google permitem guardar lat/lng em cache por no máximo 30 dias, então cada
entrada guarda `cached_at` e expira depois de `cache_days`.
"""

import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from pydantic import BaseModel

from app.models import LatLng

GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"


class GeocodeResult(BaseModel):
    query: str
    formatted_address: str
    location: LatLng
    location_type: str = ""  # ROOFTOP, RANGE_INTERPOLATED, GEOMETRIC_CENTER, APPROXIMATE
    partial_match: bool = False
    cached_at: datetime

    @property
    def is_imprecise(self) -> bool:
        return self.partial_match or self.location_type in ("APPROXIMATE", "GEOMETRIC_CENTER")


class GeocodingError(RuntimeError):
    pass


def normalize(address: str) -> str:
    return re.sub(r"\s+", " ", address.strip().lower())


class Geocoder:
    def __init__(
        self,
        api_key: str,
        cache_file: Path,
        *,
        region: str = "br",
        components: str = "",
        cache_days: int = 30,
        client: httpx.Client | None = None,
    ):
        self.api_key = api_key
        self.cache_file = Path(cache_file)
        self.region = region
        self.components = components
        self.cache_ttl = timedelta(days=cache_days)
        self.client = client or httpx.Client(timeout=15)
        self._lock = threading.Lock()
        self._cache: dict[str, dict] = self._load()
        self.api_calls = 0

    def _load(self) -> dict[str, dict]:
        if self.cache_file.exists():
            return json.loads(self.cache_file.read_text(encoding="utf-8"))
        return {}

    def _save(self) -> None:
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._cache, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.cache_file)

    def geocode(self, address: str) -> GeocodeResult | None:
        """Retorna o resultado ou None se o endereço não for encontrado."""
        key = normalize(address)
        now = datetime.now(timezone.utc)
        with self._lock:
            hit = self._cache.get(key)
            if hit:
                result = GeocodeResult.model_validate(hit)
                if now - result.cached_at < self.cache_ttl:
                    return result

        if not self.api_key:
            raise GeocodingError("GEOCODING_API_KEY não configurada no .env")

        params = {"address": address, "key": self.api_key, "region": self.region, "language": "pt-BR"}
        if self.components:
            params["components"] = self.components
        resp = self.client.get(GEOCODE_URL, params=params)
        self.api_calls += 1
        resp.raise_for_status()
        body = resp.json()
        status = body.get("status")
        if status == "ZERO_RESULTS":
            return None
        if status != "OK":
            raise GeocodingError(f"Geocoding API: {status} {body.get('error_message', '')}".strip())

        top = body["results"][0]
        loc = top["geometry"]["location"]
        result = GeocodeResult(
            query=address,
            formatted_address=top.get("formatted_address", address),
            location=LatLng(lat=loc["lat"], lng=loc["lng"]),
            location_type=top["geometry"].get("location_type", ""),
            partial_match=bool(top.get("partial_match", False)),
            cached_at=now,
        )
        with self._lock:
            self._cache[key] = result.model_dump(mode="json")
            self._save()
        return result
