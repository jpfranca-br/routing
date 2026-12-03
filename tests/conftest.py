from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.models import LatLng, Problem, Stop

TZ = ZoneInfo("America/Sao_Paulo")


def stop(i: int, lat: float = -22.95, lng: float = -43.18) -> Stop:
    return Stop(id=f"s{i}", address=f"Rua {i}, Rio de Janeiro", location=LatLng(lat=lat + i * 0.001, lng=lng))


@pytest.fixture
def problem() -> Problem:
    return Problem(
        depot=Stop(id="loja", address="Loja Biffy", location=LatLng(lat=-22.9519, lng=-43.1840)),
        stops=[stop(i) for i in range(5)],
        departure=datetime(2026, 12, 3, 10, 0, tzinfo=TZ),
        deadline_minutes=90,
        couriers=2,
        reserve_couriers=2,
        service_minutes=3,
        travel_mode="DRIVING",
        travel_duration_multiple=0.8,
    )
